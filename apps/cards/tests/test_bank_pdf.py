"""The bank's statement PDF (bank_pdf.py): read by its labels and lines, put beside the app's records. The files are made here,
in several made-up layouts: no bank publishes how its own is laid out."""
import io
from datetime import date
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from django.urls import reverse

from .. import bank_pdf as bp
from .. import services as sv
from ..models import BillCheck, Card, CardBank, CardEntry
from .test_care import Base


def pdf(rows, password=None):
    """A PDF with text at (x mm) on each row: [[(x, text), …], …]."""
    from fpdf import FPDF

    p = FPDF()
    p.add_page()
    p.set_font("Courier", size=9)
    y = 15
    for row in rows:
        for x, text in row:
            p.text(x, y, text)
        y += 6
    if password:
        p.set_encryption(owner_password="owner", user_password=password)
    return bytes(p.output())


TABLE = [
    [(10, "ANY BANK PLC - CREDIT CARD STATEMENT")],
    [(10, "Card Number: 4567 12XX XXXX 1234")],
    [(10, "Statement Date"), (60, "Payment Due Date"), (110, "Total Outstanding"), (155, "Minimum Due")],
    [(10, "05-DEC-2026"), (60, "25-DEC-2026"), (110, "12,345.50"), (155, "617.28")],
    [(10, "Date"), (35, "Posting"), (60, "Description"), (170, "Amount (BDT)")],
    [(60, "Previous Balance"), (170, "5,000.00")],
    [(10, "12-NOV-26"), (35, "13-NOV-26"), (60, "SHWAPNO DHANMONDI DHAKA BD"), (170, "2,500.00")],
    [(10, "15-NOV-26"), (35, "15-NOV-26"), (60, "PAYMENT RECEIVED THANK YOU"), (170, "5,000.00 CR")],
    [(10, "20-NOV-26"), (35, "22-NOV-26"), (60, "DARAZ ONLINE"), (170, "9,270.50")],
    [(10, "05-DEC-26"), (35, "05-DEC-26"), (60, "LATE PAYMENT FEE"), (170, "575.00")],
    [(60, "Total"), (170, "12,345.50")],
]
LABELLED = [
    [(10, "Billing Date : 05/12/2026")],
    [(10, "Last Payment Date: 25/12/2026")],
    [(10, "Total Amount Due : BDT 12,345.50")],
    [(10, "Minimum Amount Due : BDT 617.28")],
    [(10, "Total Amount Due (USD) : USD 20.00")],
    [(10, "USD Transactions")],
    [(10, "28 Nov"), (35, "NETFLIX.COM"), (150, "20.00")],
    [(10, "BDT Transactions")],
    [(10, "12 Nov"), (35, "KFC GULSHAN"), (150, "1,200.00")],
    [(10, "30 Nov"), (35, "REFUND DARAZ"), (150, "-300.00")],
]


