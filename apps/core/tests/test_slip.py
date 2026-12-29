"""The slip of one entry (core/slip.py) and amounts in words (core/inwords.py)."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.core.inwords import BN, taka
from apps.core.models import FileLook
from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.shops.models import Shop, Transaction as ST


class WordsTests(SimpleTestCase):
    def test_english(self):
        for amount, words in (("0", "Zero taka only"), ("5200", "Five thousand two hundred taka only"), ("21", "Twenty-one taka only"),
                              ("1234567.50", "Twelve lakh thirty-four thousand five hundred sixty-seven taka and fifty paisa only"),
                              ("20000000", "Two crore taka only"), ("0.25", "Twenty-five paisa only"), ("10000000000", "One thousand crore taka only")):
            self.assertEqual(taka(D(amount), "en"), words)

    def test_bangla(self):
        self.assertEqual((len(BN), len(set(BN))), (100, 100))
        for amount, words in (("5200", "পাঁচ হাজার দুই শত টাকা মাত্র"), ("150075.5", "এক লাখ পঞ্চাশ হাজার পঁচাত্তর টাকা পঞ্চাশ পয়সা মাত্র")):
            self.assertEqual(taka(D(amount), "bn"), words)


class SlipTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!", first_name="Sumi")
        self.client.force_login(self.me)
        self.karim = Creditor.objects.create(user=self.me, name="Karim", name_bn="করিম", phone="01711222333")
        CT.objects.create(creditor=self.karim, transaction_type="BORROW", amount=D(9000), date=date(2026, 1, 1))
        self.paid = CT.objects.create(creditor=self.karim, transaction_type="REPAY", amount=D(5200), date=date(2026, 2, 1), note="First part")
        self.last = CT.objects.create(creditor=self.karim, transaction_type="REPAY", amount=D(3800), date=date(2026, 3, 1))

    def get(self, kind, tx, query=""):
        return self.client.get(reverse("slip", args=[kind, tx.pk]) + query)

    def test_what_was_paid_and_what_was_left_then(self):
        r = self.get("creditor", self.paid)
        for text in ("Payment slip", "Paid to", "৳5,200", "Five thousand two hundred taka only", "First part", "৳3,800", "wa.me/8801711222333"):
            self.assertContains(r, text)
        self.assertEqual(r.context["message"].text, "Hello Karim, I paid you ৳5,200 on 1 February 2026. After this I still owe you ৳3,800. Thank you!")
        self.assertIn("After this nothing is left between us.", self.get("creditor", self.last).context["message"].text)

    def test_the_message_in_bangla(self):
        r = self.get("creditor", self.paid, "?say=bn")
        self.assertIn("করিম", r.context["message"].text)
        self.assertContains(r, "Payment slip")

    def test_a_debtor_and_a_shop(self):
        rahim, store = Debtor.objects.create(user=self.me, name="Rahim"), Shop.objects.create(user=self.me, name="Store")
        lent = DT.objects.create(debtor=rahim, transaction_type="LEND", amount=D(500), date=date(2026, 1, 1))
        got = DT.objects.create(debtor=rahim, transaction_type="RECEIVE", amount=D(700), date=date(2026, 1, 2))
        bought = ST.objects.create(shop=store, transaction_type="PURCHASE", amount=D(80), date=date(2026, 1, 1))
        self.assertContains(self.get("debtor", lent), "Given to")
        self.assertIn("After this ৳500 is left for you to pay.", self.get("debtor", lent).context["message"].text)
        r = self.get("debtor", got)
        self.assertContains(r, "Money receipt")
        self.assertContains(r, "Paid too much")
        self.assertContains(r, "Add a phone number")
        self.assertContains(self.get("shop", bought), "Bought from")

    def test_the_files_with_the_persons_own_look(self):
        FileLook.objects.create(user=self.me, key="slip", title="Receipt of {person}", bottom_text="Thanks {phone}")
        self.assertEqual(self.get("creditor", self.paid, "?export=pdf")["Content-Type"], "application/pdf")
        self.assertEqual(self.get("creditor", self.paid, "?export=xlsx").status_code, 200)
        self.assertContains(self.client.get(reverse("file_look", args=["slip"])), "Receipt of Karim")

    def test_the_setup_stands_upright_at_first(self):
        self.assertTrue(self.client.get(reverse("file_look", args=["slip"])).context["form"].initial["upright"])

    def test_only_your_own(self):
        self.client.force_login(get_user_model().objects.create_user("you", password="pw12345!"))
        self.assertEqual(self.get("creditor", self.paid).status_code, 404)
        self.assertEqual(self.client.get("/core/slip/other/1/").status_code, 404)

    def test_the_menu_beside_an_entry(self):
        self.assertContains(self.client.get(reverse("creditor_detail", args=[self.karim.pk])), reverse("slip", args=["creditor", self.paid.pk]))
