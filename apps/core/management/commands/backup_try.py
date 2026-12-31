"""python manage.py backup_try: restore the newest backup in an empty test place and compare everything (apps/core/backup_trial.py).
--if-due: only on the day and from the hour chosen on the admin page (for a scheduled task where there's no worker)."""
import json

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.core import backup_trial as trial


class Command(BaseCommand):
    help = "Try the newest backup: would it bring everything back?"

    def add_arguments(self, parser):
        parser.add_argument("--if-due", action="store_true")
        parser.add_argument("--inside", nargs=2, metavar=("FILE", "ANSWER"), help="Used by the trial itself.")

    def handle(self, *args, if_due=False, inside=None, **options):
        if inside:
            answer = trial.inside(inside[0])
            with open(inside[1], "w", encoding="utf-8") as f:
                json.dump(answer, f)
            return
        from apps.accounts.models import ServerSettings

        if if_due and not trial.due(ServerSettings.load(), timezone.localtime()):
            return
        r = trial.run()
        if r is None:
            self.stdout.write("One is running already.")
        elif r["ok"]:
            trial.tell(r)
            self.stdout.write(self.style.SUCCESS(f"Good: {r['records']} records and {r['photos']} photos came back the same, in {r['seconds']} s ({r['name'] or 'made now'})."))
        else:
            self.stdout.write(self.style.ERROR(trial.why(r)))
