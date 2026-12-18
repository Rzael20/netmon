import re
import json
import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pymysql
from dotenv import load_dotenv
from pymysql.cursors import DictCursor

load_dotenv()
WIB = ZoneInfo("Asia/Jakarta")

class DuplicateIP(Exception):
    """args[0] berisi IP yang bentrok (kalau terbaca dari pesan MySQL)."""

class DuplicateLocation(Exception):
    pass

class LocationProtected(Exception):
    pass

class LocationInUse(Exception):
    """args[0] = jumlah perangkat yang memakai lokasi ini."""

class DuplicateDepartment(Exception):
    pass

class DepartmentProtected(Exception):
    pass

class DepartmentInUse(Exception):
    """args[0] = jumlah perangkat yang memakai departemen ini."""

LABELS = {"ethernet": "Ethernet", "wifi": "Wi-Fi", "other": "Lainnya"}
DEVICE_FIELDS = ["name", "hostname", "hostname_source", "device_type", "location", "department", "description",
                 "interval_seconds", "is_active"]

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _w(dt):
    return dt.replace(tzinfo=timezone.utc).astimezone(WIB)

def wib(dt):
    return _w(dt).strftime("%d-%m-%Y %H:%M:%S") if dt else None

def wib_short(dt):
    return _w(dt).strftime("%d-%m %H:%M") if dt else None

def iso(dt):
    """datetime naive UTC -> '2026-12-05T03:10:00.123Z' (untuk API v1)."""
    if not dt:
        return None
    return dt.replace(tzinfo=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

@contextmanager
def connection():
    conn = pymysql.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
        database=os.getenv("DB_NAME", "netmon"),
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=10,
        init_command="SET time_zone = '+00:00'",
    )
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

# ---------- pengguna ----------
def get_user(uid):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE id = %s", (uid,))
        return cur.fetchone()

def get_user_by_name(username):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM users WHERE username = %s", (username,))
        return cur.fetchone()

def login_success(uid):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE users SET failed_login_count = 0, locked_until = NULL,
               last_login_at = UTC_TIMESTAMP() WHERE id = %s""", (uid,))

def login_failed(uid, max_fails, lock_minutes):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE users
               SET failed_login_count = failed_login_count + 1,
                   locked_until = IF(failed_login_count >= %s,
                                     UTC_TIMESTAMP() + INTERVAL %s MINUTE, locked_until)
               WHERE id = %s""", (max_fails, lock_minutes, uid))

# ---------- audit log ----------
def audit(action, result, user_id=None, username=None, object_type=None,
          object_id=None, client_ip=None, details=None):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO audit_logs
               (user_id, username, action, object_type, object_id, result, client_ip, details)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (user_id, username, action, object_type, object_id, result, client_ip,
             json.dumps(details, default=str) if details else None))

# ---------- ringkasan perangkat (dipakai dashboard dan halaman Devices) ----------
def _overview(cur):
    cur.execute("SELECT setting_key, setting_value FROM settings")
    s = {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}
    hb_stale = int(s.get("heartbeat_stale_seconds", 120))
    mult = int(s.get("stale_multiplier", 3))
    default_iv = int(s.get("default_interval_seconds", 300))

    cur.execute(
        """SELECT last_beat_at,
                  TIMESTAMPDIFF(SECOND, last_beat_at, UTC_TIMESTAMP(3)) AS age
           FROM engine_heartbeat WHERE id = 1""")
    hb = cur.fetchone()
    engine_stale = hb is None or hb["age"] > hb_stale
    engine = {"stale": engine_stale, "last_beat_at": wib(hb["last_beat_at"]) if hb else None,
              "last_beat_dt": hb["last_beat_at"] if hb else None}

    cur.execute(
        """SELECT d.*,
                  CASE WHEN d.last_check_at IS NULL THEN 1
                       WHEN d.last_check_at < UTC_TIMESTAMP(3)
                            - INTERVAL (COALESCE(d.interval_seconds, %s) * %s) SECOND THEN 1
                       ELSE 0 END AS check_stale
           FROM devices d ORDER BY d.name""", (default_iv, mult))
    summary = {"up": 0, "down": 0, "unknown": 0, "maintenance": 0}
    devices = []
    for r in cur.fetchall():
        if not r["is_active"]:
            eff = "maintenance"
        elif engine_stale or r["check_stale"]:
            eff = "unknown"
        else:
            eff = r["status"]
        summary[eff] += 1
        devices.append({
            "id": r["id"], "name": r["name"], "ip_address": r["ip_address"],
            "device_type": r["device_type"], "location": r["location"] or "",
            "department": r["department"] or "",
            "description": r["description"] or "", "mac_address": r["mac_address"],
            "mac_source": r["mac_source"], "mac_observed": r["mac_observed"],
            "mac_mismatch": bool(r["mac_address"] and r["mac_observed"]
                                 and r["mac_address"] != r["mac_observed"]),
            "hostname": r["hostname"], "hostname_source": r["hostname_source"],
            "check_method": r["check_method"], "last_method": r["last_method"],
            "tcp_port": r["tcp_port"], "is_active": r["is_active"],
            "effective_interval": r["interval_seconds"] or default_iv,
            "interval_seconds": r["interval_seconds"],
            "status": eff,
            "latency_ms": float(r["last_latency_ms"]) if r["last_latency_ms"] is not None else None,
            "packet_loss": r["last_packet_loss"],
            "last_check_at": wib_short(r["last_check_at"]),
            "last_connect_at": wib_short(r["last_connect_at"]),
            "last_check_full": wib(r["last_check_at"]),
            "last_connect_full": wib(r["last_connect_at"]),
            "last_check_dt": r["last_check_at"], "last_connect_dt": r["last_connect_at"],
        })
    cur.execute("SELECT * FROM device_interfaces ORDER BY device_id, is_primary DESC, id")
    by_dev = {}
    for i in cur.fetchall():
        by_dev.setdefault(i["device_id"], []).append(i)
    for d in devices:
        raw = by_dev.get(d["id"], [])
        ups = [i for i in raw if i["status"] == "up" and i["last_connect_at"]]
        act = max(ups, key=lambda i: i["last_connect_at"]) if ups else None
        d["interfaces"] = [{
            "id": i["id"], "label": i["label"], "label_text": LABELS.get(i["label"]),
            "is_primary": bool(i["is_primary"]), "ip_address": i["ip_address"],
            "mac_address": i["mac_address"], "mac_source": i["mac_source"],
            "mac_observed": i["mac_observed"],
            "mac_mismatch": bool(i["mac_address"] and i["mac_observed"]
                                 and i["mac_address"] != i["mac_observed"]),
            "check_method": i["check_method"], "tcp_port": i["tcp_port"], "status": i["status"],
            "latency_ms": float(i["last_latency_ms"]) if i["last_latency_ms"] is not None else None,
            "last_check_at": wib_short(i["last_check_at"]),
            "active": act is not None and i["id"] == act["id"],
            "last_check_dt": i["last_check_at"],
        } for i in raw]
        d["active_via"] = None
        if act is not None and d["status"] == "up":
            d["active_via"] = {"label_text": LABELS.get(act["label"]), "ip_address": act["ip_address"]}
        d["display_ip"] = act["ip_address"] if d["active_via"] else d["ip_address"]
        d["all_ips"] = " ".join(i["ip_address"] for i in raw)
        d["all_macs"] = " ".join(i["mac_address"] or "" for i in raw)
    summary["total"] = len(devices)
    return engine, devices, summary

