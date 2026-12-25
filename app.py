import io
import json
import mimetypes
import os
import sqlite3
import uuid
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

KOLKATA_TZ = ZoneInfo('Asia/Kolkata')


def now_kolkata():
    return datetime.now(KOLKATA_TZ)


def today_kolkata():
    return now_kolkata().date()


def _parse_exam_time(value):
    """Parse exam_time strings like '09:30 AM', '14:00', '2:00 PM'."""
    if not value:
        return None
    value = str(value).strip()
    for fmt in ('%I:%M %p', '%I:%M%p', '%H:%M', '%H.%M'):
        try:
            return datetime.strptime(value.upper(), fmt.upper()).time()
        except ValueError:
            continue
    return None


def exam_is_passed(exam_date_value, exam_time_value=None, now=None):
    """Return True when the exam datetime has passed in Asia/Kolkata."""
    if not exam_date_value:
        return False
    now = now or now_kolkata()
    today = now.date()
    if exam_date_value < today:
        return True
    if exam_date_value > today:
        return False
    parsed = _parse_exam_time(exam_time_value)
    if parsed is None:
        return False  # same day, unknown time -> treat as upcoming/today
    exam_dt = datetime.combine(exam_date_value, parsed, tzinfo=KOLKATA_TZ)
    return exam_dt <= now

from functools import wraps

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# For Railway (or any PaaS): set DATA_DIR_PATH to a persistent volume mount path
# (e.g. /data). This keeps the SQLite DB and uploaded files across deploys.
IS_VERCEL = bool(os.environ.get("VERCEL"))
PERSIST_DIR = os.environ.get("DATA_DIR_PATH") or os.environ.get("RAILWAY_VOLUME_MOUNT_PATH")

if PERSIST_DIR:
    PERSIST_DIR = os.path.abspath(PERSIST_DIR)
    INSTANCE_DIR = os.path.join(PERSIST_DIR, "instance")
    RESOURCE_DIR = os.path.join(PERSIST_DIR, "resources")
elif IS_VERCEL:
    # Vercel serverless fallback when DATABASE_URL / BLOB_READ_WRITE_TOKEN are unset.
    # /tmp is ephemeral and resets on cold starts or across instances.
    INSTANCE_DIR = os.path.join("/tmp", "instance")
    RESOURCE_DIR = os.path.join("/tmp", "resources")
else:
    INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
    RESOURCE_DIR = os.path.join(BASE_DIR, "static", "resources")

DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(INSTANCE_DIR, exist_ok=True)
os.makedirs(RESOURCE_DIR, exist_ok=True)

ALLOWED_EXTENSIONS = {
    "pdf",
    "doc",
    "docx",
    "ppt",
    "pptx",
    "xls",
    "xlsx",
    "txt",
    "md",
    "csv",
    "png",
    "jpg",
    "jpeg",
    "webp",
}

EXTENSION_MIME_TYPES = {
    "pdf": "application/pdf",
    "doc": "application/msword",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "ppt": "application/vnd.ms-powerpoint",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xls": "application/vnd.ms-excel",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}

db = SQLAlchemy()


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def _normalize_db_url(url: str) -> str:
    # Normalize Postgres URLs to use psycopg v3 driver
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def _has_persistent_db() -> bool:
    return bool(os.environ.get("DATABASE_URL") or PERSIST_DIR)


def _has_vercel_blob() -> bool:
    return bool(os.environ.get("BLOB_READ_WRITE_TOKEN")) or (
        IS_VERCEL and bool(os.environ.get("BLOB_STORE_ID"))
    )


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-secret-change-me")
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

    db_url = os.environ.get("DATABASE_URL")
    if db_url:
        app.config["SQLALCHEMY_DATABASE_URI"] = _normalize_db_url(db_url)
        app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
            "pool_pre_ping": True,
            "pool_recycle": 300,
        }
    else:
        app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///" + os.path.join(
            INSTANCE_DIR, "study_planner.db"
        ).replace("\\", "/")

    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["UPLOAD_FOLDER"] = RESOURCE_DIR
    # Vercel Serverless Functions have a 4.5 MB request body limit
    max_mb = 4 if IS_VERCEL else 16
    app.config["MAX_UPLOAD_MB"] = max_mb
    app.config["MAX_CONTENT_LENGTH"] = (
        4 * 1024 * 1024 + 512 * 1024 if IS_VERCEL else 16 * 1024 * 1024
    )

    db.init_app(app)

    with app.app_context():
        db.create_all()
        seed_database()
        ensure_admin()

    register_routes(app)
    return app


# -------------------- Models --------------------


class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")  # student|admin

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(200), nullable=False)
    type = db.Column(db.String(20), nullable=False)  # semester|external
    credits = db.Column(db.Integer, nullable=False, default=3)
    exam_date = db.Column(db.Date, nullable=True)
    exam_time = db.Column(db.String(50), nullable=True)
    venue = db.Column(db.String(100), nullable=True)
    # external-lab fields
    lab_manual_pdf = db.Column(db.String(300), nullable=True)
    record_work = db.Column(db.Text, nullable=True)
    observation_work = db.Column(db.Text, nullable=True)

    units = db.relationship("Unit", backref="subject", cascade="all, delete-orphan", order_by="Unit.number")
    experiments = db.relationship(
        "Experiment", backref="subject", cascade="all, delete-orphan", order_by="Experiment.number"
    )
    resources = db.relationship("Resource", backref="subject", cascade="all, delete-orphan")

    def to_dict(self):
        return {
            "id": self.id,
            "code": self.code,
            "name": self.name,
            "type": self.type,
            "credits": self.credits,
            "exam_date": self.exam_date.isoformat() if self.exam_date else None,
            "exam_time": self.exam_time,
            "venue": self.venue,
            "lab_manual_pdf": self.lab_manual_pdf,
            "record_work": self.record_work,
            "observation_work": self.observation_work,
        }


