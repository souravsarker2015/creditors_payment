"""Many bank SMS pasted at once (sms.split, many.py), and the SMS about taka moved to the dollar part (sms.read_move)."""
from datetime import date
from decimal import Decimal as D

from django.test import SimpleTestCase
from django.urls import reverse

from apps.expense.models import ExpenseCategory
from apps.wallets.models import Wallet

from .. import many, sms
from ..models import Card, CardEntry, EntryKind, Merchant
from .test_care import Base
from .test_usd_fix import Base as UsdBase

T = date(2026, 12, 25)
WEEK = """UCB
20/12/2026 10:33 AM
BDT 2,500.00 spent on your card ****1234 at SHWAPNO on 20-DEC-26.
Avail limit BDT 85,000.
Your OTP is 443322. Never share it.
Dear Customer, your payment of BDT 15,000 has been received for card ****1234 on 21-DEC-26. Thank you.
Dear customer, BDT 700 purchase at AGORA with card ****1234 on 22-DEC-26 was declined. Insufficient limit.

Purchase at KFC GULSHAN
Amount: BDT 1,250
Card: ****1234
22-DEC-26

Purchase at PIZZA HUT
Amount: BDT 900
Card: ****1234
23-DEC-26
Statement of your card ****1234 is ready
Total amount due BDT 40,000
Minimum due BDT 2,000
Payment due date 10-JAN-27
Late fee of BDT 575 charged on your card ****1234 on 24-DEC-26
Avail balance BDT 10"""


class SplitTests(SimpleTestCase):
    def test_a_week_is_cut_into_its_messages(self):
        got = [(x.nothing or x.kind, str(x.amount or ""), x.day) for x in (sms.read_new(m, T) for m in sms.split(WEEK))]
        self.assertEqual(got, [("spend", "2500.00", date(2026, 12, 20)), ("otp", "", None), ("pay", "15000", date(2026, 12, 21)),
                               ("failed", "", date(2026, 12, 22)), ("spend", "1250", date(2026, 12, 22)), ("spend", "900", date(2026, 12, 23)),
                               ("bill", "40000", None), ("charge", "575", date(2026, 12, 24))])

    def test_one_message_over_many_lines_stays_one(self):
        self.assertEqual(len(sms.split("BDT 2,500.00 spent\non card 1234 at SHWAPNO\non 24-DEC-26. Avail limit\nBDT 85,000")), 1)
        self.assertEqual(len(sms.split("Dear Customer,\n\nBDT 500 spent at KFC.\n\nThank you\nUCB")), 1)
        self.assertEqual(sms.split("  \n "), [])

    def test_a_date_line_above_each(self):
        got = sms.split("20/12/2026 10:33\nBDT 500 spent at KFC\n21/12/2026 9:10 PM\nBDT 600 spent at AGORA")
        self.assertEqual([sms.read_new(m, T).day for m in got], [date(2026, 12, 20), date(2026, 12, 21)])

    def test_a_shop_followed_by_its_amount_on_one_line(self):
        got = sms.read_new("Purchase at PIZZA HUT Amount: BDT 900 Card: ****1234 23-DEC-26", T)
        self.assertEqual((got.shop, got.amount, got.day), ("Pizza Hut", D("900"), date(2026, 12, 23)))

    def test_no_more_than_the_most(self):
        self.assertEqual(len(sms.split("\n".join(f"BDT {i + 100} spent at KFC" for i in range(100)))), sms.MANY)

    def test_a_limit_beside_dollars_is_not_the_amount(self):
        x = sms.read_new("USD 12.50 spent on card ****1234 at NETFLIX on 24-DEC-26. Avail limit BDT 85,000", T)
        self.assertEqual((x.amounts, x.usd), ([], [D("12.50")]))


class MoveTests(SimpleTestCase):
    def check(self, text, usd, taka, worked=""):
        m = sms.read_move(text, D(122), T)
        self.assertEqual((m.usd, m.taka, m.worked), (D(usd), D(taka), worked), text)

    def test_both_amounts(self):
        self.check("BDT 6,125.00 has been transferred to USD 50.00 of your card ****1234 @ BDT 122.50", "50", "6125")
        self.check("USD 45.20 has been credited to your card (USD 1 = BDT 121.5) after adjusting BDT 5,491.80. Avail limit BDT 90,000", "45.20", "5491.80")

    def test_only_one_of_them(self):
        self.check("USD 50 adjusted from your BDT balance", "50", "6100", "taka")
        self.check("USD 50 adjusted at BDT 123 from your balance", "50", "6150", "taka")
        self.check("Taka 6100 moved to the dollar part", "50", "6100", "usd")
        self.assertIsNone(sms.read_move("Your request is done. Thank you", D(122), T))


