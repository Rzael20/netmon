import csv
import io
import ipaddress
import logging
import math
import os
import secrets
import string
import re
import threading
from time import monotonic
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlencode
from functools import wraps

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for, send_from_directory)

from . import db
from . import hostlookup

log = logging.getLogger("web")
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.permanent_session_lifetime = timedelta(hours=8)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  MAX_CONTENT_LENGTH=2 * 1024 * 1024)

DEV_CORS_ORIGIN = os.getenv("DEV_CORS_ORIGIN", "")
CORS_PATHS = ("/api/v1/", "/speedtest/")

@app.after_request
def dev_cors(resp):
    """Hanya aktif bila DEV_CORS_ORIGIN diisi (pengembangan). Produksi: kosongkan."""
    origin = request.headers.get("Origin", "")
    if DEV_CORS_ORIGIN and origin == DEV_CORS_ORIGIN and request.path.startswith(CORS_PATHS):
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Credentials"] = "true"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type, X-CSRF-Token, X-ST-Token"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        resp.headers["Vary"] = "Origin"
    return resp

ph = PasswordHasher()
MAX_FAILS, LOCK_MINUTES = 5, 15
TYPES = ["Router", "Switch", "Access Point", "Server", "Firewall", "Client PC", "Other"]
TYPE_MAP = {t.lower(): t for t in TYPES}
PER_PAGE = 20

# ---------- CSRF ----------
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]

app.jinja_env.globals["csrf_token"] = csrf_token

@app.before_request
def check_csrf():
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        sent = request.form.get("csrf") or request.headers.get("X-CSRF-Token") or ""
        if not secrets.compare_digest(sent, session.get("csrf", "")):
            abort(400, "CSRF token tidak valid")

# ---------- util ----------
def audit(action, result, user=None, username=None, **kw):
    try:
        db.audit(action, result,
                 user_id=user["id"] if user else None,
                 username=username or (user["username"] if user else None),
                 client_ip=request.remote_addr, **kw)
    except Exception:
        log.exception("Gagal menulis audit log")

def verify(hashed, password):
    try:
        return ph.verify(hashed, password)
    except (VerifyMismatchError, InvalidHashError):
        return False

def login_required(*roles):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            uid = session.get("uid")
            user = db.get_user(uid) if uid else None
            if not user or not user["is_active"]:
                session.clear()
                if request.path.startswith("/api/"):
                    return jsonify(error="unauthorized"), 401
                return redirect(url_for("login"))
            if roles and user["role"] not in roles:
                abort(403)
            g.user = user
            return fn(*a, **kw)
        return wrapper
    return deco

# ---------- pengguna, akun, audit ----------
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
ROLES = ["admin", "operator", "viewer"]
MIN_PW = 12

def check_password(pw, pw2):
    if len(pw) < MIN_PW:
        return f"Password minimal {MIN_PW} karakter."
    if pw != pw2:
        return "Kedua password tidak sama."
    return None

# ---------- detail perangkat, riwayat pemeriksaan, riwayat insiden ----------
def _day(s):
    try:
        return datetime.strptime(s, "%Y-%m-%d").date()
    except ValueError:
        return None

def _utc_start(d):
    """Awal hari WIB -> UTC."""
    return datetime.combine(d, time.min, tzinfo=db.WIB).astimezone(timezone.utc).replace(tzinfo=None)

def _date_range(default_yesterday=False):
    a = request.args
    d1, d2 = _day(a.get("from", "")), _day(a.get("to", ""))
    if default_yesterday and "from" not in a and "to" not in a:
        d1 = datetime.now(db.WIB).date() - timedelta(days=1)  # kunjungan pertama: 24 jam terakhir
    since = _utc_start(d1) if d1 else None
    until = _utc_start(d2 + timedelta(days=1)) if d2 else None
    return since, until, (d1.isoformat() if d1 else ""), (d2.isoformat() if d2 else "")

