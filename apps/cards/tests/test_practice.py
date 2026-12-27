"""Practice (practice.py): the plan made again without a merchant, or with another cut — beside the real one, with nothing changed."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from .. import plan as pl
from .. import practice as pc
from ..models import CardEntry, Merchant, MerchantReturn
from .test_promise import PromiseBase, at


class PracticeTests(PromiseBase):
    """City: a bill of ৳60,000 due on 25 Dec, ৳10,000 a month of your own. Rahim takes 1%."""

    def setUp(self):
        super().setUp()
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=1)
        CardEntry.objects.create(card=self.city, kind="spend", amount=D(60000), date=date(2026, 11, 20))
        self.go(at(10, 9))
        self.today = self.now.date()

    def karim(self, rate=2):
        return Merchant.objects.create(user=self.me, name="Karim", fee_rate=rate)

    def try_(self, what=pc.STOP, m=None, rate=None):
        s = pl.prepare(self.me, self.today)
        now = pl.simulate(s, D(10000))
        o = next(o for o in s.board if o.merchant.pk == (m or self.rahim).pk)
        return pc.practise(s, now, D(10000), {}, o, what, rate)

    def test_the_only_one_stops(self):
        x = self.try_()
        self.assertEqual(x.now.short, 0)
        self.assertGreater(x.short, 0)
        self.assertEqual((x.tone, x.first_short.card, x.headline.endswith("of your bills couldn't be paid")), ("critical", self.city, True))
        s = pc.changed(pl.prepare(self.me, self.today), self.rahim.pk, pc.STOP)
        self.assertLess(pl.simulate(s, D(10000) + x.cure).short, 1)                                   # the cure really is one…
        less = [v for v in pc.MORE if v < x.cure]
        self.assertTrue(all(pl.simulate(s, D(10000) + v).short >= 1 for v in less))                   # …and nothing smaller tried is

    def test_another_takes_over(self):
        """It's exactly the plan you'd have if Rahim weren't there."""
        self.karim()
        x = self.try_()
        self.assertEqual(x.short, 0)
        self.assertGreater(x.more, 0)
        self.assertEqual(x.takers[0][0], "Karim")
        self.assertTrue(x.bills and all("Rahim" not in " ".join(b.now) for b in x.bills))
        Merchant.objects.filter(pk=self.rahim.pk).update(is_active=False)
        real = pl.simulate(pl.prepare(self.me, self.today), D(10000))
        self.assertEqual((x.then.cost, x.then.free_by, x.then.short), (real.cost, real.free_by, real.short))

    def test_not_needed(self):
        k = self.karim(9)
        x = self.try_(m=k)
        self.assertEqual((x.used, x.more, x.tone, x.headline), (False, 0, "good", "Nothing changes: the plan doesn't need Karim"))

    def test_another_cut_is_the_plan_with_that_cut(self):
        x = self.try_(pc.RATE, rate=D(3))
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=3)
        real = pl.simulate(pl.prepare(self.me, self.today), D(10000))
        self.assertEqual((x.then.cost, x.then.free_by), (real.cost, real.free_by))
        self.assertGreater(x.more, 0)

    def test_they_keep_your_money(self):
        """৳30,000 they hold for the bill never comes: the plan as if it had never been given to them, and it's gone."""
        self.karim()
        e = CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.rahim, amount=D(30000), fee=0, date=date(2026, 12, 8))
        stop, lost = self.try_(), self.try_(pc.LOST)
        self.assertEqual((stop.lost, lost.lost, lost.held), (0, D(30000), D(30000)))
        self.assertTrue(any(p.kind == "merchant" for b in stop.then.bills for p in b.parts))
        self.assertFalse(any(p.kind == "merchant" for b in lost.then.bills for p in b.parts))
        self.assertGreaterEqual(lost.more, stop.more)
        self.assertNotEqual(lost.tone, "good")
        self.assertEqual(e.amount, D(30000))

    def test_every_one_and_the_verdict(self):
        s = pl.prepare(self.me, self.today)
        rows = pc.every(s, pl.simulate(s, D(10000)), D(10000), {})
        self.assertEqual(pc.verdict(rows)[0], "critical")
        self.assertIn("can't do without Rahim.", pc.verdict(rows)[1])
        self.karim()
        s = pl.prepare(self.me, self.today)
        rows = pc.every(s, pl.simulate(s, D(10000)), D(10000), {})
        self.assertEqual([x.merchant.name for x in rows], ["Rahim", "Karim"])
        self.assertEqual(pc.verdict(rows), ("good", "If any one of them stops, every bill still gets paid."))

    def test_nothing_is_changed(self):
        self.karim()
        CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=self.rahim, amount=D(30000), fee=0, date=date(2026, 12, 8))
        look = lambda: (list(Merchant.objects.values().order_by("pk")), list(CardEntry.objects.values().order_by("pk")), MerchantReturn.objects.count(),
                        pl.simulate(pl.prepare(self.me, self.today), D(10000)).cost)
        was, url = look(), reverse("card_practice")
        for q in ("", f"?m={self.rahim.pk}", f"?m={self.rahim.pk}&what=lost", f"?m={self.rahim.pk}&what=rate&rate=5", f"?m={self.rahim.pk}&what=rate"):
            self.assertEqual(self.client.get(url + q).status_code, 200, q)
        self.assertEqual(look(), was)

    def test_the_pages(self):
        url = reverse("card_practice")
        self.assertContains(self.client.get(url), "The plan can&#x27;t do without Rahim.")
        r = self.client.get(url + f"?m={self.rahim.pk}")
        self.assertContains(r, "Only practice.")
        self.assertContains(r, "You only have one merchant.")
        for bad in ("abc", "100", "-3"):
            self.assertContains(self.client.get(url + f"?m={self.rahim.pk}&what=rate&rate={bad}"), "Their cut should be a percent below 100")
        self.assertEqual(self.client.get(url + f"?m={self.rahim.pk}&what=lost").context["what"], pc.STOP)      # they hold nothing
        self.assertEqual(self.client.get(url + "?m=x&what=zzz").status_code, 200)
        self.assertContains(self.client.get(reverse("card_plan")), url)

    def test_nothing_to_practise(self):
        CardEntry.objects.all().delete()
        self.assertContains(self.client.get(reverse("card_practice")), "Nothing to pay just now")
        Merchant.objects.all().delete()
        self.assertContains(self.client.get(reverse("card_practice")), "No merchants to practise with")