class AppMeta(db.Model):
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255), nullable=False)


class StoredFile(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    stored_name = db.Column(db.String(300), unique=True, nullable=False, index=True)
    original_name = db.Column(db.String(255), nullable=False)
    content_type = db.Column(db.String(120), nullable=False, default="application/octet-stream")
    size_bytes = db.Column(db.Integer, nullable=False, default=0)
    storage_backend = db.Column(db.String(30), nullable=False, default="local")  # local|db|vercel_blob
    blob_url = db.Column(db.String(500), nullable=True)
    blob_access = db.Column(db.String(20), nullable=True, default="public")
    data = db.Column(db.LargeBinary, nullable=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))


class Unit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id", ondelete="CASCADE"), nullable=False)
    number = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)
    notes_pdf = db.Column(db.String(300), nullable=True)


class Experiment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id", ondelete="CASCADE"), nullable=False)
    number = db.Column(db.Integer, nullable=False)
    title = db.Column(db.String(200), nullable=False)


class Resource(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id", ondelete="CASCADE"), nullable=False)
    kind = db.Column(db.String(30), nullable=False)  # practice|mid_paper
    title = db.Column(db.String(200), nullable=False)
    link = db.Column(db.String(300), nullable=False)


class UnitProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    unit_id = db.Column(db.Integer, db.ForeignKey("unit.id", ondelete="CASCADE"), nullable=False)
    completed = db.Column(db.Boolean, default=False)
    completed_at = db.Column(db.DateTime, nullable=True)
    __table_args__ = (db.UniqueConstraint("user_id", "unit_id", name="uq_user_unit"),)


class ExperimentProgress(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    experiment_id = db.Column(db.Integer, db.ForeignKey("experiment.id", ondelete="CASCADE"), nullable=False)
    completed = db.Column(db.Boolean, default=False)
    completed_at = db.Column(db.DateTime, nullable=True)
    __table_args__ = (db.UniqueConstraint("user_id", "experiment_id", name="uq_user_experiment"),)


# -------------------- Helpers --------------------


def ensure_admin():
    admin = User.query.filter_by(username="admin").first()
    if not admin:
        admin = User(username="admin", role="admin")
        admin.set_password(os.environ.get("ADMIN_PASSWORD", "admin123"))
        db.session.add(admin)
        db.session.commit()


def seed_database():
    if AppMeta.query.filter_by(key="seeded").first():
        return
    # Existing DBs created before AppMeta was added shouldn't re-seed if data/users already exist
    if Subject.query.first() or User.query.first():
        db.session.add(AppMeta(key="seeded", value="1"))
        db.session.commit()
        return
    seed_path = os.path.join(DATA_DIR, "seed.json")
    if not os.path.exists(seed_path):
        return
    with open(seed_path, "r", encoding="utf-8-sig") as f:
        data = json.load(f)

    for s in data.get("subjects", []):
        exam_date = None
        if s.get("exam_date"):
            exam_date = datetime.strptime(s["exam_date"], "%Y-%m-%d").date()
        subject = Subject(
            code=s["code"],
            name=s["name"],
            type=s["type"],
            credits=s.get("credits", 3),
            exam_date=exam_date,
            exam_time=s.get("exam_time"),
            venue=s.get("venue"),
            lab_manual_pdf=s.get("lab_manual_pdf"),
            record_work=s.get("record_work"),
            observation_work=s.get("observation_work"),
        )
        db.session.add(subject)
        db.session.flush()

        for u in s.get("units", []):
            db.session.add(
                Unit(
                    subject_id=subject.id,
                    number=u["number"],
                    title=u["title"],
                    notes_pdf=u.get("notes_pdf"),
                )
            )
        for e in s.get("experiments", []):
            db.session.add(
                Experiment(subject_id=subject.id, number=e["number"], title=e["title"])
            )
        for r in s.get("practice_questions", []):
            db.session.add(Resource(subject_id=subject.id, kind="practice", title=r["title"], link=r["link"]))
        for r in s.get("mid_papers", []):
            db.session.add(Resource(subject_id=subject.id, kind="mid_paper", title=r["title"], link=r["link"]))

    db.session.add(AppMeta(key="seeded", value="1"))
    db.session.commit()


def _safe_next_url(next_url):
    if not next_url:
        return None
    next_url = next_url.strip()
    if next_url.startswith("/") and not next_url.startswith("//"):
        return next_url
    return None


def _extract_ext(filename: str) -> str:
    if not filename or "." not in filename:
        return ""
    return filename.rsplit(".", 1)[1].strip().lower()


def _guess_mime_type(ext: str, fallback: str | None = None) -> str:
    if ext in EXTENSION_MIME_TYPES:
        return EXTENSION_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(f"file.{ext}")
    return guessed or fallback or "application/octet-stream"


def _save_uploaded_file(app, file_storage) -> tuple[str, str]:
    """Validate and persist an uploaded file; returns (rel_path, original_name)."""
    raw_name = (file_storage.filename or "").strip()
    if not raw_name:
        raise ValueError("No file selected.")

    ext = _extract_ext(raw_name)
    if ext not in ALLOWED_EXTENSIONS:
        allowed_str = ", ".join(f".{e}" for e in sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"Unsupported file format '.{ext or 'unknown'}'. Allowed: {allowed_str}")

    file_bytes = file_storage.read()
    if not file_bytes:
        raise ValueError("Uploaded file is empty.")

    max_bytes = app.config["MAX_CONTENT_LENGTH"]
    if len(file_bytes) > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size ({app.config['MAX_UPLOAD_MB']} MB).")

    base_part = raw_name.rsplit(".", 1)[0]
    safe_base = secure_filename(base_part) or "file"
    safe_original = secure_filename(raw_name) or f"{safe_base}.{ext}"
    if "." not in safe_original:
        safe_original = f"{safe_base}.{ext}"

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    stored_name = f"{stamp}_{uuid.uuid4().hex[:8]}_{safe_base[:80]}.{ext}"
    content_type = _guess_mime_type(ext, file_storage.mimetype)

    if _has_vercel_blob():
        from vercel.blob import BlobAccessError
        from vercel.blob import sync as blob_sync

        access = os.environ.get("BLOB_ACCESS", "public").strip().lower()
        if access not in ("public", "private"):
            access = "public"
        pathname = f"resources/{stored_name}"
        try:
            put_res = blob_sync.put_blob(
                pathname,
                file_bytes,
                access=access,
                content_type=content_type,
                add_random_suffix=False,
                allow_overwrite=True,
            )
        except BlobAccessError:
            fallback_access = "private" if access == "public" else "public"
            put_res = blob_sync.put_blob(
                pathname,
                file_bytes,
                access=fallback_access,
                content_type=content_type,
                add_random_suffix=False,
                allow_overwrite=True,
            )
            access = fallback_access

        sf = StoredFile(
            stored_name=stored_name,
            original_name=safe_original,
            content_type=content_type,
            size_bytes=len(file_bytes),
            storage_backend="vercel_blob",
            blob_url=put_res.url,
            blob_access=access,
            data=None,
        )
    elif IS_VERCEL and os.environ.get("DATABASE_URL"):
        # Persistent Postgres fallback when Vercel Blob is not configured
        sf = StoredFile(
            stored_name=stored_name,
            original_name=safe_original,
            content_type=content_type,
            size_bytes=len(file_bytes),
            storage_backend="db",
            blob_url=None,
            data=file_bytes,
        )
    else:
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], stored_name)
        with open(save_path, "wb") as f:
            f.write(file_bytes)
        sf = StoredFile(
            stored_name=stored_name,
            original_name=safe_original,
            content_type=content_type,
            size_bytes=len(file_bytes),
            storage_backend="local",
            blob_url=None,
            data=None,
        )

    db.session.add(sf)
    return f"/resources/{stored_name}", safe_original


