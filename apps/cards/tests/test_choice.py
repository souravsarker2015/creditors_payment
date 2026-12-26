"""Which merchant for which bill (choice.py): the cheapest who still makes it in time, an often late one paid earlier and passed
over for a small difference, your own pick — and every rule of the plan kept whatever days each merchant needs."""
import random
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile

from .. import choice as ch
from .. import plan as pl
from .. import services as sv
from .. import turnaround as tr
from ..models import Card, CardEntry, Merchant, MerchantReturn
from .test_plan_cycle import CycleBase
from .test_plan_fuzz import PlanRulesTests, _setup
from .test_promise import PromiseBase, at

ZERO = D(0)
RAHIM, KARIM = Merchant(pk=1, name="Rahim"), Merchant(pk=2, name="Karim")


def way(m, rate, lead, extra="0"):
    return pl.Way("merchant", D(rate), m, lead=lead, extra=D(extra))


def two_cards(today, ways, **kw):
    """A bill of ৳50,000 on A due 25 Jan; B (bill day 10, by the 2nd) has the room."""
    a = Card(pk=1, name="A", limit=D(100000), statement_day=5, due_day=25, opening_date=date(2025, 1, 1))
    b = Card(pk=2, name="B", limit=D(100000), statement_day=kw.pop("day", 10), due_day=kw.pop("due", 2), opening_date=date(2025, 1, 1))
    bills = [pl.PlanBill(a, date(2027, 1, 5), date(2027, 1, 25), D(50000), min_due=D(2500), current=True)]
    return pl.Setup(today, {1: a, 2: b}, bills, {1: D(50000), 2: D(100000)}, {1: ways, 2: ways}, [], D(50000), False, [], ways[0], lead=ways[0].lead, **kw)


def first(setup, monthly=0):
    b = pl.simulate(setup, D(monthly)).bills[0]
    return [(p.kind, p.merchant and p.merchant.name, p.on, p.charge, p.tight) for p in b.parts]


class ForOneBillTests(SimpleTestCase):
    """Karim takes 1% but needs 9 days; Rahim takes 2% and needs 2. ৳50,000: 50,505 × 99% = 49,999.95, so 50,506 through Karim;
    51,020 × 98% = 49,999.60, so 51,021 through Rahim."""
    ways = [way(KARIM, "1", 9), way(RAHIM, "2", 2)]

    def test_the_cheapest_while_there_is_time(self):
        self.assertEqual(first(two_cards(date(2027, 1, 12), self.ways)), [("roll", "Karim", date(2027, 1, 16), D(50506), False)])

    def test_the_quicker_one_when_the_cheapest_is_too_late(self):
        self.assertEqual(first(two_cards(date(2027, 1, 17), self.ways)), [("roll", "Rahim", date(2027, 1, 23), D(51021), False)])
        # …too late for both: the quickest of them, today
        self.assertEqual(first(two_cards(date(2027, 1, 24), self.ways)), [("roll", "Rahim", date(2027, 1, 24), D(51021), False)])

    def test_your_own_pick_comes_first(self):
        picks = {ch.via_key(SimpleNamespace(name="A"), date(2027, 1, 5)): self.ways[0]}
        self.assertEqual(first(two_cards(date(2027, 1, 17), self.ways, picks=picks))[0][:3], ("roll", "Karim", date(2027, 1, 17)))
        picks = {ch.via_key(SimpleNamespace(name="A"), date(2027, 1, 5)): self.ways[1]}
        self.assertEqual(first(two_cards(date(2027, 1, 12), self.ways, picks=picks))[0][:3], ("roll", "Rahim", date(2027, 1, 23)))

    def test_often_late_counts_dearer_only_for_choosing(self):
        ways = [way(KARIM, "1", 2, "0.5"), way(RAHIM, "1.4", 2)]
        self.assertEqual(first(two_cards(date(2027, 1, 12), ways))[0][1], "Rahim")
        ways = [way(KARIM, "1", 2, "0.5"), way(RAHIM, "1.6", 2)]
        self.assertEqual(first(two_cards(date(2027, 1, 12), ways)), [("roll", "Karim", date(2027, 1, 23), D(50506), False)])      # the real cut

    def test_too_early_for_any_card_is_done_later_rather_than_not_at_all(self):
        """Only Karim, 9 days. B's bill day is the 18th, by the 8th: paid on the 16th it would be on the bill of 18 Jan, due 8 Feb —
        fine. With B due on the 24th for a bill of the 18th, that comes before A's: only from the 19th on is there time gained."""
        late = two_cards(date(2027, 1, 12), [way(KARIM, "1", 9)], day=18, due=24)
        self.assertEqual(first(late), [("roll", "Karim", date(2027, 1, 23), D(50506), True)])
        self.assertEqual(first(two_cards(date(2027, 1, 12), self.ways, day=18, due=24)), [("roll", "Rahim", date(2027, 1, 23), D(51021), False)])

    def test_useful_leaves_out_who_is_dearer_and_no_quicker(self):
        def o(name, rate, lead):
            return ch.Option(Merchant(name=name), D(rate), lead)
        rows = [o("C", "3", 2), o("A", "1", 9), o("B", "2", 9), o("D", "2.5", 4), o("E", "2.5", 6)]
        self.assertEqual([x.merchant.name for x in ch.useful(rows)], ["A", "D", "C"])


