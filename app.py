"""Dayora backend: Flask API + SQL database.

Run:  pip install -r requirements.txt && python app.py
Open: http://localhost:5000  (this server also serves the Dayora app)
"""
import os
import re
import datetime as dt
from functools import wraps

import jwt
from flask import Flask, g, jsonify, request, send_from_directory
from flask_cors import CORS
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder="static", static_url_path="")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get(
    "DATABASE_URL", "sqlite:///" + os.path.join(BASE, "dayora.db"))
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me")
TOKEN_DAYS = int(os.environ.get("TOKEN_DAYS", "30"))
CORS(app, resources={r"/api/*": {"origins": os.environ.get("CORS_ORIGINS", "*")}})
db = SQLAlchemy(app)

PRIORITIES = {"high", "med", "low"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL_RE = re.compile(r"^\S+@\S+\.\S+$")


# ---------------------------------------------------------------- database
class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    name = db.Column(db.String(40), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    work_start = db.Column(db.Integer, nullable=False, default=540)   # minutes after midnight
    work_end = db.Column(db.Integer, nullable=False, default=1080)
    created_at = db.Column(db.DateTime, default=dt.datetime.utcnow)


class Task(db.Model):
    __tablename__ = "tasks"
    pk = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    client_id = db.Column(db.BigInteger, nullable=False)   # the id the app uses
    title = db.Column(db.String(80), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    priority = db.Column(db.String(4), nullable=False, default="med")
    due_date = db.Column(db.String(10))          # YYYY-MM-DD
    fixed_start = db.Column(db.Integer)          # minutes after midnight
    slot_day = db.Column(db.String(10))          # day chosen with "Pick time"
    done = db.Column(db.Boolean, nullable=False, default=False)
    done_on = db.Column(db.String(10))
    __table_args__ = (db.UniqueConstraint("user_id", "client_id"),)


class Repeat(db.Model):
    __tablename__ = "repeats"
    pk = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    client_id = db.Column(db.BigInteger, nullable=False)
    title = db.Column(db.String(80), nullable=False)
    minutes = db.Column(db.Integer, nullable=False)
    priority = db.Column(db.String(4), nullable=False, default="med")
    fixed_start = db.Column(db.Integer)
    reminder = db.Column(db.Integer, nullable=False, default=10)   # minutes before, -1 = none
    weekdays = db.Column(db.String(13), nullable=False)             # "0,1,2" (0 = Sunday)
    __table_args__ = (db.UniqueConstraint("user_id", "client_id"),)


class RepeatDay(db.Model):
    """One row per repeating task per date that was finished, skipped or moved."""
    __tablename__ = "repeat_days"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), primary_key=True)
    repeat_id = db.Column(db.BigInteger, primary_key=True)   # Repeat.client_id
    day = db.Column(db.String(10), primary_key=True)
    done_on = db.Column(db.String(10))
    skipped = db.Column(db.Boolean, nullable=False, default=False)
    picked_start = db.Column(db.Integer)


# ---------------------------------------------------------------- helpers
class Bad(Exception):
    pass


@app.errorhandler(Bad)
def bad(e):
    return jsonify(error=str(e)), 400


def make_token(user):
    exp = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=TOKEN_DAYS)
    return jwt.encode({"sub": str(user.id), "exp": exp}, app.config["SECRET_KEY"], algorithm="HS256")


def auth_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        h = request.headers.get("Authorization", "")
        try:
            data = jwt.decode(h.removeprefix("Bearer "), app.config["SECRET_KEY"], algorithms=["HS256"])
            g.user = db.session.get(User, int(data["sub"]))
        except Exception:
            g.user = None
        if not g.user:
            return jsonify(error="Please sign in again."), 401
        return fn(*a, **kw)
    return wrapper


def body():
    return request.get_json(silent=True) or {}


def minute(v, name, allow_none=True):
    if v is None and allow_none:
        return None
    if not isinstance(v, int) or not 0 <= v <= 1440:
        raise Bad(f"{name} must be minutes between 0 and 1440.")
    return v


def date(v, name):
    if v in (None, ""):
        return None
    if not isinstance(v, str) or not DATE_RE.match(v):
        raise Bad(f"{name} must be a date like 2026-12-11.")
    return v


def clean_task(d):
    title = str(d.get("title", "")).strip()[:80]
    if not title:
        raise Bad("Task title is required.")
    mins = d.get("mins")
    if not isinstance(mins, int) or not 5 <= mins <= 1440:
        raise Bad("Task length must be 5 to 1440 minutes.")
    if d.get("pri", "med") not in PRIORITIES:
        raise Bad("Priority must be high, med or low.")
    return title, mins, d.get("pri", "med")


def task_out(t):
    o = {"id": t.client_id, "title": t.title, "mins": t.minutes, "pri": t.priority,
         "due": t.due_date or "", "at": t.fixed_start, "done": t.done, "doneAt": t.done_on or ""}
    if t.slot_day:
        o["sd"] = t.slot_day
    return o


