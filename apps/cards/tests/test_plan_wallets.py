"""The pay plan through bKash, Nagad… (plan.Purses): the cheaper way is used, both charges are counted, and neither a
wallet's limits, a card's cash limit nor its credit limit is ever passed."""
import dataclasses
import random
from datetime import date, timedelta
from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import charges as ch
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry, CardNetwork, Merchant, MfsLink, MoveFee
from . import test_plan_fuzz as fz
from .test_charges import Base

ZERO = D(0)


def admin(**kw):
    s = ServerSettings.current()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()


def _purses(rnd, setup):
    """Made-up wallets with made-up charges, limits and cash limits: nothing read from the database."""
    book, wallets, limits = ch.Book(None), [Wallet(pk=i, name=f"W{i}", kind="mobile") for i in range(1, rnd.randint(2, 4))], {}
    book.rules, book._fees, book._last, book._card_rates, book._moved = {}, {}, {}, {}, {}
    pick = lambda *xs: rnd.choice([None, *map(D, xs)])                   # noqa: E731
    for w in wallets:
        for way in ("in", "bill", "bank"):
            if rnd.random() < 0.85:
                least, most = pick("5", "20"), pick("50", "100")
                book.rules[(w.pk, way, None, None)] = MoveFee(
                    wallet=w, way=way, rate=D(rnd.choice(["0", "0.5", "1", "1.49", "1.8"])), fixed=D(rnd.choice([0, 0, 5])), minimum=least,
                    maximum=most, cap_upto=pick("30000", "50000") if most else None, free_upto=pick("10000", "25000"), vat=D(rnd.choice([0, 0, 15])),
                    allowed=rnd.random() < 0.95, interest_now=way == "in" and rnd.random() < 0.1)
        limits[w.pk] = {side: ch.Limit(day_used=D(rnd.choice([0, 20000])), month_used=D(rnd.choice([20000, 120000])), day=D(rnd.choice([0, 50000, 50000])),
                                       month=D(rnd.choice([0, 200000, 300000]))) for side in ("in", "out")}
    cash = {pk: (c.limit / 2, sv.bill_after(c, sv.last_bill(c, setup.today)), D(rnd.choice([0, 15000]))) for pk, c in setup.cards.items() if rnd.random() < 0.5}
    return pl.Purses(wallets, book, limits, setup.today, cash, days=rnd.choice([1, 2, 3, 5]))


class RandomPlans(fz.PlanRulesTests):
    test_many_random_setups = None                       # run in its own file

    def test_random_setups_through_wallets(self):
        steps = split = 0
        for seed in range(300):
            rnd = random.Random(seed)
            today = date(2026, rnd.randint(1, 12), rnd.randint(1, 28))
            setup = fz._setup(rnd, today)
            setup.purses, setup.healthy = _purses(rnd, setup), rnd.random() < 0.3
            setup.levels = {pk: (c.limit, c.limit * 3 / 10, 30) for pk, c in setup.cards.items()} if setup.healthy else {}
            with self.subTest(seed=seed):
                p = self.check(setup, D(rnd.choice([0, 5000, 20000, 50000])))
                steps += len(p.through)
                split += sum(1 for x in p.through if x.piece)
                self.limits_hold(setup, p)
        self.assertGreater(steps, 500)                   # it's really used
        self.assertGreater(split, 40)                    # …and over some days

    def limits_hold(self, setup, p):
        purse, went = setup.purses, {}
        for b in p.bills:
            for x in b.parts:
                if x.route != "wallet":
                    continue
                rule = purse.book.rules[(x.wallet.pk, "in", None, None)]
                self.assertTrue(rule.allowed and not rule.interest_now)
                for key, a in (((x.wallet.pk, "in", x.on), x.sent), ((x.wallet.pk, "in", pl.month_key(x.on)), x.sent), ((x.wallet.pk, "out", x.on), x.amount),
                               ((x.wallet.pk, "out", pl.month_key(x.on)), x.amount), (("cash", x.card.pk, sv.bill_for(x.card, x.on)), x.charge)):
                    went[key] = went.get(key, ZERO) + a
                self.assertTrue(setup.today <= x.start <= x.on < max(b.due, x.on + timedelta(days=1)) and sv.bill_for(x.card, x.start) == sv.bill_for(x.card, x.on))
                for key, a in ((("first", x.wallet.pk, "in", x.start), x.sent), (("first", x.wallet.pk, "out", x.start), x.amount)):
                    went[key] = went.get(key, ZERO) + a          # each on the first day it's open
        for key, total in went.items():
            if key[0] == "first":
                lim = purse.limits[key[1]][key[2]]
                self.assertTrue(not lim.day or total + (lim.day_used if key[3] == setup.today else ZERO) <= lim.day, key)
                continue
            a, side, when = key
            if a == "cash":
                if side in purse.cash:
                    most, nxt, used = purse.cash[side]
                    self.assertLessEqual(total + (used if when == nxt else ZERO), most)
                continue
            lim = purse.limits[a][side]
            if isinstance(when, date):
                self.assertTrue(not lim.day or total + (lim.day_used if when == setup.today else ZERO) <= lim.day, (a, side, when))
            else:
                self.assertTrue(not lim.month or total + (lim.month_used if when == pl.month_key(setup.today) else ZERO) <= lim.month, (a, side, when))


