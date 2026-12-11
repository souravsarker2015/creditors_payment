from datetime import date

from django.core.management.base import BaseCommand

from apps.cards import email


class Command(BaseCommand):
    help = ("Email credit card warnings (bill due soon or missed, over the limit, merchant money needed…) to everyone "
            "who has them on and hasn't opened the app yet today. Optional — the first page opened each day sends them "
            "too. Safe to run again: a warning is never emailed twice, and a day with nothing new sends nothing.")

    def add_arguments(self, parser):
        parser.add_argument("--date", help="The day to check (YYYY-MM-DD). Default: today.")

    def handle(self, *args, **opts):
        today = date.fromisoformat(opts["date"]) if opts.get("date") else None
        counts = {"sent": 0, "nothing": 0, "failed": 0}
        for user in email.pending(today):
            counts[email.send(user, today)] += 1
        self.stdout.write(self.style.SUCCESS(
            f"sent {counts['sent']}, nothing new {counts['nothing']}") + (f", {counts['failed']} failed" if counts["failed"] else ""))