class WholePlanTests(SimpleTestCase):
    """৳2,10,000 on A (bill day 5, by the 20th), B (15 / 30th) and C (25 / 10th) empty, ৳30,000 a month of your own. Quick takes
    1.5% and needs 2 days, Slow 1.2% and 8: paid that early, Slow's money is due back sooner each time — nine swipes, not five."""

    def setup(self, *ways):
        today, start = date(2026, 12, 26), date(2026, 1, 1)
        cards = {k: Card(pk=k, name=n, limit=D(lim), statement_day=s, due_day=d, opening_date=start) for k, n, lim, s, d in ((1, "A", 250000, 5, 20), (2, "B", 250000, 15, 30), (3, "C", 200000, 25, 10))}
        bills = [pl.PlanBill(cards[1], date(2027, 1, 5), date(2027, 1, 20), D(210000))]
        return pl.Setup(today, cards, bills, {1: D(40000), 2: D(250000), 3: D(200000)}, {k: list(ways) for k in cards}, [], D(210000), False, [], ways[0], lead=ways[0].lead)

    def test_the_dearer_one_when_the_whole_plan_costs_less(self):
        quick, slow = way(RAHIM, "1.5", 2), way(KARIM, "1.2", 8)
        p = pl.simulate(self.setup(slow, quick), D(30000))
        rolls = [x for b in p.bills for x in b.parts if x.kind == "roll"]
        # 1,50,000 → 1,52,285 · 1,22,285 → 1,24,148 · 64,148 → 65,125 · 35,125 → 35,660 · 5,660 → 5,747
        self.assertEqual([(x.merchant.name, x.charge) for x in rolls], [("Rahim", D(c)) for c in (152285, 124148, 65125, 35660, 5747)])
        self.assertEqual((p.cost, p.by_day), (D(2285 + 1863 + 977 + 535 + 87), True))
        alone = pl.simulate(self.setup(slow), D(30000))
        self.assertEqual((alone.cost, sum(1 for b in alone.bills for x in b.parts if x.kind == "roll")), (D(8219), 9))
        c = ch.compare(SimpleNamespace(board=[ch.Option(KARIM, D("1.2"), 8), ch.Option(RAHIM, D("1.5"), 2)], today=date(2026, 12, 26), picks={}, refused={}),
                       SimpleNamespace(kind="roll", route="merchant", merchant=RAHIM, items=[(p.bills[0], rolls[0])], amount=D(150000), cut=D(2285), due=date(2027, 1, 20)), p.by_day)
        self.assertEqual(c.why, "Karim would take ৳463 less now, but has to be paid 8 days before: your money is due back sooner, so the whole plan would cost more.")

    def test_the_cheaper_one_when_he_is_as_quick(self):
        p = pl.simulate(self.setup(way(KARIM, "1.2", 2), way(RAHIM, "1.5", 2)), D(30000))
        self.assertEqual({x.merchant.name for b in p.bills for x in b.parts if x.kind == "roll"}, {"Karim"})

    def test_never_dearer_than_one_merchant_alone(self):
        for seed in range(40):
            r = random.Random(seed)
            quick, slow = way(RAHIM, r.choice(["1.5", "2"]), 2), way(KARIM, r.choice(["1", "1.2", "1.4"]), r.choice([5, 8, 10]))
            m = D(r.choice([20000, 30000, 45000]))
            both, a, b = (pl.simulate(self.setup(*w), m) for w in ((slow, quick), (quick,), (slow,)))
            with self.subTest(seed=seed):
                self.assertLessEqual(both.cost, min(a.cost, b.cost))


