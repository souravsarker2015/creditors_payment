"""Every kind of file can be given a look (core/filelook.KINDS): its page opens, shows the person's own records and changes the real file."""
from datetime import timedelta
from decimal import Decimal as D
import io

import openpyxl
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.cards.models import Card, CardEntry, EntryKind, Merchant
from apps.contributors.models import Contribution, Contributor
from apps.core.filelook import KINDS
from apps.core.models import FileLook
from apps.creditors.models import Creditor, Transaction
from apps.expense.models import Expense
from apps.household.models import HouseholdMember, Purchase
from apps.income.models import IncomeSource, IncomeTransaction
from apps.wallets.models import Wallet


class EveryKindTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("every", password="pw")
        today, u = timezone.localdate(), cls.user
        old = today - timedelta(days=50)
        cash = Wallet.objects.create(user=u, name="Cash", opening_balance=3000, opening_date=old)
        Expense.objects.create(user=u, amount=500, date=today, note="Rickshaw", wallet=cash)
        src = IncomeSource.objects.create(user=u, name="Salary")
        IncomeTransaction.objects.create(source=src, amount=50000, date=today)
        m = HouseholdMember.objects.create(user=u, name="Bhai", phone="01711")
        Purchase.objects.create(user=u, amount=800, date=today, buyer=m, description="Rice")
        c = Contributor.objects.create(user=u, name="Uncle")
        Contribution.objects.create(contributor=c, amount=1000, date=today)
        Transaction.objects.create(creditor=Creditor.objects.create(user=u, name="Karim"), transaction_type="BORROW", amount=900, date=today)
        card = Card.objects.create(user=u, name="City Amex", statement_day=5, due_day=25, limit=D("100000"), opening_date=today - timedelta(days=100))
        shop = Merchant.objects.create(user=u, name="Rahim Store")
        for day in (old, today):
            CardEntry.objects.create(card=card, kind=EntryKind.MERCHANT, merchant=shop, amount=2000, fee=40, date=day)
        cls.new = [k for k, kind in KINDS.items() if kind.page]

    def setUp(self):
        self.client.force_login(self.user)

    def form(self, look):
        """The page's own form, as it stands."""
        got = self.client.get(reverse("file_look", args=[look])).context
        cols = [c["key"] for c in got["columns"]]
        return cols, {"top_side": "left", "bottom_side": "left", "paper": "A4", "text_size": "", "table_size": "", "colour": "", "numbers": "", "upright": "False",
                      "show": [p[0] for p in got["parts"]], "col": cols, **{f"on_{c}": "1" for c in cols}}

    def test_every_column_has_a_name_of_its_own(self):
        for look in self.new:
            columns = self.client.get(reverse("file_look", args=[look])).context["columns"]
            self.assertNotIn("", [c["key"] for c in columns], look)
            self.assertGreater(len(columns), 1, look)

    def test_the_page_opens_and_the_look_is_put_on_the_file(self):
        for look in self.new:
            cols, data = self.form(look)
            data.update(top_text="Sarker {name} {date}", title="Mine", **{f"label_{cols[-1]}": "Zed"})
            data.pop(f"on_{cols[0]}")
            page = self.client.post(reverse("file_look_preview", args=[look]), data)
            self.assertContains(page, "Sarker every", msg_prefix=look)
            self.assertContains(page, "Zed", msg_prefix=look) if look not in ("cards",) else None      # its last column is for Excel only
            self.assertRedirects(self.client.post(reverse("file_look", args=[look]), data), reverse("file_look", args=[look]) + "?file_lang=en")
            kind = KINDS[look]
            args, query = kind.of(self.user) if kind.of else ([], {})
            got = self.client.get(reverse(kind.page, args=args), {**query, "export": "xlsx"})
            sheet = [[v for v in row if v not in (None, "")] for row in openpyxl.load_workbook(io.BytesIO(got.content)).active.iter_rows(values_only=True)]
            flat = [str(v) for row in sheet for v in row]
            self.assertIn("Mine", flat, look)
            self.assertIn("Zed", flat, look)
            self.assertTrue(any(v.startswith("Sarker every") for v in flat), look)
            self.assertTrue(self.client.get(reverse(kind.page, args=args), {**query, "export": "pdf"}).content.startswith(b"%PDF"), look)

    def test_without_a_look_nothing_is_different(self):
        self.assertFalse(FileLook.objects.exists())
        got = self.client.get(reverse("expense_list"), {"export": "xlsx"})
        self.assertIn("Expenses", str(openpyxl.load_workbook(io.BytesIO(got.content)).active["A1"].value))

    def test_nothing_of_that_kind_yet(self):
        self.client.force_login(User.objects.create_user("new", password="pw"))
        for look, kind in KINDS.items():
            got = self.client.get(reverse("file_look", args=[look]))
            if kind.of:
                self.assertRedirects(got, reverse("file_looks"), msg_prefix=look)
            else:
                self.assertEqual(got.status_code, 200, look)

    def test_the_list_of_them_all(self):
        FileLook.objects.create(user=self.user, key="expenses", title="Mine")
        page = self.client.get(reverse("file_looks"))
        for look in KINDS:
            self.assertContains(page, f'href="{reverse("file_look", args=[look])}"')
        self.assertContains(page, "Yours", count=1)

    def test_the_menus_lead_there(self):
        for name, args, look in (("expense_list", [], "expenses"), ("household_purchase_all", [], "bazar"), ("card_list", [], "cards"), ("income_source_list", [], "income_sources"),
                                 ("household_member_list", [], "members"), ("contributor_list", [], "contributors")):
            self.assertContains(self.client.get(reverse(name, args=args)), reverse("file_look", args=[look]), msg_prefix=name)

    def test_the_merchants_own_copy_is_dressed_too(self):
        from apps.cards import services as sv, statements

        FileLook.objects.create(user=self.user, key="merchant", title="Hishab {person}")
        shop = Merchant.objects.get()
        row = sv.merchant_rows(self.user, timezone.localdate(), only=shop)[0]
        self.assertTrue(statements.merchant_pdf(self.user, row, timezone.localdate()).startswith(b"%PDF"))
