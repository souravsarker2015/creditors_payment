"""The household's lists as PDF and Excel (household/report.py)."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import translation

from apps.core import sheets
from apps.household import report
from apps.household.models import HouseholdCategory, HouseholdMember, Purchase, Settlement

User = get_user_model()


class FilesTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw12345!", first_name="Rahim")
        self.client.force_login(self.me)
        self.fish = HouseholdCategory.objects.create(user=self.me, name="Fish")
        self.ma = HouseholdMember.objects.create(user=self.me, name="Salma", phone="01711000111")
        self.day = date(2026, 5, 4)
        add = lambda a, d, **k: Purchase.objects.create(user=self.me, amount=D(a), date=d, **k)  # noqa: E731
        add(500, self.day, category=self.fish, buyer=self.ma, description="hilsa")
        add(300, self.day + timedelta(days=2), buyer=self.ma)
        add(200, self.day - timedelta(days=30), category=self.fish)
        Settlement.objects.create(member=self.ma, amount=D(600), date=self.day + timedelta(days=1), note="cash")

    def sheet(self, url, **query):
        r = self.client.get(url, {**query, "export": "xlsx"})
        self.assertIn("spreadsheetml", r["Content-Type"])
        return sheets.as_text(r.content)

    PAGES = (("household_purchase_all", "All"), ("household_list", "Every month"), ("household_member_list", "What you see"), ("household_category_list", "What you see"))

    def test_every_list_has_both_files(self):
        for name, _label in self.PAGES:
            url = reverse(name)
            page = self.client.get(url)
            self.assertContains(page, f'href="{url}?export=pdf"')
            self.assertContains(page, "With a place to sign")
            pdf = self.client.get(url, {"export": "pdf"})
            self.assertEqual((pdf["Content-Type"], pdf.content[:4]), ("application/pdf", b"%PDF"), name)
            self.assertIn("Rahim", self.sheet(url))
            with translation.override("bn"):
                self.assertEqual(self.client.get(url, {"export": "pdf"}, headers={"accept-language": "bn"}).content[:4], b"%PDF")

    def test_purchases_say_what_was_filtered(self):
        text = self.sheet(reverse("household_purchase_all"), paid=self.ma.pk, date_from="2026-05-01", date_to="2026-05-31")
        for bit in ("1 May 2026 – 31 May 2026", "Paid by: Salma", "Total (2)", "hilsa", "৳800"):
            self.assertIn(bit, text)
        self.assertNotIn("Showing: everything", text)

    def test_months(self):
        text = self.sheet(reverse("household_list"))
        for bit in ("May 2026", "April 2026", "Total (2)", "May 2026 · ৳800"):
            self.assertIn(bit, text)

    def test_members_and_what_is_left(self):
        text = self.sheet(reverse("household_member_list"))
        self.assertIn("You owe", text)
        self.assertIn("৳200", text)
        self.assertIn("You owe", self.sheet(reverse("household_member_list"), show="owe").split("Showing: ")[1].split("\n")[0])

    def test_one_members_account_runs_on(self):
        """Oldest first, with what was left after each; a part of it has no running balance (what came before isn't in it)."""
        items = [*self.ma.purchases.all(), *self.ma.settlements.all()]
        for x in items:
            x.kind = "purchase" if isinstance(x, Purchase) else "settlement"
        whole = report.account(self.me, self.ma, items, [])
        self.assertEqual([row[-1] for row in whole.rows], [D(500), D(-100), D(200)])
        self.assertEqual(whole.totals[-3:], [D(800), D(600), D(200)])
        part = report.account(self.me, self.ma, items, ["May 2026"])
        self.assertEqual((len(part.columns), part.totals[-2:]), (len(whole.columns) - 1, [D(800), D(600)]))
        for url in (reverse("household_member_detail", args=[self.ma.pk]), reverse("household_member_statement", args=[self.ma.pk])):
            self.assertEqual(self.client.get(url, {"export": "pdf"}).content[:4], b"%PDF")
            self.assertIn("Salma's account", self.sheet(url, year="2026"))

    def test_nothing_yet(self):
        other = User.objects.create_user("new", password="pw12345!")
        self.client.force_login(other)
        for name, _label in self.PAGES:
            self.assertNotContains(self.client.get(reverse(name)), "export=pdf")
            self.assertEqual(self.client.get(reverse(name), {"export": "pdf"}).content[:4], b"%PDF")
