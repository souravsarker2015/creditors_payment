"""Home's figures come from one question (report.Ledger.months, core/ledgers.py, core/kept_sql.py): the same as adding each up by itself."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone

from apps.core import kept_sql
from apps.core.ledgers import everyone
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.expense.models import Expense, ExpenseCategory
from apps.income.models import IncomeSource, IncomeTransaction
from apps.overview.report import Ledger
from apps.wallets.models import Transfer, Wallet
from apps.wallets.services import balances


class MonthsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("me")
        self.today = timezone.localdate()
        self.cash = Wallet.objects.create(user=self.user, name="Cash", opening_balance=D("100.50"))
        self.bank = Wallet.objects.create(user=self.user, name="Bank", kind="bank")
        src, cat = IncomeSource.objects.create(user=self.user, name="Job"), ExpenseCategory.objects.create(user=self.user, name="Food")
        for n in range(0, 100, 9):
            d = self.today - timedelta(days=n)
            IncomeTransaction.objects.create(source=src, amount=D("1000.10") + n, date=d, wallet=self.cash)
            Expense.objects.create(user=self.user, category=cat, amount=D("33.33") + n, date=d, wallet=self.cash)
        Transfer.objects.create(user=self.user, from_wallet=self.cash, to_wallet=self.bank, amount=D(500), fee=D("7.25"), date=self.today)

    def test_the_same_as_adding_each_month_up(self):
        book = Ledger(self.user)
        for _again in range(2):                              # the second time the question's text is kept
            got = book.months(self.user, self.today)
            for part, qs, field in (("income", book.income, "amount"), ("expense", book.expense, "amount"), ("fees", book.fees, "fee")):
                want = {}
                for x in qs.values_list("date", field):
                    k = x[0].year * 12 + x[0].month
                    whole, so_far = want.get(k, (D(0), D(0)))
                    want[k] = (whole + x[1], so_far + (x[1] if x[0].day <= self.today.day else 0))
                self.assertEqual({k: v for k, v in got.get(part, {}).items()}, want, part)

    def test_a_new_record_counts_at_once(self):
        before = balances(self.user)[self.cash.pk]
        Expense.objects.create(user=self.user, category=ExpenseCategory.objects.get(), amount=D("20.05"), date=self.today, wallet=self.cash)
        self.assertEqual(balances(self.user)[self.cash.pk], before - D("20.05"))
        self.assertEqual(balances(self.user)[self.bank.pk], D(500))
        new = Wallet.objects.create(user=self.user, name="bKash", kind="mobile", opening_balance=D(9))
        self.assertEqual(balances(self.user)[new.pk], D(9))

    def test_nobody_elses_figures(self):
        other = User.objects.create_user("other")
        self.assertEqual(Ledger(other).months(other, self.today), {})
        self.assertEqual(balances(other), {})

    def test_people_with_what_is_left(self):
        c, d = Creditor.objects.create(user=self.user, name="C"), Debtor.objects.create(user=self.user, name="D", is_active=False)
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(300), date=self.today)
        CT.objects.create(creditor=c, transaction_type=CT.REPAY, amount=D(100), date=self.today)
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D(50), date=self.today)
        creditors, shops, debtors = everyone(self.user)
        self.assertEqual([(r.out, r.back, r.left) for r in creditors.rows], [(D(300), D(100), D(200))])
        self.assertEqual((len(shops.rows), len(debtors.rows), len(list(debtors.active))), (0, 1, 0))


class KeptTextTests(TestCase):
    def test_only_the_text_is_kept_and_not_too_many(self):
        User.objects.create_user("a")
        asked = []

        def build():
            asked.append(1)
            return User.objects.values_list("username")

        self.assertEqual(len(kept_sql.rows(("t", 1), build)), 1)
        User.objects.create_user("b")
        self.assertEqual(len(kept_sql.rows(("t", 1), build)), 2)
        self.assertEqual(len(asked), 1)
        for n in range(kept_sql.KEEP + 5):
            kept_sql.rows(("t", "many", n), build)
        self.assertLessEqual(len(kept_sql._texts), kept_sql.KEEP)

    def test_numbers(self):
        self.assertEqual((kept_sql.num(None), kept_sql.num(0.1 + 0.2), kept_sql.num(D("1.5"))), (D(0), D("0.30"), D("1.5")))
        self.assertIsNone(User.objects.aggregate(t=Sum("id"))["t"])
