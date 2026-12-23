"""Card and merchant statements as files (cards/statements.py): a card's bill or its whole history, and what a
merchant took, gave back and still holds — the file they also get with each email reminder."""
import io
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.wallets.models import Wallet

from .. import merchant_mail as mm
from .. import services as sv
from .. import statements
from ..models import Card, CardEntry, Merchant, MerchantReturn

PW = "Str0ng-pass-123"
DAY = date(2027, 1, 22)


def cells(content):
    ws = load_workbook(io.BytesIO(content)).active
    return [[c.value for c in row] for row in ws.iter_rows()]


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW, first_name="Sourov", last_name="Sarker")
        self.client.force_login(self.me)
        self.city = Card.objects.create(user=self.me, name="City Amex", limit=D("500000"), statement_day=6, due_day=20,
                                        opening_date=date(2026, 1, 1), last4="4821")
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim Store", fee_rate=D("1"), email="rahim@example.com")
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D("100000"), fee=D("1000"),
                                 date=date(2026, 12, 7), note="Stock")
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D("20000"), fee=D("200"),
                                 date=date(2027, 1, 8))
        cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=date(2026, 1, 1))
        MerchantReturn.objects.create(merchant=self.rahim, wallet=cash, amount=D("99000"), date=date(2027, 1, 9))

    def row(self, day=DAY):
        return sv.merchant_rows(self.me, day, only=Merchant.objects.get(pk=self.rahim.pk))[0]


