"""A contributor's statement as a PDF or Excel file (core/statements.respond_given): what they gave, added up as it goes."""
import io
from datetime import date
from decimal import Decimal as D

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from ..models import Contribution, Contributor


class StatementFileTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="x-long-pass-1")
        self.client.force_login(self.me)
        self.c = Contributor.objects.create(user=self.me, name="Uncle Karim")
        for amount, day in (("1000", date(2026, 11, 3)), ("500", date(2026, 12, 5))):
            Contribution.objects.create(contributor=self.c, amount=D(amount), date=day)
        self.url = reverse("contributor_statement", args=[self.c.pk])

    def nums(self, query):
        r = self.client.get(self.url + query)
        ws = openpyxl.load_workbook(io.BytesIO(b"".join(r) if r.streaming else r.content)).active
        return [float(c) for row in ws.iter_rows(values_only=True) for c in row if isinstance(c, (int, float))]

    def test_the_total_so_far(self):
        self.assertIn(1500, self.nums("?export=xlsx"))
        got = self.nums("?export=xlsx&year=2026&month=12")
        self.assertIn(1000, got)                 # brought forward
        self.assertIn(500, got)

    def test_pdf_the_buttons_and_only_your_own(self):
        r = self.client.get(self.url + "?export=pdf")
        self.assertTrue((b"".join(r) if r.streaming else r.content).startswith(b"%PDF"))
        self.assertContains(self.client.get(self.url), "export=pdf")
        self.client.force_login(User.objects.create_user("other", password="x-long-pass-1"))
        self.assertEqual(self.client.get(self.url + "?export=pdf").status_code, 404)
