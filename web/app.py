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
                   render_template, request, session, url_for)

from . import db
from . import hostlookup

log = logging.getLogger("web")
app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.permanent_session_lifetime = timedelta(hours=8)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  MAX_CONTENT_LENGTH=2 * 1024 * 1024)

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

# ---------- login ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    error = None
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = db.get_user_by_name(username)
        if user and user["locked_until"] and user["locked_until"] > db.utcnow():
            error = "Akun terkunci sementara. Coba lagi beberapa menit lagi."
            audit("login", "failure", user, username, details={"reason": "locked"})
        elif user and user["is_active"] and verify(user["password_hash"], password):
            db.login_success(user["id"])
            session.clear()
            session.permanent = True
            session["uid"] = user["id"]
            audit("login", "success", user)
            return redirect(url_for("dashboard"))
        else:
            error = "Username atau password salah."
            if user:
                db.login_failed(user["id"], MAX_FAILS, LOCK_MINUTES)
            audit("login", "failure", user, username, details={"reason": "invalid"})
    return render_template("login.html", error=error)

@app.route("/logout", methods=["POST"])
@login_required()
def logout():
    audit("logout", "success", g.user)
    session.clear()
    return redirect(url_for("login"))

# ---------- dashboard ----------
@app.route("/")
@login_required()
def dashboard():
    return render_template("dashboard.html", user=g.user, active="dashboard")

@app.route("/api/dashboard")
@login_required()
def api_dashboard():
    return jsonify(db.dashboard_data())

@app.route("/api/dashboard/availability")
@login_required()
def api_dashboard_availability():
    return jsonify(db.availability_recent(request.args.get("window", "1d")))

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

@app.route("/users")
@login_required("admin")
def users():
    allu = db.list_users()
    s = {"total": len(allu), "active": sum(1 for u in allu if u["is_active"])}
    s["inactive"] = s["total"] - s["active"]
    q = request.args.get("q", "").strip().lower()
    role = request.args.get("role", "")
    rows = [u for u in allu if (not role or u["role"] == role)
            and (not q or q in (u["username"] + " " + (u["full_name"] or "")).lower())]
    return render_template("users.html", user=g.user, active="users", users=rows,
                           s=s, q=q, role=role, roles=ROLES)

@app.route("/users/new", methods=["GET", "POST"])
@login_required("admin")
def user_new():
    form, errors = {"role": "viewer", "is_active": "1"}, {}
    if request.method == "POST":
        form = request.form
        username = form.get("username", "").strip()
        full_name = form.get("full_name", "").strip() or None
        role = form.get("role", "")
        if not USERNAME_RE.match(username):
            errors["username"] = "3–50 karakter: huruf, angka, titik, garis bawah, atau tanda hubung."
        if full_name and len(full_name) > 100:
            errors["full_name"] = "Maksimal 100 karakter."
        if role not in ROLES:
            errors["role"] = "Pilih role."
        pe = check_password(form.get("password", ""), form.get("password2", ""))
        if pe:
            errors["password"] = pe
        if not errors:
            try:
                uid = db.create_user(username, full_name, role, 1 if form.get("is_active") else 0,
                                     ph.hash(form["password"]))
            except db.DuplicateUser:
                errors["username"] = "Username sudah dipakai."
            else:
                audit("user.create", "success", g.user, object_type="user", object_id=str(uid),
                      details={"username": username, "role": role})
                flash(f"Pengguna {username} dibuat.", "success")
                return redirect(url_for("users"))
    return render_template("user_form.html", user=g.user, active="users", form=form,
                           errors=errors, roles=ROLES, mode="new", target=None, is_self=False)