class PlanBase(Base):
    """EBL owes a bill of ৳40,000; UCB is empty. Rahim takes 2%."""

    def setUp(self):
        super().setUp()
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("2"))
        s = sv.last_bill(self.card, self.today)
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("40000"), date=s - timedelta(days=5))
        self.profile, _ = UserProfile.objects.get_or_create(user=self.me)

    def plan(self):
        self.profile.refresh_from_db()
        return pl.simulate(pl.prepare(self.me, self.today), *pl.saved(self.profile, self.today))

    def roll(self, p=None):
        return next(x for b in (p or self.plan()).bills for x in b.parts if x.kind == "roll")


class CheaperWay(PlanBase):
    def test_unknown_charges_change_nothing(self):
        self.assertEqual(self.roll().route, "merchant")
        self.rule(self.bkash, "in", self.ucb, rate="0.5")                     # only one half is known
        self.assertEqual(self.roll().route, "merchant")

    def test_the_cheaper_wallet_is_used_with_both_charges(self):
        self.rule(self.bkash, "in", self.ucb, rate="0.5")
        self.rule(self.bkash, "bill", rate="1", maximum="100")
        x = self.roll()
        # ৳40,000 for the bill + ৳100 = ৳40,100 sent; 0.5% of it goes on the card with it
        self.assertEqual((x.route, x.wallet, x.out, x.sent, x.fee_out, x.fee_in, x.charge, x.cut),
                         ("wallet", self.bkash, "mfs_bill", D("40100"), D("100.00"), D("200.50"), D("40300.50"), D("300.50")))
        self.rahim.fee_rate = D("0.5")
        self.rahim.save()
        self.assertEqual(self.roll().route, "merchant")                       # cheaper again

    def test_interest_from_the_first_day_and_the_switch(self):
        r = self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="0")
        self.assertEqual(self.roll().route, "wallet")
        self.client.post(reverse("card_plan"), {"action": "wallets", "on": "0"})
        self.assertEqual(self.roll().route, "merchant")
        self.assertContains(self.client.get(reverse("card_plan")), "Turn it on")
        self.client.post(reverse("card_plan"), {"action": "wallets", "on": "1"})
        self.assertEqual(self.roll().route, "wallet")
        MoveFee.objects.filter(pk=r.pk).update(interest_now=True)
        self.assertEqual(self.roll().route, "merchant")

    def test_a_day_limit_sends_the_rest_another_way(self):
        admin(mfs_day_limit=25000)
        self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="0")
        admin(split_days=1)
        got = [(x.route, x.amount) for x in self.plan().bills[0].parts]
        self.assertEqual(got, [("wallet", D("25000")), ("merchant", D("15000"))])

    def test_not_today_when_todays_limit_is_nearly_used(self):
        self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="0")
        purse = pl.prepare(self.me, self.today).purses
        on, day1 = self.today + timedelta(days=3), self.today + timedelta(days=1)
        self.assertEqual(purse.opens(self.bkash, self.card2, D("30000"), D("30000"), self.today, on), self.today)
        self.cash(self.card2, self.bkash, "30000")
        purse = pl.prepare(self.me, self.today).purses
        self.assertEqual(purse.opens(self.bkash, self.card2, D("20000"), D("20000"), self.today, on), self.today)
        self.assertEqual(purse.opens(self.bkash, self.card2, D("30000"), D("30000"), self.today, on), day1)
        self.assertEqual(purse.opens(self.bkash, self.card2, D("30000"), D("30000"), self.today, self.today), self.today)
        nxt = (self.today.replace(day=1) + timedelta(days=40)).replace(day=4)
        admin(mfs_month_limit=50000)
        purse = pl.prepare(self.me, self.today).purses
        self.assertEqual(purse.opens(self.bkash, self.card2, D("30000"), D("30000"), self.today, nxt), nxt.replace(day=1))

    def test_the_cards_own_cash_limit(self):
        Card.objects.filter(pk=self.card2.pk).update(cash_limit=D("10000"))
        self.rule(self.bkash, "in", self.ucb, rate="1")
        self.rule(self.bkash, "bill", rate="0")
        x = self.roll()
        self.assertEqual(x.route, "wallet")
        self.assertLessEqual(x.charge, D("10000"))
        self.assertGreater(x.charge, D("9990"))

    def test_every_page_and_message_says_it(self):
        self.rule(self.bkash, "in", self.ucb, rate="0")
        self.rule(self.bkash, "bill", rate="0")
        self.assertContains(self.client.get(reverse("card_plan")), "to bKash")
        for url in (reverse("card_today"), reverse("card_dashboard"), reverse("card_plan"), reverse("card_dates")):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        p = self.plan()
        g = next(g for m in p.months for g in m.glance if g.kind == "roll")
        got = al.plan_steps(self.me, g.on, sv.states(self.me, g.on), sv.merchant_rows(self.me, g.on), dataclasses.replace(p, today=g.on))
        a = next(a for a in got if a.key.startswith("plan:"))
        self.assertIn("bKash", a.title)
        self.assertIn("paycard=", a.action_url)

    def test_the_two_halves_are_recorded_one_after_the_other(self):
        self.rule(self.bkash, "in", self.ucb, rate="0.5")
        self.rule(self.bkash, "bill", rate="0")
        p = self.plan()
        b, x = next((b, x) for b in p.bills for x in b.parts if x.kind == "roll")
        url = pl.wallet_done(b, x, reverse("card_plan"))
        r = self.client.get(url)
        self.assertContains(r, "Pay the EBL Visa bill")
        self.assertNotContains(r, 'name="another"')
        r = self.client.post(url, {"card": self.card2.pk, "wallet": self.bkash.pk, "amount": f"{x.sent:f}", "fee_rate": "0.5", "fee": f"{x.fee_in:f}",
                                   "date": self.today.isoformat(), "next": reverse("card_plan")})
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.assertIn(f"/cards/{self.card.pk}/record/pay/?wallet={self.bkash.pk}&route=mfs_bill&amount=40000", r.url)
        r2 = self.client.get(r.url)
        self.assertEqual(r2.context["steps"], {"n": 2})
        r = self.client.post(r.url, {"card": self.card.pk, "source": "wallet", "wallet": self.bkash.pk, "route": "mfs_bill", "amount": "40000", "fee": "0",
                                     "date": self.today.isoformat(), "next": reverse("card_plan")})
        self.assertRedirects(r, reverse("card_plan"))
        self.assertIsNone(sv.card_state(self.card, self.today).to_pay)

    def test_own_money_says_where_from(self):
        self.profile.card_plan = {"monthly": "50000"}
        self.profile.save()
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=D("90000"))
        self.assertContains(self.client.get(reverse("card_plan")), "From City account there's no charge.")

