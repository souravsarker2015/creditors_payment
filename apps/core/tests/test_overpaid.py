"""More paid than owed (core/overpaid.py): said in words on every page, never as "You still owe −৳600"."""
import re
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.debtors.models import Debtor, Transaction as DebtorTx
from apps.shops.models import Shop, Transaction as ShopTx

DAY = date(2026, 6, 1)


def words(r):
    return re.sub(r"\s+", " ", re.sub(r"<(script|style|template).*?</\1>|<[^>]*>", " ", r.content.decode(), flags=re.S))


class OverpaidTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.c = Creditor.objects.create(user=self.me, name="Karim")
        self.d = Debtor.objects.create(user=self.me, name="Rubel")
        self.s = Shop.objects.create(user=self.me, name="Molla Store")
        for T, who, up, down in ((CreditorTx, {"creditor": self.c}, "BORROW", "REPAY"), (DebtorTx, {"debtor": self.d}, "LEND", "RECEIVE"),
                                 (ShopTx, {"shop": self.s}, "PURCHASE", "PAYMENT")):
            T.objects.create(**who, transaction_type=up, amount=D(5000), date=DAY)
            T.objects.create(**who, transaction_type=down, amount=D(5600), date=DAY)

    def page(self, name, *args, **q):
        return words(self.client.get(reverse(name, args=args), q))

    def test_their_own_page_says_it_and_offers_the_way_back(self):
        for name, who, label, button in (("creditor_detail", self.c, "You gave back too much ", "They returned it"),
                                         ("debtor_detail", self.d, "They gave you too much ", "I gave it back"), ("shop_detail", self.s, "Paid ahead ", None)):
            t = self.page(name, who.pk)
            self.assertIn(label, t, name)
            self.assertNotRegex(t, r"[−-]৳600", name)
            self.assertNotIn("Paid Completely", t)
            self.assertNotIn("Fully Collected", t)
            if button:
                self.assertIn(button, t)

    def test_the_way_back_opens_the_form_filled_in_and_settles_it(self):
        r = self.client.get(reverse("creditor_detail", args=[self.c.pk]), {"record": "BORROW", "amount": "600.00", "note": "They returned what I paid too much"})
        form = r.context["form"]
        self.assertEqual((form["transaction_type"].value(), form["amount"].value(), form["note"].value()), ("BORROW", D("600.00"), "They returned what I paid too much"))
        self.client.post(reverse("creditor_detail", args=[self.c.pk]), {"transaction_type": "BORROW", "amount": "600", "date": "2026-06-05", "note": "back"})
        self.assertEqual(self.c.remaining, 0)
        self.assertIn("Paid Completely", self.page("creditor_detail", self.c.pk))

    def test_the_list_says_why_its_total_is_less_than_the_cards(self):
        Creditor.objects.create(user=self.me, name="New one")
        other = Creditor.objects.create(user=self.me, name="Salam")
        CreditorTx.objects.create(creditor=other, transaction_type="BORROW", amount=D(2000), date=DAY)
        for view in ("cards", "table"):
            t = self.page("creditor_list", view=view)
            self.assertIn("৳1,400", t)
            self.assertIn("৳600 you gave too much is taken off", t)
            self.assertIn("You gave back too much", t)
            self.assertIn("Nothing written yet", t)                 # nobody wrote anything with "New one": that's not "Paid Completely"
            self.assertNotIn("Paid Completely", t)
        self.assertIn("৳600 you gave too much is taken off", self.page("dashboard"))

    def test_the_overview_in_words_when_it_is_all_there_is(self):
        for name, label in (("dashboard", "You gave back too much"), ("debtor_dashboard", "They gave you too much"), ("shop_dashboard", "Paid ahead")):
            t = self.page(name)
            self.assertIn(label, t, name)
            self.assertNotRegex(t, r"(You still owe|still owe you|You owe shops)[^৳]{0,200}[−-]৳", name)   # ("Debt change −৳600" under the chart is right)


class SmallSlipTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.c = Creditor.objects.create(user=self.me, name="Karim")
        self.url = reverse("creditor_detail", args=[self.c.pk])

    def test_a_day_that_has_not_come_is_said_out_loud(self):
        soon = timezone.localdate() + timedelta(days=20)
        r = self.client.post(self.url, {"transaction_type": "BORROW", "amount": "600", "date": soon.isoformat()}, follow=True)
        self.assertContains(r, "come yet, but it&#x27;s counted already")
        r = self.client.post(self.url, {"transaction_type": "BORROW", "amount": "600", "date": timezone.localdate().isoformat()}, follow=True)
        self.assertNotContains(r, "come yet, but it&#x27;s counted already")

    def test_not_a_hundred_percent_while_something_is_owed(self):
        CreditorTx.objects.create(creditor=self.c, transaction_type="BORROW", amount=D(10000), date=DAY)
        CreditorTx.objects.create(creditor=self.c, transaction_type="REPAY", amount=D(9960), date=DAY)
        t = words(self.client.get(self.url))
        self.assertIn("99%", t)
        self.assertNotIn("100%", t)
