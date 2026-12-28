"""Card money waiting in a wallet (held.py): sent from a card to bKash, Nagad… and not used yet. The plan uses it
first, never asks for it twice, and doesn't call it your own money."""
import random
from datetime import date, timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from apps.wallets.models import Transfer, Wallet

from .. import alerts as al
from .. import held as hd
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, MerchantReturn, PayRoute
from . import test_plan_fuzz as fz
from .test_plan_wallets import PlanBase

ZERO = D(0)


class Waiting(PlanBase):
    def setUp(self):
        super().setUp()
        self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="1", maximum="100")

    def money(self, day=None):
        return hd.card_money(self.me, day or self.today)

    def test_the_plan_pays_from_it_and_doesnt_ask_again(self):
        self.assertEqual(self.roll().sent, D("40100"))
        self.cash(self.card2, self.bkash, "40100")
        b = next(b for b in self.plan().bills if b.card == self.card and b.current)
        self.assertEqual([(x.kind, x.amount, x.sent, x.fee_out, x.wallet, x.out) for x in b.parts],
                         [("held", D("40000"), D("40100"), D("100.00"), self.bkash, "mfs_bill")])
        self.pay(self.card, self.bkash, "40000", fee=D("100"))
        self.assertEqual(self.money().waiting, {})
        self.assertFalse([x for b in self.plan().bills for x in b.parts if x.kind == "held"])

    def test_it_isnt_your_own_money(self):
        self.profile.card_plan = {"monthly": "30000"}
        self.profile.save()
        self.cash(self.card2, self.bkash, "20000")
        self.pay(self.card, self.bkash, "25000", fee=D("0"))              # 20,000 of it came out of a card
        m = self.money()
        self.assertEqual(m.own(self.today, self.today), D("5000"))
        self.assertEqual(pl.prepare(self.me, self.today).paid_now, D("5000"))
        self.assertEqual(self.plan().months[0].paid, D("5000"))
        states = sv.states(self.me, self.today)
        self.assertEqual(pl.year_journey(self.me, self.today.year, self.today, states).own, D("5000"))

    def test_only_what_the_wallet_still_has(self):
        self.cash(self.card2, self.bkash, "30000")
        Wallet.objects.filter(pk=self.bkash.pk).update(opening_balance=D("-18000"))     # 18,000 spent since
        self.assertEqual(self.money().waiting, {self.bkash.pk: D("12000")})
        Wallet.objects.filter(pk=self.bkash.pk).update(opening_balance=D("-29950"))     # too little to bother with
        self.assertEqual(self.money().waiting, {})

    def test_old_money_was_for_something_else(self):
        old = self.today - timedelta(days=hd.KEEP + 1)
        self.cash(self.card2, self.bkash, "30000", day=old)
        self.assertEqual(self.money().waiting, {})
        self.assertEqual(self.money(old + timedelta(days=hd.KEEP)).waiting, {self.bkash.pk: D("30000")})
        self.pay(self.card, self.bkash, "10000")
        self.assertEqual(self.money().own(self.today, self.today), D("10000"))

    def test_cash_and_what_a_merchant_hands_back_stay_yours(self):
        CardEntry.objects.create(card=self.card2, kind="merchant", merchant=self.rahim, amount=D("20000"), date=self.today)
        MerchantReturn.objects.create(merchant=self.rahim, wallet=self.nagad, amount=D("19700"), date=self.today)
        self.cash(self.card2, self.bank, "10000")
        self.assertEqual(self.money().waiting, {})
        self.pay(self.card, self.bank, "10000", route="direct")
        self.assertEqual(self.money().own(self.today, self.today), D("10000"))

    def test_moved_to_the_bank_first(self):
        self.cash(self.card2, self.nagad, "19700")
        Transfer.objects.create(user=self.me, from_wallet=self.nagad, to_wallet=self.bank, amount=D("15000"), date=self.today)
        self.assertEqual(self.money().waiting, {self.nagad.pk: D("4700"), self.bank.pk: D("15000")})
        b = next(b for b in self.plan().bills if b.card == self.card and b.current)
        got = {x.wallet.name: x for x in b.parts if x.kind == "held"}
        self.assertEqual((got["City account"].amount, got["City account"].out, got["City account"].fee_out), (D("15000"), "direct", 0))
        self.assertFalse(got["Nagad"].sure)                                             # its charge was never set
        self.assertContains(self.client.get(reverse("card_plan")), "its charge isn't set")

    def test_its_for_something_else_and_back(self):
        self.cash(self.card2, self.bkash, "40100")
        url = reverse("card_plan")
        self.assertContains(self.client.get(url), "is waiting in <strong>bKash</strong>")
        r = self.client.post(url, {"action": "aside", "on": "1", "wallet": self.bkash.pk, "next": reverse("card_today")})
        self.assertRedirects(r, reverse("card_today"))
        self.assertEqual(self.money().waiting, {})
        self.assertContains(self.client.get(url), "The card money in bKash is left out")
        self.cash(self.card2, self.bkash, "5000")                                       # what comes later counts
        self.assertEqual(self.money().waiting, {self.bkash.pk: D("5000")})
        self.client.post(url, {"action": "aside", "on": "0", "wallet": self.bkash.pk})
        self.assertEqual(self.money().waiting, {self.bkash.pk: D("45100")})
        theirs = Wallet.objects.create(user=self.other, name="bKash", kind="mobile", opening_date=self.today)
        for bad in (theirs.pk, "x", ""):
            self.assertEqual(self.client.post(url, {"action": "aside", "on": "1", "wallet": bad}).status_code, 302)
        self.assertEqual(self.money().waiting, {self.bkash.pk: D("45100")})

    def test_every_page_and_message_says_it(self):
        self.cash(self.card2, self.bkash, "40100")
        for name in ("card_today", "card_plan", "card_dashboard"):
            self.assertContains(self.client.get(reverse(name), {"part": "all"}), "bKash", msg_prefix=name)
        for name in ("card_dates", "card_check"):
            self.assertEqual(self.client.get(reverse(name), {"part": "all"}).status_code, 200, name)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "of it for your bills")
        states = sv.states(self.me, self.today)
        a = next(a for a in al.plan_steps(self.me, self.today, states, sv.merchant_rows(self.me, self.today)) if a.key.startswith("plan:held:"))
        self.assertIn("waiting in bKash: pay the EBL Visa bill", a.title)
        r = self.client.get(a.action_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(D(str(r.context["form"]["amount"].value())), D("40000"))
        self.profile.card_plan = {"monthly": "1000"}
        self.profile.save()
        self.assertTrue(any("bKash" in x for x in al.plan_digest(self.me, self.today)["lines"]))


class RandomHeld(fz.PlanRulesTests):
    test_many_random_setups = None                       # run in its own file

    def test_random_setups_with_money_waiting(self):
        used = 0
        for seed in range(150):
            rnd = random.Random(seed)
            today = date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
            setup = fz._setup(rnd, today)
            for i in range(1, rnd.randint(2, 4)):
                ways = {pk: [(PayRoute.DIRECT, None, {})] for pk in setup.cards if rnd.random() < 0.8}
                setup.held.append(hd.Purse(Wallet(pk=i, name=f"W{i}"), D(rnd.randint(100, 90000)), ways))
            with self.subTest(seed=seed):
                p = self.check(setup, D(rnd.choice([0, 5000, 20000])))
                for purse in setup.held:
                    parts = [(b, x) for b in p.bills for x in b.parts if x.kind == "held" and x.wallet == purse.wallet]
                    self.assertLessEqual(sum((x.sent for _b, x in parts), ZERO), purse.left)
                    self.assertTrue(all(b.card.pk in purse.ways for b, _x in parts))
                    used += len(parts)
        self.assertGreater(used, 100)

    def test_a_charge_never_takes_more_than_is_there(self):
        from ..charges import Charge
        from ..models import MoveFee

        for rate, least, most in (("1.49", None, None), ("1", "20", "100"), ("0", None, None), ("1.8", "10", None)):
            charge = Charge(D(rate), "rule", MoveFee(rate=D(rate), minimum=D(least) if least else None, maximum=D(most) if most else None))
            for left in (100, 101, 999, 40100, 77777):
                net, fee, _route, sure = hd.Purse(None, D(left), {1: [("mfs_bill", charge, {})]}).pay(1, D(left), D(10 ** 6), timezone.localdate())
                self.assertLessEqual(net + fee, left)
                self.assertGreater(net + fee, left - 5, (rate, left))
                self.assertTrue(sure)
