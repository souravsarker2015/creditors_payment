"""Closing a card for good and a card nobody uses (cards/closing.py), the bank's days to answer a complaint, the letter to Bangladesh Bank, and
what's charged after a card was reported lost."""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings

from .. import alerts as al
from .. import care
from .. import closing as cl
from .. import services as sv
from ..models import AddonCard, Card, CardBank, CardChange, CardEntry, CardRepeat, EntryKind

TODAY = date(2026, 12, 24)          # a Thursday


class Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("rahim", password="pw-12345-x")
        self.client.force_login(self.user)
        self.bank = CardBank.objects.create(user=self.user, name="EBL", email="care@example.com")
        self.card = Card.objects.create(user=self.user, name="EBL Visa", bank=self.bank, limit=200000, statement_day=5, due_day=25, last4="1234",
                                        opening_date=date(2026, 1, 1))
        self.day(TODAY)

    def day(self, d):
        self.now = d
        p = mock.patch("apps.cards.views._today", side_effect=lambda: self.now)
        p.start()
        self.addCleanup(p.stop)

    def entry(self, kind, amount, day, **kw):
        return CardEntry.objects.create(card=self.card, kind=kind, amount=Decimal(amount), date=day, **kw)

    def alert(self, start, today=None):
        return next((a for a in al.build(self.user, today or self.now) if a.key.startswith(start)), None)


class ClosingTests(Base):
    def steps(self):
        return {s.key: s for s in cl.steps(sv.card_state(self.card, self.now), self.now)}

    def test_what_to_settle_first(self):
        self.assertTrue(cl.ready(self.steps().values()))
        self.entry(EntryKind.SPEND, 5000, date(2026, 12, 10))
        CardRepeat.objects.create(card=self.card, name="Netflix", amount=500, day=10, start=date(2026, 6, 1))
        AddonCard.objects.create(card=self.card, name="Mitu")
        self.card.points_per, self.card.annual_fee, self.card.annual_fee_month = Decimal(1), Decimal(3000), 3
        self.card.save()
        s = self.steps()
        self.assertEqual({k: v.ok for k, v in s.items()}, {"owed": False, "points": False, "subs": False, "family": None, "fee": None})
        self.assertIn("5 Mar 2027", s["fee"].title)
        r = self.client.get(reverse("card_close", args=[self.card.pk]) + "?lang=en")
        self.assertContains(r, "Pay the ৳5,000 you still owe")
        self.assertIn("16(c)", r.context["text"])

    def test_asked_then_closed_then_used_again(self):
        url = reverse("card_close", args=[self.card.pk])
        self.client.post(url, {"action": "ask", "on": "2026-12-24", "ref": "SR-1"})
        self.card.refresh_from_db()
        self.assertEqual(cl.due(self.card), date(2027, 1, 5))          # 27, 28, 29, 30 Dec (31 Dec: bank holiday, then Fri, Sat), 3, 4, 5 Jan
        self.assertIsNone(self.alert("close:", date(2027, 1, 4)))
        self.assertIn("SR-1", self.client.get(url).content.decode())
        self.assertIsNotNone(self.alert("close:", date(2027, 1, 8)))
        self.client.post(url, {"action": "done"})
        self.card.refresh_from_db()
        self.assertEqual((self.card.closed_on, self.card.is_active), (TODAY, False))
        self.assertTrue(self.card.changes.filter(kind=CardChange.CLOSED).exists())
        self.assertContains(self.client.get(url), "Closed on 24 Dec 2026")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "Closed")
        self.client.post(reverse("card_toggle", args=[self.card.pk]))
        self.card.refresh_from_db()
        self.assertEqual((self.card.closed_on, self.card.close_asked, self.card.is_active), (None, None, True))
        self.assertFalse(self.card.changes.exists())

    def test_letter_pdf_and_only_your_own(self):
        r = self.client.post(reverse("card_close", args=[self.card.pk]), {"action": "pdf", "text": "Please close", "subject": "s", "lang": "bn"})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.client.force_login(get_user_model().objects.create_user("karim", password="pw-12345-x"))
        self.assertEqual(self.client.get(reverse("card_close", args=[self.card.pk])).status_code, 404)

    def test_the_banks_money_goes_back(self):
        self.entry(EntryKind.PAY, 700, date(2026, 12, 10))
        self.assertIsNone(self.steps()["credit"].ok)
        self.assertContains(self.client.get(reverse("card_close", args=[self.card.pk]) + "?lang=en"), "৳700")


