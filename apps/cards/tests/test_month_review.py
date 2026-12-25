"""A month looked back on: what the plan said, what was done, what the difference cost or saved (month_review.py). Lived with
the forms and the separate ledger of test_plan_life; Rahim's cut is 1.5%."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.core import mail
from django.urls import reverse

from .. import month_review as mr
from ..email import run_daily, send_summary
from ..models import PlanMonthSaid
from .test_plan_life import LifeBase, step

S = {f"{y}-{m:02d}": D(30000) for y, m in ((2026, 12), *((2027, k) for k in range(1, 7)))}


class MonthBase(LifeBase):
    def begin(self):
        self.set_today(date(2026, 12, 1))
        self.salary(S["2026-12"])
        self.to_rahim("UCB", 213198, 210000)

    def see(self, month):
        return mr.review(self.me, month, self.now)

    def adds_up(self, r):
        self.assertEqual(sum(r.parts), r.diff)


class AsPlanned(MonthBase):
    def test_months_lived_by_the_plan_cost_what_it_said(self):
        self.begin()
        self.live(date(2027, 6, 3), S)
        for k in range(1, 6):
            month = step(date(2026, 12, 1), k)
            r = self.see(month)
            key = month.strftime("%Y-%m")
            self.assertIsNotNone(r.said, key)
            self.assertEqual((r.diff, r.tone, r.why), (0, "good", []), key)
            self.assertEqual((r.did.own, r.did.through), (r.said.own, r.said.through), key)
            self.assertEqual(r.on_time, r.came_due, key)
            taka = lambda rows: [[x.split(" ")[0] for x in row] for row in rows]                # "through DBBL and Rahim" · "paid by Rahim"
            self.assertEqual(taka(b.said for b in r.bills), taka(b.did for b in r.bills), key)
            self.assertIn("just as the plan said", r.headline)
            self.adds_up(r)
        # every taka of own money and every cut is in one month, and only one
        rows = [self.see(step(date(2026, 12, 1), k)) for k in range(7)]
        self.assertEqual(sum(r.did.own for r in rows), sum(self.book.own.values()))
        self.assertEqual(sum(r.did.cost for r in rows), self.book.cut)


class AnotherWay(MonthBase):
    """UCB's ৳2,13,198 is due on 10 January: the plan pays ৳60,000 of it (December's and January's) and sends the rest on."""

    def setUp(self):
        super().setUp()
        self.begin()
        self.live(date(2027, 1, 1), S)
        self.jan = date(2027, 1, 1)
        self.said = PlanMonthSaid.objects.get(month=self.jan)

    def test_what_it_said(self):
        self.assertEqual((self.said.own, self.said.made_on), (D(60000), self.jan))
        left = D(213198 - 60000)
        self.assertGreaterEqual(self.said.through - self.said.cost, left)
        self.assertLess(self.said.through - self.said.cost, left + 1)
        self.client.get(reverse("card_plan"))                                             # opened again: it stays as it was said
        self.assertEqual(PlanMonthSaid.objects.get(month=self.jan).made_on, self.jan)

    def pay_ucb(self, own, rate="1.5"):
        self.set_today(date(2027, 1, 7))
        self.pay("UCB", own)
        left = 213198 - own
        gross = (D(left) / (1 - D(rate) / 100)).to_integral_value(rounding="ROUND_UP")
        self.add("merchant", self.cards["EBL"], merchant=self.rahim.pk, amount=f"{gross}", fee_rate=rate, then="bill", then_card=self.cards["UCB"].pk, then_amount=f"{left}")
        self.set_today(date(2027, 2, 2))
        return gross

    def test_less_of_your_own_money(self):
        gross = self.pay_ucb(20000)
        r = self.see(self.jan)
        self.assertEqual((r.did.own, r.did.through), (D(20000), gross))
        self.assertEqual(r.diff, r.did.cost - self.said.cost)
        self.assertAlmostEqual(float(r.diff), 40000 * 0.015 / 0.985, delta=2)
        self.assertEqual(r.tone, "warn")
        self.assertIn("more went through merchants", r.why[0][1])
        self.assertIn("You put in ৳40,000 less of your own money than planned.", r.why[0][1])
        self.adds_up(r)

    def test_more_of_your_own_money(self):
        self.pay_ucb(100000)
        r = self.see(self.jan)
        self.assertLess(r.diff, 0)
        self.assertIn("less than the plan said", r.headline)
        self.assertIn("৳40,000 more of your own money", r.why[0][1])
        self.adds_up(r)

    def test_a_dearer_merchant(self):
        self.pay_ucb(60000, rate="2")
        r = self.see(self.jan)
        self.assertEqual(r.rates, (D("1.50"), D("2.00")))
        self.assertIn("2% instead of 1.5%", " ".join(x for _t, x in r.why))
        self.adds_up(r)

    def test_paid_late_with_the_banks_fee(self):
        self.set_today(date(2027, 1, 15))
        self.pay("UCB", 213198)
        self.add("charge", self.cards["UCB"], charge_type="late", amount="1150")
        self.add("charge", self.cards["UCB"], charge_type="annual", amount="2300")          # its yearly fee: nothing to do with the plan
        self.set_today(date(2027, 2, 2))
        r = self.see(self.jan)
        b = next(b for b in r.bills if b.card == "UCB")
        self.assertEqual((b.state, b.on, r.did.late, r.on_time), ("late", date(2027, 1, 15), D(1150), 0))
        self.assertTrue(any("Late fee and interest: ৳1,150" in x for _t, x in r.why))
        self.adds_up(r)
        page = self.client.get(reverse("card_summary"), {"month": "2027-01"})
        self.assertContains(page, "paid late: 15 Jan, not by 10 Jan")
        self.assertContains(self.client.get(reverse("card_dashboard")), "See the month")
        self.set_today(date(2027, 2, 12))
        self.assertNotContains(self.client.get(reverse("card_dashboard")), "See the month")

    def test_a_change_of_your_own_is_the_plan_from_then_on(self):
        self.salary(D(50000))                                                              # January: ৳20,000 more than usual
        row = PlanMonthSaid.objects.get(month=self.jan)
        self.assertEqual(row.own, D(80000))
        self.assertLess(row.cost, self.said.cost)
        self.assertEqual(self.see(self.jan).headline.split(" so far")[0], "January")

    def test_a_change_after_going_another_way_doesnt_hide_it(self):
        self.set_today(date(2027, 1, 5))
        self.add("charge", self.cards["UCB"], charge_type="late", amount="500")
        self.to_rahim("DBBL", 50000, 49250)                                                # money taken the plan knew nothing of
        self.salary(D(40000))
        self.set_today(date(2027, 1, 31))
        r = self.see(self.jan)
        row = PlanMonthSaid.objects.get(month=self.jan)
        self.assertLess(row.cost, self.said.cost)                                          # only what the ৳10,000 more changes
        self.assertGreaterEqual(r.did.through, D(50000))
        self.adds_up(r)

    def test_a_bill_paid_early_is_its_own_months(self):
        """EBL's bill is due on the 2nd: paid on 30 January, it's February's money."""
        self.pay_ucb(60000)
        self.set_today(date(2027, 1, 30))
        due = [b for b in self.plan().bills if b.card.name == "EBL"]
        jan = self.see(self.jan).did.own
        if due:
            self.pay("EBL", 5000)
            self.assertEqual(self.see(self.jan).did.own, jan)
            self.set_today(date(2027, 2, 3))
            self.assertEqual(self.see(date(2027, 2, 1)).did.own, D(5000))


