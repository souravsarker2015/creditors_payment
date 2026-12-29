"""Your year (overview/year.py): the year on one page, who owed what then and now, and budgets from what was spent."""
from datetime import date, timedelta
from decimal import Decimal as D
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from apps.budgets.models import Budget
from apps.cards.models import Card, CardEntry
from apps.core.ledgers import everyone
from apps.creditors.models import Creditor, Transaction
from apps.expense.models import Expense, ExpenseCategory
from apps.household.models import Purchase
from apps.income.models import IncomeSource, IncomeTransaction
from apps.overview import year

TODAY = date(2026, 12, 29)


class TidyTests(SimpleTestCase):
    def test_rounded_up_to_an_easy_figure(self):
        self.assertEqual([year.tidy(D(x)) for x in ("1", "100", "101", "1999", "2000", "2001", "12345")], [100, 100, 200, 2000, 2000, 2500, 12500])


class YearTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        for where in ("django.utils.timezone.localdate",):
            p = patch(where, return_value=TODAY)
            p.start()
            self.addCleanup(p.stop)
        self.food = ExpenseCategory.objects.create(user=self.me, name="Food")
        job = IncomeSource.objects.create(user=self.me, name="Job")
        for m, came, went in ((1, 50000, 30000), (2, 50000, 60000), (12, 50000, 9000)):
            IncomeTransaction.objects.create(source=job, amount=D(came), date=date(2026, m, 5))
            Expense.objects.create(user=self.me, category=self.food, amount=D(went), date=date(2026, m, 10))
        Expense.objects.create(user=self.me, category=self.food, amount=D(1000), date=date(2025, 6, 1))
        self.url = reverse("year")

    def test_the_figures_are_the_reports(self):
        c = self.client.get(self.url).context
        full = self.client.get(reverse("money_report") + "?year=2026").context
        self.assertEqual((c["in_total"], c["out_total"], c["net"]), (full["in_total"], full["out_total"], full["net"]))
        self.assertEqual(c["net"], D(51000))

    def test_worth_knowing(self):
        r = self.client.get(self.url)
        self.assertContains(r, "Best month: January")
        self.assertContains(r, "Costliest month: February")
        self.assertContains(r, "Biggest purchase: ৳60,000")

    def test_days_without_spending(self):
        self.assertEqual(year._quiet_days(self.me, date(2026, 1, 1), TODAY), ((TODAY - date(2026, 1, 10)).days + 1 - 3, (date(2026, 12, 10) - date(2026, 2, 10)).days - 1))

    def test_january_opens_on_the_year_that_ended(self):
        r = RequestFactory().get("/year/")
        self.assertEqual(year.year_from(r, date(2027, 1, 3)), 2026)
        self.assertEqual(year.year_from(r, date(2027, 2, 1)), 2027)
        self.assertEqual(year.year_from(RequestFactory().get("/year/?year=2030"), date(2027, 2, 1)), 2027)

    def test_an_empty_year_says_so(self):
        self.assertContains(self.client.get(self.url + "?year=2020"), "Nothing was written down for this year.")

    def test_who_owed_what_then_and_now(self):
        karim = Creditor.objects.create(user=self.me, name="Karim")
        Transaction.objects.create(creditor=karim, transaction_type="BORROW", amount=D(9000), date=date(2025, 5, 1))
        Transaction.objects.create(creditor=karim, transaction_type="REPAY", amount=D(4000), date=date(2026, 5, 1))
        card = Card.objects.create(user=self.me, name="Visa", limit=D(100000), statement_day=5, due_day=20)
        CardEntry.objects.create(card=card, kind="spend", amount=D(700), date=date(2025, 12, 1))
        CardEntry.objects.create(card=card, kind="spend", amount=D(300), date=date(2026, 12, 1))
        got = {d.name: (d.before, d.now, d.tone) for d in year.debts(self.me, date(2026, 1, 1), TODAY)}
        self.assertEqual(got, {"You owe people": (D(9000), D(5000), "good"), "On your credit cards": (D(700), D(1000), "critical")})
        self.assertEqual(sum(r.left for r in everyone(self.me)[0].active), D(5000))

    def test_budget_ideas_are_a_months_average(self):
        Purchase.objects.create(user=self.me, amount=D(11000), date=date(2026, 3, 1))
        Budget.objects.create(user=self.me, scope="bazar", amount=D(900))
        got = {i["key"]: i for i in year.ideas(self.me, 2026, TODAY)}
        self.assertEqual(got["expenses"]["average"].quantize(D(1)), D(8182))         # 90,000 over January to November: December isn't over
        self.assertEqual((got["bazar"]["average"], got["bazar"]["amount"], got["bazar"]["now"]), (D(1000), D(1000), D(900)))
        self.assertEqual(got[str(self.food.pk)]["amount"], D(8500))

    def test_someone_who_began_late_isnt_averaged_over_empty_months(self):
        other = get_user_model().objects.create_user("late", password="pw12345!")
        Expense.objects.create(user=other, amount=D(3000), date=date(2026, 10, 3))
        self.assertEqual(year.ideas(other, 2026, TODAY)[0]["average"], D(1500))

    def test_only_the_ticked_budgets_are_set(self):
        Budget.objects.create(user=self.me, scope="expenses", amount=D(5), alert_at=70)
        r = self.client.post(reverse("year_budgets"), {"year": "2026", "pick": ["expenses", str(self.food.pk)], "amount_expenses": "9,000", f"amount_{self.food.pk}": "8500",
                                                       "amount_bazar": "700"}, follow=True)
        self.assertContains(r, "2 budgets are set")
        self.assertEqual({(b.scope, b.category_id, b.amount, b.alert_at) for b in Budget.objects.filter(user=self.me)},
                         {("expenses", None, D(9000), 70), ("category", self.food.pk, D(8500), 80)})

    def test_someone_elses_category_and_a_wrong_amount(self):
        theirs = ExpenseCategory.objects.create(user=get_user_model().objects.create_user("you", password="pw12345!"), name="Theirs")
        r = self.client.post(reverse("year_budgets"), {"pick": [str(theirs.pk), "bazar"], f"amount_{theirs.pk}": "10", "amount_bazar": "0"}, follow=True)
        self.assertContains(r, "These need an amount")
        self.assertFalse(Budget.objects.exists())
        self.assertContains(self.client.post(reverse("year_budgets"), follow=True), "Tick the budgets you want first.")

    def test_the_files(self):
        self.assertEqual(self.client.get(self.url + "?export=pdf")["Content-Type"], "application/pdf")
        self.assertEqual(self.client.get(self.url + "?export=xlsx").status_code, 200)

    def test_the_bell_in_the_first_days_of_january(self):
        self.assertEqual(year.bell(self.me, date(2027, 1, 10), 10), 2026)
        for day, days in ((date(2027, 1, 11), 10), (date(2027, 1, 1), 0), (date(2026, 12, 31), 10), (date(2028, 1, 1), 10)):
            self.assertIsNone(year.bell(self.me, day, days))