def _is_link_still_referenced(link: str) -> bool:
    if not link:
        return False
    if Subject.query.filter_by(lab_manual_pdf=link).first():
        return True
    if Unit.query.filter_by(notes_pdf=link).first():
        return True
    if Resource.query.filter_by(link=link).first():
        return True
    return False


def _delete_stored_file_by_link(app, link: str):
    if not link or not link.startswith("/resources/"):
        return
    if _is_link_still_referenced(link):
        return
    stored_name = link[len("/resources/") :].split("?", 1)[0]
    sf = StoredFile.query.filter_by(stored_name=stored_name).first()
    if sf:
        if sf.storage_backend == "vercel_blob" and sf.blob_url and _has_vercel_blob():
            try:
                from vercel.blob import sync as blob_sync

                blob_sync.delete_blob(sf.blob_url)
            except Exception as exc:
                app.logger.warning("Failed to delete Vercel Blob %s: %s", sf.blob_url, exc)
        elif sf.storage_backend == "local":
            disk_path = os.path.join(app.config["UPLOAD_FOLDER"], stored_name)
            if os.path.isfile(disk_path):
                try:
                    os.remove(disk_path)
                except OSError as exc:
                    app.logger.warning("Failed to delete file %s: %s", disk_path, exc)
        db.session.delete(sf)
    else:
        disk_path = os.path.join(app.config["UPLOAD_FOLDER"], os.path.basename(stored_name))
        if os.path.isfile(disk_path):
            try:
                os.remove(disk_path)
            except OSError:
                pass


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    user = db.session.get(User, uid)
    if not user:
        session.pop("user_id", None)
        session.pop("username", None)
        session.pop("role", None)
    return user


def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not current_user():
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Authentication required"}), 401
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        return f(*args, **kwargs)

    return wrapper


def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        user = current_user()
        if not user:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Admin authentication required"}), 401
            flash("Please log in as administrator to continue.", "warning")
            return redirect(url_for("login", next=request.path))
        if user.role != "admin":
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Admin access required"}), 403
            flash("Admin access required.", "error")
            return redirect(url_for("index"))
        return f(*args, **kwargs)

    return wrapper


def get_or_create_guest_user():
    """Fallback guest account (used only when no student name is set)."""
    user = User.query.filter_by(username="guest").first()
    if not user:
        user = User(username="guest", role="student")
        user.set_password("guest-local-account")
        db.session.add(user)
        db.session.commit()
    return user


def get_or_create_student_user(display_name):
    display_name = (display_name or "").strip()
    if not display_name:
        return None
    # Stable key per name (keeps a personal progress record in this browser/session context)
    key = "student_" + "".join(ch.lower() if ch.isalnum() else "_" for ch in display_name).strip("_")[:60]
    if not key or key == "student_":
        key = "student_user"
    user = User.query.filter_by(username=key).first()
    if not user:
        user = User(username=key, role="student")
        user.set_password("name-only-session-account")
        db.session.add(user)
        db.session.commit()
    return user


def active_user():
    user = current_user()
    if user:
        return user
    name = session.get("student_name")
    if name:
        user = get_or_create_student_user(name)
        if user:
            return user
    return get_or_create_guest_user()


def require_student_name():
    # Allow admin and already-identified students
    if current_user() or session.get("student_name"):
        return None
    next_url = request.path
    return redirect(url_for("enter_page", next=next_url))


def days_until(d, exam_time_value=None, now=None):
    if not d:
        return None
    now = now or now_kolkata()
    # If exam is today but time has already passed, treat as passed (-1).
    if exam_is_passed(d, exam_time_value, now=now):
        # keep negative days for past dates; same-day passed becomes -1
        delta = (d - now.date()).days
        return delta if delta < 0 else -1
    return (d - now.date()).days


