"""Installments that were missed are counted once in "Upcoming money", and what was let go doesn't look like money that moved."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor
from apps.debtors.models import Debtor
from apps.goals.services import add_months
from apps.overview.upcoming import forecast
from apps.plans.models import InstallmentPlan


class MissedInstallments(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("mis", password="x")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.c = Creditor.objects.create(user=self.user, name="Bank")
        self.c.transactions.create(transaction_type="BORROW", amount=24000, date=self.today - timedelta(days=200))
        InstallmentPlan.objects.create(user=self.user, creditor=self.c, amount=2000, start_date=add_months(self.today, -3) + timedelta(days=1))

    def due(self, days):
        return [-i.amount for i in forecast(self.user, self.today, days).items]

    def test_late_ones_are_one_line_and_only_once(self):
        self.assertEqual(self.due(0), [6000])                 # three were missed
        self.assertEqual(sum(self.due(45)), 6000 + 2000 * len([1 for k in range(3) if add_months(self.today, k) + timedelta(days=1) <= self.today + timedelta(days=45)]))

    def test_with_a_part_paid(self):
        self.c.transactions.create(transaction_type="REPAY", amount=2500, date=self.today)
        self.assertEqual(self.due(0), [3500])

    def test_a_day_was_given_for_all_that_is_late(self):
        self.c.contacts.create(what="promised", day=self.today + timedelta(days=5), amount=6000)
        self.assertEqual(self.due(5), [6000, 2000])           # those, and the one that comes in between

    def test_let_go_in_recently_written_down(self):
        self.c.transactions.create(transaction_type="REPAY", let_go=True, amount=500, date=self.today)
        d = Debtor.objects.create(user=self.user, name="Rafi")
        d.transactions.create(transaction_type="LEND", amount=900, date=self.today - timedelta(days=300))
        d.transactions.create(transaction_type="RECEIVE", let_go=True, amount=400, date=self.today)
        rows = [(r["title"], r["kind"], r["tone"]) for r in self.client.get(reverse("home")).context["recent"]]
        self.assertIn(("Bank", "They let you off", "muted"), rows)
        self.assertIn(("Rafi", "You let it go", "muted"), rows)