class EveryRuleTests(SimpleTestCase):
    """Random cards, bills and limits with up to four merchants, each with their own cut and days: the plan's rules hold."""

    def test_random(self):
        seen, tight = set(), 0
        for seed in range(160):
            rnd = random.Random(seed)
            s = _setup(rnd, date(2026, rnd.randint(1, 12), rnd.randint(1, 28)))
            opts = [ch.Option(Merchant(pk=k, name=f"W{k}"), D(rnd.choice(["0", "1", "1.5", "2", "2.5"])), rnd.choice([2, 2, 3, 5, 9, 14]), D(rnd.choice(["0", "0.5"])))
                    for k in range(20, 20 + rnd.randint(1, 4))]
            through = [pl._way(o) for o in ch.useful(opts)]
            s.ways = {pk: [*through, *(w for w in ws if w.route == "card")] for pk, ws in s.ways.items()}
            s.board, s.way, s.lead, s.healthy = ch.order(opts), through[0], through[0].lead, rnd.random() < 0.3
            s.levels = {pk: (c.limit, c.limit * 3 / 10, 30) for pk, c in s.cards.items()} if s.healthy else {}
            if rnd.random() < 0.4 and s.bills:
                b, o = rnd.choice(s.bills), rnd.choice(opts)
                s.picks = {ch.via_key(b.card, b.date): pl._way(o)}
            monthly = D(rnd.choice([0, 10000, 40000]))
            rules = PlanRulesTests()
            rules.check_day = lambda b, setup, where: self.assertTrue(setup.today <= b.pay_on <= max(setup.today, b.due), where)
            with self.subTest(seed=seed):
                rules.check(s, monthly)
                p = pl.simulate(s, monthly)
                quick = min(opts, key=lambda o: o.lead)
                for b in p.bills:
                    for x in b.parts:
                        if x.route != "merchant":
                            continue
                        seen.add(x.merchant.pk)
                        o = next(o for o in opts if o.merchant.pk == x.merchant.pk)
                        self.assertEqual(x.rate, o.rate)
                        if x.tight:
                            tight += 1
                            self.assertEqual(x.on, max(s.today, b.due - timedelta(days=pl.LEAD)))
                        else:
                            self.assertEqual(x.on, max(s.today, b.due - timedelta(days=o.lead)))
                # someone quick on the list is never worse for what can be paid than having only the slow ones
                if quick.lead == pl.LEAD:
                    self.assertTrue(all(x.lead == pl.LEAD or not x.tight for b in p.bills for x in b.parts))
        self.assertEqual(len(seen), 4)
        self.assertGreater(tight, 5)


