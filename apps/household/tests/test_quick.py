"""Household: the members' quick tabs and buttons, "Add bazar" from anywhere, and the quick periods over the purchases."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ..models import HouseholdMember, Purchase, Settlement


class QuickTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="Str0ng-pass-123")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.rina = self.member("Rina", 500, 100, phone="01711111111")
        self.baba = self.member("Baba", 300, 300)
        self.new = self.member("Apu", 0, 0)
        self.old = self.member("Kamal", 200, 0, is_active=False)

    def member(self, name, spent, back, **more):
        m = HouseholdMember.objects.create(user=self.me, name=name, **more)
        if spent:
            Purchase.objects.create(user=self.me, buyer=m, amount=D(spent), date=self.today)
        if back:
            Settlement.objects.create(member=m, amount=D(back), date=self.today)
        return m

    def members(self, **q):
        return self.client.get(reverse("household_member_list"), q)

    def names(self, **q):
        return [m.name for m in self.members(**q).context["page_obj"]]

    def test_the_tabs(self):
        self.assertEqual(self.names(), ["Rina", "Apu", "Baba"])                      # who you owe most first
        self.assertEqual(self.names(show="owe"), ["Rina"])
        self.assertEqual(self.names(show="paid"), ["Baba"])
        self.assertEqual(self.names(status="inactive"), ["Kamal"])
        self.assertEqual(self.names(status="all"), ["Rina", "Kamal", "Apu", "Baba"])
        self.assertEqual(self.names(show="<x>"), self.names())
        tabs = self.members(show="owe", q="ri").context["tabs"]
        self.assertEqual([(t["key"], t["n"], t["on"]) for t in tabs], [("", 1, False), ("owe", 1, True)])      # with the search; empty ones aren't there
        self.assertIn("q=ri", tabs[0]["query"])

    def test_the_order_is_remembered(self):
        self.assertEqual(self.names(sort="name"), ["Apu", "Baba", "Rina"])
        self.assertEqual(self.names(), ["Apu", "Baba", "Rina"])
        self.assertEqual(self.names(sort="-balance"), ["Rina", "Apu", "Baba"])

    def test_give_back(self):
        r, url = self.members(), reverse("household_member_detail", args=[self.rina.pk])
        self.assertContains(r, f"{url}?give=1#record", count=1)
        self.assertContains(r, "https://wa.me/8801711111111?text=", count=1)
        self.assertNotContains(self.members(status="inactive"), "?give=1")
        self.assertEqual(self.client.get(url + "?give=1").context["form"].initial["amount"], D(400))
        self.assertNotIn("amount", self.client.get(url).context["form"].initial)
        self.assertNotIn("amount", self.client.get(reverse("household_member_detail", args=[self.baba.pk]) + "?give=1").context["form"].initial)

    def test_add_bazar_from_anywhere(self):
        here = reverse("household_month_detail", args=[self.today.year, self.today.month])
        self.assertRedirects(self.client.get(reverse("household_now")), here + "#record")
        r = self.client.get(reverse("household_now"), {"paid": self.rina.pk})
        self.assertEqual(r["Location"], f"{here}?paid={self.rina.pk}#record")
        self.assertEqual(self.client.get(r["Location"]).context["form"].initial["buyer"], self.rina.pk)
        theirs = HouseholdMember.objects.create(user=User.objects.create_user("other"), name="X")
        for pk in (theirs.pk, self.old.pk, "x"):
            self.assertNotIn("buyer", self.client.get(here, {"paid": pk}).context["form"].initial)

    def test_quick_periods(self):
        url, before = reverse("household_purchase_all"), self.today.replace(day=1) - timedelta(days=1)
        Purchase.objects.create(user=self.me, amount=D(70), date=before)
        r = self.client.get(url, {"paid": "me"})
        self.assertEqual([p["on"] for p in r.context["periods"]], [True, False, False, False])
        r = self.client.get(url + "?" + r.context["periods"][2]["query"])
        self.assertEqual((r.context["total"], r.context["paid"]), (D(70), "me"))
        self.assertEqual([p["on"] for p in r.context["periods"]], [False, False, True, False])

    def test_giving_back_too_much_is_said_plainly(self):
        Settlement.objects.create(member=self.baba, amount=D("100"), date=self.today)
        self.assertContains(self.members(), "You gave back ৳100 too much")
        r = self.client.get(reverse("household_member_detail", args=[self.baba.pk]))
        self.assertContains(r, "You gave back too much")
        self.assertNotContains(r, "−৳100")
        self.assertNotContains(r, "133%")
        self.assertNotContains(self.client.get(reverse("household_member_detail", args=[self.rina.pk])), "You gave back too much")