def list_devices():
    with connection() as conn, conn.cursor() as cur:
        return _overview(cur)

def dashboard_data():
    with connection() as conn, conn.cursor() as cur:
        engine, devices, summary = _overview(cur)

        cur.execute(
            """SELECT h, 100 * AVG(dev_pct) AS pct
               FROM (
                   SELECT r.device_id,
                          DATE_FORMAT(r.checked_at, '%Y-%m-%d %H:00:00') AS h,
                          SUM(r.success) / COUNT(*) AS dev_pct
                   FROM check_results r
                   JOIN devices d ON d.id = r.device_id
                   WHERE r.checked_at >= UTC_TIMESTAMP() - INTERVAL 24 HOUR
                     AND d.is_active = 1
                   GROUP BY r.device_id, h
               ) t
               GROUP BY h ORDER BY h""")
        availability = []
        for r in cur.fetchall():
            dt = datetime.strptime(r["h"], "%Y-%m-%d %H:%M:%S")   # UTC
            availability.append({
                "t": _w(dt).strftime("%d/%m %H:%M"),
                "ts": int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000),
                "pct": round(float(r["pct"]), 1),
            })

        cur.execute(
            """SELECT d.name, r.checked_at, r.success, r.latency_avg_ms, r.packet_loss_pct
               FROM check_results r JOIN devices d ON d.id = r.device_id
               ORDER BY r.checked_at DESC LIMIT 8""")
        activity = [{
            "name": r["name"], "ok": bool(r["success"]), "time": wib_short(r["checked_at"]),
            "text": (f"{float(r['latency_avg_ms']):.1f} ms · {r['packet_loss_pct']}% loss"
                     if r["success"] and r["latency_avg_ms"] is not None
                     else f"{r['packet_loss_pct']}% loss"),
        } for r in cur.fetchall()]

        cur.execute(
            """SELECT device_name, device_ip, first_failure_at, recovered_at, duration_seconds
               FROM incidents ORDER BY first_failure_at DESC LIMIT 8""")
        incidents = [{
            "device_name": r["device_name"], "device_ip": r["device_ip"],
            "first_failure_at": wib_short(r["first_failure_at"]),
            "recovered_at": wib_short(r["recovered_at"]),
            "duration_seconds": r["duration_seconds"],
            "open": r["recovered_at"] is None,
        } for r in cur.fetchall()]

    return {
        "engine": engine, "summary": summary, "availability": availability,
        "attention": [d for d in devices if d["status"] in ("down", "unknown")],
        "activity": activity, "incidents": incidents,
    }
    
def dashboard_v1():
    """Data dashboard untuk API v1. Waktu tetap datetime; diformat di api_v1."""
    with connection() as conn, conn.cursor() as cur:
        engine, devices, summary = _overview(cur)
        cur.execute(
            """SELECT d.id AS device_id, d.name, r.checked_at, r.success, r.relevant,
                      r.latency_avg_ms, r.packet_loss_pct
               FROM check_results r JOIN devices d ON d.id = r.device_id
               ORDER BY r.checked_at DESC, r.id DESC LIMIT 8""")
        activity = cur.fetchall()
        cur.execute(
            """SELECT id, device_id, device_name, device_ip, first_failure_at,
                      down_confirmed_at, recovered_at, duration_seconds
               FROM incidents ORDER BY first_failure_at DESC LIMIT 8""")
        incidents = cur.fetchall()
    return {"engine": engine, "summary": summary,
            "attention": [x for x in devices if x["status"] in ("down", "unknown")],
            "activity": activity, "incidents": incidents}

# ---------- CRUD perangkat ----------
FIELDS = ["name", "hostname", "hostname_source", "ip_address", "device_type", "location", "department", "description",
          "mac_address", "mac_source", "check_method", "tcp_port", "interval_seconds", "is_active"]

def get_device(did):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM devices WHERE id = %s", (did,))
        return cur.fetchone()

def _is_dup(e):
    return bool(e.args) and e.args[0] == 1062

def _dup_value(e):
    m = re.search(r"Duplicate entry '([^']*)'", str(e.args[1]) if len(e.args) > 1 else "")
    return m.group(1) if m else ""

def get_interfaces(did):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM device_interfaces WHERE device_id = %s ORDER BY is_primary DESC, id", (did,))
        return cur.fetchall()

_IF_INSERT = """INSERT INTO device_interfaces
    (device_id, label, is_primary, ip_address, mac_address, mac_source, check_method, tcp_port)
    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)"""

def create_device(d):
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO devices ({', '.join(FIELDS)}) VALUES ({', '.join(['%s'] * len(FIELDS))})",
                [d[f] for f in FIELDS])
            did = cur.lastrowid
            cur.execute("UPDATE devices SET identity_next_at = UTC_TIMESTAMP(3) WHERE id = %s", (did,))
            for n, i in enumerate(d["interfaces"]):
                cur.execute(_IF_INSERT, (did, i["label"], 1 if n == 0 else 0, i["ip_address"],
                                         i["mac_address"], i["mac_source"], i["check_method"], i["tcp_port"]))
            return did
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateIP(_dup_value(e))
        raise

def _close_open_incident(cur, did, note):
    cur.execute(
        """UPDATE incidents
           SET recovered_at = UTC_TIMESTAMP(3),
               duration_seconds = TIMESTAMPDIFF(SECOND, first_failure_at, UTC_TIMESTAMP(3)),
               note = %s
           WHERE device_id = %s AND recovered_at IS NULL""", (note, did))

