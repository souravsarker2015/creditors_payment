"""Files in Bangla or English, whatever the app is in: digits, headings, what was typed, one setup for each language."""
import io
from decimal import Decimal as D

import openpyxl
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from apps.core import filelook
from apps.core.models import FileLook
from apps.core.numerals import bangla
from apps.creditors.models import Creditor, Transaction

User = get_user_model()


class DigitTests(SimpleTestCase):
    def test_figures_turn_and_typed_ones_dont(self):
        self.assertEqual(bangla("৳1,12,500.50"), "৳১,১২,৫০০.৫০")
        self.assertEqual(bangla("Karim 2 owes 12", typed=["Karim 2"]), "Karim 2 owes ১২")
        self.assertEqual(bangla("12 of 2", typed=["2"]), "১২ of 2")          # a whole word of figures, not a piece of a longer one


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("fl", password="pw", first_name="Sarker")
        self.client.force_login(self.user)
        self.c = Creditor.objects.create(user=self.user, name="Asha 2", name_bn="আশা", phone="01711000000", note="Flat 3B")
        Transaction.objects.create(creditor=self.c, transaction_type=Transaction.BORROW, amount=5000, date="2026-12-01", note="Cheque 0045")
        self.url, self.setup = reverse("creditor_list"), reverse("file_look", args=["creditors"])

    def sheet(self, url=None, **q):
        r = self.client.get(url or self.url, {"export": "xlsx", **q})
        self.assertEqual(r.status_code, 200)
        self.name = r["Content-Disposition"]
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        return [[c for c in row if c.value not in (None, "")] for row in ws.iter_rows()]

    def words(self, rows):
        return "\n".join(str(c.value) for row in rows for c in row)

    def save(self, lang, **more):
        columns = ("no", "name", "left")
        d = {"top_side": "left", "bottom_side": "left", "paper": "A4", "upright": "False", "col": columns, **{f"on_{c}": "1" for c in columns}, "show": ["summary"], **more}
        r = self.client.post(f"{self.setup}?file_lang={lang}", d)
        self.assertRedirects(r, f"{self.setup}?file_lang={lang}")


class FileTests(Base):
    def test_a_bangla_file_from_the_english_app(self):
        rows = self.sheet(file_lang="bn")
        text = self.words(rows)
        for there in ("Asha 2", "01711000000", "Flat 3B", "৳৫,০০০", "পাওনাদার"):
            self.assertIn(there, text)
        self.assertNotIn("৳5,000", text)
        self.assertIn("-bangla", self.name)
        money = next(c for row in rows for c in row if c.value == 5000)                     # still a number, shown in Bangla digits
        self.assertIn("[$-5000845]", money.number_format)
        self.assertContains(self.client.get(self.url), "Remaining Debt")                    # the app stays in English

    def test_an_english_file_from_the_bangla_app(self):
        with translation.override("bn"):
            self.client.cookies["django_language"] = "bn"
            text = self.words(self.sheet(file_lang="en"))
        self.assertIn("৳5,000", text)
        self.assertIn("Creditor", text)
        self.assertNotIn("পাওনাদার", text)

    def test_what_was_picked_is_remembered(self):
        self.assertIn("৳5,000", self.words(self.sheet()))
        self.sheet(file_lang="bn")
        self.assertIn("৳৫,০০০", self.words(self.sheet()))
        self.assertIn("৳৫,০০০", self.words(self.sheet(reverse("creditor_statement", args=[self.c.pk]))))
        self.sheet(file_lang="xx")                                                           # nonsense changes nothing
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.file_lang, "bn")

    def test_the_statement_keeps_what_was_typed(self):
        text = self.words(self.sheet(reverse("creditor_statement", args=[self.c.pk]), file_lang="bn"))
        self.assertIn("Cheque 0045", text)
        self.assertIn("Asha 2", text)

    def test_pdfs_are_made_in_both(self):
        for lang in ("bn", "en"):
            for url in (self.url, reverse("creditor_statement", args=[self.c.pk])):
                self.assertTrue(self.client.get(url, {"export": "pdf", "file_lang": lang}).content.startswith(b"%PDF"))

    def test_the_menu_asks(self):
        page = self.client.get(self.url)
        self.assertContains(page, "Language of the file")
        self.assertContains(page, "file_lang=en")