class PagesAndMail(MonthBase):
    def test_no_plan_saved(self):
        self.set_today(date(2026, 12, 1))
        self.to_rahim("UCB", 100000, 98500)
        self.client.get(reverse("card_dashboard"))
        self.assertFalse(PlanMonthSaid.objects.exists())
        r = self.client.get(reverse("card_summary"), {"month": "2026-12"})
        self.assertContains(r, "There was no pay plan saved for this month.")
        self.assertIsNone(mr.review(self.me, date(2027, 1, 1), self.now))

    def test_the_email_and_the_morning_job(self):
        self.begin()
        self.me.email = "someone@example.com"
        self.me.save()
        PlanMonthSaid.objects.all().delete()
        with mock.patch("django.utils.timezone.localdate", return_value=self.now):
            run_daily(self.now)
        self.assertEqual(PlanMonthSaid.objects.get().month, date(2026, 12, 1))
        self.live(date(2027, 1, 3), S)
        mail.outbox.clear()
        self.assertEqual(send_summary(self.me, self.now, force=True, month=date(2026, 12, 1)), "sent")
        m = mail.outbox[0]
        self.assertIn("The plan, and what you did", m.body)
        self.assertIn("The plan, and what you did", m.alternatives[0][0])

    def test_somebody_elses_and_broken_rows(self):
        self.begin()
        PlanMonthSaid.objects.filter(user=self.me).update(bills=[1, {"card": "UCB"}, {"card": "X", "date": "2026-12-05", "due": "bad", "amount": "x", "how": [[1], None]}])
        self.assertIsNotNone(self.see(date(2026, 12, 1)))
        self.assertIsNone(mr.last_month(self.me, date(2027, 1, 20)))


class MoneyBackToTheBank(MonthBase):
    """Rahim hands the money back and you pay the bill yourself: that isn't your own money, on either side."""
    payback = "bank"

    def test_the_same_months(self):
        self.begin()
        self.live(date(2027, 4, 3), S)
        for k in range(1, 4):
            r = self.see(step(date(2026, 12, 1), k))
            self.assertEqual((r.diff, r.did.own, r.did.through), (0, r.said.own, r.said.through), r.month)