class WordTests(PromiseBase):
    def word(self, today, data=None):
        rows = sv.merchant_rows(self.me, today, only=self.rahim)
        return ch.words(rows, pl.moment_of(today), None, data).get(self.rahim.pk)

    def paid(self, day, said, back, amount=10000, missed=0):
        e = CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.rahim, amount=D(amount), fee=ZERO, date=day, back_at=at(said.day, 18, month=said.month, year=said.year), back_missed=missed)
        if back:
            MerchantReturn.objects.create(merchant=self.rahim, amount=D(amount), date=back)
        return e

    def test_kept_missed_and_how_late(self):
        d = date(2026, 12, 1)
        for n, late in ((0, 0), (3, 4), (6, 2)):
            day = d + timedelta(days=n * 2)
            self.paid(day, day + timedelta(days=1), day + timedelta(days=1 + late))
        w = self.word(date(2026, 12, 26))
        self.assertEqual((w.kept, w.missed, sorted(w.days), w.pct, w.often, w.safe), (1, 2, [0, 2, 4], 33, True, 4))
        # paid six days before a pay-by date: the usual two, and the four they were late
        self.assertEqual(pl.lead_of(self.rahim.pk, {}, {}, {self.rahim.pk: w}), 6)

    def test_one_slip_among_five_does_not_count(self):
        for n in range(5):
            day = date(2026, 11, 1) + timedelta(days=n * 7)
            self.paid(day, day + timedelta(days=1), day + timedelta(days=1 + (6 if n == 2 else 0)))
        w = self.word(date(2026, 12, 26))
        self.assertEqual((w.kept, w.missed, w.safe, w.often), (4, 1, 0, False))

    def test_money_that_should_be_here_now_counts_at_once(self):
        self.paid(date(2026, 12, 10), date(2026, 12, 12), None)
        w = self.word(date(2026, 12, 26))
        self.assertEqual((w.missed, w.overdue, w.safe), (1, 14, 14))
        self.assertEqual(pl.lead_of(self.rahim.pk, {}, {}, {self.rahim.pk: w}), ch.MOST_LEAD)
        # …not when you let them keep it for a bill
        self.assertIsNone(self.word(date(2026, 12, 26), {"back_held": [["Rahim", "2026-12-10", "2026-12-10"]]}))

    def test_a_few_taka_forgotten_is_not_months_late(self):
        """৳100 of ৳10,000 never came: owed still, but the payment was back that day. ৳300 (3%): not back until the next one makes it up."""
        days = [date(2026, 9, 1), date(2026, 10, 1), date(2026, 11, 1)]
        for d in days:
            self.paid(d, d + timedelta(days=1), d + timedelta(days=1), amount=10000)
        first = MerchantReturn.objects.earliest("date")
        MerchantReturn.objects.filter(pk=first.pk).update(amount=9900)
        rows = sv.merchant_rows(self.me, date(2026, 12, 26), only=self.rahim)
        self.assertEqual(rows[0].owed, D(100))
        self.assertEqual([n for _d, n in tr.taken(rows[0])], [1, 1, 1])
        w = self.word(date(2026, 12, 26))
        self.assertEqual((w.kept, w.missed, w.safe), (3, 0, 0))
        MerchantReturn.objects.filter(pk=first.pk).update(amount=9700)
        rows = sv.merchant_rows(self.me, date(2026, 12, 26), only=self.rahim)
        self.assertEqual([n for _d, n in tr.taken(rows[0])], [31, 32])           # each made up by the next: the last still waits
        w = self.word(date(2026, 12, 26))
        self.assertEqual((w.kept, w.missed, w.overdue), (0, 3, 54))

    def test_long_ago_counts_no_more(self):
        self.paid(date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 20))
        self.assertIsNone(self.word(date(2026, 12, 26)))


