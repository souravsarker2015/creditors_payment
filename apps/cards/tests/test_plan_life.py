"""Living with the pay plan, month after month — the merchant cycle done for real, checked against a ledger kept apart.

Every step is recorded the way you'd record it (the app's own forms), on the day the plan says. The salary changes from
month to month, and is only known when the month comes. `Book` is a second set of books in plain arithmetic: it knows
the charges, the payments and each card's dates, and uses nothing of the app's own sums. After every step the two must
agree to the paisa: what each card owes, what's free on it, each bill, what the bank account holds, what Rahim owes.

  EBL ৳2,00,000 (bill on the 12th, pay by the 2nd) · UCB ৳3,00,000 (bill on the 20th, pay by the 10th)
  · DBBL ৳2,00,000 (bill on the 5th, pay by the 25th). Rahim's cut is 1.5%.

Here Rahim pays the bills himself; test_plan_life_bank.py lives the same months with him giving the money back.
"""
import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.core.templatetags.ui import money
from apps.wallets.models import Wallet
from apps.wallets.services import balances

from .. import ai
from .. import alerts as al
from .. import services as sv
from ..models import Card
from .test_plan_cycle import CycleBase

DAYS = {"EBL": (12, 2, 200000), "UCB": (20, 10, 300000), "DBBL": (5, 25, 200000)}
START = 1000000                                      # in the bank account to begin with


def step(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, 1)


def on_day(first, day):
    return date(first.year, first.month, min(day, calendar.monthrange(first.year, first.month)[1]))


class Book:
    """What's really on each card, by hand: (day, what went on it) and (day, what was paid)."""

    def __init__(self):
        self.on = {c: [] for c in DAYS}
        self.paid = {c: [] for c in DAYS}
        self.bank = D(START)
        self.own = {}                                # month → own money paid to the cards
        self.cut = D(0)

    def owes(self, c):
        return sum((a for _d, a in self.on[c]), D(0)) - sum((a for _d, a in self.paid[c]), D(0))

    def free(self, c):
        return DAYS[c][2] - self.owes(c)

    def last_bill(self, c, today):
        """(bill day, pay-by date, left to pay): what was spent before the bill day, less everything paid."""
        this = on_day(today.replace(day=1), DAYS[c][0])
        s = this if this <= today else on_day(step(today, -1), DAYS[c][0])
        due = on_day(s, DAYS[c][1])
        if due <= s:
            due = on_day(step(s, 1), DAYS[c][1])
        return s, due, sum((a for d, a in self.on[c] if d < s), D(0)) - sum((a for _d, a in self.paid[c]), D(0))

    def next_bill(self, c, today):
        s = self.last_bill(c, today)[0]
        return sum((a for d, a in self.on[c] if d >= s), D(0))