def update_device(did, d):
    """Mengembalikan dict perubahan, atau None jika perangkat tidak ada.
    d['interfaces'] = None berarti alamat tidak disentuh (hanya data perangkat yang berubah)."""
    d = dict(d)
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM devices WHERE id = %s FOR UPDATE", (did,))
            old = cur.fetchone()
            if old is None:
                return None
            ifaces, changes, primary_ip_changed = d.get("interfaces"), {}, False

            if ifaces is not None:
                cur.execute("SELECT * FROM device_interfaces WHERE device_id = %s ORDER BY id FOR UPDATE", (did,))
                olds = {i["id"]: i for i in cur.fetchall()}
                keep = {i["id"] for i in ifaces if i.get("id")}
                gone = [oid for oid in olds if oid not in keep]
                if gone:
                    marks = ",".join(["%s"] * len(gone))
                    cur.execute(f"DELETE FROM device_interfaces WHERE id IN ({marks})", gone)
                    changes["alamat_dihapus"] = [olds[g]["ip_address"] for g in gone]
                cur.execute("UPDATE device_interfaces SET is_primary = 0 WHERE device_id = %s", (did,))
                for n, i in enumerate(ifaces):
                    prim, o = (1 if n == 0 else 0), olds.get(i.get("id"))
                    if o is None:
                        cur.execute(_IF_INSERT, (did, i["label"], prim, i["ip_address"], i["mac_address"],
                                                 i["mac_source"], i["check_method"], i["tcp_port"]))
                        changes.setdefault("alamat_ditambah", []).append(i["ip_address"])
                        continue
                    extra = ""
                    if (o["ip_address"], o["check_method"], o["tcp_port"]) != \
                            (i["ip_address"], i["check_method"], i["tcp_port"]):
                        # alamat/metode berubah: dianggap baru, status dan deteksi diulang
                        extra = (", status='unknown', consecutive_failures=0, fail_since=NULL, "
                                 "next_check_at=NULL, mac_observed=NULL, identity_checked_at=NULL")
                        changes.setdefault("alamat_diubah", []).append([o["ip_address"], i["ip_address"]])
                        if prim and o["ip_address"] != i["ip_address"]:
                            primary_ip_changed = True
                    else:
                        if i["mac_address"] is None and o["mac_address"] is not None:   # dikosongkan: deteksi ulang
                            extra = ", identity_checked_at = NULL"
                        if (o["label"], o["mac_address"]) != (i["label"], i["mac_address"]):
                            changes.setdefault("alamat_diedit", []).append(i["ip_address"])
                    cur.execute(
                        f"""UPDATE device_interfaces SET label=%s, is_primary=%s, ip_address=%s,
                            mac_address=%s, mac_source=%s, check_method=%s, tcp_port=%s{extra} WHERE id=%s""",
                        (i["label"], prim, i["ip_address"], i["mac_address"], i["mac_source"],
                         i["check_method"], i["tcp_port"], o["id"]))

            if primary_ip_changed and d["hostname_source"] != "manual":
                d["hostname"], d["hostname_source"] = None, None   # IP utama berganti: deteksi ulang
            changes.update({f: [old[f], d[f]] for f in DEVICE_FIELDS if old[f] != d[f]})
            active_changed = "is_active" in changes
            if "hostname" in changes and d["hostname"] is None:
                cur.execute("UPDATE device_interfaces SET identity_checked_at = NULL "
                            "WHERE device_id = %s AND is_primary = 1", (did,))

            sets = [f"{f} = %s" for f in DEVICE_FIELDS]
            args = [d[f] for f in DEVICE_FIELDS]
            if active_changed:
                cur.execute("""UPDATE device_interfaces SET status='unknown', consecutive_failures=0,
                               fail_since=NULL, next_check_at=NULL WHERE device_id = %s""", (did,))
                _close_open_incident(cur, did, "Perangkat dinonaktifkan" if not d["is_active"]
                                     else "Konfigurasi perangkat diubah")
                sets += ["status = 'unknown'", "consecutive_failures = 0", "next_check_at = NULL"]
            elif ifaces is not None:
                cur.execute("SELECT status, consecutive_failures FROM device_interfaces WHERE device_id = %s", (did,))
                rows = cur.fetchall()
                sts = [r["status"] for r in rows]
                agg = "up" if "up" in sts else ("down" if "down" in sts else "unknown")
                if agg != "down":
                    _close_open_incident(cur, did, "Konfigurasi perangkat diubah")
                sets += ["status = %s", "consecutive_failures = %s"]
                args += [agg, min((r["consecutive_failures"] for r in rows), default=0)]
            cur.execute(f"UPDATE devices SET {', '.join(sets)} WHERE id = %s", args + [did])

            # salin alamat utama ke kolom perangkat (dipakai daftar, peta, dan insiden)
            cur.execute(
                """UPDATE devices d JOIN device_interfaces i ON i.device_id = d.id AND i.is_primary = 1
                   SET d.ip_address = i.ip_address, d.mac_address = i.mac_address, d.mac_source = i.mac_source,
                       d.mac_observed = i.mac_observed, d.check_method = i.check_method, d.tcp_port = i.tcp_port
                   WHERE d.id = %s""", (did,))
            return changes
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateIP(_dup_value(e))
        raise

def delete_device(did):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, ip_address FROM devices WHERE id = %s FOR UPDATE", (did,))
        row = cur.fetchone()
        if row is None:
            return None
        _close_open_incident(cur, did, "Perangkat dihapus")
        cur.execute("DELETE FROM devices WHERE id = %s", (did,))
        return row

# ---------- lokasi ----------
def list_locations():
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT l.id, l.name, l.is_builtin,
                      (SELECT COUNT(*) FROM devices d WHERE d.location = l.name) AS used
               FROM locations l ORDER BY l.is_builtin DESC, l.id""")
        return cur.fetchall()

def location_map():
    """{nama huruf kecil: nama resmi}"""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name FROM locations")
        return {r["name"].lower(): r["name"] for r in cur.fetchall()}

def add_location(name):
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO locations (name, is_builtin) VALUES (%s, 0)", (name,))
            return cur.lastrowid
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateLocation()
        raise

def delete_location(lid):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, is_builtin FROM locations WHERE id = %s FOR UPDATE", (lid,))
        row = cur.fetchone()
        if row is None:
            return None
        if row["is_builtin"]:
            raise LocationProtected()
        cur.execute("SELECT COUNT(*) AS n FROM devices WHERE location = %s", (row["name"],))
        n = cur.fetchone()["n"]
        if n:
            raise LocationInUse(n)
        cur.execute("DELETE FROM locations WHERE id = %s", (lid,))
        return row

# ---------- departemen ----------
def list_departments():
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT l.id, l.name, l.is_builtin,
                      (SELECT COUNT(*) FROM devices d WHERE d.department = l.name) AS used
               FROM departments l ORDER BY l.is_builtin DESC, l.id""")
        return cur.fetchall()

