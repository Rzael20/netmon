import secrets
from time import monotonic
import json
import math
from datetime import datetime, time, timedelta, timezone
"""API JSON v1. Dipasang dari web/app.py lewat create_blueprint()."""
import logging
from functools import wraps
import io
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from flask import Blueprint, Response, g, jsonify, request, session

from . import db

log = logging.getLogger("web.api_v1")

ERROR_NAMES = {400: "bad_request", 401: "unauthorized", 403: "forbidden", 404: "not_found",
               405: "method_not_allowed", 413: "too_large", 500: "server_error"}


def err(code, message, status, fields=None):
    payload = {"code": code, "message": message}
    if fields:
        payload["fields"] = fields
    return jsonify(error=payload), status


def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def user_json(u):
    return {"id": u["id"], "username": u["username"],
            "full_name": u["full_name"], "role": u["role"]}

STATUSES = ("up", "down", "unknown", "maintenance")


def fnum(v):
    return float(v) if v is not None else None


def engine_json(e):
    return {"stale": e["stale"], "last_beat_at": db.iso(e["last_beat_dt"])}


def iface_json(i):
    return {"id": i["id"], "label": i["label"], "label_text": i["label_text"],
            "is_primary": i["is_primary"], "ip_address": i["ip_address"],
            "mac_address": i["mac_address"], "mac_source": i["mac_source"],
            "mac_observed": i["mac_observed"], "mac_mismatch": i["mac_mismatch"],
            "check_method": i["check_method"], "tcp_port": i["tcp_port"],
            "status": i["status"], "latency_ms": i["latency_ms"], "active": i["active"],
            "last_check_at": db.iso(i["last_check_dt"])}


def device_json(dev):
    keys = ("id", "name", "hostname", "hostname_source", "ip_address", "display_ip",
            "device_type", "location", "department", "description", "mac_address", "mac_source",
            "mac_observed", "mac_mismatch", "check_method", "last_method", "tcp_port",
            "effective_interval", "interval_seconds", "status", "latency_ms", "packet_loss", "active_via")
    out = {k: dev.get(k) for k in keys}
    out["is_active"] = bool(dev["is_active"])
    out["last_check_at"] = db.iso(dev["last_check_dt"])
    out["last_connect_at"] = db.iso(dev["last_connect_dt"])
    out["interfaces"] = [iface_json(i) for i in dev["interfaces"]]
    return out

TEXT_FIELDS = ("name", "hostname", "device_type", "location", "department", "description", "interval_seconds")

CSV_TEMPLATE = (
    "name,type,location,department,description,check_method,port,interval,ethernet_ip,ethernet_mac,wifi_ip,wifi_mac\n"
    "Main Router,Router,Unit 1,IT,Router utama,icmp,,,192.168.1.1,,,\n"
    "Office PC 01,Client PC,Unit 1,Finance Accounting,PC staf,auto,445,,192.168.6.11,AA:BB:CC:DD:EE:01,"
    "192.168.6.111,AA:BB:CC:DD:EE:02\n")


def device_body():
    """Body JSON perangkat -> kamus yang aman dipakai parse_device.
    parse_device memanggil .strip(), jadi angka JSON (mis. interval 300) diubah ke teks."""
    out = dict(body())
    for k in TEXT_FIELDS:
        v = out.get(k)
        if v is not None and not isinstance(v, str):
            out[k] = str(v)
    return out

def int_arg(name, errors):
    raw = request.args.get(name, "").strip()
    if not raw:
        return None
    v = request.args.get(name, type=int)
    if v is None:
        errors[name] = "Harus berupa angka."
    return v


def parse_range(errors):
    """?from=YYYY-MM-DD&to=YYYY-MM-DD (tanggal WIB) -> (since_utc, until_utc)."""
    days = {}
    for key in ("from", "to"):
        raw = request.args.get(key, "").strip()
        days[key] = None
        if raw:
            try:
                days[key] = datetime.strptime(raw, "%Y-%m-%d").date()
            except ValueError:
                errors[key] = "Format harus YYYY-MM-DD."
    if errors:
        return None, None
    if days["from"] and days["to"] and days["from"] > days["to"]:
        errors["from"] = "Tanggal awal tidak boleh setelah tanggal akhir."
        return None, None

    def utc_start(day):
        return datetime.combine(day, time.min, tzinfo=db.WIB).astimezone(timezone.utc).replace(tzinfo=None)

    since = utc_start(days["from"]) if days["from"] else None
    until = utc_start(days["to"] + timedelta(days=1)) if days["to"] else None
    return since, until


def page_args(default_per_page, max_per_page):
    a = request.args
    per_page = min(max(a.get("per_page", default_per_page, type=int), 1), max_per_page)
    return max(a.get("page", 1, type=int), 1), per_page

def id_list(v, limit=1000):
    """Daftar id bilangan bulat, atau None bila bentuknya salah."""
    if not isinstance(v, list) or not v or len(v) > limit:
        return None
    if any(isinstance(x, bool) or not isinstance(x, int) for x in v):
        return None
    return v

def check_json(r):
    return {"checked_at": db.iso(r["checked_dt"]), "device_id": r["device_id"],
            "device_name": r["name"], "ip": r["ip"], "label": r["label_text"],
            "relevant": r["relevant"], "kind": r["kind"], "method": r["method"],
            "ok": r["ok"], "latency_ms": r["latency_ms"], "packet_loss": r["loss"],
            "status": r["status"]}


def incident_json(r):
    secs = r["seconds"]
    return {"id": r["id"], "device_id": r["device_id"], "device_name": r["device_name"],
            "device_ip": r["device_ip"], "first_failure_at": db.iso(r["started_dt"]),
            "down_confirmed_at": db.iso(r["confirmed_dt"]),
            "recovered_at": db.iso(r["resolved_dt"]), "open": r["open"],
            "duration_seconds": None if r["open"] or secs is None else int(secs),
            "note": r["note"]}

LINK_TYPES = ("auto", "fiber", "trunk", "ethernet", "wireless", "unknown")
VERIFY_STATUSES = ("confirmed", "unverified", "stale")


def node_json(n):
    return {"id": n["id"], "name": n["name"], "hostname": n["hostname"],
            "ip_address": n["ip_address"], "display_ip": n["display_ip"],
            "device_type": n["device_type"], "location": n["location"],
            "mac_address": n["mac_address"], "interfaces": n["interfaces"],
            "status": n["status"], "is_active": n["is_active"],
            "last_check_at": db.iso(n["last_check_dt"]),
            "position_x": n["position_x"], "position_y": n["position_y"]}


