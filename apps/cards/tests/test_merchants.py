"""Cash through a merchant (card → merchant's QR → money back, or they pay a bill), paying one card's bill with
another card, and the limit: no card ever goes over it."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.wallets import services as wallets
from apps.wallets.models import Wallet

from .. import services as sv
from ..forms import EntryForm
from ..models import Card, CardEntry, Merchant, MerchantReturn

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=60)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25,
                                       transfer_fee_rate=D("1.5"), opening_date=self.start)
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10,
                                       transfer_fee_rate=D("1"), opening_date=self.start)
        self.cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=self.start)
        self.shop = Merchant.objects.create(user=self.me, name="Rahim Store", fee_rate=D("1.5"))

    def qr(self, card, amount, fee="0", day=None, merchant=None):
        return CardEntry.objects.create(card=card, kind="merchant", merchant=merchant or self.shop, amount=D(amount), fee=D(fee),
                                        fee_rate=D("1.5"), date=day or self.today)

    def post(self, kind, card, **data):
        data.setdefault("date", self.today.isoformat())
        return self.client.post(reverse("card_entry_add", args=[card.pk, kind]), {"card": card.pk, **data})


class MerchantMoneyTests(Base):
    def test_card_owes_all_and_the_merchant_owes_it_back_less_their_cut(self):
        self.qr(self.ucb, "200000", "3000")
        st = sv.card_state(self.ucb, self.today)
        self.assertEqual((st.owed, st.available, st.taken, st.costs.merchant_fee), (D("200000"), D("0"), D("200000"), D("3000")))
        row = sv.merchant_rows(self.me, self.today)[0]
        self.assertEqual((row.given, row.cut, row.owed), (D("200000"), D("3000"), D("197000")))
        self.assertEqual(row.needed_by, sv.due_for(self.ucb, sv.bill_for(self.ucb, self.today)))

    def test_money_back_goes_into_the_wallet_and_settles_them(self):
        self.qr(self.ucb, "200000", "3000")
        MerchantReturn.objects.create(merchant=self.shop, wallet=self.cash, amount=D("197000"), date=self.today)
        self.assertEqual(wallets.balances(self.me)[self.cash.pk], D("197000"))
        self.assertEqual(sv.merchant_owed(self.shop, self.today), D("0"))
        self.assertIsNone(sv.merchant_rows(self.me, self.today)[0].needed_by)
        self.assertEqual(wallets.movements(self.me, self.cash)[-1].title, "Back from Rahim Store")

    def test_the_merchant_pays_a_bill_instead(self):
        self.qr(self.ucb, "100000", "1500")
        CardEntry.objects.create(card=self.ebl, kind="pay", route="merchant", merchant=self.shop, amount=D("98500"), date=self.today)
        self.assertEqual(sv.card_state(self.ebl, self.today).owed, D("-98500"))
        self.assertEqual(sv.merchant_owed(self.shop, self.today), D("0"))
        self.assertEqual(wallets.balances(self.me)[self.cash.pk], D("0"))       # no wallet touched

    def test_oldest_money_comes_back_first(self):
        self.qr(self.ucb, "10000", day=self.today - timedelta(days=40))
        self.qr(self.ebl, "20000", day=self.today - timedelta(days=5))
        MerchantReturn.objects.create(merchant=self.shop, wallet=self.cash, amount=D("10000"), date=self.today)
        row = sv.merchant_rows(self.me, self.today)[0]
        self.assertEqual((row.owed, row.needed_card), (D("20000"), self.ebl))

    def test_not_spending_but_the_cut_is_a_cost(self):
        self.qr(self.ucb, "50000", "750")
        spent, costs = sv.totals_between(self.me, self.today, self.today)
        self.assertEqual((spent, costs), (D("0"), D("750")))

    def test_home_and_zakat_count_what_merchants_owe(self):
        self.qr(self.ucb, "100000", "1500")
        r = self.client.get(reverse("home"))
        self.assertEqual((r.context["merchants_receivable"], r.context["receivables"]), (D("98500"), D("98500")))
        self.assertContains(r, "Owed to you (Merchants, card cash)")
        lines = {l.key: l.amount for l in self.client.get(reverse("zakat")).context["sheet"].lines}
        self.assertEqual(lines["merchants"], D("98500"))


class CardPaysCardTests(Base):
    def test_the_debt_and_its_fee_move_to_the_other_card(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("50000"), date=self.today)
        CardEntry.objects.create(card=self.ucb, kind="pay", route="card", from_card=self.ebl, amount=D("50000"), fee=D("500"),
                                 fee_rate=D("1"), date=self.today)
        ucb, ebl = sv.card_state(self.ucb, self.today), sv.card_state(self.ebl, self.today)
        self.assertEqual((ucb.owed, ebl.owed), (D("0"), D("50500")))
        self.assertEqual((ucb.costs.total, ebl.costs.card_pay_fee), (D("0"), D("500")))
        self.assertEqual([e.kind for e in ebl.events], ["pay_other"])
        self.assertEqual(sv.free_limit(self.ebl, self.today), D("249500"))

    def test_card_routes_put_the_one_with_room_first(self):
        tiny = Card.objects.create(user=self.me, name="Tiny", limit=D("1000"), statement_day=1, due_day=20, opening_date=self.start)
        routes = sv.card_routes(self.me, self.ucb, D("5000"), self.today)
        self.assertEqual([(r.card, r.enough) for r in routes], [(self.ebl, True), (tiny, False)])
        self.assertEqual(routes[0].fee, D("50"))


class LimitTests(Base):
    def test_free_counts_every_day_after_not_just_today(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("150000"), date=self.today - timedelta(days=10))
        CardEntry.objects.create(card=self.ucb, kind="pay", amount=D("150000"), date=self.today - timedelta(days=2))
        self.assertEqual(sv.free_limit(self.ucb, self.today), D("200000"))
        self.assertEqual(sv.free_limit(self.ucb, self.today - timedelta(days=5)), D("50000"))   # back-dated: before the payment

    def test_a_purchase_over_the_limit_is_refused(self):
        self.qr(self.ucb, "200000")
        r = self.post("spend", self.ucb, amount="1000")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already at its limit")
        self.assertEqual(CardEntry.objects.filter(kind="spend").count(), 0)

    def test_cash_out_counts_its_fee_against_the_limit(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("190000"), date=self.today)
        r = self.post("cash", self.ucb, wallet=self.cash.pk, amount="9900", fee_rate="1.5")
        self.assertContains(r, "Only ৳10,000 is free on UCB")
        r = self.post("cash", self.ucb, wallet=self.cash.pk, amount="9800", fee_rate="1")
        self.assertEqual(r.status_code, 302)

    def test_editing_doesnt_count_the_old_amount(self):
        e = self.qr(self.ucb, "200000")
        form = EntryForm({"card": self.ucb.pk, "merchant": self.shop.pk, "amount": "199000", "fee_rate": "0", "fee": "0",
                          "date": self.today.isoformat()}, user=self.me, kind="merchant", instance=e)
        self.assertTrue(form.is_valid(), form.errors)

    def test_paying_with_a_card_that_has_no_room_is_refused(self):
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=D("290000"), date=self.today)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("50000"), date=self.today)
        r = self.post("pay", self.ucb, source="card", from_card=self.ebl.pk, amount="50000", fee_rate="1")
        self.assertContains(r, "Only ৳10,000 is free on EBL")

    def test_a_card_without_a_limit_takes_anything(self):
        free = Card.objects.create(user=self.me, name="No limit", statement_day=1, due_day=20, opening_date=self.start)
        self.assertIsNone(sv.free_limit(free, self.today))
        self.assertEqual(self.post("spend", free, amount="9999999").status_code, 302)


class FormAndPageTests(Base):
    def test_merchant_entry_through_the_form(self):
        r = self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100000", fee_rate="1.5")
        self.assertRedirects(r, reverse("card_merchant_detail", args=[self.shop.pk]), fetch_redirect_response=False)
        e = CardEntry.objects.get(kind="merchant")
        self.assertEqual((e.fee, e.merchant, e.debt, e.back_from_merchant), (D("1500.00"), self.shop, D("100000"), D("98500")))

    def test_pay_from_another_card_through_the_form(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("20000"), date=self.today)
        r = self.post("pay", self.ucb, source="card", from_card=self.ebl.pk, wallet=self.cash.pk, amount="20000", fee_rate="1")
        self.assertEqual(r.status_code, 302)
        e = CardEntry.objects.get(kind="pay")
        self.assertEqual((e.route, e.from_card, e.wallet, e.fee), ("card", self.ebl, None, D("200.00")))   # the wallet picked before switching is dropped

    def test_pay_by_merchant_through_the_form(self):
        self.qr(self.ucb, "30000")
        r = self.post("pay", self.ebl, source="merchant", merchant=self.shop.pk, amount="30000", fee_rate="2")
        self.assertEqual(r.status_code, 302)
        e = CardEntry.objects.get(kind="pay")
        self.assertEqual((e.route, e.merchant, e.fee, e.wallet), ("merchant", self.shop, D("0"), None))

    def test_form_mistakes_get_plain_messages(self):
        self.assertContains(self.post("pay", self.ucb, source="card", amount="100"), "Pick the card you paid with.")
        self.assertContains(self.post("pay", self.ucb, source="card", from_card=self.ucb.pk, amount="100"), "pay its own bill")
        self.assertContains(self.post("pay", self.ucb, source="merchant", amount="100"), "Pick the merchant who paid it.")
        self.assertContains(self.post("merchant", self.ucb, merchant=self.shop.pk, amount="100", fee="150"), "be more than the amount")

    def test_dropdown_shows_whats_free(self):
        self.qr(self.ucb, "50000")
        r = self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "spend"]))
        self.assertContains(r, "UCB · ৳1,50,000 free")

    def test_money_back_page(self):
        self.qr(self.ucb, "100000", "1500")
        r = self.client.get(reverse("card_return_new") + f"?merchant={self.shop.pk}")
        self.assertEqual(r.context["form"].initial["amount"], D("98500"))
        r = self.client.post(reverse("card_return_new"), {"merchant": self.shop.pk, "wallet": self.cash.pk, "amount": "50000",
                                                          "date": self.today.isoformat()})
        self.assertRedirects(r, reverse("card_merchant_detail", args=[self.shop.pk]), fetch_redirect_response=False)
        self.assertEqual(sv.merchant_owed(self.shop, self.today), D("48500"))

    def test_pages_open(self):
        self.qr(self.ucb, "100000", "1500")
        MerchantReturn.objects.create(merchant=self.shop, wallet=self.cash, amount=D("1000"), date=self.today)
        CardEntry.objects.create(card=self.ucb, kind="pay", route="card", from_card=self.ebl, amount=D("1000"), date=self.today)
        for url in (reverse("card_dashboard"), reverse("card_merchants"), reverse("card_merchant_detail", args=[self.shop.pk]),
                    reverse("card_merchant_add"), reverse("card_merchant_edit", args=[self.shop.pk]), reverse("card_detail", args=[self.ebl.pk]),
                    reverse("card_detail", args=[self.ucb.pk]), reverse("card_records") + f"?card={self.ebl.pk}", reverse("card_guide"),
                    reverse("card_entry_detail", args=[CardEntry.objects.get(kind="pay").pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Merchants owe you")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.ucb.pk])), "Ask them to pay it")

    def test_someone_elses_merchant_is_not_found(self):
        other = User.objects.create_user("other", "o@example.com", PW)
        theirs = Merchant.objects.create(user=other, name="Theirs")
        self.assertEqual(self.client.get(reverse("card_merchant_detail", args=[theirs.pk])).status_code, 404)
        r = self.post("merchant", self.ucb, merchant=theirs.pk, amount="100")
        self.assertEqual(r.status_code, 200)                    # not a choice: refused
        self.assertFalse(CardEntry.objects.exists())

    def test_deleting_a_merchant_can_be_undone(self):
        self.qr(self.ucb, "100000", "1500")
        MerchantReturn.objects.create(merchant=self.shop, wallet=self.cash, amount=D("98500"), date=self.today)
        self.client.post(reverse("card_merchant_delete", args=[self.shop.pk]))
        self.assertFalse(Merchant.objects.exists())
        self.assertEqual(CardEntry.objects.get().merchant, None)        # the card payment stays on the card
        from apps.trash.models import DeletedItem
        from apps.trash.services import restore
        restore(DeletedItem.objects.get())
        self.assertEqual(CardEntry.objects.get().merchant.name, "Rahim Store")
        self.assertEqual(sv.merchant_owed(Merchant.objects.get(), self.today), D("0"))


class NumbersAgreeTests(Base):
    """The same money shows the same everywhere: "free" in a dropdown = "Available" on the card, and a bill paid
    with another card only moves the debt (it isn't new cash, nor money paid back)."""

    def test_free_is_what_the_card_shows_as_available_even_with_an_emi(self):
        from ..models import EmiPlan

        self.qr(self.ebl, "50000")
        EmiPlan.objects.create(card=self.ebl, title="Laptop", amount=D("40000"), months=12, rate=D("18"), start=self.today)
        st = sv.card_state(self.ebl, self.today)
        self.assertEqual(sv.free_limit(self.ebl, self.today), st.available)   # interest still to come isn't on the card yet
        self.assertEqual(st.available, D("250000"))

    def test_card_to_card_is_only_its_fee_on_the_chart(self):
        CardEntry.objects.create(card=self.ucb, kind="pay", route="card", from_card=self.ebl, amount=D("100000"), fee=D("1000"),
                                 date=self.today)
        data = sv.series(sv.states(self.me, self.today), self.today)
        self.assertEqual((data["taken"][-1], data["paid"][-1], data["fees"][-1]), (0.0, 0.0, 1000.0))

    def test_one_cards_records_count_the_bill_it_paid_as_taken_out(self):
        CardEntry.objects.create(card=self.ucb, kind="pay", route="card", from_card=self.ebl, amount=D("100000"), fee=D("1000"),
                                 date=self.today)
        t = self.client.get(reverse("card_records") + f"?card={self.ebl.pk}").context["totals"]
        self.assertEqual((t["taken"], t["paid"], t["costs"]), (D("100000"), D("0"), D("1000")))
        t = self.client.get(reverse("card_records") + f"?card={self.ucb.pk}").context["totals"]
        self.assertEqual((t["taken"], t["paid"]), (D("0"), D("100000")))

    def test_editing_a_payment_shows_the_numbers_without_it(self):
        self.qr(self.ucb, "100000", "1500")
        pay = CardEntry.objects.create(card=self.ebl, kind="pay", route="merchant", merchant=self.shop, amount=D("40000"), date=self.today)
        g = self.client.get(reverse("card_entry_edit", args=[pay.pk])).context["guide"]
        self.assertEqual(g["merchants"][str(self.shop.pk)]["owed"], 98500.0)     # not 58,500: this payment isn't counted twice

    def test_a_card_over_its_limit_says_so(self):
        self.qr(self.ucb, "200000")
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="late", amount=D("500"), date=self.today)
        st = sv.card_state(self.ucb, self.today)
        self.assertEqual((st.over, st.tone), (D("500"), "critical"))
        self.assertContains(self.client.get(reverse("card_detail", args=[self.ucb.pk])), "over its limit")
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "over its limit")
        self.assertEqual(self.client.get(reverse("card_dashboard"), {"part": "all"}).context["available"], D("300000"))   # UCB's −500 doesn't eat EBL's room

    def test_merchant_history_never_shows_a_minus_balance(self):
        self.qr(self.ucb, "1000")
        MerchantReturn.objects.create(merchant=self.shop, wallet=self.cash, amount=D("1500"), date=self.today)
        page = self.client.get(reverse("card_merchant_detail", args=[self.shop.pk]))
        self.assertContains(page, "then you owed them")
        self.assertContains(page, "You owe them")
