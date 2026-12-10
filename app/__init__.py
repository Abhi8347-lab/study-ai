import os
from threading import Lock
from flask import Flask, redirect, render_template, request, url_for
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix
from config import IS_VERCEL, config_by_name
from app.extensions import csrf, db, login_manager, migrate
from app.models import Admin

_db_init_lock = Lock()


def _ensure_db_ready(app: Flask) -> None:
    if app.extensions.get("studyflow_db_ready"):
        return
    with _db_init_lock:
        if app.extensions.get("studyflow_db_ready"):
            return
        with app.app_context():
            db.create_all()
            from app.services.seed_service import seed_initial_data

            seed_initial_data()
        app.extensions["studyflow_db_ready"] = True


def create_app(config_name: str | None = None) -> Flask:
    env_name = config_name or os.environ.get("FLASK_ENV") or "development"
    cfg = config_by_name.get(env_name, config_by_name["default"])

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(cfg)
    if env_name == "production" or IS_VERCEL:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    if IS_VERCEL and not (os.environ.get("SECRET_KEY") or "").strip():
        app.logger.warning("SECRET_KEY is not set in Vercel environment variables; sessions will reset across cold starts.")

    try:
        os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    except OSError:
        fallback_uploads = "/tmp/studyflow_uploads"
        os.makedirs(fallback_uploads, exist_ok=True)
        app.config["UPLOAD_FOLDER"] = fallback_uploads

    db.init_app(app)
    login_manager.init_app(app)
    migrate.init_app(app, db)
    csrf.init_app(app)

    @login_manager.user_loader
    def load_admin(user_id: str):
        try:
            admin = db.session.get(Admin, int(user_id))
            if admin and admin.is_active:
                return admin
        except (TypeError, ValueError):
            pass
        return None

    from app.routes.auth import auth_bp
    from app.routes.student import student_bp
    from app.routes.timetable import timetable_bp
    from app.routes.resources import resources_bp
    from app.routes.planner import planner_bp
    from app.routes.admin import admin_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(timetable_bp)
    app.register_blueprint(resources_bp)
    app.register_blueprint(planner_bp)
    app.register_blueprint(admin_bp)

    @app.context_processor
    def inject_globals():
        from app.services.seed_service import get_site_setting
        from app.utils.security import get_current_student_session

        default_institution = "Gokaraju Rangaraju Institute of Engineering and Technology (GRIET)"
        default_semester = "B.Tech Academic Portal"
        try:
            student_session = get_current_student_session(touch=False)
            theme = "light"
            if student_session and student_session.settings:
                theme = student_session.settings.theme
            institution_name = get_site_setting("institution_name", default_institution)
            semester_label = get_site_setting("semester_label", default_semester)
        except SQLAlchemyError:
            db.session.rollback()
            student_session = None
            theme = "light"
            institution_name = default_institution
            semester_label = default_semester
        return {
            "app_name": app.config.get("APP_NAME", "STUDYFLOW AI"),
            "current_student": student_session,
            "current_theme": theme,
            "institution_name": institution_name,
            "semester_label": semester_label,
        }

    @app.before_request
    def ensure_database_initialized():
        if request.endpoint == "static" or app.extensions.get("studyflow_db_ready"):
            return None
        try:
            _ensure_db_ready(app)
        except Exception:
            app.logger.exception("Database initialization failed during request handling.")
            return (
                render_template(
                    "errors/error.html",
                    code=503,
                    title="Database Temporarily Unavailable",
                    message="StudyFlow AI could not connect to its database. Check DATABASE_URL and database availability, then reload.",
                ),
                503,
            )
        return None

    @app.route("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="images/favicon.svg"))

    @app.errorhandler(400)
    def bad_request(_err):
        return render_template("errors/error.html", code=400, title="Session Expired or Invalid Request", message="Your form security token expired or the request was invalid. Please go back, refresh the page, and try again."), 400

    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("errors/error.html", code=403, title="Access Denied", message="You do not have administrator permissions to access this page."), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("errors/error.html", code=404, title="Page Not Found", message="The requested academic resource or page could not be found."), 404

    @app.errorhandler(413)
    def file_too_large(_err):
        max_mb = app.config.get("MAX_UPLOAD_MB", 25)
        return render_template("errors/error.html", code=413, title="File Too Large", message=f"Uploaded PDF exceeds the {max_mb} MB limit."), 413

    @app.errorhandler(500)
    def internal_error(err):
        app.logger.exception("Unhandled internal server error: %s", err)
        db.session.rollback()
        return render_template("errors/error.html", code=500, title="Internal Server Error", message="An unexpected server error occurred. Please try again in a moment."), 500

    if IS_VERCEL and env_name != "testing":
        try:
            _ensure_db_ready(app)
        except Exception:
            app.logger.exception("Deferred database initialization after cold-start failure.")
    else:
        _ensure_db_ready(app)

    return app