def department_map():
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name FROM departments")
        return {r["name"].lower(): r["name"] for r in cur.fetchall()}

def add_department(name):
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("INSERT INTO departments (name, is_builtin) VALUES (%s, 0)", (name,))
            return cur.lastrowid
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateDepartment()
        raise

def delete_department(did):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT name, is_builtin FROM departments WHERE id = %s FOR UPDATE", (did,))
        row = cur.fetchone()
        if row is None:
            return None
        if row["is_builtin"]:
            raise DepartmentProtected()
        cur.execute("SELECT COUNT(*) AS n FROM devices WHERE department = %s", (row["name"],))
        n = cur.fetchone()["n"]
        if n:
            raise DepartmentInUse(n)
        cur.execute("DELETE FROM departments WHERE id = %s", (did,))
        return row

# ---------- pemeriksaan manual ----------
def request_manual_check(ids, cooldown_seconds=10):
    """ids: daftar id perangkat atau 'all'. Pemeriksaannya dilakukan oleh engine."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'heartbeat_stale_seconds'")
        row = cur.fetchone()
        stale = int(row["setting_value"]) if row else 120
        cur.execute("SELECT TIMESTAMPDIFF(SECOND, last_beat_at, UTC_TIMESTAMP(3)) AS age "
                    "FROM engine_heartbeat WHERE id = 1")
        hb = cur.fetchone()
        if hb is None or hb["age"] > stale:
            return {"error": "engine_down"}

        cur.execute("SELECT UTC_TIMESTAMP(3) AS now")
        now = cur.fetchone()["now"]
        if ids == "all":
            cur.execute("SELECT id, name, is_active, last_check_at FROM devices")
        else:
            marks = ",".join(["%s"] * len(ids))
            cur.execute(f"SELECT id, name, is_active, last_check_at FROM devices WHERE id IN ({marks})", ids)

        ok, skipped = [], []
        for r in cur.fetchall():
            if not r["is_active"]:
                skipped.append({"id": r["id"], "name": r["name"], "reason": "Nonaktif"})
            elif r["last_check_at"] and (now - r["last_check_at"]).total_seconds() < cooldown_seconds:
                skipped.append({"id": r["id"], "name": r["name"], "reason": "Baru saja diperiksa"})
            else:
                ok.append(r["id"])
        if ok:
            marks = ",".join(["%s"] * len(ok))
            cur.execute(
                f"UPDATE devices SET next_check_at = %s, manual_requested_at = %s WHERE id IN ({marks})",
                [now, now] + ok)
        return {"since": now.strftime("%Y-%m-%d %H:%M:%S.%f"), "requested": ok, "skipped": skipped}

def check_status(ids, since):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_value FROM settings WHERE setting_key = 'down_threshold'")
        row = cur.fetchone()
        threshold = int(row["setting_value"]) if row else 3
        marks = ",".join(["%s"] * len(ids))
        cur.execute(
            f"""SELECT id, name, ip_address, status, last_latency_ms, last_packet_loss,
                       consecutive_failures, last_check_at,
                       (last_check_at IS NOT NULL AND last_check_at >= %s AND manual_requested_at IS NULL) AS done
                FROM devices WHERE id IN ({marks})""", [since] + ids)
        devs = [{
            "id": r["id"], "name": r["name"], "ip_address": r["ip_address"], "status": r["status"],
            "latency_ms": float(r["last_latency_ms"]) if r["last_latency_ms"] is not None else None,
            "packet_loss": r["last_packet_loss"], "failures": r["consecutive_failures"],
            "done": bool(r["done"]), "last_check_at": wib_short(r["last_check_at"]),
        } for r in cur.fetchall()]
        cur.execute(
            f"""SELECT device_id, label, ip_address, status, last_latency_ms, last_packet_loss,
                       consecutive_failures,
                       (last_check_at IS NOT NULL AND last_check_at >= %s) AS done
                FROM device_interfaces WHERE device_id IN ({marks})
                ORDER BY device_id, is_primary DESC, id""", [since] + ids)
        by_dev = {}
        for i in cur.fetchall():
            by_dev.setdefault(i["device_id"], []).append({
                "label_text": LABELS.get(i["label"]), "ip_address": i["ip_address"],
                "status": i["status"], "packet_loss": i["last_packet_loss"],
                "latency_ms": float(i["last_latency_ms"]) if i["last_latency_ms"] is not None else None,
                "failures": i["consecutive_failures"], "done": bool(i["done"]),
            })
        for d in devs:
            d["interfaces"] = by_dev.get(d["id"], [])
    return {"threshold": threshold, "devices": devs}

# ---------- manajemen pengguna ----------
class DuplicateUser(Exception):
    pass

class LastAdmin(Exception):
    pass

def list_users():
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id, username, full_name, role, is_active, locked_until,
                      last_login_at, created_at FROM users ORDER BY username""")
        rows = cur.fetchall()
    now = utcnow()
    for r in rows:
        r["locked"] = bool(r["locked_until"] and r["locked_until"] > now)
        r["last_login"] = wib_short(r["last_login_at"])
        r["created"] = wib_short(r["created_at"])
    return rows

def create_user(username, full_name, role, is_active, password_hash):
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                """INSERT INTO users (username, password_hash, full_name, role, is_active)
                   VALUES (%s,%s,%s,%s,%s)""",
                (username, password_hash, full_name, role, int(is_active)))
            return cur.lastrowid
    except pymysql.err.IntegrityError as e:
        if e.args and e.args[0] == 1062:
            raise DuplicateUser()
        raise

