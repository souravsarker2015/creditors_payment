"""The "If something happens" sheet (sheet.py): what's on it, what may never be, and the paper."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts import sheet, trusted
from apps.accounts.models import SafetySheet, SheetLine, TrustedPerson, UserProfile
from apps.cards.models import Card, CardBank
from apps.debtors.models import Debtor
from apps.debtors.models import Transaction as DTx
from apps.expense.models import ExpenseCategory, RecurringExpense
from apps.wallets.models import Wallet


class SecretsTests(SimpleTestCase):
    def test_a_card_number_a_pin_or_a_password_is_stopped(self):
        for text in ("4111 1111 1111 1111", "card 5555-5555-5555-4444", "৪১১১১১১১১১১১১১১১", "PIN 1234", "pin: 4821", "My password is Karim123", "পিন ১২৩৪", "পাসওয়ার্ড: abc12", "the PIN number is 9900"):
            with self.assertRaises(ValidationError, msg=text):
                sheet.no_secrets(text)

    def test_what_a_family_needs_is_fine(self):
        for text in ("", "Sonali Bank 1234567890123", "01711-111111", "+8801711111111", "The PIN is with my wife", "Password book, top shelf", "FDR 2029, 5 lakh", "Card ends in 1234", "x²"):
            sheet.no_secrets(text)


class SheetTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word", first_name="Rina")
        UserProfile.objects.filter(user=self.user).update(language="en")
        self.client.force_login(self.user)
        self.url = reverse("safety_sheet")
        today = timezone.localdate()
        bank = CardBank.objects.create(user=self.user, name="City Bank", hotline="16234")
        Card.objects.create(user=self.user, name="Visa Gold", bank=bank, last4="4321", limit=D("100000"), statement_day=5, due_day=20)
        Wallet.objects.create(user=self.user, name="Sonali Bank", kind="bank", number="1234567890123", opening_balance=D("7777"), opening_date=today)
        Wallet.objects.create(user=self.user, name="Purse", kind="cash", opening_balance=D("300"), opening_date=today)
        d = Debtor.objects.create(user=self.user, name="Hasan", phone="01711111111")
        DTx.objects.create(debtor=d, transaction_type=DTx.LEND, amount=D("5000"), date=today)
        rent = ExpenseCategory.objects.create(user=self.user, name="House rent")
        RecurringExpense.objects.create(user=self.user, category=rent, amount=D("15000"), frequency="MONTHLY", next_run_date=today + timedelta(days=3), start_date=today.replace(day=5))

    def add(self, kind="call", name="Karim", detail="My brother", **more):
        return self.client.post(self.url, {"action": "line", "kind": kind, "name": name, "detail": detail, **more})

    def html(self):
        return self.client.get(self.url).content.decode()

    def test_the_page_starts_with_what_fintrack_knows_and_no_amounts(self):
        html = self.html()
        for text in ("City Bank", "16234", "Visa Gold •••• 4321", "pay by day 20 of the month", "Sonali Bank", "1234567890123", "Hasan", "01711111111", "House rent", "day 5 of the month"):
            self.assertIn(text, html)
        for text in ("Purse", "৳5,000", "৳7,777", "৳15,000"):
            self.assertNotIn(text, html)
        self.assertFalse(SafetySheet.objects.exists())                         # looking saves nothing

    def test_amounts_only_when_asked_for(self):
        self.client.post(self.url, {"action": "choose", "note": "Be calm.", "language": "en", "shows": ["banks", "owed"], "amounts": "1"})
        html = self.html()
        self.assertIn("৳5,000", html)
        self.assertIn("৳7,777", html)
        self.assertNotIn("House rent", html)

    def test_adding_changing_moving_and_removing_a_line(self):
        self.assertRedirects(self.add(phone="01900000000"), self.url + "#call", fetch_redirect_response=False)
        self.add(name="Salma")
        a, b = SheetLine.objects.order_by("place")
        self.assertEqual((a.name, a.phone, b.name), ("Karim", "01900000000", "Salma"))
        self.client.post(reverse("safety_sheet_up", args=[b.pk]))
        self.assertEqual([x.name for x in SheetLine.objects.all()], ["Salma", "Karim"])
        self.client.post(reverse("safety_sheet_up", args=[b.pk]))              # already the first
        self.assertEqual([x.name for x in SheetLine.objects.all()], ["Salma", "Karim"])
        self.client.post(self.url, {"action": "line", "pk": a.pk, "name": "Karim Uddin", "detail": "", "phone": ""})
        a.refresh_from_db()
        self.assertEqual((a.name, a.phone, a.kind), ("Karim Uddin", "", "call"))
        self.client.post(reverse("safety_sheet_remove", args=[b.pk]))
        self.assertEqual([x.name for x in SheetLine.objects.all()], ["Karim Uddin"])

    def test_a_mistake_keeps_what_was_typed_and_opens_that_box(self):
        r = self.add(kind="paper", name="Cheque book", detail="PIN 1234 is inside")
        self.assertContains(r, "looks like a PIN or a password")
        self.assertContains(r, "PIN 1234 is inside")
        self.assertRegex(r.content.decode(), r'<details class="shp-add" name="sheet-line" open>')
        self.assertFalse(SheetLine.objects.exists())
        r = self.client.post(self.url, {"action": "choose", "note": "My card is 4111111111111111", "language": "en"})
        self.assertContains(r, "looks like a full card number")

    def test_someone_elses_line_cant_be_touched(self):
        x = SheetLine.objects.create(user=User.objects.create_user("other", password="x"), kind="call", name="Theirs")
        for name in ("safety_sheet_up", "safety_sheet_remove"):
            self.assertEqual(self.client.post(reverse(name, args=[x.pk])).status_code, 404)
        self.assertEqual(self.client.post(self.url, {"action": "line", "pk": x.pk, "name": "Mine"}).status_code, 404)
        self.assertNotIn("Theirs", self.html())
        self.assertEqual(self.client.post(self.url, {"action": "line", "kind": "nope", "name": "x"}).status_code, 302)

    def test_the_paper_and_when_to_print_it_again(self):
        self.add()
        r = self.client.get(reverse("safety_sheet_pdf"))
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertIn("no-store", r["Cache-Control"])
        self.assertIn("inline", self.client.get(reverse("safety_sheet_pdf") + "?open=1")["Content-Disposition"])
        self.assertFalse(self.client.get(self.url).context["changed"])
        DTx.objects.create(debtor=Debtor.objects.get(), transaction_type=DTx.LEND, amount=D("100"), date=timezone.localdate())
        self.assertFalse(self.client.get(self.url).context["changed"])          # an amount isn't on it
        self.add(name="Salma")
        self.assertTrue(self.client.get(self.url).context["changed"])
        self.assertContains(self.client.get(reverse("account_settings")), "Print it again")

    def test_the_paper_is_in_the_familys_language(self):
        import io

        from pypdf import PdfReader

        self.add(name="করিম", detail="আমার ভাই", phone="01900000000")
        for lang in ("bn", "en"):
            self.client.post(self.url, {"action": "choose", "language": lang, "shows": ["banks"], "note": "Line one\n\nLine two"})
            text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(self.client.get(reverse("safety_sheet_pdf")).content)).pages)
            self.assertIn("01900000000", text)
            self.assertIn("City Bank", text)
            self.assertEqual("If something happens to me" in text, lang == "en")

    def test_a_long_sheet_goes_on_to_more_pages_and_has_an_end(self):
        SheetLine.objects.bulk_create([SheetLine(user=self.user, kind="paper", name=f"Paper {i}", detail="in the blue file " * 12, place=i) for i in range(sheet.MOST)])
        self.assertTrue(self.client.get(reverse("safety_sheet_pdf")).content.startswith(b"%PDF"))
        self.add()
        self.assertEqual(SheetLine.objects.count(), sheet.MOST)

    def test_a_card_number_in_a_wallet_is_cut(self):
        Wallet.objects.create(user=self.user, name="Prepaid", kind="bank", number="4111111111111111", opening_date=timezone.localdate())
        html = self.html()
        self.assertNotIn("4111111111111111", html)
        self.assertIn("•••• 1111", html)

    def test_a_trusted_person_sees_it_only_when_ticked(self):
        self.add()
        self.client.post(self.url, {"action": "choose", "note": "Be calm.", "language": "en", "shows": ["banks", "owed"], "amounts": "1"})
        t = TrustedPerson.objects.create(user=self.user, name="Karim", email="karim@example.com", language="en", shows=["sheet"], key="k", stop_key="s")
        parts = trusted.page(t)
        self.assertEqual([p.key for p in parts], ["words", "call", "bank"])           # nobody's debts: those have their own box
        self.assertEqual({r.amount for p in parts for r in p.rows}, {None})
        r = self.client.get(reverse("trusted_preview", args=[t.pk]))
        self.assertContains(r, "Be calm.")
        self.assertNotContains(r, "৳7,777")
        for fmt in ("pdf", "xlsx"):
            from apps.core.exports import respond

            self.assertEqual(respond(trusted.report(t, parts), fmt).status_code, 200)
        t.shows = ["owed"]
        self.assertEqual([p.key for p in trusted.page(t)], ["owed"])
