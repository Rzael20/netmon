import csv
import io
import ipaddress
import logging
import os
import secrets
import string
import re
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlencode
from functools import wraps

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from flask import (Flask, Response, abort, flash, g, jsonify, redirect,
                   render_template, request, session, url_for)

from . import db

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
    return jsonify([{k: d[k] for k in keys} for d in devs if d["status"] != "maintenance"])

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
def parse_device(src, is_admin, existing=None):
    err, d = {}, {}
    d["name"] = (src.get("name") or "").strip()
    if not d["name"] or len(d["name"]) > 100:
        err["name"] = "Nama wajib diisi (maksimal 100 karakter)."

    ip = (src.get("ip_address") or "").strip()
    try:
        d["ip_address"] = str(ipaddress.IPv4Address(ip))
    except ValueError:
        d["ip_address"] = ip
        err["ip_address"] = "Alamat IPv4 tidak valid."

    d["device_type"] = (src.get("device_type") or "").strip()
    if d["device_type"] not in TYPES:
        err["device_type"] = "Pilih tipe perangkat: " + ", ".join(TYPES) + "."

    for key, mx in (("location", 100), ("description", 500)):
        v = (src.get(key) or "").strip()
        if len(v) > mx:
            err[key] = f"Maksimal {mx} karakter."
        d[key] = v or None

    raw = (src.get("mac_address") or "").strip()
    d["mac_address"] = None
    if raw:
        h = raw.replace(":", "").replace("-", "")
        if len(h) == 12 and all(c in string.hexdigits for c in h):
            d["mac_address"] = ":".join(h[i:i + 2] for i in range(0, 12, 2)).upper()
        else:
            err["mac_address"] = "Format MAC tidak valid (contoh AA:BB:CC:DD:EE:FF)."

    # Metode pemeriksaan: auto (TCP -> ICMP -> ARP), atau satu metode saja
    d["check_method"] = (src.get("check_method") or "auto").strip().lower()
    if d["check_method"] not in ("auto", "icmp", "tcp", "arp"):
        err["check_method"] = "Metode harus auto, icmp, tcp, atau arp."

    # Port TCP: wajib untuk metode tcp, opsional untuk auto
    d["tcp_port"] = None
    if d["check_method"] in ("tcp", "auto"):
        raw_port = (src.get("tcp_port") or "").strip()
        if raw_port or d["check_method"] == "tcp":
            try:
                p = int(raw_port)
                if not 1 <= p <= 65535:
                    raise ValueError
                d["tcp_port"] = p
            except ValueError:
                err["tcp_port"] = "Port TCP harus 1–65535" + (
                    " (wajib untuk metode TCP)." if d["check_method"] == "tcp" else ".")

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
            and (not ql or ql in " ".join([d["name"], d["ip_address"], d["device_type"], d["location"]]).lower())]
    count = len(rows)
    pages = max((count + PER_PAGE - 1) // PER_PAGE, 1)
    page = min(max(request.args.get("page", 1, type=int), 1), pages)
    rows = rows[(page - 1) * PER_PAGE: page * PER_PAGE]
    return render_template("devices.html", user=g.user, active="devices", devices=rows,
                           summary=summary, q=q, st=st, tp=tp, types=TYPES,
                           count=count, page=page, pages=pages)

@app.route("/devices/new", methods=["GET", "POST"])
@login_required("admin", "operator")
def device_new():
    form, errors = {"check_method": "auto", "is_active": "1"}, {}
    if request.method == "POST":
        form = request.form
        data, errors = parse_device(request.form, g.user["role"] == "admin")
        if not errors:
            try:
                did = db.create_device(data)
            except db.DuplicateIP:
                errors["ip_address"] = "IP address sudah terdaftar."
            else:
                audit("device.create", "success", g.user, object_type="device",
                      object_id=str(did), details=data)
                flash(f"Perangkat {data['name']} ditambahkan.", "success")
                return redirect(url_for("devices"))
    return render_template("device_form.html", user=g.user, active="devices",
                           form=form, errors=errors, types=TYPES, mode="new")

@app.route("/devices/<int:did>/edit", methods=["GET", "POST"])
@login_required("admin", "operator")
def device_edit(did):
    dev = db.get_device(did) or abort(404)
    form, errors = {k: ("" if v is None else v) for k, v in dev.items()}, {}
    if request.method == "POST":
        form = request.form
        data, errors = parse_device(request.form, g.user["role"] == "admin", existing=dev)
        if not errors:
            try:
                changes = db.update_device(did, data)
            except db.DuplicateIP:
                errors["ip_address"] = "IP address sudah dipakai perangkat lain."
            else:
                if changes is None:
                    abort(404)
                audit("device.update", "success", g.user, object_type="device",
                      object_id=str(did), details=changes)
                flash(f"Perangkat {data['name']} diperbarui.", "success")
                return redirect(url_for("devices"))
    return render_template("device_form.html", user=g.user, active="devices",
                           form=form, errors=errors, types=TYPES, mode="edit")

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

# ---------- impor CSV ----------
def run_import(text):
    first = text.splitlines()[0] if text.strip() else ""
    delim = ";" if first.count(";") > first.count(",") else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    names = [(h or "").strip().lower() for h in (reader.fieldnames or [])]
    reader.fieldnames = names
    if not {"name", "ip"} <= set(names):
        return {"error": "Kolom wajib tidak ditemukan: name dan ip."}
    is_admin = g.user["role"] == "admin"
    out, ok = [], 0
    for n, row in enumerate(reader, start=2):
        if n > 1001:
            out.append((n, "", "Dilewati: maksimal 1000 baris per impor."))
            break
        ptype = (row.get("type") or "Other").strip()
        src = {"name": row.get("name") or "", "ip_address": row.get("ip") or "",
               "device_type": TYPE_MAP.get(ptype.lower(), ptype),
               "location": row.get("location") or "", "description": row.get("description") or "",
               "check_method": (row.get("check_method") or "auto"),
               "tcp_port": row.get("port") or "", "interval_seconds": row.get("interval") or "",
               "is_active": "1"}
        data, errs = parse_device(src, is_admin)
        if not errs:
            try:
                db.create_device(data)
                ok += 1
                out.append((n, data["ip_address"], "Berhasil"))
                continue
            except db.DuplicateIP:
                errs["ip_address"] = "IP sudah terdaftar"
        out.append((n, src["ip_address"], "Ditolak: " + "; ".join(errs.values())))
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
    body = ("name,ip,type,location,description,check_method,port,interval\n"
            "Main Router,192.168.1.1,Router,Lantai 1,Router utama,icmp,,\n"
            "Office PC 01,192.168.6.11,Client PC,Lantai 1,PC staf,tcp,445,\n")
    return Response(body, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=devices_template.csv"})

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(host="127.0.0.1", port=5000)