class SetupTests(Base):
    def test_each_language_has_its_own_words(self):
        self.save("en", top_text="My shop: {left}")
        self.save("bn", top_text="আমার দোকান: {left}")
        self.assertIn("My shop: ৳5,000", self.words(self.sheet(file_lang="en")))
        bn = self.words(self.sheet(file_lang="bn"))
        self.assertIn("আমার দোকান: ৳৫,০০০", bn)
        self.assertNotIn("My shop", bn)

    def test_the_other_language_lends_its_layout_but_not_its_words(self):
        self.save("en", top_text="My shop", colour="purple", label_left="Baki")
        look = filelook.of(self.user, "creditors", "bn")
        self.assertEqual((look.colour, look.top_text, [c["label"] for c in look.columns if c["key"] == "left"]), ("purple", "", [""]))
        page = self.client.get(self.setup + "?file_lang=bn")
        self.assertContains(page, "copy")
        self.assertEqual(self.client.get(self.setup + "?file_lang=bn&copy=1").context["form"].instance.top_text, "My shop")
        self.assertFalse(FileLook.objects.filter(lang="bn").exists())                        # looking saves nothing

    def test_a_setup_from_before_holds_for_both_until_one_is_changed(self):
        FileLook.objects.create(user=self.user, key="creditors", top_text="Old text")
        for lang in ("bn", "en"):
            self.assertIn("Old text", self.words(self.sheet(file_lang=lang)))
        self.save("bn", top_text="নতুন")
        self.assertIn("Old text", self.words(self.sheet(file_lang="en")))
        self.assertIn("নতুন", self.words(self.sheet(file_lang="bn")))
        self.assertEqual(sorted(FileLook.objects.values_list("lang", flat=True)), ["bn", "en"])

    def test_the_same_paper_and_colour_for_both(self):
        self.save("en", top_text="One")
        self.save("bn", top_text="এক")
        self.save("bn", top_text="এক", colour="purple", same="on")
        en = FileLook.objects.get(lang="en")
        self.assertEqual((en.colour, en.top_text), ("purple", "One"))

    def test_latin_figures_in_a_bangla_file(self):
        self.save("bn", figures="latin")
        text = self.words(self.sheet(file_lang="bn"))
        self.assertIn("৳5,000", text)
        self.assertIn("পাওনাদার", text)

    def test_the_preview_is_in_the_files_language(self):
        page = self.client.get(self.setup + "?file_lang=bn")
        self.assertContains(page, "৳৫,০০০")
        self.assertContains(page, "How your files look")                                     # the page around it isn't
        r = self.client.post(reverse("file_look_preview", args=["creditors"]) + "?file_lang=bn", {"top_side": "left", "bottom_side": "left", "paper": "A4", "upright": "False",
                                                                                                 "top_text": "{left}", "col": ["left"], "on_left": "1"})
        self.assertContains(r, "৳৫,০০০")

    def test_reset_clears_both(self):
        self.save("en", top_text="One")
        self.save("bn", top_text="এক")
        self.client.post(reverse("file_look_reset", args=["creditors"]))
        self.assertFalse(FileLook.objects.exists())


class MerchantMailTests(TestCase):
    def test_the_pdf_sent_to_a_merchant_is_in_their_language(self):
        from unittest import mock

        from apps.cards import statements
        from apps.core import exports

        user = User.objects.create_user("mm", password="pw")
        seen = {}
        with mock.patch.object(statements, "merchant_report", return_value=exports.Report(title="T", filename="t", columns=[exports.Col("A", "money", key="a")], rows=[[D(1200)]])), \
                mock.patch.object(exports, "as_pdf", side_effect=lambda r: seen.update(r=r) or mock.Mock(content=b"%PDF")):
            statements.merchant_pdf(user, None, None)
        self.assertEqual((seen["r"].lang, seen["r"].digits), ("bn", "bn"))
