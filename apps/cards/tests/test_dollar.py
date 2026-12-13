"""The dollar part of a dual-currency card: dollars are counted on their own against the dollar limit, and — at the
card's rate — come off the card's taka limit too ($30 at ৳120 takes ৳3,600). Each record keeps its own rate; paying
the dollars back at another rate adds the difference, so nothing is left over in taka once they're paid."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.wallets.models import Wallet

from .. import services as sv
from ..models import Card, CardEntry

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=90)
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="EBL Visa", statement_day=5, due_day=25, limit=D("100000"),
                                        usd_limit=D("500"), usd_rate=D("120"), opening_date=self.start)
        self.bank = Wallet.objects.create(user=self.me, name="City Bank", kind="bank", opening_balance=D("200000"), opening_date=self.start)

    def post(self, kind, card=None, **data):
        data.setdefault("card", (card or self.card).pk)
        data.setdefault("date", self.today.isoformat())
        return self.client.post(reverse("card_entry_add", args=[(card or self.card).pk, kind]), data)

    def spend_usd(self, usd, rate=None, day=None):
        return CardEntry.objects.create(card=self.card, kind="spend", usd=D(usd), usd_rate=D(rate or self.card.usd_rate),
                                        amount=(D(usd) * D(rate or self.card.usd_rate)).quantize(D("0.01")), date=day or self.today)


class SpendInDollarsTests(Base):
    def test_thirty_dollars_at_120_takes_3600_off_the_limit(self):
        r = self.post("spend", currency="usd", usd="30", usd_rate="120", note="Netflix")
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        e = CardEntry.objects.get()
        self.assertEqual((e.amount, e.usd, e.usd_rate), (D("3600.00"), D("30.00"), D("120.00")))
        st = sv.card_state(self.card, self.today)
        self.assertEqual(st.owed, D("3600"))
        self.assertEqual(st.available, D("96400"))
        self.assertEqual((st.usd.owed, st.usd.free, st.usd.booked), (D("30"), D("470"), D("3600")))
        self.assertEqual(st.usd.free_taka, D("56400.00"))

    def test_the_rate_box_left_empty_uses_the_cards_rate(self):
        self.post("spend", currency="usd", usd="12.50")
        e = CardEntry.objects.get()
        self.assertEqual((e.usd_rate, e.amount), (D("120.00"), D("1500.00")))

    def test_each_card_has_its_own_rate(self):
        city = Card.objects.create(user=self.me, name="City Amex", statement_day=10, due_day=28, limit=D("50000"),
                                   usd_limit=D("300"), usd_rate=D("125.50"), opening_date=self.start)
        self.post("spend", card=city, currency="usd", usd="10")
        self.assertEqual(CardEntry.objects.get(card=city).amount, D("1255.00"))

    def test_a_new_rate_doesnt_change_what_was_recorded(self):
        self.spend_usd("30")
        Card.objects.filter(pk=self.card.pk).update(usd_rate=D("130"))
        self.card.refresh_from_db()
        self.assertEqual(sv.card_state(self.card, self.today).owed, D("3600"))
        self.assertEqual(sv.usd_state(self.card, self.today).free, D("470"))

    def test_the_dollar_limit_is_never_crossed(self):
        self.spend_usd("480")
        r = self.post("spend", currency="usd", usd="30")
        self.assertEqual(r.status_code, 200)
        self.assertIn("dollar part", str(r.context["form"].errors["usd"]))
        self.assertIn("$20", str(r.context["form"].errors["usd"]))
        self.assertEqual(CardEntry.objects.count(), 1)
        self.spend_usd("20")
        r = self.post("spend", currency="usd", usd="1")
        self.assertIn("full", str(r.context["form"].errors["usd"]))

    def test_the_cards_taka_limit_holds_the_dollars_back_too(self):
        Card.objects.filter(pk=self.card.pk).update(limit=D("10000"))
        self.card.refresh_from_db()
        self.assertEqual(sv.free_usd(self.card, self.today), D("83.33"))           # ৳10,000 at ৳120: less than the $500 limit
        self.assertTrue(sv.usd_state(self.card, self.today).squeezed)
        r = self.post("spend", currency="usd", usd="100")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Only ৳10,000 is free", str(r.context["form"].errors["usd"]))   # the error is shown by the dollar box
        self.assertFalse(CardEntry.objects.exists())

    def test_taka_spending_counts_against_the_dollars_free(self):
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("94000"), date=self.today)
        self.assertEqual(sv.free_usd(self.card, self.today), D("50"))               # ৳6,000 left: $50 at ৳120

    def test_dollars_need_an_amount_and_a_card_with_a_dollar_part(self):
        r = self.post("spend", currency="usd", usd="")
        self.assertIn("usd", r.context["form"].errors)
        taka_card = Card.objects.create(user=self.me, name="UCB", statement_day=5, due_day=25, limit=D("50000"), opening_date=self.start)
        r = self.post("spend", card=taka_card, currency="usd", usd="10")
        self.assertIn("no dollar part", str(r.context["form"].errors["usd"]))

    def test_in_taka_the_amount_is_still_needed_and_no_dollars_are_saved(self):
        r = self.post("spend", currency="bdt", amount="", usd="30")
        self.assertIn("amount", r.context["form"].errors)
        self.post("spend", currency="bdt", amount="500", usd="30", usd_rate="120")
        e = CardEntry.objects.get()
        self.assertEqual((e.amount, e.usd, e.usd_rate), (D("500.00"), None, None))

    def test_without_a_dual_currency_card_the_form_stays_taka_only(self):
        Card.objects.filter(pk=self.card.pk).update(usd_rate=None, usd_limit=None)
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]))
        self.assertNotIn("currency", r.context["form"].fields)
        self.assertNotContains(r, "In taka or dollars?")
        self.post("spend", amount="700")
        self.assertEqual(CardEntry.objects.get().amount, D("700"))


class PayDollarsTests(Base):
    def test_paid_at_the_same_rate_nothing_is_left(self):
        self.spend_usd("30", day=self.today - timedelta(days=1))
        r = self.post("pay", currency="usd", usd="30", wallet=self.bank.pk, source="wallet")
        self.assertEqual(r.status_code, 302)
        e = CardEntry.objects.get(kind="pay")
        self.assertEqual((e.amount, e.usd), (D("3600.00"), D("30.00")))
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.owed, st.usd.owed, st.costs.fx), (D("0"), D("0"), D("0")))
        self.assertFalse([x for x in st.events if x.kind == "fx"])

    def test_paid_at_a_higher_rate_the_difference_is_a_cost_and_nothing_is_left(self):
        self.spend_usd("30", day=self.today - timedelta(days=1))
        Card.objects.filter(pk=self.card.pk).update(usd_rate=D("122"))           # the bank's rate went up
        self.card.refresh_from_db()
        self.post("pay", currency="usd", usd="30", wallet=self.bank.pk, source="wallet")
        self.assertEqual(CardEntry.objects.get(kind="pay").amount, D("3660.00"))
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.owed, st.usd.owed), (D("0"), D("0")))
        self.assertEqual(st.costs.fx, D("60"))
        fx = next(x for x in st.events if x.kind == "fx")
        self.assertEqual(fx.owed, D("60"))
        self.assertIn("$30 at ৳122", fx.detail)
        self.assertIn("৳120", fx.detail)

    def test_paid_at_a_lower_rate_you_gain_and_nothing_is_left(self):
        self.spend_usd("30", day=self.today - timedelta(days=1))
        self.post("pay", currency="usd", usd="30", usd_rate="118", wallet=self.bank.pk, source="wallet")
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.owed, st.usd.owed, st.costs.fx), (D("0"), D("0"), D("-60")))

    def test_dollars_spent_at_two_rates_come_off_at_their_average(self):
        self.spend_usd("10", rate="120", day=self.today - timedelta(days=3))
        self.spend_usd("10", rate="124", day=self.today - timedelta(days=2))
        self.post("pay", currency="usd", usd="10", usd_rate="122", wallet=self.bank.pk, source="wallet")
        st = sv.card_state(self.card, self.today)
        self.assertEqual(st.usd.owed, D("10"))
        self.assertEqual(st.usd.booked, D("1220"))                               # the other half, at the average
        self.assertEqual(st.owed, D("1220"))
        self.assertEqual(st.costs.fx, D("0"))

    def test_paying_more_dollars_than_owed_leaves_a_credit_at_that_rate(self):
        self.spend_usd("10", day=self.today - timedelta(days=1))
        self.post("pay", currency="usd", usd="15", usd_rate="120", wallet=self.bank.pk, source="wallet")
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.usd.owed, st.owed, st.costs.fx), (D("-5"), D("-600"), D("0")))

    def test_the_wallet_pays_the_taka(self):
        from apps.wallets.services import balances
        self.spend_usd("30", day=self.today - timedelta(days=1))
        self.post("pay", currency="usd", usd="30", usd_rate="122", wallet=self.bank.pk, source="wallet")
        self.assertEqual(balances(self.me)[self.bank.pk], D("200000") - D("3660"))

    def test_a_refund_in_dollars_goes_back_on_the_dollar_part(self):
        self.spend_usd("30", day=self.today - timedelta(days=1))
        self.post("refund", currency="usd", usd="10")
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.usd.owed, st.owed), (D("20"), D("2400")))

    def test_the_bill_shows_its_dollar_part(self):
        s = sv.last_bill(self.card, self.today)
        before = sv.cutoff(self.card, s)
        self.spend_usd("30", day=before)
        self.spend_usd("5", day=before - timedelta(days=40))
        b = sv.card_state(self.card, self.today).bill
        self.assertEqual((b.usd, b.usd_new, b.closing), (D("35"), D("30"), D("4200")))


class CardFormTests(Base):
    def form(self, **extra):
        data = {"name": "Prime Visa", "statement_day": "5", "due_day": "25", "limit": "200000", "bill_covers": "before",
                "color": "blue", "opening_date": self.today.isoformat()}
        data.update(extra)
        return self.client.post(reverse("card_create"), data)

    def test_the_dollar_part_needs_the_rate(self):
        r = self.form(usd_limit="500")
        self.assertIn("usd_rate", r.context["form"].errors)
        r = self.form(usd_opening="20")
        self.assertIn("usd_rate", r.context["form"].errors)

    def test_a_dual_currency_card(self):
        r = self.form(usd_limit="1000", usd_rate="121.75")
        self.assertEqual(r.status_code, 302)
        c = Card.objects.get(name="Prime Visa")
        self.assertEqual((c.usd_limit, c.usd_rate, c.usd_opening, c.has_usd), (D("1000"), D("121.75"), D("0"), True))

    def test_dollars_already_owed_count_from_the_start(self):
        self.form(opening_balance="10000", usd_limit="500", usd_rate="120", usd_opening="50")
        c = Card.objects.get(name="Prime Visa")
        st = sv.card_state(c, self.today)
        self.assertEqual((st.owed, st.usd.owed, st.usd.free), (D("16000"), D("50"), D("450")))
        self.assertIn("$50", st.events[0].detail)

    def test_editing_a_dual_currency_card_opens_its_dollar_part(self):
        groups = self.client.get(reverse("card_edit", args=[self.card.pk])).context["form"].groups()
        usd = next(g for g in groups if g[1][0].name == "usd_limit")
        self.assertTrue(usd[4])
        Card.objects.filter(pk=self.card.pk).update(usd_rate=None, usd_limit=None)
        groups = self.client.get(reverse("card_edit", args=[self.card.pk])).context["form"].groups()
        self.assertFalse(next(g for g in groups if g[1][0].name == "usd_limit")[4])

    def test_the_guide_explains_it(self):
        self.assertContains(self.client.get(reverse("card_guide")), "I bought something online or abroad in dollars")

    def test_a_taka_only_card_stays_as_it_was(self):
        self.form()
        c = Card.objects.get(name="Prime Visa")
        self.assertFalse(c.has_usd)
        self.assertIsNone(sv.card_state(c, self.today).usd)


class PagesTests(Base):
    def test_the_card_page_shows_the_dollar_part(self):
        self.spend_usd("30")
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "Dollar part")
        self.assertContains(r, "$470 free")                    # on the picture of the card
        self.assertContains(r, "$30 of $500 used")
        self.assertContains(r, "Bought in dollars")
        self.assertContains(r, "?currency=usd&amp;usd=30.00")     # "Pay the $30"
        r = self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=records")
        self.assertContains(r, "$30 at ৳120")

    def test_a_taka_card_offers_to_add_its_dollar_part(self):
        Card.objects.filter(pk=self.card.pk).update(usd_rate=None, usd_limit=None)
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertNotContains(r, "cc-usd-card")
        self.assertContains(r, "Convert BDT → USD")
        self.assertContains(r, "Or set a fixed dollar limit")

    def test_the_form_opens_in_dollars_from_the_pay_button(self):
        self.spend_usd("30")
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "pay"]) + "?currency=usd&usd=30")
        self.assertContains(r, "In taka or dollars?")
        g = r.context["guide"]
        self.assertEqual((g["cur"], g["usdAmount"]), ("usd", "30"))
        got = g["usd"][str(self.card.pk)]
        self.assertEqual({k: got[k] for k in ("rate", "owed", "limit", "room", "convert", "move", "fee", "name", "active")},
                         {"rate": 120.0, "owed": 30.0, "limit": 500.0, "room": 470.0, "convert": False, "move": "", "fee": 0.0,
                          "name": self.card.name, "active": True})
        self.assertGreaterEqual(got["days"], 0)

    def test_record_detail_and_record_again(self):
        e = self.spend_usd("30", day=self.today - timedelta(days=1))
        Card.objects.filter(pk=self.card.pk).update(usd_rate=D("122"))
        self.post("pay", currency="usd", usd="30", wallet=self.bank.pk, source="wallet")
        pay = CardEntry.objects.get(kind="pay")
        r = self.client.get(reverse("card_entry_detail", args=[pay.pk]))
        self.assertContains(r, "$30")
        self.assertContains(r, "Dollar rate difference")
        self.assertContains(r, "+৳60")
        r = self.client.get(reverse("card_entry_new", args=["spend"]) + f"?copy={e.pk}")
        self.assertEqual(r.context["guide"]["cur"], "usd")
        self.assertEqual(r.context["guide"]["usdAmount"], "30.00")

    def test_editing_keeps_it_in_dollars(self):
        e = self.spend_usd("30")
        r = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertEqual(r.context["guide"]["cur"], "usd")
        self.client.post(reverse("card_entry_edit", args=[e.pk]), {"card": self.card.pk, "currency": "usd", "usd": "40", "usd_rate": "120",
                                                                 "date": self.today.isoformat()})
        e.refresh_from_db()
        self.assertEqual((e.usd, e.amount), (D("40"), D("4800")))

    def test_the_other_card_pages_still_open(self):
        self.spend_usd("30", day=self.today - timedelta(days=1))
        self.post("pay", currency="usd", usd="30", usd_rate="125", wallet=self.bank.pk, source="wallet")
        for name in ("card_dashboard", "card_records", "card_plan", "card_check", "card_dates"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "Dollar rate difference")       # in the fees
