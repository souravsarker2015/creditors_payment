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


@shared_task(name="fintrack.backup_trial", ignore_result=True, soft_time_limit=16 * 60, time_limit=17 * 60)      # it stops itself after 15 minutes
def try_backup():
    """The weekly trial, or "Try it now" on the Backup & restore page (core/backup_trial.py)."""
    from . import backup_trial

    backup_trial.run_due()


@shared_task(name="fintrack.drive_copy", ignore_result=True)
def drive_copy():
    """"Copy one now" to Google Drive on the admin page (core/drive.py)."""
    from . import backup_mail

    backup_mail.drive_now()


@shared_task(name="fintrack.push_test", ignore_result=True)
def push_test(user_id):
    """"Send a test" on the Notifications page (apps/notifications/push.py)."""
    from apps.notifications import push

    push.try_it(user_id)


@shared_task(name="fintrack.plan_ready", ignore_result=True)
def plan_ready(user_id):
    """A card record changed: the pay plan worked out again before it's opened (cards/ready.py)."""
    from django.contrib.auth import get_user_model

    from apps.cards import ready

    if (user := get_user_model().objects.filter(pk=user_id, is_active=True).first()):
        ready.warm(user)


@shared_task(name="fintrack.email_backup", ignore_result=True)
def email_backup(often=False):
    """"Email me a backup now" / "Send one now" on the admin page, with background jobs on (core/backup_mail.py)."""
    import logging

    from . import backup_mail

    try:
        backup_mail.send_often_now() if often else backup_mail.send()
    except backup_mail.NoOneToSend:
        logging.getLogger(__name__).warning("backup by email: no one to send it to")
