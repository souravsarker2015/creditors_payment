"""Where the card money is (cards/money.py), the bank's SMS against a payment (cards/sms.py), and the complaint letter
(cards/letter.py)."""
import shutil
import subprocess
from datetime import date, timedelta
from decimal import Decimal as D
from unittest import skipUnless

from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import translation

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import letter as lt
from .. import services as sv
from .. import sms
from ..models import CardBank, CardEntry, Merchant
from ..money import where
from .test_care import Base

TODAY = date(2026, 12, 24)


class WhereTests(Base):
    def setUp(self):
        super().setUp()
        self.ebl = self.make("EBL", limit=D("300000"))
        self.karim = Merchant.objects.create(user=self.me, name="Karim")

    def now(self):
        states = sv.states(self.me, self.today)
        return where(self.me, states, sv.merchant_rows(self.me, self.today))

    def test_nothing_owed_shows_nothing(self):
        self.assertIsNone(self.now())
        self.assertNotContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Where your card money is")

    def test_cards_merchants_and_wallets_add_up(self):
        self.entry("merchant", "100000", 3, merchant=self.karim, fee=D("2000"))
        self.entry("spend", "50000", 2, card=self.ebl)
        Wallet.objects.create(user=self.me, name="Home cash", kind="cash", opening_date=date(2026, 1, 1), opening_balance=D("30000"))
        w = self.now()
        self.assertEqual((w.owed, w.with_merchants, w.in_wallets, w.short), (150000, 98000, 30000, 22000))
        self.assertEqual(w.free, D("350000"))
        self.assertAlmostEqual(sum(float(p) for _k, p in w.parts), 100, places=1)
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(page, "৳22,000 less than you owe")
        self.assertContains(page, "৳2,50,000 free")
        Wallet.objects.update(opening_balance=D("60000"))
        w = self.now()
        self.assertEqual((w.short, w.left), (0, 8000))
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Enough to clear every card, with ৳8,000 left over.")

    def test_a_merchant_holding_money_shows_even_with_the_cards_clear(self):
        self.entry("merchant", "10000", 3, merchant=self.karim)
        self.entry("pay", "10000", 1, route="direct")
        w = self.now()
        self.assertEqual((w.owed, w.with_merchants, w.parts), (0, 10000, []))
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "merchants still hold some of your money")

    def test_someone_elses_money_never_shows(self):
        from django.contrib.auth.models import User

        Wallet.objects.create(user=User.objects.create_user("other"), name="Theirs", kind="cash", opening_date=date(2026, 1, 1), opening_balance=D("999"))
        self.entry("spend", "500", 2)
        self.assertEqual(self.now().wallets, [])


class SmsReadTests(SimpleTestCase):
    def read(self, text):
        return sms.read(text, TODAY)

    def test_the_ways_banks_write_it(self):
        for text, amount, day in (
            ("BDT 15,000.00 has been debited from A/C ***4521 for card payment on 24-DEC-26. Balance BDT 85,210.50", "15000", TODAY),
            ("Dear Customer, payment of Tk.12,345.50 received for card 4***1111 on 20/12/2026. Avail limit Tk 1,50,000", "12345.50", date(2026, 12, 20)),
            ("Avl Bal BDT 9,000. Tk 7500 paid to credit card ending 1111, 2026-12-19", "7500", date(2026, 12, 19)),
            ("Your outstanding is BDT 60,000; auto debit BDT 20,000 on 18 Dec 2026", "20000", date(2026, 12, 18)),
            ("১৫,০০০ টাকা পরিশোধ হয়েছে ২৪/১২/২০২৬। ব্যালেন্স ৳২,০০০", "15000", TODAY),
            ("Payment 5,000/- Tk received", "5000", None),
        ):
            with self.subTest(text=text):
                x = self.read(text)
                self.assertEqual((x.amount, x.day, x.failed), (D(amount), day, False))

    def test_a_balance_is_not_offered_as_the_payment(self):
        self.assertEqual(self.read("BDT 1,850 debited for card payment. Balance BDT 61,150").amounts, [D("1850")])
        self.assertEqual(self.read("Available limit BDT 61,150").amounts, [D("61150")])       # nothing else in it

    def test_a_pay_by_date_to_come_is_not_the_payments(self):
        self.assertEqual(self.read("Tk 500 paid 23/12/26. Next due date 15/01/27").day, date(2026, 12, 23))

    def test_failed_and_empty(self):
        self.assertTrue(self.read("Auto debit of BDT 5,000 was unsuccessful due to insufficient balance").failed)
        self.assertEqual(self.read("Hello 31/02/2026 there").amounts, [])
        self.assertIsNone(self.read("Hello 31/02/2026 there").day)
        self.assertEqual(self.read("").amounts, [])