def update_user(uid, full_name, role, is_active):
    """Mengembalikan dict perubahan, atau None jika pengguna tidak ada."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT full_name, role, is_active FROM users WHERE id = %s FOR UPDATE", (uid,))
        old = cur.fetchone()
        if old is None:
            return None
        if old["role"] == "admin" and old["is_active"] and (role != "admin" or not is_active):
            cur.execute(
                "SELECT COUNT(*) AS n FROM users WHERE role='admin' AND is_active=1 AND id <> %s FOR UPDATE",
                (uid,))
            if cur.fetchone()["n"] == 0:
                raise LastAdmin()
        new = {"full_name": full_name, "role": role, "is_active": int(is_active)}
        changes = {k: [old[k], v] for k, v in new.items() if old[k] != v}
        cur.execute("UPDATE users SET full_name=%s, role=%s, is_active=%s WHERE id=%s",
                    (full_name, role, int(is_active), uid))
        return changes

def set_password(uid, password_hash):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """UPDATE users SET password_hash = %s, failed_login_count = 0, locked_until = NULL
               WHERE id = %s""", (password_hash, uid))

# ---------- audit log ----------
def list_audit(username="", action="", result="", since=None, until=None, page=1, per_page=50):
    where, args = [], []
    if username:
        where.append("username LIKE %s"); args.append(f"%{username}%")
    if action:
        where.append("action = %s"); args.append(action)
    if result:
        where.append("result = %s"); args.append(result)
    if since:
        where.append("created_at >= %s"); args.append(since)
    if until:
        where.append("created_at < %s"); args.append(until)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM audit_logs{w}", args)
        total = cur.fetchone()["n"]
        cur.execute(
            f"""SELECT created_at, username, action, object_type, object_id, result, client_ip, details
                FROM audit_logs{w} ORDER BY id DESC LIMIT %s OFFSET %s""",
            args + [per_page, (page - 1) * per_page])
        rows = cur.fetchall()
        cur.execute("SELECT DISTINCT action FROM audit_logs ORDER BY action")
        actions = [r["action"] for r in cur.fetchall()]
    for r in rows:
        r["time"] = wib(r["created_at"])
        d = r["details"]
        r["details"] = d if (d is None or isinstance(d, str)) else json.dumps(d)
    return rows, total, actions

# ---------- detail perangkat, riwayat pemeriksaan, riwayat insiden ----------
def fmt_duration(sec):
    if sec is None:
        return "–"
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    parts = []
    if d:
        parts.append(f"{d} hr")
    if h:
        parts.append(f"{h} j")
    if m:
        parts.append(f"{m} m")
    return " ".join(parts) if parts else f"{s} d"

def device_choices():
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, name, ip_address FROM devices ORDER BY name")
        return cur.fetchall()

def get_device_detail(did):
    _, devices, _ = list_devices()
    for d in devices:
        if d["id"] == did:
            return d
    return None

def list_checks(device_id=None, result="", kind="", since=None, until=None, page=1, per_page=50):
    where, args = [], []
    if device_id:
        where.append("r.device_id = %s"); args.append(device_id)
    if result == "success":
        where.append("r.success = 1")
    elif result == "failed":
        where.append("r.success = 0")
    if kind in ("regular", "retry", "manual"):
        where.append("r.check_kind = %s"); args.append(kind)
    if since:
        where.append("r.checked_at >= %s"); args.append(since)
    if until:
        where.append("r.checked_at < %s"); args.append(until)
    w = (" WHERE " + " AND ".join(where)) if where else ""
    with connection() as conn, conn.cursor() as cur:
        # ringkasan hanya menghitung pemeriksaan yang relevan (bukan alamat yang sedang tidak dipakai)
        cur.execute(
            f"""SELECT COUNT(*) AS n_all, SUM(r.relevant = 1) AS n, SUM(r.success = 0 AND r.relevant = 1) AS failed,
                       AVG(r.latency_avg_ms) AS lat
                FROM check_results r{w}""", args)
        a = cur.fetchone()
        agg = {"all": int(a["n_all"] or 0), "total": int(a["n"] or 0), "failed": int(a["failed"] or 0),
               "lat": round(float(a["lat"]), 1) if a["lat"] is not None else None}
        cur.execute(
            f"""SELECT r.checked_at, r.check_kind, r.method, r.success, r.latency_avg_ms,
                       r.packet_loss_pct, r.status_after, r.relevant, d.id AS device_id, d.name,
                       COALESCE(i.ip_address, d.ip_address) AS ip_address, i.label
                FROM check_results r JOIN devices d ON d.id = r.device_id
                LEFT JOIN device_interfaces i ON i.id = r.interface_id{w}
                ORDER BY r.checked_at DESC, r.id DESC LIMIT %s OFFSET %s""",
            args + [per_page, (page - 1) * per_page])
        rows = [{
            "time": wib(r["checked_at"]), "checked_dt": r["checked_at"],
            "device_id": r["device_id"], "name": r["name"],
            "ip": r["ip_address"], "label_text": LABELS.get(r["label"]), "relevant": bool(r["relevant"]),
            "kind": r["check_kind"], "method": r["method"], "ok": bool(r["success"]),
            "latency_ms": float(r["latency_avg_ms"]) if r["latency_avg_ms"] is not None else None,
            "loss": r["packet_loss_pct"], "status": r["status_after"],
        } for r in cur.fetchall()]
    return rows, agg

def list_incidents(status="", device_id=None, since=None, until=None, page=1, per_page=25):
    base, args = [], []
    if device_id:
        base.append("device_id = %s"); args.append(device_id)
    if since:
        base.append("first_failure_at >= %s"); args.append(since)
    if until:
        base.append("first_failure_at < %s"); args.append(until)
    bw = (" WHERE " + " AND ".join(base)) if base else ""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n, SUM(recovered_at IS NULL) AS ongoing FROM incidents{bw}", args)
        a = cur.fetchone()
        total, ongoing = int(a["n"] or 0), int(a["ongoing"] or 0)
        summary = {"total": total, "ongoing": ongoing, "resolved": total - ongoing}
        cond = list(base)
        if status == "ongoing":
            cond.append("recovered_at IS NULL")
        elif status == "resolved":
            cond.append("recovered_at IS NOT NULL")
        w = (" WHERE " + " AND ".join(cond)) if cond else ""
        cur.execute(
            f"""SELECT id, device_id, device_name, device_ip, first_failure_at, down_confirmed_at,
                       recovered_at, duration_seconds, note
                FROM incidents{w} ORDER BY first_failure_at DESC LIMIT %s OFFSET %s""",
            args + [per_page, (page - 1) * per_page])
        now = utcnow()
        rows = []
        for r in cur.fetchall():
            is_open = r["recovered_at"] is None
            secs = (now - r["first_failure_at"]).total_seconds() if is_open else r["duration_seconds"]
            rows.append({
                "id": r["id"], "device_id": r["device_id"], "device_name": r["device_name"],
                "device_ip": r["device_ip"], "started": wib(r["first_failure_at"]),
                "confirmed": wib(r["down_confirmed_at"]), "resolved": wib(r["recovered_at"]),
                "duration": fmt_duration(secs) + (" (berlangsung)" if is_open else ""),
                "open": is_open, "note": r["note"],
                "started_dt": r["first_failure_at"], "confirmed_dt": r["down_confirmed_at"],
                "resolved_dt": r["recovered_at"], "seconds": secs,
            })
    return rows, summary, {"ongoing": ongoing, "resolved": total - ongoing}.get(status, total)

def device_series(did, rng):
    """Data grafik. 1 jam dan 24 jam: per pemeriksaan. 7 hari: rata-rata per jam."""
    hours = {"1h": 1, "24h": 24, "7d": 168}[rng]
    now = utcnow()
    since = now - timedelta(hours=hours)
    ms = lambda dt: int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)
    with connection() as conn, conn.cursor() as cur:
        if rng == "7d":
            cur.execute(
                """SELECT FLOOR(UNIX_TIMESTAMP(checked_at) / 3600) * 3600 AS b,
                          AVG(latency_avg_ms) AS lat, AVG(packet_loss_pct) AS loss,
                          SUM(success = 0) AS fails
                   FROM check_results WHERE device_id = %s AND checked_at >= %s AND relevant = 1
                   GROUP BY b ORDER BY b""", (did, since))
            points = [{
                "t": int(r["b"]) * 1000,
                "lat": round(float(r["lat"]), 2) if r["lat"] is not None else None,
                "loss": round(float(r["loss"]), 1), "ok": int(r["fails"] or 0) == 0,
            } for r in cur.fetchall()]
        else:
            cur.execute(
                """SELECT checked_at, success, latency_avg_ms, packet_loss_pct
                   FROM check_results WHERE device_id = %s AND checked_at >= %s AND relevant = 1
                   ORDER BY checked_at LIMIT 2000""", (did, since))
            points = [{
                "t": ms(r["checked_at"]),
                "lat": float(r["latency_avg_ms"]) if r["latency_avg_ms"] is not None else None,
                "loss": r["packet_loss_pct"], "ok": bool(r["success"]),
            } for r in cur.fetchall()]
    return {"from": ms(since), "to": ms(now), "points": points}

def device_stats(did, hours=24):
    since = utcnow() - timedelta(hours=hours)
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT COUNT(*) AS n, AVG(packet_loss_pct) AS loss, SUM(success = 0) AS fails
               FROM check_results WHERE device_id = %s AND checked_at >= %s AND relevant = 1""", (did, since))
        r = cur.fetchone()
    n = int(r["n"] or 0)
    if not n:
        return None
    return {"checks": n, "avg_loss": round(float(r["loss"]), 1),
            "success_rate": round(100 * (n - int(r["fails"] or 0)) / n, 1)}

