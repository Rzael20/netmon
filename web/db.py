import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pymysql
from dotenv import load_dotenv
from pymysql.cursors import DictCursor

load_dotenv()
WIB = ZoneInfo("Asia/Jakarta")

class DuplicateIP(Exception):
    pass

def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def _w(dt):
    return dt.replace(tzinfo=timezone.utc).astimezone(WIB)

def wib(dt):
    return _w(dt).strftime("%d-%m-%Y %H:%M:%S") if dt else None

def wib_short(dt):
    return _w(dt).strftime("%d-%m %H:%M") if dt else None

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
    engine = {"stale": engine_stale, "last_beat_at": wib(hb["last_beat_at"]) if hb else None}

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
            "description": r["description"] or "", "mac_address": r["mac_address"],
            "check_method": r["check_method"], "last_method": r["last_method"],
            "status": eff,
            "latency_ms": float(r["last_latency_ms"]) if r["last_latency_ms"] is not None else None,
            "packet_loss": r["last_packet_loss"],
            "last_check_at": wib_short(r["last_check_at"]),
            "last_connect_at": wib_short(r["last_connect_at"]),
        })
    summary["total"] = len(devices)
    return engine, devices, summary

def list_devices():
    with connection() as conn, conn.cursor() as cur:
        return _overview(cur)

def dashboard_data():
    with connection() as conn, conn.cursor() as cur:
        engine, devices, summary = _overview(cur)

        cur.execute(
            """SELECT DATE_FORMAT(checked_at, '%Y-%m-%d %H:00:00') AS h,
                      100 * SUM(success) / COUNT(*) AS pct
               FROM check_results
               WHERE checked_at >= UTC_TIMESTAMP() - INTERVAL 24 HOUR
               GROUP BY h ORDER BY h""")
        availability = [{
            "t": _w(datetime.strptime(r["h"], "%Y-%m-%d %H:%M:%S")).strftime("%H:%M"),
            "pct": round(float(r["pct"]), 1)} for r in cur.fetchall()]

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

# ---------- CRUD perangkat ----------
FIELDS = ["name", "ip_address", "device_type", "location", "description",
          "mac_address", "check_method", "tcp_port", "interval_seconds", "is_active"]

def get_device(did):
    with connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM devices WHERE id = %s", (did,))
        return cur.fetchone()

def _is_dup(e):
    return bool(e.args) and e.args[0] == 1062

def create_device(d):
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO devices ({', '.join(FIELDS)}) VALUES ({', '.join(['%s'] * len(FIELDS))})",
                [d[f] for f in FIELDS])
            return cur.lastrowid
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateIP()
        raise

def _close_open_incident(cur, did, note):
    cur.execute(
        """UPDATE incidents
           SET recovered_at = UTC_TIMESTAMP(3),
               duration_seconds = TIMESTAMPDIFF(SECOND, first_failure_at, UTC_TIMESTAMP(3)),
               note = %s
           WHERE device_id = %s AND recovered_at IS NULL""", (note, did))

def update_device(did, d):
    """Mengembalikan dict perubahan, atau None jika perangkat tidak ada."""
    try:
        with connection() as conn, conn.cursor() as cur:
            cur.execute("SELECT * FROM devices WHERE id = %s FOR UPDATE", (did,))
            old = cur.fetchone()
            if old is None:
                return None
            changes = {f: [old[f], d[f]] for f in FIELDS if old[f] != d[f]}
            reset = bool({"ip_address", "check_method", "tcp_port", "is_active"} & set(changes))
            if reset:
                note = ("Perangkat dinonaktifkan" if "is_active" in changes and not d["is_active"]
                        else "Konfigurasi perangkat diubah")
                _close_open_incident(cur, did, note)
            extra = ", status='unknown', consecutive_failures=0, next_check_at=NULL" if reset else ""
            cur.execute(
                f"UPDATE devices SET {', '.join(f + '=%s' for f in FIELDS)}{extra} WHERE id = %s",
                [d[f] for f in FIELDS] + [did])
            return changes
    except pymysql.err.IntegrityError as e:
        if _is_dup(e):
            raise DuplicateIP()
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
                       (last_check_at IS NOT NULL AND last_check_at >= %s) AS done
                FROM devices WHERE id IN ({marks})""", [since] + ids)
        devs = [{
            "id": r["id"], "name": r["name"], "ip_address": r["ip_address"], "status": r["status"],
            "latency_ms": float(r["last_latency_ms"]) if r["last_latency_ms"] is not None else None,
            "packet_loss": r["last_packet_loss"], "failures": r["consecutive_failures"],
            "done": bool(r["done"]), "last_check_at": wib_short(r["last_check_at"]),
        } for r in cur.fetchall()]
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