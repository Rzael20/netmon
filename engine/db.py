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

def fetch_due_interfaces(limit: int = 200):
    """Alamat (bukan perangkat) yang sudah waktunya diperiksa, atau diminta pemeriksaan manual."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT i.id AS interface_id, d.id AS device_id, d.name, i.label, i.ip_address,
                      i.check_method, i.tcp_port,
                      (d.manual_requested_at IS NOT NULL
                       AND (i.last_check_at IS NULL OR i.last_check_at < d.manual_requested_at)) AS manual
               FROM device_interfaces i
               JOIN devices d ON d.id = i.device_id
               WHERE d.is_active = 1
                 AND ((d.manual_requested_at IS NOT NULL
                       AND (i.last_check_at IS NULL OR i.last_check_at < d.manual_requested_at))
                      OR i.next_check_at IS NULL OR i.next_check_at <= UTC_TIMESTAMP(3))
               ORDER BY manual DESC, i.next_check_at
               LIMIT %s""",
            (limit,),
        )
        return cur.fetchall()

def spread_overdue(window_seconds: int = 60):
    """Saat engine start: sebar jadwal alamat yang sudah lewat agar tidak serentak."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE device_interfaces i JOIN devices d ON d.id = i.device_id
               SET i.next_check_at = UTC_TIMESTAMP(3) + INTERVAL FLOOR(RAND() * %s) SECOND
               WHERE d.is_active = 1
                 AND (i.next_check_at IS NULL OR i.next_check_at < UTC_TIMESTAMP(3))""",
            (window_seconds,),
        )

# ---------- identitas (MAC per alamat, hostname per perangkat) ----------
def fetch_identity_candidates(refresh_hours: int, limit: int = 20):
    """Alamat yang belum pernah dideteksi (atau sudah waktunya, jika deteksi ulang diaktifkan).
    Kunci 'id' berisi id alamat, jadi kode di main.py tidak perlu berubah."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT i.id, d.name, i.label, i.ip_address
               FROM device_interfaces i JOIN devices d ON d.id = i.device_id
               WHERE d.is_active = 1
                 AND (i.identity_checked_at IS NULL
                      OR (%s > 0 AND i.identity_checked_at < UTC_TIMESTAMP(3) - INTERVAL %s HOUR))
               ORDER BY i.identity_checked_at LIMIT %s""",
            (refresh_hours, refresh_hours, limit))
        return cur.fetchall()

def mark_identity_checked(interface_id: int):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE device_interfaces SET identity_checked_at = UTC_TIMESTAMP(3) WHERE id = %s",
                    (interface_id,))

def save_identity(interface_id: int, found: dict):
    """Menyimpan hasil deteksi satu alamat. Mengembalikan daftar catatan peringatan."""
    mac, host, src = found["mac"], found["hostname"], found["source"]
    notes = []
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT i.device_id, i.mac_address, d.hostname_source
               FROM device_interfaces i JOIN devices d ON d.id = i.device_id
               WHERE i.id = %s FOR UPDATE""", (interface_id,))
        row = cur.fetchone()
        if row is None:
            return notes
        if host and row["hostname_source"] != "manual":
            cur.execute("UPDATE devices SET hostname = %s, hostname_source = %s WHERE id = %s",
                        (host, src, row["device_id"]))
        sets, args = ["identity_checked_at = UTC_TIMESTAMP(3)"], []
        if mac:
            sets.append("mac_observed = %s")
            args.append(mac)
            if row["mac_address"] is None:
                cur.execute(
                    """SELECT d.name FROM device_interfaces i2 JOIN devices d ON d.id = i2.device_id
                       WHERE i2.id <> %s AND i2.mac_address = %s LIMIT 1""", (interface_id, mac))
                other = cur.fetchone()
                if other is None:
                    sets += ["mac_address = %s", "mac_source = 'auto'"]
                    args.append(mac)
                else:
                    notes.append(f"MAC {mac} sama dengan perangkat {other['name']}; tidak diisi otomatis")
            elif row["mac_address"] != mac:
                notes.append(f"MAC terdeteksi {mac} berbeda dari yang terdaftar {row['mac_address']}")
        cur.execute(f"UPDATE device_interfaces SET {', '.join(sets)} WHERE id = %s", args + [interface_id])
        # salin MAC alamat utama ke kolom perangkat (dipakai halaman web yang sudah ada)
        cur.execute(
            """UPDATE devices d JOIN device_interfaces i ON i.device_id = d.id AND i.is_primary = 1
               SET d.mac_address = i.mac_address, d.mac_source = i.mac_source,
                   d.mac_observed = i.mac_observed
               WHERE d.id = %s""", (row["device_id"],))
    return notes

def defer_interface(interface_id: int, seconds: int):
    """Tunda pemeriksaan berikutnya dan batalkan permintaan manual (dipakai saat pemeriksaan error)."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("UPDATE device_interfaces SET next_check_at = UTC_TIMESTAMP(3) + INTERVAL %s SECOND "
                    "WHERE id = %s", (seconds, interface_id))
        cur.execute("UPDATE devices d JOIN device_interfaces i ON i.device_id = d.id "
                    "SET d.manual_requested_at = NULL WHERE i.id = %s", (interface_id,))

def apply_observed_name(mac, ip, name, source):
    """Mencocokkan nama hasil dengar siaran ke perangkat terdaftar (lewat MAC, lalu IP, di semua alamat).
    Mengembalikan True jika hostname perangkat diubah. Isian manual tidak pernah ditimpa."""
    name = (name or "")[:255]
    if not name:
        return False
    cols = "i.device_id, i.mac_address, d.hostname, d.hostname_source"
    frm = "FROM device_interfaces i JOIN devices d ON d.id = i.device_id"
    with connection() as conn, conn.cursor() as cur:
        dev, by_ip = None, False
        if mac:
            cur.execute(f"SELECT {cols} {frm} WHERE UPPER(i.mac_address) = %s OR UPPER(i.mac_observed) = %s LIMIT 1",
                        (mac, mac))
            dev = cur.fetchone()
        if dev is None and ip:
            cur.execute(f"SELECT {cols} {frm} WHERE i.ip_address = %s LIMIT 1", (ip,))
            dev, by_ip = cur.fetchone(), True
        if dev is None or dev["hostname_source"] in ("manual", "snmp") or (dev["hostname"] or "").upper() == name.upper():
            return False
        # dicocokkan lewat IP tetapi MAC terdaftarnya lain: IP itu kini dipakai perangkat lain
        if by_ip and mac and dev["mac_address"] and dev["mac_address"].upper() != mac:
            return False
        cur.execute("UPDATE devices SET hostname = %s, hostname_source = %s WHERE id = %s",
                    (name, source, dev["device_id"]))
        return True
