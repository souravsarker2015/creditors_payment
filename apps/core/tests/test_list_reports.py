"""Expenses, income and My cards as a file (PDF or Excel): what the page's filters show, the total, and a file that can be brought in again."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.cards.models import Card, CardBank, CardEntry
from apps.core import sheets
from apps.expense.models import Expense, ExpenseCategory
from apps.income.models import IncomeSource, IncomeTransaction

PW = "Str0ng-pass-123"


class ListReportTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password=PW)
        self.client.login(username="me", password=PW)

    def sheet(self, name, args=(), **query):
        r = self.client.get(reverse(name, args=args), {"export": "xlsx", **query})
        self.assertIn("spreadsheetml", r["Content-Type"])
        return sheets.as_text(r.content), r.content

    def is_pdf(self, name, args=(), **query):
        r = self.client.get(reverse(name, args=args), {"export": "pdf", "sign": "1", "sign_name": "Me", "sign_second": "সজল", **query})
        self.assertEqual((r["Content-Type"], r.content[:4]), ("application/pdf", b"%PDF"))

    def test_expenses(self):
        food = ExpenseCategory.objects.create(user=self.me, name="খাবার")
        Expense.objects.create(user=self.me, category=food, amount=D("250"), date=date(2026, 5, 3), note="Hilsa")
        Expense.objects.create(user=self.me, category=food, amount=D("50"), date=date(2026, 5, 1), note="Tea")
        Expense.objects.create(user=self.me, amount=D("900"), date=date(2025, 5, 1), note="Old")
        text, content = self.sheet("expense_list", year="2026", category=food.pk)
        for part in ("খাবার", "Hilsa", "Tea", "300", "Total (2)"):
            self.assertIn(part, text)
        self.assertNotIn("Old", text)
        self.is_pdf("expense_list", year="2026")
        self.is_pdf("expense_list", q="nothing at all")                 # an empty one still opens
        # brought in by someone else: the title above the table and the total under it are no expenses
        User.objects.create_user("other", password=PW)
        self.client.login(username="other", password=PW)
        self.client.post(reverse("expense_import"), {"csv_file": SimpleUploadedFile("e.xlsx", content)})
        self.assertEqual(sorted(Expense.objects.filter(user__username="other").values_list("date", "amount", "category__name", "note")),
                         [(date(2026, 5, 1), D("50"), "খাবার", "Tea"), (date(2026, 5, 3), D("250"), "খাবার", "Hilsa")])

    def test_income(self):
        a, b = (IncomeSource.objects.create(user=self.me, name=n) for n in ("Salary", "Shop rent"))
        for source, amount, day in ((a, 1000, date(2026, 1, 5)), (a, 2000, date(2026, 2, 5)), (b, 1000, date(2025, 2, 5))):
            IncomeTransaction.objects.create(source=source, amount=D(amount), date=day, note=f"n{amount}")
        text, _content = self.sheet("income_source_list")
        for part in ("Salary", "Shop rent", "3000", "4000", "Total (2)"):
            self.assertIn(part, text)
        text, _content = self.sheet("income_source_list", year="2026")
        self.assertIn("3000", text)
        self.assertNotIn("4000", text)
        text, _content = self.sheet("income_source_detail", [a.pk], year="2026", month="1")
        self.assertIn("n1000", text)
        self.assertNotIn("n2000", text)
        self.is_pdf("income_source_list")
        self.is_pdf("income_source_detail", [a.pk], date_from="2026-01-01")

    def test_my_cards(self):
        bank = CardBank.objects.create(user=self.me, name="City Bank")
        c = Card.objects.create(user=self.me, name="City Amex", bank=bank, last4="1234", limit=D("100000"), statement_day=5, due_day=25, opening_date=date(2026, 1, 1))
        Card.objects.create(user=self.me, name="Old Visa", statement_day=5, due_day=25, opening_date=date(2026, 1, 1), is_active=False)
        CardEntry.objects.create(card=c, kind="spend", amount=D("4321"), date=date(2026, 6, 1))
        text, _content = self.sheet("card_list")
        for part in ("City Amex", "City Bank", "1234", "4321", "Old Visa", "Stopped"):
            self.assertIn(part, text)
        self.is_pdf("card_list")
        User.objects.create_user("other", password=PW)
        self.client.login(username="other", password=PW)
        self.assertNotIn("City Amex", self.sheet("card_list")[0])

    def test_the_download_menus(self):
        Expense.objects.create(user=self.me, amount=D("900"), date=date(2025, 5, 1), note="Old")
        r = self.client.get(reverse("expense_list"), {"year": "2025", "page": "1"})
        self.assertContains(r, "?year=2025&export=pdf")
