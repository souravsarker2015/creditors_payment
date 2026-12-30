"""Money report: a month or a year of money in and out."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.core import sheets
from apps.contributors.models import Contribution, Contributor
from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.expense.models import Expense, ExpenseCategory
from apps.household.models import HouseholdMember, Purchase
from apps.income.models import IncomeSource, IncomeTransaction

User = get_user_model()


class MoneyReportTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rahim", password="pw")
        self.client.force_login(self.user)
        job = IncomeSource.objects.create(user=self.user, name="Salary")
        IncomeTransaction.objects.create(source=job, amount=D("50000"), date=date(2025, 3, 1))
        IncomeTransaction.objects.create(source=job, amount=D("50000"), date=date(2025, 4, 1))
        brother = Contributor.objects.create(user=self.user, name="Brother")
        Contribution.objects.create(contributor=brother, amount=D("5000"), date=date(2025, 3, 10))
        rent = ExpenseCategory.objects.create(user=self.user, name="Rent")
        Expense.objects.create(user=self.user, category=rent, amount=D("15000"), date=date(2025, 3, 5))
        Expense.objects.create(user=self.user, amount=D("700"), date=date(2025, 3, 20))
        Purchase.objects.create(user=self.user, amount=D("3000"), date=date(2025, 3, 7))
        mother = HouseholdMember.objects.create(user=self.user, name="Mother")
        Purchase.objects.create(user=self.user, buyer=mother, amount=D("999"), date=date(2025, 3, 8))   # her money, not mine
        bank = Creditor.objects.create(user=self.user, name="Bank")
        CreditorTx.objects.create(creditor=bank, transaction_type=CreditorTx.BORROW, amount=D("20000"), date=date(2025, 3, 2))
        other = User.objects.create_user("karim", password="pw")
        Expense.objects.create(user=other, amount=D("123456"), date=date(2025, 3, 5))

    def test_a_month(self):
        r = self.client.get(reverse("money_report"), {"month": "2025-03"})
        self.assertEqual(r.status_code, 200)
        c = r.context
        self.assertEqual(c["in_total"], D("55000"))
        self.assertEqual(c["out_total"], D("18700"))
        self.assertEqual(c["net"], D("36300"))
        self.assertEqual(c["savings_rate"], 66)
        self.assertEqual([row["label"] for row in c["out_rank"]], ["Rent", "Bazar (household)", "No category"])
        self.assertEqual(c["loans"]["borrowed"], D("20000"))
        self.assertEqual(c["biggest"][0]["amount"], D("15000"))
        self.assertContains(r, "March 2025")
        self.assertNotContains(r, "1,23,456")

    def test_compares_with_the_month_before(self):
        c = self.client.get(reverse("money_report"), {"month": "2025-04"}).context
        self.assertEqual(c["in_total"], D("50000"))
        self.assertEqual(c["prev_in"], D("55000"))
        self.assertEqual(c["prev_out"], D("18700"))

    def test_a_year_has_twelve_months(self):
        c = self.client.get(reverse("money_report"), {"year": "2025"}).context
        self.assertEqual(len(c["months"]), 12)
        self.assertEqual(c["months"][2]["in"], D("55000"))
        self.assertEqual(c["months"][3]["net"], D("50000"))
        self.assertEqual(c["in_total"], D("105000"))

    def test_excel(self):
        r = self.client.get(reverse("money_report"), {"month": "2025-03", "format": "xlsx"})
        self.assertEqual(r["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("money-report-2025-03.xlsx", r["Content-Disposition"])
        body = sheets.as_text(r.content)
        self.assertIn("Rent,15000", body)
        self.assertIn("Salary,50000", body)

    def test_bad_period_falls_back_to_this_month_and_empty_is_friendly(self):
        r = self.client.get(reverse("money_report"), {"month": "junk", "year": "99"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["kind"], "month")
        self.assertContains(r, "Nothing was written down for this month")

    def test_needs_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("money_report")).status_code, 302)


class BiggestSpendsIncludeCardsTests(TestCase):
    """Something bought on a credit card is spending ("Where it went" counts it), so a big one shows in "Biggest spends"."""

    def test_card_purchase_is_among_the_biggest(self):
        from apps.cards.models import Card, CardBank, CardEntry

        user = User.objects.create_user("rina", password="pw")
        self.client.force_login(user)
        card = Card.objects.create(user=user, name="UCB Visa", bank=CardBank.objects.create(user=user, name="UCB"),
                                   statement_day=5, due_day=25, limit=D("100000"), opening_date=date(2026, 1, 1))
        Expense.objects.create(user=user, amount=D("500"), date=date(2026, 3, 4))
        tv = CardEntry.objects.create(card=card, kind="spend", amount=D("42000"), date=date(2026, 3, 9), note="TV")
        CardEntry.objects.create(card=card, kind="pay", amount=D("90000"), date=date(2026, 3, 10))   # a bill paid isn't spending
        r = self.client.get(reverse("money_report"), {"month": "2026-03"})
        top = r.context["biggest"]
        self.assertEqual([row["amount"] for row in top], [D("42000"), D("500")])
        self.assertEqual(top[0]["url"], reverse("card_entry_detail", args=[tv.pk]))
        self.assertContains(r, "UCB Visa")


class DifferenceTests(TestCase):
    """What made the difference: what was spent more or less on than in the period before (report.differences)."""

    def setUp(self):
        self.me = User.objects.create_user("diff", password="pw12345!")
        self.client.force_login(self.me)
        self.food, self.trip = (ExpenseCategory.objects.create(user=self.me, name=n) for n in ("Food", "Trip"))
        add = lambda c, a, d: Expense.objects.create(user=self.me, category=c, amount=a, date=d)  # noqa: E731
        add(self.food, 9000, date(2026, 5, 10))
        add(self.trip, 20000, date(2026, 4, 3))
        add(self.food, 6000, date(2026, 4, 28))
        add(self.food, 20, date(2026, 5, 20))

    def report(self, today, **query):
        from apps.overview.report import _period, build

        kind, start, end = ("month", date(2026, 5, 1), date(2026, 5, 31)) if not query else ("year", date(2026, 1, 1), date(2026, 12, 31))
        return build(self.me, kind, start, end, today)

    def test_up_down_and_in_all(self):
        c = self.report(date(2026, 6, 15))["changes"]
        self.assertEqual([(r.name, r.before, r.now, r.diff) for r in c["up"]], [("Food", 6000, 9020, 3020)])
        self.assertEqual([(r.name, r.before, r.now) for r in c["down"]], [("Trip", 20000, 0)])
        self.assertEqual(c["less"], 16980)

    def test_a_month_still_running_is_compared_with_the_same_days(self):
        c = self.report(date(2026, 5, 12))["changes"]              # 1–12 May with 1–12 April: the 28 April food isn't in it
        self.assertEqual([(r.name, r.before, r.now) for r in c["up"]], [("Food", 0, 9000)])

    def test_nothing_before_nothing_said(self):
        self.assertIsNone(self.report(date(2026, 12, 30), year=1)["changes"])

    def test_the_page_and_the_sheet(self):
        url = reverse("money_report") + "?month=2026-05"
        r = self.client.get(url)
        for text in ("What made the difference", "৳16,980 less spent.", "was ৳20,000, nothing now", "was ৳6,000, now ৳9,020"):
            self.assertContains(r, text)
        self.assertIn("What made the difference", sheets.as_text(self.client.get(url + "&format=xlsx").content))


class MoneyReportFileTests(TestCase):
    """The same report as a file: one table in parts, in Bangla or English, with your own look and a place to sign."""

    setUp = MoneyReportTests.setUp

    def rows(self, query):
        r = self.client.get(reverse("money_report") + query + "&export=xlsx&file_lang=en")
        self.assertEqual(r.status_code, 200)
        return r, sheets.as_text(r.content)

    def test_a_month_in_parts(self):
        r, body = self.rows("?month=2025-03")
        self.assertIn("money-report-2025-03", r["Content-Disposition"])
        for text in ("Where it came from,55000", "Salary,50000", "Where it went,18700", "Rent,15000", "Loans", "Borrowed,20000", "Saved,36300"):
            self.assertIn(text, body)
        self.assertNotIn("Paid back,0", body)

    def test_before_and_what_was_spent_then_only(self):
        rent = ExpenseCategory.objects.get(name="Rent")
        Expense.objects.create(user=self.user, category=rent, amount=D("16000"), date=date(2025, 4, 5))
        _r, body = self.rows("?month=2025-04")
        self.assertRegex(body, r"Rent,16000,[^,\n]*,15000,1000")
        self.assertRegex(body, r"Bazar \(household\),0,[^,\n]*,3000,-3000")

    def test_two_things_with_one_name_stay_apart(self):
        fees = ExpenseCategory.objects.create(user=self.user, name="Bazar (household)")
        Expense.objects.create(user=self.user, category=fees, amount=D("40"), date=date(2025, 4, 5))
        _r, body = self.rows("?month=2025-04")
        self.assertRegex(body, r"Bazar \(household\),40,[^,\n]*,0,40")
        self.assertRegex(body, r"Bazar \(household\),0,[^,\n]*,3000,-3000")

    def test_a_year_and_the_pdf_in_bangla(self):
        _r, body = self.rows("?year=2025")
        self.assertIn("March,36300", body)
        for query in ("?year=2025", "?month=2025-03&sign=1&sign_name=Rahim"):
            r = self.client.get(reverse("money_report") + query + "&export=pdf&file_lang=bn")
            self.assertEqual(r["Content-Type"], "application/pdf")
            self.assertIn("-bangla", r["Content-Disposition"])

    def test_the_page_offers_it_only_when_there_is_something(self):
        self.assertContains(self.client.get(reverse("money_report"), {"month": "2025-03"}), "month=2025-03&export=pdf")
        self.assertNotContains(self.client.get(reverse("money_report"), {"month": "2024-03"}), "export=pdf")

    def test_its_look_can_be_set(self):
        Expense.objects.create(user=self.user, amount=D("10"), date=date.today())
        page = self.client.get(reverse("file_look", args=["money_report"]))
        self.assertContains(page, "fl-part")
