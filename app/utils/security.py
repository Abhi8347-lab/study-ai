from collections import defaultdict
from functools import wraps
import secrets
import time
from threading import Lock
from flask import abort, current_app, flash, jsonify, redirect, request, session, url_for
from flask_login import current_user
from app.extensions import db
from app.models import Admin, StudentActivity, UserSession, UserSettings, utcnow

_rate_lock = Lock()
_rate_buckets: dict[str, list[float]] = defaultdict(list)


def clear_rate_limits() -> None:
    with _rate_lock:
        _rate_buckets.clear()


def rate_limit(max_requests: int = 10, window_seconds: int = 60):
    """Simple thread-safe sliding-window rate limiter for sensitive endpoints."""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            if current_app.config.get("TESTING"):
                return func(*args, **kwargs)
            client_ip = request.remote_addr or "unknown"
            key = f"{request.endpoint}:{client_ip}"
            now = time.time()
            with _rate_lock:
                recent = [ts for ts in _rate_buckets[key] if now - ts < window_seconds]
                if len(recent) >= max_requests:
                    if request.is_json or request.path.startswith("/api/"):
                        return jsonify({"error": "Too many requests. Please wait a moment and try again."}), 429
                    flash("Too many attempts. Please wait a moment before trying again.", "danger")
                    return redirect(request.url), 429
                recent.append(now)
                _rate_buckets[key] = recent
            return func(*args, **kwargs)

        return wrapper

    return decorator


def admin_required(func):
    """Enforces server-side authentication and active Admin status."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Administrator authentication required."}), 401
            return redirect(url_for("auth.login", next=request.url))
        user = current_user._get_current_object()
        if not isinstance(user, Admin) or not user.is_active:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Administrator access revoked or unauthorized."}), 403
            abort(403)
        return func(*args, **kwargs)

    return wrapper


def super_admin_required(func):
    """Enforces Super Admin privileges on the server."""

    @wraps(func)
    @admin_required
    def wrapper(*args, **kwargs):
        if not current_user.is_super_admin:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Super Admin privileges are required."}), 403
            abort(403)
        return func(*args, **kwargs)

    return wrapper


def permission_required(permission_name: str):
    """Enforces granular admin permission on the server."""

    def decorator(func):
        @wraps(func)
        @admin_required
        def wrapper(*args, **kwargs):
            if not current_user.has_permission(permission_name):
                if request.is_json or request.path.startswith("/api/"):
                    return jsonify({"error": f"Missing required permission: {permission_name}"}), 403
                abort(403)
            return func(*args, **kwargs)

        return wrapper

    return decorator


def get_current_student_session(touch: bool = True) -> UserSession | None:
    token = session.get("student_session_token")
    if not token:
        return None
    student = UserSession.query.filter_by(session_token=token).first()
    if not student:
        session.pop("student_session_token", None)
        return None
    if touch:
        student.last_seen_at = utcnow()
        student.is_active = True
        if request.endpoint and not request.path.startswith("/static") and not request.path.startswith("/api/student/heartbeat"):
            student.last_page = request.path[:255]
        db.session.commit()
    return student


def create_student_session(display_name: str) -> UserSession:
    token = secrets.token_urlsafe(32)
    student = UserSession(
        session_token=token,
        display_name=display_name.strip()[:80],
        is_active=True,
        last_seen_at=utcnow(),
        last_page="/dashboard",
        user_agent=(request.headers.get("User-Agent") or "")[:255],
        ip_address=(request.remote_addr or "")[:64],
    )
    db.session.add(student)
    db.session.flush()

    default_hours = 3.5
    settings = UserSettings(
        student_session_id=student.id,
        theme="light",
        daily_study_hours=default_hours,
        preferred_start_time="18:00",
        include_buffer_time=True,
    )
    db.session.add(settings)
    db.session.commit()

    session.permanent = True
    session["student_session_token"] = token
    return student


def student_required(func):
    """Ensures a student session exists (redirects to Welcome screen if not)."""

    @wraps(func)
    def wrapper(*args, **kwargs):
        student = get_current_student_session(touch=True)
        if not student:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({"error": "Please enter your name on the welcome screen first."}), 401
            return redirect(url_for("student.welcome", next=request.path))
        return func(*args, **kwargs)

    return wrapper


def log_student_activity(
    student_session: UserSession | None,
    action: str,
    details: str = "",
    resource_id: int | None = None,
) -> None:
    if not student_session:
        return
    activity = StudentActivity(
        student_session_id=student_session.id,
        resource_id=resource_id,
        action=action[:64],
        details=(details or "")[:255],
    )
    db.session.add(activity)
    db.session.commit()
