import os
import sys

# Ensure project root is importable on Vercel
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app  # noqa: E402

# Vercel Python runtime (WSGI) looks for `app`
__all__ = ["app"]
