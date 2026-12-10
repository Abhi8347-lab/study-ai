import os
from app import create_app

_default_env = (
    "production"
    if (
        os.environ.get("RENDER")
        or os.environ.get("RENDER_SERVICE_ID")
        or os.environ.get("RENDER_EXTERNAL_URL")
        or os.environ.get("VERCEL")
        or os.environ.get("VERCEL_ENV")
    )
    else "development"
)
app = create_app((os.environ.get("FLASK_ENV") or _default_env).strip())

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=app.config.get("DEBUG", True))