def subject_progress(subject, user):
    if subject.type == "semester":
        total = len(subject.units)
        if total == 0:
            return {"completed": 0, "total": 0, "percent": 0}
        unit_ids = [u.id for u in subject.units]
        completed = UnitProgress.query.filter(
            UnitProgress.user_id == user.id,
            UnitProgress.unit_id.in_(unit_ids),
            UnitProgress.completed == True,  # noqa: E712
        ).count()
        return {"completed": completed, "total": total, "percent": round(completed * 100 / total)}
    else:
        total = len(subject.experiments)
        if total == 0:
            return {"completed": 0, "total": 0, "percent": 0}
        exp_ids = [e.id for e in subject.experiments]
        completed = ExperimentProgress.query.filter(
            ExperimentProgress.user_id == user.id,
            ExperimentProgress.experiment_id.in_(exp_ids),
            ExperimentProgress.completed == True,  # noqa: E712
        ).count()
        return {"completed": completed, "total": total, "percent": round(completed * 100 / total)}


def overall_progress(user):
    sem_subjects = Subject.query.filter_by(type="semester").all()
    ext_subjects = Subject.query.filter_by(type="external").all()
    total = 0
    completed = 0
    for s in sem_subjects:
        p = subject_progress(s, user)
        total += p["total"]
        completed += p["completed"]
    for s in ext_subjects:
        p = subject_progress(s, user)
        total += p["total"]
        completed += p["completed"]
    percent = round(completed * 100 / total) if total else 0
    return {"completed": completed, "total": total, "percent": percent}


def priority_score(subject, user):
    """Higher score = higher priority."""
    p = subject_progress(subject, user)
    remaining_ratio = 1 - (p["percent"] / 100.0)
    d = days_until(subject.exam_date, getattr(subject, "exam_time", None))
    if d is None:
        urgency = 0.2
    elif d < 0:
        urgency = 0.0  # exam passed - do not recommend
    else:
        # closer exams get higher urgency; clamp to avoid division by zero
        urgency = 1.0 / (1 + max(d, 0))
    credit_weight = subject.credits / 4.0  # normalize around typical 4-credit max
    # Weighted combination: urgency and remaining work matter most
    score = (0.5 * urgency) + (0.3 * remaining_ratio) + (0.2 * credit_weight)
    return round(score, 4)


def build_study_plan(user, days=14):
    """Generate a day-by-day plan prioritizing subjects."""
    subjects = Subject.query.order_by(Subject.exam_date.asc()).all()
    # rank subjects
    ranked = []
    for s in subjects:
        p = subject_progress(s, user)
        d = days_until(s.exam_date, s.exam_time)
        ranked.append(
            {
                "subject": s,
                "score": priority_score(s, user),
                "progress": p,
                "days_left": d,
            }
        )
    # Sort: upcoming (non-negative days_left, including TBA last among upcoming) first, then passed.
    def _rank_key(x):
        d = x["days_left"]
        passed = 1 if (d is not None and d < 0) else 0
        d_norm = d if d is not None else 9999
        return (passed, -x["score"], d_norm)
    ranked.sort(key=_rank_key)

    # Build per-day tasks (only from upcoming/non-passed exams)
    plan = []
    today = today_kolkata()
    # collect pending items per subject in priority order
    pending_queue = []
    for item in ranked:
        s = item["subject"]
        if item["days_left"] is not None and item["days_left"] < 0:
            continue  # exclude passed exams from recommendations
        if s.type == "semester":
            for u in s.units:
                prog = UnitProgress.query.filter_by(user_id=user.id, unit_id=u.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "unit",
                            "label": f"Unit {u.number}: {u.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                            "_exam_date_obj": s.exam_date,
                        }
                    )
        else:
            for e in s.experiments:
                prog = ExperimentProgress.query.filter_by(user_id=user.id, experiment_id=e.id).first()
                if not (prog and prog.completed):
                    pending_queue.append(
                        {
                            "subject_code": s.code,
                            "subject_name": s.name,
                            "subject_type": s.type,
                            "kind": "experiment",
                            "label": f"Exp {e.number}: {e.title}",
                            "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                            "_exam_date_obj": s.exam_date,
                        }
                    )

    # Distribute tasks across days, but never schedule a task on/after its exam date.
    # (Study should happen before the exam day; same-day is too late for planning.)
    tasks_per_day = 3
    scheduled_counts = {}  # index -> count
    for i in range(days):
        day = today + timedelta(days=i)
        tasks = []
        for idx, task in enumerate(pending_queue):
            if scheduled_counts.get(idx, 0) >= 1:
                continue
            exam_dt = task.get("_exam_date_obj")
            # Skip tasks whose exam has no date only? No, allow TBA.
            # Do not schedule on or after exam date.
            if exam_dt is not None and day >= exam_dt:
                continue
            tasks.append({k: v for k, v in task.items() if not k.startswith("_")})
            scheduled_counts[idx] = 1
            if len(tasks) >= tasks_per_day:
                break
        plan.append(
            {
                "date": day.isoformat(),
                "label": day.strftime("%a, %d %b"),
                "is_today": day == today,
                "tasks": tasks,
            }
        )

    # Trim trailing empty days but keep at least 7 days
    last_non_empty = 6
    for i, d in enumerate(plan):
        if d["tasks"]:
            last_non_empty = i
    plan = plan[: max(7, last_non_empty + 1)]

    upcoming_ranked = [r for r in ranked if not (r["days_left"] is not None and r["days_left"] < 0)]
    completed_ranked = [r for r in ranked if (r["days_left"] is not None and r["days_left"] < 0)]
    return {"ranked": ranked, "upcoming_ranked": upcoming_ranked, "completed_ranked": completed_ranked, "plan": plan}


# -------------------- Routes --------------------


