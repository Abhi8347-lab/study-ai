import os
import secrets
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


IS_VERCEL = bool(os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"))
IS_RENDER = bool(
    os.environ.get("RENDER")
    or os.environ.get("RENDER_SERVICE_ID")
    or os.environ.get("RENDER_EXTERNAL_URL")
)
IS_HOSTED_PROD = IS_VERCEL or IS_RENDER

_PLACEHOLDER_SECRET_KEYS = {
    "change-this-to-a-long-random-secret-key",
    "your-secret-key",
    "dev",
    "secret",
}


def _normalize_database_url(url: str | None) -> str:
    cleaned = (url or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ("'", '"'):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        if IS_VERCEL:
            return "sqlite:////tmp/studyflow.db"
        try:
            os.makedirs(os.path.join(BASE_DIR, "instance"), exist_ok=True)
            db_path = os.path.join(BASE_DIR, "instance", "studyflow.db")
            return f"sqlite:///{db_path}"
        except OSError:
            return "sqlite:////tmp/studyflow.db"
    if IS_VERCEL and cleaned.startswith("sqlite:///") and not cleaned.startswith(("sqlite:////tmp/", "sqlite:///:memory:")):
        db_name = os.path.basename(cleaned.removeprefix("sqlite:///")) or "studyflow.db"
        return f"sqlite:////tmp/{db_name}"
    if cleaned.startswith("postgres://"):
        return cleaned.replace("postgres://", "postgresql+psycopg2://", 1)
    return cleaned


def _resolve_upload_folder() -> str:
    env_folder = (os.environ.get("UPLOAD_FOLDER") or "").strip()
    if IS_VERCEL:
        if env_folder.startswith("/tmp/"):
            return env_folder
        return "/tmp/studyflow_uploads"
    return env_folder or os.path.join(BASE_DIR, "app", "uploads")


def _resolve_secret_key() -> tuple[str, bool]:
    env_key = (os.environ.get("SECRET_KEY") or "").strip()
    if env_key and env_key.lower() not in _PLACEHOLDER_SECRET_KEYS:
        return env_key, True

    # Persist a local fallback key atomically so concurrent workers share one key
    # instead of racing and invalidating each other's session/CSRF cookies.
    candidate_dirs = (
        ["/tmp"]
        if IS_VERCEL
        else [os.path.join(BASE_DIR, "instance"), "/tmp"]
    )
    for directory in candidate_dirs:
        try:
            os.makedirs(directory, exist_ok=True)
            key_file = os.path.join(directory, ".secret_key")
            if os.path.exists(key_file):
                with open(key_file, "r", encoding="utf-8") as fh:
                    saved = fh.read().strip()
                    if saved:
                        return saved, False

            generated = secrets.token_hex(32)
            try:
                fd = os.open(key_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(generated)
                return generated, False
            except FileExistsError:
                with open(key_file, "r", encoding="utf-8") as fh:
                    saved = fh.read().strip()
                    if saved:
                        return saved, False
        except OSError:
            continue

    return secrets.token_hex(32), False


_RESOLVED_SECRET_KEY, _SECRET_KEY_FROM_ENV = _resolve_secret_key()


def _build_engine_options(db_uri: str) -> dict:
    options: dict = {"pool_pre_ping": True}
    if db_uri.startswith("postgresql"):
        options["connect_args"] = {"connect_timeout": 10}
    return options


def _is_production_env() -> bool:
    return IS_HOSTED_PROD or (os.environ.get("FLASK_ENV") or "").strip().lower() == "production"


class Config:
    """Base application configuration."""

    APP_NAME = "STUDYFLOW AI"
    SECRET_KEY = _RESOLVED_SECRET_KEY

    SQLALCHEMY_DATABASE_URI = _normalize_database_url(os.environ.get("DATABASE_URL"))
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = _build_engine_options(SQLALCHEMY_DATABASE_URI)

    # File storage (uses /tmp on Vercel serverless)
    UPLOAD_FOLDER = _resolve_upload_folder()
    STORE_PDF_IN_DB = os.environ.get(
        "STORE_PDF_IN_DB", "true" if IS_VERCEL else "false"
    ).lower() == "true"
    MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "4" if IS_VERCEL else "25"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024
    ALLOWED_EXTENSIONS = {"pdf"}
    ALLOWED_MIME_TYPES = {"application/pdf", "application/x-pdf"}

    # Security & Sessions
    WTF_CSRF_ENABLED = os.environ.get("WTF_CSRF_ENABLED", "True").lower() == "true"
    WTF_CSRF_TIME_LIMIT = int(os.environ.get("WTF_CSRF_TIME_LIMIT", str(3600 * 12)))
    # Do not reject valid HTTPS POSTs when browsers/privacy shields strip Referer
    WTF_CSRF_SSL_STRICT = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _is_production_env()
    SESSION_REFRESH_EACH_REQUEST = True
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = _is_production_env()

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
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False


class ProductionConfig(Config):
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True
    PREFERRED_URL_SCHEME = "https"


class TestingConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SERVER_NAME = "localhost"
    SESSION_COOKIE_SECURE = False
    REMEMBER_COOKIE_SECURE = False


config_by_name = {
    "development": DevelopmentConfig,
    "production": ProductionConfig,
    "testing": TestingConfig,
    "default": DevelopmentConfig,
}