class LifeBase(CycleBase):
    today = date(2026, 12, 1)
    payback = "bill"                                  # Rahim pays the bill himself · "bank": he gives the money back, you pay

    def setUp(self):
        super().setUp()
        Card.objects.all().delete()
        self.cards = {n: Card.objects.create(user=self.me, name=n, limit=D(lim), statement_day=s, due_day=due, opening_date=date(2026, 1, 1))
                      for n, (s, due, lim) in DAYS.items()}
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=START)
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.book = Book()

    # ── what you do ──
    def spend(self, c, amount):
        self.add("spend", self.cards[c], amount=str(amount))
        self.book.on[c].append((self.now, D(amount)))

    def to_rahim(self, c, amount, back, bill=None):
        """Pay Rahim by card: he hands `back` to the bank account, or pays `bill` with it."""
        data = {"merchant": self.rahim.pk, "amount": f"{amount}", "fee_rate": "1.5", "then_amount": f"{back}"}
        if bill:
            data |= {"then": "bill", "then_card": self.cards[bill].pk}
            self.book.paid[bill].append((self.now, D(back)))
        else:
            data |= {"then": "back", "then_wallet": self.bank.pk}
            self.book.bank += D(back)
        self.add("merchant", self.cards[c], **data)
        self.book.on[c].append((self.now, D(amount)))
        self.book.cut += D(amount) - D(back)

    def pay(self, c, amount, own=True):
        self.add("pay", self.cards[c], source="wallet", wallet=self.bank.pk, route="direct", amount=f"{amount}")
        self.book.paid[c].append((self.now, D(amount)))
        self.book.bank -= D(amount)
        if own:
            key = self.now.strftime("%Y-%m")
            self.book.own[key] = self.book.own.get(key, D(0)) + D(amount)

    def salary(self, amount):
        """The 1st: this month's money for the cards is known — typed into the plan."""
        r = self.client.post(reverse("card_plan"), {"action": "month", "month": self.now.strftime("%Y-%m"), "amount": f"{amount}"})
        self.assertEqual(r.status_code, 302)

    # ── the two sets of books ──
    def same(self):
        for name, card in self.cards.items():
            st = sv.card_state(card, self.now)
            s, due, left = self.book.last_bill(name, self.now)
            where = f"{name} on {self.now}"
            self.assertEqual((st.owed, st.available), (self.book.owes(name), self.book.free(name)), where)
            self.assertGreaterEqual(self.book.free(name), 0, f"past its limit: {where}")
            self.assertEqual((st.to_pay.date, st.to_pay.due, st.to_pay.left) if st.to_pay else None, (s, due, left) if left > 0 else None, where)
            self.assertEqual(st.next_new, self.book.next_bill(name, self.now), where)
            if left > 0:
                self.assertLess(self.now, due + timedelta(days=1), f"{where}: ৳{left} not paid by {due}")
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), 0)
        self.assertEqual(balances(self.me)[self.bank.pk], self.book.bank)

    def live(self, until, salaries, extra=None):
        """Day by day up to `until`: the salary typed in on the 1st, and every step of the plan done on its day."""
        pot, extra = D(0), extra or {}
        day = self.now
        while day <= until:
            self.set_today(day)
            if day.day == 1 and day.strftime("%Y-%m") in salaries:
                last = step(day, -1).strftime("%Y-%m")
                owed = sum(self.book.owes(c) for c in DAYS)
                if last in salaries:                  # by hand: what wasn't needed last month is still there
                    pot = min(max(pot + salaries[last] - self.book.own.get(last, D(0)), D(0)), max(owed, D(0)))
                self.salary(salaries[day.strftime("%Y-%m")])
            for what in extra.get(day, ()):
                what()
            if any(self.book.last_bill(c, day)[2] > 0 and self.book.last_bill(c, day)[1] - timedelta(days=2) == day for c in DAYS) or day.day == 1:
                plan = self.plan()
                month = day.strftime("%Y-%m")
                spent = self.book.own.get(month, D(0))
                have = pot + salaries.get(month, D(0)) - spent
                if plan.months and month in salaries:
                    m = plan.months[0]
                    self.assertEqual(m.budget + m.kept_before, have, f"own money there on {day}")
                if day.day != 1:
                    self.everywhere(plan)
                for b in plan.bills:
                    if b.pay_on == day:
                        self.do(b, have)
                        have = pot + salaries.get(month, D(0)) - self.book.own.get(month, D(0))
                        self.assertGreaterEqual(have, 0)
                self.same()
            day += timedelta(days=1)
        return pot

    def everywhere(self, plan):
        """The pay plan, the dashboard, "Today", the reminders and what the AI reads all say the same amounts."""
        steps = plan.months[0].glance
        pages = {n: self.client.get(reverse(n), {"part": "all"}).content.decode() for n in ("card_plan", "card_dashboard", "card_today")}
        pages["ai"] = ai.facts(ai.context(self.me, self.now))
        pages["reminders"] = " ".join(f"{a.title} {a.text}" for a in al.plan_steps(self.me, self.now, sv.states(self.me, self.now), []))
        for g in steps:
            for name, text in pages.items():
                if (name in ("card_today", "reminders") and g.on > self.now) or (name == "reminders" and g.kind != "roll"):
                    continue                         # (only what's to do now; your own money has its own reminder, on payday)
                for a in {g.charge or g.amount, g.amount}:
                    self.assertIn(money(a), text, f"{name} on {self.now}: {g.kind} {g.amount}")

    def do(self, b, have):
        name = b.card.name
        s, due, left = self.book.last_bill(name, self.now)
        self.assertEqual((b.date, b.due, b.amount), (s, due, left))
        own = sum((p.amount for p in b.parts if p.kind == "own"), D(0))
        self.assertEqual(own, min(left, have), f"own money first: {name} on {self.now}")
        if own:
            self.pay(name, own)
        for p in b.parts:
            if p.kind != "roll":
                continue
            # by hand: the least whole taka whose 98.5% is the part
            cut = (p.charge * D("0.015")).quantize(D("0.01"), ROUND_HALF_UP)
            less = ((p.charge - 1) * D("0.015")).quantize(D("0.01"), ROUND_HALF_UP)
            self.assertTrue(p.charge - cut >= p.amount > p.charge - 1 - less, (p.charge, p.amount))
            self.assertLessEqual(p.charge, self.book.free(p.card.name))
            if self.payback == "bill":
                self.to_rahim(p.card.name, p.charge, p.amount, bill=name)
            else:                                     # money back into your account, kept for this bill — then you pay it
                self.add("merchant", p.card, merchant=self.rahim.pk, amount=f"{p.charge}", fee_rate="1.5", then="back",
                         then_wallet=self.bank.pk, then_amount=f"{p.amount}", then_keep=str(b.card.pk))
                self.book.on[p.card.name].append((self.now, p.charge))
                self.book.cut += p.charge - p.amount
                self.book.bank += p.amount
                self.pay(name, p.amount, own=False)
        self.assertEqual(self.book.last_bill(name, self.now)[2], 0)