# ---------- settings ----------
SETTING_GROUPS = [
    ("monitoring", "Monitoring Configuration",
     "Aturan pemeriksaan. Engine membaca perubahan dalam sekitar 1 menit."),
    ("retention", "Data Retention",
     "Pemeriksaan detail yang lebih tua dari batas ini diringkas per hari lalu dihapus (job harian pukul 02.00 WIB)."),
]
SETTING_SPECS = [
    ("default_interval_seconds", "Interval pemeriksaan default (detik)", 30, 3600,
     "Dipakai perangkat yang tidak punya interval sendiri.", "monitoring"),
    ("down_threshold", "Ambang DOWN (kegagalan berturut-turut)", 1, 10,
     "Makin kecil makin cepat terdeteksi, tapi makin rawan alarm palsu.", "monitoring"),
    ("retry_interval_seconds", "Interval ulang saat gagal (detik)", 10, 600,
     "Setelah satu pemeriksaan gagal, diulang dengan jeda ini sampai ambang DOWN tercapai.", "monitoring"),
    ("down_recheck_seconds", "Interval saat DOWN (detik, 0 = interval normal)", 0, 3600,
     "Seberapa sering perangkat DOWN diperiksa agar pemulihan cepat terdeteksi.", "monitoring"),
    ("ping_count", "Jumlah paket per pemeriksaan", 1, 10,
     "Packet loss dihitung dari jumlah paket ini.", "monitoring"),
    ("ping_timeout_ms", "Timeout per paket (ms)", 500, 10000,
     "Batas tunggu balasan satu paket.", "monitoring"),
    ("max_concurrency", "Pemeriksaan bersamaan maksimum", 1, 200,
     "Perubahan baru berlaku setelah engine di-restart.", "monitoring"),
    ("heartbeat_stale_seconds", "Batas engine dianggap mati (detik)", 60, 900,
     "Jika engine tidak mengirim heartbeat selama ini, status perangkat menjadi UNKNOWN.", "monitoring"),
    ("stale_multiplier", "Data dianggap basi (kelipatan interval)", 2, 20,
     "Perangkat tanpa pemeriksaan selama kelipatan interval ini menjadi UNKNOWN.", "monitoring"),
    ("detail_retention_days", "Simpan data pemeriksaan detail (hari)", 7, 730,
     "Ringkasan harian tetap disimpan.", "retention"),
    ("identity_refresh_hours", "Deteksi ulang hostname dan MAC (jam, 0 = hanya sekali)", 0, 168,
     "0: dideteksi satu kali saat perangkat ditambahkan. Isi jam untuk deteksi ulang berkala, "
     "berguna untuk menangkap MAC yang berubah.", "monitoring"),
]

# ---------- pemeriksaan manual ----------
def _int_list(v, limit=1000):
    if not isinstance(v, list) or not v or len(v) > limit:
        raise ValueError
    return [int(x) for x in v]

# ---------- validasi perangkat ----------
LABELS = db.LABELS
MAX_IFACES = 6

def _clean_label(v):
    return {"ethernet": "ethernet", "lan": "ethernet", "kabel": "ethernet",
            "wifi": "wifi", "wi-fi": "wifi", "wlan": "wifi",
            "other": "other", "lainnya": "other"}.get((v or "").strip().lower())

def _interface_rows(src, legacy=True):
    """Daftar alamat mentah dari JSON (interfaces), form (if_*), atau kolom tunggal lama.
    None = sumber tidak memuat informasi alamat."""
    if hasattr(src, "get") and isinstance(src.get("interfaces"), list):
        return [r for r in src["interfaces"] if isinstance(r, dict)]
    if hasattr(src, "getlist") and "if_ip" in src:
        cols = {k: src.getlist(k) for k in ("if_id", "if_label", "if_ip", "if_mac", "if_method", "if_port")}
        at = lambda k, i: cols[k][i] if i < len(cols[k]) else ""
        return [{"id": at("if_id", i), "label": at("if_label", i), "ip_address": at("if_ip", i),
                 "mac_address": at("if_mac", i), "check_method": at("if_method", i),
                 "tcp_port": at("if_port", i)} for i in range(len(cols["if_ip"]))]
    if legacy and src.get("ip_address"):      # kolom tunggal (hanya untuk perangkat baru)
        return [{"label": src.get("label"), "ip_address": src.get("ip_address"),
                 "mac_address": src.get("mac_address"), "check_method": src.get("check_method"),
                 "tcp_port": src.get("tcp_port")}]
    return None

