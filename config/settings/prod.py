"""
Django production settings for creditors_payment project.

Extends base settings with production-hardened defaults.
Expects environment variables for secrets and database config.
"""

import os

from .base import *  # noqa: F401,F403
from .logs import LOGGING  # noqa: F401

# ──────────────────────────────────────────────
# Core
# ──────────────────────────────────────────────
DEBUG = False
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",")

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]  # must be set in production

# ──────────────────────────────────────────────
# Database — PostgreSQL
# ──────────────────────────────────────────────
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("DB_NAME", "creditors_payment"),
        "USER": os.environ.get("DB_USER", "postgres"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }
}

# ──────────────────────────────────────────────
# Cache — one for every web process and the Celery worker: Redis when REDIS_CACHE_URL is set
# (e.g. redis://127.0.0.1:6379/1), else files in .cache/ (like the live site).
# ──────────────────────────────────────────────
_REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", "")
CACHES = {"default": (
    {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": _REDIS_CACHE_URL}
    if _REDIS_CACHE_URL else
    {"BACKEND": "django.core.cache.backends.filebased.FileBasedCache", "LOCATION": BASE_DIR / ".cache"}  # noqa: F405
)}

# ──────────────────────────────────────────────
# Security
# ──────────────────────────────────────────────
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
X_FRAME_OPTIONS = "DENY"
SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SECURE_SSL_REDIRECT", "True") == "True"
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

# ──────────────────────────────────────────────
# Static files — collectstatic target
# ──────────────────────────────────────────────
STATIC_ROOT = BASE_DIR / "staticfiles"  # noqa: F405
