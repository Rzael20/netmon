import logging
import os
import time
import socket
from contextlib import contextmanager

import pymysql
from pymysql.cursors import DictCursor

from . import config

log = logging.getLogger("engine.db")

def _connect(retries=4):
    last = None
    for attempt in range(retries):
        try:
            return pymysql.connect(
                host=os.getenv("DB_HOST", "localhost"),
                port=int(os.getenv("DB_PORT", "3306")),
                user=os.environ["DB_USER"],
                password=os.environ["DB_PASSWORD"],
                database=os.getenv("DB_NAME", "netmon"),
                charset="utf8mb4",
                cursorclass=DictCursor,
                autocommit=False,
                connect_timeout=3,
                init_command="SET time_zone = '+00:00'",
            )
        except pymysql.err.OperationalError as e:
            last = e
            log.warning("Koneksi MySQL gagal (percobaan %d/%d): %s", attempt + 1, retries, e)
            if attempt < retries - 1:
                time.sleep(0.5 * (attempt + 1))
    raise last

@contextmanager
def connection():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def load_settings() -> dict:
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_key, setting_value FROM settings")
        return {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}

def fetch_due_devices(limit: int = 200):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, name, ip_address, check_method, tcp_port,
                      (manual_requested_at IS NOT NULL) AS manual
               FROM devices
               WHERE is_active = 1
                 AND (next_check_at IS NULL OR next_check_at <= UTC_TIMESTAMP(3))
               ORDER BY manual DESC, next_check_at
               LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()

def spread_overdue(window_seconds: int = 60):
    """Saat engine start: sebar jadwal perangkat yang sudah lewat agar tidak serentak."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE devices
               SET next_check_at = UTC_TIMESTAMP(3) + INTERVAL FLOOR(RAND() * %s) SECOND
               WHERE is_active = 1
                 AND (next_check_at IS NULL OR next_check_at < UTC_TIMESTAMP(3))""",
            (window_seconds,),
        )

def beat(version: str):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO engine_heartbeat (id, last_beat_at, hostname, version)
               VALUES (1, UTC_TIMESTAMP(3), %s, %s) AS new
               ON DUPLICATE KEY UPDATE last_beat_at = new.last_beat_at,
                                       hostname = new.hostname,
                                       version = new.version""",
            (socket.gethostname(), version),
        )

# ---------- identitas perangkat (MAC dan hostname) ----------
def fetch_identity_candidates(refresh_hours: int, limit: int = 20):
    """Perangkat yang belum pernah dideteksi (atau sudah waktunya, jika deteksi ulang diaktifkan)."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, name, ip_address FROM devices
               WHERE is_active = 1
                 AND (identity_checked_at IS NULL
                      OR (%s > 0 AND identity_checked_at < UTC_TIMESTAMP(3) - INTERVAL %s HOUR))
               ORDER BY identity_checked_at LIMIT %s""",
            (refresh_hours, refresh_hours, limit))
        return cur.fetchall()

def mark_identity_checked(device_id: int):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE devices SET identity_checked_at = UTC_TIMESTAMP(3) WHERE id = %s", (device_id,))

def save_identity(device_id: int, found: dict):
    """Menyimpan hasil deteksi. Mengembalikan daftar catatan peringatan."""
    mac, host, src = found["mac"], found["hostname"], found["source"]
    notes = []
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT mac_address, mac_source, hostname_source FROM devices WHERE id = %s FOR UPDATE",
            (device_id,))
        d = cur.fetchone()
        if d is None:
            return notes
        sets, args = [], []
        if host and d["hostname_source"] != "manual":
            sets += ["hostname = %s", "hostname_source = %s"]
            args += [host, src]
        if mac:
            sets.append("mac_observed = %s")
            args.append(mac)
            if d["mac_address"] is None:
                cur.execute("SELECT name FROM devices WHERE id <> %s AND mac_address = %s LIMIT 1",
                            (device_id, mac))
                other = cur.fetchone()
                if other is None:
                    sets += ["mac_address = %s", "mac_source = 'auto'"]
                    args.append(mac)
                else:
                    notes.append(f"MAC {mac} sama dengan perangkat {other['name']}; tidak diisi otomatis")
            elif d["mac_address"] != mac:
                notes.append(f"MAC terdeteksi {mac} berbeda dari yang terdaftar {d['mac_address']}")
        sets.append("identity_checked_at = UTC_TIMESTAMP(3)")
        cur.execute(f"UPDATE devices SET {', '.join(sets)} WHERE id = %s", args + [device_id])
    return notes

def defer_device(device_id: int, seconds: int):
    """Tunda pemeriksaan berikutnya dan bersihkan permintaan manual (dipakai saat pemeriksaan error)."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE devices SET next_check_at = UTC_TIMESTAMP(3) + INTERVAL %s SECOND,
                      manual_requested_at = NULL WHERE id = %s""", (seconds, device_id))

def apply_observed_name(mac, ip, name, source):
    """Mencocokkan nama hasil dengar siaran ke perangkat terdaftar (lewat MAC, lalu IP).
    Mengembalikan True jika hostname perangkat diubah. Isian manual tidak pernah ditimpa."""
    name = (name or "")[:255]
    if not name:
        return False
    cols = "id, hostname, hostname_source, mac_address"
    with connection() as conn, conn.cursor() as cur:
        dev, by_ip = None, False
        if mac:
            cur.execute(f"SELECT {cols} FROM devices WHERE UPPER(mac_address) = %s OR UPPER(mac_observed) = %s LIMIT 1",
                        (mac, mac))
            dev = cur.fetchone()
        if dev is None and ip:
            cur.execute(f"SELECT {cols} FROM devices WHERE ip_address = %s LIMIT 1", (ip,))
            dev, by_ip = cur.fetchone(), True
        if dev is None or dev["hostname_source"] in ("manual", "snmp") or (dev["hostname"] or "").upper() == name.upper():
            return False
        # dicocokkan lewat IP tetapi MAC terdaftarnya lain: IP itu kini dipakai perangkat lain
        if by_ip and mac and dev["mac_address"] and dev["mac_address"].upper() != mac:
            return False
        cur.execute("UPDATE devices SET hostname = %s, hostname_source = %s WHERE id = %s",
                    (name, source, dev["id"]))
        return True