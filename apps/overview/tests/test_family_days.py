"""The day a family member with an add-on card says they'll pay you back (core/promises.py "family")."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cards import alerts
from apps.cards import watch as wt
from apps.cards.models import AddonCard, AddonSettle, BillCovers, Card, CardEntry, EntryKind
from apps.core.contact import What
from apps.core.promises import open_for
from apps.overview.upcoming import forecast


class FamilyDayTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("me", password="pw-me-1", email="me@example.com")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.last = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        self.card = Card.objects.create(user=self.user, name="EBL Visa", statement_day=5, due_day=25, limit=D(100000), opening_date=self.last - timedelta(days=100), bill_covers=BillCovers.DAY_BEFORE)
        self.rina = AddonCard.objects.create(card=self.card, name="Rina", phone="01711000000")
        CardEntry.objects.create(card=self.card, kind=EntryKind.SPEND, amount=D(2500), date=self.last, holder=self.rina)
        self.page = reverse("card_addon_statement", args=[self.rina.pk]) + f"?month={self.last:%Y-%m}"

    def day(self, n):
        return self.today + timedelta(days=n)

    def promise(self, n, amount=""):
        return self.client.post(reverse("people_promise", args=["family", self.rina.pk]), {"day": self.day(n).isoformat(), "amount": amount, "next": self.page}, follow=True)

    def said(self):
        return open_for(self.user, "family", self.today).get(self.rina.pk)

    def move(self, n):
        self.rina.contacts.filter(what=What.PROMISED).update(day=self.day(n), date=self.day(n - 5), created_at=timezone.now() - timedelta(days=5 - n))

    def test_from_the_statement(self):
        self.assertContains(self.client.get(self.page), "data-promise=")
        r = self.promise(4)
        self.assertContains(r, "Noted: Rina pays ৳2,500 on")
        self.assertContains(r, "They said they'll pay ৳2,500 on")
        self.assertEqual((self.said().day, self.said().left), (self.day(4), D(2500)))

    def test_paid_back_it_is_over(self):
        self.promise(4)
        AddonSettle.objects.create(addon=self.rina, month=self.last, amount=D(1000), date=self.today)
        self.assertEqual(self.said().left, D(1500))
        AddonSettle.objects.create(addon=self.rina, month=self.last, amount=D(1500), date=self.today)
        self.assertIsNone(self.said())

    def test_the_reminder_waits_for_the_day(self):
        owing, = wt.owing(self.user, self.today)
        self.assertFalse(owing.waiting)
        self.promise(4, "1000")
        owing, = wt.owing(self.user, self.today)
        self.assertEqual((owing.waiting, owing.ask, owing.total), (True, D(1000), D(2500)))
        self.assertIn("just to note: you said you'll pay ৳1,000", owing.text)
        r = self.client.get(reverse("people_remind"))
        self.assertEqual(r.context["show"], "said")
        self.move(-1)
        self.assertEqual(self.client.get(reverse("people_remind")).context["show"], "late")

    def test_no_statement_alert_while_a_day_counts(self):
        first = self.today.replace(day=3)
        keys = lambda: [a.key for a in alerts.build(self.user, first) if a.key.startswith("famstmt:")]
        self.assertEqual(len(keys()), 1)
        self.promise(4)
        self.assertEqual(keys(), [])

    def test_the_forecast_expects_it(self):
        self.promise(4)
        self.assertIn((self.day(4), D(2500), "said"), [(i.date, i.amount, i.kind) for i in forecast(self.user, self.today, 30).items])

    def test_the_overview_and_the_card_say_it(self):
        self.promise(4)
        for url in (reverse("card_dashboard") + "?part=all", reverse("card_detail", args=[self.card.pk])):
            r = self.client.get(url)
            self.assertContains(r, 'id="pb"', 1, msg_prefix=url)
            self.assertContains(r, reverse("people_promise", args=["family", self.rina.pk]), msg_prefix=url)

    def test_someone_who_never_pays_back_owes_nothing(self):
        AddonCard.objects.update(pays_back=False)
        self.promise(4)
        self.assertIsNone(self.said())

    def test_nobody_elses(self):
        self.client.force_login(User.objects.create_user("other"))
        self.assertEqual(self.client.post(reverse("people_promise", args=["family", self.rina.pk]), {"day": self.day(1).isoformat()}).status_code, 404)
