"""The shops list on the shared engine (apps/core/party_list.py), and the Bangla name and coloured note of shops and contributors."""
import io
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.contributors.models import Contribution, Contributor
from apps.shops.models import Shop, Transaction


def words(response):
    ws = load_workbook(io.BytesIO(response.content)).active
    return [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]


class ShopListTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user("rahim", password="x")
        cls.today = timezone.localdate()
        cls.late = Shop.objects.create(user=cls.user, name="Rahim Store", name_bn="রহিম স্টোর", due_date=cls.today - timedelta(days=3),
                                       note="Opens [[red]]late[[/]]")
        cls.paid = Shop.objects.create(user=cls.user, name="Asha Pharmacy")
        Transaction.objects.create(shop=cls.late, transaction_type=Transaction.PURCHASE, amount=D(3000), date=cls.today - timedelta(days=9))
        Transaction.objects.create(shop=cls.late, transaction_type=Transaction.PAYMENT, amount=D(1000), date=cls.today - timedelta(days=5))
        Transaction.objects.create(shop=cls.paid, transaction_type=Transaction.PURCHASE, amount=D(500), date=cls.today)
        Transaction.objects.create(shop=cls.paid, transaction_type=Transaction.PAYMENT, amount=D(500), date=cls.today)

    def setUp(self):
        self.client.force_login(self.user)

    def names(self, **q):
        return [s.name for s in self.client.get(reverse("shop_list"), q).context["page_obj"]]

    def test_the_filters_creditors_have(self):
        self.assertEqual(self.names(due="late"), ["Rahim Store"])
        self.assertEqual(self.names(min="2500"), [])
        self.assertEqual(self.names(q="রহিম"), ["Rahim Store"])
        self.assertEqual(self.names(), ["Rahim Store", "Asha Pharmacy"])

    def test_table_and_cards_use_the_shops_own_words(self):
        for view in ("table", "cards"):
            page = self.client.get(reverse("shop_list"), {"view": view})
            self.assertContains(page, "রহিম স্টোর")
            self.assertContains(page, "Paid the shop")
            self.assertContains(page, "?record=PAYMENT#record")
            self.assertNotContains(page, "Got money back")
            self.assertEqual((page.context["total_due"], page.context["total_paid"], page.context["remaining"]), (3500, 1500, 2000))

    def test_excel_and_pdf(self):
        text = words(self.client.get(reverse("shop_list"), {"export": "xlsx"}))
        self.assertIn("রহিম স্টোর", text)
        self.assertIn("Total (2)", text)
        self.assertTrue(any("Opens late" in t for t in text))
        self.assertTrue(self.client.get(reverse("shop_list"), {"export": "pdf"}).content.startswith(b"%PDF"))

    def test_the_form_saves_the_name_and_the_page_shows_the_colour(self):
        self.client.post(reverse("shop_edit", args=[self.paid.pk]), {"name": "Asha Pharmacy", "name_bn": "আশা ফার্মেসি", "note": "[[green]]Good[[/]]",
                                                                      "category": self.paid.category_id})
        page = self.client.get(reverse("shop_detail", args=[self.paid.pk]))
        self.assertContains(page, "আশা ফার্মেসি")
        self.assertContains(page, '<span class="cn cn-green">Good</span>', html=True)

    def test_import_takes_the_bangla_name(self):
        sheet = "Name,Name in Bangla,Phone\nKarim Store,করিম স্টোর,01711\n".encode()
        self.client.post(reverse("shop_import"), {"csv_file": SimpleUploadedFile("s.csv", sheet)})
        self.assertEqual(Shop.objects.get(name="Karim Store").name_bn, "করিম স্টোর")


class ContributorBanglaTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rahim", password="x")
        self.client.force_login(self.user)
        self.c = Contributor.objects.create(user=self.user, name="Sajal", name_bn="সজল", note="[[b]]Monthly[[/]] help")
        for n in (1000, 500):
            Contribution.objects.create(contributor=self.c, amount=D(n), date=timezone.localdate())

    def test_list_search_page_and_statement(self):
        page = self.client.get(reverse("contributor_list"), {"q": "সজল"})
        self.assertEqual([c.name for c in page.context["page_obj"]], ["Sajal"])
        self.assertNotContains(page, "[[b]]")
        self.assertContains(self.client.get(reverse("contributor_detail", args=[self.c.pk])), "সজল")
        text = words(self.client.get(reverse("contributor_statement", args=[self.c.pk]), {"export": "xlsx"}))
        self.assertTrue(any("Sajal (সজল)" in t for t in text))

    def test_the_list_as_a_file(self):
        text = words(self.client.get(reverse("contributor_list"), {"export": "xlsx"}))
        self.assertIn("সজল", text)
        self.assertIn("1500", [t.split(".")[0] for t in text])
        self.assertTrue(self.client.get(reverse("contributor_list"), {"export": "pdf"}).content.startswith(b"%PDF"))

    def test_import_takes_the_bangla_name(self):
        sheet = "Name,Name in Bangla,Opening Contribution\nMitu,মিতু,200\n".encode()
        self.client.post(reverse("contributor_import"), {"csv_file": SimpleUploadedFile("s.csv", sheet)})
        self.assertEqual(Contributor.objects.get(name="Mitu").name_bn, "মিতু")
