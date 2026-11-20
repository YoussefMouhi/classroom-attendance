import csv
import hmac
import io
import json
import os
import secrets
import sqlite3
from threading import Lock
from time import time as unix_time
from datetime import date, time
from functools import wraps
from pathlib import Path
from uuid import UUID

import click
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_file, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

STATUSES = ("Pending review", "Present", "Absent", "Late", "Excused")
PAGES = ("Dashboard", "Students", "Classes", "Sessions", "Attendance", "Analytics", "Reports", "Settings")


def create_app(config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.update(
        SECRET_KEY=os.getenv("ATTENDANCE_SECRET"),
        DATABASE=os.getenv("ATTENDANCE_DB", str(Path(app.instance_path) / "attendance.sqlite")),
        SESSION_COOKIE_SECURE=os.getenv("ATTENDANCE_HTTPS", "1") == "1",
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=2_000_000,
        CAMERA_CHECK_IN=os.getenv("ATTENDANCE_CAMERA", "0") == "1",
        GOOGLE_CLIENT_ID=os.getenv("GOOGLE_CLIENT_ID"),
        GOOGLE_CLIENT_SECRET=os.getenv("GOOGLE_CLIENT_SECRET"),
        GOOGLE_REDIRECT_URI=os.getenv("GOOGLE_REDIRECT_URI") or "http://127.0.0.1:5001/auth/google/callback",
        MICROSOFT_CLIENT_ID=os.getenv("MICROSOFT_CLIENT_ID"),
        MICROSOFT_CLIENT_SECRET=os.getenv("MICROSOFT_CLIENT_SECRET"),
        MICROSOFT_REDIRECT_URI=os.getenv("MICROSOFT_REDIRECT_URI") or "http://127.0.0.1:5001/auth/microsoft/callback",
        MICROSOFT_TENANT_ID=os.getenv("MICROSOFT_TENANT_ID") or "9188040d-6c67-4c5b-b112-36a304b66dad",
    )
    app.config.update(config or {})
    if not app.secret_key or len(app.secret_key) < 32:
        raise RuntimeError("Set ATTENDANCE_SECRET to at least 32 characters")
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)

    vision_lock = Lock()

    def db():
        if "db" not in g:
            g.db = sqlite3.connect(app.config["DATABASE"], timeout=10)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys=ON")
        return g.db

    @app.teardown_appcontext
    def close(_error):
        if connection := g.pop("db", None):
            connection.close()

    with app.app_context():
        db().executescript(Path(__file__).with_name("schema.sql").read_text())

    def rows(sql, *args):
        return [dict(row) for row in db().execute(sql, args)]

    def one(sql, *args):
        result = db().execute(sql, args).fetchone()
        if result is None:
            abort(404)
        return dict(result)

    def require_user(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not g.user:
                abort(401)
            return view(*args, **kwargs)
        return wrapped

    @app.before_request
    def protect():
        g.user = db().execute("SELECT id,email,name,role FROM users WHERE id=?", (session.get("uid"),)).fetchone()
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            actual = request.headers.get("X-CSRF-Token", "")
            if not session.get("csrf") or not hmac.compare_digest(actual, session["csrf"]):
                abort(403, "Invalid session token. Reload and try again.")

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'"
        return response

    @app.errorhandler(sqlite3.IntegrityError)
    def conflict(_error):
        return jsonify(error="A matching record already exists or the referenced record is invalid."), 409

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def api_error(error):
        return jsonify(error=error.description), error.code

    def body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            abort(400, "Expected a JSON object.")
        return value

    def field(data, key, maximum=120, optional=False):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value.strip()) > maximum or (not optional and not value.strip()):
            abort(400, f"Enter a valid {key.replace('_', ' ')}.")
        return value.strip()

    def password_field(data, key, optional=False):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 256 or (not value and not optional):
            abort(400, "Enter a valid password.")
        return value

    def integer_filter(key):
        value = request.args.get(key)
        if not value:
            return None
        if not value.isascii() or not value.isdecimal() or len(value) > 18 or int(value) < 1:
            abort(400, "Invalid report or class filter.")
        return int(value)

    @app.get("/")
    def home():
        session.setdefault("csrf", secrets.token_urlsafe())
        return render_template(
            "index.html", user=g.user, csrf=session["csrf"], pages=PAGES,
            google_ready=google is not None, microsoft_ready=microsoft is not None,
        )

    google = microsoft = None
    google_configured = app.config["GOOGLE_CLIENT_ID"] and app.config["GOOGLE_CLIENT_SECRET"]
    microsoft_configured = app.config["MICROSOFT_CLIENT_ID"] and app.config["MICROSOFT_CLIENT_SECRET"]
    if google_configured or microsoft_configured:
        from authlib.integrations.flask_client import OAuth, OAuthError
        from joserfc.errors import JoseError
        from requests import RequestException

        oauth = OAuth(app)

    if google_configured:
        google = oauth.register(
            "google",
            client_id=app.config["GOOGLE_CLIENT_ID"],
            client_secret=app.config["GOOGLE_CLIENT_SECRET"],
            server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
            client_kwargs={"scope": "openid email", "code_challenge_method": "S256", "timeout": 10},
        )

    if microsoft_configured:
        try:
            tenant = UUID(app.config["MICROSOFT_TENANT_ID"])
        except ValueError as error:
            raise RuntimeError("Set MICROSOFT_TENANT_ID to a Microsoft tenant UUID.") from error
        issuer = f"https://login.microsoftonline.com/{tenant}/v2.0"
        microsoft = oauth.register(
            "microsoft",
            client_id=app.config["MICROSOFT_CLIENT_ID"],
            client_secret=app.config["MICROSOFT_CLIENT_SECRET"],
            server_metadata_url=issuer + "/.well-known/openid-configuration",
            client_kwargs={"scope": "openid profile", "code_challenge_method": "S256", "timeout": 10},
        )

    @app.get("/auth/google")
    def google_start():
        if g.user:
            return redirect(url_for("home"))
        if google is None:
            flash("Google sign-in is not configured. You can sign in with email and password.")
            return redirect(url_for("home"))
        try:
            return google.authorize_redirect(app.config["GOOGLE_REDIRECT_URI"])
        except (OAuthError, RequestException):
            flash("Google sign-in could not start. Try again or use email and password.")
            return redirect(url_for("home"))

    @app.get("/auth/google/callback")
    def google_callback():
        if g.user:
            return redirect(url_for("home"))
        if google is None:
            return redirect(url_for("google_start"))
        try:
            claims = google.authorize_access_token().get("userinfo") or {}
        except (OAuthError, JoseError, RequestException):
            flash("Google sign-in could not be completed. Try again or use email and password.")
            return redirect(url_for("home"))

        email = str(claims.get("email") or "").casefold()
        subject = claims.get("sub")
        if (not subject or claims.get("email_verified") is not True
                or not (email.endswith("@gmail.com") or claims.get("hd"))):
            flash("Use a verified Gmail or Google Workspace address for your Classroom account.")
            return redirect(url_for("home"))

        with db():
            db().execute("BEGIN IMMEDIATE")
            user = db().execute("""SELECT u.id, g.subject FROM users u
                LEFT JOIN google_accounts g ON g.user_id=u.id WHERE u.email=?""", (email,)).fetchone()
            linked = db().execute("SELECT user_id FROM google_accounts WHERE subject=?", (subject,)).fetchone()
            if (user is None or user["subject"] not in (None, subject)
                    or (linked and linked["user_id"] != user["id"])):
                flash("There is no Classroom account linked to this Google sign-in.")
                return redirect(url_for("home"))
            if user["subject"] is None:
                db().execute("INSERT INTO google_accounts(user_id,subject) VALUES(?,?)", (user["id"], subject))
        session.clear()
        session.update(uid=user["id"], csrf=secrets.token_urlsafe())
        return redirect(url_for("home"))

    @app.get("/auth/microsoft")
    def microsoft_start():
        if g.user:
            return redirect(url_for("home", _anchor="settings"))
        if microsoft is None:
            flash("Microsoft sign-in needs administrator setup. Sign in with email and password for now.")
            return redirect(url_for("home"))
        try:
            return microsoft.authorize_redirect(app.config["MICROSOFT_REDIRECT_URI"])
        except (OAuthError, RequestException):
            flash("Microsoft sign-in could not start. Try again or use email and password.")
            return redirect(url_for("home"))

    @app.post("/api/auth/microsoft/connect")
    @require_user
    def microsoft_connect():
        if microsoft is None:
            return jsonify(error="Microsoft sign-in needs administrator setup."), 503
        state = secrets.token_urlsafe()
        try:
            authorization = microsoft.authorize_redirect(
                app.config["MICROSOFT_REDIRECT_URI"], state=state, prompt="select_account",
            )
        except (OAuthError, RequestException):
            return jsonify(error="Microsoft account linking could not start. Try again."), 503
        session["microsoft_link"] = {"state": state, "uid": g.user["id"]}
        return jsonify(url=authorization.location)

    @app.get("/auth/microsoft/callback")
    def microsoft_callback():
        if microsoft is None:
            return redirect(url_for("home"))
        link = session.get("microsoft_link", {})
        linking = bool(link and hmac.compare_digest(link["state"], request.args.get("state", "")))
        destination = url_for("home", _anchor="settings" if linking else None)
        if linking:
            session.pop("microsoft_link", None)
            if not g.user or g.user["id"] != link["uid"]:
                flash("Sign in to Classroom before linking Microsoft.")
                return redirect(url_for("home"))
        elif g.user:
            return redirect(url_for("home", _anchor="settings"))
        try:
            claims = microsoft.authorize_access_token().get("userinfo") or {}
        except (OAuthError, JoseError, RequestException):
            flash("Microsoft sign-in could not be completed. Try again or use email and password.")
            return redirect(destination)
        subject = claims.get("sub")
        if not subject or claims.get("iss") != issuer:
            flash("Microsoft could not verify this account.")
            return redirect(destination)
        account = db().execute(
            "SELECT user_id FROM microsoft_accounts WHERE issuer=? AND subject=?", (issuer, subject),
        ).fetchone()
        if linking:
            try:
                with db():
                    db().execute(
                        "INSERT INTO microsoft_accounts VALUES(?,?,?) ON CONFLICT(user_id) DO NOTHING",
                        (g.user["id"], issuer, subject),
                    )
                    linked = db().execute(
                        "SELECT 1 FROM microsoft_accounts WHERE user_id=? AND issuer=? AND subject=?",
                        (g.user["id"], issuer, subject),
                    ).fetchone()
            except sqlite3.IntegrityError:
                linked = None
            flash("Microsoft account connected." if linked else "This Microsoft account could not be linked.")
            return redirect(destination)
        if not account:
            flash("Sign in with email and password first, then connect Microsoft in Settings.")
            return redirect(destination)
        session.clear()
        session.update(uid=account["user_id"], csrf=secrets.token_urlsafe())
        return redirect(destination)

    @app.post("/api/login")
    def login():
        data = body()
        email = field(data, "email").casefold()
        password = password_field(data, "password")
        connection = db()
        connection.execute("CREATE TABLE IF NOT EXISTS login_limits(key TEXT PRIMARY KEY, attempts INTEGER, window INTEGER)")
        stamp = int(unix_time())
        key = request.remote_addr or "unknown"
        with connection:
            connection.execute("INSERT INTO login_limits VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET attempts=CASE WHEN excluded.window-window>600 THEN 1 ELSE attempts+1 END, window=CASE WHEN excluded.window-window>600 THEN excluded.window ELSE window END", (key, stamp))
            attempts = connection.execute("SELECT attempts FROM login_limits WHERE key=?", (key,)).fetchone()[0]
        if attempts > 12:
            abort(429, "Too many attempts. Try again in ten minutes.")
        user = connection.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        if not user or not check_password_hash(user["password"], password):
            abort(401, "The email or password is incorrect.")
        with connection:
            connection.execute("DELETE FROM login_limits WHERE key=?", (key,))
        session.clear()
        session.update(uid=user["id"], csrf=secrets.token_urlsafe())
        return jsonify(ok=True)

    @app.post("/api/logout")
    @require_user
    def logout():
        session.clear()
        return jsonify(ok=True)

    @app.patch("/api/profile")
    @require_user
    def profile():
        data = body()
        name = field(data, "name")
        password = password_field(data, "password", True)
        with db():
            db().execute("UPDATE users SET name=? WHERE id=?", (name, g.user["id"]))
            if password:
                old = password_field(data, "current_password")
                user = one("SELECT password FROM users WHERE id=?", g.user["id"])
                if len(password) < 12 or not check_password_hash(user["password"], old):
                    abort(400, "Enter your current password and a new password of at least 12 characters.")
                db().execute("UPDATE users SET password=? WHERE id=?", (generate_password_hash(password), g.user["id"]))
        return jsonify(ok=True)

    @app.cli.command("create-user")
    @click.argument("email")
    @click.option("--name", prompt=True)
    @click.option("--password", prompt=True, hide_input=True, confirmation_prompt=True)
    @click.option("--role", type=click.Choice(["teacher", "admin"]), default="teacher")
    def create_user(email, name, password, role):
        if len(password) < 12:
            raise click.ClickException("Password must have at least 12 characters")
        with db():
            db().execute("INSERT INTO users(email,name,password,role) VALUES(?,?,?,?)", (email.casefold(), name, generate_password_hash(password), role))
        click.echo("Account created.")

    @app.cli.command("seed-demo")
    @click.argument("email")
    @click.option("--size", type=click.Choice(["50", "170", "300"]), default="170")
    def seed_demo(email, size):
        user = db().execute("SELECT id FROM users WHERE email=?", (email.casefold(),)).fetchone()
        if user is None:
            raise click.ClickException("Create the demo account first.")
        with db():
            cid = db().execute("INSERT INTO classes(owner,name,module) VALUES(?,?,?)", (user["id"], "Demo cohort", "Data Science")).lastrowid
            for index in range(1, int(size)+1):
                sid = db().execute("INSERT INTO students(owner,id_code,name) VALUES(?,?,?)",
                    (user["id"], f"DEMO-{index:03}", f"Demo Student {index:03}")).lastrowid
                db().execute("INSERT INTO enrollments VALUES(?,?)", (cid,sid))
        click.echo(f"Created a synthetic class with {size} students.")

    @app.cli.command("import-legacy-roster")
    @click.argument("email")
    @click.argument("source", type=click.File("r", encoding="utf-8-sig"))
    @click.option("--module", required=True, help="Module label for imported classes.")
    def import_legacy_roster(email, source, module):
        from .legacy import read_students

        account = db().execute("SELECT id FROM users WHERE email=?", (email.casefold(),)).fetchone()
        if account is None or not 1 <= len(module.strip()) <= 120:
            raise click.ClickException("Enter an existing account and a valid module label.")
        uid = account["id"]
        module = module.strip()
        count = 0
        try:
            with db():
                for code, name, student_email, groups in read_students(source):
                    sid = db().execute("INSERT INTO students(owner,id_code,name,email) VALUES(?,?,?,?)",
                                       (uid, code, name, student_email)).lastrowid
                    for group in groups:
                        db().execute("INSERT OR IGNORE INTO classes(owner,name,module) VALUES(?,?,?)", (uid, group, module))
                        cid = db().execute("SELECT id FROM classes WHERE owner=? AND name=? AND module=?",
                                           (uid, group, module)).fetchone()[0]
                        db().execute("INSERT INTO enrollments VALUES(?,?)", (cid, sid))
                    count += 1
        except (ValueError, sqlite3.IntegrityError) as error:
            raise click.ClickException("Import rolled back. Check the file format and existing student IDs.") from error
        click.echo(f"Imported {count} students and their class memberships.")

    def owned_class(cid):
        return one("SELECT * FROM classes WHERE id=? AND owner=?", cid, g.user["id"])

    def owned_student(sid):
        return one("SELECT * FROM students WHERE id=? AND owner=?", sid, g.user["id"])

    def owned_session(sid):
        return one("SELECT s.*,c.name AS class_name,c.module,u.name AS teacher FROM sessions s JOIN classes c ON c.id=s.class_id JOIN users u ON c.owner=u.id WHERE s.id=? AND c.owner=?", sid, g.user["id"])

    @app.route("/api/students", methods=["GET", "POST"])
    @require_user
    def students():
        uid = g.user["id"]
        if request.method == "POST":
            data = body()
            items = data.get("students", [data])
            if not isinstance(items, list) or not 1 <= len(items) <= 1000 or not all(isinstance(item, dict) for item in items):
                abort(400, "Import between 1 and 1000 students.")
            with db():
                db().executemany("INSERT INTO students(owner,id_code,name,email) VALUES(?,?,?,?)", [
                    (uid, field(item, "id_code", 40), field(item, "name"), field(item, "email", 254, True)) for item in items
                ])
            return jsonify(created=len(items)), 201
        query = request.args.get("q", "")[:120]
        cid = integer_filter("class_id")
        if cid:
            owned_class(cid)
        params = (uid, f"%{query}%", f"%{query}%", cid, cid)
        where = """ WHERE owner=? AND (name LIKE ? OR id_code LIKE ?)
            AND (? IS NULL OR EXISTS(SELECT 1 FROM enrollments e WHERE e.class_id=? AND e.student_id=students.id))"""
        page = max(1, min(100000, request.args.get("page", 1, type=int)))
        return jsonify(items=rows("SELECT id,id_code,name,email,active FROM students"+where+" ORDER BY name,id LIMIT 25 OFFSET ?", *params, (page-1)*25),
                       total=one("SELECT count(*) AS total FROM students"+where, *params)["total"], page=page)

    @app.route("/api/students/<int:sid>", methods=["GET", "PATCH"])
    @require_user
    def student(sid):
        current = owned_student(sid)
        if request.method == "PATCH":
            data = body()
            active = data.get("active", bool(current["active"]))
            if not isinstance(active, bool):
                abort(400, "Invalid student status.")
            with db():
                db().execute("UPDATE students SET id_code=?,name=?,email=?,active=? WHERE id=?", (field(data,"id_code",40),field(data,"name"),field(data,"email",254,True),active,sid))
            return jsonify(ok=True)
        return jsonify(student=current, camera_enabled=app.config["CAMERA_CHECK_IN"],
                       face_enrolled=db().execute("SELECT 1 FROM face_templates WHERE student_id=?", (sid,)).fetchone() is not None,
                       history=rows("""SELECT s.id,s.day,c.name AS class_name,r.status FROM records r JOIN sessions s ON
            s.id=r.session_id JOIN classes c ON c.id=s.class_id WHERE r.student_id=? AND c.owner=? ORDER BY s.day DESC LIMIT 250""", sid,g.user["id"]))

    @app.route("/api/classes", methods=["GET", "POST"])
    @require_user
    def classes():
        uid = g.user["id"]
        if request.method == "POST":
            data = body()
            with db():
                cid = db().execute("INSERT INTO classes(owner,name,module) VALUES(?,?,?)", (uid,field(data,"name"),field(data,"module"))).lastrowid
            return jsonify(id=cid), 201
        return jsonify(items=rows("""SELECT c.*,
            (SELECT count(*) FROM enrollments WHERE class_id=c.id) AS count,
            (SELECT count(*) FROM sessions WHERE class_id=c.id) AS session_count,
            EXISTS(SELECT 1 FROM archived_classes WHERE class_id=c.id) AS archived
            FROM classes c WHERE owner=? ORDER BY name""", uid))

    @app.route("/api/classes/<int:cid>", methods=["GET", "PATCH", "DELETE"])
    @require_user
    def edit_class(cid):
        current = owned_class(cid)
        if request.method == "DELETE":
            with db():
                db().execute("BEGIN IMMEDIATE")
                owned_class(cid)
                if db().execute("SELECT 1 FROM sessions WHERE class_id=? LIMIT 1", (cid,)).fetchone():
                    abort(409, "This class has sessions. Archive it to keep its attendance history.")
                db().execute("DELETE FROM enrollments WHERE class_id=?", (cid,))
                db().execute("DELETE FROM classes WHERE id=?", (cid,))
            return jsonify(ok=True)
        if request.method == "PATCH":
            data = body()
            with db():
                if "archived" in data:
                    if type(data["archived"]) is not bool:
                        abort(400, "Archived must be true or false.")
                    if data["archived"]:
                        db().execute("INSERT OR IGNORE INTO archived_classes VALUES(?)", (cid,))
                    else:
                        db().execute("DELETE FROM archived_classes WHERE class_id=?", (cid,))
                    return jsonify(ok=True)
                db().execute("UPDATE classes SET name=?,module=? WHERE id=?", (field(data,"name"),field(data,"module"),cid))
            return jsonify(ok=True)
        return jsonify(class_data=current, students=rows("""SELECT st.id,st.name,st.id_code,st.active FROM students st
             JOIN enrollments e ON e.student_id=st.id WHERE e.class_id=? ORDER BY st.name,st.id""",cid))

    @app.post("/api/classes/<int:cid>/enrollment")
    @require_user
    def enrollment(cid):
        owned_class(cid)
        data = body()
        ids = data.get("ids")
        remove = data.get("remove", False)
        if not isinstance(remove,bool) or not isinstance(ids,list) or not 1 <= len(ids) <= 500 or not all(type(sid) is int for sid in ids):
            abort(400, "Select between 1 and 500 students.")
        with db():
            for sid in set(ids):
                owned_student(sid)
                if remove:
                    db().execute("DELETE FROM enrollments WHERE class_id=? AND student_id=?", (cid,sid))
                else:
                    db().execute("INSERT OR IGNORE INTO enrollments VALUES(?,?)", (cid,sid))
        return jsonify(ok=True)

    @app.route("/api/sessions", methods=["GET", "POST"])
    @require_user
    def sessions():
        if request.method == "POST":
            data = body()
            cid = data.get("class_id")
            if type(cid) is not int:
                abort(400, "Select a class.")
            owned_class(cid)
            try:
                day = date.fromisoformat(field(data,"day")).isoformat()
                start = time.fromisoformat(field(data,"start"))
                end = time.fromisoformat(field(data,"end"))
                if start.tzinfo or end.tzinfo or end <= start:
                    raise ValueError
            except ValueError:
                abort(400,"Enter a valid date and an end time after the start time.")
            with db():
                db().execute("BEGIN IMMEDIATE")
                owned_class(cid)
                if db().execute("SELECT 1 FROM archived_classes WHERE class_id=?", (cid,)).fetchone():
                    abort(409, "Restore this class before scheduling a new session.")
                sid = db().execute("INSERT INTO sessions(class_id,day,start,end) VALUES(?,?,?,?)",
                                   (cid,day,start.isoformat(timespec="minutes"),end.isoformat(timespec="minutes"))).lastrowid
            return jsonify(id=sid),201
        return jsonify(items=rows("""SELECT s.*,c.name AS class_name,c.module,u.name AS teacher,
               (SELECT count(*) FROM records r WHERE r.session_id=s.id AND r.status IN ('Present','Late')) AS attended,
               (SELECT count(*) FROM records r WHERE r.session_id=s.id) AS roster
               FROM sessions s JOIN classes c ON c.id=s.class_id JOIN users u ON u.id=c.owner
               WHERE c.owner=? ORDER BY day DESC,start DESC,id DESC LIMIT 250""",g.user["id"]))

    def roster(sid):
        return rows("""SELECT r.student_id,st.name,st.id_code,r.status,r.updated,u.name AS reviewer,
             CASE WHEN cr.student_id IS NOT NULL THEN 'Camera check-in'
                  WHEN r.reviewer IS NOT NULL THEN 'Teacher recorded' END AS method
             FROM records r JOIN students st ON st.id=r.student_id LEFT JOIN users u ON u.id=r.reviewer
             LEFT JOIN camera_records cr ON cr.session_id=r.session_id AND cr.student_id=r.student_id
             WHERE r.session_id=? ORDER BY st.name,st.id""", sid)

    @app.route("/api/sessions/<int:sid>", methods=["GET", "PATCH"])
    @require_user
    def edit_session(sid):
        if request.method == "GET":
            return jsonify(camera_enabled=app.config["CAMERA_CHECK_IN"],session=owned_session(sid),records=roster(sid),audit=rows(
                "SELECT a.*,u.name AS actor_name FROM audit a JOIN users u ON u.id=a.actor WHERE session_id=? ORDER BY a.id DESC LIMIT 100",sid))
        target = field(body(),"state")
        previous = {"active":"draft","completed":"active","finalized":"completed"}
        with db():
            db().execute("BEGIN IMMEDIATE")
            current = owned_session(sid)
            if target == current["state"]:
                return jsonify(ok=True)
            if previous.get(target) != current["state"]:
                abort(409,"This session has changed or the transition is invalid.")
            if target == "active":
                db().execute("""INSERT INTO records(session_id,student_id)
                     SELECT ?,e.student_id FROM enrollments e JOIN students st ON st.id=e.student_id
                     WHERE class_id=? AND st.active=1""",(sid,current["class_id"]))
                if not roster(sid):
                    abort(409,"Enroll at least one active student before starting.")
            if target == "finalized" and db().execute("SELECT 1 FROM records WHERE session_id=? AND status='Pending review'",(sid,)).fetchone():
                abort(409,"Review every pending record before finalizing.")
            db().execute("UPDATE sessions SET state=? WHERE id=?",(target,sid))
            db().execute("INSERT INTO audit(session_id,actor,before,after,reason) VALUES(?,?,?,?,?)",(sid,g.user["id"],current["state"],target,"Session status changed"))
        return jsonify(ok=True)

    @app.patch("/api/sessions/<int:sid>/records")
    @require_user
    def record(sid):
        data=body()
        status=field(data,"status")
        ids=data.get("ids")
        if status not in STATUSES or not isinstance(ids,list) or not 1 <= len(ids) <= 500 or not all(type(i) is int for i in ids):
            abort(400,"Select students and a valid status.")
        reason=field(data,"reason",500,True)
        with db():
            db().execute("BEGIN IMMEDIATE")
            current=owned_session(sid)
            if current["state"]=="draft":
                abort(409,"Start this session first.")
            if current["state"]=="finalized" and (not reason or status == STATUSES[0]):
                abort(409,"Finalized records require a correction reason and a reviewed status.")
            for student_id in set(ids):
                old=one("SELECT status FROM records WHERE session_id=? AND student_id=?",sid,student_id)["status"]
                if old != status:
                    db().execute("DELETE FROM camera_records WHERE session_id=? AND student_id=?", (sid,student_id))
                    db().execute("UPDATE records SET status=?,reviewer=?,updated=CURRENT_TIMESTAMP WHERE session_id=? AND student_id=?",
                                 (status,g.user["id"],sid,student_id))
                    db().execute("INSERT INTO audit(session_id,student_id,actor,before,after,reason) VALUES(?,?,?,?,?,?)",
                                 (sid,student_id,g.user["id"],old,status,reason or "Teacher review"))
        return jsonify(ok=True)

    def camera_allowed():
        if not app.config["CAMERA_CHECK_IN"]:
            abort(404)

    def read_face(encoded):
        from .vision import FrameError, face_sample, normalized

        if not vision_lock.acquire(blocking=False):
            abort(429, "Camera is busy. Try again.")
        try:
            processor = app.config.get("FACE_EMBEDDER")
            vector, box = (processor(encoded), None) if processor else face_sample(encoded)
            return normalized(vector), box
        except FrameError as error:
            abort(422, str(error))
        except ImportError:
            abort(503, "Install requirements-vision.txt before using the camera.")
        except (OSError, RuntimeError, ValueError):
            app.logger.warning("FaceNet could not initialize or process a frame.")
            abort(503, "FaceNet could not process the camera frame. Check the model installation.")
        finally:
            vision_lock.release()

    @app.errorhandler(422)
    @app.errorhandler(503)
    def camera_error(error):
        return jsonify(error=error.description), error.code

    @app.route("/api/students/<int:sid>/face", methods=["POST", "DELETE"])
    @require_user
    def enroll_face(sid):
        student = owned_student(sid)
        if request.method == "DELETE":
            with db():
                db().execute("DELETE FROM face_templates WHERE student_id=?", (sid,))
            return jsonify(ok=True)
        camera_allowed()
        data = body()
        if not student["active"] or data.get("consent") is not True:
            abort(400, "Enroll an active student only after they agree.")
        frames = data.get("frames", [data.get("frame")])
        if (not isinstance(frames, list) or not 1 <= len(frames) <= 3
                or any(not isinstance(frame, str) or not frame for frame in frames)
                or len(set(frames)) != len(frames)):
            abort(400, "Choose one to three different photos of this student.")
        references = [read_face(frame)[0] for frame in frames]
        with db():
            db().execute("""INSERT INTO face_templates(student_id,vector) VALUES(?,?)
                            ON CONFLICT(student_id) DO UPDATE SET vector=excluded.vector,consent_at=CURRENT_TIMESTAMP""",
                         (sid, json.dumps(references[0] if len(references) == 1 else references)))
        return jsonify(ok=True)

    @app.post("/api/sessions/<int:sid>/camera/locate")
    @require_user
    def locate_camera_face(sid):
        from .vision import FrameError, locate_face

        camera_allowed()
        if owned_session(sid)["state"] != "active":
            abort(409, "Camera tracking requires an active session.")
        try:
            box = locate_face(body().get("frame"))
        except FrameError as error:
            abort(422, str(error))
        except ImportError:
            abort(503, "Install requirements-vision.txt before using the camera.")
        return jsonify(box=box)

    @app.post("/api/sessions/<int:sid>/camera")
    @require_user
    def camera_check_in(sid):
        from .vision import match

        camera_allowed()
        if owned_session(sid)["state"] != "active":
            abort(409, "Camera check-in requires an active session.")
        candidates = rows("""SELECT ft.student_id,ft.vector FROM face_templates ft
                             JOIN records r ON r.student_id=ft.student_id
                             JOIN students st ON st.id=ft.student_id
                             WHERE r.session_id=? AND st.active=1""", sid)
        if not candidates:
            abort(409, "Enroll consenting students from their profiles first.")
        data = body()
        frames = data.get("frames")
        if not isinstance(frames, list) or len(frames) != 2 or frames[0] == frames[1]:
            abort(400, "The camera needs two different frames.")
        templates = []
        for row in candidates:
            references = json.loads(row["vector"])
            # Existing enrollments store one flat vector.
            if not isinstance(references[0], list):
                references = [references]
            templates.append((row["student_id"], references))
        first_vector, box = read_face(frames[0])
        student_id = match(first_vector, templates)
        if student_id is None:
            return jsonify(result="uncertain", box=box)
        second_vector, box = read_face(frames[1])
        if match(second_vector, templates) != student_id:
            return jsonify(result="uncertain", box=box)

        original = next(row["vector"] for row in candidates if row["student_id"] == student_id)
        with db():
            db().execute("BEGIN IMMEDIATE")
            if owned_session(sid)["state"] != "active":
                abort(409, "The session is no longer active.")
            candidate = db().execute("""SELECT st.name,ft.vector,r.status FROM face_templates ft
                JOIN students st ON st.id=ft.student_id JOIN records r ON r.student_id=ft.student_id
                WHERE st.active=1 AND st.id=? AND r.session_id=?""", (student_id,sid)).fetchone()
            if candidate is None or candidate["vector"] != original:
                return jsonify(result="uncertain", box=box)
            if candidate["status"] != STATUSES[0]:
                return jsonify(result="recorded" if candidate["status"] == "Present" else "reviewed",
                               student_id=student_id, name=candidate["name"], box=box)
            db().execute("UPDATE records SET status='Present',updated=CURRENT_TIMESTAMP WHERE session_id=? AND student_id=?", (sid,student_id))
            db().execute("INSERT INTO camera_records VALUES(?,?)", (sid,student_id))
            db().execute("""INSERT INTO audit(session_id,student_id,actor,before,after,reason)
                            VALUES(?,?,?,'Pending review','Present','Camera check-in')""", (sid,student_id,g.user["id"]))
        return jsonify(result="present",student_id=student_id,name=candidate["name"],box=box)

    def date_range():
        try:
            start=date.fromisoformat(request.args.get("from","0001-01-01")).isoformat()
            end=date.fromisoformat(request.args.get("to","9999-12-31")).isoformat()
            if start > end:
                raise ValueError
        except ValueError:
            abort(400,"Enter a valid date range.")
        return start,end

    @app.get("/api/analytics")
    @require_user
    def analytics():
        uid=g.user["id"]
        start,end=date_range()
        today=request.args.get("today",date.today().isoformat())
        results=rows("""SELECT s.id,s.day,c.name AS class_name,c.module,r.status,count(*) AS total FROM sessions s
             JOIN classes c ON c.id=s.class_id JOIN records r ON r.session_id=s.id
             WHERE c.owner=? AND s.day BETWEEN ? AND ? GROUP BY s.id,r.status ORDER BY s.day""",uid,start,end)
        return jsonify(results=results,students=one("SELECT count(*) AS n FROM students WHERE owner=? AND active=1",uid)["n"],
                       classes=one("SELECT count(*) AS n FROM classes WHERE owner=?",uid)["n"],
                       today=one("SELECT count(*) AS n FROM sessions s JOIN classes c ON c.id=s.class_id WHERE c.owner=? AND s.day=?",uid,today)["n"])

    @app.get("/api/reports/<kind>")
    @require_user
    def report(kind):
        if kind not in ("csv","xlsx","pdf"):
            abort(404)
        start,end=date_range()
        sid=integer_filter("session_id")
        cid=integer_filter("class_id")
        stid=integer_filter("student_id")
        records=rows("""SELECT s.id,s.day,c.name AS class,c.module,u.name AS teacher,st.id_code,st.name,r.status,r.updated
             FROM records r JOIN sessions s ON s.id=r.session_id JOIN classes c ON c.id=s.class_id
             JOIN users u ON u.id=c.owner JOIN students st ON st.id=r.student_id
             WHERE c.owner=? AND s.state='finalized' AND s.day BETWEEN ? AND ? AND (? IS NULL OR s.id=?)
             AND (? IS NULL OR c.id=?) AND (? IS NULL OR st.id=?) ORDER BY s.day,s.id,st.name LIMIT 20001""",
             g.user["id"],start,end,sid,sid,cid,cid,stid,stid)
        if len(records)>20000:
            abort(400,"Choose a narrower report date range.")
        title=("Session","Date","Class","Module","Teacher","Student ID","Name","Status","Updated (UTC)")
        data=[title]+[tuple(safe_cell(v) for v in row.values()) for row in records]
        return send_file(export(data,kind),download_name=f"attendance.{kind}",as_attachment=True)

    return app


def safe_cell(value):
    if isinstance(value,str) and value.lstrip().startswith(("=","+","-","@")):
        return "'"+value
    return value


def export(data,kind):
    target=io.BytesIO()
    if kind=="csv":
        stream=io.StringIO()
        csv.writer(stream).writerows(data)
        target.write(stream.getvalue().encode("utf-8-sig"))
    elif kind=="xlsx":
        from openpyxl import Workbook
        book=Workbook(write_only=True)
        sheet=book.create_sheet("Attendance")
        for row in data:
            sheet.append(row)
        book.save(target)
    else:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, TableStyle
        from xml.sax.saxutils import escape
        styles=getSampleStyleSheet()
        table=LongTable([[Paragraph(escape(str(value or "")),styles["BodyText"]) for value in row] for row in data],
                        colWidths=[47,68,85,85,84,70,110,72,89],repeatRows=1)
        table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#dcece7")),
                                   ("VALIGN",(0,0),(-1,-1),"TOP"),("LINEBELOW",(0,0),(-1,-1),0.2,colors.lightgrey)]))
        SimpleDocTemplate(target,pagesize=landscape(A4),leftMargin=24,rightMargin=24).build([Paragraph("Attendance report",styles["Title"]),table])
    target.seek(0)
    return target