def parse_interfaces(rows, existing_ifaces):
    old = {i["id"]: i for i in existing_ifaces}
    kept = [r for n, r in enumerate(rows)
            if n == 0 or str(r.get("ip_address") or "").strip() or str(r.get("mac_address") or "").strip()]
    if not kept:
        return [], [], "Minimal satu alamat IP wajib diisi."
    if len(kept) > MAX_IFACES:
        return [], [], f"Maksimal {MAX_IFACES} alamat per perangkat."
    out, row_errs, seen = [], [], set()
    for r in kept:
        e = []
        try:
            rid = int(r.get("id") or 0) or None
        except (TypeError, ValueError):
            rid = None
        if rid not in old:
            rid = None
        raw_label = str(r.get("label") or "").strip()
        label = _clean_label(raw_label)
        if raw_label and label is None:
            e.append("Label harus Ethernet, Wi-Fi, atau Lainnya.")
        ip = str(r.get("ip_address") or "").strip()
        try:
            ip = str(ipaddress.IPv4Address(ip))
            if ip in seen:
                e.append("IP dipakai dua kali di form ini.")
            seen.add(ip)
        except ValueError:
            e.append("Alamat IPv4 tidak valid.")
        mac, raw = None, str(r.get("mac_address") or "").strip()
        if raw:
            h = raw.replace(":", "").replace("-", "")
            if len(h) == 12 and all(c in string.hexdigits for c in h):
                mac = ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()
            else:
                e.append("Format MAC tidak valid (contoh AA:BB:CC:DD:EE:FF).")
        if mac is None:
            mac_source = None
        elif rid and old[rid]["mac_address"] == mac:
            mac_source = old[rid]["mac_source"] or "manual"    # tidak diubah: sumber tetap
        else:
            mac_source = "manual"
        method = str(r.get("check_method") or "auto").strip().lower()
        if method not in ("auto", "icmp", "tcp", "arp"):
            e.append("Metode harus auto, icmp, tcp, atau arp.")
            method = "auto"
        port, raw_port = None, str(r.get("tcp_port") or "").strip()
        if method in ("tcp", "auto") and (raw_port or method == "tcp"):
            try:
                port = int(raw_port)
                if not 1 <= port <= 65535:
                    raise ValueError
            except ValueError:
                port = None
                e.append("Port TCP harus 1–65535" + (" (wajib untuk metode TCP)." if method == "tcp" else "."))
        out.append({"id": rid, "label": label, "ip_address": ip, "mac_address": mac,
                    "mac_source": mac_source, "check_method": method, "tcp_port": port})
        row_errs.append(" ".join(e) or None)
    return out, row_errs, None

def parse_device(src, is_admin, existing=None):
    err, d = {}, {}
    d["name"] = (src.get("name") or "").strip()
    if not d["name"] or len(d["name"]) > 100:
        err["name"] = "Nama wajib diisi (maksimal 100 karakter)."

    d["device_type"] = (src.get("device_type") or "").strip()
    if d["device_type"] not in TYPES:
        err["device_type"] = "Pilih tipe perangkat: " + ", ".join(TYPES) + "."

    v = (src.get("description") or "").strip()
    if len(v) > 3000:
        err["description"] = "Maksimal 3000 karakter."
    d["description"] = v or None

    loc = " ".join((src.get("location") or "").split())
    d["location"] = None
    if loc:
        known = db.location_map().get(loc.lower())
        if known is None:
            err["location"] = "Lokasi tidak ada dalam daftar. Pilih salah satu atau tambahkan lewat Other."
        else:
            d["location"] = known
            
    dep = " ".join((src.get("department") or "").split())
    d["department"] = None
    if dep:
        known = db.department_map().get(dep.lower())
        if known is None:
            err["department"] = "Departemen tidak ada dalam daftar. Pilih salah satu atau tambahkan lewat Other."
        else:
            d["department"] = known

    host = (src.get("hostname") or "").strip()
    if len(host) > 255:
        err["hostname"] = "Maksimal 255 karakter."
    d["hostname"] = host or None
    if d["hostname"] is None:
        d["hostname_source"] = None
    elif existing and existing["hostname"] == d["hostname"]:
        d["hostname_source"] = existing["hostname_source"] or "manual"   # tidak diubah: sumber tetap
    else:
        d["hostname_source"] = "manual"

    if is_admin:
        iv = (src.get("interval_seconds") or "").strip()
        d["interval_seconds"] = None
        if iv:
            try:
                d["interval_seconds"] = int(iv)
                if not 60 <= d["interval_seconds"] <= 86400:
                    raise ValueError
            except ValueError:
                d["interval_seconds"] = None
                err["interval_seconds"] = "Isi angka 60–86400 detik, atau kosongkan untuk default."
    else:
        d["interval_seconds"] = existing["interval_seconds"] if existing else None

    d["is_active"] = 1 if src.get("is_active") in ("1", "on", 1) else 0

    rows = _interface_rows(src, legacy=existing is None)
    if rows is None:
        d["interfaces"] = None                       # alamat tidak disentuh (mis. dari modal peta)
        if existing is None:
            err["interfaces"] = "Minimal satu alamat IP wajib diisi."
    else:
        old_ifaces = db.get_interfaces(existing["id"]) if existing else []
        ifaces, row_errs, general = parse_interfaces(rows, old_ifaces)
        if general:
            err["interfaces"] = general
        if any(row_errs):
            err["iface_rows"] = row_errs
        d["interfaces"] = ifaces
        if ifaces:                                    # cermin alamat utama ke kolom perangkat
            p = ifaces[0]
            d.update(ip_address=p["ip_address"], mac_address=p["mac_address"], mac_source=p["mac_source"],
                     check_method=p["check_method"], tcp_port=p["tcp_port"])
    return d, err

