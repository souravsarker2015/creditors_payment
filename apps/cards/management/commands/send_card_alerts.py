from datetime import date

from django.core.management.base import BaseCommand

from apps.cards import email


class Command(BaseCommand):
    help = ("Email credit card warnings (bill due soon or missed, over the limit, merchant money needed…) to everyone "
            "who has them on and hasn't opened the app yet today. Optional — the first page opened each day sends them "
            "too. Safe to run again: a warning is never emailed twice, and a day with nothing new sends nothing. Early in a "
            "month the summary of the month just ended goes out too, once; repeating purchases due are entered first. "
            "Dollar bills paid in taka: a reminder to call the bank at each step before the pay-by date (7, 3, 1 day; then "
            "6 h, 3 h, 1 h, 30 min, 15 min) — run it every few minutes (cron / Celery beat) and they go out on time.")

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
        from django.contrib.auth import get_user_model

        from apps.cards import usdfix

        moves = 0
        for user in (get_user_model().objects.filter(is_active=True, profile__card_alerts=True, cards__isnull=False)
                     .exclude(email="").distinct()):
            moves += usdfix.send(user) == "sent"                 # dollar bills paid in taka: call the bank
        self.stdout.write(self.style.SUCCESS(
            f"sent {counts['sent']}, nothing new {counts['nothing']}, month summaries {summaries}, dollar reminders {moves}") + (f", {counts['failed']} failed" if counts["failed"] else ""))
