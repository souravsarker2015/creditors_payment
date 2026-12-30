"""Excel everywhere (sheets.py), notes with coloured parts (colornote.py), the Bangla name, the place to sign, and one
person's statement as a file (statements.py)."""
import io
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.core import colornote, sheets
from apps.core.exports import CN_OPEN, _text, signature_from
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT


def head_row(ws):
    return next(r for r in range(1, 25) if ws.cell(row=r, column=1).value == "#")


def all_text(ws):
    return [str(c.value) for row in ws.iter_rows() for c in row if c.value is not None]


class ColorNoteTests(TestCase):
    def test_parse_plain_and_html(self):
        text = "Lent for the shop. [[red]]Late twice[[/]] then [[green]]paid[[/]] <b>"
        self.assertEqual(colornote.parse(text)[1][:3], ("red", None, "Late twice"))
        self.assertEqual(colornote.plain(text), "Lent for the shop. Late twice then paid <b>")
        html = colornote.to_html(text)
        self.assertIn('<span class="cn cn-red">Late twice</span>', html)
        self.assertIn("&lt;b&gt;", html)                       # what someone typed is never HTML
        self.assertTrue(colornote.has_color(text))
        self.assertFalse(colornote.has_color("[[pink]]no[[/]]"))   # pink is a highlight, not a text colour
        self.assertFalse(colornote.has_color("[[on red]]no[[/]]"))  # and red isn't a highlight

    def test_a_text_colour_a_highlight_or_both(self):
        text = "[[on yellow]]ask first[[/]] · [[red on blue]]late[[/]] · [[gray]]old[[/]]"
        parts = [p for p in colornote.parse(text) if p.styled]
        self.assertEqual([(p.fg, p.bg, p.text) for p in parts],
                         [(None, "yellow", "ask first"), ("red", "blue", "late"), ("gray", None, "old")])
        self.assertEqual(colornote.plain(text), "ask first · late · old")
        html = colornote.to_html(text)
        self.assertIn('<span class="cn cn-on-yellow">ask first</span>', html)
        self.assertIn('<span class="cn cn-red cn-on-blue">late</span>', html)
        self.assertEqual(parts[1].tag, "red on blue")
        # Excel takes one fill per cell: the highlight over most of the words
        self.assertEqual(colornote.main_back("[[on pink]]a[[/]] [[on green]]longer words[[/]]"), "green")
        self.assertIsNone(colornote.main_back("[[red]]only a colour[[/]]"))

    def test_bold_italic_underline_with_colours(self):
        text = "[[b]]bold[[/]] [[i u]]slanted[[/]] [[b i u red on yellow]]all[[/]] [[red b]]colour first[[/]] [[b b]]twice[[/]]"
        parts = [p for p in colornote.parse(text) if p.styled]
        self.assertEqual([(p.text, p.b, p.i, p.u, p.fg, p.bg) for p in parts],
                         [("bold", True, False, False, None, None), ("slanted", False, True, True, None, None),
                          ("all", True, True, True, "red", "yellow")])
        self.assertIn("[[red b]]colour first[[/]]", colornote.plain(text))      # not ours: stays as typed
        self.assertIn("[[b b]]twice[[/]]", colornote.plain(text))
        self.assertEqual(parts[2].tag, "b i u red on yellow")
        self.assertIn('<span class="cn cn-b cn-i cn-u cn-red cn-on-yellow">all</span>', colornote.to_html(text))
        # an unknown marker doesn't swallow a real one after it
        self.assertEqual([p.text for p in colornote.parse("[[pink]]a [[red]]b[[/]]") if p.styled], ["b"])

    def test_styles_in_excel_and_pdf(self):
        from apps.core.exports import Col, Report, as_pdf, as_xlsx

        note = "[[b]]bold[[/]] [[i]]slanted[[/]] [[u green]]under[[/]] [[b i]]both[[/]] বাংলা [[b]]মোটা[[/]]"
        report = Report(title="Notes", filename="notes", columns=[Col("Name"), Col("Note", "note", width=3)], rows=[["Karim", note]])
        ws = load_workbook(io.BytesIO(as_xlsx(report).content), rich_text=True).active
        cell = next(c for row in ws.iter_rows() for c in row if str(c.value or "").startswith("bold"))
        runs = {b.text: b.font for b in cell.value if not isinstance(b, str)}
        self.assertTrue(runs["bold"].b) and self.assertFalse(runs["bold"].i)
        self.assertTrue(runs["slanted"].i)
        self.assertEqual(runs["under"].u, "single")
        self.assertEqual(runs["under"].color.rgb[-6:], "15803D")
        self.assertTrue(runs["both"].b and runs["both"].i)
        pdf = as_pdf(report).content
        for face in (b"+NotoSansBold\n", b"+NotoSansItalic\n", b"+NotoSansBoldItalic\n", b"+NotoSansBengaliBold\n"):
            self.assertIn(face, pdf)                                             # each style uses its own font

    def test_highlights_in_the_pdf_and_excel(self):
        from apps.core.exports import Col, Report, as_pdf, as_xlsx

        note = "Plain [[on yellow]]highlighted[[/]] and [[red on blue]]both[[/]]"
        report = Report(title="Notes", filename="notes", columns=[Col("Name"), Col("Note", "note", width=3)],
                        rows=[["Karim", note]], note="Note: [[on green]]be kind[[/]]", note_kind="note")
        self.assertIn(CN_OPEN + "|yellow|", _text(note, "note"))
        self.assertIn(CN_OPEN + "red|blue|", _text(note, "note"))
        pdf = as_pdf(report).content
        self.assertTrue(pdf.startswith(b"%PDF"))
        ws = load_workbook(io.BytesIO(as_xlsx(report).content), rich_text=True).active
        cell = next(c for row in ws.iter_rows() for c in row if str(c.value or "").startswith("Plain"))
        self.assertEqual(str(cell.value), "Plain highlighted and both")
        self.assertEqual(cell.fill.fgColor.rgb[-6:], "FEF08A")         # yellow covers more words than blue
        red = [b for b in cell.value if not isinstance(b, str) and b.text == "both"][0]
        self.assertEqual(red.font.color.rgb[-6:], "B91C1C")
        self.assertEqual(red.font.rFont, "Calibri")                     # every piece names its font
        under = next(c for row in ws.iter_rows() for c in row if str(c.value or "").startswith("Note:"))
        self.assertEqual(under.fill.fgColor.rgb[-6:], "BBF7D0")

    def test_only_note_cells_are_coloured_in_the_pdf(self):
        self.assertIn(CN_OPEN, _text("a [[red]]b[[/]]", "note"))
        self.assertEqual(_text("a [[red]]b[[/]]", "text"), "a [[red]]b[[/]]")   # a name stays as typed
        self.assertNotIn(CN_OPEN, _text("x" + CN_OPEN + "y", "text"))           # and can't smuggle the marker in


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345-long", first_name="Rina", last_name="Akter")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def lender(self, name, amount, **kw):
        c = Creditor.objects.create(user=self.me, name=name, phone="01711000000", **kw)
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D(amount), date=self.today - timedelta(days=10))
        return c


