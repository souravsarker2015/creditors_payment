"""A shop's statement as a PDF or Excel file (core/statements.py)."""
import io
from datetime import date
from decimal import Decimal as D

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from ..models import Shop, Transaction


class StatementFileTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="x-long-pass-1")
        self.client.force_login(self.me)
        self.shop = Shop.objects.create(user=self.me, name="Bismillah Store")
        for kind, amount, day in (("PURCHASE", "1000", date(2026, 11, 3)), ("PAYMENT", "400", date(2026, 11, 20)), ("PURCHASE", "250", date(2026, 12, 5))):
            Transaction.objects.create(shop=self.shop, transaction_type=kind, amount=D(amount), date=day)
        self.url = reverse("shop_statement", args=[self.shop.pk])

    def cells(self, query):
        r = self.client.get(self.url + query)
        self.assertEqual(r.status_code, 200)
        return [c for row in openpyxl.load_workbook(io.BytesIO(b"".join(r) if r.streaming else r.content)).active.iter_rows(values_only=True) for c in row if c is not None]

    def test_excel_with_the_balance(self):
        got = self.cells("?export=xlsx")
        self.assertTrue(any("Bismillah Store" in str(c) for c in got))
        self.assertIn(850, [float(c) for c in got if isinstance(c, (int, float))])

    def test_one_month_starts_from_what_was_owed(self):
        nums = [float(c) for c in self.cells("?export=xlsx&year=2026&month=12") if isinstance(c, (int, float))]
        self.assertIn(600, nums)
        self.assertIn(850, nums)

    def test_pdf_the_buttons_and_only_your_own(self):
        r = self.client.get(self.url + "?export=pdf")
        self.assertTrue((b"".join(r) if r.streaming else r.content).startswith(b"%PDF"))
        self.assertContains(self.client.get(self.url), "export=pdf")
        self.client.force_login(User.objects.create_user("other", password="x-long-pass-1"))
        self.assertEqual(self.client.get(self.url + "?export=pdf").status_code, 404)