def link_json(k):
    return {"id": k["id"], "source_device_id": k["source_device_id"],
            "target_device_id": k["target_device_id"], "link_type": k["link_type"],
            "link_types": k["link_types"], "link_status": k["link_status"],
            "link_origin": k["link_origin"], "discovery_method": k["discovery_method"],
            "source_interface": k["source_interface"], "target_interface": k["target_interface"],
            "verification_status": k["verification_status"], "notes": k["notes"],
            "verified_at": db.iso(k["verified_dt"])}


def id_field(data, key, label, errors):
    v = data.get(key)
    if isinstance(v, bool) or not isinstance(v, int) or v <= 0:
        errors[key] = f"{label} tidak valid."
        return None
    return v


def text_field(data, key, max_len, label, errors):
    v = data.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        errors[key] = f"{label} harus berupa teks."
        return None
    v = v.strip()
    if len(v) > max_len:
        errors[key] = f"{label} maksimal {max_len} karakter."
    return v or None


def parse_link(data, creating):
    errors = {}
    src = id_field(data, "source_device_id", "Perangkat sumber", errors)
    dst = id_field(data, "target_device_id", "Perangkat tujuan", errors)
    link_type = data.get("link_type", "unknown" if creating else None)
    if link_type not in LINK_TYPES:
        errors["link_type"] = "Pilih: " + ", ".join(LINK_TYPES)
    src_if = text_field(data, "source_interface", 100, "Interface sumber", errors)
    dst_if = text_field(data, "target_interface", 100, "Interface tujuan", errors)
    notes = text_field(data, "notes", 2000, "Catatan", errors)
    status = data.get("verification_status", "confirmed")
    if status not in VERIFY_STATUSES:
        errors["verification_status"] = "Pilih: " + ", ".join(VERIFY_STATUSES)
    if src and dst and src == dst:
        errors["target_device_id"] = "Perangkat sumber dan tujuan tidak boleh sama."
    if not errors:
        for key, did in (("source_device_id", src), ("target_device_id", dst)):
            if db.get_device(did) is None:
                errors[key] = "Perangkat tidak ditemukan."
    return errors, {"src": src, "dst": dst, "link_type": link_type, "src_if": src_if,
                    "dst_if": dst_if, "notes": notes, "status": status}
    
RESTART_KEYS = ("max_concurrency",)


def parse_details(v):
    if v is None:
        return None
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return v


def account_json(u):
    return {"id": u["id"], "username": u["username"], "full_name": u["full_name"],
            "role": u["role"], "is_active": bool(u["is_active"]), "locked": u["locked"],
            "last_login_at": db.iso(u["last_login_at"]), "created_at": db.iso(u["created_at"])}


def full_name_field(data, errors, default=None):
    if "full_name" not in data:
        return default
    v = data["full_name"]
    if v is None:
        return None
    if not isinstance(v, str):
        errors["full_name"] = "Harus berupa teks."
        return None
    v = v.strip()
    if len(v) > 100:
        errors["full_name"] = "Maksimal 100 karakter."
    return v or None


def spec_json(s):
    key, label, lo, hi, help_text, group = s
    return {"key": key, "label": label, "min": lo, "max": hi, "help": help_text,
            "group": group, "requires_restart": key in RESTART_KEYS} 
    
def speedtest_json(r):
    return {"created_at": db.iso(r["created_dt"]), "device_id": r["device_id"],
            "device_name": r["device_name"], "hostname": r["hostname"],
            "connection": r["conn"], "ip": r["ip"], "username": r["username"],
            "ping_ms": r["ping"], "jitter_ms": r["jitter"],
            "download_mbps": r["down"], "upload_mbps": r["up"], "note": r["note"]}   

def filter_devices(devs, q, st, tp, loc="", dep=""):
    """Dipakai bersama oleh daftar perangkat dan export, supaya hasilnya selalu sama."""
    ql = q.lower()
    return [x for x in devs
            if (not st or x["status"] == st) and (not tp or x["device_type"] == tp)
            and (not loc or (x["location"] or "") == loc)
            and (not dep or (x.get("department") or "") == dep)
            and (not ql or ql in " ".join([x["name"], x["hostname"] or "", x["ip_address"],
                                           x["device_type"], x["location"] or "",
                                           x.get("department") or "", x["all_ips"],
                                           x["all_macs"]]).lower())]


_XLSX_STATUS = {"up": "UP", "down": "DOWN", "unknown": "UNKNOWN", "maintenance": "Nonaktif"}

def _by_label(x, label):
    return [i for i in x["interfaces"] if i["label"] == label]

def _join(lst, k):
    return "\n".join(i[k] or "" for i in lst) or None

def _wib_str(dt):
    if not dt:
        return None
    if dt.tzinfo is None:                       # waktu di database disimpan sebagai UTC
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(db.WIB).strftime("%d-%m-%Y %H:%M:%S")

XLSX_COLUMNS = {
    "name": ("Device Name", 24, lambda x: x["name"]),
    "hostname": ("Hostname", 22, lambda x: x["hostname"]),
    "device_type": ("Device Type", 14, lambda x: x["device_type"]),
    "location": ("Location", 18, lambda x: x["location"] or None),
    "department": ("Department", 22, lambda x: x.get("department") or None),
    "description": ("Description", 30, lambda x: x["description"] or None),
    "eth_ip": ("Ethernet IP", 16, lambda x: _join(_by_label(x, "ethernet"), "ip_address")),
    "eth_mac": ("Ethernet MAC", 19, lambda x: _join(_by_label(x, "ethernet"), "mac_address")),
    "wifi_ip": ("Wi-Fi IP", 16, lambda x: _join(_by_label(x, "wifi"), "ip_address")),
    "wifi_mac": ("Wi-Fi MAC", 19, lambda x: _join(_by_label(x, "wifi"), "mac_address")),
    "other": ("Alamat Lain", 28, lambda x: "\n".join(
        f'{i["ip_address"]} ({i["mac_address"] or "-"})'
        for i in x["interfaces"] if i["label"] not in ("ethernet", "wifi")) or None),
    "status": ("Status", 12, lambda x: _XLSX_STATUS.get(x["status"], x["status"])),
    "check_method": ("Check Method", 13, lambda x: (x["check_method"] or "").upper()),
    "latency": ("Latency (ms)", 12, lambda x: x["latency_ms"]),
    "packet_loss": ("Packet Loss (%)", 14, lambda x: x["packet_loss"]),
    "interval": ("Interval (detik)", 15, lambda x: x["effective_interval"]),
    "active": ("Monitoring Aktif", 15, lambda x: "Ya" if x["is_active"] else "Tidak"),
    "last_check": ("Last Check (WIB)", 20, lambda x: _wib_str(x["last_check_dt"])),
    "last_connect": ("Last Connect (WIB)", 20, lambda x: _wib_str(x["last_connect_dt"])),
}

