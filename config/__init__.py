# Celery's app, so `shared_task` finds it (config/celery.py). A server without Celery runs without it.
try:
    from .celery import app as celery_app
except ImportError:
    celery_app = None

__all__ = ("celery_app",)