# ---------- pengaturan ----------
SETTING_DEFAULTS = {
    "default_interval_seconds": "300", "down_threshold": "3", "retry_interval_seconds": "60",
    "down_recheck_seconds": "60", "ping_count": "4", "ping_timeout_ms": "2000",
    "max_concurrency": "20", "heartbeat_stale_seconds": "120", "stale_multiplier": "3",
    "detail_retention_days": "90", "identity_refresh_hours": "0",
}

def get_settings():
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_key, setting_value FROM settings")
        vals = {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}
    return {k: vals.get(k, d) for k, d in SETTING_DEFAULTS.items()}

def save_settings(new, uid):
    """new: {kunci: angka}. Mengembalikan {kunci: [lama, baru]} untuk yang berubah."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_key, setting_value FROM settings")
        old = {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}
        changes = {}
        for k, v in new.items():
            if old.get(k) != str(v):
                changes[k] = [old.get(k, SETTING_DEFAULTS.get(k)), str(v)]
                cur.execute(
                    """INSERT INTO settings (setting_key, setting_value, updated_by)
                       VALUES (%s, %s, %s) AS new
                       ON DUPLICATE KEY UPDATE setting_value = new.setting_value,
                                               updated_by = new.updated_by""",
                    (k, str(v), uid))
        return changes

def app_info():
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT VERSION() AS v")
        version = cur.fetchone()["v"]
        cur.execute(
            """SELECT table_name AS t, table_rows AS r,
                      ROUND((data_length + index_length) / 1048576, 1) AS mb
               FROM information_schema.tables WHERE table_schema = DATABASE()
               ORDER BY (data_length + index_length) DESC""")
        tables = cur.fetchall()
        cur.execute("SELECT COUNT(*) AS n FROM devices")
        devices = cur.fetchone()["n"]
        cur.execute("SELECT COUNT(*) AS n FROM users")
        users = cur.fetchone()["n"]
        cur.execute("SELECT MIN(checked_at) AS t FROM check_results")
        oldest = cur.fetchone()["t"]
        cur.execute("SELECT last_beat_at, hostname, version FROM engine_heartbeat WHERE id = 1")
        hb = cur.fetchone()
    return {
        "db_version": version, "tables": tables, "devices": devices, "users": users,
        "oldest": wib(oldest), "oldest_dt": oldest,
        "engine": {"host": hb["hostname"], "version": hb["version"],
                                "beat": wib(hb["last_beat_at"]), "beat_dt": hb["last_beat_at"]} if hb else None,
    }

def request_identity(ids=None):
    """Menandai alamat perangkat agar dideteksi ulang oleh engine. ids=None: semua perangkat aktif."""
    with connection() as conn, conn.cursor() as cur:
        if ids is None:
            cur.execute("""UPDATE device_interfaces i JOIN devices d ON d.id = i.device_id
                           SET i.identity_checked_at = NULL WHERE d.is_active = 1""")
        else:
            marks = ",".join(["%s"] * len(ids))
            cur.execute(f"UPDATE device_interfaces SET identity_checked_at = NULL WHERE device_id IN ({marks})", ids)
        return cur.rowcount

# ---------- network topology ----------

def get_topology():
    """Mengambil seluruh perangkat, posisi node, dan koneksi topology."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT
                   d.id, d.name, d.hostname, d.ip_address,
                   d.device_type, d.location, d.mac_address,
                   d.status, d.is_active, d.last_check_at,
                   n.position_x, n.position_y
               FROM devices d
               LEFT JOIN topology_nodes n ON n.device_id = d.id
               ORDER BY d.name"""
        )
        device_rows = cur.fetchall()      # diambil dulu, sebelum query lain memakai kursor yang sama
        _engine, _devs, _summary = _overview(cur)
        eff = {x["id"]: x["status"] for x in _devs}   # status efektif, sama dengan dashboard dan daftar perangkat     # diambil dulu, sebelum query lain memakai kursor yang sama

        cur.execute(
            """SELECT device_id, label, ip_address, mac_address, status, last_connect_at
               FROM device_interfaces ORDER BY device_id, is_primary DESC, id"""
        )
        ifs = {}
        for i in cur.fetchall():
            ifs.setdefault(i["device_id"], []).append(i)

        nodes = []
        for r in device_rows:
            mine = ifs.get(r["id"], [])
            ups = sorted([x for x in mine if x["status"] == "up" and x["last_connect_at"]],
                         key=lambda x: x["last_connect_at"], reverse=True)
            nodes.append({
                "id": r["id"],
                "name": r["name"],
                "hostname": r["hostname"],
                "ip_address": r["ip_address"],
                "device_type": r["device_type"],
                "location": r["location"],
                "mac_address": r["mac_address"],
                "interfaces": [{"label": LABELS.get(x["label"]), "ip_address": x["ip_address"],
                                "mac_address": x["mac_address"], "status": x["status"]} for x in mine],
                "display_ip": ups[0]["ip_address"] if ups else r["ip_address"],
                "status": eff.get(r["id"], r["status"]),
                "is_active": bool(r["is_active"]),
                "last_check_at": wib(r["last_check_at"]),
                "last_check_dt": r["last_check_at"],
                "position_x": float(r["position_x"]) if r["position_x"] is not None else None,
                "position_y": float(r["position_y"]) if r["position_y"] is not None else None,
            })
        
        lab = {did: {x["label"] for x in rows if x["label"] in ("ethernet", "wifi")}
            for did, rows in ifs.items()}
        
        def link_types(link_type, a, b):
            if link_type != "auto":
                return [link_type]
            sa, sb = lab.get(a, set()), lab.get(b, set())
            if sa and sb:
                return sorted(sa & sb) or ["unknown"]
            return sorted(sa or sb) or ["unknown"]
        
        ifstat = {}
        for did, rows in ifs.items():
            for lb in ("ethernet", "wifi"):
                sts = [x["status"] for x in rows if x["label"] == lb]
                if sts:
                    ifstat[(did, lb)] = "up" if "up" in sts else ("down" if "down" in sts else "unknown")
        dev_status = {r["id"]: eff.get(r["id"], r["status"]) for r in device_rows}

        def edge_status(t, a, b):
            # perangkat UNKNOWN/nonaktif (mis. engine mati) tidak boleh membuat garis tampak UP
            sa = ifstat.get((a, t)) if dev_status.get(a) in ("up", "down") else None
            sb = ifstat.get((b, t)) if dev_status.get(b) in ("up", "down") else None
            sa = sa or dev_status.get(a, "unknown")
            sb = sb or dev_status.get(b, "unknown")
            if "down" in (sa, sb):
                return "down"
            return "up" if sa == sb == "up" else "unknown"
            
        cur.execute(
            """SELECT id, source_device_id, target_device_id,
                      link_type, link_origin, discovery_method,
                      source_interface, target_interface,
                      verification_status, notes, verified_at
               FROM topology_links
               ORDER BY id"""
        )
        links = [{
            "id": r["id"],
            "source_device_id": r["source_device_id"],
            "target_device_id": r["target_device_id"],
            "link_type": r["link_type"],
            "link_types": link_types(r["link_type"], r["source_device_id"], r["target_device_id"]),
            "link_status": {t: edge_status(t, r["source_device_id"], r["target_device_id"])
                            for t in link_types(r["link_type"], r["source_device_id"], r["target_device_id"])},
            "link_origin": r["link_origin"],
            "discovery_method": r["discovery_method"],
            "source_interface": r["source_interface"],
            "target_interface": r["target_interface"],
            "verification_status": r["verification_status"],
            "notes": r["notes"],
            "verified_at": wib(r["verified_at"]),
            "verified_dt": r["verified_at"],
        } for r in cur.fetchall()]

    return {"nodes": nodes, "links": links}


def save_node_position(device_id, position_x, position_y):
    """Menyimpan atau memperbarui posisi perangkat pada peta."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO topology_nodes
                   (device_id, position_x, position_y)
               VALUES (%s, %s, %s)
               ON DUPLICATE KEY UPDATE
                   position_x = VALUES(position_x),
                   position_y = VALUES(position_y)""",
            (device_id, position_x, position_y)
        )
        return cur.rowcount


def add_topology_link(
    source_device_id,
    target_device_id,
    link_type="unknown",
    source_interface=None,
    target_interface=None,
    notes=None,
):
    """Menambahkan koneksi manual antara dua perangkat."""
    if source_device_id == target_device_id:
        raise ValueError("Perangkat sumber dan tujuan tidak boleh sama.")

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id FROM topology_links
               WHERE (source_device_id = %s AND target_device_id = %s)
                  OR (source_device_id = %s AND target_device_id = %s)
               LIMIT 1""",
            (source_device_id, target_device_id,
             target_device_id, source_device_id)
        )
        if cur.fetchone():
            raise ValueError("Koneksi antara kedua perangkat sudah ada.")

        cur.execute(
            """INSERT INTO topology_links
                   (source_device_id, target_device_id,
                    link_type, link_origin, discovery_method,
                    source_interface, target_interface,
                    verification_status, notes, verified_at)
               VALUES (%s, %s, %s, 'manual', 'manual',
                       %s, %s, 'confirmed', %s, UTC_TIMESTAMP(3))""",
            (source_device_id, target_device_id, link_type,
             source_interface, target_interface, notes)
        )
        return cur.lastrowid


