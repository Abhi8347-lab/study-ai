import os
import secrets
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))


def _normalize_database_url(url: str | None) -> str:
    if not url:
        if IS_VERCEL:
            return "sqlite:////tmp/studyflow.db"
        os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
        db_path = os.path.join(BASE_DIR, "instance", "studyflow.db")
        return f"sqlite:///{db_path}"
    if IS_VERCEL and url.startswith("sqlite:///") and not url.startswith(("sqlite:////tmp/", "sqlite:///:memory:")):
        db_name = os.path.basename(url.removeprefix("sqlite:///")) or "studyflow.db"
        return f"sqlite:////tmp/{db_name}"
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg2://", 1)
    return url


def _resolve_secret_key() -> str:
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    if IS_VERCEL:
        return secrets.token_hex(32)
    instance_dir = os.path.join(BASE_DIR, "instance")
    os.makedirs(instance_dir, exist_ok=True)
    key_file = os.path.join(instance_dir, ".secret_key")
    if os.path.exists(key_file):
        with open(key_file, "r", encoding="utf-8") as fh:
            saved = fh.read().strip()
            if saved:
                return saved
    generated = secrets.token_hex(32)
    with open(key_file, "w", encoding="utf-8") as fh:
        fh.write(generated)
    return generated


class Config:
    """Base application configuration."""

    APP_NAME = "STUDYFLOW AI"
    SECRET_KEY = _resolve_secret_key()

    SQLALCHEMY_DATABASE_URI = _normalize_database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_pre_ping": True,
    }

    # File storage (uses /tmp on Vercel serverless if UPLOAD_FOLDER is not overridden)
    UPLOAD_FOLDER = os.environ.get(
        "UPLOAD_FOLDER",
        "/tmp/studyflow_uploads" if IS_VERCEL else os.path.join(BASE_DIR, "app", "uploads"),
    )
    STORE_PDF_IN_DB = os.environ.get(
        "STORE_PDF_IN_DB", "true" if IS_VERCEL else "false"
    ).lower() == "true"
    MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "4" if IS_VERCEL else "25"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf"}
    ALLOWED_MIME_TYPES = {"application/pdf", "application/x-pdf"}

    # Security & Sessions
    WTF_CSRF_ENABLED = os.environ.get("WTF_CSRF_ENABLED", "True").lower() == "true"
    WTF_CSRF_TIME_LIMIT = 3600 * 8
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("FLASK_ENV") == "production"
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"

    # AI & ChatGPT integration
    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "").strip()
    OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini").strip()
    CHATGPT_WEB_URL = os.environ.get("CHATGPT_WEB_URL", "https://chatgpt.com/").strip()
    CHATGPT_PROMPT_MAX_CHARS = int(os.environ.get("CHATGPT_PROMPT_MAX_CHARS", "4500"))

    # Super Admin bootstrap from env (resolved at runtime in create_app/seed)
    SUPER_ADMIN_USERNAME = os.environ.get("SUPER_ADMIN_USERNAME", "").strip()
    SUPER_ADMIN_EMAIL = os.environ.get("SUPER_ADMIN_EMAIL", "").strip()
    SUPER_ADMIN_NAME = os.environ.get("SUPER_ADMIN_NAME", "").strip()
    SUPER_ADMIN_PASSWORD = os.environ.get("SUPER_ADMIN_PASSWORD", "").strip()

    # Student activity threshold (seconds)
    ACTIVE_STUDENT_WINDOW_SECONDS = 180


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True


class TestingConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SERVER_NAME = "localhost"


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