@app.route("/users/<int:uid>/edit", methods=["GET", "POST"])
@login_required("admin")
def user_edit(uid):
    target = db.get_user(uid) or abort(404)
    is_self = uid == g.user["id"]
    form, errors = dict(target), {}
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip() or None
        role = target["role"] if is_self else request.form.get("role", "")
        active = target["is_active"] if is_self else (1 if request.form.get("is_active") else 0)
        if full_name and len(full_name) > 100:
            errors["full_name"] = "Maksimal 100 karakter."
        if role not in ROLES:
            errors["role"] = "Pilih role."
        form = {"username": target["username"], "full_name": full_name or "",
                "role": role, "is_active": active}
        if not errors:
            try:
                changes = db.update_user(uid, full_name, role, active)
            except db.LastAdmin:
                errors["role"] = "Tidak bisa: ini satu-satunya Administrator aktif."
            else:
                if changes is None:
                    abort(404)
                audit("user.update", "success", g.user, object_type="user", object_id=str(uid),
                      details={"username": target["username"], **changes})
                flash(f"Pengguna {target['username']} diperbarui.", "success")
                return redirect(url_for("users"))
    return render_template("user_form.html", user=g.user, active="users", form=form,
                           errors=errors, roles=ROLES, mode="edit", target=target, is_self=is_self)

@app.route("/users/<int:uid>/reset-password", methods=["POST"])
@login_required("admin")
def user_reset(uid):
    target = db.get_user(uid) or abort(404)
    pe = check_password(request.form.get("password", ""), request.form.get("password2", ""))
    if pe:
        flash(pe, "error")
        return redirect(url_for("user_edit", uid=uid))
    db.set_password(uid, ph.hash(request.form["password"]))
    audit("user.password_reset", "success", g.user, object_type="user", object_id=str(uid),
          details={"username": target["username"]})
    flash(f"Password {target['username']} direset dan akun dibuka kuncinya.", "success")
    return redirect(url_for("users"))

@app.route("/account", methods=["GET", "POST"])
@login_required()
def account():
    error = None
    if request.method == "POST":
        if not verify(g.user["password_hash"], request.form.get("current", "")):
            error = "Password saat ini salah."
            audit("user.password_change", "failure", g.user, object_type="user",
                  object_id=str(g.user["id"]), details={"reason": "wrong_current"})
        else:
            error = check_password(request.form.get("password", ""), request.form.get("password2", ""))
            if not error:
                db.set_password(g.user["id"], ph.hash(request.form["password"]))
                audit("user.password_change", "success", g.user, object_type="user",
                      object_id=str(g.user["id"]))
                flash("Password berhasil diganti.", "success")
                return redirect(url_for("account"))
    return render_template("account.html", user=g.user, active="account", error=error)

