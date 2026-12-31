"""The "Money back" form: what it opens with for a new one, and that changing an old one keeps what was saved."""
from datetime import timedelta
from decimal import Decimal as D
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from apps.wallets.models import Wallet

from ..models import CardEntry, Merchant, MerchantReturn
from ..templatetags.plan_tags import nth
from .test_merchants import Base


class MoneyBackFormTests(Base):
    def setUp(self):
        super().setUp()
        self.bkash = Wallet.objects.create(user=self.me, name="bKash", kind="mfs", opening_date=self.start)

    def form(self, *args, query=""):
        return self.client.get(reverse(args[0], args=args[1:]) + query).context["form"]

    def back(self, amount="100", wallet=None, days=1, merchant=None):
        return MerchantReturn.objects.create(merchant=merchant or self.shop, wallet=wallet or self.bkash, amount=D(amount), date=self.today - timedelta(days=days))

    def test_changing_one_keeps_its_day_and_wallet(self):
        self.qr(self.ucb, "5000", day=self.today - timedelta(days=50))
        old = self.back(days=45)
        f = self.form("card_return_edit", old.pk)
        self.assertEqual((f["date"].value(), f["wallet"].value(), f["amount"].value()), (old.date, self.bkash.pk, 100))

    def test_the_only_one_holding_money_is_picked(self):
        self.qr(self.ucb, "5000")
        self.assertEqual(self.form("card_return_new")["merchant"].value(), self.shop.pk)
        self.qr(self.ucb, "5000", merchant=Merchant.objects.create(user=self.me, name="Other"))
        self.assertIsNone(self.form("card_return_new")["merchant"].value())

    def test_the_wallet_it_went_into_last_time(self):
        self.qr(self.ucb, "5000")
        self.assertEqual(self.form("card_return_new")["wallet"].value(), self.cash.pk)          # never yet: cash
        self.back()
        self.assertEqual(self.form("card_return_new")["wallet"].value(), self.bkash.pk)
        other = Merchant.objects.create(user=self.me, name="Other")
        self.back(wallet=self.cash, days=0, merchant=other)
        self.assertEqual(self.form("card_return_new", query=f"?merchant={self.shop.pk}")["wallet"].value(), self.bkash.pk)   # this one's own
        self.bkash.is_active = False
        self.bkash.save()
        self.assertEqual(self.form("card_return_new", query=f"?merchant={self.shop.pk}")["wallet"].value(), self.cash.pk)


class TodayWordsTests(Base):
    def test_a_quiet_day_names_the_next_bill(self):
        Wallet.objects.filter(pk=self.cash.pk).update(opening_balance=D(50000))
        CardEntry.objects.create(card=self.ucb, kind="buy", amount=D(1200), date=self.today, note="Shoes")
        with mock.patch("apps.cards.views._today_steps", return_value=([], [])):
            page = self.client.get(reverse("card_today"))
        self.assertContains(page, "The next to pay is the UCB bill: ৳1,200 so far")
        self.assertNotContains(page, "Your own money covers")

    def test_no_cards_used(self):
        self.assertContains(self.client.get(reverse("card_today")), "Nothing to pay on your cards.")


class NthTests(SimpleTestCase):
    def test_in_english_only(self):
        with translation.override("en"):
            self.assertEqual([nth(d) for d in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 28, 31)],
                             ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd", "28th", "31st"])
        with translation.override("bn"):
            self.assertEqual(nth(20), 20)