def update_topology_link(
    link_id,
    source_device_id,
    target_device_id,
    link_type,
    source_interface=None,
    target_interface=None,
    verification_status="confirmed",
    notes=None,
):
    """Memperbarui koneksi manual. Koneksi otomatis tidak diubah fungsi ini."""
    if source_device_id == target_device_id:
        raise ValueError("Perangkat sumber dan tujuan tidak boleh sama.")

    allowed_status = ("confirmed", "unverified", "stale")
    if verification_status not in allowed_status:
        raise ValueError("Status verifikasi tidak valid.")

    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """SELECT id FROM topology_links
               WHERE id <> %s
                 AND ((source_device_id = %s AND target_device_id = %s)
                   OR (source_device_id = %s AND target_device_id = %s))
               LIMIT 1""",
            (link_id, source_device_id, target_device_id,
             target_device_id, source_device_id)
        )
        if cur.fetchone():
            raise ValueError("Koneksi antara kedua perangkat sudah ada.")

        cur.execute(
            """UPDATE topology_links
               SET source_device_id = %s,
                   target_device_id = %s,
                   link_type = %s,
                   source_interface = %s,
                   target_interface = %s,
                   verification_status = %s,
                   notes = %s,
                   verified_at = IF(%s = 'confirmed',
                                    UTC_TIMESTAMP(3), verified_at)
               WHERE id = %s AND link_origin = 'manual'""",
            (source_device_id, target_device_id, link_type,
             source_interface, target_interface,
             verification_status, notes, verification_status, link_id)
        )
        return cur.rowcount


