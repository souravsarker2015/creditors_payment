"""Celery tasks (only imported where Celery is installed — see core/jobs.py and core/mailer.py)."""
import smtplib

from celery import shared_task


@shared_task(name="fintrack.tick", ignore_result=True)
def tick():
    """Every minute, from Celery beat: whatever email is due (core/jobs.py)."""
    from . import jobs

    jobs.tick()


@shared_task(name="fintrack.send_email", bind=True, ignore_result=True, max_retries=3)
def send_email(self, packed):
    """Emails handed over by a page (core/mailer.py). The mail server down: tried again in 1, 2, then 3 minutes."""
    from . import mailer

    with mailer.direct():
        try:
            mailer.send_now([mailer.unpack(p) for p in packed])
        except (OSError, smtplib.SMTPException) as exc:
            raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1))