def register_routes(app):
    @app.context_processor
    def inject_globals():
        return {
            "current_user": current_user(),
            "student_name": session.get("student_name"),
            "today": today_kolkata(),
        }

    @app.template_filter("days_until")
    def days_until_filter(d):
        return days_until(d)

    @app.template_filter("datefmt")
    def datefmt(d, fmt="%d %b %Y"):
        if not d:
            return "TBA"
        if isinstance(d, str):
            try:
                return datetime.strptime(d[:10], "%Y-%m-%d").strftime(fmt)
            except ValueError:
                return d
        return d.strftime(fmt)

    @app.errorhandler(RequestEntityTooLarge)
    def handle_file_too_large(_err):
        msg = f"File is too large. Maximum upload size is {app.config['MAX_UPLOAD_MB']} MB."
        if request.is_json or request.headers.get("Accept", "").startswith("application/json"):
            return jsonify({"error": msg}), 413
        flash(msg, "error")
        return redirect(url_for("admin_page"))

    # ---------- Pages ----------

    @app.route("/", methods=["GET"])
    def enter_page():
        # Welcome / name-entry page (StudyFlow-style)
        if current_user() or session.get("student_name"):
            # Already identified; go to dashboard unless an explicit next is present
            next_url = _safe_next_url(request.args.get("next"))
            if next_url:
                return redirect(next_url)
            return redirect(url_for("dashboard"))
        return render_template("enter.html", next_url=request.args.get("next", ""))

    @app.route("/enter", methods=["POST"])
    def enter_submit():
        name = (request.form.get("display_name") or "").strip()
        next_url = (request.form.get("next_url") or "").strip()
        if len(name) < 2:
            flash("Please enter your name (at least 2 characters).", "error")
            return render_template("enter.html", next_url=next_url), 400
        session["student_name"] = name[:80]
        # Ensure a backing user record exists for progress tracking
        get_or_create_student_user(session["student_name"])
        safe_next = _safe_next_url(next_url)
        if safe_next:
            return redirect(safe_next)
        return redirect(url_for("dashboard"))

    @app.route("/switch-student")
    def switch_student():
        session.pop("student_name", None)
        flash("You can enter a different name now.", "success")
        return redirect(url_for("enter_page"))

    @app.route("/dashboard")
    def dashboard():
        gate = require_student_name()
        if gate:
            return gate
        user = active_user()
        sem_subjects = Subject.query.filter_by(type="semester").order_by(Subject.exam_date.asc()).all()
        ext_subjects = Subject.query.filter_by(type="external").order_by(Subject.exam_date.asc()).all()
        plan_data = build_study_plan(user, days=14)
        today_plan = next((d for d in plan_data["plan"] if d["is_today"]), {"tasks": []})
        overall = overall_progress(user)
        # attach progress for display
        for s in sem_subjects + ext_subjects:
            s.progress = subject_progress(s, user)
            s.days_left = days_until(s.exam_date, s.exam_time)
        all_subjects = sorted(
            sem_subjects + ext_subjects,
            key=lambda s: (s.exam_date is None, s.exam_date or date.max, s.code),
        )
        upcoming_all = [s for s in all_subjects if not (s.days_left is not None and s.days_left < 0)]
        passed_all = [s for s in all_subjects if (s.days_left is not None and s.days_left < 0)]
        return render_template(
            "index.html",
            sem_subjects=sem_subjects,
            ext_subjects=ext_subjects,
            upcoming_all=upcoming_all,
            passed_all=passed_all,
            today_plan=today_plan,
            overall=overall,
        )

    @app.route("/index")
    def index():
        # Backward-compatible alias
        return redirect(url_for("dashboard"))

    @app.route("/planner")
    def planner_page():
        gate = require_student_name()
        if gate:
            return gate
        user = active_user()
        plan_data = build_study_plan(user, days=14)
        ranked = []
        for item in plan_data["ranked"]:
            s = item["subject"]
            ranked.append(
                {
                    "id": s.id,
                    "code": s.code,
                    "name": s.name,
                    "type": s.type,
                    "credits": s.credits,
                    "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                    "days_left": item["days_left"],
                    "progress": item["progress"],
                    "score": item["score"],
                }
            )
        overall = overall_progress(user)
        completed = []
        for item in plan_data.get("completed_ranked", []):
            ss = item["subject"]
            completed.append({
                "id": ss.id, "code": ss.code, "name": ss.name, "type": ss.type,
                "credits": ss.credits, "exam_date": ss.exam_date.isoformat() if ss.exam_date else None,
                "days_left": item["days_left"], "progress": item["progress"], "score": item["score"],
            })
        upcoming = [r for r in ranked if not (r["days_left"] is not None and r["days_left"] < 0)]
        return render_template("planner.html", ranked=upcoming, completed=completed, plan=plan_data["plan"], overall=overall, all_completed=(len(upcoming) == 0))

    @app.route("/subject/<code>")
    def subject_page(code):
        gate = require_student_name()
        if gate:
            return gate
        user = active_user()
        subject = Subject.query.filter_by(code=code).first_or_404()
        if subject.type == "external":
            return redirect(url_for("external_page", code=code))
        # units with progress
        units = []
        for u in subject.units:
            prog = UnitProgress.query.filter_by(user_id=user.id, unit_id=u.id).first()
            units.append(
                {
                    "id": u.id,
                    "number": u.number,
                    "title": u.title,
                    "notes_pdf": u.notes_pdf,
                    "completed": bool(prog and prog.completed),
                }
            )
        practice = Resource.query.filter_by(subject_id=subject.id, kind="practice").all()
        mid_papers = Resource.query.filter_by(subject_id=subject.id, kind="mid_paper").all()
        progress = subject_progress(subject, user)
        return render_template(
            "subject.html",
            subject=subject,
            units=units,
            practice=practice,
            mid_papers=mid_papers,
            progress=progress,
            days_left=days_until(subject.exam_date, subject.exam_time),
        )

    @app.route("/external/<code>")
    def external_page(code):
        gate = require_student_name()
        if gate:
            return gate
        user = active_user()
        subject = Subject.query.filter_by(code=code, type="external").first_or_404()
        experiments = []
        for e in subject.experiments:
            prog = ExperimentProgress.query.filter_by(user_id=user.id, experiment_id=e.id).first()
            experiments.append(
                {
                    "id": e.id,
                    "number": e.number,
                    "title": e.title,
                    "completed": bool(prog and prog.completed),
                }
            )
        practice = Resource.query.filter_by(subject_id=subject.id, kind="practice").all()
        mid_papers = Resource.query.filter_by(subject_id=subject.id, kind="mid_paper").all()
        progress = subject_progress(subject, user)
        return render_template(
            "external.html",
            subject=subject,
            experiments=experiments,
            practice=practice,
            mid_papers=mid_papers,
            progress=progress,
            days_left=days_until(subject.exam_date, subject.exam_time),
        )

    # ---------- Auth ----------

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = User.query.filter_by(username=username).first()
            if user and user.check_password(password):
                session["user_id"] = user.id
                session["username"] = user.username
                session["role"] = user.role
                flash("Logged in successfully.", "success")
                next_url = _safe_next_url(request.args.get("next")) or url_for("index")
                return redirect(next_url)
            flash("Invalid username or password.", "error")
        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        flash("Logged out.", "success")
        return redirect(url_for("index"))

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not username or not password:
                flash("Username and password are required.", "error")
                return render_template("register.html")
            if len(password) < 4:
                flash("Password must be at least 4 characters.", "error")
                return render_template("register.html")
            if User.query.filter_by(username=username).first():
                flash("Username already taken.", "error")
                return render_template("register.html")
            user = User(username=username, role="student")
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            session["user_id"] = user.id
            session["username"] = user.username
            session["role"] = user.role
            flash("Account created.", "success")
            return redirect(url_for("index"))
        return render_template("register.html")

    # ---------- Admin ----------

    @app.route("/admin")
    @admin_required
    def admin_page():
        subjects = Subject.query.order_by(Subject.type.desc(), Subject.exam_date.asc()).all()
        storage_warnings = []
        if IS_VERCEL and not _has_persistent_db():
            storage_warnings.append(
                "Vercel ephemeral /tmp SQLite is active because DATABASE_URL is not configured. "
                "Added/deleted subjects and uploads will reset on cold starts. "
                "Set DATABASE_URL (and optionally BLOB_READ_WRITE_TOKEN) in Vercel Environment Variables."
            )
        elif IS_VERCEL and not _has_vercel_blob():
            storage_warnings.append(
                "BLOB_READ_WRITE_TOKEN is not set. Uploaded files are stored persistently in PostgreSQL; "
                "connect a Vercel Blob store to serve large files from CDN."
            )
        return render_template(
            "admin.html",
            subjects=subjects,
            max_upload_mb=app.config["MAX_UPLOAD_MB"],
            allowed_extensions=sorted(ALLOWED_EXTENSIONS),
            storage_warnings=storage_warnings,
        )

    @app.route("/admin/subject/add", methods=["POST"])
    @admin_required
    def admin_add_subject():
        code = (request.form.get("code") or "").strip().upper()
        name = (request.form.get("name") or "").strip()
        stype = (request.form.get("type") or "").strip().lower()
        credits_raw = (request.form.get("credits") or "3").strip()
        exam_date_raw = (request.form.get("exam_date") or "").strip()
        exam_time = (request.form.get("exam_time") or "").strip() or None
        venue = (request.form.get("venue") or "").strip() or None

        if not code or not name:
            flash("Subject code and name are required.", "error")
            return redirect(url_for("admin_page"))
        if stype not in ("semester", "external"):
            flash("Invalid subject type.", "error")
            return redirect(url_for("admin_page"))
        if Subject.query.filter_by(code=code).first():
            flash(f"Subject code '{code}' already exists.", "error")
            return redirect(url_for("admin_page"))
        try:
            credits = max(1, min(10, int(credits_raw)))
        except ValueError:
            credits = 3
        exam_date = None
        if exam_date_raw:
            try:
                exam_date = datetime.strptime(exam_date_raw, "%Y-%m-%d").date()
            except ValueError:
                flash("Invalid exam date.", "error")
                return redirect(url_for("admin_page"))

        subject = Subject(
            code=code,
            name=name,
            type=stype,
            credits=credits,
            exam_date=exam_date,
            exam_time=exam_time,
            venue=venue,
        )
        db.session.add(subject)
        db.session.flush()

        # Create sensible defaults so the subject page is usable immediately
        if stype == "semester":
            for i in range(1, 6):
                db.session.add(Unit(subject_id=subject.id, number=i, title=f"Unit {i}"))
        else:
            # default placeholders for external labs; admin can rename via DB/seed later
            default_exps = ["Experiment 1", "Experiment 2", "Experiment 3", "Experiment 4", "Experiment 5"]
            for i, title in enumerate(default_exps, start=1):
                db.session.add(Experiment(subject_id=subject.id, number=i, title=title))

        db.session.commit()
        flash(f"Added {code} ({stype}).", "success")
        return redirect(url_for("admin_page"))

    @app.route("/admin/subject/<int:subject_id>/delete", methods=["GET", "POST", "DELETE"])
    @admin_required
    def admin_delete_subject(subject_id):
        wants_json = request.is_json or "application/json" in request.headers.get("Accept", "")
        if request.method == "GET":
            flash("Use the Delete button in the Admin Panel to delete a subject.", "warning")
            return redirect(url_for("admin_page"))

        subject = db.session.get(Subject, subject_id)
        if not subject:
            msg = "Subject not found or already deleted."
            if wants_json:
                return jsonify({"error": msg}), 404
            flash(msg, "error")
            return redirect(url_for("admin_page"))

        code = subject.code
        name = subject.name
        links_to_clean = []
        if subject.lab_manual_pdf:
            links_to_clean.append(subject.lab_manual_pdf)
        for u in subject.units:
            if u.notes_pdf:
                links_to_clean.append(u.notes_pdf)
        for r in subject.resources:
            if r.link:
                links_to_clean.append(r.link)

        try:
            unit_ids = [u.id for u in subject.units]
            exp_ids = [e.id for e in subject.experiments]
            if unit_ids:
                UnitProgress.query.filter(UnitProgress.unit_id.in_(unit_ids)).delete(
                    synchronize_session=False
                )
            if exp_ids:
                ExperimentProgress.query.filter(ExperimentProgress.experiment_id.in_(exp_ids)).delete(
                    synchronize_session=False
                )
            db.session.flush()
            db.session.delete(subject)
            db.session.flush()
            for link in links_to_clean:
                _delete_stored_file_by_link(app, link)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("Failed to delete subject %s: %s", subject_id, exc)
            msg = f"Failed to delete {code}: {exc}"
            if wants_json:
                return jsonify({"error": msg}), 500
            flash(msg, "error")
            return redirect(url_for("admin_page"))

        msg = f"Deleted {code} ({name})."
        if wants_json:
            return jsonify({"ok": True, "message": msg, "deleted_id": subject_id})
        flash(msg, "success")
        return redirect(url_for("admin_page"))

    @app.route("/admin/subject/<int:subject_id>/edit", methods=["POST"])
    @admin_required
    def admin_edit_subject(subject_id):
        subject = db.session.get(Subject, subject_id)
        if not subject:
            flash("Subject not found.", "error")
            return redirect(url_for("admin_page"))

        name = (request.form.get("name") or "").strip()
        if not name:
            flash("Subject name cannot be empty.", "error")
            return redirect(url_for("admin_page"))

        credits_raw = (request.form.get("credits") or str(subject.credits)).strip()
        try:
            credits = max(1, min(10, int(credits_raw)))
        except ValueError:
            flash("Credits must be a valid number between 1 and 10.", "error")
            return redirect(url_for("admin_page"))

        exam_date_raw = (request.form.get("exam_date") or "").strip()
        exam_date = None
        if exam_date_raw:
            try:
                exam_date = datetime.strptime(exam_date_raw, "%Y-%m-%d").date()
            except ValueError:
                flash("Invalid exam date format.", "error")
                return redirect(url_for("admin_page"))

        try:
            subject.name = name
            subject.credits = credits
            subject.exam_date = exam_date
            subject.exam_time = (request.form.get("exam_time") or "").strip() or None
            subject.venue = (request.form.get("venue") or "").strip() or None
            if subject.type == "external":
                subject.record_work = request.form.get("record_work", subject.record_work)
                subject.observation_work = request.form.get("observation_work", subject.observation_work)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("Failed to update subject %s: %s", subject_id, exc)
            flash(f"Failed to update {subject.code}: {exc}", "error")
            return redirect(url_for("admin_page"))

        flash(f"Updated {subject.code}.", "success")
        return redirect(url_for("admin_page"))

    @app.route("/admin/upload", methods=["POST"])
    @admin_required
    def admin_upload():
        wants_json = request.is_json or "application/json" in request.headers.get("Accept", "")

        def _err(message, status=400):
            if wants_json:
                return jsonify({"error": message}), status
            flash(message, "error")
            return redirect(url_for("admin_page"))

        subject_id = request.form.get("subject_id", type=int)
        kind = (request.form.get("kind") or "").strip()
        if not subject_id:
            return _err("Missing subject ID.")

        subject = db.session.get(Subject, subject_id)
        if not subject:
            return _err("Subject not found.", 404)

        unit = None
        if kind == "lab_manual":
            if subject.type != "external":
                return _err("Lab manuals can only be uploaded for external lab subjects.")
        elif kind == "unit_notes":
            if subject.type != "semester":
                return _err("Unit notes can only be uploaded for semester subjects.")
            unit_id = request.form.get("unit_id", type=int)
            if not unit_id:
                return _err("Please select a unit.")
            unit = db.session.get(Unit, unit_id)
            if not unit or unit.subject_id != subject.id:
                return _err("Invalid unit selected for this subject.")
        elif kind in ("resource_practice", "resource_mid"):
            pass
        else:
            return _err("Unknown upload kind.")

        file = request.files.get("file") or request.files.get("pdf")
        if not file or not (file.filename or "").strip():
            return _err("No file selected. Please choose a file to upload.")

        old_link = None
        try:
            rel_path, safe_original = _save_uploaded_file(app, file)
            if kind == "lab_manual":
                old_link = subject.lab_manual_pdf
                subject.lab_manual_pdf = rel_path
            elif kind == "unit_notes":
                old_link = unit.notes_pdf
                unit.notes_pdf = rel_path
            elif kind in ("resource_practice", "resource_mid"):
                default_title = safe_original.rsplit(".", 1)[0] if "." in safe_original else safe_original
                title = (request.form.get("title") or "").strip() or default_title
                rkind = "practice" if kind == "resource_practice" else "mid_paper"
                db.session.add(Resource(subject_id=subject.id, kind=rkind, title=title, link=rel_path))

            db.session.flush()
            if old_link:
                _delete_stored_file_by_link(app, old_link)
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            return _err(str(exc))
        except Exception as exc:
            db.session.rollback()
            app.logger.exception("File upload failed: %s", exc)
            return _err(f"File upload failed: {exc}", 500)

        msg = f"Uploaded '{safe_original}' successfully."
        if wants_json:
            return jsonify({"ok": True, "message": msg, "path": rel_path})
        flash(msg, "success")
        return redirect(url_for("admin_page"))

    @app.route("/admin/resource/<int:resource_id>/delete", methods=["POST", "DELETE"])
    @admin_required
    def admin_delete_resource(resource_id):
        resource = db.session.get(Resource, resource_id)
        if not resource:
            flash("Resource not found.", "error")
            return redirect(url_for("admin_page"))
        link = resource.link
        title = resource.title
        try:
            db.session.delete(resource)
            db.session.flush()
            _delete_stored_file_by_link(app, link)
            db.session.commit()
        except Exception as exc:
            db.session.rollback()
            flash(f"Failed to delete resource '{title}': {exc}", "error")
            return redirect(url_for("admin_page"))
        flash(f"Removed resource '{title}'.", "success")
        return redirect(url_for("admin_page"))

    # ---------- API ----------

    @app.route("/api/subjects")
    def api_subjects():
        user = active_user()
        subjects = Subject.query.order_by(Subject.exam_date.asc()).all()
        result = []
        for s in subjects:
            d = s.to_dict()
            d["days_left"] = days_until(s.exam_date, s.exam_time)
            d["progress"] = subject_progress(s, user)
            result.append(d)
        return jsonify(result)

    @app.route("/api/plan")
    def api_plan():
        user = active_user()
        data = build_study_plan(user, days=14)
        ranked = []
        for item in data["ranked"]:
            s = item["subject"]
            ranked.append(
                {
                    "code": s.code,
                    "name": s.name,
                    "type": s.type,
                    "credits": s.credits,
                    "exam_date": s.exam_date.isoformat() if s.exam_date else None,
                    "days_left": item["days_left"],
                    "progress": item["progress"],
                    "score": item["score"],
                }
            )
        return jsonify({"ranked": ranked, "plan": data["plan"], "overall": overall_progress(user)})

    @app.route("/api/progress/unit/<int:unit_id>", methods=["POST"])
    def api_toggle_unit(unit_id):
        user = active_user()
        unit = Unit.query.get_or_404(unit_id)
        prog = UnitProgress.query.filter_by(user_id=user.id, unit_id=unit.id).first()
        if not prog:
            prog = UnitProgress(user_id=user.id, unit_id=unit.id, completed=False)
            db.session.add(prog)
        prog.completed = not prog.completed
        prog.completed_at = datetime.now(timezone.utc) if prog.completed else None
        db.session.commit()
        subject = db.session.get(Subject, unit.subject_id)
        return jsonify(
            {
                "unit_id": unit.id,
                "completed": prog.completed,
                "subject_progress": subject_progress(subject, user),
                "overall": overall_progress(user),
            }
        )

    @app.route("/api/progress/experiment/<int:experiment_id>", methods=["POST"])
    def api_toggle_experiment(experiment_id):
        user = active_user()
        exp = Experiment.query.get_or_404(experiment_id)
        prog = ExperimentProgress.query.filter_by(user_id=user.id, experiment_id=exp.id).first()
        if not prog:
            prog = ExperimentProgress(user_id=user.id, experiment_id=exp.id, completed=False)
            db.session.add(prog)
        prog.completed = not prog.completed
        prog.completed_at = datetime.now(timezone.utc) if prog.completed else None
        db.session.commit()
        subject = db.session.get(Subject, exp.subject_id)
        return jsonify(
            {
                "experiment_id": exp.id,
                "completed": prog.completed,
                "subject_progress": subject_progress(subject, user),
                "overall": overall_progress(user),
            }
        )

    @app.route("/api/progress/overall")
    def api_overall():
        user = active_user()
        # per subject summary
        subs = []
        for s in Subject.query.order_by(Subject.exam_date.asc()).all():
            subs.append(
                {
                    "code": s.code,
                    "name": s.name,
                    "type": s.type,
                    "progress": subject_progress(s, user),
                }
            )
        return jsonify({"overall": overall_progress(user), "subjects": subs})

    # Serve resources from Vercel Blob, DB storage, upload folder, or repo static/resources
    @app.route("/resources/<path:filename>")
    def resource_file(filename):
        is_download = request.args.get("download", "").lower() in ("1", "true", "yes")
        sf = StoredFile.query.filter_by(stored_name=filename).first()
        if sf:
            if sf.storage_backend == "vercel_blob" and sf.blob_url:
                if is_download or sf.blob_access == "private":
                    from vercel.blob import sync as blob_sync

                    res = blob_sync.get_blob(sf.blob_url, access=sf.blob_access or "public")
                    return send_file(
                        io.BytesIO(res.body),
                        mimetype=sf.content_type or "application/octet-stream",
                        as_attachment=is_download,
                        download_name=sf.original_name,
                    )
                return redirect(sf.blob_url)
            if sf.storage_backend == "db" and sf.data is not None:
                return send_file(
                    io.BytesIO(sf.data),
                    mimetype=sf.content_type or "application/octet-stream",
                    as_attachment=is_download,
                    download_name=sf.original_name,
                )

        safe_name = os.path.basename(filename)
        if safe_name != filename:
            abort(404)

        download_name = sf.original_name if sf else safe_name
        mimetype = sf.content_type if sf else _guess_mime_type(_extract_ext(safe_name))

        upload_folder = app.config["UPLOAD_FOLDER"]
        if os.path.isfile(os.path.join(upload_folder, safe_name)):
            return send_from_directory(
                upload_folder,
                safe_name,
                mimetype=mimetype,
                as_attachment=is_download,
                download_name=download_name,
            )

        repo_static = os.path.join(BASE_DIR, "static", "resources")
        if os.path.isfile(os.path.join(repo_static, safe_name)):
            return send_from_directory(
                repo_static,
                safe_name,
                mimetype=mimetype,
                as_attachment=is_download,
                download_name=download_name,
            )
        abort(404)


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    debug = os.environ.get("FLASK_DEBUG", "").lower() in ("1", "true", "yes")
    app.run(host="0.0.0.0", port=port, debug=debug)
