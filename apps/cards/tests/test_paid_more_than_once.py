"""Paid a merchant more than once the same day: all of it typed in one go, each saved as its own record (forms.EntryForm.more), one line
for them on the merchant's page — and what the page picks by itself."""
from datetime import timedelta
from decimal import Decimal as D

from django.urls import reverse

from apps.wallets import services as wallets

from .. import services as sv
from ..forms import MOST_AT_ONCE
from ..models import CardEntry, Merchant, MerchantReturn
from .test_merchants import Base


class ManyAtOnceTests(Base):
    def rows(self):
        return list(CardEntry.objects.filter(kind="merchant").order_by("pk"))

    def test_each_is_its_own_record_and_the_cut_is_shared_to_the_paisa(self):
        r = self.client.post(reverse("card_entry_add", args=[self.ucb.pk, "merchant"]), {
            "card": self.ucb.pk, "merchant": self.shop.pk, "date": self.today, "amount": "5000", "more": "7000,6402.50", "fee_rate": "1.5", "note": "rent"}, follow=True)
        rows = self.rows()
        self.assertEqual([x.amount for x in rows], [D(5000), D(7000), D("6402.50")])
        self.assertEqual(sum(x.fee for x in rows), D("276.04"))
        self.assertEqual([x.fee for x in rows], [D("75.00"), D("105.00"), D("96.04")])
        self.assertEqual({(x.card, x.merchant, x.date, x.note, x.fee_rate) for x in rows}, {(self.ucb, self.shop, self.today, "rent", D("1.50"))})
        self.assertContains(r, "3 payments are recorded, each on its own as the bank lists them.")
        self.assertEqual(sv.card_state(self.ucb, self.today).owed, D("18402.50"))

    def test_the_cut_is_never_below_zero(self):
        self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", more=",".join(["100"] * 9), fee="0.05")
        fees = [x.fee for x in self.rows()]
        self.assertEqual((len(fees), sum(fees), min(fees) >= 0), (10, D("0.05"), True))

    def test_the_limit_is_for_all_of_them_and_nothing_is_saved_over_it(self):
        r = self.post("merchant", self.ucb, merchant=self.shop.pk, amount="150000", more="30000,30000", fee_rate="1.5")
        self.assertContains(r, "is free on UCB")
        self.assertEqual(self.rows(), [])
        self.assertEqual(r.context["guide"]["more"], ["30000", "30000"])           # still there to put right
        self.assertEqual(self.post("merchant", self.ucb, merchant=self.shop.pk, amount="140000", more="30000,30000", fee_rate="1.5").status_code, 302)

    def test_what_came_back_is_one_record_of_the_total(self):
        self.post("merchant", self.ucb, merchant=self.shop.pk, amount="6000", more="4000", fee_rate="1.5", then="back", then_wallet=self.cash.pk)
        self.assertEqual(MerchantReturn.objects.get().amount, D(9850))
        self.assertEqual(wallets.balances(self.me)[self.cash.pk], D(9850))
        self.assertEqual(sv.merchant_owed(self.shop, self.today), D(0))

    def test_a_bill_they_paid_with_all_of_it(self):
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=D(20000), date=self.today - timedelta(days=30))
        self.post("merchant", self.ucb, merchant=self.shop.pk, amount="6000", more="4000", fee_rate="1.5", then="bill", then_card=self.ebl.pk)
        self.assertEqual(CardEntry.objects.get(kind="pay").amount, D(9850))
        self.assertEqual(sv.merchant_owed(self.shop, self.today), D(0))

    def test_mistakes_get_plain_words(self):
        for more in ("abc", "-5", "0", "NaN", "Infinity"):
            self.assertContains(self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", more=more), "One of the other payments isn&#x27;t an amount above zero.")
        self.assertContains(self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", more=",".join(["10"] * MOST_AT_ONCE)), f"{MOST_AT_ONCE} payments at once is the most.")
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", more=" , ,").status_code, 302)       # empty boxes: left out
        self.assertEqual(len(self.rows()), 1)

    def test_only_a_new_payment_to_a_merchant_has_it(self):
        x = self.qr(self.ucb, "500")
        for url in (reverse("card_entry_edit", args=[x.pk]), reverse("card_entry_add", args=[self.ucb.pk, "spend"])):
            self.assertNotContains(self.client.get(url), 'name="more"')
        self.assertContains(self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "merchant"])), 'name="more"')

    def test_the_time_they_said_is_on_each(self):
        day = self.today + timedelta(days=2)
        self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", more="200", back_day=day, back_time="17:30")
        self.assertEqual(len({x.back_at for x in self.rows()}), 1)
        self.assertTrue(all(x.back_at for x in self.rows()))


class PickedTests(Base):
    def merchant(self, **get):
        return str(self.client.get(reverse("card_entry_new", args=["merchant"]), get).context["guide"]["merchant"])

    def test_the_only_merchant_or_the_one_paid_today(self):
        self.assertEqual(self.merchant(), str(self.shop.pk))
        other = Merchant.objects.create(user=self.me, name="Karim")
        self.assertEqual(self.merchant(), "")
        self.qr(self.ucb, "500", merchant=other, day=self.today - timedelta(days=1))
        self.assertEqual(self.merchant(), "")
        self.qr(self.ucb, "500", merchant=other)
        self.assertEqual(self.merchant(), str(other.pk))
        self.assertEqual(self.merchant(merchant=self.shop.pk), str(self.shop.pk))

    def test_the_card_in_the_address(self):
        form = self.client.get(reverse("card_entry_new", args=["merchant"]), {"card": self.ebl.pk}).context["form"]
        self.assertEqual(form.initial["card"], self.ebl.pk)
        self.assertEqual(self.client.get(reverse("card_entry_new", args=["merchant"]), {"card": "999999"}).status_code, 200)


class MerchantPageTests(Base):
    def page(self):
        return self.client.get(reverse("card_merchant_detail", args=[self.shop.pk]))

    def test_one_line_for_the_same_day_card_and_time_and_one_time_for_all(self):
        a, b, c = self.qr(self.ucb, "5000"), self.qr(self.ucb, "7000"), self.qr(self.ebl, "900")
        r = self.page()
        lines = r.context["open"]
        self.assertEqual([[x.entry for x in o.items] for o in lines], [[a, b], [c]])
        self.assertEqual(lines[0].left, D(12000))
        self.assertContains(r, "2 payments: ৳5,000 + ৳7,000")
        day = self.today + timedelta(days=1)
        self.client.post(reverse("card_promise", args=[self.shop.pk]), {"entry": [a.pk, b.pk], "day": day, "time": "17:00"})
        for x in (a, b, c):
            x.refresh_from_db()
        self.assertEqual((bool(a.back_at), a.back_at, c.back_at), (True, b.back_at, None))
        self.assertEqual([len(o.items) for o in self.page().context["open"]], [2, 1])

    def test_the_cut_they_really_took(self):
        self.assertContains(self.page(), "Usually keeps 1.5%")
        CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.shop, amount=D(1000), fee=D(20), fee_rate=D(2), date=self.today)
        self.assertContains(self.page(), "Kept 2% last time")
        Merchant.objects.filter(pk=self.shop.pk).update(fee_rate=0)
        r = self.page()
        self.assertContains(r, "Kept 2% last time")
        self.assertNotContains(r, "Takes no cut")
        self.assertContains(self.client.get(reverse("card_merchants")), "took 2% last time")
