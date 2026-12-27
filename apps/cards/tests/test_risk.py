"""Not too much of your money with one merchant (risk.py): the limit, what they hold against it, and each step of the plan."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from .. import alerts as al
from .. import plan as pl
from .. import risk
from .. import services as sv
from ..models import CardEntry, Merchant
from .test_promise import PromiseBase, at


class RiskBase(PromiseBase):
    def setUp(self):
        super().setUp()
        self.karim = Merchant.objects.create(user=self.me, name="Karim", fee_rate=2)
        Merchant.objects.filter(pk=self.rahim.pk).update(fee_rate=1)
        self.rahim.refresh_from_db()
        self.today = self.now.date()

    def most(self, amount, m=None):
        Merchant.objects.filter(pk=(m or self.rahim).pk).update(hold_most=amount)

    def row(self, m=None):
        return sv.merchant_rows(self.me, self.today, only=m or self.rahim)[0]

    def pay_him(self, amount, card=None, day=None):
        return CardEntry.objects.create(card=card or self.city, kind="merchant", merchant=self.rahim, amount=D(amount), fee=0, date=day or self.today)


class LevelTests(RiskBase):
    def test_no_limit_says_nothing(self):
        self.pay_him(50000)
        self.assertIsNone(risk.level(self.row()))
        self.assertEqual([a for a in al.build(self.me, self.now.date()) if a.key.startswith("hold:")], [])

    def test_theirs_the_admins_or_none(self):
        self.pay_him(40000)
        self.site(hold_most=D(50000), hold_near=80)
        x = risk.level(self.row())
        self.assertEqual((x.limit, x.pct, x.tone, x.left), (D(50000), 80, "warn", D(10000)))
        self.most(D(30000))
        x = risk.level(self.row())
        self.assertEqual((x.limit, x.over, x.tone, x.bar), (D(30000), D(10000), "critical", 100))
        self.most(D(0))
        self.assertIsNone(risk.level(self.row()))

    def test_the_form(self):
        url = reverse("card_merchant_limit", args=[self.rahim.pk])
        self.pay_him(40000)
        r = self.client.post(url, {"amount": "30,000"}, follow=True)
        self.assertContains(r, "Saved: Rahim should hold ৳30,000 at most.")
        self.assertContains(r, "Rahim holds ৳40,000 of your money: ৳10,000 over your limit of ৳30,000.")
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).hold_most, D(30000))
        for bad in ("", "x", "-5"):
            self.assertContains(self.client.post(url, {"amount": bad}, follow=True), "Enter an amount in taka")
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).hold_most, D(30000))
        self.client.post(url, {"none": "1", "amount": "30000"})
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).hold_most, 0)
        self.client.post(url, {"usual": "1"})
        self.assertIsNone(Merchant.objects.get(pk=self.rahim.pk).hold_most)
        other = Merchant.objects.create(user=User.objects.create_user("o", password="x"), name="Not mine")
        self.assertEqual(self.client.post(reverse("card_merchant_limit", args=[other.pk]), {"amount": "1"}).status_code, 404)

    def test_told_once_a_week(self):
        self.pay_him(40000)
        self.most(D(30000))
        key = lambda: [a for a in al.build(self.me, self.now.date()) if a.key.startswith("hold:")]
        a, = key()
        self.assertEqual((a.title, a.level), ("Too much with Rahim: ৳10,000 over your limit", "warn"))
        self.go(at(27, 9))
        self.assertEqual(key()[0].key, a.key)
        self.go(at(28, 9))                                                       # Monday
        self.assertNotEqual(key()[0].key, a.key)

    def test_the_merchants_page(self):
        self.pay_him(40000)
        self.most(D(30000))
        self.assertContains(self.client.get(reverse("card_merchants")), "৳10,000 over your limit of ৳30,000")
        self.assertContains(self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])), "৳10,000 over your limit.")
        self.assertContains(self.client.get(reverse("card_entry_new", args=["merchant"]) + f"?merchant={self.rahim.pk}"), '"most": 30000.0')


class PlanTests(RiskBase):
    """City: a bill of ৳60,000 from shopping, to be paid through Rahim (1%) with UCB."""

    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.city, kind="spend", amount=D(60000), date=date(2026, 11, 20))
        self.go(at(10, 9))
        self.today = self.now.date()

    def plan(self):
        return pl.simulate(pl.prepare(self.me, self.today), D(0))

    def first(self, p):
        return next(g for mo in p.months for g in mo.glance if g.route == "merchant" and g.merchant)

    def test_a_step_past_the_limit(self):
        p = self.plan()
        self.assertEqual({x.merchant.name for b in p.bills for x in b.parts if x.kind == "roll"}, {"Rahim"})
        g = self.first(p)
        self.assertIsNone(risk.step(p, g))                                       # no limit
        self.most(D(40000))
        p = self.plan()
        g = self.first(p)
        x = risk.step(p, g)
        self.assertEqual((x.merchant, x.total, x.over), (self.rahim, g.amount, g.amount - 40000))
        self.assertEqual(x.other.merchant, self.karim)
        self.assertEqual(x.more, pl.merchant_gross(g.amount, D(2)) - g.amount - g.cut)
        self.most(D(40000), self.karim)                                          # …who has no room either
        p = self.plan()
        self.assertIsNone(risk.step(p, self.first(p)).other)
        self.most(D(400000))
        p = self.plan()
        self.assertIsNone(risk.step(p, self.first(p)))

    def test_what_they_hold_already_counts(self):
        """They hold ৳30,000 already, which pays half of City's bill; the other half goes through them too."""
        self.pay_him(30000, self.ucb, date(2026, 12, 9))
        self.most(D(50000))
        p = self.plan()
        g = self.first(p)
        x = risk.step(p, g)
        self.assertEqual(x.total, g.amount + 30000)
        self.assertGreaterEqual(risk.peak(p, self.rahim.pk)[0], x.total)

    def test_never_more_or_less_than_what_goes_through_them(self):
        """The most they hold on any day is no more than all that's ever with them, and what they hold today is counted today."""
        self.pay_him(30000, self.ucb, date(2026, 12, 9))
        p = self.plan()
        rows = risk.spans(p)[self.rahim.pk]
        self.assertEqual(sum(a for s, _e, a in rows if s == self.today and a <= 30000), D(30000))
        self.assertTrue(all(s <= e and a > 0 for s, e, a in rows))
        day = self.today
        while day < date(2027, 6, 1):
            self.assertLessEqual(risk.with_them(rows, day), risk.peak(p, self.rahim.pk)[0])
            day += timedelta(days=1)

    def test_on_the_page_with_one_tap(self):
        self.most(D(40000))
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "over your limit.")
        self.assertContains(page, "Use Karim")
        self.assertNotContains(page, "Nobody else can take it")