def task_in(user, d, t=None):
    title, mins, pri = clean_task(d)
    t = t or Task(user_id=user.id, client_id=int(d.get("id") or dt.datetime.now().timestamp() * 1000))
    t.title, t.minutes, t.priority = title, mins, pri
    t.due_date = date(d.get("due"), "Due date")
    t.fixed_start = minute(d.get("at"), "Start time")
    t.slot_day = date(d.get("sd"), "Slot day")
    t.done = bool(d.get("done"))
    t.done_on = date(d.get("doneAt"), "Done date") if t.done else None
    return t


def repeat_out(r):
    return {"id": r.client_id, "title": r.title, "mins": r.minutes, "pri": r.priority,
            "at": r.fixed_start, "rm": r.reminder, "days": [int(x) for x in r.weekdays.split(",") if x]}


def repeat_in(user, d):
    title, mins, pri = clean_task(d)
    days = sorted({int(x) for x in d.get("days", []) if isinstance(x, int) and 0 <= x <= 6})
    if not days:
        raise Bad("Pick at least one weekday.")
    rm = d.get("rm", 10)
    return Repeat(user_id=user.id, client_id=int(d.get("id") or dt.datetime.now().timestamp() * 1000),
                  title=title, minutes=mins, priority=pri, fixed_start=minute(d.get("at"), "Start time"),
                  reminder=rm if isinstance(rm, int) else 10, weekdays=",".join(map(str, days)))


def user_out(u):
    return {"id": u.id, "email": u.email, "name": u.name, "start": u.work_start, "end": u.work_end}


def state_out(u):
    rdone, rskip, rpick = {}, {}, {}
    for r in RepeatDay.query.filter_by(user_id=u.id):
        k = f"{r.repeat_id}@{r.day}"
        if r.done_on:
            rdone[k] = r.done_on
        if r.skipped:
            rskip[k] = 1
        if r.picked_start is not None:
            rpick[k] = r.picked_start
    return {"start": u.work_start, "end": u.work_end,
            "tasks": [task_out(t) for t in Task.query.filter_by(user_id=u.id).order_by(Task.pk)],
            "rep": [repeat_out(r) for r in Repeat.query.filter_by(user_id=u.id).order_by(Repeat.pk)],
            "rdone": rdone, "rskip": rskip, "rpick": rpick}


def wipe(u):
    for M in (Task, Repeat, RepeatDay):
        M.query.filter_by(user_id=u.id).delete()


# ---------------------------------------------------------------- auth
@app.post("/api/auth/register")
def register():
    d = body()
    email, pw, name = str(d.get("email", "")).strip().lower(), str(d.get("password", "")), str(d.get("name", "")).strip()[:40]
    if not EMAIL_RE.match(email):
        raise Bad("Enter a valid email address.")
    if not name:
        raise Bad("Enter your name.")
    if len(pw) < 6:
        raise Bad("Use a password with at least 6 characters.")
    if User.query.filter_by(email=email).first():
        return jsonify(error="An account with this email already exists. Sign in instead."), 409
    u = User(email=email, name=name, password_hash=generate_password_hash(pw))
    db.session.add(u)
    db.session.commit()
    return jsonify(token=make_token(u), user=user_out(u)), 201


@app.post("/api/auth/login")
def login():
    d = body()
    u = User.query.filter_by(email=str(d.get("email", "")).strip().lower()).first()
    if not u or not check_password_hash(u.password_hash, str(d.get("password", ""))):
        return jsonify(error="Email or password is incorrect."), 401
    return jsonify(token=make_token(u), user=user_out(u))


# ---------------------------------------------------------------- account
@app.get("/api/me")
@auth_required
def me():
    return jsonify(user_out(g.user))


@app.patch("/api/me")
@auth_required
def update_me():
    d, u = body(), g.user
    if "name" in d:
        n = str(d["name"]).strip()[:40]
        if not n:
            raise Bad("Name can't be empty.")
        u.name = n
    if "start" in d or "end" in d:
        s, e = minute(d.get("start", u.work_start), "Start", False), minute(d.get("end", u.work_end), "End", False)
        if e - s < 60:
            raise Bad("The work day must be at least an hour long.")
        u.work_start, u.work_end = s, e
    db.session.commit()
    return jsonify(user_out(u))


@app.post("/api/me/password")
@auth_required
def change_password():
    pw = str(body().get("password", ""))
    if len(pw) < 6:
        raise Bad("Use a password with at least 6 characters.")
    g.user.password_hash = generate_password_hash(pw)
    db.session.commit()
    return jsonify(ok=True)


@app.delete("/api/me")
@auth_required
def delete_me():
    wipe(g.user)
    db.session.delete(g.user)
    db.session.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------- full sync (used by the app)
