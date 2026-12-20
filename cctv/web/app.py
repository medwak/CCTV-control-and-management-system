"""Flask web UI + JSON API."""
import functools
import hmac
import secrets
import time
from pathlib import Path
from flask import (Flask, Response, abort, flash, g, jsonify, redirect, render_template,
                   request, send_file, send_from_directory, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash
from ..drivers import DRIVERS, DriverError
from ..recorder import delete_recording, disk_usage

ROLES = ("viewer", "operator", "admin")
RANK = {r: i for i, r in enumerate(ROLES)}
MODES = ("off", "continuous", "motion")


def create_app(db, cfg, manager):
    app = Flask(__name__)
    app.secret_key = cfg.secret_key()
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      MAX_CONTENT_LENGTH=1 << 20)
    app.db, app.cfg, app.manager = db, cfg, manager
    fails = {}  # ip -> [count, first_ts]  (login throttling)

    # ---------- helpers ----------
    @app.template_filter("ts")
    def fmt_ts(v):
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v)) if v else "-"

    @app.template_filter("size")
    def fmt_size(n):
        n = float(n or 0)
        for u in ("B", "KB", "MB", "GB", "TB"):
            if n < 1024:
                return f"{n:.1f} {u}"
            n /= 1024
        return f"{n:.1f} PB"

    def current_user():
        uid = session.get("uid")
        if not uid:
            return None
        u = db.one("SELECT id,username,role,active FROM users WHERE id=?", (uid,))
        return u if u and u["active"] else None

    def need(role):
        def deco(fn):
            @functools.wraps(fn)
            def wrap(*a, **k):
                if g.user is None:
                    if request.path.startswith("/api/") or request.path.startswith(("/stream", "/snapshot")):
                        return jsonify(error="login required"), 401
                    return redirect(url_for("login", next=request.path))
                if RANK[g.user["role"]] < RANK[role]:
                    if request.path.startswith("/api/"):
                        return jsonify(error="forbidden"), 403
                    abort(403)
                return fn(*a, **k)
            return wrap
        return deco

    def audit(action, detail=""):
        db.audit(g.user["username"] if g.user else None, action, detail)

    @app.before_request
    def load():
        g.user = current_user()
        if "csrf" not in session:
            session["csrf"] = secrets.token_hex(16)
        if request.method == "POST" and request.endpoint != "static":
            tok = request.form.get("csrf") or request.headers.get("X-CSRF-Token", "")
            if not hmac.compare_digest(tok, session["csrf"]):
                abort(400, "bad CSRF token")

    @app.after_request
    def headers(r):
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["X-Frame-Options"] = "DENY"
        r.headers["Referrer-Policy"] = "same-origin"
        r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data:; "
                                                "media-src 'self'; style-src 'self'; script-src 'self'")
        return r

    @app.context_processor
    def inject():
        return {"user": g.get("user"), "csrf": session.get("csrf", ""), "RANK": RANK}

    def cam_or_404(cid):
        c = db.one("SELECT * FROM cameras WHERE id=?", (cid,))
        if not c:
            abort(404)
        return c

    # ---------- auth ----------
    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            ip = request.remote_addr or "?"
            cnt, first = fails.get(ip, [0, time.time()])
            if time.time() - first > 300:
                cnt, first = 0, time.time()
            if cnt >= 5:
                flash("Too many attempts. Try again in a few minutes.")
                return render_template("login.html"), 429
            u = db.one("SELECT * FROM users WHERE username=?", (request.form.get("username", "").strip(),))
            if u and u["active"] and check_password_hash(u["pw_hash"], request.form.get("password", "")):
                fails.pop(ip, None)
                session.clear()
                session["uid"], session["csrf"] = u["id"], secrets.token_hex(16)
                db.audit(u["username"], "login")
                nxt = request.args.get("next", "")
                return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
            fails[ip] = [cnt + 1, first]
            db.audit(request.form.get("username", "")[:50], "login_failed", ip)
            flash("Invalid username or password.")
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        if g.user:
            audit("logout")
        session.clear()
        return redirect(url_for("login"))

    # ---------- live ----------
    @app.route("/")
    @need("viewer")
    def dashboard():
        cams = db.q("SELECT * FROM cameras ORDER BY name")
        for c in cams:
            c["status"] = manager.status(c["id"])
        open_ev = db.one("SELECT COUNT(*) n FROM events WHERE ack_ts IS NULL AND kind IN ('motion','offline')")["n"]
        return render_template("dashboard.html", cams=cams, open_ev=open_ev, disk=disk_usage(cfg))

    @app.route("/camera/<int:cid>")
    @need("viewer")
    def camera_page(cid):
        cam = cam_or_404(cid)
        cam["status"] = manager.status(cid)
        events = db.q("SELECT * FROM events WHERE camera_id=? ORDER BY ts DESC LIMIT 15", (cid,))
        return render_template("camera.html", cam=cam, events=events)

    @app.route("/stream/<int:cid>")
    @need("viewer")
    def stream(cid):
        cam_or_404(cid)

        def gen():
            last = None
            while True:
                jpg = manager.jpeg(cid)
                if jpg is None:
                    time.sleep(0.5)
                    if cid not in manager.workers:
                        return
                    continue
                if jpg is not last:
                    last = jpg
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                           str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                time.sleep(0.05)
        return Response(gen(), mimetype="multipart/x-mixed-replace; boundary=frame",
                        headers={"Cache-Control": "no-store"})

    @app.route("/snapshot/<int:cid>.jpg")
    @need("viewer")
    def snapshot(cid):
        jpg = manager.jpeg(cid)
        if jpg is None:
            abort(404)
        return Response(jpg, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.route("/snapshots/<path:name>")
    @need("viewer")
    def snapshot_file(name):
        return send_from_directory(cfg.snap_dir, name)

    @app.post("/api/cameras/<int:cid>/ptz")
    @need("operator")
    def api_ptz(cid):
        cam_or_404(cid)
        d = request.get_json(silent=True) or {}
        act = d.get("action")
        try:
            if act == "move":
                clamp = lambda v: max(-1.0, min(1.0, float(v)))
                st = manager.ptz(cid, "move", pan=clamp(d.get("pan", 0)), tilt=clamp(d.get("tilt", 0)),
                                 zoom=clamp(d.get("zoom", 0)))
            elif act in ("goto", "set"):
                n = int(d.get("preset"))
                if not 1 <= n <= 255:
                    raise ValueError
                st = manager.ptz(cid, act, preset=n)
                audit(f"ptz_{act}", f"camera {cid} preset {n}")
            elif act == "stop":
                st = manager.ptz(cid, "stop")
            else:
                return jsonify(error="bad action"), 400
        except (ValueError, TypeError):
            return jsonify(error="bad parameters"), 400
        except DriverError as e:
            return jsonify(error=str(e)), 409
        return jsonify(ok=True, state=st)

    @app.get("/api/cameras")
    @need("viewer")
    def api_cameras():
        out = []
        for c in db.q("SELECT id,name,location,driver,enabled,record_mode FROM cameras ORDER BY name"):
            c["status"] = manager.status(c["id"])
            out.append(c)
        return jsonify(out)

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, cameras=len(manager.workers))

    # ---------- recordings ----------
    @app.route("/recordings")
    @need("viewer")
    def recordings():
        cid = request.args.get("camera", type=int)
        day = request.args.get("date", "")
        sql, args = "SELECT r.*, c.name cam FROM recordings r JOIN cameras c ON c.id=r.camera_id WHERE 1=1", []
        if cid:
            sql += " AND r.camera_id=?"; args.append(cid)
        if day:
            try:
                t = time.mktime(time.strptime(day, "%Y-%m-%d"))
                sql += " AND r.started>=? AND r.started<?"; args += [t, t + 86400]
            except ValueError:
                flash("Bad date.")
        rows = db.q(sql + " ORDER BY r.started DESC LIMIT 200", args)
        return render_template("recordings.html", rows=rows, cams=db.q("SELECT id,name FROM cameras ORDER BY name"),
                               sel=cid, day=day, disk=disk_usage(cfg))

    def rec_or_404(rid):
        r = db.one("SELECT * FROM recordings WHERE id=?", (rid,))
        if not r:
            abort(404)
        p = (cfg.rec_dir / r["path"]).resolve()
        if cfg.rec_dir not in p.parents or not p.exists():
            abort(404)
        return r, p

    @app.route("/recordings/<int:rid>/file")
    @need("viewer")
    def rec_file(rid):
        r, p = rec_or_404(rid)
        dl = request.args.get("dl") == "1"
        if dl:
            audit("download", f"recording {rid}")
        return send_file(p, mimetype="video/mp4", conditional=True, as_attachment=dl,
                         download_name=f"cam{r['camera_id']}_{int(r['started'])}.mp4")

    @app.post("/recordings/<int:rid>/lock")
    @need("operator")
    def rec_lock(rid):
        r = db.one("SELECT locked FROM recordings WHERE id=?", (rid,))
        if not r:
            abort(404)
        db.x("UPDATE recordings SET locked=? WHERE id=?", (0 if r["locked"] else 1, rid))
        audit("lock" if not r["locked"] else "unlock", f"recording {rid}")
        return redirect(request.referrer or url_for("recordings"))

    @app.post("/recordings/<int:rid>/delete")
    @need("admin")
    def rec_delete(rid):
        delete_recording(db, cfg, rid)
        audit("delete_recording", str(rid))
        return redirect(request.referrer or url_for("recordings"))

    # ---------- events ----------
    @app.route("/events")
    @need("viewer")
    def events():
        kind = request.args.get("kind", "")
        sql, args = ("SELECT e.*, c.name cam FROM events e LEFT JOIN cameras c ON c.id=e.camera_id WHERE 1=1", [])
        if kind in ("motion", "offline", "online"):
            sql += " AND e.kind=?"; args.append(kind)
        if request.args.get("open") == "1":
            sql += " AND e.ack_ts IS NULL"
        return render_template("events.html", rows=db.q(sql + " ORDER BY e.ts DESC LIMIT 200", args), kind=kind)

    @app.post("/events/<int:eid>/ack")
    @need("operator")
    def ack(eid):
        db.x("UPDATE events SET ack_by=?, ack_ts=? WHERE id=? AND ack_ts IS NULL", (g.user["username"], time.time(), eid))
        return redirect(request.referrer or url_for("events"))

    @app.post("/events/ack-all")
    @need("operator")
    def ack_all():
        db.x("UPDATE events SET ack_by=?, ack_ts=? WHERE ack_ts IS NULL", (g.user["username"], time.time()))
        audit("ack_all")
        return redirect(url_for("events"))

    # ---------- admin: cameras ----------
    def parse_camera(form, existing=None):
        name = form.get("name", "").strip()[:80]
        driver = form.get("driver", "sim")
        mode = form.get("record_mode", "motion")
        url = form.get("url", "").strip()
        try:
            sens = int(form.get("motion_sensitivity", 5)); ret = int(form.get("retention_days", 14))
        except ValueError:
            return None, "Sensitivity and retention must be numbers."
        if not name:
            return None, "Name is required."
        if driver not in DRIVERS or mode not in MODES:
            return None, "Invalid driver or recording mode."
        if not 1 <= sens <= 10 or not 1 <= ret <= 3650:
            return None, "Sensitivity must be 1-10 and retention 1-3650 days."
        if driver in ("rtsp", "onvif") and not url.lower().startswith(("rtsp://", "rtsps://", "http://", "https://")):
            return None, "RTSP/ONVIF cameras need an rtsp:// or http(s):// URL."
        pw = form.get("password", "")
        if existing and not pw:
            pw = existing["password"]   # blank = keep
        return dict(name=name, location=form.get("location", "").strip()[:120], driver=driver, url=url,
                    username=form.get("username", "").strip(), password=pw,
                    enabled=1 if form.get("enabled") else 0, record_mode=mode,
                    motion_sensitivity=sens, retention_days=ret), None

    @app.route("/admin/cameras")
    @need("admin")
    def admin_cameras():
        return render_template("cameras_admin.html", cams=db.q("SELECT * FROM cameras ORDER BY name"),
                               drivers=DRIVERS, modes=MODES, edit=None)

    @app.route("/admin/cameras/<int:cid>/edit")
    @need("admin")
    def admin_camera_edit(cid):
        return render_template("cameras_admin.html", cams=db.q("SELECT * FROM cameras ORDER BY name"),
                               drivers=DRIVERS, modes=MODES, edit=cam_or_404(cid))

    @app.post("/admin/cameras/save")
    @need("admin")
    def admin_camera_save():
        cid = request.form.get("id", type=int)
        existing = cam_or_404(cid) if cid else None
        data, err = parse_camera(request.form, existing)
        if err:
            flash(err)
            return redirect(request.referrer or url_for("admin_cameras"))
        if existing:
            db.x("UPDATE cameras SET name=?,location=?,driver=?,url=?,username=?,password=?,enabled=?,record_mode=?,"
                 "motion_sensitivity=?,retention_days=? WHERE id=?", (*data.values(), cid))
            audit("camera_update", f"{cid} {data['name']}")
        else:
            cid = db.x("INSERT INTO cameras(name,location,driver,url,username,password,enabled,record_mode,"
                       "motion_sensitivity,retention_days,created) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (*data.values(), time.time()))
            audit("camera_add", f"{cid} {data['name']}")
        manager.reload_camera(cid)
        flash("Camera saved.")
        return redirect(url_for("admin_cameras"))

    @app.post("/admin/cameras/<int:cid>/delete")
    @need("admin")
    def admin_camera_delete(cid):
        cam = cam_or_404(cid)
        manager.stop_camera(cid)
        for r in db.q("SELECT id FROM recordings WHERE camera_id=?", (cid,)):
            delete_recording(db, cfg, r["id"])
        db.x("DELETE FROM cameras WHERE id=?", (cid,))
        audit("camera_delete", f"{cid} {cam['name']}")
        return redirect(url_for("admin_cameras"))

    # ---------- admin: users, settings, audit ----------
    @app.route("/admin/users", methods=["GET", "POST"])
    @need("admin")
    def admin_users():
        if request.method == "POST":
            f = request.form
            act, uname = f.get("action"), f.get("username", "").strip()
            if act == "create":
                if not uname or len(f.get("password", "")) < 8 or f.get("role") not in ROLES:
                    flash("Username, role and a password of at least 8 characters are required.")
                elif db.one("SELECT 1 FROM users WHERE username=?", (uname,)):
                    flash("That username exists.")
                else:
                    db.x("INSERT INTO users(username,pw_hash,role,created) VALUES(?,?,?,?)",
                         (uname, generate_password_hash(f["password"]), f["role"], time.time()))
                    audit("user_create", f"{uname} ({f['role']})")
            elif act in ("toggle", "reset", "delete"):
                u = db.one("SELECT * FROM users WHERE id=?", (f.get("id", type=int),))
                if not u:
                    abort(404)
                if u["id"] == g.user["id"] and act != "reset":
                    flash("You cannot disable or delete your own account.")
                elif act == "toggle":
                    db.x("UPDATE users SET active=? WHERE id=?", (0 if u["active"] else 1, u["id"]))
                    audit("user_toggle", u["username"])
                elif act == "delete":
                    db.x("DELETE FROM users WHERE id=?", (u["id"],)); audit("user_delete", u["username"])
                elif len(f.get("password", "")) >= 8:
                    db.x("UPDATE users SET pw_hash=? WHERE id=?", (generate_password_hash(f["password"]), u["id"]))
                    audit("user_password_reset", u["username"])
                else:
                    flash("Password must be at least 8 characters.")
            return redirect(url_for("admin_users"))
        return render_template("users.html", users=db.q("SELECT * FROM users ORDER BY username"), roles=ROLES)

    @app.route("/admin/settings", methods=["GET", "POST"])
    @need("admin")
    def admin_settings():
        if request.method == "POST":
            url = request.form.get("webhook_url", "").strip()
            if url and not url.startswith(("http://", "https://")):
                flash("Webhook must be an http(s) URL.")
            else:
                db.set_setting("webhook_url", url)
                db.set_setting("webhook_kinds", ",".join(k for k in ("motion", "offline", "online") if request.form.get(k)))
                audit("settings_update")
                flash("Saved.")
            return redirect(url_for("admin_settings"))
        return render_template("settings.html", url=db.get_setting("webhook_url"),
                               kinds=db.get_setting("webhook_kinds", "motion,offline").split(","))

    @app.route("/admin/audit")
    @need("admin")
    def admin_audit():
        return render_template("audit.html", rows=db.q("SELECT * FROM audit ORDER BY ts DESC LIMIT 300"))

    return app