class PageTests(CycleBase):
    """Karim, 1%, was 5 days late twice after the time he gave. Rahim, 1.5%, always kept his."""

    def setUp(self):
        super().setUp()
        p = mock.patch("django.utils.timezone.now", return_value=at(self.now.day))          # (CycleBase only sets the day)
        p.start()
        self.addCleanup(p.stop)
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=D(1))
        for m, late in ((self.karim, 5), (self.rahim, 0)):
            for day in (date(2026, 10, 1), date(2026, 11, 1)):
                CardEntry.objects.create(card=self.ebl, kind="merchant", merchant=m, amount=D(1000), fee=ZERO, date=day, back_at=at(2, 18, month=day.month))
                MerchantReturn.objects.create(merchant=m, amount=D(1000), date=day + timedelta(days=1 + late))
        CardEntry.objects.create(card=self.ebl, kind="pay", amount=D(4000), date=date(2026, 11, 20))
        self.take_cash()

    def step(self):
        return next(x for b in self.plan().bills for x in b.parts if x.kind == "roll")

    def test_the_plan_takes_who_keeps_his_word(self):
        """Karim is 7 days (2 + 5), counted 1 + 0.5 = 1.5%: as dear as Rahim, who needs only 2."""
        s = pl.prepare(self.me, self.now)
        self.assertEqual([(o.merchant.name, o.counts, o.lead, o.why, o.often) for o in s.board],
                         [("Rahim", D("1.5"), 2, "", False), ("Karim", D("1.50"), 7, "slow", True)])        # 6 days each time, and a day to pay the bill
        self.assertEqual((self.step().merchant, self.step().charge), (self.rahim, D(185988)))
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "Why Rahim?")
        # through Karim: 185,049 − 1% = 1,83,198.51 → cut 1,851; Rahim keeps 2,790
        self.assertContains(page, "Karim would take ৳939 less, but is often late.")
        self.assertContains(page, "Karim: Usually gives the money back in 6 days. So the plan pays them 7 days before each pay-by date")
        self.assertContains(page, "Often late, so the plan takes another when they cost less than 0.50% more.")
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.karim.pk])), "It pays Karim 7 days before a bill's pay-by date.")
        self.assertContains(self.client.get(reverse("card_check")), "on time 0 of 2")

    def test_money_late_right_now_pays_them_earlier_at_once(self):
        """One payment, 5 days after the time he gave and still not here: no usual days yet, so his word alone moves the step."""
        MerchantReturn.objects.filter(merchant=self.karim).delete()
        CardEntry.objects.filter(merchant=self.karim).delete()
        CardEntry.objects.create(card=self.ebl, kind="merchant", merchant=self.karim, amount=D(1000), fee=ZERO, date=self.now - timedelta(days=6), back_at=at(self.now.day - 5, 0))
        o = next(o for o in pl.prepare(self.me, self.now).board if o.merchant == self.karim)
        self.assertEqual((o.lead, o.why, o.often, o.counts), (7, "word", False, D(1)))
        self.assertContains(self.client.get(reverse("card_plan")), "Karim has been late after the time they gave, so the plan pays them 7 days before each pay-by date instead of 2.")

    def test_with_nothing_counted_for_being_late_he_is_paid_earlier(self):
        ServerSettings.objects.update_or_create(pk=ServerSettings.current().pk, defaults={"late_extra": 0})
        from django.core.cache import cache
        cache.clear()
        x = self.step()
        self.assertEqual((x.merchant, x.on, x.lead), (self.karim, date(2026, 12, 18), 7))      # the City bill is due 25 Dec
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "The cheapest for this bill, and in time.")

    def test_picking_another_for_one_bill_and_back(self):
        key = "City Amex|2026-12-05"
        r = self.client.post(reverse("card_plan"), {"action": "via", "key": key, "merchant": self.karim.pk}, follow=True)
        self.assertContains(r, "Done: Karim for this bill.")
        rolls = [x for b in self.plan().bills for x in b.parts if x.kind == "roll"]
        self.assertEqual((rolls[0].merchant, rolls[0].charge, rolls[1].merchant), (self.karim, D(185049), self.rahim))       # only this bill
        self.assertContains(r, "Your pick")
        self.assertEqual(self.client.get(reverse("card_today")).status_code, 200)
        r = self.client.post(reverse("card_plan"), {"action": "via", "key": key, "merchant": ""}, follow=True)
        self.assertEqual(self.step().merchant, self.rahim)
        self.assertNotContains(r, "Your pick")

    def test_a_pick_that_makes_no_sense_changes_nothing(self):
        other = Merchant.objects.create(user=self.other_user(), name="Not mine")
        for data in ({"key": "Nobody's card|2026-12-05", "merchant": self.karim.pk}, {"key": "City Amex|x", "merchant": self.karim.pk},
                     {"key": "City Amex|2026-12-05", "merchant": other.pk}, {"merchant": self.karim.pk}):
            self.client.post(reverse("card_plan"), {"action": "via", **data})
        self.assertFalse(ch.via_from(UserProfile.objects.get(user=self.me).card_plan))

    def other_user(self):
        from django.contrib.auth.models import User

        return User.objects.create_user("other", password="x")

    def test_a_merchant_no_longer_used_is_not_picked(self):
        self.client.post(reverse("card_plan"), {"action": "via", "key": "City Amex|2026-12-05", "merchant": self.karim.pk})
        Merchant.objects.filter(pk=self.karim.pk).update(is_active=False)
        self.assertEqual(self.step().merchant, self.rahim)
        self.assertNotContains(self.client.get(reverse("card_plan")), "Why Rahim?")             # nobody to compare with