class ReadTests(SimpleTestCase):
    def test_a_table_with_the_figures_under_their_headings(self):
        s = bp.read(pdf(TABLE))
        self.assertEqual((s.made, s.due, s.total, s.min_due, s.last4), (date(2026, 12, 5), date(2026, 12, 25), D("12345.50"), D("617.28"), ["1234"]))
        self.assertEqual([(x.day.isoformat(), x.note, x.amount, x.credit) for x in s.lines], [
            ("2026-11-12", "Shwapno Dhanmondi", D("2500.00"), False), ("2026-11-15", "Payment Received Thank You", D("5000.00"), True),
            ("2026-11-20", "Daraz Online", D("9270.50"), False), ("2026-12-05", "Late Payment Fee", D("575.00"), False)])

    def test_labels_with_the_figures_beside_them_and_a_dollar_part(self):
        s = bp.read(pdf(LABELLED))
        self.assertEqual((s.made, s.due, s.total, s.min_due, s.usd), (date(2026, 12, 5), date(2026, 12, 25), D("12345.50"), D("617.28"), D("20.00")))
        self.assertEqual([(x.note, x.amount, x.usd, x.credit) for x in s.lines], [
            ("NETFLIX.COM", D("20.00"), True, False), ("KFC Gulshan", D("1200.00"), False, False), ("Refund Daraz", D("300.00"), False, True)])
        self.assertEqual(s.lines[0].day, date(2026, 11, 28))

    def test_a_day_without_a_year_in_january(self):
        s = bp.parse("Statement Date: 05/01/2027\nTotal Due 100.00\n28 Dec  KFC      100.00\n02 Jan  AGORA    50.00")
        self.assertEqual([x.day for x in s.lines], [date(2026, 12, 28), date(2027, 1, 2)])

    def test_a_foreign_purchase_keeps_what_was_billed(self):
        s = bp.parse("Statement Date: 05/12/2026\n12-NOV-26  BOOKING.COM  EUR 45.00   6,210.00")
        self.assertEqual((s.lines[0].amount, s.lines[0].usd), (D("6210.00"), False))

    def test_a_password(self):
        data = pdf(TABLE, "0101")
        with self.assertRaises(bp.Locked) as e:
            bp.read(data)
        self.assertFalse(e.exception.args[0])
        with self.assertRaises(bp.Locked) as e:
            bp.read(data, "wrong")
        self.assertTrue(e.exception.args[0])
        self.assertEqual(bp.read(data, "0101").total, D("12345.50"))

    def test_what_is_not_a_statement(self):
        for data in (b"hello", b"%PDF-1.7 broken", pdf([[(10, "x")]]), pdf([[(10, "A letter about nothing much, with no figures in it at all, sorry.")]]), b""):
            with self.assertRaises(bp.Unreadable):
                bp.read(data)


class PageTests(Base):
    today = date(2026, 12, 10)

    def setUp(self):
        super().setUp()
        Card.objects.filter(pk=self.card.pk).update(last4="1234", statement_day=5, due_day=25, opening_date=date(2026, 9, 1), limit=D(200000))
        self.card = Card.objects.get(pk=self.card.pk)
        add = lambda kind, amount, d, note="", **kw: CardEntry.objects.create(card=self.card, kind=kind, amount=D(amount), date=d, note=note, **kw)
        self.shop = add("spend", "2500", date(2026, 11, 12), "Shwapno")
        self.pay = add("pay", "5000", date(2026, 11, 14))
        self.extra = add("spend", "777", date(2026, 11, 25), "Not at the bank")
        self.url = reverse("card_bill_pdf", args=[self.card.pk])

    def send(self, data, **more):
        return self.client.post(self.url, {"file": SimpleUploadedFile("s.pdf", data, content_type="application/pdf"), **more})

    def test_what_each_side_has(self):
        r = self.send(pdf(TABLE))
        c = r.context["cmp"]
        self.assertEqual({e.pk for e in c.both}, {self.shop.pk, self.pay.pk})
        self.assertEqual([(x.kind, x.note, x.amount, x.charge, x.on) for x in c.rows], [
            ("spend", "Daraz Online", D("9270.50"), "", True), ("charge", "Late Payment Fee", D("575.00"), "late", True)])
        self.assertEqual(c.only_app, [self.extra])
        self.assertContains(r, "12345.50")
        self.assertFalse(BillCheck.objects.exists())                        # only read so far
        self.assertEqual(CardEntry.objects.count(), 3)

    def test_saving_it(self):
        r = self.send(pdf(TABLE))
        data = {"both": [e.pk for e in r.context["cmp"].both], "total": "12345.50", "min_due": "617.28", "due": "2026-12-25", "rows": 2}
        for x in r.context["cmp"].rows:
            data.update({f"on-{x.n}": "1", f"card-{x.n}": self.card.pk, f"kind-{x.n}": x.kind, f"amount-{x.n}": x.amount_text, f"cur-{x.n}": "bdt",
                         f"date-{x.n}": x.day_text, f"note-{x.n}": x.note, f"charge-{x.n}": x.charge, f"seen-{x.n}": x.seen})
        url = reverse("card_bill_pdf_save", args=[self.card.pk, "2026-12-05"])
        r = self.client.post(url, data)
        self.assertRedirects(r, reverse("card_bill_check", args=[self.card.pk, "2026-12-05"]) + "?done=1")
        self.assertEqual(CardEntry.objects.filter(on_statement=True).count(), 4)
        self.assertEqual(BillCheck.objects.get().total, D("12345.50"))
        self.assertEqual(CardEntry.objects.get(note="Daraz Online").date, date(2026, 11, 20))
        self.client.post(url, data)                                          # twice: no second copy
        self.assertEqual(CardEntry.objects.filter(note="Daraz Online").count(), 1)
        again = self.send(pdf(TABLE)).context["cmp"]                         # now both sides have them
        self.assertEqual((len(again.rows), len(again.both)), (0, 4))

    def test_another_of_your_cards(self):
        Card.objects.filter(pk=self.card.pk).update(last4="9999")
        r = self.send(pdf(TABLE))
        self.assertEqual(r.context["wrong_card"], "1234")
        other = Card.objects.create(user=self.me, name="The right one", last4="1234", statement_day=5, due_day=25, limit=1000, opening_date=date(2026, 9, 1), opening_balance=50)
        self.assertEqual(self.send(pdf(TABLE)).context["c"], other)

    def test_a_locked_file_asks_for_its_password(self):
        r = self.client.post(self.url, {"file": SimpleUploadedFile("s.pdf", pdf(TABLE, "0101"))}, follow=True)
        self.assertContains(r, "The file has a password")
        r = self.send(pdf(TABLE, "0101"), password="0101")
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "0101")

    def test_a_bad_file_and_no_file(self):
        self.assertContains(self.client.post(self.url, {"file": SimpleUploadedFile("s.pdf", b"nope")}, follow=True), "That isn&#x27;t a PDF file.")
        self.assertRedirects(self.client.get(self.url), reverse("card_bill_check", args=[self.card.pk, "2026-12-05"]) + "#pdf", fetch_redirect_response=False)

    def test_the_check_page_offers_it(self):
        self.assertContains(self.client.get(reverse("card_bill_check", args=[self.card.pk, "2026-12-05"])), self.url)

    def test_a_statement_of_another_time(self):
        r = self.client.post(self.url, {"file": SimpleUploadedFile("s.pdf", pdf([[(10, "Statement Date: 20/03/2020")], [(10, "Total Amount Due 5,000.00 for the month")]]))}, follow=True)
        self.assertContains(r, "no bill near that day")


