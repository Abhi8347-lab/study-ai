import os
from flask import Flask, redirect, render_template, url_for
from werkzeug.middleware.proxy_fix import ProxyFix
from config import config_by_name
from app.extensions import csrf, db, login_manager, migrate
from app.models import Admin


def create_app(config_name: str | None = None) -> Flask:
    env_name = config_name or os.environ.get("FLASK_ENV", "development")
    cfg = config_by_name.get(env_name, config_by_name["default"])

    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config.from_object(cfg)
    if env_name == "production" or os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"):
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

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

        student_session = get_current_student_session(touch=False)
        theme = "light"
        if student_session and student_session.settings:
            theme = student_session.settings.theme
        return {
            "app_name": app.config.get("APP_NAME", "STUDYFLOW AI"),
            "current_student": student_session,
            "current_theme": theme,
            "institution_name": get_site_setting(
                "institution_name",
                "Gokaraju Rangaraju Institute of Engineering and Technology (GRIET)",
            ),
            "semester_label": get_site_setting("semester_label", "B.Tech Academic Portal"),
        }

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

    with app.app_context():
        db.create_all()
        from app.services.seed_service import seed_initial_data

        seed_initial_data()

    return app
