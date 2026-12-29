"""Your own words for the ready messages (core/mywords.py): typed once, filled in for each person, the app's own when they can't be."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from apps.cards.models import Merchant
from apps.cards.views import _remind_text
from apps.core import mywords, nudges, slip
from apps.core.models import MessageText
from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.debtors.models import Debtor, Transaction as DebtorTx
from apps.shops.models import Shop, Transaction as ShopTx


class MyWordsTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw12345!", first_name="Rina", last_name="Das")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.url = reverse("message_words")
        self.karim = Debtor.objects.create(user=self.me, name="Karim", name_bn="করিম", phone="01711000000")

    def mine(self, key, text, lang="en"):
        return MessageText.objects.create(user=self.me, key=key, lang=lang, text=text)

    def test_without_any_the_app_says_it(self):
        self.assertIn("a friendly reminder", nudges.owes_you(self.karim, D(500), lang="en").text)

    def test_mine_go_instead_filled_in(self):
        self.mine("ask", "Bhai {name}, {amount} please. — {me}")
        self.assertEqual(nudges.owes_you(self.karim, D(500), lang="en").text, "Bhai Karim, ৳500 please. — Rina Das")
        self.assertIn("a friendly reminder", nudges.owes_you(self.karim, D(500), self.today - timedelta(days=2), lang="en").text)     # late has a box of its own
        self.mine("ask_late", "{name}: it was {date}")
        self.assertIn("Karim: it was ", nudges.owes_you(self.karim, D(500), self.today - timedelta(days=2), lang="en").text)

    def test_each_language_is_its_own(self):
        self.mine("ask", "{name} ভাই, {amount} লাগবে", "bn")
        self.assertEqual(nudges.owes_you(self.karim, D(500), lang="bn").text, "করিম ভাই, ৳500 লাগবে")
        self.assertIn("a friendly reminder", nudges.owes_you(self.karim, D(500), lang="en").text)

    def test_never_a_hole_in_it(self):
        self.mine("ask", "{name}, {amount} by {date}")
        self.assertIn("a friendly reminder", nudges.owes_you(self.karim, D(500), lang="en").text)
        self.assertIn("Karim, ৳500 by ", nudges.owes_you(self.karim, D(500), self.today + timedelta(days=3), lang="en").text)

    def test_what_you_owe(self):
        c = Creditor.objects.create(user=self.me, name="Bank")
        self.mine("owe", "Soon, {name}.")
        self.mine("owe_late", "Sorry {name}!")
        self.assertEqual(nudges.you_owe(c, D(5), None, self.today, "en").text, "Soon, Bank.")
        self.assertEqual(nudges.you_owe(c, D(5), self.today - timedelta(days=1), self.today, "en").text, "Sorry Bank!")

    def test_slips(self):
        self.mine("got", "Got {amount}. {left} left.")
        self.mine("gave", "Paid {amount}.")
        c, s = Creditor.objects.create(user=self.me, name="C"), Shop.objects.create(user=self.me, name="S")
        d_in = DebtorTx.objects.create(debtor=self.karim, transaction_type=DebtorTx.RECEIVE, amount=D(100), date=self.today)
        c_out = CreditorTx.objects.create(creditor=c, transaction_type=CreditorTx.REPAY, amount=D(70), date=self.today)
        s_buy = ShopTx.objects.create(shop=s, transaction_type=ShopTx.PURCHASE, amount=D(30), date=self.today)
        self.assertEqual(slip.message("debtor", False, self.karim, d_in, D(40), "en").text, "Got ৳100. ৳40 left.")
        self.assertIn("nothing is left", slip.message("debtor", False, self.karim, d_in, D(0), "en").text)      # nothing for {left}
        self.assertIn("Got ", slip.message("creditor", True, c, c_out, D(40), "en").text)
        self.assertEqual(slip.message("creditor", False, c, c_out, D(0), "en").text, "Paid ৳70.")
        self.assertIn("on credit", slip.message("shop", True, s, s_buy, D(30), "en").text)

    def test_merchants(self):
        m = Merchant.objects.create(user=self.me, name="Rahim Store")
        self.mine("merchant", "{name}, my {amount}!")
        with translation.override("en"):
            self.assertEqual(_remind_text(m, D(900)), "Rahim Store, my ৳900!")
            self.assertIn("bill", _remind_text(m, D(900), "EBL", self.today))                   # asking to pay a bill stays the app's

    def test_someone_elses_words_are_theirs(self):
        MessageText.objects.create(user=User.objects.create_user("you", password="pw12345!"), key="ask", lang="en", text="Theirs")
        self.assertNotIn("Theirs", nudges.owes_you(self.karim, D(500), lang="en").text)

    def test_the_page_saves_changes_and_takes_back(self):
        r = self.client.get(self.url + "?say=en")
        self.assertContains(r, "a friendly reminder")
        for kind in mywords.KINDS.values():
            self.assertContains(r, f'name="{kind.key}"')
            self.assertNotIn("Karim", next(x["start"] for x in r.context["rows"] if x["kind"] is kind))
        r = self.client.post(self.url, {"ask": "Hi {name}\r\n{amount}", "owe": ""}, follow=True)
        self.assertContains(r, "your words from now on")
        self.assertEqual(list(MessageText.objects.values_list("key", "lang", "text")), [("ask", "en", "Hi {name}\n{amount}")])
        self.client.post(self.url, {"ask": "Changed"})
        self.assertEqual(MessageText.objects.get().text, "Changed")
        self.assertContains(self.client.post(self.url, {"ask": " "}, follow=True), "own words are back")
        self.assertFalse(MessageText.objects.exists())

    def test_a_word_that_does_not_exist_is_said(self):
        self.client.get(self.url + "?say=en")
        r = self.client.post(self.url, {"ask": "Hi {nam}", "owe": "Fine"})
        self.assertContains(r, "{nam}")
        self.assertContains(r, "Nothing is saved yet")
        self.assertContains(r, ">Fine</textarea>")                # what was typed stays
        self.assertContains(self.client.post(self.url, {"ask": "x" * 601}), "Too long")
        self.assertContains(self.client.post(self.url, {"ask": "{left}"}), "isn")      # asking has nothing for it
        self.assertFalse(MessageText.objects.exists())

    def test_in_bangla(self):
        with translation.override("bn"):
            r = self.client.get(self.url + "?say=bn")
        self.assertContains(r, "করিম")

    def test_one_question_for_a_whole_list(self):
        DebtorTx.objects.create(debtor=self.karim, transaction_type=DebtorTx.LEND, amount=D(100), date=self.today)
        self.mine("ask", "One {name}")
        self.client.get(reverse("debtor_list") + "?say=en")
        before = self._questions()
        for i in range(4):
            d = Debtor.objects.create(user=self.me, name=f"D{i}")
            DebtorTx.objects.create(debtor=d, transaction_type=DebtorTx.LEND, amount=D(100), date=self.today)
        self.assertEqual(self._questions(), before)

    def _questions(self):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        with CaptureQueriesContext(connection) as q:
            self.assertContains(self.client.get(reverse("debtor_list")), "One Karim")
        return len(q)
