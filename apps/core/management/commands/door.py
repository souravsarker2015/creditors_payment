"""python manage.py door: hand the admin's choice for the server's door (SSH) to the server again (apps/core/door.py).
Run by deploy/door.sh, and by deploy/update.sh in case the settings came back from a backup meanwhile."""
from django.core.management.base import BaseCommand

from apps.accounts.models import ServerSettings
from apps.core import door


class Command(BaseCommand):
    help = "Write how strict the server's door (SSH) should be, for the server to pick up."

    def handle(self, *args, **options):
        s = ServerSettings.load()
        self.stdout.write(f"Door: {s.door_tries} tries, {s.door_minutes} minutes." if door.ask(s) else "The door isn't set up here (bash deploy/door.sh).")
