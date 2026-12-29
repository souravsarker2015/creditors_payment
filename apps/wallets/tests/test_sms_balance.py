"""Balances from a pasted SMS (wallets/sms_balance.py): found, put beside the right wallet or card, never saved."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.cards.models import Card
from apps.wallets.models import Adjustment, Wallet
from apps.wallets.sms_balance import find

TODAY = date(2026, 12, 29)


class FindTests(SimpleTestCase):
    def one(self, text):
        got = find(text, TODAY)
        self.assertEqual(len(got), 1, text)
        return got[0]

    def test_the_ways_they_write_it(self):
        for text, amount in (
                ("You have received Tk 500.00 from 01711000000. Fee Tk 0.00. Balance Tk 1,234.50. TrxID BL12AB34 at 29/12/2026 14:05", "1234.50"),
                ("Money Received.\nAmount: Tk 300.00\nSender: 01711000000\nTxnID: 71ABC\nBalance: Tk 9,875.25\n28/12/2026 10:30", "9875.25"),
                ("Tk1,000.00 cash-out. NetBal:Tk2,500.75. TxnId:123456 Date:27-DEC-26 09:10:11 am", "2500.75"),
                ("Dear Customer, your A/C ***4321 is debited BDT 2,000.00 on 28-Dec-26. Avl Bal: BDT 45,000.00", "45000"),
                ("Available balance in A/C ***4321 is BDT 12,000.00 as on 28-12-2026", "12000"),
                ("আপনার একাউন্টে ৳৫০০ জমা হয়েছে। বর্তমান ব্যালেন্স ৳১২,৩৪৫.৫০", "12345.50"),
                ("Bal 700.00Tk", "700")):
            with self.subTest(text):
                f = self.one(text)
                self.assertEqual((f.amount, f.owed), (D(amount), False))

    def test_a_cards_outstanding_is_owed(self):
        f = self.one("Your card ****1234 total outstanding balance is BDT 15,300.00. Avail limit BDT 84,700.00")
        self.assertEqual((f.amount, f.owed), (D("15300"), True))

    def test_what_is_not_a_balance(self):
        for text in ("Insufficient balance. Please add Tk 500", "Your OTP is 123456", "Tk 500 received. Avail limit BDT 85,000", "", "balance"):
            with self.subTest(text):
                self.assertEqual(find(text, TODAY), [])

    def test_the_day_and_the_time(self):
        f = self.one("Tk1,000.00 cash-out. NetBal:Tk2,500.75. Date:27-DEC-26 09:10:11 pm")
        self.assertEqual((f.day, f.time), (date(2026, 12, 27), (21, 10)))

    def test_many_lines_without_a_gap(self):
        got = find("Cash Out Tk 500. Balance Tk 900.00. TrxID A1 at 28/12/2026 10:00\nSend Money Tk 100. Balance Tk 800.00. TrxID A2 at 28/12/2026 12:00", TODAY)
        self.assertEqual([(f.amount, f.time) for f in got], [(D(900), (10, 0)), (D(800), (12, 0))])

    def test_a_long_paste_is_quick(self):
        import time

        t = time.monotonic()
        find("balance is now is now : - . tk tk " * 800, TODAY)
        self.assertLess(time.monotonic() - t, 2)


class ReadTests(TestCase):
    def setUp(self):
        self.me = get_user_model().objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.cash = Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(1000))
        self.bkash = Wallet.objects.create(user=self.me, name="bKash", kind="mobile", number="01711222333")
        self.city = Wallet.objects.create(user=self.me, name="City Bank", kind="bank", number="1234567894321")
        self.card = Card.objects.create(user=self.me, name="EBL Visa", limit=D(100000), statement_day=5, due_day=20, last4="1234")

    def read(self, text):
        return self.client.post(reverse("wallet_check_read"), {"text": text}).json()

    def put(self, text):
        return {x["key"]: x["v"] for x in self.read(text)["put"]}

    def test_each_goes_where_it_belongs(self):
        now = f"{date.today():%d/%m/%Y}"
        got = self.put(f"You have received Tk 500.00 from 01711000000. Fee Tk 0.00. Balance Tk 1,234.50. TrxID BL12AB34 at {now} 14:05\n\n"
                       "Your A/C ***4321 is debited BDT 2,000.00. Avl Bal: BDT 45,000.00\n\nCard ****1234 outstanding BDT 15,300.00")
        self.assertEqual(got, {f"w{self.bkash.pk}": "1234.50", f"w{self.city.pk}": "45000.00", f"c{self.card.pk}": "15300.00"})
        self.assertFalse(Adjustment.objects.exists())

    def test_the_newest_of_the_same_one(self):
        a, b = date.today() - timedelta(days=2), date.today() - timedelta(days=1)
        r = self.read(f"Balance Tk 700.00. TrxID A2 at {b:%d/%m/%Y} 09:00\n\nBalance Tk 900.00. TrxID A1 at {a:%d/%m/%Y} 23:00")
        self.assertEqual([x["v"] for x in r["put"]], ["700.00"])
        self.assertIn("what moved after it", r["put"][0]["when"])

    def test_another_accounts_number_isnt_put_anywhere(self):
        r = self.read("City Bank: your A/C ***9999 is debited BDT 2,000.00. Avl Bal: BDT 45,000.00")
        self.assertEqual((r["put"], r["loose"][0]["v"]), ([], "45000.00"))
        self.assertEqual({x["name"] for x in r["loose"][0]["for"]}, {"Cash", "bKash", "City Bank"})

    def test_two_that_could_be_it_are_asked_about(self):
        Wallet.objects.create(user=self.me, name="bKash shop", kind="mobile")
        r = self.read("Balance Tk 700.00. TrxID A2")
        self.assertEqual((r["put"], len(r["loose"])), ([], 1))

    def test_nothing_in_it_is_said(self):
        self.assertIn("No balance was found", self.read("hello")["none"])

    def test_only_your_own_and_only_by_post(self):
        self.assertEqual(self.client.get(reverse("wallet_check_read")).status_code, 405)
        self.client.force_login(get_user_model().objects.create_user("you", password="pw12345!"))
        self.assertEqual(self.read("Balance Tk 700.00. TrxID A2")["loose"][0]["for"], [])

    def test_the_page_has_the_box(self):
        self.assertContains(self.client.get(reverse("wallet_check")), "Have the SMS? Paste it")