S = {"2026-12": D(30000), "2027-01": D(0), "2027-02": D(20000), "2027-03": D(50000), "2027-04": D(30000), "2027-05": D(10000),
     "2027-06": D(40000), "2027-07": D(30000), "2027-08": D(30000), "2027-09": D(30000), "2027-10": D(30000), "2027-11": D(30000),
     "2027-12": D(30000), "2028-01": D(30000)}


class TwoLakhTen(LifeBase):
    """৳2.1 lakh through Rahim on UCB, sent home. Paid back with the salary (none in January, ৳50,000 in March…) and the
    other cards through Rahim — then a new purchase, and round again."""

    def test_until_clear_and_round_again(self):
        self.set_today(date(2026, 12, 1))
        self.salary(S["2026-12"])
        self.to_rahim("UCB", 213198, 210000)
        self.assertEqual(self.book.free("UCB"), 86802)
        self.assertEqual(self.book.bank, START + 210000)
        shop = [lambda: self.spend("EBL", 75000)]
        self.live(date(2028, 1, 25), S, {date(2027, 8, 14): shop})
        self.assertEqual([self.book.owes(c) for c in DAYS], [0, 0, 0])
        # every taka: what was used + Rahim's cuts on the way = the own money put in
        self.assertEqual(sum(self.book.own.values()), 210000 + self.book.cut + 75000)


class FortySixtyForty(LifeBase):
    """৳40,000 on EBL, ৳60,000 on UCB, ৳40,000 on DBBL — two of them through Rahim, one spent."""

    def test_until_clear(self):
        self.set_today(date(2026, 12, 1))
        self.salary(S["2026-12"])
        self.to_rahim("EBL", 40000, 39400)
        self.spend("UCB", 60000)
        self.to_rahim("DBBL", 40000, 39400)
        self.assertEqual([self.book.free(c) for c in DAYS], [160000, 240000, 160000])
        self.live(date(2027, 8, 10), S)
        self.assertEqual([self.book.owes(c) for c in DAYS], [0, 0, 0])
        self.assertEqual(sum(self.book.own.values()), 140000 - 1200 + self.book.cut)
