"""Your own Excel and PDF files (core/filelook.py): texts, columns, paper, colour, signature; nothing set, nothing changed."""
import io

import openpyxl
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.core import filelook
from apps.core.exports import Col, Report
from apps.core.models import FileLook
from apps.creditors.models import Creditor, Transaction


def report(**more):
    cols = [Col("#", "int", key="no"), Col("Name", key="name"), Col("Note", "note", key="note"), Col("Left", "money", key="left"), Col("Status", key="status", tone=True)]
    return Report(title="T", filename="t", columns=cols, rows=[[4, "A", "n", 10, "Late"], [9, "B", "", 20, "Paid"]], totals=["Total (2)", "", "", 30, ""],
                  tones=["critical", None], prepared_for="Me", look="creditors", words={"count": 2, "left": "৳30"}, **more)


class DressTests(SimpleTestCase):
    def dress(self, **look):
        r = report()
        filelook.dress(r, FileLook(key="creditors", **look))
        return r

    def test_nothing_set_nothing_changed(self):
        a, b = report(), self.dress()
        self.assertEqual((a.title, a.rows, a.totals, a.tones, a.style, a.columns), (b.title, b.rows, b.totals, b.tones, b.style, b.columns))

    def test_columns_off_moved_and_renamed(self):
        r = self.dress(columns=[{"key": "left", "on": True, "label": "Baki"}, {"key": "name", "on": True, "label": ""}, {"key": "no", "on": False}, {"key": "status", "on": False}])
        self.assertEqual([c.label for c in r.columns], ["Baki", "Name", "Note"])          # the one it doesn't know stays
        self.assertEqual(r.rows[0], [10, "A", "n"])
        self.assertTrue(r.totals[0].startswith("Total (2): ") and "30" in r.totals[0], r.totals)
        self.assertFalse(any(r.tones))                                                    # the coloured column is off: no colour left…
        r = report()
        r.tones = ["head", "critical"]
        filelook.dress(r, FileLook(key="creditors", columns=[{"key": "status", "on": False}]))
        self.assertEqual(r.tones, ["head", None])                                         # …but a line that starts a part stays one

    def test_words_fill_themselves_in(self):
        r = self.dress(title="Baki {left} of {count}", top_text="{name} {nobody} {phone}|")
        self.assertEqual((r.title, r.style.top), ("Baki ৳30 of 2", "Me {nobody} |"))

    def test_numbers_can_simply_count(self):
        self.assertEqual([row[0] for row in self.dress(numbers="count").rows], [1, 2])
        self.assertEqual([row[0] for row in self.dress().rows], [4, 9])

    def test_everything_off_is_ignored(self):
        self.assertEqual(len(self.dress(columns=[{"key": k, "on": False} for k in ("no", "name", "note", "left", "status")]).columns), 5)


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("fl", password="pw")
        self.client.force_login(self.user)
        self.c = Creditor.objects.create(user=self.user, name="Asha", name_bn="আশা", phone="01711")
        Transaction.objects.create(creditor=self.c, transaction_type=Transaction.BORROW, amount=5000, date="2026-12-01")

    def post(self, key="creditors", cols=("no", "name", "left"), name="file_look", **more):
        d = {"top_text": "Sarker & Sons\n[[b red]]{left}[[/]]", "top_side": "center", "bottom_text": "Thanks, {date}", "bottom_side": "right", "text_size": "",
             "paper": "A4", "table_size": "", "colour": "purple", "upright": "True", "numbers": "", "show": ["who", "made", "summary", "note"],
             "col": [*cols, *(k for k in ("no", "name", "name_bn", "category", "phone", "date", "type", "due", "out", "back", "left", "balance", "pct", "last", "status") if k not in cols)], **{f"on_{c}": "1" for c in cols}, **more}
        return self.client.post(reverse(name, args=[key]), d)

    def xlsx(self, url):
        r = self.client.get(url, {"export": "xlsx"})
        return [[v for v in row if v is not None] for row in openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)]

    def test_they_all_open_empty_and_full(self):
        for who in ("fl", "none"):
            if who == "none":
                self.client.force_login(User.objects.create_user("none", password="pw"))
            for key, kind in filelook.KINDS.items():
                r = self.client.get(reverse("file_look", args=[key]))
                if kind.of and kind.of(User.objects.get(username=who)) is None:         # nobody to show it on yet: back to the list, saying so
                    self.assertRedirects(r, reverse("file_looks"))
                else:
                    self.assertEqual(r.status_code, 200, (who, key))
        self.assertEqual(self.client.get(reverse("file_look", args=["what"])).status_code, 404)

    def test_the_texts_are_in_the_excel_sheet_the_pdf_is_made_and_the_rest_is_off(self):
        self.assertRedirects(self.post(), reverse("file_look", args=["creditors"]) + "?file_lang=en")
        rows = self.xlsx(reverse("creditor_list"))
        flat = ["\n".join(map(str, row)) for row in rows]
        self.assertIn("Sarker & Sons\n৳5,000", flat)
        self.assertTrue(any(line.startswith("Thanks, ") for line in flat))
        self.assertFalse(any("Showing:" in line for line in flat))
        self.assertIn(["#", "Creditor", "Still owed"], rows[:12])
        pdf = self.client.get(reverse("creditor_list"), {"export": "pdf"})
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_the_preview_and_the_try_out_save_nothing(self):
        r = self.post(name="file_look_preview")
        self.assertContains(r, "Sarker &amp; Sons")
        self.assertContains(r, "#583282")
        for fmt, start in (("pdf", b"%PDF"), ("xlsx", b"PK")):
            self.assertTrue(self.post(name="file_look_preview", export=fmt).content.startswith(start))
        self.assertFalse(FileLook.objects.exists())

    def test_a_script_in_a_text_is_only_text(self):
        r = self.post(name="file_look_preview", top_text="<script>x</script>", title="<b>t</b>", label_name="<i>n</i>")
        self.assertNotContains(r, "<script>x")
        self.assertNotContains(r, "<b>t</b>")
        self.assertNotContains(r, "<i>n</i>")

    def test_no_column_at_all_is_refused(self):
        r = self.client.post(reverse("file_look", args=["creditors"]), {"top_side": "left", "bottom_side": "left", "paper": "A4", "upright": "False", "col": ["no", "name"]})
        self.assertContains(r, "Leave at least one column on.")

    def test_the_same_for_the_other_files_keeps_their_own_columns_and_title(self):
        FileLook.objects.create(user=self.user, key="creditor_statement", lang="en", title="Mine", columns=[{"key": "note", "on": False, "label": ""}])
        self.post(title="List", also="on")
        other = FileLook.objects.get(user=self.user, key="creditor_statement")
        self.assertEqual((other.title, other.colour, other.columns[0]["key"]), ("Mine", "purple", "note"))
        self.assertEqual(FileLook.objects.filter(user=self.user).count(), len(filelook.KINDS))

    def test_a_statement_has_them_in_the_file_and_on_the_page(self):
        self.post(key="creditor_statement", cols=("date", "out", "back"), top_text="Dear {person}, {left} is open")
        url = reverse("creditor_statement", args=[self.c.pk])
        self.assertContains(self.client.get(url), "Dear Asha (আশা), ৳5,000 is open")
        self.assertIn(["Dear Asha (আশা), ৳5,000 is open"], self.xlsx(url))
        self.assertTrue(self.client.get(url, {"export": "pdf"}).content.startswith(b"%PDF"))

    def test_back_to_how_it_was(self):
        before = self.xlsx(reverse("creditor_list"))[2:]
        self.post()
        self.client.post(reverse("file_look_reset", args=["creditors"]))
        self.assertEqual(self.xlsx(reverse("creditor_list"))[2:], before)

    def test_every_colour_paper_and_size_makes_a_pdf(self):
        for key, _name in FileLook.COLOURS:
            self.assertTrue(self.post(name="file_look_preview", export="pdf", colour=key).content.startswith(b"%PDF"), key)
        for paper, _name in FileLook._meta.get_field("paper").choices:
            for size in ("small", "large"):
                self.assertTrue(self.post(name="file_look_preview", export="pdf", paper=paper, table_size=size, text_size=size, upright="False").content.startswith(b"%PDF"))


class StatementPagesTests(TestCase):
    """The page that prints a statement from the browser opens for all three, for all time and for one month."""

    def test_they_open(self):
        from datetime import date

        from apps.creditors.models import Creditor
        from apps.debtors.models import Debtor
        from apps.shops.models import Shop

        user = User.objects.create_user("printer", password="pw12345!")
        self.client.force_login(user)
        for name, model, kind in (("creditor", Creditor, "BORROW"), ("debtor", Debtor, "LEND"), ("shop", Shop, "PURCHASE")):
            person = model.objects.create(user=user, name="Karim")
            person.transactions.create(transaction_type=kind, amount=500, date=date(2026, 3, 1))
            FileLook.objects.create(user=user, key=f"{name}_statement", bottom_text="For {period}: {left}")
            url = reverse(f"{name}_statement", args=[person.pk])
            with self.subTest(name):
                self.assertContains(self.client.get(url), "For All Time: ৳500")
                self.assertContains(self.client.get(url + "?year=2026&month=3"), "For March 2026: ৳500")