def delete_topology_link(link_id):
    """Menghapus koneksi manual tanpa menghapus perangkat."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """DELETE FROM topology_links
               WHERE id = %s AND link_origin = 'manual'""",
            (link_id,)
        )
        return cur.rowcount
    
def get_topology_link(link_id):
    """Satu koneksi (id dan asal saja), tanpa memuat seluruh topologi."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, link_origin FROM topology_links WHERE id = %s", (link_id,))
        return cur.fetchone()
    
# ---------- speedtest (klien ke server ONMS) ----------
def find_device_by_ip(ip):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("""SELECT d.id, d.name, d.ip_address, d.hostname, i.label
                       FROM device_interfaces i JOIN devices d ON d.id = i.device_id
                       WHERE i.ip_address = %s""", (ip,))
        return cur.fetchone()

def save_speedtest(ip, dev, user, ping, jitter, download, upload, duration, streams,
                   note=None, hostname=None, label=None):
    with connection() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO speedtest_results
               (device_id, device_name, client_ip, client_hostname, client_label, user_id, username,
                ping_ms, jitter_ms, download_mbps, upload_mbps, duration_seconds, streams, note)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (dev["id"] if dev else None, dev["name"] if dev else None, ip, hostname, label,
             user["id"], user["username"], ping, jitter, download, upload, duration, streams, note))
        return cur.lastrowid

def list_speedtests(limit=50):
    def f(v):
        return float(v) if v is not None else None
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM speedtest_results ORDER BY id DESC LIMIT %s", (limit,))
        return [{
            "time": wib(r["created_at"]), "created_dt": r["created_at"], "device_id": r["device_id"],
            "device_name": r["device_name"], "hostname": r["client_hostname"],
            "label": r["client_hostname"] or r["device_name"], "conn": LABELS.get(r["client_label"]),
            "ip": r["client_ip"], "username": r["username"],
            "ping": f(r["ping_ms"]), "jitter": f(r["jitter_ms"]),
            "down": f(r["download_mbps"]), "up": f(r["upload_mbps"]), "note": r["note"],
        } for r in cur.fetchall()]
        
# ---------- grafik availability: jendela waktu bergulir, resolusi adaptif ----------
AVAIL_WINDOWS = {            # kunci -> (panjang jendela detik, jarak antar titik detik)
    "15m": (900, 60),
    "30m": (1800, 300),     
    "1h": (3600, 300),       
    "6h": (21600, 1800),     
    "1d": (86400, 3600),    
    "7d": (604800, 28800),    
}
AVAIL_MIN_COVERAGE = 0.5     # titik dengan data di bawah 50% perangkat ditandai tidak lengkap
WIB_OFFSET = 7 * 3600

def availability_recent(window="1d"):
    secs, step = AVAIL_WINDOWS.get(window, AVAIL_WINDOWS["1d"])
    now = int(utcnow().replace(tzinfo=timezone.utc).timestamp())
    last_b = now // step
    first_b = last_b - secs // step
    start = first_b * step
    to_dt = lambda e: datetime.fromtimestamp(e, tz=timezone.utc).replace(tzinfo=None)

    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT setting_key, setting_value FROM settings "
                    "WHERE setting_key IN ('default_interval_seconds', 'stale_multiplier')")
        s = {r["setting_key"]: r["setting_value"] for r in cur.fetchall()}
        iv = int(s.get("default_interval_seconds", 300))
        mult = int(s.get("stale_multiplier", 3))

        cur.execute("SELECT id, interval_seconds FROM devices WHERE is_active = 1")
        stale = {r["id"]: (r["interval_seconds"] or iv) * mult for r in cur.fetchall()}
        n_active = max(len(stale), 1)
        if not stale:
            return {"window": window, "step_ms": step * 1000, "from_ms": start * 1000,
                    "to_ms": now * 1000, "points": []}
        lookback = max(stale.values())      # data sebelum jendela untuk "membawa maju" status terakhir

        # Satu query: pemeriksaan terakhir tiap perangkat dalam tiap bucket waktu.
        cur.execute(
            """SELECT device_id, ts, s FROM (
                   SELECT r.device_id,
                          UNIX_TIMESTAMP(r.checked_at) AS ts,
                          r.status_after AS s,
                          ROW_NUMBER() OVER (
                              PARTITION BY r.device_id, FLOOR(UNIX_TIMESTAMP(r.checked_at) / %s)
                              ORDER BY r.checked_at DESC, r.id DESC) AS rn
                   FROM check_results r
                   JOIN devices d ON d.id = r.device_id
                   WHERE d.is_active = 1
                     AND r.checked_at >= %s
                     AND r.status_after IN ('up', 'down')
               ) t WHERE rn = 1
               ORDER BY device_id, ts""",
            (step, to_dt(start - lookback)))
        obs = {}
        for r in cur.fetchall():
            obs.setdefault(r["device_id"], []).append((int(r["ts"]), r["s"]))

    idx = {d: -1 for d in obs}
    points = []
    for b in range(first_b, last_b + 1):
        bs, T = b * step, min((b + 1) * step, now)   # awal dan akhir bucket
        n = up = 0
        for d, lst in obs.items():
            i = idx[d]
            while i + 1 < len(lst) and lst[i + 1][0] <= T:
                i += 1
            idx[d] = i
            # data di dalam bucket selalu dihitung; data lebih lama hanya dibawa maju jika belum basi
            if i >= 0 and (lst[i][0] >= bs or T - lst[i][0] <= stale[d]):
                n += 1
                up += lst[i][1] == "up"
        if n == 0:
            continue                          # tidak ada data (mis. engine mati): dibiarkan kosong
        cov = min(n / n_active, 1.0)
        e = b * step
        points.append({
            "ts": e * 1000,
            "t": datetime.fromtimestamp(e + WIB_OFFSET, tz=timezone.utc).strftime("%d/%m %H:%M"),
            "pct": round(100 * up / n, 1), "up": up, "devices": n,
            "coverage": round(cov, 2), "partial": cov < AVAIL_MIN_COVERAGE,
        })
    return {"window": window, "step_ms": step * 1000,
            "from_ms": start * 1000, "to_ms": now * 1000, "points": points}
