"""What each way of moving money cost in a year, side by side (ways.py)."""
from decimal import Decimal as D

from django.urls import reverse

from apps.wallets.models import Transfer

from .. import ways
from ..models import CardEntry, Merchant, MerchantReturn
from .test_charges import Base


class Ways(Base):
    def setUp(self):
        super().setUp()
        self.y = self.today.year
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("2"))

    def year(self):
        return ways.year(self.me, self.y, self.today)

    def through(self, amount, fee):
        return CardEntry.objects.create(card=self.card, kind="merchant", merchant=self.rahim, amount=D(amount), fee=D(fee), date=self.today)

    def test_side_by_side_the_cheapest_first(self):
        self.through("10000", "200")                                                               # 9,800 reached you
        self.cash(self.card2, self.bkash, "10000", fee=D("100"))
        CardEntry.objects.create(card=self.card, kind="pay", route="card", from_card=self.card2, amount=D("5000"), fee=D("75"), date=self.today)
        self.cash(self.card2, self.bank, "1000", fee=D("30"))
        v = self.year()
        self.assertEqual([(r.key, r.cost, r.reached, r.per) for r in v.routes],
                         [("wallet", D("100"), D("10000"), D("1.00")), ("card", D("75"), D("5000"), D("1.50")), ("merchant", D("200"), D("9800"), D("2.04")),
                          ("cash", D("30"), D("1000"), D("3.00"))])
        self.assertEqual((v.cost, v.reached, v.count, v.base, v.base_guess), (D("405"), D("25800"), 4, D("2.04"), False))
        self.assertEqual((v.best.key, v.best.if_all, v.could), ("wallet", D("258"), D("147")))
        self.assertEqual((v.saver.key, v.saver.saved), ("wallet", D("104")))
        self.assertEqual({r.key: r.saved for r in v.routes}["cash"], D("-10"))
        self.assertEqual(sum(m.total for m in v.months), v.cost)
        self.assertEqual(v.months[self.today.month - 1].total, D("405"))
        self.assertEqual([r.key for r in v.legend], ["merchant", "wallet", "card", "cash"])
        page = self.client.get(reverse("card_ways"))
        self.assertContains(page, "Through mobile banking saved you ৳104")
        self.assertContains(page, "Cheapest")

    def test_the_wallets_own_charge_only_on_card_money(self):
        self.cash(self.card2, self.bkash, "10000", fee=D("100"))
        self.pay(self.card, self.bkash, "10000", fee=D("0"))
        self.pay(self.card, self.bkash, "5000", fee=D("50"))                                       # your own money: not a cost of a card's
        self.assertEqual(self.year().routes[0].cost, D("100"))
        CardEntry.objects.filter(kind="pay").delete()
        self.pay(self.card, self.bkash, "20000", fee=D("200"))                                     # half of it was the card's
        (r,) = self.year().routes
        self.assertEqual((r.cost, r.reached, r.count), (D("200"), D("9900"), 1))
        CardEntry.objects.filter(kind="pay").delete()
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.bank, amount=D("10000"), fee=D("125"), date=self.today)
        self.assertEqual(self.year().routes[0].cost, D("225"))

    def test_a_merchants_money_kept_for_a_bill_isnt_the_wallets(self):
        self.through("10000", "200")
        MerchantReturn.objects.create(merchant=self.rahim, wallet=self.bkash, amount=D("9800"), date=self.today, for_bills=True)
        self.pay(self.card, self.bkash, "9700", fee=D("97"))
        self.assertEqual([r.key for r in self.year().routes], ["merchant"])

    def test_without_a_merchant_used_the_cheapest_you_know(self):
        self.cash(self.card2, self.bkash, "10000", fee=D("0"))
        v = self.year()
        self.assertEqual((v.base, v.base_guess, v.saver.saved), (D("2.04"), True, D("204")))
        self.assertIsNone(v.best)
        self.rahim.delete()
        v = self.year()
        self.assertEqual((v.base, v.saver), (None, None))
        self.assertEqual(self.client.get(reverse("card_ways")).status_code, 200)

    def test_empty_and_other_years(self):
        r = self.client.get(reverse("card_ways"))
        self.assertContains(r, "Nothing to compare yet")
        self.through("10000", "200")
        for y in ("1999", "x", str(self.y + 1)):
            self.assertEqual(self.client.get(reverse("card_ways"), {"year": y}).context["v"].year, self.y)
        self.client.force_login(self.other)
        self.assertContains(self.client.get(reverse("card_ways")), "Nothing to compare yet")
