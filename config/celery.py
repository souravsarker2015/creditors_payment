"""Celery for FinTrack: beat ticks every minute, the worker sends whatever email is due (apps/core/jobs.py).

Nothing here runs unless the server starts a worker and beat (deploy/systemd/), and nothing is sent by them
until an admin turns background jobs on (Account → Email & background jobs).

    celery -A config worker --concurrency=1 --max-tasks-per-child=100 --without-gossip --without-mingle -l info
    celery -A config beat -l info -s .cache/celerybeat-schedule
"""
import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.dev")

app = Celery("fintrack")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
app.conf.beat_schedule = {
    "fintrack-tick": {"task": "fintrack.tick", "schedule": crontab(), "options": {"expires": 50}},   # every minute
}
