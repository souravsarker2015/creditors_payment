"""The empty test place a backup is tried in (apps/core/backup_trial.py): its own database file, photos folder and memory, all inside
FINTRACK_TRIAL_DIR, which is deleted afterwards. Nothing here points at the real database, cache, mail server or worker."""
import os
from pathlib import Path

from .base import *  # noqa: F401,F403

HERE = Path(os.environ["FINTRACK_TRIAL_DIR"])
TRIAL_PLACE = True
DEBUG = False
SECRET_KEY = "only-for-the-test-place"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": HERE / "trial.sqlite3"}}
MEDIA_ROOT = HERE / "media"
BACKUP_DIR = HERE / "backups"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
EMAIL_BACKEND = "django.core.mail.backends.dummy.EmailBackend"
CELERY_BROKER_URL = ""
PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