class LayoutTests(Base):
    """A statement read wrong: its layout to copy, with nothing of the person in it."""

    def setUp(self):
        super().setUp()
        Card.objects.filter(pk=self.card.pk).update(last4="1234", statement_day=5, due_day=25)
        self.entry("spend", "2500", 60)

    def send(self, rows):
        c = Card.objects.filter(user=self.me).first()
        return self.client.post(reverse("card_bill_pdf", args=[c.pk]),
                                {"file": SimpleUploadedFile("s.pdf", pdf(rows), "application/pdf")})

    def test_names_and_numbers_are_hidden(self):
        text = bp.mask("Mr. RAHIM Uddin, House 12\nCard Number: 4567 12XX XXXX 1234\nPayment Due Date 25-DEC-2026  Total Outstanding 12,345.50\n"
                       "24 Dec SHWAPNO Dhanmondi ৳১,২০০.০০ করিম")
        for secret in ("RAHIM", "Uddin", "4567", "1234", "12,345", "SHWAPNO", "Dhanmondi", "১", "করিম", "25-"):
            self.assertNotIn(secret, text)
        self.assertIn("Payment Due Date 00-DEC-0000  Total Outstanding 00,000.00", text)
        self.assertIn("Card Number: 0000", text)

    def test_a_layout_the_app_does_not_know(self):
        r = self.send([[(10, "SOMETHING ELSE ENTIRELY FOR RAHIM UDDIN")], [(10, "Nothing here says what is owed or when, at all.")]])
        self.assertContains(r, "Copy the layout")
        self.assertNotContains(r, "RAHIM")

    ODD = [[(10, "Your money matters, dear customer")], [(10, "Prepared on"), (60, "Kindly settle until"), (110, "Net figure now"), (155, "Least figure")],
           [(10, "05-DEC-2026"), (60, "25-DEC-2026"), (110, "12,345.50"), (155, "617.28")], [(10, "Unused: BDT 90,000.00")]]

    def test_every_figure_with_its_words(self):
        with self.assertRaises(bp.Unreadable) as err:
            bp.read(pdf(self.ODD))
        self.assertEqual([(p.raw, p.label) for p in err.exception.picks], [
            ("2026-12-05", "Prepared on"), ("2026-12-25", "Kindly settle until"), ("12345.50", "Net figure now"), ("617.28", "Least figure"), ("90000.00", "Unused")])

    def test_once_shown_it_finds_them_by_itself(self):
        bank = CardBank.objects.create(user=self.me, name="Odd Bank")
        Card.objects.filter(pk=self.card.pk).update(bank=bank)
        r = self.send(self.ODD)
        self.assertContains(r, "Which figure is which?")
        self.assertContains(r, 'data-words="Net figure now"')
        day = r.context["b"].date.isoformat()
        r = self.client.post(reverse("card_bill_pdf_save", args=[self.card.pk, day]), {
            "total": "12345.50", "min_due": "617.28", "due": "2026-12-25", "where_total": "Net figure now", "where_min_due": "Least figure",
            "where_due": "Kindly settle until", "where_made": "Prepared on", "where_usd": "", "where_other": "x"}, follow=True)
        self.assertContains(r, "Learned.")
        self.assertEqual(BillCheck.objects.get(card=self.card).total, D("12345.50"))
        bank.refresh_from_db()
        self.assertEqual(bank.pdf_labels, {"total": "Net figure now", "min_due": "Least figure", "due": "Kindly settle until", "made": "Prepared on"})
        s = bp.read(pdf(self.ODD), "", bank.pdf_labels)
        self.assertEqual((s.made, s.due, s.total, s.min_due), (date(2026, 12, 5), date(2026, 12, 25), D("12345.50"), D("617.28")))
        r = self.send(self.ODD)
        self.assertTemplateUsed(r, "cards/bank_pdf.html")

    def test_only_words_are_learned(self):
        bank = CardBank.objects.create(user=self.me, name="Odd Bank")
        self.assertFalse(bp.learn(bank, {"total": "House 12, Road 5", "due": "x", "min_due": "a" * 90, "color": "Net figure"}))
        self.assertEqual(bank.pdf_labels, {})

    def test_words_from_a_bad_backup_do_no_harm(self):
        for words in ({"total": 5, "due": None, "x": "y"}, [], "abc", {"total": "(((", "due": "   "}):
            self.assertEqual(bp.read(pdf(TABLE), "", words).total, D("12345.50"))

    def test_it_is_there_when_read_too(self):
        r = self.send(TABLE)
        self.assertContains(r, "Copy its layout")
        self.assertContains(r, "Payment Due Date")