@app.get("/api/data")
@auth_required
def get_data():
    return jsonify(state_out(g.user))


@app.put("/api/data")
@auth_required
def put_data():
    d, u = body(), g.user
    s, e = d.get("start", u.work_start), d.get("end", u.work_end)
    if isinstance(s, int) and isinstance(e, int) and 0 <= s and e <= 1440 and e - s >= 60:
        u.work_start, u.work_end = s, e
    tasks = [task_in(u, t) for t in d.get("tasks", [])]
    reps = [repeat_in(u, r) for r in d.get("rep", [])]
    days = {}
    for field in ("rdone", "rskip", "rpick"):
        for k, v in (d.get(field) or {}).items():
            rid, _, day = k.partition("@")
            if not rid.isdigit() or not DATE_RE.match(day):
                continue
            row = days.setdefault(k, RepeatDay(user_id=u.id, repeat_id=int(rid), day=day, skipped=False))
            if field == "rdone":
                row.done_on = date(v, "Done date")
            elif field == "rskip":
                row.skipped = bool(v)
            else:
                row.picked_start = minute(v, "Picked time")
    wipe(u)
    db.session.add_all(tasks + reps + list(days.values()))
    db.session.commit()
    return jsonify(ok=True, saved_at=dt.datetime.utcnow().isoformat() + "Z")


# ---------------------------------------------------------------- tasks (REST)
@app.get("/api/tasks")
@auth_required
def list_tasks():
    q = Task.query.filter_by(user_id=g.user.id)
    if request.args.get("done") in ("true", "false"):
        q = q.filter_by(done=request.args["done"] == "true")
    if request.args.get("due"):
        q = q.filter_by(due_date=request.args["due"])
    return jsonify([task_out(t) for t in q.order_by(Task.due_date, Task.pk)])


@app.post("/api/tasks")
@auth_required
def create_task():
    t = task_in(g.user, body())
    if Task.query.filter_by(user_id=g.user.id, client_id=t.client_id).first():
        return jsonify(error="A task with this id already exists."), 409
    db.session.add(t)
    db.session.commit()
    return jsonify(task_out(t)), 201


@app.patch("/api/tasks/<int:tid>")
@auth_required
def update_task(tid):
    t = Task.query.filter_by(user_id=g.user.id, client_id=tid).first_or_404()
    task_in(g.user, {**task_out(t), **body()}, t)
    db.session.commit()
    return jsonify(task_out(t))


@app.delete("/api/tasks/<int:tid>")
@auth_required
def delete_task(tid):
    t = Task.query.filter_by(user_id=g.user.id, client_id=tid).first_or_404()
    db.session.delete(t)
    db.session.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------- repeating tasks (REST)
@app.get("/api/repeats")
@auth_required
def list_repeats():
    return jsonify([repeat_out(r) for r in Repeat.query.filter_by(user_id=g.user.id).order_by(Repeat.pk)])


@app.post("/api/repeats")
@auth_required
def create_repeat():
    r = repeat_in(g.user, body())
    db.session.add(r)
    db.session.commit()
    return jsonify(repeat_out(r)), 201


@app.delete("/api/repeats/<int:rid>")
@auth_required
def delete_repeat(rid):
    r = Repeat.query.filter_by(user_id=g.user.id, client_id=rid).first_or_404()
    RepeatDay.query.filter_by(user_id=g.user.id, repeat_id=rid).delete()
    db.session.delete(r)
    db.session.commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------- progress
@app.get("/api/stats")
@auth_required
def stats():
    uid = g.user.id
    tasks = Task.query.filter_by(user_id=uid).all()
    reps = {r.client_id: r for r in Repeat.query.filter_by(user_id=uid)}
    done_rep = [d for d in RepeatDay.query.filter_by(user_id=uid) if d.done_on and d.repeat_id in reps]
    by_day = {}
    for t in tasks:
        if t.done and t.done_on:
            by_day[t.done_on] = by_day.get(t.done_on, 0) + t.minutes
    for d in done_rep:
        by_day[d.done_on] = by_day.get(d.done_on, 0) + reps[d.repeat_id].minutes
    done = [t for t in tasks if t.done]
    return jsonify(
        tasks_total=len(tasks) + len(done_rep), tasks_done=len(done) + len(done_rep),
        minutes_done=sum(t.minutes for t in done) + sum(reps[d.repeat_id].minutes for d in done_rep),
        minutes_open=sum(t.minutes for t in tasks if not t.done),
        minutes_done_by_day=dict(sorted(by_day.items())))


# ---------------------------------------------------------------- app + health
@app.get("/api/health")
def health():
    return jsonify(ok=True)


@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.errorhandler(404)
def not_found(e):
    return jsonify(error="Not found."), 404


with app.app_context():
    db.create_all()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=os.environ.get("FLASK_DEBUG") == "1")
