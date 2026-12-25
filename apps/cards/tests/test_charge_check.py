"""The monthly check: what the banks and wallets really took, against the records and the saved charges (charge_check.py)."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from unittest import mock

from django.urls import reverse
from django.utils import timezone

from apps.wallets.models import Transfer

from .. import alerts as al
from .. import charge_check as cc
from .. import charges as ch
from ..models import Card, CardEntry, ChargeCheck, MoveFee
from .test_charges import Base
from .test_plan_wallets import admin


class Check(Base):
    def setUp(self):
        super().setUp()
        self.month = (self.today.replace(day=1) - timedelta(days=1)).replace(day=1)
        self.day = self.month + timedelta(days=9)
        self.url = reverse("card_charge_check")
        self.old(self.rule(self.bkash, "in", self.ebl, rate="1.5"))
        self.old(self.rule(self.bkash, "bill", rate="1"))

    def old(self, rule):
        """Saved long ago."""
        MoveFee.objects.filter(pk=rule.pk).update(updated_at=timezone.now() - timedelta(days=200))
        return rule

    def lines(self):
        return {x.key: x for x in cc.lines(self.me, self.month)}

    def line(self, wallet, way, bank=None):
        return self.lines()[f"{wallet.pk}-{way}-{bank.pk if bank else 0}"]

    def post(self, action, line=None, **kw):
        return self.client.post(self.url, {"month": f"{self.month:%Y-%m}", "action": action, "line": line.key if line else "", **kw}, follow=True)


class Lines(Check):
    def test_one_for_each_way_money_moved(self):
        self.cash(self.card, self.bkash, "10000", self.day, fee=D("150"))
        self.cash(self.card, self.bkash, "20000", self.day, fee=D("300"))
        self.cash(self.card2, self.nagad, "5000", self.day, fee=D("90"), fee_rate=D("1.8"))
        self.pay(self.card, self.bkash, "8000", self.day, fee=D("80"))
        self.pay(self.card2, self.bkash, "2000", self.day, fee=D("20"))
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.bank, amount=D("3000"), fee=D("40"), date=self.day)
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.nagad, amount=D("3000"), fee=D("5"), date=self.day)      # between wallets: not here
        self.cash(self.card, self.bkash, "999", self.month - timedelta(days=1))                                                              # another month
        got = [(x.title, x.moved, x.recorded, x.should) for x in cc.lines(self.me, self.month)]
        self.assertEqual(got, [("EBL → bKash", D("30000"), D("450"), D("450.00")), ("UCB → Nagad", D("5000"), D("90"), None),
                               ("bKash → card bills", D("10000"), D("100"), D("100.00")), ("bKash → bank account", D("3000"), D("40"), None)])

    def test_the_months_free_part_counts_in_order(self):
        MoveFee.objects.filter(way="bill").update(free_upto=D("25000"), rate=D("1"))
        self.pay(self.card, self.bkash, "20000", self.day)
        self.pay(self.card, self.bkash, "10000", self.day + timedelta(days=1), fee=D("50"))
        x = self.line(self.bkash, "bill")
        self.assertEqual([m.should for m in x.moves], [D("0"), D("50.00")])

    def test_somebody_elses_arent_here(self):
        c = Card.objects.create(user=self.other, name="Theirs", limit=D("1000"), statement_day=1, due_day=20)
        CardEntry.objects.create(card=c, kind="cash", wallet=self.bkash, amount=D("100"), date=self.day)
        self.assertEqual(self.lines(), {})
        self.assertContains(self.client.get(self.url), "Nothing to check this month")


class Answers(Check):
    def setUp(self):
        super().setUp()
        for n, fee in ((10000, 150), (20000, 300)):
            self.cash(self.card, self.bkash, str(n), self.day, fee=D(fee), fee_rate=D("1.5"))

    def test_it_matches(self):
        self.post("match", self.line(self.bkash, "in", self.ebl))
        x = self.line(self.bkash, "in", self.ebl)
        self.assertEqual((x.took, x.state), (D("450"), "ok"))
        self.assertContains(self.client.get(self.url), "All checked, and it all matches")
        self.post("clear", x)
        self.assertFalse(ChargeCheck.objects.exists())

    def test_everything_matches_in_one_tap(self):
        self.pay(self.card, self.bkash, "8000", self.day, fee=D("80"))
        r = self.post("all")
        self.assertContains(r, "2 marked as right.")
        self.assertEqual({x.state for x in self.lines().values()}, {"ok"})

    def test_more_was_taken_the_records_and_the_charge_are_put_right(self):
        r = self.post("took", self.line(self.bkash, "in", self.ebl), took="৳540")
        x = self.line(self.bkash, "in", self.ebl)
        self.assertEqual((x.state, x.more, x.rate), ("records", D("90"), D("1.80")))
        self.assertIn("I sent ৳30,000 from my EBL credit card to bKash, in 2 goes.", x.ask_text)
        self.assertIn("By the rate I know (1.5%) it should be ৳450. Please tell me why ৳90 more was taken", x.ask_text)
        self.assertContains(r, "Put my records right")
        self.post("fix", x)
        self.assertEqual(list(CardEntry.objects.order_by("amount").values_list("fee", "fee_rate")), [(D("180"), D("1.80")), (D("360"), D("1.80"))])
        self.assertEqual(self.line(self.bkash, "in", self.ebl).state, "charge")
        self.post("rate", x)
        self.assertEqual(MoveFee.objects.get(way="in").rate, D("1.80"))
        self.assertEqual(self.line(self.bkash, "in", self.ebl).state, "ok")
        self.assertEqual(ch.Book(self.me).fee(self.bkash, "in", 10000, card=self.card), D("180.00"))

    def test_the_shares_add_up_to_the_paisa(self):
        self.cash(self.card, self.bkash, "7777", self.day, fee=D("0"))
        x = self.line(self.bkash, "in", self.ebl)
        for took in ("0", "0.01", "100", "333.33", "571.11"):
            got = [f for _o, f in cc.shares(x, D(took))]
            self.assertEqual(sum(got), D(took))
            self.assertGreaterEqual(min(got), 0)

    def test_never_past_the_cards_limit(self):
        from .. import services as sv

        room = sv.card_state(self.card, self.today).available
        Card.objects.filter(pk=self.card.pk).update(limit=self.card.limit - room + 10)              # ৳10 left on it
        self.post("took", self.line(self.bkash, "in", self.ebl), took="600")
        r = self.post("fix", self.line(self.bkash, "in", self.ebl))
        self.assertContains(r, "The records weren&#x27;t changed.")
        self.assertEqual(sum(CardEntry.objects.values_list("fee", flat=True)), D("450"))

    def test_an_amount_that_cant_be_is_refused(self):
        x = self.line(self.bkash, "in", self.ebl)
        for bad in ("", "abc", "-5", "NaN", "30001"):
            self.post("took", x, took=bad)
        self.assertFalse(ChargeCheck.objects.exists())
        self.assertContains(self.post("match"), "isn&#x27;t there any more")

    def test_a_charge_with_more_to_it_opens_its_own_page(self):
        MoveFee.objects.filter(way="in").update(maximum=D("200"))
        x = self.line(self.bkash, "in", self.ebl)
        self.post("took", x, took="350")
        x = self.line(self.bkash, "in", self.ebl)
        self.assertFalse(x.can_save)
        r = self.client.post(self.url, {"month": f"{self.month:%Y-%m}", "action": "rate", "line": x.key})
        self.assertRedirects(r, ch.edit_url(self.bkash, "in", self.ebl.pk), fetch_redirect_response=False)

    def test_a_charge_changed_since_isnt_held_against_them(self):
        MoveFee.objects.filter(way="in").update(rate=D("2"), updated_at=timezone.now())
        self.post("match", self.line(self.bkash, "in", self.ebl))
        x = self.line(self.bkash, "in", self.ebl)
        ChargeCheck.objects.update(checked_at=timezone.now() + timedelta(minutes=1))
        x = self.line(self.bkash, "in", self.ebl)
        self.assertEqual((x.state, x.apart, x.newer), ("ok", True, True))
        self.assertContains(self.client.get(self.url), "would give ৳600 for these")


class Months(Check):
    def test_which_month(self):
        t = date(2026, 12, 25)
        self.assertEqual(cc.month_of("", t), date(2026, 11, 1))
        self.assertEqual(cc.month_of("2026-12", t), date(2026, 12, 1))
        self.assertEqual(cc.month_of("2025-12", t), date(2025, 12, 1))
        for bad in ("2027-01", "2025-11", "x", None, "2026-13"):
            self.assertEqual(cc.month_of(bad, t), date(2026, 11, 1), bad)
        self.assertEqual(cc.month_of(None, date(2027, 1, 31)), date(2026, 12, 1))

    def test_the_reminder(self):
        self.cash(self.card, self.bkash, "10000", self.day, fee=D("150"))
        first = self.today.replace(day=1)

        def said(day):
            return [a for a in al.charge_steps(self.me, day) if a.key.startswith("chargecheck:")]

        with mock.patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(first.year, first.month, 15, 12))):
            self.assertEqual(said(first), [])
            self.assertEqual(len(said(first.replace(day=3))), 1)
            self.assertEqual(said(first.replace(day=13)), [])
            admin(charge_check_day=0)
            self.assertEqual(said(first.replace(day=3)), [])
            admin(charge_check_day=5)
            self.assertEqual(len(said(first.replace(day=5))), 1)
            self.post("all")
            self.assertEqual(said(first.replace(day=5)), [])