class AddsUp(SimpleTestCase):
    """The statement checked against itself: owed before + added − paid = the bank's total."""

    def test_every_line_read_right(self):
        s = bp.adds_up(bp.read(pdf(TABLE)))
        self.assertEqual((s.opening, s.added, s.paid, s.total, s.ok), (D("5000.00"), D("12345.50"), D("5000.00"), D("12345.50"), True))

    def test_a_line_missed_or_the_wrong_way_round(self):
        short = [r for r in TABLE if (60, "DARAZ ONLINE") not in r]
        s = bp.adds_up(bp.read(pdf(short)))
        self.assertEqual((s.ok, s.gap, s.suspect), (False, D("9270.50"), None))
        turned = [[(x, t.replace("5,000.00 CR", "5,000.00")) for x, t in r] for r in TABLE]            # a bank that doesn't mark money in
        s = bp.adds_up(bp.read(pdf(turned)))
        self.assertEqual((s.gap, s.suspect.amount), (D("-10000.00"), D("5000.00")))

    def test_the_balance_before_is_never_taken_for_the_total(self):
        s = bp.parse("Statement Date: 05/12/2026\nPrevious Statement Balance  7,000.00\nTotal Amount Due  1,500.00\n12-NOV-26  KFC GULSHAN  1,500.00\n15-NOV-26 PAYMENT 7,000.00 CR")
        self.assertEqual((s.opening, s.total, bp.adds_up(s).ok), (D("7000.00"), D("1500.00"), True))

    def test_not_enough_to_tell(self):
        self.assertIsNone(bp.adds_up(bp.read(pdf(LABELLED))))