class IdleTests(Base):
    def stage(self, today):
        z = cl.idle(sv.card_state(self.card, today), today, 12)
        return z and z.stage

    def test_stages(self):
        self.entry(EntryKind.SPEND, 500, date(2026, 1, 15))
        self.assertIsNone(self.stage(date(2026, 11, 14)))
        self.assertEqual(self.stage(date(2026, 11, 15)), "near")
        self.assertEqual(self.stage(date(2027, 1, 15)), "dormant")
        self.assertEqual(self.stage(date(2027, 12, 1)), "off")
        self.assertIn("15 Jan 2027", self.alert("idle:").text)
        ServerSettings.objects.update_or_create(pk=1, defaults={"card_dormant_months": 0})
        self.assertIsNone(self.alert("idle:"))

    def test_a_payment_is_use(self):
        self.entry(EntryKind.SPEND, 500, date(2026, 1, 15))
        self.entry(EntryKind.PAY, 500, date(2026, 12, 1))
        self.assertIsNone(self.stage(TODAY))


class ComplaintTests(Base):
    def setUp(self):
        super().setUp()
        self.e = self.entry(EntryKind.SPEND, 900, date(2026, 11, 1), note="Unknown shop")
        care.told_bank(self.e, date(2026, 11, 20), "SR-9")

    def test_the_banks_days(self):
        self.assertEqual(care.answer_by(self.e), date(2026, 12, 20))
        self.assertIsNone(self.alert("central:", date(2026, 12, 20)))
        a = self.alert("central:")
        self.assertIn("to=bb", a.action_url)
        r = self.client.get(reverse("card_entry_detail", args=[self.e.pk]))
        self.assertContains(r, "Write to Bangladesh Bank")
        ServerSettings.objects.update_or_create(pk=1, defaults={"card_answer_days": 0})
        self.assertIsNone(self.alert("central:"))
        self.assertIsNotNone(self.alert("dispute:"))

    def test_letter_to_bangladesh_bank(self):
        url = reverse("card_letter", args=[self.e.pk])
        r = self.client.get(url + "?to=bb&lang=en")
        self.assertIn("Bangladesh Bank, Head Office", r.context["text"])
        self.assertIn("SR-9", r.context["text"])
        self.assertIn("EBL", r.context["subject"])
        self.assertEqual(r.context["mail_to"], "bb.cipc@bb.org.bd")
        care.forget_dispute(self.e)                                       # the bank wasn't told yet: to the bank first
        self.assertFalse(self.client.get(url + "?to=bb").context["central"])


class AfterLossTests(Base):
    def test_charged_after_the_block(self):
        care.block(self.card, date(2026, 12, 10))
        before, after = self.entry(EntryKind.SPEND, 100, date(2026, 12, 9)), self.entry(EntryKind.SPEND, 200, date(2026, 12, 12))
        self.assertIsNone(care.after_loss(before))
        self.assertEqual(care.after_loss(after), date(2026, 12, 10))
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[after.pk])), "Charged after you reported the card lost")
        r = self.client.get(reverse("card_letter", args=[after.pk]) + "?lang=en")
        self.assertEqual(r.context["why"], "lost")
        self.assertIn("12(g)", r.context["text"])
        care.replaced(self.card, "9999", "", date(2026, 12, 15))
        self.assertIsNone(care.after_loss(self.entry(EntryKind.SPEND, 300, TODAY - timedelta(days=1))))