class SlowerTests(CycleBase):
    def test_less_each_month(self):
        """Down to nothing at all, the least first; each worse than the next."""
        self.take_cash()
        s = pl.prepare(self.me, self.now)
        rows = pl.slower(s, D(30000))
        self.assertEqual([int(x) for x, _p in rows], [30000, 25000, 20000, 15000, 10000, 5000, 3000, 1000])
        for (_x, a), (_y, b) in zip(rows, rows[1:]):
            self.assertGreaterEqual(a.free_by or date.max, b.free_by or date.max)
        p25 = dict(rows)[D(5000)]
        self.assertEqual((p25.cost, p25.free_by), (lambda p: (p.cost, p.free_by))(pl.simulate(s, D(25000))))
        self.assertEqual(pl.slower(s, ZERO), [])

    def test_the_slider_goes_both_ways(self):
        import json

        self.take_cash()
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "What if I pay more, or less?")
        data = json.loads(page.content.decode().split('<script id="so-data" type="application/json">')[1].split("</script>")[0])
        now = data["steps"][data["at"]]
        self.assertEqual((now["label"], now["monthly"], now["free_d"], now["cost_d"]), ("As now", "30000", "", ""))
        less = next(x for x in data["steps"] if x["label"] == "−৳5,000 a month")
        # two months' money goes into one bill, so ৳5,000 less only costs more: still clear on 10 Aug
        self.assertEqual((less["free"], less["free_d"], less["cost"], less["cost_d"], less["cost_w"]), ("10 Aug 2027", "", "৳8,585", "৳1,632 more", True))
        less = next(x for x in data["steps"] if x["label"] == "−৳10,000 a month")
        p = pl.simulate(pl.prepare(self.me, self.now), D(20000))
        self.assertEqual((less["use"], less["free"], less["free_w"], less["cost"]), ("Use ৳20,000 a month", f"{p.free_by:%-d %b %Y}", True, f"৳{int(p.cost):,}"))
        self.assertIn("later", less["free_d"])
        self.assertIn("more", less["cost_d"])
        self.assertEqual(data["steps"][0]["total"], "nothing of your own")
        self.assertTrue(all(len(x["bars"]) == len(data["months"]) for x in data["steps"]))
