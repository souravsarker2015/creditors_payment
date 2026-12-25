"""The salary came in: how much of it is for the cards this month? (salary.py). The cards and sums are test_plan_cycle's:
City ৳2,13,198 by 25 Dec, ৳30,000 a month of your own money, UCB to pass the rest through."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.income.models import IncomeSource, IncomeTransaction

from .. import alerts as al
from .. import plan as pl
from .. import salary as sl
from ..models import Card
from .test_plan_cycle import CycleBase

DEC = date(2026, 12, 23)


class SalaryTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(DEC)
        self.job = IncomeSource.objects.create(user=self.me, name="Salary")
        self.url = reverse("card_plan_income")

    def income(self, amount="80000", day=DEC, source=None):
        return IncomeTransaction.objects.create(source=source or self.job, amount=D(amount), date=day, wallet=self.bank)

    def profile(self):
        return UserProfile.objects.get(user=self.me)

    def ask(self):
        return sl.ask(self.me, self.now, self.profile())

    def answer(self, **data):
        a = self.ask()
        return self.client.post(self.url, {"key": a.keys if a else [], "source": "Salary", **data}, follow=True)

    def test_recorded_then_asked_on_the_same_page(self):
        r = self.client.post(reverse("income_source_detail", args=[self.job.pk]), {"amount": "80000", "date": DEC.isoformat(), "wallet": self.bank.pk}, follow=True)
        self.assertContains(r, "How much of it goes to paying your cards in December?")
        for page in ("card_dashboard", "card_plan", "card_today"):
            self.assertContains(self.client.get(reverse(page)), "How much of it goes to paying your cards", msg_prefix=page)
        self.assertIn("৳80,000 came in: how much is for your cards?", [a.title for a in al.build(self.me, self.now)])

    def test_the_choices_are_the_plans_own_sums(self):
        self.income("300000")
        a = self.ask()
        setup = pl.prepare(self.me, self.now)
        plan = pl.simulate(setup, *pl.saved(self.profile(), self.now))
        self.assertEqual([(c.kind, c.amount, c.cost) for c in a.choices][0], ("usual", D(30000), plan.cost))
        every = a.choices[1]
        self.assertEqual((every.kind, every.amount % 100), ("all", 0))
        nxt = date(2027, 1, 23)
        self.assertTrue(all(b.rolled == b.short == 0 for m in every.plan.months for b in m.bills if b.due < nxt))
        less = pl.simulate(setup, 30000, {"2026-12": every.amount - 200})           # ৳200 less isn't enough
        self.assertTrue(any(b.rolled + b.short for m in less.months for b in m.bills if b.due < nxt))
        self.assertEqual(a.saves, plan.cost - every.cost)
        self.assertGreater(a.saves, 0)

    def test_the_answer_is_this_months_money_and_asked_once(self):
        self.income()
        r = self.answer(amount="45,000")
        self.assertContains(r, "Saved: ৳45,000 for your cards in December")
        data = self.profile().card_plan
        self.assertEqual((data["monthly"], data["months"]), ("30000", {"2026-12": "45000"}))
        self.assertEqual((self.plan().months[0].budget, self.plan().months[1].budget), (D(45000), D(30000)))
        self.assertIsNone(self.ask())
        self.income("9000")                                                            # under a third of the usual: not worth a question
        self.assertIsNone(self.ask())
        self.income("15000")                                                           # …but a bonus is; both together
        a = self.ask()
        self.assertEqual((a.total, a.now, a.choices[0].kind), (D(24000), D(45000), "now"))

    def test_whats_paid_already_isnt_counted_twice(self):
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="10000")
        self.income()
        a = self.ask()
        self.assertEqual((a.now, a.paid), (D(20000), D(10000)))
        self.answer(amount="40000")
        m = self.plan().months[0]
        self.assertEqual((m.budget, m.paid, m.whole), (D(40000), D(10000), D(50000)))

    def test_every_month_from_now_on_and_the_payday(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.income()
        a = self.ask()
        self.assertFalse(a.set)
        self.assertEqual(a.payday, 23)
        self.answer(amount="35000", usual="1", payday="23")
        data = self.profile().card_plan
        self.assertEqual((data["monthly"], data["months"], data["payday"], data["since"]), ("35000", {}, 23, "2026-12-23"))
        self.assertContains(self.client.get(reverse("card_plan")), "35000")

    def test_left_as_it_is_and_never_again(self):
        self.income()
        before = self.plan().months[0].budget
        self.answer(action="skip")
        self.assertEqual((self.ask(), self.plan().months[0].budget), (None, before))
        self.income("70000")
        self.answer(action="never")
        self.income("60000")
        self.assertIsNone(self.ask())
        self.assertContains(self.client.get(reverse("card_plan")), "Ask again")
        self.client.post(self.url, {"action": "again", "source": "Salary"})
        self.assertIsNotNone(self.ask())

    def test_not_asked(self):
        t = self.income(day=date(2026, 11, 30))                                         # last month's money
        self.assertIsNone(self.ask())
        IncomeTransaction.objects.filter(pk=t.pk).update(date=date(2026, 12, 5))        # long ago
        self.assertIsNone(self.ask())
        IncomeTransaction.objects.filter(pk=t.pk).update(date=date(2026, 12, 28))       # still to come
        self.assertIsNone(self.ask())
        IncomeTransaction.objects.filter(pk=t.pk).update(date=DEC)
        self.assertIsNotNone(self.ask())
        Card.objects.filter(user=self.me).update(is_active=False)
        self.assertIsNone(self.ask())

    def test_bad_answers_and_only_yours(self):
        self.income()
        for bad in ("", "abc", "-5", "NaN"):
            self.assertContains(self.answer(amount=bad), "Enter an amount in taka")
        self.assertEqual(self.profile().card_plan.get("months", {}), {})
        self.assertIsNotNone(self.ask())
        for junk in ({"income": "x"}, {"income": {"done": [], "never": "Salary"}}, {"income": None}):
            self.assertEqual(len(sl.waiting(self.me, self.now, junk)), 1)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        r = self.client.post(self.url, {"action": "skip", "next": "https://evil.example/"})
        self.assertEqual(r.url, reverse("card_plan"))

    def test_an_answer_ties_in_with_what_is_kept_from_before(self):
        """The money kept from the months before stays there, on top of the answer."""
        self.set_today(date(2027, 1, 31))
        p = self.profile()
        p.card_plan["kept"] = {"month": "2027-01", "amount": "7000"}
        p.save()
        self.income(day=date(2027, 1, 31))
        was = self.plan().months[0].kept_before
        self.answer(amount="50000")
        m = self.plan().months[0]
        self.assertEqual((m.budget, m.kept_before), (D(50000), was))
