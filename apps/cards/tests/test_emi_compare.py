"""Merchant or EMI? (emi_compare.py). The cards are test_plan_cycle's: City ৳2,13,198 by 25 Dec, ৳30,000 a month, UCB."""
import dataclasses
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import emi_compare as ec
from .. import plan as pl
from .. import services as sv
from ..models import EmiPlan
from .test_plan_cycle import CycleBase


class FlatRateTests(CycleBase):
    def emi(self, **kw):
        return EmiPlan(**{"card": self.city, "title": "x", "amount": D(120000), "months": 12, "rate": D(12), "flat": True, "start": self.today, **kw})

    def test_flat_interest_by_hand(self):
        rows = sv.schedule(self.emi())
        # 12% of 1,20,000 for a year = 14,400; (1,20,000 + 14,400) / 12 = 11,200 each: 10,000 + 1,200
        self.assertEqual({(r.principal, r.interest) for r in rows}, {(D(10000), D(1200))})
        self.assertEqual(sv.real_rate(D(120000), 12, D(12)), D("21.5"))          # 21.46%: the standard figure for 12% flat over a year
        reducing = sv.schedule(self.emi(flat=False))
        self.assertEqual(reducing[0].total, D("10661.85"))

    def test_every_paisa_adds_up(self):
        for amount in ("99999.99", "100", "33333.33"):
            for months in (3, 7, 9, 24, 60):
                for rate in ("0", "7", "11.99"):
                    rows = sv.schedule(self.emi(amount=D(amount), months=months, rate=D(rate)))
                    self.assertEqual(sum(r.principal for r in rows), D(amount))
                    self.assertEqual(sum(r.interest for r in rows), sv.flat_interest(D(amount), months, D(rate)))
                    self.assertTrue(all(r.principal >= 0 and r.interest >= 0 for r in rows))
                    self.assertLess(max(r.total for r in rows) - min(r.total for r in rows), 1)

    def test_the_form_saves_and_shows_it(self):
        self.take_cash()
        r = self.client.post(reverse("card_emi_add", args=[self.city.pk]), {
            "card": self.city.pk, "title": "Dec bill", "amount": "120000", "months": "12", "rate": "12", "flat": "on", "fee": "", "start": self.now.isoformat()}, follow=True)
        self.assertTrue(EmiPlan.objects.get().flat)
        self.assertContains(r, "12% flat")
        self.assertContains(r, "৳11,200")


class CompareTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.profile = UserProfile.objects.get(user=self.me)
        self.saved = pl.saved(self.profile, self.now)
        self.setup_ = pl.prepare(self.me, self.now)
        self.before = pl.simulate(self.setup_, *self.saved)

    def shape(self, setup):
        return (sorted((b.card.pk, b.date, b.due, b.amount, b.current, b.late) for b in setup.bills), setup.rooms, setup.total, setup.emi_due,
                setup.beyond, {k: sorted(v) for k, v in setup.emis.items()})

    def test_the_bill_that_needs_merchants_first(self):
        (bill, need), = ec.choices(self.setup_, self.before)
        self.assertEqual((bill.card, bill.amount, need), (self.city, D(213198), D(183198)))

    def test_the_same_bills_as_once_its_recorded(self):
        """What's compared is what the plan becomes once the EMI is really written down."""
        bill = self.setup_.bills[0]
        for months, rate, flat, fee in ((3, 0, False, 0), (12, 18, False, 1832), (12, 12, True, 1832), (24, 9, True, 500)):
            emi = ec.plan_of(bill.card, D(183198), months, D(rate), flat, D(fee), self.now)
            guess = ec.with_emi(self.setup_, bill, emi)
            real = EmiPlan.objects.create(card=self.city, title="Dec bill", amount=D(183198), months=months, rate=D(rate), flat=flat, fee=D(fee), start=self.now)
            after = pl.prepare(self.me, self.now)
            self.assertEqual(self.shape(guess), self.shape(after), (months, rate, flat))
            a, b = pl.simulate(guess, *self.saved), pl.simulate(after, *self.saved)
            self.assertEqual((a.cost, a.short, a.free_by), (b.cost, b.short, b.free_by))
            real.delete()
        self.assertEqual(self.shape(self.setup_), self.shape(pl.prepare(self.me, self.now)))        # the setup itself wasn't touched

    def test_the_sums(self):
        bill = self.setup_.bills[0]
        c = ec.compare(self.setup_, self.saved, self.before, bill, D(183198), D(0), False, D(0), 12)
        for o in c.options:
            self.assertEqual((o.bank, o.cost), (0, o.after.cost))
            self.assertEqual(o.saves, self.before.cost - o.after.cost)
        # over 9 months at 0% it's 20,355.33 a month, less than the ৳30,000: no merchant at all, all of his cut is saved
        nine = next(o for o in c.options if o.months == 9)
        self.assertEqual((nine.each, nine.cost, nine.saves), (D("20355.33"), 0, self.before.cost))
        self.assertTrue(c.worth)
        # up to: worth it at that rate, not half a % above
        for flat, top in ((False, c.upto), (True, c.upto_flat)):
            at, over = (ec.option(self.setup_, self.saved, self.before, bill, D(183198), 12, r, flat, D(0)) for r in (top, top + D("0.5")))
            self.assertGreaterEqual(at.saves, 1)
            self.assertLess(over.saves, 1)
        self.assertLess(c.upto_flat, c.upto)

    def test_the_search_finds_the_same_from_any_guess(self):
        for top in (0, 1, 2, 7, 38, 119, 120):
            for guess in (0, 1, 5, 37, 38, 39, 90, 120):
                looked = []
                self.assertEqual(ec._highest(lambda h: looked.append(h) or h <= top, guess, 120), top, (top, guess))
                self.assertEqual(len(looked), len(set(looked)))
                self.assertTrue(all(1 <= h <= 120 for h in looked))

    def test_dear_emi_loses(self):
        c = ec.compare(self.setup_, self.saved, self.before, self.setup_.bills[0], D(183198), D(40), True, D(4000), 12)
        self.assertFalse(c.worth)
        self.assertTrue(all(o.saves < 0 for o in c.options))

    def test_the_page(self):
        url = reverse("card_emi_compare")
        self.assertContains(self.client.get(reverse("card_plan")), url)
        r = self.client.get(url)
        self.assertContains(r, "EMI costs less if the bank takes up to")
        self.assertNotContains(r, "Side by side")
        r = self.client.get(url, {"rate": "9", "fee": "1", "least": "150", "months": "12"})
        c = r.context["c"]
        self.assertEqual((c.amount, c.fee), (D(183198), D("1831.98")))
        self.assertContains(r, "Side by side")
        self.assertContains(r, "flat=1" if c.flat else "Record the EMI")
        r = self.client.get(url, {"rate": "12", "flat": "1"})
        self.assertContains(r, "12% flat is really about 21.5% a year")
        self.assertFalse(EmiPlan.objects.exists())

    def test_wrong_things_typed(self):
        url = reverse("card_emi_compare")
        for q in ({"rate": "abc"}, {"rate": "NaN"}, {"rate": "999"}, {"fee": "x"}, {"fee": "99"}, {"least": "-5"}, {"amount": "99999999"}, {"months": "5"},
                  {"months": "²"}, {"bill": "9-1"}, {"amount": "0"}):
            r = self.client.get(url, q)
            self.assertEqual(r.status_code, 200, q)
        self.assertContains(self.client.get(url, {"amount": "999999"}), "no more than that can go into EMI")
        self.assertContains(self.client.get(url, {"rate": "999"}), "Enter a yearly rate from 0 to 60")

    def test_no_bill(self):
        from ..models import CardEntry

        CardEntry.objects.all().delete()
        self.assertContains(self.client.get(reverse("card_emi_compare")), "No bill to compare")

    def test_recording_it_starts_filled_in(self):
        r = self.client.get(reverse("card_emi_add", args=[self.city.pk]), {"amount": "183198", "months": "9", "rate": "7", "fee": "1831.98", "flat": "1"})
        f = r.context["form"]
        self.assertEqual([str(f[n].value()) for n in ("amount", "months", "rate", "fee", "flat")], ["183198", "9", "7", "1831.98", "True"])
        f = self.client.get(reverse("card_emi_add", args=[self.city.pk])).context["form"]          # opened by itself: its own usual start
        self.assertEqual([f[n].value() for n in ("amount", "months", "rate", "fee", "flat")], [None, 12, 0, 0, False])
