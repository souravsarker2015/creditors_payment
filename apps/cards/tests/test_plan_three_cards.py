"""The owner's own example, worked through by hand:

  EBL ৳2,00,000 (bill on the 12th, pay by the 2nd) · UCB ৳3,00,000 (bill on the 20th, pay by the 10th)
  · DBBL ৳2,00,000 (bill on the 5th, pay by the 25th). Rahim's cut is 1.5%.
  1 Dec: ৳40,000 to Rahim by EBL and ৳40,000 by DBBL (cash back to the bank, ৳39,400 each); ৳60,000 spent on UCB.
  Own money ৳30,000 a month — but nothing in January, ৳20,000 in February and ৳50,000 in March.

Every bill is paid in full and on time, no card ever goes past its limit, and the own money put in is exactly what was
owed plus the merchants' cuts.
"""
from datetime import date
from decimal import Decimal as D

from apps.accounts.models import UserProfile

from .. import services as sv
from ..models import Card
from .test_plan_cycle import CycleBase


class ThreeCardsBase(CycleBase):
    today = date(2026, 12, 18)

    def setUp(self):
        super().setUp()
        Card.objects.all().delete()
        s = date(2026, 1, 1)
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("200000"), statement_day=12, due_day=2, opening_date=s)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("300000"), statement_day=20, due_day=10, opening_date=s)
        self.dbbl = Card.objects.create(user=self.me, name="DBBL", limit=D("200000"), statement_day=5, due_day=25, opening_date=s)
        self.set_today(date(2026, 12, 1))
        for card in (self.ebl, self.dbbl):
            self.add("merchant", card, merchant=self.rahim.pk, amount="40000", fee_rate="1.5", then="back",
                     then_wallet=self.bank.pk, then_amount="39400")
        self.add("spend", self.ucb, amount="60000")
        self.set_today(self.today)
        UserProfile.objects.filter(user=self.me).update(card_plan={
            "monthly": "30000", "months": {"2027-01": "0", "2027-02": "20000", "2027-03": "50000"}})


class ThreeCardsTests(ThreeCardsBase):
    def test_the_cards_now(self):
        got = {c.name: (st.owed, st.available) for c in (self.ebl, self.ucb, self.dbbl) for st in [sv.card_state(c, self.now)]}
        self.assertEqual(got, {"EBL": (D("40000"), D("160000")), "UCB": (D("60000"), D("240000")), "DBBL": (D("40000"), D("160000"))})

    def test_month_by_month(self):
        p = self.plan()
        dec, jan, feb, mar, apr, may = p.months[:6]
        # December: the DBBL bill — ৳30,000 of salary, ৳10,000 through UCB (10,153 − 1.5% = 10,000.70; 10,152 isn't enough)
        (dbbl,) = dec.bills
        self.assertEqual((dbbl.card, dbbl.due), (self.dbbl, date(2026, 12, 25)))
        self.assertEqual(self.steps(dbbl), [("own", D("30000"), None, 0, 0), ("roll", D("10000"), "UCB", D("10153"), D("153"))])
        # January, no own money: EBL's bill through UCB, UCB's own bill through DBBL — each to a bill that comes later
        ebl, ucb = jan.bills
        self.assertEqual(self.steps(ebl), [("roll", D("40000"), "UCB", D("40610"), D("610"))])
        self.assertEqual(self.steps(ucb), [("roll", D("60000"), "DBBL", D("60914"), D("914"))])
        self.assertEqual(jan.budget, 0)
        # February (৳20,000): UCB's 20 Jan bill = 10,153 + 40,610
        ucb2, dbbl2 = feb.bills
        self.assertEqual(ucb2.amount, D("50763"))
        self.assertEqual(self.steps(ucb2), [("own", D("20000"), None, 0, 0), ("roll", D("30763"), "DBBL", D("31232"), D("469"))])
        self.assertEqual(self.steps(dbbl2), [("roll", D("60914"), "UCB", D("61842"), D("928"))])
        # March (৳50,000): DBBL's ৳31,232 from own money, ৳18,768 kept for April
        self.assertEqual([self.steps(b) for b in mar.bills], [[("own", D("31232"), None, 0, 0)]])
        self.assertEqual(mar.kept, D("18768"))
        # April: UCB ৳61,842 = 18,768 kept + 30,000, and ৳13,074 through DBBL · May: the last ৳13,274
        self.assertEqual([self.steps(b) for b in apr.bills], [[("own", D("48768"), None, 0, 0), ("roll", D("13074"), "DBBL", D("13274"), D("200"))]])
        self.assertEqual([self.steps(b) for b in may.bills], [[("own", D("13274"), None, 0, 0)]])
        self.assertEqual((p.free_by, p.short, p.cost), (date(2027, 5, 25), 0, D("3274")))

    def test_every_taka_and_every_limit(self):
        p = self.plan()
        for b in p.bills:
            self.assertEqual(sum((x.amount for x in b.parts), D(0)), b.amount)
            self.assertEqual(b.short, 0)
            for x in b.parts:
                if x.kind == "roll":
                    self.assertGreaterEqual(x.free_after, 0, f"{x.card} past its limit on {x.on}")
                    self.assertLess(b.due, x.back_by)            # always to a card whose bill comes later
        own = sum((x.amount for b in p.bills for x in b.parts if x.kind == "own"), D(0))
        self.assertEqual(own, D("140000") + p.cost)                 # what was owed + the cuts, nothing more
        for m in p.months:                                           # never more own money than put in by then
            self.assertGreaterEqual(m.kept, 0)
