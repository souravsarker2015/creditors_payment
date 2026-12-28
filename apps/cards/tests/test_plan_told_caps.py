"""The round of the dollar-move reminders (the cards and numbers of test_plan_cycle: City Amex, EBL, UCB; Rahim 1.5%):

  the records page filters to dollars only, with the month's dollar total · the WhatsApp heads-up remembers it was
  sent ("Told Rahim on 19 Dec") · the guard offers a one-tap monthly cap for the add-on card that built the debt back ·
  the new-bill card checks the bank's statement total right there.
"""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import plan as pl
from .. import services as sv
from ..models import AddonCard, BillCheck, CardEntry, EntryKind
from .test_plan_cycle import CycleBase


class UsdFilterTests(CycleBase):
    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, date=date(2026, 12, 10), amount=D("12200"), usd=D("100"), usd_rate=D("122"), note="Netflix")
        CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, date=date(2026, 11, 10), amount=D("2400"), usd=D("20"), usd_rate=D("120"), note="Canva")
        CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, date=date(2026, 12, 11), amount=D("500"), note="Chai-stall")

    def test_dollars_only(self):
        r = self.client.get(reverse("card_records") + "?cur=usd")
        self.assertEqual(r.context["count"], 2)
        page = r.content.decode()
        self.assertIn("Bought in December", page)
        self.assertIn("$100", page)                                 # this month's dollars
        self.assertIn("$120", page)                                 # all the dollar records
        self.assertNotIn("Chai-stall", page)
        self.assertIn('<input type="hidden" name="cur" value="usd">', page)     # the other filters keep it

    def test_taka_only_and_the_chips(self):
        r = self.client.get(reverse("card_records") + "?cur=bdt")
        self.assertEqual(r.context["count"], 1)
        page = self.client.get(reverse("card_records")).content.decode()
        self.assertIn("$ Dollars", page)
        self.assertIn('href="?cur=usd"', page)

    def test_no_chips_without_dollars(self):
        CardEntry.objects.filter(usd__isnull=False).delete()
        self.assertNotIn("$ Dollars", self.client.get(reverse("card_records")).content.decode())


class ToldTests(CycleBase):
    """The City bill's UCB step: pay Rahim ৳1,85,988 between 20 and 23 Dec — the heads-up from 19 Dec."""
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 19))

    def test_sent_is_remembered(self):
        g = next(g for g in self.plan().months[0].glance if g.kind == "roll")
        self.assertEqual(g.tell_key, "Rahim|2026-12-23")
        r = self.client.post(reverse("card_plan"), {"action": "told", "key": g.tell_key}, HTTP_X_FT_TOLD="1")
        self.assertEqual(r.status_code, 204)
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan["told"], {"Rahim|2026-12-23": "2026-12-19"})
        self.set_today(date(2026, 12, 21))
        for url in (reverse("card_plan"), reverse("card_today")):
            page = self.client.get(url).content.decode()
            self.assertIn("Told Rahim on 19 Dec", page)
            self.assertIn("Send again", page)

    def test_not_sent_yet(self):
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Tell Rahim it's coming tomorrow", page)
        self.assertIn('data-key="Rahim|2026-12-23"', page)
        self.assertIn("x-data=\"{ told: false }\"", page)

    def test_old_ones_are_forgotten(self):
        p = UserProfile.objects.get(user=self.me)
        p.card_plan = {**p.card_plan, "told": {"Karim|2026-09-01": "2026-08-31"}}
        p.save()
        self.client.post(reverse("card_plan"), {"action": "told", "key": "Rahim|2026-12-23"}, HTTP_X_FT_TOLD="1")
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan["told"], {"Rahim|2026-12-23": "2026-12-19"})

    def test_without_script_it_goes_back(self):
        r = self.client.post(reverse("card_plan"), {"action": "told", "key": "Rahim|2026-12-23"})
        self.assertRedirects(r, reverse("card_today"), fetch_redirect_response=False)


class GuardCapTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.mitu = AddonCard.objects.create(card=self.city, name="Mitu")
        self.set_today(date(2026, 12, 20))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="213198")
        self.set_today(date(2026, 12, 22))
        self.add("spend", self.city, amount="15000", holder=self.mitu.pk)

    def test_offered_and_set_in_one_tap(self):
        page = self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode()
        self.assertIn("Set Mitu a monthly cap:", page)
        self.assertIn('value="7000"', page)
        self.assertIn('value="11000"', page)
        r = self.client.post(reverse("card_addon_month_cap", args=[self.mitu.pk]), {"month_cap": "7000", "next": reverse("card_dashboard")}, follow=True)
        self.assertContains(r, "Mitu&#x27;s add-on card: up to ৳7,000 a month.")
        self.mitu.refresh_from_db()
        self.assertEqual(self.mitu.month_cap, D("7000"))
        page = r.content.decode()
        self.assertIn("Capped at ৳7,000 a month", page)
        self.assertNotIn("Set Mitu a monthly cap:", page)

    def test_a_bad_amount(self):
        r = self.client.post(reverse("card_addon_month_cap", args=[self.mitu.pk]), {"month_cap": "0"}, follow=True)
        self.assertContains(r, "Type a cap of ৳1 or more.")
        self.mitu.refresh_from_db()
        self.assertIsNone(self.mitu.month_cap)

    def test_someone_elses_add_on(self):
        from django.contrib.auth.models import User

        from ..models import Card

        other = User.objects.create_user("x", "x@example.com", "Str0ng-pass-123")
        a = AddonCard.objects.create(card=Card.objects.create(user=other, name="Theirs", statement_day=5, due_day=25), name="Z")
        self.assertEqual(self.client.post(reverse("card_addon_month_cap", args=[a.pk]), {"month_cap": "5000"}).status_code, 404)


class FreshCheckTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(date(2026, 12, 6))                     # the City bill (৳2,13,198) was made yesterday

    def test_type_the_total_right_there(self):
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("Got the bank's statement? Type its total:", page)
        url = reverse("card_bill_check", args=[self.city.pk, "2026-12-05"])
        self.assertIn(f'action="{url}"', page)
        r = self.client.post(url, {"total": "213198"})
        self.assertRedirects(r, url + "?done=1", fetch_redirect_response=False)
        page = self.client.get(reverse("card_today")).content.decode()
        self.assertIn("The bank's statement says ৳2,13,198 too — it matches.", page)

    def test_it_doesnt_match(self):
        BillCheck.objects.create(card=self.city, bill_date=date(2026, 12, 5), total=D("214000"))
        page = self.client.get(reverse("card_dashboard"), {"part": "all"}).content.decode()
        self.assertIn("৳2,14,000 — it doesn", page)
        self.assertIn("See why", page)
        f = pl.fresh_bills(sv.states(self.me, self.now), self.plan(), self.now)[0]
        self.assertFalse(f.checked.ok)
