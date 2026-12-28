"""A merchant says no, or is late (choice.set_no, views._cant): the next best one for that bill, in one tap — and back. Whoever is
left out, no card ever goes over its limit and no bill is left without a word."""
import random
from datetime import date
from decimal import Decimal as D

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import choice as ch
from .. import plan as pl
from .. import services as sv
from ..models import CardEntry, Merchant
from .test_choice import KARIM, RAHIM, two_cards, way
from .test_plan_cycle import CycleBase
from .test_plan_fuzz import PlanRulesTests, _setup

KEY = "A|2027-01-05"


class OneBillTests(SimpleTestCase):
    ways = [way(KARIM, "1", 2), way(RAHIM, "2", 2)]

    def first(self, **kw):
        p = pl.simulate(two_cards(date(2027, 1, 12), self.ways, **kw), D(0))
        return [(x.kind, x.merchant and x.merchant.name, x.charge) for x in p.bills[0].parts], p

    def test_the_next_best_and_only_for_that_bill(self):
        self.assertEqual(self.first()[0], [("roll", "Karim", D(50506))])
        parts, p = self.first(refused={KEY: {KARIM.pk: "no"}}, backup={KEY: [self.ways[1]]})
        self.assertEqual(parts, [("roll", "Rahim", D(51021))])                                # 51,021 − 2% = 50,000.58
        self.assertEqual({x.merchant.name for b in p.bills[1:] for x in b.parts if x.kind == "roll"}, {"Karim"})
        self.assertEqual([(r["m"].name, r["why"], r["key"]) for r in self.refusals(p)], [("Karim", "no", KEY)])

    def refusals(self, p):
        p.setup.board = [ch.Option(KARIM, D(1), 2), ch.Option(RAHIM, D(2), 2)]
        return pl.refusals(p)

    def test_nobody_else(self):
        parts, p = self.first(refused={KEY: {1: "no", 2: "no"}}, backup={KEY: []})
        self.assertEqual([k for k, *_x in parts], ["short"])
        self.assertEqual(p.bills[0].short, D(50000))


class EveryRuleTests(SimpleTestCase):
    def test_random(self):
        used = refused = 0
        for seed in range(160):
            rnd = random.Random(seed)
            s = _setup(rnd, date(2026, rnd.randint(1, 12), rnd.randint(1, 28)))
            opts = [ch.Option(Merchant(pk=k, name=f"W{k}"), D(rnd.choice(["0", "1", "1.5", "2", "2.5"])), rnd.choice([2, 2, 3, 5, 9])) for k in range(20, 20 + rnd.randint(1, 4))]
            opts += [ch.Option(m, D(rnd.choice(["1", "2"])), 2) for m, _a, _c in s.merchants if m.pk not in {o.merchant.pk for o in opts}]
            through = [pl._way(o) for o in ch.useful(opts)]
            s.ways = {pk: [*through, *(w for w in ws if w.route == "card")] for pk, ws in s.ways.items()}
            s.board, s.way, s.lead = ch.order(opts), through[0], through[0].lead
            data = {}
            for b in s.bills:
                for o in opts:
                    if rnd.random() < 0.35:
                        data = ch.set_no(data, [ch.via_key(b.card, b.date)], o.merchant.name, rnd.choice(["no", "late"]), date(2025, 1, 1))
            s.refused, s.backup = pl._refused(data, s.board)
            monthly = D(rnd.choice([0, 10000, 40000]))
            rules = PlanRulesTests()
            rules.check_day = lambda b, setup, where: self.assertTrue(setup.today <= b.pay_on <= max(setup.today, b.due), where)
            with self.subTest(seed=seed):
                rules.check(s, monthly)                                                       # the limits, the sums, the dates
                for b in pl.simulate(s, monthly).bills:
                    out = s.refused.get(ch.via_key(b.card, b.date), {})
                    refused += len(out)
                    for x in b.parts:
                        if x.kind == "roll" and x.route == "merchant":
                            self.assertNotIn(x.merchant.pk, out)
                            used += bool(out)
                        if x.kind == "merchant":
                            self.assertNotEqual(out.get(x.merchant.pk), "late")
        self.assertGreater(used, 40)
        self.assertGreater(refused, 150)


class SetNoTests(SimpleTestCase):
    today = date(2026, 12, 26)

    def test_in_and_out(self):
        d = ch.set_no({"monthly": "5", "via": {"A|2027-01-05": "Karim", "B|2027-01-05": "Karim"}}, ["A|2027-01-05"], "Karim", "no", self.today)
        self.assertEqual(d["no"], {"A|2027-01-05": {"Karim": "no"}})
        self.assertEqual(d["via"], {"B|2027-01-05": "Karim"})                                 # your own pick of them for it goes
        d = ch.set_no(d, ["A|2027-01-05"], "Rahim", "late", self.today)
        self.assertEqual(ch.no_from(d), {"A|2027-01-05": {"Karim": "no", "Rahim": "late"}})
        d = ch.set_no(ch.set_no(d, ["A|2027-01-05"], "Karim", "", self.today), ["A|2027-01-05"], "Rahim", "", self.today)
        self.assertEqual((d["no"], d["monthly"]), ({}, "5"))

    def test_old_ones_go_and_rubbish_is_nothing(self):
        d = ch.set_no({"no": {"A|2026-01-05": {"K": "no"}}}, ["A|2027-01-05"], "K", "no", self.today)
        self.assertEqual(list(d["no"]), ["A|2027-01-05"])
        for bad in (None, {}, {"no": 5}, {"no": {"a": 3, "b": {"K": "maybe", "L": 4}}}):
            self.assertEqual(ch.no_from(bad), {})