class MerchantStatementTests(Base):
    def test_each_move_with_what_they_still_hold_and_by_when(self):
        r = statements.merchant_report(self.me, self.row(), DAY)
        self.assertEqual([x[2] for x in r.rows], ["Paid with City Amex — Stock", "Paid with City Amex", "Gave it back, into Cash"])
        self.assertEqual([x[6] for x in r.rows], [D("99000"), D("118800"), D("19800")])       # still with them, after each
        self.assertEqual(r.rows[0][7], "Settled")                                              # what came back paid the oldest
        self.assertIn("by 20 Feb", r.rows[1][7])                                               # the 6 Feb bill's pay-by date
        self.assertEqual(r.tones, [None, "warn", None])
        self.assertEqual(r.totals[3:7], [D("120000"), D("1200"), D("99000"), D("19800")])
        self.assertIn("Still with them", [c.label for c in r.columns])

    def test_late_money_is_marked(self):
        r = statements.merchant_report(self.me, self.row(date(2027, 2, 25)), date(2027, 2, 25))
        self.assertEqual(r.tones[1], "critical")
        self.assertIn("late", r.rows[1][7])

    def test_the_merchants_own_copy_speaks_to_them(self):
        r = statements.merchant_report(self.me, self.row(), DAY, to_merchant=True)
        labels = [c.label for c in r.columns]
        self.assertIn("Still with you", labels)
        self.assertIn("Your cut", labels)
        self.assertEqual(r.prepared_for, "Rahim Store")
        self.assertIn("From Sourov Sarker", r.subtitle)
        self.assertTrue(statements.merchant_pdf(self.me, self.row(), DAY).startswith(b"%PDF"))

    def test_download_pdf_excel_and_a_place_to_sign(self):
        url = reverse("card_merchant_export", args=[self.rahim.pk])
        with mock.patch("apps.cards.views._today", return_value=DAY):
            pdf = self.client.get(url, {"export": "pdf", "sign": "1", "sign_second": "Rahim"})
            sheet = self.client.get(url, {"export": "xlsx"})
        self.assertEqual(pdf["Content-Type"], "application/pdf")
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        flat = [v for row in cells(sheet.content) for v in row if v is not None]
        self.assertIn("Merchant statement", flat)
        self.assertIn("Paid with City Amex — Stock", flat)

    def test_only_your_own(self):
        other = User.objects.create_user("other", "o@example.com", PW)
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("card_merchant_export", args=[self.rahim.pk])).status_code, 404)

    def test_email_the_statement_with_the_pdf(self):
        with mock.patch("apps.cards.views._today", return_value=DAY):
            r = self.client.post(reverse("card_merchant_statement_mail", args=[self.rahim.pk]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 1)
        msg = mail.outbox[0]
        self.assertEqual(msg.to, ["rahim@example.com"])
        self.assertEqual(msg.bcc, ["me@example.com"])
        name, content, kind = msg.attachments[0]
        self.assertTrue(name.startswith("statement-rahim-store") and name.endswith(".pdf"))
        self.assertEqual(kind, "application/pdf")
        self.assertTrue(content.startswith(b"%PDF"))

    def test_reminders_bring_the_statement_too(self):
        step = mm.Step("2027-02-20:d2", "before", 2)
        msg = mm.message(self.me, self.row(date(2027, 2, 18)), step, date(2027, 2, 18))
        self.assertEqual([a[2] for a in msg.attachments], ["application/pdf"])

    def test_a_statement_that_cant_be_made_never_stops_the_reminder(self):
        step = mm.Step("2027-02-20:d2", "before", 2)
        with mock.patch("apps.cards.statements.merchant_pdf", side_effect=RuntimeError("boom")):
            msg = mm.message(self.me, self.row(date(2027, 2, 18)), step, date(2027, 2, 18))
        self.assertEqual(msg.attachments, [])


class CardStatementTests(Base):
    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.city, kind="spend", amount=D("3500"), date=date(2026, 12, 10), note="Groceries")

    def test_a_bill(self):
        st = sv.card_state(self.city, DAY)
        bill = next(b for b in st.bills if b.date == date(2027, 1, 6))
        r = statements.card_report(self.me, self.city, st, DAY, bill)
        self.assertEqual(r.title, "City Amex — bill of 6 Jan 2027")
        self.assertIn("•••• 4821", r.subtitle)
        self.assertIn("Pay by 20 Jan 2027", r.subtitle)
        self.assertEqual(r.totals[3], bill.charges)
        self.assertEqual([s[0] for s in r.summary][:4], ["Left from the bill before", "New on this bill", "Paid in this period", "The bill"])

    def test_download_a_bill_and_the_whole_history(self):
        url = reverse("card_export", args=[self.city.pk])
        with mock.patch("apps.cards.views._today", return_value=DAY):
            bill = self.client.get(url, {"bill": "2027-01-06", "export": "pdf"})
            everything = self.client.get(url, {"export": "xlsx"})
            missing = self.client.get(url, {"bill": "2027-01-07"})
            broken = self.client.get(url, {"bill": "x"})
        self.assertTrue(bill.content.startswith(b"%PDF"))
        flat = [v for row in cells(everything.content) for v in row if v is not None]
        self.assertIn("City Amex — all records", flat)
        self.assertEqual((missing.status_code, broken.status_code), (404, 404))

    def test_the_pages_offer_them(self):
        with mock.patch("apps.cards.views._today", return_value=DAY):
            card = self.client.get(reverse("card_detail", args=[self.city.pk]), {"tab": "bills"}).content.decode()
            merchant = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk])).content.decode()
        self.assertIn(reverse("card_export", args=[self.city.pk]) + "?bill=2027-01-06", card)
        self.assertIn(reverse("card_merchant_export", args=[self.rahim.pk]), merchant)
        self.assertIn(reverse("card_merchant_statement_mail", args=[self.rahim.pk]), merchant)


