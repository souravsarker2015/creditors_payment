from datetime import date

from django.core.management.base import BaseCommand

from apps.cards import email


class Command(BaseCommand):
    help = ("Email credit card warnings (bill due soon or missed, over the limit, merchant money needed…) to everyone "
            "who has them on and hasn't opened the app yet today. Optional — the first page opened each day sends them "
            "too. Safe to run again: a warning is never emailed twice, and a day with nothing new sends nothing. Early in a "
            "month the summary of the month just ended goes out too, once; repeating purchases due are entered first.")

    def add_arguments(self, parser):
        parser.add_argument("--date", help="The day to check (YYYY-MM-DD). Default: today.")

    def handle(self, *args, **opts):
        today = date.fromisoformat(opts["date"]) if opts.get("date") else None
        counts = {"sent": 0, "nothing": 0, "failed": 0}
        from apps.cards.repeats import make_due
        from django.utils import timezone

        summaries = 0
        for user in email.pending(today):
            make_due(user, today or timezone.localdate())       # repeating purchases due: entered first
            if user.profile.card_alerts:
                counts[email.send(user, today)] += 1
            summaries += email.send_summary(user, today) == "sent"
        self.stdout.write(self.style.SUCCESS(
            f"sent {counts['sent']}, nothing new {counts['nothing']}, month summaries {summaries}") + (f", {counts['failed']} failed" if counts["failed"] else ""))
