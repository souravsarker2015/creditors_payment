"""The charge check filled in from a month of wallet and bank SMS (fee_sms.py)."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.test import SimpleTestCase
from django.urls import reverse

from apps.wallets.models import Transfer

from .. import charge_check as cc
from .. import fee_sms as fx
from ..models import Card, CardEntry, ChargeCheck
from .test_charge_check import Check

TODAY = date(2026, 12, 25)


class Reading(SimpleTestCase):
    def one(self, text):
        m = fx.read(text, TODAY)
        return (m.amounts[0], m.fee, m.day, m.way, m.bank) if m else None

    def test_what_a_wallet_says_it_took(self):
        d = date(2026, 12, 4)
        for text, want in (
            ("Payment of Tk 5,000.00 to City Bank Credit Card is successful. Fee Tk 9.25. Balance Tk 1,000.00. TrxID DH000AAA16 at 04/12/2026 19:10", (D(5000), D("9.25"), d, "bill", False)),
            ("Bill successfully paid.\nBiller: VISA Card\nA/C: 4111****1234\nAmount: Tk 12,000.00\nFee: Tk 0.00\nTrxID: DH000AAA24 at 04/12/2026 19:35", (D(12000), D(0), d, "bill", False)),
            ("Transfer to Bank Successful.\nAmount: Tk 3,000.00\nBank: EBL\nCharge: Tk 37.50\nTxnID: 73IJKL56\nBalance: Tk 90.00", (D(3000), D("37.50"), None, "bank", False)),
            ("Fee Tk9.00. Your A/C 017 has been debited Tk500.00 for bill payment. Balance Tk700.00. TxnId:QQQQ Date:04/12/2026 07:00 PM", (D(500), D("9.00"), d, "", False)),
            ("Send Money to Debit Card Tk ৫,০০০.০০ সফল। চার্জ Tk ৫০.০০. TrxID AB12CD34EF at 04/12/2026 10:00", (D(5000), D(50), d, "debit", False)),
        ):
            self.assertEqual(self.one(text), want, text)

    def test_what_isnt_card_money_going_out(self):
        for text in ("Cash In Tk 1,000.00 from 01700000000 successful. Fee Tk 0.00. Balance Tk 1,500.00. TrxID AB12CD34EF at 01/12/2026 10:30",
                     "Cash Out Tk 1,000.00 to 01700000000 successful. Fee Tk 18.50. Balance Tk 500.00. TrxID CD56EF78GH at 01/12/2026 11:00",
                     "You have received Tk 500.00 from 01700000000. Ref 123. Fee Tk 0.00. Balance Tk 1,000.00. TrxID EF90GH12IJ at 01/12/2026 12:00",
                     "Tk1,000.00 received from A/C 01700000000. Fee Tk0.00. Balance Tk1,234.56. TxnId:XXXX Date:01/12/2026 10:30 PM",
                     "Send Money Tk 200.00 to 01700000000 successful. Fee Tk 5.00. Balance Tk 800.00. TrxID GH34IJ56KL at 01/12/2026 13:00",
                     "Your bKash OTP is 123456. Do not share this with anyone.",
                     "Payment of Tk 500.00 failed. Please try again.",
                     "EBL CARDS: Payment of BDT 12,500.00 credited to Card 532900**0000 on 05-Dec-26",
                     "EBL CARDS: Purchase txn BDT 480 from SAMPLE FOOD OUTLET BD. Card 532900**0000 on 06-Dec-26",
                     "AC 12345**6789 is debited with BDT 1,500.00 as MFS Transfer-bKash on 03-Dec-26", "Hello there", ""):
            self.assertIsNone(self.one(text), text)

    def test_a_paste_becomes_its_messages(self):
        a = "Payment of Tk 5,000.00 to X Card is successful. Fee Tk 9.25. Balance Tk 1.00. TrxID DH000AAA16 at 04/12/2026 19:10"
        b = "Bill successfully paid.\nBiller: VISA Card\nAmount: Tk 750.00\nFee: Tk 0.00\nTrxID: DH000AAA24 at 05/12/2026 19:35"
        c = "Cash Out Tk 500.00 successful. Fee Tk 8.50. Balance Tk 400.00. TxnID: DEF45678"
        for sep in ("\n", "\n\n", ". "):
            self.assertEqual([len(sm) > 20 for sm in fx.split(sep.join((a, b, c)))], [True] * 3, repr(sep))
        self.assertEqual(len(fx.split(a + " Avail 10% discount on the next one.")), 1)
        self.assertEqual(len(fx.split("\n".join([c] * 400))), fx.MANY)
        self.assertEqual(fx.split(""), [])


class Filling(Check):
    def setUp(self):
        super().setUp()
        self.sms_url = reverse("card_charge_sms")
        self.a = self.pay(self.card, self.bkash, "8000", self.day, fee=D("80"))
        self.b = self.pay(self.card2, self.bkash, "2000", self.day + timedelta(days=1), fee=D("20"))
        self.c = self.cash(self.card, self.bkash, "10000", self.day, fee=D("150"))

    def wallet(self, amount, fee, day=None, trx="DH000AAA16", to="City Credit Card"):
        return f"Payment of Tk {amount} to {to} is successful. Fee Tk {fee}. Balance Tk 1,000.00. TrxID {trx} at {day or self.day:%d/%m/%Y} 19:10"

    def bank_sms(self, amount, day=None):
        return f"BDT {amount} debited from your card for add money to bKash on {day or self.day:%d-%b-%Y}. Avail limit BDT 50,000"

    def read(self, *texts):
        return self.client.post(self.sms_url, {"month": f"{self.month:%Y-%m}", "sms": "\n\n".join(texts)})

    def save(self, page, **change):
        rows = page.context["found"].rows
        data = {"action": "save", "month": f"{self.month:%Y-%m}", "months": [f"{m:%Y-%m}" for m in page.context["months"]], "row": [r.key for r in rows]}
        for r in rows:
            if r.fee is not None:
                data |= {f"on-{r.key}": "1", f"fee-{r.key}": r.fee_text}
        return self.client.post(self.sms_url, {k: v for k, v in (data | change).items() if v is not None}, follow=True)

    def test_each_message_finds_its_record_and_the_check_fills_in(self):
        page = self.read(self.wallet("8,000.00", "92.50"), self.wallet("2,000.00", "20.00", self.b.date, "DH000AAA17"), self.bank_sms("10,172.50"),
                         "Cash Out Tk 500.00 successful. Fee Tk 8.50. Balance Tk 400.00. TxnID: DEF45678")
        got = {r.move.pk: (r.fee, r.same) for r in page.context["found"].rows}
        self.assertEqual(got, {self.a.pk: (D("92.50"), False), self.b.pk: (D("20.00"), True), self.c.pk: (D("172.50"), False)})
        self.assertEqual(page.context["found"].out, 1)
        self.assertContains(page, "You wrote ৳80")
        self.assertFalse(ChargeCheck.objects.exists())                       # nothing before it's looked over
        r = self.save(page)
        self.assertContains(r, "3 records looked at, 2 charges put right. 2 lines of the check are filled in.")
        for e, fee in ((self.a, "92.50"), (self.b, "20.00"), (self.c, "172.50")):
            e.refresh_from_db()
            self.assertEqual(e.fee, D(fee))
        self.assertEqual(self.line(self.bkash, "bill").took, D("112.50"))
        self.assertEqual(self.line(self.bkash, "in", self.ebl).took, D("172.50"))

    def test_only_some_found_the_line_stays_to_be_checked(self):
        r = self.save(self.read(self.wallet("8,000.00", "80.00")))
        self.assertContains(r, "1 record looked at, and every charge was right.")
        self.assertIsNone(self.line(self.bkash, "bill").took)

    def test_one_not_ticked_is_left_alone(self):
        page = self.read(self.wallet("8,000.00", "92.50"))
        r = self.save(page, **{f"on-e{self.a.pk}": None})
        self.assertContains(r, "Nothing was ticked")
        self.a.refresh_from_db()
        self.assertEqual(self.a.fee, D(80))

    def test_two_alike_and_the_same_message_twice(self):
        again = self.pay(self.card, self.bkash, "8000", self.day + timedelta(days=2), fee=D("80"))
        one, two = self.wallet("8,000.00", "81.00", trx="AAAAAAAA11"), self.wallet("8,000.00", "82.00", again.date, "AAAAAAAA12")
        rows = self.read(two, one, one).context["found"].rows
        self.assertEqual({r.move.pk: r.fee for r in rows}, {self.a.pk: D(81), again.pk: D(82)})

    def test_far_away_or_another_amount_isnt_it(self):
        found = self.read(self.wallet("8,000.00", "81.00", self.day + timedelta(days=5)), self.wallet("7,999.00", "81.00", trx="AAAAAAAA12"),
                          self.bank_sms("11,000.00")).context["found"]
        self.assertEqual((found.rows, len(found.loose)), ([], 3))
        page = self.client.get(found.loose[1].url)                           # "Write it down": the form, filled in
        self.assertContains(page, 'value="7999.00"')
        self.assertEqual((page.context["guide"]["fee"], page.context["guide"]["feeSaid"]), ("81.00", True))

    def test_no_charge_in_it_and_no_day(self):
        page = self.read(self.bank_sms("10,000.00"), "Payment Successful.\nAmount: Tk 8,000.00\nCard Bill\nTxnID: 73QRST90\nBalance: Tk 3.00")
        self.assertEqual({r.fee for r in page.context["found"].rows}, {None})
        self.assertEqual(len(page.context["found"].rows), 2)
        self.assertContains(page, "gives only the amount")
        self.assertContains(self.save(page), "Nothing was ticked")

    def test_a_transfer_to_the_bank_and_another_month(self):
        old = (self.month - timedelta(days=1)).replace(day=9)
        t = Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.bank, amount=D("3000"), fee=D("0"), date=old)
        page = self.read(self.wallet("3,000.00", "37.50", old, to="EBL Bank Account"))
        r = self.save(page)
        t.refresh_from_db()
        self.assertEqual(t.fee, D("37.50"))
        self.assertEqual(r.context["m"].start, old.replace(day=1))
        self.assertEqual(ChargeCheck.objects.get().took, D("37.50"))

    def test_bad_or_someone_elses_changes_nothing(self):
        theirs = Card.objects.create(user=self.other, name="Theirs", limit=D("90000"), statement_day=1, due_day=20)
        e = CardEntry.objects.create(card=theirs, kind="pay", amount=D("8000"), wallet=self.bkash, route="mfs_bill", date=self.day, fee=D("1"))
        base = {"action": "save", "month": f"{self.month:%Y-%m}", "months": [f"{self.month:%Y-%m}"]}
        for key, fee, say in ((f"e{e.pk}", "5", "Nothing was ticked"), (f"e{self.a.pk}", "abc", "an amount"), (f"e{self.a.pk}", "-5", "an amount"), (f"e{self.a.pk}", "NaN", "an amount"),
                              (f"e{self.a.pk}", "8001", "can&#x27;t be right"), ("x1", "5", "Nothing was ticked")):
            r = self.client.post(self.sms_url, {**base, "row": [key], f"on-{key}": "1", f"fee-{key}": fee}, follow=True)
            self.assertContains(r, say)
        for x, fee in ((e, 1), (self.a, 80)):
            x.refresh_from_db()
            self.assertEqual(x.fee, D(fee))
        self.assertFalse(ChargeCheck.objects.exists())

    def test_a_card_never_goes_over_its_limit_for_it(self):
        Card.objects.filter(pk=self.card.pk).update(limit=D("2160"))         # 10,000 + 150 − 8,000: ৳10 left
        r = self.save(self.read(self.bank_sms("10,172.50"), self.wallet("8,000.00", "92.50")))
        self.assertContains(r, "The records weren&#x27;t changed.")
        self.a.refresh_from_db(), self.c.refresh_from_db()
        self.assertEqual((self.a.fee, self.c.fee), (D(80), D(150)))

    def test_the_way_in_from_the_check(self):
        self.assertContains(self.client.get(self.url, {"month": f"{self.month:%Y-%m}"}), self.sms_url)
        self.assertContains(self.client.get(self.sms_url), "How to copy a month of them")
        self.assertContains(self.read("nothing here"), "None of them matched a record")
        self.assertEqual(cc.month_of("x", self.today), self.month)
