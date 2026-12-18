"""python manage.py email_backup [--if-due] — email a backup of the whole system to the admins
(Account → Email & background jobs → Weekly backup by email).

With background jobs on, the worker sends it at the chosen day and hour by itself. A server without the worker
(PythonAnywhere) can run it from a scheduled task instead — every hour, or every day after the chosen hour:
    python manage.py email_backup --if-due
Without --if-due it sends one now."""
from django.core.management.base import BaseCommand, CommandError

from apps.core import backup_mail


class Command(BaseCommand):
    help = "Email a whole-system backup to the admins (and the extra addresses set in the app)."

    def add_arguments(self, parser):
        parser.add_argument("--if-due", action="store_true",
                            help="Only on the day and from the hour chosen in the app, once that day.")

    def handle(self, *args, if_due=False, **options):
        from apps.accounts.models import ServerSettings

        s = ServerSettings.current()
        if if_due:
            if not s.backup_on:
                self.stdout.write("The weekly backup email is off (Account → Email & background jobs).")
                return
            if not s.backup_due():
                self.stdout.write("Not due now.")
                return
        try:
            r = backup_mail.send()
        except backup_mail.NoOneToSend:
            raise CommandError("No one to send it to: give an admin an email address, or add one under “Also send to”.")
        how = "attached" if r.attached else "too big to attach — the email links to the server copy"
        self.stdout.write(self.style.SUCCESS(
            f"Backup emailed to {', '.join(r.to)}: {r.records} records, {r.files} files, {backup_mail.size_text(r.size)} ({how})."))
        self.stdout.write(f"Kept on the server as {r.path}")