class SmsPageTests(Base):
    def setUp(self):
        super().setUp()
        self.entry("spend", "50000", 40)
        self.bank = Wallet.objects.create(user=self.me, name="DBBL", kind="bank", opening_date=date(2026, 1, 1), opening_balance=D("90000"))
        self.pay = self.entry("pay", "20000", 5, route="direct", wallet=self.bank, note="Auto-debit")

    def post(self, e=None, **data):
        return self.client.post(reverse("card_entry_sms", args=[(e or self.pay).pk]), data, follow=True)

    def test_another_amount_is_put_right_in_one_tap(self):
        d = self.pay.date
        r = self.post(action="read", sms=f"BDT 18,500 debited for card payment on {d:%d/%m/%Y}. Bal BDT 71,500")
        self.assertContains(r, "The bank took ৳18,500, not ৳20,000")
        self.pay.refresh_from_db()
        self.assertEqual(self.pay.amount, 20000)                 # reading changes nothing
        r = self.post(action="fix", amount=str(r.context["sms"]["fixes"][0]["amount"]), date=d.isoformat())
        self.assertContains(r, "Put right: ৳18,500")
        self.pay.refresh_from_db()
        self.assertEqual((self.pay.amount, self.pay.date, self.pay.wallet), (D("18500"), d, self.bank))
        self.assertEqual(sv.card_state(self.card, self.today).owed, D("31500"))

    def test_the_same_amount_matches(self):
        self.assertContains(self.post(action="read", sms="Tk 20,000 paid to your card"), "It matches: ৳20,000")

    def test_a_failed_auto_debit_says_so(self):
        self.assertContains(self.post(action="read", sms="BDT 20,000 auto debit failed: insufficient balance"), "couldn&#x27;t take the money")

    def test_never_over_the_limit_through_it(self):
        self.entry("spend", "170000", 1)                         # only fits because of the ৳20,000
        r = self.post(action="fix", amount="5000", date=self.pay.date.isoformat())
        self.assertContains(r, "Nothing was changed")
        self.pay.refresh_from_db()
        self.assertEqual(self.pay.amount, 20000)

    def test_bad_input_other_records_and_other_people(self):
        for data in ({"amount": "x", "date": "2026-12-01"}, {"amount": "-5", "date": "2026-12-01"}, {"amount": "5", "date": "nope"},
                     {"amount": "5", "date": (self.today + timedelta(days=1)).isoformat()}):
            self.assertContains(self.post(action="fix", **data), "can&#x27;t be used")
        spend = self.entry("spend", "100", 3)
        self.post(spend, action="fix", amount="5", date="2026-12-01")
        spend.refresh_from_db()
        self.assertEqual(spend.amount, 100)
        self.client.logout()
        from django.contrib.auth.models import User
        self.client.force_login(User.objects.create_user("other"))
        self.assertEqual(self.post(action="fix", amount="5", date="2026-12-01").status_code, 404)


class LetterTests(Base):
    def setUp(self):
        super().setUp()
        self.card.bank = CardBank.objects.create(user=self.me, name="City Bank")
        self.card.save()
        self.e = self.entry("spend", "6500", 10, note="Unknown shop")
        self.url = reverse("card_letter", args=[self.e.pk])

    def test_it_says_what_when_and_how_much(self):
        self.client.post(reverse("card_dispute", args=[self.e.pk]), {"action": "told", "on": self.today.isoformat(), "ref": "SR-77"})
        r = self.client.get(self.url, {"why": "twice", "lang": "en"})
        text = r.context["text"]
        for bit in ("City Bank", "ending 1111", "৳6,500", "Unknown shop", "charged twice", "SR-77"):
            self.assertIn(bit, text)
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[self.e.pk])), self.url)

    def test_the_right_amount_goes_in(self):
        self.assertIn("it should be ৳5,600", self.client.get(self.url, {"why": "amount", "right": "5,600", "lang": "en"}).context["text"])
        self.assertIn("not what I agreed to pay", self.client.get(self.url, {"why": "amount", "right": "abc", "lang": "en"}).context["text"])

    def test_in_bangla_whatever_the_apps_language(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "en"})
        self.assertIn("বিষয়", self.client.get(self.url, {"lang": "bn"}).context["text"])
        for e, why in ((self.e, r) for r, _l in lt.REASONS if r != "kind"):
            subject, text = lt.write(e, why, "bn", self.today)
            self.assertNotIn("Please", text)
            self.assertNotRegex(subject, "Complaint")
        self.assertEqual(translation.get_language()[:2], "en")

    def test_the_pdf_carries_the_changed_words(self):
        r = self.client.post(self.url, {"lang": "bn", "subject": "অভিযোগ", "text": "আমার কার্ডে ভুল চার্জ\n\nMy own words"})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertIn("attachment", r["Content-Disposition"])

    @skipUnless(shutil.which("pdftotext"), "needs pdftotext")
    def test_every_line_is_on_the_page(self):
        text = "ব্যবস্থাপক\nCity Bank\nধন্যবাদ\n\nRina Akter\nবাংলা\nLast line"
        r = self.client.post(self.url, {"lang": "bn", "subject": "x", "text": text})
        got = subprocess.run(["pdftotext", "-", "-"], input=r.content, capture_output=True, timeout=30)
        for line in ("City Bank", "Rina Akter", "Last line"):
            self.assertIn(line, got.stdout.decode())
        self.assertNotIn("No font", got.stderr.decode())

    def test_a_fee_has_its_own_reasons_and_a_payment_has_no_letter(self):
        fee = self.entry("charge", "575", 4, charge_type="late")
        self.assertEqual([v for v, _l in lt.reasons(fee)], ["twice", "amount", "fee", "rule", "kind"])
        pay = self.entry("pay", "100", 1, route="direct")
        self.assertEqual(self.client.get(reverse("card_letter", args=[pay.pk])).status_code, 404)

    def test_only_yours(self):
        from django.contrib.auth.models import User

        self.client.force_login(User.objects.create_user("other"))
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertEqual(CardEntry.objects.count(), 1)
