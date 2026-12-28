"""Reward points that expire (Card.points_expire_months), a new card filled in from another card of the same bank, and the
reminder to check a bill against the bank's statement."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from .. import alerts
from .. import services as sv
from ..models import BillCheck, Card, CardBank, CardEntry, EntryKind, PointsMove

PW = "Str0ng-pass-123"


def months_back(d, n):
    m = d.month - 1 - n
    return date(d.year + m // 12, m % 12 + 1, 1)


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Amex", statement_day=5, due_day=25, limit=D("500000"),
                                        points_per=D("1"), points_expire_months=12, opening_date=self.today - timedelta(days=800))

    def add(self, kind, amount, day, **kw):
        return CardEntry.objects.create(card=self.card, kind=kind, amount=D(amount), date=day, **kw)

    def points(self, today=None):
        return sv.points_state(Card.objects.get(pk=self.card.pk), today or self.today)


class ExpiryTests(Base):
    def test_the_last_day_is_the_end_of_the_month_n_months_on(self):
        self.card.points_expire_months = 36
        self.assertEqual(sv.points_expiry(self.card, date(2024, 1, 15)), date(2026, 12, 31))
        self.card.points_expire_months = 12
        self.assertEqual(sv.points_expiry(self.card, date(2024, 11, 30)), date(2025, 10, 31))
        self.card.points_expire_months = None
        self.assertIsNone(sv.points_expiry(self.card, date(2024, 1, 15)))

    def test_old_points_go_and_the_oldest_are_used_first(self):
        old = months_back(self.today, 14)
        self.add(EntryKind.SPEND, "10000", old)                          # 100 points, gone after 12 months
        PointsMove.objects.create(card=self.card, kind=PointsMove.USE, points=30, date=old + timedelta(days=10))
        self.add(EntryKind.SPEND, "5000", self.today - timedelta(days=3))    # 50 points, fresh
        ps = self.points()
        self.assertEqual((ps.expired, ps.balance, ps.used), (70, 50, 30))
        self.assertIsNone(ps.soon)

    def test_without_expiry_nothing_goes(self):
        self.card.points_expire_months = None
        self.card.save()
        self.add(EntryKind.SPEND, "10000", months_back(self.today, 30))
        ps = self.points()
        self.assertEqual((ps.expired, ps.balance), (0, 100))
        self.assertIsNone(ps.next_expiry)

    def test_a_refund_takes_from_the_oldest_and_a_shortfall_is_made_up(self):
        self.card.points_expire_months = None
        self.card.save()
        self.add(EntryKind.REFUND, "3000", self.today - timedelta(days=9))     # −30 before any were earned
        self.add(EntryKind.SPEND, "10000", self.today - timedelta(days=5))     # +100
        self.assertEqual(self.points().balance, 70)

    def test_below_zero_says_how_to_fix_it(self):
        PointsMove.objects.create(card=self.card, kind=PointsMove.USE, points=40, date=self.today)
        self.assertEqual(self.points().balance, -40)
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "Tap “Match the bank”")

    def test_points_about_to_go_are_shown_and_warned_about(self):
        e = months_back(self.today, 11)                                  # last day: the end of this month
        self.add(EntryKind.SPEND, "25000", e)                            # 250 points
        self.card.points_value = D("0.25")
        self.card.save()
        soon = self.points().soon
        self.assertEqual((soon["points"], soon["worth"]), (250, D("62.50")))
        self.assertLessEqual(soon["days"], 31)
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "250 points go after")
        self.assertContains(r, "?points=250")
        a = [x for x in alerts.build(self.me, self.today) if x.key.startswith("points:")]
        self.assertEqual(len(a), 1)
        self.assertIn("250 reward points go", a[0].title)
        self.assertIn("worth about ৳62.50", a[0].text)
        self.assertTrue(a[0].action_url.endswith("?points=250"))
        self.assertTrue(a[0].key.endswith(":7" if soon["days"] <= 7 else ":30"))
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "250 go after")

    def test_far_off_expiry_is_quiet(self):
        self.add(EntryKind.SPEND, "25000", self.today - timedelta(days=2))
        self.assertIsNone(self.points().soon)
        self.assertFalse([x for x in alerts.build(self.me, self.today) if x.key.startswith("points:")])

    def test_use_page_offers_the_points_going_first(self):
        Card.objects.filter(pk=self.card.pk).update(points_value=D("0.4"))
        self.add(EntryKind.SPEND, "25000", months_back(self.today, 11))
        self.add(EntryKind.SPEND, "10000", self.today)
        r = self.client.get(reverse("card_points", args=[self.card.pk, "use"]) + "?points=250")
        self.assertEqual(r.context["form"]["points"].value(), 250)
        self.assertContains(r, "Going on")
        self.assertContains(r, "The oldest points are used first")
        self.assertContains(r, 'placeholder="e.g. 100"')             # 250 points × ৳0.40 — not the taka for one point
        r = self.client.get(reverse("card_points", args=[self.card.pk, "use"]) + "?points=99999")
        self.assertEqual(r.context["form"]["points"].value(), 350)       # never more than there are

    def test_the_card_form_has_the_expiry(self):
        r = self.client.get(reverse("card_edit", args=[self.card.pk]))
        self.assertContains(r, 'name="points_expire_months"')
        self.assertContains(r, "last 12 months", count=0)
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "last 12 months")

    def test_bangla(self):
        self.add(EntryKind.SPEND, "25000", months_back(self.today, 11))
        with override("bn"):
            a = [x for x in alerts.build(self.me, self.today) if x.key.startswith("points:")][0]
            self.assertIn("রিওয়ার্ড পয়েন্ট", a.title)
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(reverse("card_detail", args=[self.card.pk]), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "পয়েন্ট চলে যাবে")


class SameBankTests(Base):
    def setUp(self):
        super().setUp()
        self.ebl = CardBank.objects.create(user=self.me, name="EBL")
        self.visa = Card.objects.create(user=self.me, name="EBL Visa", bank=self.ebl, statement_day=10, due_day=1, limit=D("200000"),
                                        interest_rate=D("25.00"), late_fee=D("1000"), usd_rate=D("120.00"), usd_convert=True,
                                        usd_fee_rate=D("2"), points_per=D("1.50"), points_value=D("0.2500"), points_on_qr=False)

    def test_a_new_card_can_copy_the_banks_rules(self):
        r = self.client.get(reverse("card_create"))
        same = r.context["same_bank"]
        self.assertEqual(same, {str(self.ebl.pk): {"name": "EBL Visa", "fields": {
            "interest_rate": "25", "min_due_rate": "5", "min_due_floor": "500", "late_fee": "1000", "transfer_fee_rate": "0", "usd_convert": True, "usd_rate": "120", "usd_fee_rate": "2",
            "points_per": "1.5", "points_value": "0.25", "points_on_qr": False}}})
        self.assertContains(r, "Same bank as your %(card)s")
        self.assertContains(r, "Fill them in")

    def test_without_a_dollar_part_or_points_their_switches_stay_out(self):
        Card.objects.filter(pk=self.visa.pk).update(usd_rate=None, points_per=None, points_value=None)
        fields = self.client.get(reverse("card_create")).context["same_bank"][str(self.ebl.pk)]["fields"]
        self.assertNotIn("usd_convert", fields)
        self.assertNotIn("points_on_qr", fields)

    def test_the_newest_card_in_use_is_the_one_copied(self):
        Card.objects.create(user=self.me, name="EBL Old", bank=self.ebl, statement_day=1, due_day=20, interest_rate=D("27"), is_active=False)
        self.assertEqual(self.client.get(reverse("card_create")).context["same_bank"][str(self.ebl.pk)]["name"], "EBL Visa")

    def test_not_offered_when_editing(self):
        r = self.client.get(reverse("card_edit", args=[self.visa.pk]))
        self.assertEqual(r.context["same_bank"], {})
        self.assertNotContains(r, "Fill them in")

    def test_bangla(self):
        with override("bn"):
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(reverse("card_create"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "একই ব্যাংক")


class StatementReminderTests(Base):
    def setUp(self):
        super().setUp()
        self.add(EntryKind.SPEND, "4000", self.today - timedelta(days=70))
        self.add(EntryKind.SPEND, "3000", self.today - timedelta(days=40))
        self.bill = sv.card_state(self.card, self.today).bills[-1]

    def reminders(self, on):
        return [a for a in alerts.build(self.me, on) if a.key.startswith("stmt:")]

    def test_reminded_a_few_days_after_the_bill(self):
        self.assertFalse(self.reminders(self.bill.date + timedelta(days=1)))        # the statement may not be here yet
        a = self.reminders(self.bill.date + timedelta(days=3))
        self.assertEqual(len(a), 1)
        self.assertEqual(a[0].key, f"stmt:{self.card.pk}:{self.bill.date.isoformat()}")
        self.assertIn("against the bank's statement", a[0].title)
        self.assertEqual(a[0].action_url, reverse("card_bill_check", args=[self.card.pk, self.bill.date.isoformat()]))
        self.assertTrue(a[0].email)
        self.assertFalse(self.reminders(self.bill.date + timedelta(days=21)))       # too long ago

    def test_not_once_checked(self):
        BillCheck.objects.create(card=self.card, bill_date=self.bill.date, total=self.bill.closing)
        self.assertFalse(self.reminders(self.bill.date + timedelta(days=4)))

    def test_not_for_a_card_not_in_use(self):
        Card.objects.filter(pk=self.card.pk).update(is_active=False)
        self.assertFalse(self.reminders(self.bill.date + timedelta(days=4)))

    def test_bangla(self):
        with override("bn"):
            a = self.reminders(self.bill.date + timedelta(days=4))[0]
        self.assertIn("স্টেটমেন্ট", a.title)
