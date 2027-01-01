"""An expense or a bazar written without a category must never show up as "None"."""
import re
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.expense.models import Expense
from apps.household.models import Purchase
from apps.wallets.models import Wallet


class NoCategoryTests(TestCase):
    def setUp(self):
        me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(me)
        self.cash = Wallet.objects.create(user=me, name="Cash", opening_balance=D(1000), opening_date=date(2026, 1, 1))
        Expense.objects.create(user=me, wallet=self.cash, amount=D(77), date=date(2026, 6, 1), note="Tea at the station")
        Purchase.objects.create(user=me, wallet=self.cash, amount=D(88), date=date(2026, 6, 2))

    def clean(self, r):
        words = re.sub(r"<(script|style).*?</\1>|<[^>]*>", " ", r.content.decode(), flags=re.S)
        self.assertNotRegex(words, r"\bNone\b")

    def test_the_wallet_names_them(self):
        r = self.client.get(reverse("wallet_detail", args=[self.cash.pk]))
        self.assertContains(r, "General")
        self.assertContains(r, "Bazar")
        self.clean(r)

    def test_so_does_the_search(self):
        r = self.client.get(reverse("search"), {"q": "station"})
        self.assertContains(r, "General · ৳77")
        self.clean(r)
