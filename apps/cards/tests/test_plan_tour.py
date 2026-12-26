"""The pay plan's first-time walk, with your own figures (plan_tour.py)."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile

from ..models import Merchant
from .test_plan_cycle import CycleBase


class TourTests(CycleBase):
    """City Amex: ৳2,13,198 on the 5 Dec bill (by the 25th). ৳1,00,000 paid to Karim with EBL on the 13th, still with him."""

    def setUp(self):
        super().setUp()
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.take_cash()
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D(2))
        self.set_today(date(2026, 12, 13))
        self.add("merchant", self.ebl, merchant=self.karim.pk, amount="100000", fee_rate="2")
        self.set_today(self.today)
        self.url = reverse("card_plan")

    def tour(self, q=""):
        t = self.client.get(self.url + q).context["tour"]
        return t and {s["kind"]: s for s in t["steps"]}, t and t["at"]

    def test_your_own_figures(self):
        s, at = self.tour()
        self.assertEqual((list(s), at), (["owe", "have", "own", "card", "clear"], 0))
        self.assertEqual((s["owe"]["total"], s["owe"]["cards"], s["owe"]["bill"].card, s["owe"]["bill"].due), (D(313198), 2, self.city, date(2026, 12, 25)))
        self.assertEqual((s["have"]["total"], s["have"]["bill"].card), (D(98000), self.city))
        self.assertTrue(s["own"]["picks"])
        self.assertEqual(s["card"]["part"].amount, D("115198"))                      # 2,13,198 − 98,000, with nothing of your own yet
        r = self.client.get(self.url)
        self.assertContains(r, "Karim still has <b>৳98,000</b> of yours")
        self.assertContains(r, 'id="tour"')
        self.assertContains(r, 'value="tour"')

    def test_saving_the_amount_goes_on_to_the_next_step(self):
        r = self.client.post(self.url, {"action": "monthly", "to": "tour", "amount": "30000"})
        self.assertRedirects(r, self.url + "?tour=card#tour")
        s, at = self.tour("?tour=card")
        self.assertEqual((list(s)[at], s["card"]["part"].amount, s["own"]["set"]), ("card", D(85198), True))
        page = self.client.get(self.url + "?tour=clear")
        self.assertEqual(page.context["tour"]["steps"][-1]["free_by"], page.context["plan"].free_by)
        self.assertEqual(self.tour(), (None, None))                                  # not again by itself
        r = self.client.post(self.url, {"action": "monthly", "to": "tour", "amount": "x"})
        self.assertRedirects(r, self.url + "?tour=own#tour")

    def test_closed_it_stays_closed(self):
        self.client.post(self.url, {"action": "tour"})
        self.assertEqual(self.tour(), (None, None))
        r = self.client.get(self.url)
        self.assertContains(r, "?tour=1#tour")
        self.assertContains(r, 'id="plan-monthly"')                                  # the plain form is there instead
        self.assertEqual(len(self.tour("?tour=1")[0]), 5)

    def test_no_cut_is_asked_about(self):
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=0)
        self.city.entries.filter(kind="merchant").update(fee_rate=0)
        self.assertTrue(self.tour()[0]["card"]["free_cut"])
        self.assertContains(self.client.get(self.url), "Rahim's cut is saved as 0%")

    def test_nothing_with_a_merchant_and_no_card_needed(self):
        for m in (self.karim,):
            self.client.post(reverse("card_money_back", args=[m.pk]), {"answer": "got", "where": "used", "amount": "98000", "date": "2026-12-14"})
        s, _at = self.tour()
        self.assertNotIn("have", s)
        self.client.post(self.url, {"action": "monthly", "amount": "400000"})
        s, _at = self.tour("?tour=1")
        self.assertIsNone(s["card"]["part"])
        self.assertContains(self.client.get(self.url + "?tour=1"), "Your own money and what merchants owe you pay every bill.")

    def test_no_bills_no_walk(self):
        self.city.entries.all().delete()
        self.ebl.entries.all().delete()
        self.assertEqual(self.tour(), (None, None))