class PageTests(CycleBase):
    """The City bill of ৳2,13,198 (due 25 Dec): ৳30,000 of your own and the rest through Rahim, 1.5%. Karim takes 2%."""

    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(self.today)
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D(2))
        self.key = "City Amex|2026-12-05"

    def say(self, action="cant", why="no", merchant=None, key=None, follow=True, **more):
        return self.client.post(reverse("card_plan"), {"action": action, "why": why, "merchant": (merchant or self.rahim).pk, "key": key or self.key, **more}, follow=follow)

    def through(self):
        b = next(b for b in self.plan().bills if ch.via_key(b.card, b.date) == self.key)
        return [(x.merchant.name, x.charge) for x in b.parts if x.kind == "roll"], b

    def test_one_tap_and_back(self):
        rows, b = self.through()
        self.assertEqual({m for m, _c in rows}, {"Rahim"})
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "Rahim can't? Use the next best")
        self.assertNotContains(page, "Left out this time")
        r = self.say()
        self.assertContains(r, "Moved: the plan now pays the City Amex bill with")
        self.assertContains(r, "Left out this time")
        self.assertContains(r, "Karim can't? Use the next best")
        rows, b = self.through()
        self.assertEqual(({m for m, _c in rows}, b.short), ({"Karim"}, 0))
        # each payment: what reaches the bill after 2%
        for x in (x for x in b.parts if x.kind == "roll"):
            self.assertGreaterEqual(x.charge * D("0.98"), x.amount - D("0.01"))
        others = {x.merchant.name for o in self.plan().bills if o.date != b.date for x in o.parts if x.kind == "roll"}
        self.assertEqual(others, {"Rahim"})                                                   # the next bills are Rahim's again
        for name in ("card_today", "card_dashboard"):
            self.assertEqual(self.client.get(reverse(name), {"part": "all"}).status_code, 200)
        r = self.say("can")
        self.assertContains(r, "Done: the plan can use Rahim for this bill again.")
        self.assertNotContains(r, "Left out this time")
        self.assertEqual({m for m, _c in self.through()[0]}, {"Rahim"})

    def test_everyone_says_no(self):
        self.say()
        r = self.say(merchant=self.karim)
        self.assertContains(r, "Nobody else can do all of it in time")
        rows, b = self.through()
        self.assertEqual(rows, [])
        self.assertGreater(b.short, 0)

    def test_the_why_box_says_it(self):
        Merchant.objects.create(user=self.me, name="Salam", fee_rate=D("2.5"))
        self.say()
        self.assertContains(self.client.get(reverse("card_plan")), "but can&#x27;t do it this time.")

    def test_a_late_merchants_money_is_not_waited_for(self):
        """Rahim still has ৳1,00,000 of yours: the plan has him pay the City bill with it. He's late, so it goes another way."""
        CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.rahim, amount=D(100000), fee=D(0), date=date(2026, 12, 10), for_card=self.city) if hasattr(CardEntry, "for_card") else \
            CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.rahim, amount=D(100000), fee=D(0), date=date(2026, 12, 10))
        b = self.through()[1]
        self.assertGreater(b.from_merchants, 0)
        self.assertContains(self.client.get(reverse("card_plan")), "Rahim is late? Pay it another way")
        r = self.say(why="late")
        self.assertContains(r, "Count on it again")
        b = self.through()[1]
        self.assertEqual([x for x in b.parts if x.kind == "merchant"], [])
        self.say("can")
        self.assertGreater(self.through()[1].from_merchants, 0)

    def test_what_makes_no_sense_changes_nothing(self):
        from django.contrib.auth.models import User

        other = Merchant.objects.create(user=User.objects.create_user("o", password="x"), name="Not mine")
        for kw in ({"merchant": other}, {"key": "Nobody|2026-12-05"}, {"key": "City Amex|x"}, {"key": "City Amex"}):
            self.assertContains(self.say(**kw), "That step has changed. Look at the plan again.")
        self.client.post(reverse("card_plan"), {"action": "cant", "merchant": "x'"})
        self.assertFalse(ch.no_from(UserProfile.objects.get(user=self.me).card_plan))
        self.assertEqual(self.say(next="https://evil.example/", follow=False).url, reverse("card_plan") + "#glance")

    def test_never_over_a_limit(self):
        self.say()
        for st in sv.states(self.me, self.now):
            self.assertGreaterEqual(st.card.limit, 0)
        rooms = {c.pk: r for c, r in ((c, pl.prepare(self.me, self.now).rooms[c.pk]) for c in (self.city, self.ebl, self.ucb))}
        b = self.through()[1]
        for pk in rooms:
            self.assertLessEqual(sum(x.charge for x in b.parts if x.kind == "roll" and x.card.pk == pk), rooms[pk])