def _err_text(errs):
    parts = []
    for v in errs.values():
        if isinstance(v, list):
            parts += [x for x in v if x]
        elif v:
            parts.append(str(v))
    return "; ".join(parts)

# ---------- impor CSV ----------
def run_import(text):
    first = text.splitlines()[0] if text.strip() else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    names = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    reader.fieldnames = names
    if "name" not in names or not any(c in names for c in ("ip", "ethernet_ip", "wifi_ip")):
        return {"error": "Kolom wajib tidak ditemukan: name dan minimal satu dari ip, ethernet_ip, wifi_ip."}
    is_admin = g.user["role"] == "admin"
    out, ok = [], 0
    for n, row in enumerate(reader, start=2):
        if n > 1001:
            out.append((n, "", "Dilewati: maksimal 1000 baris per impor."))
            break
        ptype = (row.get("type") or "Other").strip()
        method, port = (row.get("check_method") or "auto"), (row.get("port") or "")
        ifrows = []
        if (row.get("ip") or "").strip():
            ifrows.append({"label": row.get("label") or "", "ip_address": row["ip"],
                           "mac_address": row.get("mac") or "", "check_method": method, "tcp_port": port})
        for lab in ("ethernet", "wifi"):
            if (row.get(lab + "_ip") or "").strip():
                ifrows.append({"label": lab, "ip_address": row[lab + "_ip"],
                               "mac_address": row.get(lab + "_mac") or "", "check_method": method,
                               "tcp_port": port})
        src = {"name": row.get("name") or "", "interfaces": ifrows,
               "device_type": TYPE_MAP.get(ptype.lower(), ptype),
               "hostname": row.get("hostname") or "",
               "location": row.get("location") or "", "department": row.get("department") or "","description": row.get("description") or "",
               "interval_seconds": row.get("interval") or "", "is_active": "1"}
        shown_ip = ", ".join(r["ip_address"] for r in ifrows)
        data, errs = parse_device(src, is_admin)
        if not errs:
            try:
                db.create_device(data)
                ok += 1
                out.append((n, shown_ip, "Berhasil"))
                continue
            except db.DuplicateIP as e:
                errs["interfaces"] = f"IP {e.args[0] if e.args else ''} sudah terdaftar"
        out.append((n, shown_ip, "Ditolak: " + _err_text(errs)))
    audit("device.import", "success", g.user, object_type="device",
          details={"ok": ok, "rejected": len(out) - ok})
    return {"rows": out, "ok": ok, "failed": len(out) - ok}

def _topology_json():
    return request.get_json(silent=True) or {}

def _topology_int(value):
    if isinstance(value, bool):
        raise ValueError
    result = int(value)
    if result <= 0:
        raise ValueError
    return result

