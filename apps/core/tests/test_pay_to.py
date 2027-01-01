"""Where the money goes (core/pay_to.py): their number on their page, yours at the end of what asks for money."""
import io
from datetime import date
from decimal import Decimal as D

import openpyxl
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from apps.core import nudges, pay_to
from apps.core.models import MessageText
from apps.creditors.models import Creditor, CreditorCategory, Transaction as CreditorTx
from apps.debtors.models import Debtor
from apps.household.models import HouseholdMember
from apps.shops.models import Shop

DAY = date(2026, 6, 1)


class LineTests(SimpleTestCase):
    def test_the_number_is_found_however_it_is_written(self):
        for text, number in (("bKash 01711-111111", "01711111111"), ("DBBL 123.456.7890, Mirpur, routing 090260123", "1234567890"), ("+880 1711 111111 (Nagad)", "+8801711111111"),
                             ("বিকাশ ০১৭১১-১১১১১১", "০১৭১১১১১১১১"), ("Cash, at the shop", "Cash, at the shop"), ("Road 12, house 7", "Road 12, house 7")):
            self.assertEqual(pay_to.lines(text)[0].number, number, text)

    def test_empty_lines_go(self):
        self.assertEqual([x.text for x in pay_to.lines("  bKash   01711111111 \r\n\n Bank 99999 ")], ["bKash 01711111111", "Bank 99999"])


class PayToTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.words = reverse("message_words")

    def test_their_number_is_on_their_page(self):
        c = Creditor.objects.create(user=self.me, name="Karim", pay_to="bKash 01711-111111")
        for who, name in ((c, "creditor_detail"), (Shop.objects.create(user=self.me, name="Molla", pay_to="bKash 01711-111111"), "shop_detail"),
                          (HouseholdMember.objects.create(user=self.me, name="Ma", pay_to="bKash 01711-111111"), "household_member_detail")):
            self.assertContains(self.client.get(reverse(name, args=[who.pk])), 'data-pto="01711111111"', msg_prefix=name)

    def test_offered_only_while_something_is_owed(self):
        c = Creditor.objects.create(user=self.me, name="Karim")
        url = reverse("creditor_detail", args=[c.pk])
        self.assertNotContains(self.client.get(url), "Add their bKash or bank number")
        CreditorTx.objects.create(creditor=c, transaction_type="BORROW", amount=D(500), date=DAY)
        self.assertContains(self.client.get(url), "Add their bKash or bank number")

    def test_written_in_the_form(self):
        c = Creditor.objects.create(user=self.me, name="Karim")
        self.assertContains(self.client.get(reverse("creditor_edit", args=[c.pk])), 'id="id_pay_to"')
        self.client.post(reverse("creditor_edit", args=[c.pk]), {"name": "Karim", "pay_to": "Nagad 01811111111", "category": CreditorCategory.objects.filter(user=self.me).first().pk})
        c.refresh_from_db()
        self.assertEqual(c.pay_to, "Nagad 01811111111")

    def test_the_sheet_carries_it_there_and_back(self):
        Creditor.objects.create(user=self.me, name="Karim", pay_to="bKash 01711111111")
        r = self.client.get(reverse("creditor_list"), {"export": "xlsx"})
        rows = [[v for v in row] for row in openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)]
        self.assertTrue(any("bKash 01711111111" in row for row in rows))
        up = SimpleUploadedFile("c.csv", b"name,where to send the money\nRahim,Nagad 01911111111\n", content_type="text/csv")
        self.client.post(reverse("creditor_import"), {"csv_file": up})
        self.assertEqual(Creditor.objects.get(name="Rahim").pay_to, "Nagad 01911111111")

    def test_yours_goes_with_what_asks_for_money(self):
        d = Debtor.objects.create(user=self.me, name="Rubel", phone="01700000000")
        self.assertNotIn("send it here", nudges.owes_you(d, D(500)).text)
        self.client.post(self.words, {"pay_to": " bKash 01711-111111 \n\n"})
        self.assertEqual(MessageText.objects.get(user=self.me, key="pay_to").text, "bKash 01711-111111")
        self.assertTrue(nudges.owes_you(d, D(500)).text.endswith("You can send it here:\nbKash 01711-111111"))
        with translation.override("bn"):
            self.assertIn("bKash 01711-111111", nudges.owes_you(d, D(500)).text)
        c = Creditor.objects.create(user=self.me, name="Karim")
        self.assertNotIn("bKash", nudges.you_owe(c, D(500)).text)                # you pay them: your number has nothing to do there
        self.assertContains(self.client.get(self.words), "bKash 01711-111111")
        self.client.post(self.words, {"pay_to": ""})
        self.assertNotIn("bKash", nudges.owes_you(d, D(500)).text)

    def test_in_your_own_words_it_stands_where_you_put_it(self):
        d = Debtor.objects.create(user=self.me, name="Rubel")
        MessageText.objects.create(user=self.me, key="ask", lang="en", text="Hi {name}, {amount} to {pay_to} please")
        self.assertIn("Hello Rubel", nudges.owes_you(d, D(500)).text)             # no number written: no hole, the app's words
        MessageText.objects.create(user=self.me, key="pay_to", lang="", text="bKash 01711111111")
        self.assertEqual(nudges.owes_you(d, D(500)).text, "Hi Rubel, ৳500 to bKash 01711111111 please")

    def test_the_boxes_left_alone_keep_it(self):
        """A form without the box (an old page still open) doesn't empty it."""
        MessageText.objects.create(user=self.me, key="pay_to", lang="", text="bKash 01711111111")
        self.client.post(self.words, {"ask": "Hi {name}, {amount} please"})
        self.assertTrue(MessageText.objects.filter(key="pay_to").exists())

    def test_the_page_shows_the_ending_in_the_language_of_the_message(self):
        MessageText.objects.create(user=self.me, key="pay_to", lang="", text="bKash 01711111111")
        tails = {r["kind"].key: r["tail"] for r in self.client.get(self.words, {"say": "en"}).context["rows"]}
        self.assertEqual(tails["ask"], "\n\nYou can send it here:\nbKash 01711111111")
        self.assertEqual(tails["owe"], "")
        bn = {r["kind"].key: r["tail"] for r in self.client.get(self.words, {"say": "bn"}).context["rows"]}
        self.assertNotIn("You can", bn["ask"])

    def test_too_long_is_refused(self):
        r = self.client.post(self.words, {"pay_to": "9" * 250})
        self.assertContains(r, "Too long for a message")
        self.assertFalse(MessageText.objects.exists())