@app.route("/audit")
@login_required("admin")
def audit_log():
    keys = ("user", "action", "result", "from", "to")
    f = {k: request.args.get(k, "").strip() for k in keys}

    def day(s):
        try:
            return datetime.strptime(s, "%Y-%m-%d").date()
        except ValueError:
            return None

    def utc(d):  # awal hari WIB -> UTC
        return datetime.combine(d, time.min, tzinfo=db.WIB).astimezone(timezone.utc).replace(tzinfo=None)

    d1, d2 = day(f["from"]), day(f["to"])
    result = f["result"] if f["result"] in ("success", "failure") else ""
    page = max(request.args.get("page", 1, type=int), 1)
    rows, total, actions = db.list_audit(
        f["user"], f["action"], result,
        utc(d1) if d1 else None, utc(d2 + timedelta(days=1)) if d2 else None, page, 50)
    pages = max((total + 49) // 50, 1)
    base_q = urlencode({k: v for k, v in f.items() if v})
    return render_template("audit.html", user=g.user, active="audit", rows=rows, total=total,
                           actions=actions, f=f, page=page, pages=pages, base_q=base_q)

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

@app.route("/devices/<int:did>")
@login_required()
def device_detail(did):
    dev = db.get_device_detail(did) or abort(404)
    checks, _agg = db.list_checks(device_id=did, per_page=15)
    incs, _summary, _n = db.list_incidents(device_id=did, per_page=10)
    return render_template("device_detail.html", user=g.user, active="devices",
                           dev=dev, checks=checks, incidents=incs, stats=db.device_stats(did))

@app.route("/api/devices/<int:did>/series")
@login_required()
def api_device_series(did):
    if db.get_device(did) is None:
        return jsonify(message="Perangkat tidak ditemukan."), 404
    rng = request.args.get("range", "24h")
    if rng not in ("1h", "24h", "7d"):
        rng = "24h"
    return jsonify(db.device_series(did, rng))

@app.route("/history")
@login_required()
def history():
    a = request.args
    device_id = a.get("device", type=int)
    result = a.get("result", "")
    result = result if result in ("success", "failed") else ""
    kind = a.get("kind", "")
    kind = kind if kind in ("regular", "retry", "manual") else ""
    since, until, f_from, f_to = _date_range(default_yesterday=True)
    page = max(a.get("page", 1, type=int), 1)
    rows, agg = db.list_checks(device_id, result, kind, since, until, page, 50)
    pages = max((agg["total"] + 49) // 50, 1)
    rate = round(100 * (agg["total"] - agg["failed"]) / agg["total"], 1) if agg["total"] else None
    f = {"device": device_id or "", "result": result, "kind": kind, "from": f_from, "to": f_to}
    return render_template("history.html", user=g.user, active="history", rows=rows, agg=agg,
                           rate=rate, f=f, page=page, pages=pages, base_q=urlencode(f),
                           devices=db.device_choices())

@app.route("/incidents")
@login_required()
def incidents():
    a = request.args
    device_id = a.get("device", type=int)
    status = a.get("status", "")
    status = status if status in ("ongoing", "resolved") else ""
    since, until, f_from, f_to = _date_range()
    page = max(a.get("page", 1, type=int), 1)
    rows, summary, total = db.list_incidents(status, device_id, since, until, page, 25)
    pages = max((total + 24) // 25, 1)
    f = {"device": device_id or "", "status": status, "from": f_from, "to": f_to}
    return render_template("incidents.html", user=g.user, active="incidents", rows=rows,
                           summary=summary, total=total, f=f, page=page, pages=pages,
                           base_q=urlencode(f), devices=db.device_choices())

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

@app.route("/settings", methods=["GET", "POST"])
@login_required("admin")
def settings():
    form, errors = db.get_settings(), {}
    if request.method == "POST":
        new = {}
        for key, label, lo, hi, _help, _grp in SETTING_SPECS:
            raw = (request.form.get(key) or "").strip()
            form[key] = raw
            try:
                v = int(raw)
                if not lo <= v <= hi:
                    raise ValueError
                new[key] = v
            except ValueError:
                errors[key] = f"Isi angka {lo}–{hi}."
        if not errors:
            changes = db.save_settings(new, g.user["id"])
            audit("settings.update", "success", g.user, object_type="settings", details=changes)
            flash("Pengaturan disimpan. Engine membacanya dalam sekitar 1 menit.", "success")
            return redirect(url_for("settings"))
    return render_template("settings.html", user=g.user, active="settings", form=form,
                           errors=errors, specs=SETTING_SPECS, groups=SETTING_GROUPS,
                           info=db.app_info())

# ---------- pemeriksaan manual ----------
def _int_list(v, limit=1000):
    if not isinstance(v, list) or not v or len(v) > limit:
        raise ValueError
    return [int(x) for x in v]

@app.route("/api/devices")
@login_required("admin", "operator")
def api_devices():
    _, devs, _ = db.list_devices()
    keys = ("id", "name", "ip_address", "device_type", "status")
    return jsonify([{**{k: d[k] for k in keys},
                     "ips": [i["ip_address"] for i in d["interfaces"]] or [d["ip_address"]]}
                    for d in devs if d["status"] != "maintenance"])

@app.route("/api/check-now", methods=["POST"])
@login_required("admin", "operator")
def api_check_now():
    ids = (request.get_json(silent=True) or {}).get("ids")
    if ids != "all":
        try:
            ids = _int_list(ids)
        except (ValueError, TypeError):
            return jsonify(message="Pilih minimal satu perangkat."), 400
    res = db.request_manual_check(ids)
    if res.get("error") == "engine_down":
        return jsonify(message="Monitoring engine tidak aktif. Jalankan engine terlebih dahulu."), 503
    audit("device.manual_check", "success", g.user, object_type="device",
          details={"mode": "all" if ids == "all" else "selected",
                   "requested": len(res["requested"]), "skipped": len(res["skipped"]),
                   "ids": res["requested"][:50]})
    return jsonify(res)

@app.route("/api/check-status")
@login_required("admin", "operator")
def api_check_status():
    try:
        ids = _int_list([x for x in request.args.get("ids", "").split(",") if x])
        since = datetime.strptime(request.args.get("since", ""),
                                  "%Y-%m-%d %H:%M:%S.%f").strftime("%Y-%m-%d %H:%M:%S.%f")
    except ValueError:
        return jsonify(message="Parameter tidak valid."), 400
    return jsonify(db.check_status(ids, since))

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

    for key, mx in (("location", 100), ("description", 3000)):
        v = (src.get(key) or "").strip()
        if len(v) > mx:
            err[key] = f"Maksimal {mx} karakter."
        d[key] = v or None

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

# ---------- halaman perangkat ----------
@app.route("/devices")
@login_required()
def devices():
    engine, devs, summary = db.list_devices()
    q = request.args.get("q", "").strip()
    st = request.args.get("status", "")
    tp = request.args.get("type", "")
    ql = q.lower()
    rows = [d for d in devs
            if (not st or d["status"] == st) and (not tp or d["device_type"] == tp)
            and (not ql or ql in " ".join([d["name"], d["ip_address"], d["device_type"], d["location"],
                                           d["all_ips"], d["all_macs"]]).lower())]
    count = len(rows)
    pages = max((count + PER_PAGE - 1) // PER_PAGE, 1)
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    rows = rows[(page - 1) * PER_PAGE: page * PER_PAGE]
    return render_template("devices.html", user=g.user, active="devices", devices=rows,
                           summary=summary, q=q, st=st, tp=tp, types=TYPES,
                           count=count, page=page, pages=pages)

def _blank_iface():
    return {"id": "", "label": "ethernet", "ip_address": "", "mac_address": "",
            "check_method": "auto", "tcp_port": ""}

@app.route("/devices/new", methods=["GET", "POST"])
@login_required("admin", "operator")
def device_new():
    form, errors, iface_rows = {"check_method": "auto", "is_active": "1"}, {}, [_blank_iface()]
    if request.method == "POST":
        form = request.form
        iface_rows = _interface_rows(request.form, legacy=False) or iface_rows
        data, errors = parse_device(request.form, g.user["role"] == "admin")
        if not errors:
            try:
                did = db.create_device(data)
            except db.DuplicateIP as e:
                errors["interfaces"] = f"IP {e.args[0] if e.args else ''} sudah terdaftar di perangkat lain."
            else:
                audit("device.create", "success", g.user, object_type="device",
                      object_id=str(did), details=data)
                flash(f"Perangkat {data['name']} ditambahkan.", "success")
                return redirect(url_for("devices"))
    return render_template("device_form.html", user=g.user, active="devices", form=form, errors=errors,
                           types=TYPES, mode="new", iface_rows=iface_rows, labels=LABELS, max_ifaces=MAX_IFACES)

@app.route("/devices/<int:did>/edit", methods=["GET", "POST"])
@login_required("admin", "operator")
def device_edit(did):
    dev = db.get_device(did) or abort(404)
    form, errors = {k: ("" if v is None else v) for k, v in dev.items()}, {}
    iface_rows = [{"id": i["id"], "label": i["label"] or "", "ip_address": i["ip_address"],
                   "mac_address": i["mac_address"] or "", "check_method": i["check_method"],
                   "tcp_port": i["tcp_port"] or ""} for i in db.get_interfaces(did)]
    if request.method == "POST":
        form = request.form
        iface_rows = _interface_rows(request.form, legacy=False) or iface_rows
        data, errors = parse_device(request.form, g.user["role"] == "admin", existing=dev)
        if not errors:
            try:
                changes = db.update_device(did, data)
            except db.DuplicateIP as e:
                errors["interfaces"] = f"IP {e.args[0] if e.args else ''} sudah dipakai perangkat lain."
            else:
                if changes is None:
                    abort(404)
                audit("device.update", "success", g.user, object_type="device",
                      object_id=str(did), details=changes)
                flash(f"Perangkat {data['name']} diperbarui.", "success")
                return redirect(url_for("devices"))
    return render_template("device_form.html", user=g.user, active="devices", form=form, errors=errors,
                           types=TYPES, mode="edit", iface_rows=iface_rows, labels=LABELS, max_ifaces=MAX_IFACES)

@app.route("/devices/<int:did>/delete", methods=["POST"])
@login_required("admin")
def device_delete(did):
    row = db.delete_device(did)
    if row is None:
        abort(404)
    audit("device.delete", "success", g.user, object_type="device", object_id=str(did),
          details={"name": row["name"], "ip": row["ip_address"]})
    flash(f"Perangkat {row['name']} dihapus.", "success")
    return redirect(url_for("devices"))

@app.route("/devices/<int:did>/identify", methods=["POST"])
@login_required("admin", "operator")
def device_identify(did):
    db.get_device(did) or abort(404)
    db.request_identity([did])
    audit("device.identify", "success", g.user, object_type="device", object_id=str(did))
    flash("Deteksi hostname dan MAC dijadwalkan. Hasilnya muncul dalam beberapa detik.", "success")
    return redirect(url_for("device_detail", did=did))

@app.route("/devices/identify-all", methods=["POST"])
@login_required("admin", "operator")
def devices_identify_all():
    n = db.request_identity(None)
    audit("device.identify", "success", g.user, object_type="device", details={"count": n})
    flash(f"Deteksi hostname dan MAC dijadwalkan ulang untuk semua perangkat aktif.", "success")
    return redirect(url_for("devices"))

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
               "location": row.get("location") or "", "description": row.get("description") or "",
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

@app.route("/devices/import", methods=["GET", "POST"])
@login_required("admin", "operator")
def device_import():
    results = None
    if request.method == "POST":
        f = request.files.get("file")
        if not f or not f.filename:
            flash("Pilih file CSV terlebih dahulu.", "error")
        else:
            raw = f.read(1_000_001)
            if len(raw) > 1_000_000:
                flash("File terlalu besar (maksimal 1 MB).", "error")
            else:
                try:
                    results = run_import(raw.decode("utf-8-sig"))
                except UnicodeDecodeError:
                    flash("File harus berenkode UTF-8.", "error")
    return render_template("import.html", user=g.user, active="devices",
                           results=results, types=TYPES)

@app.route("/devices/import/template")
@login_required("admin", "operator")
def device_import_template():
    body = ("name,type,location,description,check_method,port,interval,ethernet_ip,ethernet_mac,wifi_ip,wifi_mac\n"
            "Main Router,Router,Lantai 1,Router utama,icmp,,,192.168.1.1,,,\n"
            "Office PC 01,Client PC,Lantai 1,PC staf,auto,445,,192.168.6.11,AA:BB:CC:DD:EE:01,192.168.6.111,AA:BB:CC:DD:EE:02\n")
    return Response(body, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=devices_template.csv"})


# ---------- network mapping ----------

@app.route("/network-map")
@login_required()
def network_map():
    return render_template(
        "network_map.html",
        user=g.user,
        active="network-map"
    )


@app.route("/api/topology")
@login_required()
def api_topology():
    return jsonify(db.get_topology())

@app.route("/api/devices/<int:did>", methods=["GET"])
@login_required("admin", "operator")
def api_device_detail(did):
    dev = db.get_device(did)

    if not dev:
        return jsonify(message="Perangkat tidak ditemukan."), 404

    fields = (
        "id",
        "name",
        "ip_address",
        "hostname",
        "mac_address",
        "device_type",
        "location",
        "description",
        "check_method",
        "tcp_port",
        "interval_seconds",
        "is_active",
    )

    ifs = [{"id": i["id"], "label_text": LABELS.get(i["label"]), "ip_address": i["ip_address"],
            "mac_address": i["mac_address"]} for i in db.get_interfaces(did)]
    return jsonify(device={key: dev.get(key) for key in fields}, interfaces=ifs)


@app.route("/api/devices/<int:did>", methods=["PUT"])
@login_required("admin", "operator")
def api_device_update(did):
    dev = db.get_device(did)

    if not dev:
        return jsonify(message="Perangkat tidak ditemukan."), 404

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(message="Format data tidak valid."), 400

    parsed, errors = parse_device(
        data,
        g.user["role"] == "admin",
        existing=dev
    )

    if errors:
        return jsonify(
            message="Periksa kembali data perangkat.",
            errors=errors
        ), 400

    try:
        changes = db.update_device(did, parsed)
    except db.DuplicateIP:
        return jsonify(message="IP address sudah dipakai perangkat lain."), 409
    except Exception:
        log.exception("Gagal memperbarui perangkat melalui Network Map")
        return jsonify(message="Gagal memperbarui perangkat."), 500

    if changes is None:
        return jsonify(message="Perangkat tidak ditemukan."), 404

    audit(
        "device.update",
        "success",
        g.user,
        object_type="device",
        object_id=str(did),
        details=changes
    )

    return jsonify(message="Perangkat berhasil diperbarui.")


@app.route("/api/devices/<int:did>", methods=["DELETE"])
@login_required("admin")
def api_device_delete(did):
    try:
        row = db.delete_device(did)
    except Exception:
        log.exception("Gagal menghapus perangkat melalui Network Map")
        return jsonify(message="Gagal menghapus perangkat."), 500

    if not row:
        return jsonify(message="Perangkat tidak ditemukan."), 404

    audit(
        "device.delete",
        "success",
        g.user,
        object_type="device",
        object_id=str(did),
        details={
            "name": row["name"],
            "ip": row["ip_address"]
        }
    )

    return jsonify(message="Perangkat berhasil dihapus.")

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


@app.route("/api/topology/nodes/position", methods=["POST"])
@login_required("admin", "operator")
def api_topology_node_position():
    data = _topology_json()

    try:
        device_id = _topology_int(data.get("device_id"))
        x = float(data.get("x"))
        y = float(data.get("y"))

        if not math.isfinite(x) or not math.isfinite(y):
            raise ValueError
        if abs(x) > 100000 or abs(y) > 100000:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        return jsonify(message="ID perangkat atau posisi tidak valid."), 400

    try:
        db.save_node_position(device_id, x, y)
    except Exception:
        log.exception("Gagal menyimpan posisi node")
        return jsonify(message="Gagal menyimpan posisi perangkat."), 500

    audit(
        "topology.node_position",
        "success",
        g.user,
        object_type="device",
        object_id=str(device_id),
        details={"x": x, "y": y}
    )
    return jsonify(message="Posisi perangkat berhasil disimpan.")


@app.route("/api/topology/links", methods=["POST"])
@login_required("admin", "operator")
def api_topology_link_create():
    data = _topology_json()

    try:
        source_id = _topology_int(data.get("source_device_id"))
        target_id = _topology_int(data.get("target_device_id"))

        link_type = _topology_text(
            data.get("link_type", "unknown"), 30, "Jenis koneksi", True
        )
        source_interface = _topology_text(
            data.get("source_interface"), 100, "Interface sumber"
        )
        target_interface = _topology_text(
            data.get("target_interface"), 100, "Interface tujuan"
        )
        notes = _topology_text(data.get("notes"), 2000, "Catatan")

        if source_id == target_id:
            raise ValueError("Perangkat sumber dan tujuan tidak boleh sama.")

    except (ValueError, TypeError) as exc:
        return jsonify(message=str(exc) or "Data koneksi tidak valid."), 400

    try:
        link_id = db.add_topology_link(
            source_id,
            target_id,
            link_type,
            source_interface,
            target_interface,
            notes
        )
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        log.exception("Gagal menambahkan koneksi topology")
        return jsonify(message="Gagal menambahkan koneksi."), 500

    audit(
        "topology.link_create",
        "success",
        g.user,
        object_type="topology_link",
        object_id=str(link_id),
        details={
            "source_device_id": source_id,
            "target_device_id": target_id,
            "link_type": link_type
        }
    )
    return jsonify(message="Koneksi berhasil ditambahkan.", id=link_id), 201


@app.route("/api/topology/links/<int:link_id>", methods=["PUT"])
@login_required("admin", "operator")
def api_topology_link_update(link_id):
    data = _topology_json()

    existing = next(
        (link for link in db.get_topology()["links"]
         if link["id"] == link_id),
        None
    )

    if not existing:
        return jsonify(message="Koneksi tidak ditemukan."), 404
    if existing["link_origin"] != "manual":
        return jsonify(message="Koneksi otomatis tidak dapat diedit."), 403

    try:
        source_id = _topology_int(data.get("source_device_id"))
        target_id = _topology_int(data.get("target_device_id"))

        link_type = _topology_text(
            data.get("link_type"), 30, "Jenis koneksi", True
        )
        source_interface = _topology_text(
            data.get("source_interface"), 100, "Interface sumber"
        )
        target_interface = _topology_text(
            data.get("target_interface"), 100, "Interface tujuan"
        )
        verification_status = data.get(
            "verification_status", "confirmed"
        )
        notes = _topology_text(data.get("notes"), 2000, "Catatan")

        if source_id == target_id:
            raise ValueError("Perangkat sumber dan tujuan tidak boleh sama.")
        if verification_status not in ("confirmed", "unverified", "stale"):
            raise ValueError("Status verifikasi tidak valid.")

    except (ValueError, TypeError) as exc:
        return jsonify(message=str(exc) or "Data koneksi tidak valid."), 400

    try:
        updated = db.update_topology_link(
            link_id,
            source_id,
            target_id,
            link_type,
            source_interface,
            target_interface,
            verification_status,
            notes
        )
    except ValueError as exc:
        return jsonify(message=str(exc)), 400
    except Exception:
        log.exception("Gagal memperbarui koneksi topology")
        return jsonify(message="Gagal memperbarui koneksi."), 500

    if not updated:
        return jsonify(message="Koneksi tidak berubah atau tidak ditemukan."), 409

    audit(
        "topology.link_update",
        "success",
        g.user,
        object_type="topology_link",
        object_id=str(link_id)
    )
    return jsonify(message="Koneksi berhasil diperbarui.")


@app.route("/api/topology/links/<int:link_id>", methods=["DELETE"])
@login_required("admin", "operator")
def api_topology_link_delete(link_id):
    existing = next(
        (link for link in db.get_topology()["links"]
         if link["id"] == link_id),
        None
    )

    if not existing:
        return jsonify(message="Koneksi tidak ditemukan."), 404
    if existing["link_origin"] != "manual":
        return jsonify(message="Koneksi otomatis tidak dapat dihapus."), 403

    try:
        deleted = db.delete_topology_link(link_id)
    except Exception:
        log.exception("Gagal menghapus koneksi topology")
        return jsonify(message="Gagal menghapus koneksi."), 500

    if not deleted:
        return jsonify(message="Koneksi gagal dihapus."), 409

    audit(
        "topology.link_delete",
        "success",
        g.user,
        object_type="topology_link",
        object_id=str(link_id)
    )
    return jsonify(message="Koneksi berhasil dihapus.")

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

@app.route("/speedtest")
@login_required()
def speedtest_page():
    ip = _client_ip()
    return render_template(
        "speedtest.html", user=g.user, active="speedtest", client_ip=ip,
        dev=db.find_device_by_ip(ip), is_local=ip in ("127.0.0.1", "::1"),
        can_run=g.user["role"] in ("admin", "operator"), history=db.list_speedtests(),
        cfg={"duration": ST_DURATION, "streams": ST_STREAMS, "pings": ST_PINGS})

@app.route("/api/speedtest/whoami")
@login_required()
def api_speedtest_whoami():
    ip = _client_ip()
    dev = db.find_device_by_ip(ip)
    host = hostlookup.clean(dev["hostname"]) if dev and dev.get("hostname") else None
    host = host or hostlookup.lookup(ip)
    return jsonify(ip=ip, registered=bool(dev), name=dev["name"] if dev else None, hostname=host, label=LABELS.get(dev["label"]) if dev else None)

@app.route("/api/speedtest/start", methods=["POST"])
@login_required("admin", "operator")
def api_speedtest_start():
    with _st_lock:
        a = _st_state["active"]
        if a and monotonic() < a["until"]:
            return jsonify(message="Ada speedtest lain yang sedang berjalan. Coba lagi sebentar."), 409
        token = secrets.token_urlsafe(16)
        _st_state["active"] = {"token": token, "ip": _client_ip(),
                               "until": monotonic() + ST_MAX_SECONDS}
    return jsonify(token=token, duration=ST_DURATION, streams=ST_STREAMS, pings=ST_PINGS)

@app.route("/api/speedtest/abort", methods=["POST"])
@login_required("admin", "operator")
def api_speedtest_abort():
    _st_release((request.get_json(silent=True) or {}).get("token", ""))
    return jsonify(ok=True)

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

@app.route("/api/speedtest/result", methods=["POST"])
@login_required("admin", "operator")
def api_speedtest_result():
    data = request.get_json(silent=True) or {}
    token, ip = str(data.get("token", "")), _client_ip()
    if not _st_valid(token, ip):
        return jsonify(message="Sesi tes tidak valid atau sudah kedaluwarsa."), 400
    try:
        ping = _num(data.get("ping_ms"), 0, 10000)
        jitter = _num(data.get("jitter_ms"), 0, 10000)
        down = _num(data.get("download_mbps"), 0, 100000)
        up = _num(data.get("upload_mbps"), 0, 100000)
        dur = _num(data.get("duration_seconds"), 1, 60)
        streams = _num(data.get("streams"), 1, 16)
    except ValueError:
        return jsonify(message="Data hasil tidak valid."), 400
    if ping is None and down is None and up is None:
        return jsonify(message="Tidak ada hasil untuk disimpan."), 400
    note = "Dibuka dari server sendiri (loopback)" if ip in ("127.0.0.1", "::1") else None
    dev = db.find_device_by_ip(ip)   # perangkat ditentukan server dari IP, bukan dari klien
    host = (hostlookup.clean(dev["hostname"]) if dev and dev.get("hostname") else None) or hostlookup.lookup(ip)
    rid = db.save_speedtest(ip, dev, g.user, ping, jitter, down, up,
                            int(dur) if dur else None, int(streams) if streams else None,
                            note, host, dev.get("label") if dev else None)
    _st_release(token)
    audit("speedtest.run", "success", g.user,
          object_type="device" if dev else None, object_id=str(dev["id"]) if dev else None,
          details={"client_ip": ip, "ping_ms": ping, "jitter_ms": jitter,
                   "download_mbps": down, "upload_mbps": up})
    return jsonify(id=rid)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host=os.getenv("WEB_HOST", "127.0.0.1"), port=5000, threaded=True)