class TypeOfCard(Base):
    def setUp(self):
        super().setUp()
        self.amex, self.visa = (CardNetwork.objects.create(user=self.me, name=n) for n in ("Amex", "Visa"))
        Card.objects.filter(pk=self.card.pk).update(network=self.visa)
        Card.objects.filter(pk=self.card2.pk).update(network=self.amex, bank=self.ebl)
        self.card.refresh_from_db()
        self.card2.refresh_from_db()

    def rate(self, card, way="in"):
        return ch.Book(self.me).charge(self.bkash, way, card).rate

    def test_the_most_exact_one_holds(self):
        self.rule(self.bkash, "in", rate="3")
        self.assertEqual(self.rate(self.card2), D("3"))
        self.rule(self.bkash, "in", network=self.amex, rate="2.5")
        self.assertEqual((self.rate(self.card2), self.rate(self.card)), (D("2.5"), D("3")))
        self.rule(self.bkash, "in", self.ebl, rate="1")
        self.assertEqual((self.rate(self.card2), self.rate(self.card)), (D("1"), D("1")))
        self.rule(self.bkash, "in", self.ebl, network=self.amex, rate="2")
        self.assertEqual((self.rate(self.card2), self.rate(self.card)), (D("2"), D("1")))
        self.rule(self.bkash, "bank", rate="0.7")
        self.assertEqual(self.rate(self.card2, "bank"), D("0.7"))

    def test_its_own_month(self):
        self.rule(self.bkash, "in", self.ebl, network=self.amex, rate="1", free_upto="10000")
        self.cash(self.card, self.bkash, "8000")                             # a Visa: doesn't use up the Amex's free amount
        self.assertEqual(ch.Book(self.me).fee(self.bkash, "in", D("10000"), self.today, self.card2), ZERO)
        self.cash(self.card2, self.bkash, "4000")
        self.assertEqual(ch.Book(self.me).fee(self.bkash, "in", D("10000"), self.today, self.card2), D("40.00"))

    def test_the_pages(self):
        first = self.rule(self.nagad, "bank", rate="1")
        r = self.client.get(reverse("card_charges"))
        self.assertContains(r, "Not the same for Amex, Visa?")
        first.delete()
        url = ch.edit_url(self.bkash, "in", self.ebl.pk, self.amex.pk)
        self.assertContains(r, url.replace("&", "&amp;"))
        self.assertContains(self.client.get(url), "EBL Amex card → bKash")
        self.client.post(url, {"allowed": "on", "rate": "2", "also": [f"w{self.nagad.pk}"]})
        self.assertEqual({(m.wallet, m.bank, m.network, m.rate) for m in MoveFee.objects.all()},
                         {(self.bkash, self.ebl, self.amex, D("2.00")), (self.nagad, self.ebl, self.amex, D("2.00"))})
        self.client.post(url, {"allowed": "on", "rate": "1.5"})
        self.assertEqual(MoveFee.objects.count(), 2)                         # changed, not a second one
        self.assertContains(self.client.get(reverse("card_charges")), "Amex → bKash: <b>1.5%</b>")
        self.client.post(ch.edit_url(self.bkash, "bill", None, self.amex.pk), {"allowed": "on", "rate": "0.5"})
        self.assertEqual((self.rate(self.card2, "bill"), self.rate(self.card, "bill")), (D("0.5"), ZERO))
        other = CardNetwork.objects.create(user=self.other, name="Amex")
        self.assertEqual(self.client.get(ch.edit_url(self.bkash, "in", self.ebl.pk, other.pk)).status_code, 404)

    def test_remember_keeps_the_one_that_held(self):
        self.rule(self.bkash, "in", self.ebl, rate="1")
        self.rule(self.bkash, "in", self.ebl, network=self.amex, rate="2")
        self.post("cash", self.card2, wallet=self.bkash.pk, amount="10000", fee_rate="2.2", fee="220", remember="1")
        self.assertEqual({(m.network, m.rate) for m in MoveFee.objects.all()}, {(None, D("1.00")), (self.amex, D("2.20"))})

    def post(self, kind, card, **data):
        r = self.client.post(reverse("card_entry_add", args=[card.pk, kind]), {"card": card.pk, "date": self.today.isoformat(), **data})
        self.assertEqual(r.status_code, 302)