def _topology_text(value, max_length, field, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} harus berupa teks.")
    value = value.strip()
    if required and not value:
        raise ValueError(f"{field} wajib diisi.")
    if len(value) > max_length:
        raise ValueError(f"{field} maksimal {max_length} karakter.")
    return value or None

# ---------- Speedtest (browser klien ke server ONMS) ----------
ST_DURATION, ST_STREAMS, ST_PINGS = 8, 4, 15   # detik per arah, koneksi paralel, jumlah ping
ST_MAX_SECONDS = 90                            # batas hidup satu sesi tes
_ST_BLOCK = os.urandom(256 * 1024)             # blok acak dipakai ulang (tanpa baca disk)
_st_lock = threading.Lock()
_st_state = {"active": None}                   # satu tes pada satu waktu

def _client_ip():
    ip = request.remote_addr or ""
    return ip[7:] if ip.lower().startswith("::ffff:") else ip

def _st_valid(token, ip):
    a = _st_state["active"]
    return bool(a and token and ip == a["ip"] and monotonic() < a["until"]
                and secrets.compare_digest(token.encode(), a["token"].encode()))

def _st_release(token):
    with _st_lock:
        a = _st_state["active"]
        if a and secrets.compare_digest(str(token).encode(), a["token"].encode()):
            _st_state["active"] = None

def _num(v, low, high):
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
            or not low <= v <= high:
        raise ValueError
    return round(float(v), 2)

# Tiga endpoint di bawah sengaja tidak memakai login_required (tanpa query database per request,
# agar ping tidak terdistorsi); keamanannya lewat token sesi tes dari /api/speedtest/start.
@app.route("/speedtest/ping")
def speedtest_ping():
    if not _st_valid(request.headers.get("X-ST-Token", ""), _client_ip()):
        return Response(status=403)
    return Response(status=204, headers={"Cache-Control": "no-store"})

@app.route("/speedtest/download")
def speedtest_download():
    token, ip = request.headers.get("X-ST-Token", ""), _client_ip()
    if not _st_valid(token, ip):
        return Response(status=403)

    def gen():
        end = monotonic() + ST_DURATION + 5
        while monotonic() < end and _st_valid(token, ip):
            yield _ST_BLOCK

    return Response(gen(), mimetype="application/octet-stream",
                    headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

@app.route("/speedtest/upload", methods=["POST"])
def speedtest_upload():
    if not _st_valid(request.headers.get("X-ST-Token", ""), _client_ip()):
        return Response(status=403)
    total = 0
    while True:
        chunk = request.stream.read(65536)
        if not chunk:
            break
        total += len(chunk)
    return jsonify(bytes=total)

from types import SimpleNamespace
from . import api_v1

FRONTEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "frontend")

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def frontend(path):
    """Menyajikan hasil build Flutter. Rute Flutter memakai '#', jadi server cukup menyajikan file statis."""
    if path.startswith(("api/", "speedtest/")):
        abort(404)
    if path and os.path.isfile(os.path.join(FRONTEND_DIR, path)):
        return send_from_directory(FRONTEND_DIR, path)
    return send_from_directory(FRONTEND_DIR, "index.html")

app.register_blueprint(api_v1.create_blueprint(app, SimpleNamespace(
    audit=audit, verify=verify, ph=ph, check_password=check_password,
    csrf_token=csrf_token, MAX_FAILS=MAX_FAILS, LOCK_MINUTES=LOCK_MINUTES,
    TYPES=TYPES, ROLES=ROLES, LABELS=LABELS, MAX_IFACES=MAX_IFACES,
    parse_device=parse_device, run_import=run_import,
    USERNAME_RE=USERNAME_RE, SETTING_SPECS=SETTING_SPECS, SETTING_GROUPS=SETTING_GROUPS,
    hostlookup=hostlookup, st_lock=_st_lock, st_state=_st_state, st_valid=_st_valid,
    st_release=_st_release, client_ip=_client_ip, num=_num,
    ST_DURATION=ST_DURATION, ST_STREAMS=ST_STREAMS, ST_PINGS=ST_PINGS,
    ST_MAX_SECONDS=ST_MAX_SECONDS)))

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host=os.getenv("WEB_HOST", "127.0.0.1"), port=5000, threaded=True)