def build_devices_xlsx(rows, keys) -> bytes:
    cols = [(k, *XLSX_COLUMNS[k]) for k in XLSX_COLUMNS if k in keys]   # urutan tetap
    wb = Workbook()
    ws = wb.active
    ws.title = "Devices"
    ws.append([c[1] for c in cols])
    fill = PatternFill("solid", fgColor="0F2742")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(vertical="center")
    for x in rows:
        ws.append([c[3](x) for c in cols])
    for n, c in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(n)].width = c[2]
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
            if isinstance(c.value, str) and c.value.startswith("="):
                c.data_type = "s"          # cegah formula injection
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
    
def create_blueprint(app, d):
    """d: objek dengan audit, verify, ph, check_password, csrf_token,
    MAX_FAILS, LOCK_MINUTES, TYPES, ROLES, LABELS, MAX_IFACES."""
    bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

    # ---------- error handler JSON (hanya untuk /api/v1/) ----------
    def json_error(e):
        if not request.path.startswith("/api/v1/"):
            return e                       # halaman HTML tetap memakai tampilan bawaan
        code = getattr(e, "code", 500) or 500
        desc = str(getattr(e, "description", "") or "")
        name = "csrf" if code == 400 and "CSRF" in desc else ERROR_NAMES.get(code, "error")
        msg = "Terjadi kesalahan pada server." if code == 500 else (desc or name)
        return err(name, msg, code)

    for c in ERROR_NAMES:
        app.register_error_handler(c, json_error)

    # ---------- pelindung route ----------
    def login_required(*roles):
        def deco(fn):
            @wraps(fn)
            def wrapper(*a, **kw):
                uid = session.get("uid")
                user = db.get_user(uid) if uid else None
                if not user or not user["is_active"]:
                    session.clear()
                    return err("unauthorized", "Sesi berakhir. Silakan login kembali.", 401)
                if roles and user["role"] not in roles:
                    return err("forbidden", "Anda tidak punya akses ke fitur ini.", 403)
                g.user = user
                return fn(*a, **kw)
            return wrapper
        return deco

    def no_store(resp):
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # ---------- auth ----------
    @bp.get("/auth/csrf")
    def auth_csrf():
        return no_store(jsonify(csrf=d.csrf_token()))

    @bp.post("/auth/login")
    def auth_login():
        data = body()
        username = str(data.get("username") or "").strip()
        password = str(data.get("password") or "")
        if not username or not password:
            return err("validation", "Username dan password wajib diisi.", 400)
        user = db.get_user_by_name(username)
        if user and user["locked_until"] and user["locked_until"] > db.utcnow():
            d.audit("login", "failure", user, username, details={"reason": "locked"})
            return err("locked", "Akun terkunci sementara. Coba lagi beberapa menit lagi.", 423)
        if user and user["is_active"] and d.verify(user["password_hash"], password):
            db.login_success(user["id"])
            session.clear()
            session.permanent = True
            session["uid"] = user["id"]
            d.audit("login", "success", user)
            return no_store(jsonify(user=user_json(user), csrf=d.csrf_token()))
        if user:
            db.login_failed(user["id"], d.MAX_FAILS, d.LOCK_MINUTES)
        d.audit("login", "failure", user, username, details={"reason": "invalid"})
        return err("invalid_credentials", "Username atau password salah.", 401)

    @bp.get("/auth/me")
    @login_required()
    def auth_me():
        return no_store(jsonify(user=user_json(g.user), csrf=d.csrf_token()))

    @bp.post("/auth/logout")
    @login_required()
    def auth_logout():
        d.audit("logout", "success", g.user)
        session.clear()
        return no_store(jsonify(message="Berhasil keluar.", csrf=d.csrf_token()))

    @bp.post("/auth/password")
    @login_required()
    def auth_password():
        data = body()
        if not d.verify(g.user["password_hash"], str(data.get("current") or "")):
            d.audit("user.password_change", "failure", g.user, object_type="user",
                    object_id=str(g.user["id"]), details={"reason": "wrong_current"})
            return err("validation", "Password saat ini salah.", 400,
                       {"current": "Password saat ini salah."})
        msg = d.check_password(str(data.get("password") or ""), str(data.get("password2") or ""))
        if msg:
            return err("validation", msg, 400, {"password": msg})
        db.set_password(g.user["id"], d.ph.hash(data["password"]))
        d.audit("user.password_change", "success", g.user, object_type="user",
                object_id=str(g.user["id"]))
        return jsonify(message="Password berhasil diganti.")

    # ---------- meta ----------
    @bp.get("/meta")
    @login_required()
    def meta():
        return jsonify(types=d.TYPES, roles=d.ROLES, labels=d.LABELS,
                       max_interfaces=d.MAX_IFACES, link_types=LINK_TYPES)

    # ---------- dashboard ----------
    @bp.get("/dashboard")
    @login_required()
    def dashboard():
        x = db.dashboard_v1()
        return no_store(jsonify(
            engine=engine_json(x["engine"]),
            summary=x["summary"],
            attention=[{"id": a["id"], "name": a["name"], "ip_address": a["display_ip"],
                        "device_type": a["device_type"], "status": a["status"],
                        "last_check_at": db.iso(a["last_check_dt"])} for a in x["attention"]],
            activity=[{"device_id": r["device_id"], "name": r["name"], "ok": bool(r["success"]),
                       "relevant": bool(r["relevant"]), "checked_at": db.iso(r["checked_at"]),
                       "latency_ms": fnum(r["latency_avg_ms"]),
                       "packet_loss": r["packet_loss_pct"]} for r in x["activity"]],
            incidents=[{"id": r["id"], "device_id": r["device_id"],
                        "device_name": r["device_name"], "device_ip": r["device_ip"],
                        "first_failure_at": db.iso(r["first_failure_at"]),
                        "down_confirmed_at": db.iso(r["down_confirmed_at"]),
                        "recovered_at": db.iso(r["recovered_at"]),
                        "duration_seconds": r["duration_seconds"],
                        "open": r["recovered_at"] is None} for r in x["incidents"]]))

    @bp.get("/dashboard/availability")
    @login_required()
    def dashboard_availability():
        window = request.args.get("window", "1d")
        if window not in db.AVAIL_WINDOWS:
            return err("validation", "Rentang waktu tidak valid.", 400,
                       {"window": "Pilih salah satu: " + ", ".join(db.AVAIL_WINDOWS)})
        data = db.availability_recent(window)
        for p in data["points"]:
            p.pop("t", None)          # label WIB dibuat di Flutter
        return no_store(jsonify(data))

    # ---------- devices ----------
    @bp.get("/devices")
    @login_required()
    def devices_list():
        a = request.args
        q, st, tp = a.get("q", "").strip(), a.get("status", ""), a.get("type", "")
        loc, dep = a.get("location", "").strip(), a.get("department", "").strip()
        if st and st not in STATUSES:
            return err("validation", "Status tidak valid.", 400,
                       {"status": "Pilih: " + ", ".join(STATUSES)})
        if tp and tp not in d.TYPES:
            return err("validation", "Tipe tidak valid.", 400,
                       {"type": "Pilih: " + ", ".join(d.TYPES)})
        per_page = min(max(a.get("per_page", 20, type=int), 1), 100)

        engine, devs, summary = db.list_devices()
        rows = filter_devices(devs, q, st, tp, loc, dep)
        total = len(rows)
        pages = max((total + per_page - 1) // per_page, 1)
        page = min(max(a.get("page", 1, type=int), 1), pages)
        items = rows[(page - 1) * per_page: page * per_page]
        return jsonify(engine=engine_json(engine), summary=summary, types=d.TYPES,
                locations=[r["name"] for r in db.list_locations()],
                departments=[r["name"] for r in db.list_departments()],
                items=[device_json(x) for x in items],
                total=total, page=page, pages=pages, per_page=per_page)
        
        # ---------- devices: tulis ----------
    def parse_body(existing=None):
        """Mengembalikan (data_terparse, None) atau (None, respons_error)."""
        data = device_body()
        if data.get("interfaces") is not None and not isinstance(data["interfaces"], list):
            return None, err("validation", "Format alamat tidak valid.", 400,
                             {"interfaces": "Harus berupa daftar."})
        # field yang tidak dikirim: perangkat baru aktif, perangkat lama tetap seperti semula
        data.setdefault("is_active", True if existing is None else bool(existing["is_active"]))
        parsed, errors = d.parse_device(data, g.user["role"] == "admin", existing=existing)
        if errors:
            return None, err("validation", "Periksa kembali data perangkat.", 400, errors)
        return parsed, None
    
    @bp.get("/devices/export")
    @login_required("admin")
    def devices_export():
        a = request.args
        q, st, tp = a.get("q", "").strip(), a.get("status", ""), a.get("type", "")
        if st and st not in STATUSES:
            return err("validation", "Status tidak valid.", 400,
                       {"status": "Pilih: " + ", ".join(STATUSES)})
        if tp and tp not in d.TYPES:
            return err("validation", "Tipe tidak valid.", 400,
                       {"type": "Pilih: " + ", ".join(d.TYPES)})
        raw = a.get("columns", "").strip()
        keys = [k for k in raw.split(",") if k] if raw else list(XLSX_COLUMNS)
        bad = [k for k in keys if k not in XLSX_COLUMNS]
        if bad or not keys:
            return err("validation", "Kolom tidak valid.", 400,
                       {"columns": "Pilih minimal satu kolom yang dikenal."})
        _, devs, _ = db.list_devices()
        rows = filter_devices(devs, q, st, tp)
        data = build_devices_xlsx(rows, keys)
        d.audit("device.export", "success", g.user, object_type="device",
                details={"count": len(rows), "q": q, "status": st, "type": tp, "columns": keys})
        return Response(
            data,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Cache-Control": "no-store"})
        
    @bp.get("/devices/options")
    @login_required()
    def devices_options():
        _, devs, _ = db.list_devices()
        return jsonify(items=[{
            "id": x["id"], "name": x["name"], "ip_address": x["ip_address"],
            "ips": [i["ip_address"] for i in x["interfaces"]] or [x["ip_address"]],
            "device_type": x["device_type"], "status": x["status"],
            "is_active": bool(x["is_active"])} for x in devs])

    @bp.post("/devices")
    @login_required("admin", "operator")
    def device_create():
        data, bad = parse_body()
        if bad:
            return bad
        try:
            did = db.create_device(data)
        except db.DuplicateIP as e:
            ip = e.args[0] if e.args else ""
            msg = f"IP {ip} sudah terdaftar di perangkat lain."
            return err("conflict", msg, 409, {"interfaces": msg})
        d.audit("device.create", "success", g.user, object_type="device",
                object_id=str(did), details=data)
        dev = db.get_device_detail(did)
        return jsonify(message=f"Perangkat {data['name']} ditambahkan.",
                       device=device_json(dev) if dev else None), 201

    @bp.put("/devices/<int:did>")
    @login_required("admin", "operator")
    def device_update(did):
        existing = db.get_device(did)
        if existing is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        data, bad = parse_body(existing)
        if bad:
            return bad
        try:
            changes = db.update_device(did, data)
        except db.DuplicateIP as e:
            ip = e.args[0] if e.args else ""
            msg = f"IP {ip} sudah dipakai perangkat lain."
            return err("conflict", msg, 409, {"interfaces": msg})
        if changes is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        d.audit("device.update", "success", g.user, object_type="device",
                object_id=str(did), details=changes)
        dev = db.get_device_detail(did)
        return jsonify(message=f"Perangkat {data['name']} diperbarui.",
                       device=device_json(dev) if dev else None)

    @bp.delete("/devices/<int:did>")
    @login_required("admin")
    def device_delete(did):
        row = db.delete_device(did)
        if row is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        d.audit("device.delete", "success", g.user, object_type="device",
                object_id=str(did), details={"name": row["name"], "ip": row["ip_address"]})
        return jsonify(message=f"Perangkat {row['name']} dihapus.")

    @bp.post("/devices/<int:did>/identify")
    @login_required("admin", "operator")
    def device_identify(did):
        if db.get_device(did) is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        db.request_identity([did])
        d.audit("device.identify", "success", g.user, object_type="device", object_id=str(did))
        return jsonify(message="Deteksi hostname dan MAC dijadwalkan.")

    @bp.post("/devices/identify-all")
    @login_required("admin", "operator")
    def devices_identify_all():
        n = db.request_identity(None)
        d.audit("device.identify", "success", g.user, object_type="device", details={"count": n})
        return jsonify(message="Deteksi dijadwalkan ulang untuk semua perangkat aktif.", count=n)

    # ---------- impor CSV ----------
    @bp.get("/devices/import/template")
    @login_required("admin", "operator")
    def devices_import_template():
        return Response(CSV_TEMPLATE, mimetype="text/csv",
                        headers={"Content-Disposition": "attachment; filename=devices_template.csv"})

    @bp.post("/devices/import")
    @login_required("admin", "operator")
    def devices_import():
        f = request.files.get("file")
        if not f or not f.filename:
            return err("validation", "Pilih file CSV terlebih dahulu.", 400,
                       {"file": "File wajib diisi."})
        raw = f.read(1_000_001)
        if len(raw) > 1_000_000:
            return err("too_large", "File terlalu besar (maksimal 1 MB).", 413)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return err("validation", "File harus berenkode UTF-8.", 400,
                       {"file": "File harus berenkode UTF-8."})
        res = d.run_import(text)
        if res.get("error"):
            return err("validation", res["error"], 400, {"file": res["error"]})
        return jsonify(ok=res["ok"], failed=res["failed"],
                       rows=[{"row": n, "ip": ip, "ok": msg == "Berhasil", "message": msg}
                             for n, ip, msg in res["rows"]])
        
    # ---------- detail perangkat ----------
    @bp.get("/devices/<int:did>")
    @login_required()
    def device_detail(did):
        dev = db.get_device_detail(did)
        if dev is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        checks, _agg = db.list_checks(device_id=did, per_page=15)
        incs, _summary, _total = db.list_incidents(device_id=did, per_page=10)
        return no_store(jsonify(device=device_json(dev), stats=db.device_stats(did),
                                checks=[check_json(r) for r in checks],
                                incidents=[incident_json(r) for r in incs]))

    @bp.get("/devices/<int:did>/series")
    @login_required()
    def device_series(did):
        rng = request.args.get("range", "24h")
        if rng not in ("1h", "24h", "7d"):
            return err("validation", "Rentang tidak valid.", 400,
                       {"range": "Pilih: 1h, 24h, 7d"})
        if db.get_device(did) is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        return no_store(jsonify(db.device_series(did, rng)))

    # ---------- riwayat pemeriksaan ----------
    @bp.get("/checks")
    @login_required()
    def checks_list():
        a, errors = request.args, {}
        result, kind = a.get("result", ""), a.get("kind", "")
        if result and result not in ("success", "failed"):
            errors["result"] = "Pilih: success, failed"
        if kind and kind not in ("regular", "retry", "manual"):
            errors["kind"] = "Pilih: regular, retry, manual"
        device_id = int_arg("device", errors)
        since, until = parse_range(errors)
        if errors:
            return err("validation", "Filter tidak valid.", 400, errors)
        page, per_page = page_args(50, 200)
        rows, agg = db.list_checks(device_id, result, kind, since, until, page, per_page)
        pages = max((agg["all"] + per_page - 1) // per_page, 1)
        rate = (round(100 * (agg["total"] - agg["failed"]) / agg["total"], 1)
                if agg["total"] else None)
        return jsonify(
            summary={"total": agg["total"], "failed": agg["failed"],
                     "success_rate": rate, "avg_latency_ms": agg["lat"]},
            items=[check_json(r) for r in rows],
            total=agg["all"], page=page, pages=pages, per_page=per_page)

    # ---------- riwayat insiden ----------
    @bp.get("/incidents")
    @login_required()
    def incidents_list():
        a, errors = request.args, {}
        status = a.get("status", "")
        if status and status not in ("ongoing", "resolved"):
            errors["status"] = "Pilih: ongoing, resolved"
        device_id = int_arg("device", errors)
        since, until = parse_range(errors)
        if errors:
            return err("validation", "Filter tidak valid.", 400, errors)
        page, per_page = page_args(25, 100)
        rows, summary, total = db.list_incidents(status, device_id, since, until, page, per_page)
        pages = max((total + per_page - 1) // per_page, 1)
        return jsonify(summary=summary, items=[incident_json(r) for r in rows],
                       total=total, page=page, pages=pages, per_page=per_page)
    # ---------- topology ----------
    @bp.get("/topology")
    @login_required()
    def topology():
        t = db.get_topology()
        return no_store(jsonify(nodes=[node_json(n) for n in t["nodes"]],
                                links=[link_json(k) for k in t["links"]]))

    @bp.post("/topology/nodes/<int:device_id>/position")
    @login_required("admin", "operator")
    def topology_position(device_id):
        data = body()
        x, y = data.get("x"), data.get("y")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                   and math.isfinite(v) and abs(v) <= 100000 for v in (x, y)):
            return err("validation", "Posisi tidak valid.", 400,
                       {"x": "Harus angka.", "y": "Harus angka."})
        if db.get_device(device_id) is None:
            return err("not_found", "Perangkat tidak ditemukan.", 404)
        db.save_node_position(device_id, x, y)
        d.audit("topology.node_position", "success", g.user, object_type="device",
                object_id=str(device_id), details={"x": x, "y": y})
        return jsonify(message="Posisi perangkat berhasil disimpan.")

    @bp.post("/topology/links")
    @login_required("admin", "operator")
    def topology_link_create():
        errors, v = parse_link(body(), True)
        if errors:
            return err("validation", "Data koneksi tidak valid.", 400, errors)
        try:
            link_id = db.add_topology_link(v["src"], v["dst"], v["link_type"],
                                           v["src_if"], v["dst_if"], v["notes"])
        except ValueError as exc:
            return err("conflict", str(exc), 409, {"target_device_id": str(exc)})
        d.audit("topology.link_create", "success", g.user, object_type="topology_link",
                object_id=str(link_id),
                details={"source_device_id": v["src"], "target_device_id": v["dst"],
                         "link_type": v["link_type"]})
        return jsonify(message="Koneksi berhasil ditambahkan.", id=link_id), 201

    @bp.put("/topology/links/<int:link_id>")
    @login_required("admin", "operator")
    def topology_link_update(link_id):
        link = db.get_topology_link(link_id)
        if link is None:
            return err("not_found", "Koneksi tidak ditemukan.", 404)
        if link["link_origin"] != "manual":
            return err("forbidden", "Koneksi otomatis tidak dapat diedit.", 403)
        errors, v = parse_link(body(), False)
        if errors:
            return err("validation", "Data koneksi tidak valid.", 400, errors)
        try:
            db.update_topology_link(link_id, v["src"], v["dst"], v["link_type"],
                                    v["src_if"], v["dst_if"], v["status"], v["notes"])
        except ValueError as exc:
            return err("conflict", str(exc), 409, {"target_device_id": str(exc)})
        d.audit("topology.link_update", "success", g.user, object_type="topology_link",
                object_id=str(link_id))
        return jsonify(message="Koneksi berhasil diperbarui.")

    @bp.delete("/topology/links/<int:link_id>")
    @login_required("admin", "operator")
    def topology_link_delete(link_id):
        link = db.get_topology_link(link_id)
        if link is None:
            return err("not_found", "Koneksi tidak ditemukan.", 404)
        if link["link_origin"] != "manual":
            return err("forbidden", "Koneksi otomatis tidak dapat dihapus.", 403)
        if not db.delete_topology_link(link_id):
            return err("conflict", "Koneksi gagal dihapus.", 409)
        d.audit("topology.link_delete", "success", g.user, object_type="topology_link",
                object_id=str(link_id))
        return jsonify(message="Koneksi berhasil dihapus.")

    # ---------- locations ----------
    @bp.get("/locations")
    @login_required()
    def locations_list():
        return no_store(jsonify(items=[
            {"id": r["id"], "name": r["name"], "builtin": bool(r["is_builtin"]),
             "used": int(r["used"])} for r in db.list_locations()]))

    @bp.post("/locations")
    @login_required("admin", "operator")
    def location_create():
        name = " ".join(str(body().get("name") or "").split())
        if not name or len(name) > 100:
            msg = "Nama lokasi wajib diisi (maksimal 100 karakter)."
            return err("validation", msg, 400, {"name": msg})
        if name.lower() == "other":
            msg = 'Nama "Other" dipakai untuk pilihan, gunakan nama lain.'
            return err("validation", msg, 400, {"name": msg})
        try:
            lid = db.add_location(name)
        except db.DuplicateLocation:
            msg = "Lokasi itu sudah ada."
            return err("conflict", msg, 409, {"name": msg})
        d.audit("location.create", "success", g.user, object_type="location",
                object_id=str(lid), details={"name": name})
        return jsonify(message=f"Lokasi {name} ditambahkan.", id=lid, name=name), 201

    @bp.delete("/locations/<int:lid>")
    @login_required("admin", "operator")
    def location_delete(lid):
        try:
            row = db.delete_location(lid)
        except db.LocationProtected:
            return err("forbidden", "Lokasi bawaan tidak dapat dihapus.", 403)
        except db.LocationInUse as e:
            return err("conflict",
                       f"Lokasi masih dipakai {e.args[0]} perangkat. Pindahkan perangkatnya dulu.", 409)
        if row is None:
            return err("not_found", "Lokasi tidak ditemukan.", 404)
        d.audit("location.delete", "success", g.user, object_type="location",
                object_id=str(lid), details={"name": row["name"]})
        return jsonify(message=f"Lokasi {row['name']} dihapus.")

        # ---------- departments ----------
    @bp.get("/departments")
    @login_required()
    def departments_list():
        return no_store(jsonify(items=[
            {"id": r["id"], "name": r["name"], "builtin": bool(r["is_builtin"]),
             "used": int(r["used"])} for r in db.list_departments()]))

    @bp.post("/departments")
    @login_required("admin", "operator")
    def department_create():
        name = " ".join(str(body().get("name") or "").split())
        if not name or len(name) > 100:
            msg = "Nama departemen wajib diisi (maksimal 100 karakter)."
            return err("validation", msg, 400, {"name": msg})
        if name.lower() == "other":
            msg = 'Nama "Other" dipakai untuk pilihan, gunakan nama lain.'
            return err("validation", msg, 400, {"name": msg})
        try:
            did = db.add_department(name)
        except db.DuplicateDepartment:
            msg = "Departemen itu sudah ada."
            return err("conflict", msg, 409, {"name": msg})
        d.audit("department.create", "success", g.user, object_type="department",
                object_id=str(did), details={"name": name})
        return jsonify(message=f"Departemen {name} ditambahkan.", id=did, name=name), 201

    @bp.delete("/departments/<int:did>")
    @login_required("admin", "operator")
    def department_delete(did):
        try:
            row = db.delete_department(did)
        except db.DepartmentProtected:
            return err("forbidden", "Departemen bawaan tidak dapat dihapus.", 403)
        except db.DepartmentInUse as e:
            return err("conflict",
                       f"Departemen masih dipakai {e.args[0]} perangkat. Pindahkan perangkatnya dulu.", 409)
        if row is None:
            return err("not_found", "Departemen tidak ditemukan.", 404)
        d.audit("department.delete", "success", g.user, object_type="department",
                object_id=str(did), details={"name": row["name"]})
        return jsonify(message=f"Departemen {row['name']} dihapus.")
    
    # ---------- users ----------
    def find_user(uid):
        return next((u for u in db.list_users() if u["id"] == uid), None)

    @bp.get("/users")
    @login_required("admin")
    def users_list():
        everyone = db.list_users()
        q = request.args.get("q", "").strip().lower()
        role = request.args.get("role", "")
        if role and role not in d.ROLES:
            return err("validation", "Role tidak valid.", 400,
                       {"role": "Pilih: " + ", ".join(d.ROLES)})
        rows = [u for u in everyone if (not role or u["role"] == role)
                and (not q or q in (u["username"] + " " + (u["full_name"] or "")).lower())]
        active = sum(1 for u in everyone if u["is_active"])
        return no_store(jsonify(
            summary={"total": len(everyone), "active": active, "inactive": len(everyone) - active},
            items=[account_json(u) for u in rows]))

    @bp.get("/users/<int:uid>")
    @login_required("admin")
    def user_detail(uid):
        u = find_user(uid)
        if u is None:
            return err("not_found", "Pengguna tidak ditemukan.", 404)
        return no_store(jsonify(user=account_json(u)))

    @bp.post("/users")
    @login_required("admin")
    def user_create():
        data, errors = body(), {}
        username = str(data.get("username") or "").strip()
        if not d.USERNAME_RE.match(username):
            errors["username"] = "3–50 karakter: huruf, angka, titik, garis bawah, atau tanda hubung."
        full_name = full_name_field(data, errors)
        role = data.get("role")
        if role not in d.ROLES:
            errors["role"] = "Pilih role."
        active = data.get("is_active", True)
        if not isinstance(active, bool):
            errors["is_active"] = "Harus true atau false."
        pw, pw2 = str(data.get("password") or ""), str(data.get("password2") or "")
        msg = d.check_password(pw, pw2)
        if msg:
            errors["password"] = msg
        if errors:
            return err("validation", "Periksa kembali data pengguna.", 400, errors)
        try:
            uid = db.create_user(username, full_name, role, active, d.ph.hash(pw))
        except db.DuplicateUser:
            msg = "Username sudah dipakai."
            return err("conflict", msg, 409, {"username": msg})
        d.audit("user.create", "success", g.user, object_type="user", object_id=str(uid),
                details={"username": username, "role": role})
        return jsonify(message=f"Pengguna {username} dibuat.", user=account_json(find_user(uid))), 201

    @bp.put("/users/<int:uid>")
    @login_required("admin")
    def user_update(uid):
        target = db.get_user(uid)
        if target is None:
            return err("not_found", "Pengguna tidak ditemukan.", 404)
        data, errors = body(), {}
        full_name = full_name_field(data, errors, target["full_name"])
        role = data.get("role", target["role"])
        active = data.get("is_active", bool(target["is_active"]))
        if role not in d.ROLES:
            errors["role"] = "Pilih role."
        if not isinstance(active, bool):
            errors["is_active"] = "Harus true atau false."
        if not errors and uid == g.user["id"]:
            if role != target["role"]:
                errors["role"] = "Anda tidak dapat mengubah role akun sendiri."
            if active != bool(target["is_active"]):
                errors["is_active"] = "Anda tidak dapat mengubah status akun sendiri."
        if errors:
            return err("validation", "Periksa kembali data pengguna.", 400, errors)
        try:
            changes = db.update_user(uid, full_name, role, active)
        except db.LastAdmin:
            msg = "Tidak bisa: ini satu-satunya Administrator aktif."
            return err("conflict", msg, 409, {"role": msg})
        if changes is None:
            return err("not_found", "Pengguna tidak ditemukan.", 404)
        d.audit("user.update", "success", g.user, object_type="user", object_id=str(uid),
                details={"username": target["username"], **changes})
        return jsonify(message=f"Pengguna {target['username']} diperbarui.",
                       user=account_json(find_user(uid)))

    @bp.post("/users/<int:uid>/reset-password")
    @login_required("admin")
    def user_reset_password(uid):
        target = db.get_user(uid)
        if target is None:
            return err("not_found", "Pengguna tidak ditemukan.", 404)
        data = body()
        pw, pw2 = str(data.get("password") or ""), str(data.get("password2") or "")
        msg = d.check_password(pw, pw2)
        if msg:
            return err("validation", msg, 400, {"password": msg})
        db.set_password(uid, d.ph.hash(pw))
        d.audit("user.password_reset", "success", g.user, object_type="user",
                object_id=str(uid), details={"username": target["username"]})
        return jsonify(message=f"Password {target['username']} direset dan akun dibuka kuncinya.")

    # ---------- audit log ----------
    @bp.get("/audit")
    @login_required("admin")
    def audit_list():
        a, errors = request.args, {}
        username, action, result = a.get("user", "").strip(), a.get("action", "").strip(), a.get("result", "")
        if result and result not in ("success", "failure"):
            errors["result"] = "Pilih: success, failure"
        if len(username) > 50:
            errors["user"] = "Maksimal 50 karakter."
        if len(action) > 50:
            errors["action"] = "Maksimal 50 karakter."
        since, until = parse_range(errors)
        if errors:
            return err("validation", "Filter tidak valid.", 400, errors)
        page, per_page = page_args(50, 200)
        rows, total, actions = db.list_audit(username, action, result, since, until, page, per_page)
        pages = max((total + per_page - 1) // per_page, 1)
        return no_store(jsonify(
            items=[{"created_at": db.iso(r["created_at"]), "username": r["username"],
                    "action": r["action"], "object_type": r["object_type"],
                    "object_id": r["object_id"], "result": r["result"],
                    "client_ip": r["client_ip"], "details": parse_details(r["details"])}
                   for r in rows],
            actions=actions, total=total, page=page, pages=pages, per_page=per_page))

    # ---------- settings ----------
    def setting_values():
        out = {}
        for k, v in db.get_settings().items():
            try:
                out[k] = int(v)
            except (TypeError, ValueError):
                out[k] = v
        return out

    @bp.get("/settings")
    @login_required("admin")
    def settings_get():
        return no_store(jsonify(
            values=setting_values(),
            specs=[spec_json(s) for s in d.SETTING_SPECS],
            groups=[{"id": gid, "title": title, "note": note}
                    for gid, title, note in d.SETTING_GROUPS]))

    @bp.put("/settings")
    @login_required("admin")
    def settings_update():
        data, errors, new = body(), {}, {}
        if not data:
            return err("validation", "Tidak ada pengaturan yang dikirim.", 400)
        specs = {s[0]: s for s in d.SETTING_SPECS}
        for key, raw in data.items():
            spec = specs.get(key)
            if spec is None:
                errors[key] = "Pengaturan tidak dikenal."
                continue
            lo, hi = spec[2], spec[3]
            if isinstance(raw, bool) or not isinstance(raw, int) or not lo <= raw <= hi:
                errors[key] = f"Isi angka {lo}–{hi}."
                continue
            new[key] = raw
        if errors:
            return err("validation", "Periksa kembali pengaturan.", 400, errors)
        changes = db.save_settings(new, g.user["id"])
        d.audit("settings.update", "success", g.user, object_type="settings", details=changes)
        return jsonify(message="Pengaturan disimpan. Engine membacanya dalam sekitar 1 menit.",
                       changes=changes, values=setting_values(),
                       restart_required=[k for k in changes if k in RESTART_KEYS])

    @bp.get("/system/info")
    @login_required("admin")
    def system_info():
        i = db.app_info()
        e = i["engine"]
        return no_store(jsonify(
            db_version=i["db_version"], devices=i["devices"], users=i["users"],
            oldest_check_at=db.iso(i["oldest_dt"]),
            engine=None if e is None else {"host": e["host"], "version": e["version"],
                                           "last_beat_at": db.iso(e["beat_dt"])},
            tables=[{"table": t["t"], "rows": int(t["r"] or 0), "size_mb": float(t["mb"] or 0)}
                    for t in i["tables"]]))
            
    # ---------- speedtest ----------
    def st_config():
        return {"duration": d.ST_DURATION, "streams": d.ST_STREAMS, "pings": d.ST_PINGS}

    @bp.get("/speedtest/info")
    @login_required()
    def speedtest_info():
        return no_store(jsonify(can_run=g.user["role"] in ("admin", "operator"),
                                config=st_config()))

    @bp.get("/speedtest/whoami")
    @login_required()
    def speedtest_whoami():
        ip = d.client_ip()
        dev = db.find_device_by_ip(ip)
        host = d.hostlookup.clean(dev["hostname"]) if dev and dev.get("hostname") else None
        host = host or d.hostlookup.lookup(ip)
        return no_store(jsonify(
            ip=ip, is_local=ip in ("127.0.0.1", "::1"), registered=bool(dev),
            device_id=dev["id"] if dev else None, name=dev["name"] if dev else None,
            hostname=host, label=d.LABELS.get(dev["label"]) if dev else None))

    @bp.get("/speedtest/history")
    @login_required()
    def speedtest_history():
        limit = request.args.get("limit", 50, type=int)
        if not 1 <= limit <= 200:
            return err("validation", "Batas tidak valid.", 400, {"limit": "Isi angka 1–200."})
        return no_store(jsonify(items=[speedtest_json(r) for r in db.list_speedtests(limit)]))

    @bp.post("/speedtest/start")
    @login_required("admin", "operator")
    def speedtest_start():
        with d.st_lock:
            active = d.st_state["active"]
            if active and monotonic() < active["until"]:
                return err("conflict", "Ada speedtest lain yang sedang berjalan. Coba lagi sebentar.", 409)
            token = secrets.token_urlsafe(16)
            d.st_state["active"] = {"token": token, "ip": d.client_ip(),
                                    "until": monotonic() + d.ST_MAX_SECONDS}
        return jsonify(token=token, **st_config())

    @bp.post("/speedtest/abort")
    @login_required("admin", "operator")
    def speedtest_abort():
        d.st_release(body().get("token", ""))
        return jsonify(ok=True)

    @bp.post("/speedtest/result")
    @login_required("admin", "operator")
    def speedtest_result():
        data = body()
        token, ip = str(data.get("token", "")), d.client_ip()
        if not d.st_valid(token, ip):
            return err("invalid_session", "Sesi tes tidak valid atau sudah kedaluwarsa.", 400)
        specs = (("ping_ms", 0, 10000), ("jitter_ms", 0, 10000), ("download_mbps", 0, 100000),
                 ("upload_mbps", 0, 100000), ("duration_seconds", 1, 60), ("streams", 1, 16))
        vals, errors = {}, {}
        for key, lo, hi in specs:
            try:
                vals[key] = d.num(data.get(key), lo, hi)
            except ValueError:
                errors[key] = f"Isi angka {lo}–{hi}."
        if errors:
            return err("validation", "Data hasil tidak valid.", 400, errors)
        if vals["ping_ms"] is None and vals["download_mbps"] is None and vals["upload_mbps"] is None:
            return err("validation", "Tidak ada hasil untuk disimpan.", 400)
        note = "Dibuka dari server sendiri (loopback)" if ip in ("127.0.0.1", "::1") else None
        dev = db.find_device_by_ip(ip)       # perangkat ditentukan server dari IP, bukan klien
        host = (d.hostlookup.clean(dev["hostname"]) if dev and dev.get("hostname") else None) \
            or d.hostlookup.lookup(ip)
        dur, streams = vals["duration_seconds"], vals["streams"]
        rid = db.save_speedtest(ip, dev, g.user, vals["ping_ms"], vals["jitter_ms"],
                                vals["download_mbps"], vals["upload_mbps"],
                                int(dur) if dur else None, int(streams) if streams else None,
                                note, host, dev.get("label") if dev else None)
        d.st_release(token)
        d.audit("speedtest.run", "success", g.user,
                object_type="device" if dev else None,
                object_id=str(dev["id"]) if dev else None,
                details={"client_ip": ip, "ping_ms": vals["ping_ms"],
                         "jitter_ms": vals["jitter_ms"],
                         "download_mbps": vals["download_mbps"],
                         "upload_mbps": vals["upload_mbps"]})
        return jsonify(id=rid), 201
    
    # ---------- pemeriksaan manual ----------
    @bp.post("/checks/manual")
    @login_required("admin", "operator")
    def checks_manual():
        ids = body().get("ids")
        if ids != "all":
            ids = id_list(ids)
            if ids is None:
                return err("validation", "Pilih minimal satu perangkat.", 400,
                           {"ids": 'Kirim daftar id perangkat, atau "all".'})
        res = db.request_manual_check(ids)
        if res.get("error") == "engine_down":
            return err("engine_down", "Monitoring engine tidak aktif. Jalankan engine terlebih dahulu.", 503)
        d.audit("device.manual_check", "success", g.user, object_type="device",
                details={"mode": "all" if ids == "all" else "selected",
                         "requested": len(res["requested"]), "skipped": len(res["skipped"]),
                         "ids": res["requested"][:50]})
        return jsonify(res)

    @bp.get("/checks/status")
    @login_required("admin", "operator")
    def checks_status():
        errors, ids = {}, []
        for part in request.args.get("ids", "").split(","):
            if not part:
                continue
            try:
                ids.append(int(part))
            except ValueError:
                errors["ids"] = "Daftar id harus berupa angka dipisah koma."
        if "ids" not in errors and not 1 <= len(ids) <= 1000:
            errors["ids"] = "Isi 1–1000 id perangkat."
        try:
            since = datetime.strptime(request.args.get("since", ""),
                                      "%Y-%m-%d %H:%M:%S.%f").strftime("%Y-%m-%d %H:%M:%S.%f")
        except ValueError:
            errors["since"] = "Kirim kembali nilai since dari /checks/manual apa adanya."
        if errors:
            return err("validation", "Parameter tidak valid.", 400, errors)
        res = db.check_status(ids, since)
        for x in res["devices"]:
            x.pop("last_check_at", None)       # string WIB; tidak dipakai klien
        return no_store(jsonify(res))

    return bp