class JustLinked(Base):
    def test_the_first_day(self):
        url = reverse("card_mfs_link", args=[self.bkash.pk])
        self.client.post(url, {"card": self.card.pk})
        st = ch.new_links(self.me)[(self.card.pk, self.bkash.pk)]
        self.assertEqual((st.limit, st.left), (D("500"), D("500")))
        self.cash(self.card, self.bkash, "300")
        self.assertEqual(ch.new_links(self.me)[(self.card.pk, self.bkash.pk)].left, D("200"))
        self.assertContains(self.client.get(reverse("card_mfs_detail", args=[self.bkash.pk])), "more can go until")
        g = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]
        self.assertEqual(g["links"][str(self.card.pk)][str(self.bkash.pk)]["used"], 300.0)
        self.assertEqual(ch.opened_links(self.me), [])
        MfsLink.objects.update(linked_at=timezone.now() - timedelta(hours=25))
        self.assertEqual(ch.new_links(self.me), {})
        self.assertIn("full amount can go now", " ".join(a.title for a in al.charge_steps(self.me, self.today)))
        MfsLink.objects.update(linked_at=timezone.now() - timedelta(hours=49))
        self.assertEqual(al.charge_steps(self.me, self.today), [])
        self.client.post(url, {"card": self.card.pk, "action": "remove"})
        self.assertFalse(MfsLink.objects.exists())

    def test_ticked_on_the_form(self):
        g = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]
        self.assertEqual((g["pairs"], g["linkLimit"]), ([], 500.0))
        self.client.post(reverse("card_entry_add", args=[self.card.pk, "cash"]), {
            "card": self.card.pk, "wallet": self.bkash.pk, "amount": "400", "date": self.today.isoformat(), "just_linked": "1"})
        self.assertEqual(MfsLink.objects.get().card, self.card)
        g = self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]
        self.assertEqual(g["pairs"], [f"{self.card.pk}-{self.bkash.pk}"])

    def test_times_and_other_people(self):
        url = reverse("card_mfs_link", args=[self.bkash.pk])
        for at in ("nonsense", (timezone.localtime() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")):
            self.client.post(url, {"card": self.card.pk, "at": at})
        self.assertFalse(MfsLink.objects.exists())
        at = timezone.localtime() - timedelta(hours=30)
        self.client.post(url, {"card": self.card.pk, "at": at.strftime("%Y-%m-%dT%H:%M")})
        self.assertEqual(ch.new_links(self.me), {})
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(url, {"card": self.card.pk}).status_code, 404)

    def test_the_admin_can_turn_it_off(self):
        admin(mfs_link_hours=0)
        MfsLink.objects.create(card=self.card, wallet=self.bkash, linked_at=timezone.now())
        self.assertEqual((ch.new_links(self.me), ch.opened_links(self.me)), ({}, []))
        self.assertEqual(self.client.get(reverse("card_entry_add", args=[self.card.pk, "cash"])).context["guide"]["linkLimit"], 0)


class Offers(Base):
    def titles(self, day):
        return [a.title for a in al.charge_steps(self.me, day)]

    def test_the_day_it_starts_and_the_day_before_it_ends(self):
        for w in (self.bkash, self.nagad):                                     # the same offer twice: said once
            self.rule(w, "in", self.ebl, rate="1.5", offer_rate="0", offer_from=DAY, offer_until=DAY + timedelta(days=5))
        self.assertEqual(self.titles(DAY - timedelta(days=1)), [])
        (t,) = self.titles(DAY)
        self.assertEqual(t, "EBL → bKash, EBL → Nagad: free from today")
        self.assertEqual(self.titles(DAY + timedelta(days=2)), [])
        self.assertTrue(self.titles(DAY + timedelta(days=4))[0].startswith("Ends tomorrow"))
        self.assertTrue(self.titles(DAY + timedelta(days=5))[0].startswith("Last day"))
        self.assertEqual(self.titles(DAY + timedelta(days=6)), [])

    def test_days_from_the_admin_and_offers_that_arent(self):
        admin(offer_end_days=3)
        self.rule(self.bkash, "in", self.ebl, rate="1.5", offer_rate="0.5", offer_until=DAY + timedelta(days=3))
        self.rule(self.nagad, "in", self.ebl, rate="1", offer_rate="1", offer_until=DAY + timedelta(days=3))        # not cheaper
        (a,) = al.charge_steps(self.me, DAY)
        self.assertIn("0.5%", a.title)
        self.assertIn("back to 1.5%", a.text)


DAY = date(2026, 12, 20)