class ManyPageTests(Base):
    def setUp(self):
        super().setUp()
        self.url, self.save_url = reverse("card_sms"), reverse("card_sms_save")
        Card.objects.filter(pk=self.card.pk).update(last4="1234")
        self.card.refresh_from_db()

    def page(self, text):
        r = self.client.post(self.url, {"sms": text})
        self.assertTemplateUsed(r, "cards/many.html")
        return r

    def post(self, rows, **more):
        """Send the page's rows as a browser would: the ticked ones say so, the rest only have their fields."""
        data = {"rows": len(rows), **more}
        for r in rows:
            data.update({f"card-{r.n}": r.card.pk if r.card else "", f"kind-{r.n}": r.kind, f"amount-{r.n}": r.amount_text, f"cur-{r.n}": "usd" if r.usd else "bdt",
                         f"date-{r.n}": r.day_text, f"note-{r.n}": r.note, f"category-{r.n}": r.category or "", f"wallet-{r.n}": r.wallet or "",
                         f"merchant-{r.n}": r.merchant or "", f"charge-{r.n}": r.charge, f"seen-{r.n}": r.seen})
            if r.on:
                data[f"on-{r.n}"] = "1"
        return self.client.post(self.save_url, data)

    def test_a_week_is_saved_in_one_go(self):
        food = ExpenseCategory.objects.create(user=self.me, name="Groceries")
        CardEntry.objects.create(card=self.card, kind="spend", amount=100, date=date(2026, 11, 2), note="Shwapno", category=food)
        text = WEEK.replace("20-DEC-26", self.today.strftime("%d-%b-%y"))
        for d in ("21-DEC-26", "22-DEC-26", "23-DEC-26", "24-DEC-26"):
            text = text.replace(d, self.today.strftime("%d-%b-%y"))
        text = text.replace("20/12/2026", self.today.strftime("%d/%m/%Y"))
        r = self.page(text)
        rows, skips = r.context["rows"], r.context["skips"]
        self.assertEqual(sorted(x.kind for x in rows), ["charge", "pay", "spend", "spend", "spend"])
        self.assertTrue(all(x.on for x in rows), [x.why for x in rows])
        self.assertEqual([s.why for s in skips], ["otp", "failed", "bill"])
        self.assertEqual(next(x for x in rows if x.note == "Shwapno").category, food.pk)
        before = CardEntry.objects.count()
        self.post(rows)
        self.assertEqual(CardEntry.objects.count() - before, 5)
        self.assertEqual(CardEntry.objects.get(kind="charge").charge_type, "late")
        # the button pressed twice: nothing is saved again
        again = self.post(rows)
        self.assertEqual(CardEntry.objects.count() - before, 5)
        self.assertContains(again, "just saved")

    def test_what_is_written_down_already_is_not_ticked(self):
        day = self.today.strftime("%d-%b-%y")
        CardEntry.objects.create(card=self.card, kind="spend", amount=500, date=self.today, note="KFC")
        rows = self.page(f"BDT 500 spent on card ****1234 at KFC on {day}\nBDT 500 spent on card ****1234 at AGORA on {day}").context["rows"]
        self.assertEqual([(x.note, x.on) for x in rows], [("KFC", False), ("Agora", True)])       # one record answers for one message

    def test_the_same_message_twice(self):
        day = self.today.strftime("%d-%b-%y")
        rows = self.page("\n\n".join([f"BDT 500 spent on card ****1234 at KFC on {day}"] * 2)).context["rows"]
        self.assertEqual([x.on for x in rows], [True, False])

    def test_over_the_limit_comes_back_and_the_rest_is_saved(self):
        day = self.today.strftime("%d-%b-%y")
        big = int(self.card.limit) + 1
        rows = self.page(f"BDT {big} spent on card ****1234 at SHOP on {day}\nBDT 400 spent on card ****1234 at KFC on {day}").context["rows"]
        r = self.post(rows)
        self.assertEqual(list(CardEntry.objects.filter(kind="spend").values_list("amount", flat=True)), [D(400)])
        self.assertEqual(len(r.context["rows"]), 1)
        self.assertIn("free", r.context["rows"][0].error)

    def test_a_payment_the_same_day_goes_first(self):
        day = self.today.strftime("%d-%b-%y")
        CardEntry.objects.create(card=self.card, kind="spend", amount=self.card.limit, date=self.today, note="Laptop")
        rows = self.page(f"BDT 3,000 spent on card ****1234 at KFC on {day}\nPayment of BDT 5,000 received for card ****1234 on {day}").context["rows"]
        self.post(rows)
        self.assertEqual(CardEntry.objects.filter(note="KFC").count(), 1)

    def test_unknown_card_or_wallet_waits_for_you(self):
        Card.objects.create(user=self.me, name="Second", limit=1000, statement_day=1, due_day=20)
        day = self.today.strftime("%d-%b-%y")
        rows = self.page(f"BDT 300 spent at KFC on {day}\nBDT 900 cash withdrawal at ATM from card ****1234 on {day}").context["rows"]
        self.assertEqual([x.on for x in rows], [False, False])
        rows[0].on = rows[1].on = True
        self.post(rows)
        self.assertFalse(CardEntry.objects.exists())

    def test_through_a_merchant_with_their_usual_cut(self):
        m = Merchant.objects.create(user=self.me, name="Karim Store", fee_rate=D("2"))
        day = self.today.strftime("%d-%b-%y")
        rows = self.page(f"BDT 10,000 spent on card ****1234 at KARIM STORE on {day}\nBDT 200 spent on card ****1234 at KFC on {day}").context["rows"]
        self.post(rows)
        e = CardEntry.objects.get(kind=EntryKind.MERCHANT)
        self.assertEqual((e.merchant, e.fee), (m, D("200")))

    def test_cash_goes_to_the_wallet_used_last(self):
        w = Wallet.objects.create(user=self.me, name="My bKash", kind="mobile")
        CardEntry.objects.create(card=self.card, kind="cash", amount=100, wallet=w, date=date(2026, 11, 3))
        day = self.today.strftime("%d-%b-%y")
        rows = self.page(f"BDT 900 add money to bKash from card ****1234 on {day}\nBDT 200 spent on card ****1234 at KFC on {day}").context["rows"]
        self.assertEqual(next(x for x in rows if x.kind == "cash").wallet, w.pk)

    def test_not_someone_elses(self):
        from django.contrib.auth.models import User
        other = User.objects.create_user("other", password="x")
        theirs = Card.objects.create(user=other, name="Theirs", limit=1000, statement_day=1, due_day=20)
        self.post([many.Row(0, "spend", theirs, D(5), day=self.today, on=True)])
        self.assertFalse(CardEntry.objects.exists())
        self.assertEqual(self.client.get(self.save_url).status_code, 405)

    def test_the_text_is_not_kept_in_the_page_of_rows(self):
        day = self.today.strftime("%d-%b-%y")
        r = self.page(f"BDT 500 spent on card ****1234 at KFC on {day}. Avail limit BDT 98,765\nBDT 200 spent on card ****1234 at AGORA on {day}")
        self.assertNotContains(r, "98,765")