class MonthlyStatementTests(Base):
    """On the admin's day of the month each merchant with an email gets their statement by themselves."""

    def day(self, n):
        from apps.accounts.models import ServerSettings

        s = ServerSettings.load()
        s.merchant_statement_day = n
        s.merchant_mail_days, s.merchant_mail_today, s.merchant_mail_late = "", False, 0     # no reminders in the way
        s.save()

    def test_off_by_default(self):
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 0)
        self.assertEqual(mail.outbox, [])

    def test_on_its_day_once_a_month_with_the_pdf(self):
        self.day(1)
        self.assertEqual(mm.run(self.me, date(2027, 1, 31)), 0)
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["rahim@example.com"])
        self.assertEqual(m.bcc, ["me@example.com"])
        self.assertTrue(m.attachments[0][0].endswith(".pdf"))
        self.assertEqual(mm.run(self.me, date(2027, 2, 2)), 0)             # once this month
        self.assertIn("statement:2027-02", Merchant.objects.get(pk=self.rahim.pk).mail_sent)
        self.assertEqual(mm.run(self.me, date(2027, 3, 1)), 1)             # and again next month

    def test_a_day_the_worker_missed_still_goes_but_not_weeks_later(self):
        self.day(1)
        self.assertEqual(mm.run(self.me, date(2027, 2, 4)), 1)
        self.day(1)
        Merchant.objects.filter(pk=self.rahim.pk).update(mail_sent={})
        self.assertEqual(mm.run(self.me, date(2027, 2, 20)), 0)

    def test_the_last_day_of_the_month(self):
        self.day(31)
        self.assertEqual(mm.run(self.me, date(2027, 2, 27)), 0)
        self.assertEqual(mm.run(self.me, date(2027, 2, 28)), 1)

    def test_not_for_a_merchant_with_nothing_held_and_nothing_moved(self):
        self.day(1)
        MerchantReturn.objects.create(merchant=self.rahim, wallet=MerchantReturn.objects.first().wallet, amount=D("19800"),
                                      date=date(2027, 1, 10))
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 1)             # settled in January: the news still goes
        self.assertEqual(mm.run(self.me, date(2027, 4, 1)), 0)             # a quiet month after: nothing

    def test_reminders_and_their_last_day_dont_mix_with_it(self):
        self.day(1)
        mm.run(self.me, date(2027, 2, 1))
        self.assertIsNone(mm.last_sent(Merchant.objects.get(pk=self.rahim.pk)))

    def test_the_merchant_page_says_when(self):
        self.day(5)
        page = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk]))
        self.assertContains(page, "Their monthly statement goes on")

    def test_the_admin_picks_the_day(self):
        from apps.accounts.models import ServerSettings

        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        self.client.post(reverse("server_settings"), {"action": "carduse", "carduse-merchant_statement_day": "31"})
        self.assertEqual(ServerSettings.current().merchant_statement_day, 31)
        self.assertEqual(mm.next_statement(date(2027, 2, 10)), date(2027, 2, 28))


class OwnStatementDayTests(Base):
    """Each merchant can have their own statement day, or none (Merchant.statement_day)."""

    def setUp(self):
        super().setUp()
        from apps.accounts.models import ServerSettings

        s = ServerSettings.load()
        s.merchant_mail_days, s.merchant_mail_today, s.merchant_mail_late = "", False, 0
        s.merchant_statement_day = 1
        s.save()

    def own(self, day, mail_on=True):
        Merchant.objects.filter(pk=self.rahim.pk).update(statement_day=day, mail_on=mail_on)

    def test_their_own_day_instead_of_the_usual(self):
        self.own(10)
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 0)
        self.assertEqual(mm.run(self.me, date(2027, 2, 10)), 1)
        self.assertEqual(mm.next_statement(date(2027, 2, 11), Merchant.objects.get(pk=self.rahim.pk)), date(2027, 3, 10))

    def test_never_for_them_even_on_the_usual_day(self):
        self.own(0)
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 0)
        self.assertIsNone(mm.next_statement(date(2027, 2, 1), Merchant.objects.get(pk=self.rahim.pk)))

    def test_the_usual_day_needs_the_reminders_on_but_their_own_day_doesnt(self):
        self.own(None, mail_on=False)
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 0)
        self.own(1, mail_on=False)
        self.assertEqual(mm.run(self.me, date(2027, 2, 1)), 1)

    def test_the_daily_run_finds_them_with_their_own_day_and_another_merchant_without_email(self):
        from apps.cards import email as card_email

        Merchant.objects.create(user=self.me, name="Karim Telecom")              # no email: never hid Rahim's
        self.own(3, mail_on=False)
        self.assertEqual(card_email.run_merchants(date(2027, 2, 3)), 1)

    def test_the_form_offers_the_usual_day_their_own_or_never(self):
        page = self.client.get(reverse("card_merchant_edit", args=[self.rahim.pk]))
        self.assertContains(page, "Same as all merchants (day 1)")
        self.assertContains(page, "Never")
        r = self.client.post(reverse("card_merchant_edit", args=[self.rahim.pk]),
                             {"name": "Rahim Store", "fee_rate": "1", "email": "rahim@example.com", "mail_on": "on", "statement_day": "15"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).statement_day, 15)
        self.client.post(reverse("card_merchant_edit", args=[self.rahim.pk]),
                         {"name": "Rahim Store", "fee_rate": "1", "email": "rahim@example.com", "statement_day": ""})
        self.assertIsNone(Merchant.objects.get(pk=self.rahim.pk).statement_day)

    def test_the_page_says_their_own_day_or_off(self):
        self.own(15)
        page = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk]))
        self.assertContains(page, "(Their own day.)")
        self.own(0)
        page = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk]))
        self.assertContains(page, "No monthly statement for them")
