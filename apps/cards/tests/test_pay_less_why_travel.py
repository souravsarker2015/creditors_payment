"""Can't pay it all? (pay_less.py), why this bill is higher (bill_change.py), before you travel (travel.py)."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.cards import bill_change, pay_less, travel
from apps.cards import plan as pl
from apps.cards import services as sv
from apps.cards.models import Card, CardBank, CardEntry, EmiPlan, Merchant, UsdQuota

TODAY = date(2027, 1, 1)


class Base(TestCase):
    def setUp(self):
        self.u = get_user_model().objects.create_user("pl", password="x")
        p = mock.patch("django.utils.timezone.localdate", lambda v=None, timezone=None: TODAY if v is None else v.date())
        p.start()
        self.addCleanup(p.stop)
        self.client.force_login(self.u)

    def card(self, name="City", **kw):
        kw = {"limit": 150000, "statement_day": 20, "due_day": 5, "opening_date": date(2026, 9, 1), "interest_rate": 24, "late_fee": 575, **kw}
        return Card.objects.create(user=self.u, name=name, **kw)

    def add(self, c, kind, amount, d, **kw):
        return CardEntry.objects.create(card=c, kind=kind, amount=D(amount), date=d, **kw)

    def bill(self, c):
        return sv.card_state(Card.objects.get(pk=c.pk), TODAY).to_pay


class PayLessTests(Base):
    def setUp(self):
        super().setUp()
        self.c = self.card()
        self.add(self.c, "spend", 50000, date(2026, 12, 10))

    def look(self, pay, c=None):
        c = c or self.c
        return pay_less.look(c, self.bill(c), D(pay))

    def test_the_minimum(self):
        x = self.look(2500)
        self.assertEqual((x.need, x.left, x.under, x.late_fee), (D(2500), D(47500), False, 0))
        self.assertEqual((x.interest, x.cost), (D(950), D(950)))              # 47,500 × 24% ÷ 12

    def test_under_the_minimum(self):
        x = self.look(1000)
        self.assertTrue(x.under)
        self.assertEqual((x.interest, x.late_fee, x.cost), (D(980), D(575), D(1555)))

    def test_all_of_it_or_too_much(self):
        for pay in (50000, 99999):
            x = self.look(pay)
            self.assertEqual((x.pay, x.left, x.under, x.months), (D(50000), 0, False, None))

    def test_a_part_paid_already_counts_to_the_minimum(self):
        self.add(self.c, "pay", 2000, date(2026, 12, 28), route="direct")
        x = self.look(500)
        self.assertEqual((x.need, x.left, x.under), (D(500), D(47500), False))

    def test_past_its_date_the_late_fee_is_there_already(self):
        c = self.card("Late", statement_day=10, due_day=25)
        self.add(c, "spend", 20000, date(2026, 12, 1))
        x = self.look(0, c)
        self.assertTrue(x.bill.overdue and x.under)
        self.assertEqual(x.late_fee, 0)

    def test_only_the_minimum_month_after_month(self):
        c = Card(min_due_rate=D(5), min_due_floor=D(500))
        left, total, n = D(10000), D(0), 0
        while left > 0:                                                       # by hand
            i = (left * 24 / 1200).quantize(D("0.01"))
            pay = min(left + i, max(((left + i) * 5 / 100).quantize(D("0.01")), D(500)))
            left, total, n = left + i - pay, total + i, n + 1
        self.assertEqual(pay_less.only_minimum(c, D(10000), D(24)), (n, total.quantize(D(1))))
        self.assertEqual(pay_less.only_minimum(Card(min_due_rate=D(1), min_due_floor=D(0)), D(10000), D(24)), (None, None))     # less than the interest
        self.assertEqual(pay_less.only_minimum(c, D(400), D(0)), (1, D(0)))

    def test_the_other_ways(self):
        Merchant.objects.create(user=self.u, name="Dear", fee_rate=2)
        Merchant.objects.create(user=self.u, name="Cheap", fee_rate=D("1.25"))
        Merchant.objects.create(user=self.u, name="Stopped", fee_rate=1, is_active=False)
        x = self.look(10000)
        self.assertEqual((x.merchant.name, x.cut), ("Cheap", D(500)))
        each = sv.emi_amount(D(40000), 6, D(24))
        self.assertEqual((x.spread.each, x.spread.cost), (each.quantize(D(1)), (each * 6 - 40000).quantize(D(1))))
        self.assertFalse(x.emi_known)
        b = CardBank.objects.create(user=self.u, name="City", emi_rate=12, emi_flat=True, emi_fee=1)
        self.c.bank = b
        x = self.look(10000)
        self.assertEqual((x.emi_known, x.emi.cost), (True, D(2800)))          # 40,000 × 12% × ½ year + 1%

    def test_no_rate_is_counted_at_the_most_allowed(self):
        ServerSettings.load()
        ServerSettings.objects.update(card_rate_cap=25)
        self.c.interest_rate = None
        x = self.look(20000)
        self.assertEqual((x.rate, x.known, x.interest), (D(25), False, D(625)))

    def test_the_page(self):
        url = reverse("card_pay_less", args=[self.c.pk])
        r = self.client.get(url)
        self.assertEqual(r.context["x"].pay, D(2500))                         # opens on the minimum
        self.assertEqual(self.client.get(url + "?amount=0").context["x"].pay, 0)
        self.assertEqual(self.client.get(url + "?amount=abc").context["x"].pay, D(2500))
        self.assertContains(self.client.get(url + "?amount=50000"), "No interest, no fee")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.c.pk])), url)
        self.add(self.c, "pay", 50000, TODAY, route="direct")
        self.assertRedirects(self.client.get(url), reverse("card_detail", args=[self.c.pk]), fetch_redirect_response=False)
        mine = Card.objects.create(user=get_user_model().objects.create_user("pl2"), name="X", statement_day=1, due_day=20)
        self.assertEqual(self.client.get(reverse("card_pay_less", args=[mine.pk])).status_code, 404)


class WhyThisBillTests(Base):
    def setUp(self):
        super().setUp()
        self.c = self.card(opening_balance=1500, opening_date=date(2026, 10, 1))
        m = Merchant.objects.create(user=self.u, name="Karim", fee_rate=2)
        self.add(self.c, "spend", 4000, date(2026, 11, 2), note="Shwapno")
        self.add(self.c, "pay", 1500, date(2026, 11, 3), route="direct")
        self.add(self.c, "merchant", 30000, date(2026, 12, 1), merchant=m, fee=600, fee_rate=2)
        self.add(self.c, "spend", 2500, date(2026, 12, 2), note="Agora")
        self.add(self.c, "spend", 900, date(2026, 12, 3), note="Pharma")
        self.add(self.c, "pay", 3000, date(2026, 12, 4), route="direct")
        self.add(self.c, "charge", 575, date(2026, 12, 6), charge_type="late")
        self.add(self.c, "refund", 400, date(2026, 12, 7))
        EmiPlan.objects.create(card=self.c, title="TV", amount=2000, months=4, rate=0, fee=100, start=date(2026, 12, 8))
        self.st = sv.card_state(Card.objects.get(pk=self.c.pk), TODAY)

    def test_the_groups_make_the_bill(self):
        for b in self.st.bills:
            self.assertEqual(sum(bill_change.parts(b).values()), b.closing, b.date)
        p = bill_change.parts(self.st.bills[-1])
        self.assertEqual((p["left"], p["shop"], p["merchant"], p["back"], p["moved"]), (D(1000), D(3400), D(30000), D(-400), D(-2000)))
        self.assertEqual(p["fees"], D(675))

    def test_what_changed(self):
        x = bill_change.change(self.st.bills, self.st.bills[-1])
        self.assertEqual(x.main.key, "merchant")
        self.assertEqual(x.rows[0].key, "merchant")                            # the biggest change first
        self.assertEqual(sum(r.diff for r in x.rows), x.diff)
        self.assertEqual([e.entry.note for e in x.top], ["Agora", "Pharma"])
        first = bill_change.change(self.st.bills, self.st.bills[0])
        self.assertIsNone(first.before)
        self.assertIsNone(first.main)

    def test_the_card_page(self):
        r = self.client.get(reverse("card_detail", args=[self.c.pk]) + "?tab=bills")
        self.assertContains(r, "more than the last bill?")
        self.assertContains(r, "Mostly: Through merchants")
        self.assertContains(r, "What this bill is made of")

    def test_about_the_same(self):
        c = self.card("Flat")
        self.add(c, "spend", 10000, date(2026, 11, 5))
        self.add(c, "pay", 10000, date(2026, 12, 1), route="direct")
        self.add(c, "spend", 10200, date(2026, 12, 5))
        st = sv.card_state(Card.objects.get(pk=c.pk), TODAY)
        x = bill_change.change(st.bills, st.bills[-1])
        self.assertTrue(x.same)
        self.assertIsNone(x.main)


class TravelTests(Base):
    def setUp(self):
        super().setUp()
        self.bank = CardBank.objects.create(user=self.u, name="BRAC Bank", hotline="16221")
        self.a = self.card("Visa", bank=self.bank, usd_limit=1000, usd_rate=122, usd_fee_rate=3, expiry="01/27", lounge_free=4)
        self.b = self.card("Amex", statement_day=8, due_day=23, usd_limit=500, usd_rate=122, usd_fee_rate=2, expiry="09/29")
        self.add(self.a, "spend", 9000, date(2026, 12, 10))
        self.add(self.b, "spend", 4000, date(2026, 12, 20))

    def plan(self, first, last, abroad=True):
        return travel.plan(self.u, TODAY, first, last, abroad)

    def test_the_bills_while_away(self):
        t = self.plan(date(2027, 1, 4), date(2027, 1, 21))
        self.assertEqual([(b.card.name, b.when, b.amount, b.made) for b in t.bills],
                         [("Visa", "away", D(9000), None), ("Amex", "after", D(4000), date(2027, 1, 8))])
        self.assertEqual(t.to_pay, D(13000))
        t = self.plan(date(2027, 1, 7), date(2027, 1, 9))
        self.assertEqual([(b.card.name, b.when) for b in t.bills], [("Visa", "before")])
        self.assertEqual(self.plan(date(2027, 1, 2), date(2027, 1, 3)).bills[0].when, "after")

    def test_the_bank_takes_it_by_itself(self):
        Card.objects.filter(pk=self.a.pk).update(auto_pay="full")
        t = self.plan(date(2027, 1, 4), date(2027, 1, 10))
        self.assertTrue(t.bills[0].auto)
        self.assertEqual(t.to_pay, 0)

    def test_a_long_trip_says_theres_more(self):
        t = self.plan(date(2027, 1, 4), date(2027, 3, 1))
        self.assertEqual({c.name for c in t.later}, {"Visa", "Amex"})

    def test_which_card(self):
        t = self.plan(date(2027, 1, 20), date(2027, 2, 10))
        self.assertEqual([(c.card.name, c.ends_when, c.best) for c in t.cards], [("Amex", "", True), ("Visa", "before", False)])      # Visa stops on 31 January
        self.assertEqual(t.short_numbers, ["BRAC Bank"])
        t = self.plan(date(2027, 1, 4), date(2027, 1, 10))
        self.assertEqual({c.card.name: c.ends_when for c in t.cards}, {"Amex": "", "Visa": "soon"})
        self.assertEqual(next(c for c in t.cards if c.best).card.name, "Amex")          # the smaller fee
        self.assertFalse(any(c.best for c in self.plan(date(2027, 1, 4), date(2027, 1, 10), abroad=False).cards))

    def test_a_blocked_card_isnt_taken_but_its_bill_is_paid(self):
        Card.objects.filter(pk=self.a.pk).update(lost_on=date(2026, 12, 30))
        t = self.plan(date(2027, 1, 4), date(2027, 1, 10))
        self.assertEqual([c.card.name for c in t.cards], ["Amex"])
        self.assertEqual([b.card.name for b in t.bills], ["Visa"])

    def test_the_money_with_merchants(self):
        m = Merchant.objects.create(user=self.u, name="Karim", fee_rate=2)
        self.add(self.a, "merchant", 10000, date(2026, 12, 28), merchant=m, fee=200, fee_rate=2)
        self.assertEqual(self.plan(date(2027, 1, 4), date(2027, 1, 10)).held, D(9800))

    def test_the_page(self):
        UsdQuota.objects.create(user=self.u, usd=12000)
        url = reverse("card_travel")
        self.assertIsNone(self.client.get(url).context["trip"])
        r = self.client.get(url + "?from=2027-01-04&to=2027-01-21")
        self.assertContains(r, "$12,000")
        self.assertContains(r, "endorsed in your passport")
        self.assertNotContains(self.client.get(url + "?from=2027-01-04&to=2027-01-21&in=bd"), "endorsed in your passport")
        for q, wrong in (("?from=2027-01-09&to=2027-01-08", "order"), ("?from=2026-12-01&to=2026-12-20", "past"), ("?from=2027-01-04&to=2027-12-30", "long"),
                         ("?from=x&to=2027-01-08", "")):
            c = self.client.get(url + q).context
            self.assertEqual((c["wrong"], c["trip"]), (wrong, None), q)
        Card.objects.filter(user=self.u).delete()
        self.assertContains(self.client.get(url + "?from=2027-01-04&to=2027-01-21"), "Add a card first")


class LookingAgainTests(Base):
    """What a look through the whole card part on 1 January 2027 put right."""

    def test_january_opens_on_the_year_just_ended(self):
        from apps.cards.review import first_shown

        self.assertEqual(first_shown([2026, 2027], date(2027, 1, 5)), 2026)
        self.assertEqual(first_shown([2026, 2027], date(2027, 2, 1)), 2027)
        self.assertEqual(first_shown([2027], date(2027, 1, 5)), 2027)
        c = self.card()
        self.add(c, "spend", 5000, date(2026, 11, 10))
        r = self.client.get(reverse("card_review"))
        self.assertContains(r, "2026")

    def test_used_lately_isnt_not_used(self):
        from apps.cards import review

        c, old = self.card(annual_fee=3000), self.card("Old", annual_fee=3000, opening_date=date(2025, 1, 1))
        self.add(c, "spend", 5000, date(2026, 11, 10))
        self.add(old, "spend", 5000, date(2026, 3, 10))
        rv = review.review(self.u, 2027, TODAY)
        rows = {x.card.name: x for x in rv.cards}
        self.assertEqual((rows["City"].lately, rows["Old"].lately), (True, False))
        self.assertEqual([x.card.name for x in rv.idle], ["Old"])

    def test_the_first_days_of_a_month_say_nothing_of_more_or_less(self):
        from apps.cards import watch

        self.assertEqual(watch.EARLY, 4)

    def test_paid_ahead_comes_off_the_bills_one_after_another(self):
        from apps.cards import plan

        rows = [(date(2027, 1, 20), D(3000)), (date(2027, 2, 20), D(3000)), (date(2027, 3, 20), D(3000))]
        self.assertEqual(plan._less(rows, D(4000)), [(date(2027, 2, 20), D(2000)), (date(2027, 3, 20), D(3000))])
        self.assertEqual(plan._less(rows, D(0)), rows)
        self.assertEqual(plan._less(rows, D(99999)), [])
        c = self.card()
        self.add(c, "spend", 12000, date(2026, 12, 1))
        self.add(c, "pay", 12000, date(2026, 12, 22), route="direct")                 # paid in full, then turned into EMI: ৳12,000 ahead
        EmiPlan.objects.create(card=c, title="TV", amount=12000, months=6, rate=0, start=date(2026, 12, 23))
        setup = plan.prepare(self.u, TODAY)
        self.assertEqual(sum(b.amount for b in setup.bills), sv.card_state(Card.objects.get(pk=c.pk), TODAY).owed)


class OnlyALittleLeft(SimpleTestCase):
    """৳100 of a bill left: the plan still has it on the other card (the sums match), but says it as your own money."""

    def month(self, left):
        cards = {k: Card(pk=k, name=n, limit=D(200000), statement_day=s, due_day=d, opening_date=date(2025, 1, 1)) for k, n, s, d in ((1, "A", 25, 10), (2, "B", 3, 23))}
        way = pl.Way("merchant", D("1.5"), Merchant(pk=9, name="Rahim"))
        bill = pl.PlanBill(cards[1], date(2026, 12, 25), date(2027, 1, 10), D(left), current=True)
        setup = pl.Setup(date(2027, 1, 2), cards, [bill], {1: D(1000), 2: D(150000)}, {1: [way], 2: [way]}, [], D(left), False, [], way)
        return pl.simulate(setup, D(0)).months[0]

    def test_from_your_pocket(self):
        m = self.month(100)
        g, = m.glance
        self.assertEqual((g.kind, g.pocket, g.amount, g.on, g.tells), ("own", True, D(100), date(2027, 1, 10), False))
        self.assertEqual((g.charge, g.cut), (sum(p.charge for b in m.bills for p in b.parts), m.cut))
        self.assertEqual(m.bills[0].rolled, D(100))

    def test_more_goes_through_a_merchant(self):
        g, = self.month(5000).glance
        self.assertEqual((g.kind, g.pocket), ("roll", False))
