"""Days the banks are closed (cards/bankdays.py), and a pay-by date on one of them (Bangladesh Bank's circular 9 of 2026, 10f)."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from unittest import mock

from apps.accounts.models import ServerSettings

from .. import alerts as al
from .. import bankdays as bd
from .. import services as sv
from ..models import Card, CardEntry, EntryKind


class ListTests(TestCase):
    def test_read_and_tidy(self):
        text = "2027-05-15 to 2027-05-20 Eid-ul-Azha\n\n২০২৭-০১-২৪ Shab-e-Barat\n2027-6-16: Ashura"
        self.assertEqual(bd.read(text)[0], (date(2027, 1, 24), date(2027, 1, 24), "Shab-e-Barat"))
        self.assertEqual(bd.tidy(text), "2027-01-24 Shab-e-Barat\n2027-05-15 to 2027-05-20 Eid-ul-Azha\n2027-06-16 Ashura")
        self.assertEqual(bd.tidy(bd.tidy(text)), bd.tidy(text))
        for bad in ("Eid", "2027-13-01 x", "2027-05-20 to 2027-05-15 Eid", "2027-01-01 to 2027-03-01 long"):
            with self.assertRaises(ValidationError):
                bd.read(bad)

    def test_working_days(self):
        d = bd.Days()
        self.assertEqual(d.last_day(date(2027, 3, 5)), date(2027, 3, 14))       # Fri, Sat, Shab-e-Qadr, Eid (8–12), Sat → Sunday
        self.assertEqual(d.last_day(date(2027, 3, 4)), date(2027, 3, 4))
        self.assertEqual(d.last_day(date(2026, 12, 25)), date(2026, 12, 27))
        self.assertEqual(d.add(date(2026, 12, 24), 3), date(2026, 12, 29))      # Fri, Sat off: Sun, Mon, Tue
        self.assertEqual(d.left(date(2026, 12, 24), date(2026, 12, 29)), 3)
        ServerSettings.objects.update_or_create(pk=1, defaults={"bank_holidays": "nonsense"})      # from an old backup: no list, no crash
        self.assertEqual(bd.Days().last_day(date(2027, 3, 7)), date(2027, 3, 7))


class BillTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rahim", password="pw-12345-x")
        self.client.force_login(self.user)
        self.card = Card.objects.create(user=self.user, name="EBL Visa", limit=200000, statement_day=5, due_day=25, opening_date=date(2026, 9, 1))
        CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=Decimal(10000), date=date(2026, 11, 20))      # due 25 Dec 2026, a Friday

    def bill(self, today):
        return sv.card_state(self.card, today).bill

    def keys(self, today):
        return {a.key.split(":")[-1]: a for a in al.build(self.user, today) if a.key.startswith("bill:")}

    def test_unpaid_on_the_day_after(self):
        b = self.bill(date(2026, 12, 26))
        self.assertEqual((b.status, b.last_day), (sv.MISSED, date(2026, 12, 27)))      # still said loudly, but there's time
        self.assertIn("still on time", self.keys(date(2026, 12, 26))["grace"].title)
        self.assertIn("today", self.keys(date(2026, 12, 27))["grace"].title)
        self.assertIn("missed", self.keys(date(2026, 12, 28)))
        self.assertIn("Sun, 27 Dec", self.keys(date(2026, 12, 24))["1"].text)

    def test_paid_on_the_next_working_day(self):
        pay = CardEntry.objects.create(card=self.card, kind=EntryKind.PAY, amount=Decimal(10000), date=date(2026, 12, 27))
        b = self.bill(date(2026, 12, 30))
        self.assertEqual((b.status, b.until), (sv.PAID, date(2026, 12, 27)))
        pay.date = date(2026, 12, 28)
        pay.save()
        b = self.bill(date(2026, 12, 30))
        self.assertEqual((b.status, b.until), (sv.LATE, None))

    def test_dashboard_says_it(self):
        for day, text in ((date(2026, 12, 22), "still counts as on time"), (date(2026, 12, 26), "a day banks are closed")):
            with mock.patch("apps.cards.views._today", return_value=day):
                self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), text)