class DollarSmsTests(UsdBase):
    def setUp(self):
        super().setUp()
        CardEntry.objects.create(card=self.card, kind="spend", usd=D(50), usd_rate=D(120), amount=D(6000), date=date(2026, 11, 20), note="Hosting")
        CardEntry.objects.create(card=self.card, kind="pay", amount=D(6000), date=date(2026, 12, 10), wallet=self.wallet)

    def test_the_box_on_the_card_page_reads_both(self):
        url = reverse("card_usd_fix_sms", args=[self.card.pk])
        d = self.client.post(url, {"sms": "BDT 6,050.00 has been moved to USD 50.00 of card ****1234"}).json()
        self.assertEqual((d["ok"], d["usd"], d["taka"], d["warn"]), (True, "50.00", "6050.00", False))
        self.assertTrue(self.client.post(url, {"sms": "BDT 6,050.00 has been moved to USD 50.00 of card ****9999"}).json()["warn"])
        d = self.client.post(url, {"sms": "USD 100 = BDT 12,000 moved"}).json()              # more than is unpaid
        self.assertEqual((d["usd"], d["taka"]), ("50.00", "6000.00"))
        self.assertFalse(self.client.post(url, {"sms": "hello"}).json()["ok"])
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), url)

    def test_the_sms_page_offers_to_tick_it_off(self):
        r = self.client.post(reverse("card_sms"), {"sms": "Dear customer, BDT 6,000 has been transferred to USD 50.00 of your card ****1234"})
        self.assertContains(r, reverse("card_usd_fix", args=[self.card.pk]))
        self.assertEqual((r.context["move"].usd, r.context["move"].taka), (D("50"), D("6000")))
        self.client.post(reverse("card_usd_fix", args=[self.card.pk]), {"usd": "50.00", "taka": "6000"})
        self.assertEqual(CardEntry.objects.get(kind="pay").usd, D(50))
