"""Extra money came (overview/extra_money.py): how it's split, kept, and ticked off."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.core.forecast import Item, build
from apps.creditors.models import Transaction as CT
from apps.expense.models import RecurringExpense
from apps.goals.models import GoalEntry, SavingsGoal
from apps.income.models import IncomeSource, IncomeTransaction
from apps.shops.models import Shop, Transaction as ST
from apps.wallets.models import Wallet

from ..extra_money import _room, kept, split
from ..pay_back import now_plan
from .test_pay_back_more import TODAY, Base


def names(sp):
    return [(p.name, p.amount) for p in sp.parts]


class SplitTests(Base):
    def test_nobody_owed_and_no_goal(self):
        sp = split(self.me, D(1000), today=TODAY)
        self.assertEqual((sp.keep, sp.save, sp.mine, sp.parts), (0, 500, 500, []))
        sp = split(self.me, D(1000), share=0, today=TODAY)
        self.assertEqual((sp.save, sp.mine), (0, 1000))

    def test_goals_the_late_one_first(self):
        SavingsGoal.objects.create(user=self.me, name="Trip", target_amount=D(5000))
        SavingsGoal.objects.create(user=self.me, name="Laptop", target_amount=D(300), target_date=TODAY - timedelta(days=5))
        sp = split(self.me, D(1000), share=100, today=TODAY)
        self.assertEqual(names(sp), [("Laptop", 300), ("Trip", 700)])
        self.assertTrue(sp.goals[0].all and sp.goals[0].late)

    def test_who_is_owed_comes_by_the_plan(self):
        self.borrow("Late", 3000, TODAY - timedelta(days=5))
        self.borrow("Later", 9000, TODAY + timedelta(days=90))
        self.keep(monthly="2000")
        sp = split(self.me, D(5000), share=0, today=TODAY)
        # this month's own 2000 goes to Late already, so of the extra: its last 1000, and 4000 to Later
        self.assertEqual(names(sp), [("Late", 1000), ("Later", 4000)])
        self.assertEqual((sp.keep, sp.save, sp.mine), (0, 0, 0))
        self.assertEqual(sp.sooner, 2)                    # 12000 at 2000: 6 months; 7000 of it: 4
        self.assertEqual(sum(p.amount for p in sp.parts), 5000)

    def test_savings_wait_while_something_costs(self):
        self.borrow("Free", 5000)
        self.assertEqual(split(self.me, D(1000), today=TODAY).share, 10)
        self.borrow("Bank", 5000, interest_type="MONTHLY", interest_basis="PERCENTAGE", interest_rate=D(2))
        sp = split(self.me, D(1000), today=TODAY)
        self.assertEqual((sp.share, sp.to_debts), (0, 1000))

    def test_more_than_everyone_is_owed(self):
        self.borrow("Karim", 2000)
        sp = split(self.me, D(5000), today=TODAY)
        self.assertEqual((sp.to_debts, sp.save, sp.mine), (2000, 1500, 1500))
        self.assertTrue(sp.debts[0].all)

    def test_without_a_monthly_amount(self):
        self.borrow("Karim", 2000, TODAY)
        sp = split(self.me, D(500), share=0, today=TODAY)
        self.assertEqual((names(sp), sp.clear, sp.sooner), ([("Karim", 500)], None, 0))

    def test_what_the_rent_needs_is_kept(self):
        Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(1000))
        self.borrow("Karim", 20000, TODAY + timedelta(days=200))
        RecurringExpense.objects.create(user=self.me, amount=D(6000), frequency="MONTHLY", next_run_date=TODAY + timedelta(days=10))
        sp = split(self.me, D(10000), share=0, today=TODAY)
        self.assertEqual((sp.keep, sp.to_debts), (5000, 5000))
        self.assertEqual(sp.why[0], TODAY + timedelta(days=10))
        inside = split(self.me, D(1000), inside=True, share=0, today=TODAY)       # it's the 1000 in the wallet: all needed
        self.assertEqual((inside.keep, inside.to_debts), (1000, 0))

    def test_paying_what_is_due_soon_needs_nothing_kept(self):
        Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(0))
        self.borrow("Karim", 8000, TODAY + timedelta(days=10))
        sp = split(self.me, D(5000), share=0, today=TODAY)
        self.assertEqual((sp.keep, names(sp)), (0, [("Karim", 5000)]))
        sp = split(self.me, D(5000), share=20, today=TODAY)                       # savings only from what isn't due
        self.assertEqual((sp.save, sp.to_debts), (0, 5000))
        self.assertTrue(sp.cut)

    def test_the_parts_always_make_the_whole(self):
        Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(700))
        self.card(spent=10000)
        self.borrow("Karim", 8000, TODAY + timedelta(days=20))
        self.borrow("Bank", 5000, interest_type="MONTHLY", interest_basis="PERCENTAGE", interest_rate=D(2))
        SavingsGoal.objects.create(user=self.me, name="Trip", target_amount=D(900))
        for monthly in ({}, {"monthly": "3000"}):
            self.keep(**monthly)
            for amount in ("99.99", "2500", "12345.67", "60000"):
                for share in (None, 0, 20, 100):
                    for order in ("date", "interest", "small"):
                        sp = split(self.me, D(amount), share=share, order=order, today=TODAY)
                        with self.subTest(monthly=monthly, amount=amount, share=share, order=order):
                            self.assertEqual(sp.keep + sp.to_debts + sp.save + sp.mine, D(amount))
                            self.assertTrue(min(sp.keep, sp.save, sp.mine) >= 0)
                            self.assertTrue(all(p.amount > 0 for p in sp.parts))

    def test_room_without_wallets(self):
        f = build(D(0), [Item(TODAY, D(-500), "Rent")], TODAY, 30, tracked=False)
        self.assertEqual(_room(f, D(1000), False, 20, lambda m: {}), (0, None, 200))


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.page = reverse("extra_money")
        self.karim = self.borrow("Karim", 6000, TODAY + timedelta(days=60))
        self.baki = Shop.objects.create(user=self.me, name="Store")
        ST.objects.create(shop=self.baki, transaction_type=ST.PURCHASE, amount=D(1000), date=TODAY)
        self.keep(monthly="1000")

    def decide(self, **data):
        return self.client.post(reverse("extra_money_save"), {"amount": "5000", "save": "0", "order": "date", **data}, follow=True)

    def test_empty_then_a_split(self):
        s = IncomeSource.objects.create(user=self.me, name="Eid bonus")
        IncomeTransaction.objects.create(source=s, amount=D(5000), date=TODAY)
        self.assertContains(self.client.get(self.page), "Eid bonus")
        page = self.client.get(self.page + "?amount=5000&in=1")
        self.assertContains(page, "Karim")
        self.assertContains(page, "Do it this way")
        for odd in ("abc", "-4", "0", "1e99"):
            self.assertEqual(self.client.get(self.page, {"amount": odd, "save": "7", "order": "x"}).status_code, 200)

    def test_kept_paid_and_done(self):
        page = self.decide()
        self.assertEqual(names(page.context["sp"]), [("Karim", 5000)])
        self.assertIn("record=REPAY&amount=5000.00#record", page.context["sp"].debts[0].act)
        CT.objects.create(creditor=self.karim, transaction_type=CT.REPAY, amount=D(2000), date=TODAY)
        sp = kept(self.me, TODAY)
        self.assertEqual((sp.debts[0].paid, sp.debts[0].left, sp.done, sp.finished), (2000, 3000, 2000, False))
        CT.objects.create(creditor=self.karim, transaction_type=CT.REPAY, amount=D(3500), date=TODAY)
        page = self.client.get(self.page)
        self.assertTrue(page.context["sp"].finished)
        self.assertContains(page, "All given out")
        # it was on top: of this month's own 1000 only what's above the 5000 counts
        self.assertEqual(now_plan(self.me, TODAY)[2], 500)
        self.assertContains(self.client.get(self.url), "Your extra money")
        self.client.post(reverse("extra_money_save"), {"off": "done"})
        self.assertIsNone(kept(self.me, TODAY))
        self.assertEqual(UserProfile.objects.get(user=self.me).pay_back["monthly"], "1000")

    def test_a_goal_and_a_deleted_one(self):
        g = SavingsGoal.objects.create(user=self.me, name="Trip", target_amount=D(9000))
        self.decide(save="50")
        self.assertEqual([p.amount for p in kept(self.me, TODAY).goals], [2500])
        GoalEntry.objects.create(goal=g, kind=GoalEntry.DEPOSIT, amount=D(2500), date=TODAY)
        self.assertTrue(kept(self.me, TODAY).goals[0].done)
        self.assertContains(self.client.get(reverse("goal_detail", args=[g.pk]) + "?amount=250.00"), 'value="250.00"')
        g.delete()
        self.karim.delete()
        self.assertEqual(kept(self.me, TODAY).goals, [])
        self.assertEqual(self.client.get(self.page).status_code, 200)

    def test_odd_things_kept(self):
        for odd in ("x", 3, {}, {"amount": "x"}, {"amount": "5", "since": "yesterday"}, {"amount": "5", "since": "2020-01-01T00:00:00+00:00"},
                    {"amount": "5", "since": "2026-11-10T00:00:00"}, {"amount": "5", "since": "2099-11-10T00:00:00+00:00", "parts": [3, ["creditor"], ["x", 1, "2"], ["creditor", 1, "z"]]}):
            self.keep(monthly="1000", extra=odd)
            for url in (self.page, self.url):
                self.assertEqual(self.client.get(url).status_code, 200, odd)

    def test_it_is_yours(self):
        self.decide()
        self.client.force_login(User.objects.create_user("other", password="pw-12345!"))
        self.assertNotContains(self.client.get(self.page), "Karim")
        self.assertEqual(self.client.get(reverse("extra_money_save")).status_code, 405)