class ListDownloadTests(Base):
    def sheet(self, **params):
        r = self.client.get(reverse("creditor_list"), {"export": "xlsx", **params})
        return load_workbook(io.BytesIO(r.content), rich_text=True).active

    def test_bangla_name_and_coloured_note_columns(self):
        self.lender("Karim", "5000", name_bn="করিম ভাই", note="Shop [[red]]late twice[[/]]")
        ws = self.sheet()
        head = head_row(ws)
        labels = [ws.cell(row=head, column=c).value for c in range(1, ws.max_column + 1)]
        self.assertEqual(labels[1:3], ["Creditor", "Name in Bangla"])
        self.assertEqual(labels[-1], "Note")
        self.assertEqual(ws.cell(row=head + 1, column=3).value, "করিম ভাই")
        note = ws.cell(row=head + 1, column=len(labels)).value
        self.assertEqual(str(note), "Shop late twice")              # the markers never show
        coloured = [b for b in note if not isinstance(b, str) and b.font.color is not None]
        self.assertEqual(coloured[0].text, "late twice")
        self.assertEqual(coloured[0].font.color.rgb[-6:], "B91C1C")
        self.assertTrue(self.client.get(reverse("creditor_list"), {"export": "pdf"}).content.startswith(b"%PDF"))

    def test_without_bangla_names_or_notes_no_empty_columns(self):
        self.lender("Karim", "5000")
        ws = self.sheet()
        labels = [ws.cell(row=head_row(ws), column=c).value for c in range(1, ws.max_column + 1)]
        self.assertNotIn("Name in Bangla", labels)
        self.assertNotIn("Note", labels)

    def test_search_finds_the_bangla_name(self):
        self.lender("Karim", "5000", name_bn="করিম ভাই")
        self.lender("Other", "100")
        r = self.client.get(reverse("creditor_list"), {"q": "করিম"})
        self.assertEqual([p.name for p in r.context["page_obj"]], ["Karim"])

    def test_a_place_to_sign(self):
        self.lender("Karim", "5000")
        ws = self.sheet(sign="1", sign_name="Rina", sign_title="Owner", sign_second="Receiver", sign_date="1")
        text = all_text(ws)
        for word in ("Prepared by", "Rina", "Owner", "Receiver", "Date: ____________"):
            self.assertIn(word, text)
        self.assertNotIn("Prepared by", all_text(self.sheet()))       # only when asked
        r = self.client.get(reverse("creditor_list"), {"export": "pdf", "sign": "1", "sign_second": "Witness"})
        self.assertTrue(r.content.startswith(b"%PDF"))

    def test_signature_from_the_request(self):
        rf = RequestFactory()
        self.assertIsNone(signature_from(rf.get("/", {"sign_name": "x"})))
        s = signature_from(rf.get("/", {"sign": "1", "sign_name": "  A   B ", "sign_second": "y" * 200}), "Default")
        self.assertEqual((s.name, len(s.second), s.dated), ("A B", 80, False))
        self.assertEqual(signature_from(rf.get("/", {"sign": "1"}), "Default").name, "Default")

    def test_the_menu_offers_excel_pdf_and_signing_not_csv(self):
        self.lender("Karim", "5000")
        r = self.client.get(reverse("creditor_list"))
        self.assertContains(r, "export=xlsx")
        self.assertContains(r, "export=pdf")
        self.assertContains(r, 'name="sign_name"')
        self.assertNotContains(r, "export=csv")


