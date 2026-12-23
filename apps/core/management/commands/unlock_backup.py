"""Open an emailed backup that was locked with the backup password (core/backup_lock.py).

    python manage.py unlock_backup weekly-backup-2027-01-03.zip.locked
    python manage.py unlock_backup file.zip.locked --out restored.zip

Asks for the password (it isn't shown, and it never goes on the command line). Works on any computer with the app —
no server, database or SECRET_KEY needed — so a lost server's emailed backups can always be opened.
"""
import getpass
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.core import backup_lock


class Command(BaseCommand):
    help = "Open a locked backup (.zip.locked) into a plain .zip, asking for the password."

    def add_arguments(self, parser):
        parser.add_argument("file", help="the .locked file from the email")
        parser.add_argument("--out", help="where to write the .zip (default: the same name without .locked)")

    def handle(self, *args, **opts):
        src = Path(opts["file"])
        if not src.is_file():
            raise CommandError(f"No file at {src}")
        if not backup_lock.is_locked_file(src):
            raise CommandError("That file isn't locked — it's a plain backup already.")
        out = Path(opts["out"]) if opts.get("out") else src.with_name(src.name.removesuffix(backup_lock.SUFFIX) or src.name + ".zip")
        if out.resolve() == src.resolve():
            out = src.with_name(src.name + ".zip")
        if out.exists():
            raise CommandError(f"{out} is there already — pick another name with --out.")
        secret = getpass.getpass("Backup password: ")
        try:
            backup_lock.unlock_file(src, out, secret)
        except backup_lock.WrongPassword:
            raise CommandError("That password doesn't open it (or the file is damaged).") from None
        self.stdout.write(self.style.SUCCESS(f"Opened: {out}"))
        self.stdout.write("Restore it from Backup & restore, or: python manage.py backup_restore " + str(out))