class StatementFileTests(Base):
    def setUp(self):
        super().setUp()
        self.c = Creditor.objects.create(user=self.me, name="Karim", name_bn="করিম", note="Pays on [[green]]Fridays[[/]]")
        for d, kind, amount in ((date(2026, 1, 10), CT.BORROW, "10000"), (date(2026, 2, 5), CT.REPAY, "3000"),
                                (date(2026, 3, 1), CT.BORROW, "2000"), (date(2026, 3, 20), CT.REPAY, "1000")):
            CT.objects.create(creditor=self.c, transaction_type=kind, amount=D(amount), date=d)
        self.url = reverse("creditor_statement", args=[self.c.pk])

    def test_all_time_with_the_balance_after_each(self):
        ws = load_workbook(io.BytesIO(self.client.get(self.url, {"export": "xlsx"}).content)).active
        head = head_row(ws)
        self.assertEqual(ws.cell(row=head, column=7).value, "Balance after")
        self.assertEqual([ws.cell(row=head + i, column=7).value for i in range(1, 5)], [10000, 7000, 9000, 8000])
        self.assertIn("Pays on Fridays", " ".join(all_text(ws)))
        self.assertIn("করিম", ws["A2"].value)

    def test_a_month_starts_from_what_was_open_before(self):
        ws = load_workbook(io.BytesIO(self.client.get(self.url, {"export": "xlsx", "year": 2026, "month": 3}).content)).active
        head = head_row(ws)
        self.assertEqual(ws.cell(row=head + 1, column=3).value, "Brought forward")
        self.assertEqual(ws.cell(row=head + 1, column=7).value, 7000)
        self.assertEqual(ws.cell(row=head + 3, column=7).value, 8000)

    def test_pdf_with_a_place_to_sign_and_the_page_offers_it(self):
        r = self.client.get(self.url, {"export": "pdf", "sign": "1"})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        page = self.client.get(self.url)
        self.assertContains(page, "export=pdf")
        self.assertContains(page, 'name="sign_name"')

    def test_only_your_own(self):
        other = User.objects.create_user("other", password="pw-12345-long")
        self.client.force_login(other)
        self.assertEqual(self.client.get(self.url, {"export": "pdf"}).status_code, 404)

    def test_debtor_statement_file(self):
        d = Debtor.objects.create(user=self.me, name="Nila")
        DT.objects.create(debtor=d, transaction_type=DT.LEND, amount=D("500"), date=self.today)
        r = self.client.get(reverse("debtor_statement", args=[d.pk]), {"export": "xlsx"})
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.cell(row=head_row(ws) + 1, column=7).value, 500)


class ExcelImportTests(Base):
    def upload(self, rows, name="people.xlsx"):
        w = sheets.Writer("x")
        for row in rows:
            w.writerow(row)
        return SimpleUploadedFile(name, w.content())

    def test_the_sample_is_an_excel_sheet_with_the_bangla_name(self):
        r = self.client.get(reverse("creditor_import_template"))
        self.assertIn("spreadsheetml", r["Content-Type"])
        self.assertIn(".xlsx", r["Content-Disposition"])
        self.assertTrue(sheets.as_text(r.content).startswith("Name,Name in Bangla,Phone"))

    def test_import_from_excel(self):
        f = self.upload([["Name", "Name in Bangla", "Phone", "Opening Balance", "Date"],
                         ["Karim", "করিম", "01711000000", 5000, date(2026, 1, 5)]])
        self.client.post(reverse("creditor_import"), {"csv_file": f})
        c = Creditor.objects.get(user=self.me)
        self.assertEqual((c.name, c.name_bn, c.phone), ("Karim", "করিম", "01711000000"))
        t = c.transactions.get()
        self.assertEqual((t.amount, t.date), (D("5000"), date(2026, 1, 5)))

    def test_bangla_column_names_import_too(self):
        f = self.upload([["নাম", "বাংলা নাম", "ফোন"], ["Karim", "করিম", "01711000000"]])
        self.client.post(reverse("creditor_import"), {"csv_file": f})
        self.assertEqual(Creditor.objects.get(user=self.me).name_bn, "করিম")

    def test_an_old_csv_still_imports(self):
        f = SimpleUploadedFile("old.csv", "Name,Phone\nKarim,01711000000\n".encode("utf-8-sig"))
        self.client.post(reverse("creditor_import"), {"csv_file": f})
        self.assertTrue(Creditor.objects.filter(user=self.me, name="Karim").exists())

    def test_a_broken_file_says_so(self):
        f = SimpleUploadedFile("bad.xlsx", b"PK\x03\x04not really a zip")
        r = self.client.post(reverse("creditor_import"), {"csv_file": f}, follow=True)
        self.assertContains(r, "Could not read that file")
        self.assertFalse(Creditor.objects.filter(user=self.me).exists())


class SheetWriterTests(TestCase):
    def test_numbers_dates_phones_and_formulas(self):
        w = sheets.Writer("Test")
        w.writerow(["Name", "Phone", "Amount", "When", "Paid"])
        w.writerow(["=cmd()", "01711000000", D("1250.50"), date(2026, 1, 2), "5000"])
        ws = w.workbook().active
        self.assertEqual(ws["A2"].data_type, "s")             # never a formula
        self.assertEqual(ws["B2"].value, "01711000000")       # a phone number stays text
        self.assertEqual(ws["C2"].value, 1250.5)
        self.assertEqual(ws["D2"].value.date() if hasattr(ws["D2"].value, "date") else ws["D2"].value, date(2026, 1, 2))
        self.assertEqual(ws["E2"].value, 5000)
        self.assertEqual(ws.freeze_panes, "A2")
        self.assertEqual(ws["A1"].font.color.rgb[-6:], "FFFFFF")

    def test_sections(self):
        w = sheets.Writer("Report")
        w.title("Money report", "March")
        w.writerow([])
        w.header(["Where", "Amount"])
        w.writerow(["Salary", 100])
        w.total(["Total", 100])
        ws = w.workbook().active
        self.assertTrue(ws["A1"].font.bold)
        self.assertEqual(ws.freeze_panes, "A4")
        self.assertEqual(ws.auto_filter.ref, "A3:B4")          # the total row stays out of the filter

    def test_reading_back(self):
        w = sheets.Writer("x")
        w.header(["Name", "Due"])
        w.writerows([["Karim", date(2026, 5, 1)], [], ["Nila", 12.0]])      # the blank row is skipped
        reader = sheets.dict_reader(w.content())
        self.assertEqual(reader.fieldnames, ["Name", "Due"])
        self.assertEqual(list(reader), [{"Name": "Karim", "Due": "2026-05-01"}, {"Name": "Nila", "Due": "12"}])


class NoteListsAndLinksTests(TestCase):
    """Lines of a list and web addresses in a note (core/colornote.py): plain text everywhere, set in and tappable on the page."""

    def html(self, text):
        from apps.core.colornote import to_html
        return to_html(text)

    def test_lists(self):
        self.assertEqual(self.html("Buy:\n• rice\n• [[red]]oil[[/]]\nthen"),
                         'Buy:<span class="cn-item">• rice</span><span class="cn-item">• <span class="cn cn-red">oil</span></span>then')
        self.assertEqual(self.html("1. a\n১. খ"), '<span class="cn-item">1. a</span><span class="cn-item">১. খ</span>')
        self.assertEqual(self.html("5.5 kg\na • b"), "5.5 kg<br>a • b")

    def test_a_style_over_two_lines_and_empty_lines(self):
        self.assertEqual(self.html("[[b]]x\ny[[/]]"), '<span class="cn cn-b">x</span><br><span class="cn cn-b">y</span>')
        self.assertEqual(self.html("a\n\nb"), "a<br><br>b")

    def test_links_are_safe(self):
        got = self.html("see https://a.b/c?x=1&y=2. ok")
        self.assertIn('<a href="https://a.b/c?x=1&amp;y=2" class="cn-link" target="_blank" rel="noopener noreferrer nofollow">', got)
        self.assertTrue(got.endswith("</a>. ok"))
        for bad in ('javascript:alert(1)', 'https://a.b/"onclick=alert(1)', "<b>https://a.b</b>"):
            html = self.html(bad)
            self.assertNotIn("<b>", html)
            self.assertNotIn('"onclick', html)
            self.assertNotIn('href="javascript', html)
