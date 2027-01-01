"""A bank SMS turned into a record (cards/from_sms.py, sms.read_new), the bank's complaint email, a day's payment and purchase
together, the cards' colours, and what the dashboard shows first."""
from datetime import date, timedelta
from decimal import Decimal as D
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import User
from django.test import SimpleTestCase
from django.urls import reverse

from apps.wallets.models import Wallet

from .. import from_sms as fs
from .. import services as sv
from .. import sms
from .. import watch as wt
from ..models import AddonCard, Card, CardBank, CardEntry, Merchant
from ..summary import month_summary
from .test_care import Base

TODAY = date(2026, 12, 24)
DAY24 = date(2026, 12, 24)


class ReadNewTests(SimpleTestCase):
    def check(self, text, kind, amount=None, **more):
        x = sms.read_new(text, TODAY)
        self.assertEqual((x.kind, x.amount, x.nothing), (kind, D(amount) if amount else None, ""), text)
        for k, v in more.items():
            self.assertEqual(getattr(x, k), v, text)

    def test_the_ways_banks_write_it(self):
        self.check("BDT 2,500.00 spent on your card ****1234 at SHWAPNO DHANMONDI on 24-DEC-26. Avail limit BDT 85,000.",
                   "spend", "2500", shop="Shwapno Dhanmondi", day=DAY24, last4=["1234"])
        self.check("Payment of BDT 15,000 received for your credit card 4***1234 on 24-DEC-26. Outstanding BDT 3,000", "pay", "15000", day=DAY24)
        self.check("Refund of BDT 990.00 from DARAZ credited to card ****1234 on 23/12/2026", "refund", "990", shop="Daraz")
        self.check("Late payment fee BDT 575 charged on your card ****1234", "charge", "575", charge="late")
        self.check("Tk 5,000 ATM cash withdrawal from card ending 1234", "cash", "5000")
        self.check("আপনার কার্ড ****১২৩৪ থেকে ৳১,২০০ খরচ হয়েছে", "spend", "1200", last4=["1234"])

    def test_dollars(self):
        x = sms.read_new("USD 12.50 used on your card ****1234 at NETFLIX.COM on 23-DEC-26", TODAY)
        self.assertEqual((x.kind, x.amounts, x.usd), ("spend", [], [D("12.50")]))

    def test_nothing_to_write_down(self):
        for text, why in (("Your OTP is 123456 for BDT 500 purchase", "otp"),
                          ("Transaction of BDT 900 declined on card ****1234: insufficient limit", "failed"),
                          ("Card ****1234 statement: total due BDT 20,000, minimum due BDT 1,000, due date 10-JAN-27", "bill")):
            self.assertEqual(sms.read_new(text, TODAY).nothing, why, text)
        self.check("Tk 700 purchase at KFC on card ****1234. Never share your OTP.", "spend", "700", shop="KFC")


class SmsPageTests(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse("card_sms")

    def paste(self, text, **kw):
        return self.client.post(self.url, {"sms": text}, **kw)

    def text(self, amount="2,500", digits="1111", shop="SHWAPNO", day=None):
        return f"BDT {amount} spent on your card ****{digits} at {shop} on {(day or self.today):%d-%b-%y}. Avail limit BDT 85,000."

    def query(self, r):
        self.assertEqual(r.status_code, 302)
        u = urlsplit(r.url)
        return u.path, {k: v[0] for k, v in parse_qs(u.query).items()}

    def test_all_known_opens_the_filled_in_form_and_saves_nothing(self):
        path, q = self.query(self.paste(self.text()))
        self.assertEqual(path, reverse("card_entry_add", args=[self.card.pk, "spend"]))
        self.assertEqual(q, {"sms": "1", "amount": "2500", "date": self.today.isoformat(), "note": "Shwapno"})
        self.assertFalse(CardEntry.objects.exists())
        page = self.client.get(self.paste(self.text()).url)
        self.assertContains(page, "Filled in from the message")
        self.assertContains(page, 'value="2500"')
        self.assertContains(page, "Shwapno")

    def test_the_form_still_keeps_the_limit(self):
        path, q = self.query(self.paste(self.text("2,50,000")))
        self.client.post(path, {"card": self.card.pk, "amount": q["amount"], "date": q["date"]})
        self.assertFalse(CardEntry.objects.exists())

    def test_an_unknown_number_is_asked_and_can_be_remembered(self):
        other = self.make("New card", last4="")
        page = self.paste(self.text(digits="9753"))
        self.assertContains(page, "a card ending in 9753")
        self.assertContains(page, "Remember 9753")
        path, q = self.query(self.client.post(self.url, {"action": "go", "card": other.pk, "kind": "spend", "amount": "2500", "digits": "9753", "remember": "1", "date": self.today.isoformat(), "shop": "Shwapno"}))
        self.assertEqual((path, q["amount"]), (reverse("card_entry_add", args=[other.pk, "spend"]), "2500"))
        other.refresh_from_db()
        self.assertEqual(other.last4, "9753")
        self.assertNotContains(self.paste(self.text(digits="8888")), "Remember 8888")      # every card has its number now

    def test_a_number_already_there_is_never_replaced(self):
        self.client.post(self.url, {"action": "go", "card": self.card.pk, "kind": "spend", "amount": "10", "digits": "9753", "remember": "1"})
        self.card.refresh_from_db()
        self.assertEqual(self.card.last4, "1111")

    def test_already_written_down(self):
        self.entry(amount="2500", days=1, note="Shwapno")
        self.assertContains(self.paste(self.text()), "Already written down?")
        self.assertEqual(self.paste(self.text("2,600")).status_code, 302)

    def test_nothing_to_record(self):
        self.assertContains(self.paste("Your OTP is 123456 for BDT 500"), "one-time code")
        self.assertContains(self.paste("Purchase of BDT 900 declined on card ****1111"), "The bank refused it")
        self.assertContains(self.paste("Statement for card ****1111: total due BDT 900, due date 10-JAN-27"), "your monthly bill")
        self.assertContains(self.paste("hello"), "No amount found in it")

    def test_an_add_on_card_belongs_to_its_holder(self):
        a = AddonCard.objects.create(card=self.card, name="Ma", last4="7777")
        path, q = self.query(self.paste(self.text(digits="7777")))
        self.assertEqual((path, q["holder"]), (reverse("card_entry_add", args=[self.card.pk, "spend"]), str(a.pk)))

    def test_a_merchant_known_by_name_or_by_an_earlier_note(self):
        karim = Merchant.objects.create(user=self.me, name="Karim Electronics")
        path, q = self.query(self.paste(self.text(shop="KARIM ELECTRONICS")))
        self.assertEqual((path, q["merchant"]), (reverse("card_entry_add", args=[self.card.pk, "merchant"]), str(karim.pk)))
        self.entry("merchant", "900", 30, merchant=karim, note="KE TRADERS")
        _path, q = self.query(self.paste(self.text(shop="KE TRADERS")))
        self.assertEqual(q["merchant"], str(karim.pk))
        self.assertIsNone(fs.merchant_for(User.objects.create_user("other"), "Karim Electronics"))

    def test_dollars_without_a_dollar_part_leave_the_taka_to_type(self):
        text = f"USD 12.50 used on your card ****1111 at NETFLIX.COM on {self.today:%d-%b-%y}"
        _path, q = self.query(self.paste(text))
        self.assertNotIn("amount", q)
        self.assertIn("$12.5", q["note"])

    def test_the_bank_named_in_it(self):
        self.card.bank = CardBank.objects.create(user=self.me, name="City Bank")
        self.card.last4 = ""
        self.card.save()
        self.make("EBL", last4="2222")
        f = fs.find(self.me, "City Bank: BDT 500 spent at KFC", self.today)
        self.assertEqual((f.card, f.by, f.sure), (self.card, "bank", False))

    def test_someone_elses_card_and_bad_answers(self):
        theirs = Card.objects.create(user=User.objects.create_user("other"), name="X", last4="4321", limit=D("1000"), statement_day=1, due_day=20, opening_date=date(2026, 1, 1))
        self.assertIsNone(next((c for c in fs.find(self.me, self.text(digits="4321"), self.today).cards if c == theirs), None))
        for bad in ({"card": theirs.pk, "kind": "spend", "amount": "10"}, {"card": self.card.pk, "kind": "nope", "amount": "10"},
                    {"card": self.card.pk, "kind": "spend", "amount": "NaN"}, {"card": "x", "kind": "spend", "amount": "10"}, {}):
            r = self.client.post(self.url, {"action": "go", **bad})
            self.assertRedirects(r, self.url)

    def test_no_card_yet_and_signed_out(self):
        Card.objects.all().delete()
        self.assertRedirects(self.client.get(self.url), reverse("card_create"))
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)

    def test_shared_from_the_phone(self):
        self.me.is_superuser = True                 # Productivity has to be on for the share page
        self.me.save()
        page = self.client.get(reverse("work:share"), {"text": self.text()})
        self.assertContains(page, "Record it on the card")
        self.assertNotContains(self.client.get(reverse("work:share"), {"text": "Milk Tk 90"}), "Record it on the card")


class BankEmailTests(Base):
    def setUp(self):
        super().setUp()
        self.bank = CardBank.objects.create(user=self.me, name="City Bank")
        self.card.bank = self.bank
        self.card.save()
        self.e = self.entry(note="Unknown shop")

    def save(self, email):
        r = self.client.post(reverse("card_lists"), {"list": "bank", "action": "rename", "pk": self.bank.pk, "name": "City Bank", "email": email}, follow=True)
        self.bank.refresh_from_db()
        return r

    def test_saved_once_the_letter_opens_addressed(self):
        url = reverse("card_letter", args=[self.e.pk])
        self.assertContains(self.client.get(url), "complaint email once")
        self.save("help@bank.example")
        self.assertEqual(self.bank.email, "help@bank.example")
        page = self.client.get(url)
        self.assertContains(page, "mailto:help@bank.example?subject=")
        self.assertNotContains(page, "complaint email once")

    def test_a_wrong_address_isnt_kept(self):
        self.save("help@bank.example")
        self.save("not an email")
        self.assertEqual(self.bank.email, "help@bank.example")
        self.save("")
        self.assertEqual(self.bank.email, "")


class SameDayTests(Base):
    """Paid and spent again on one day: only the day's end counts, whichever was typed first."""

    def setUp(self):
        super().setUp()
        self.entry("spend", "200000", 20)
        self.wallet = Wallet.objects.create(user=self.me, name="Bank", kind="bank", opening_date=date(2026, 1, 1), opening_balance=D("500000"))

    def add(self, kind, amount, ago, **kw):
        return self.client.post(reverse("card_entry_add", args=[self.card.pk, kind]), {"card": self.card.pk, "amount": amount, "date": (self.today - timedelta(days=ago)).isoformat(), **kw})

    def test_a_purchase_the_same_day_as_the_payment(self):
        self.entry("pay", "50000", 5, wallet=self.wallet, route="direct")
        self.add("spend", "50000", 5)
        self.assertEqual(sv.card_state(self.card, self.today).owed, D("200000"))

    def test_never_the_day_before_it_nor_a_taka_more(self):
        self.entry("pay", "50000", 5, wallet=self.wallet, route="direct")
        self.add("spend", "50000", 6)
        self.add("spend", "50001", 5)
        self.assertEqual(sv.card_state(self.card, self.today).owed, D("150000"))


class ColourTests(Base):
    def test_each_card_gets_its_own_and_the_first_keeps_its(self):
        others = [self.make("B"), self.make("C")]
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Give each its own colour")
        first = self.card.color
        self.client.post(reverse("card_colours"))
        colours = list(Card.objects.order_by("pk").values_list("color", flat=True))
        self.assertEqual((colours[0], len(set(colours))), (first, 1 + len(others)))
        self.assertNotContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Give each its own colour")
        self.client.post(reverse("card_colours"))
        self.assertEqual(list(Card.objects.order_by("pk").values_list("color", flat=True)), colours)

    def test_only_mine_and_only_by_post(self):
        self.assertEqual(self.client.get(reverse("card_colours")).status_code, 405)
        other = User.objects.create_user("other")
        theirs = [Card.objects.create(user=other, name=n, limit=D("1"), statement_day=1, due_day=20, opening_date=date(2026, 1, 1)) for n in "ab"]
        self.client.post(reverse("card_colours"))
        self.assertEqual(len({Card.objects.get(pk=t.pk).color for t in theirs}), 1)

    def test_a_new_card_starts_with_a_colour_no_other_has(self):
        form = self.client.get(reverse("card_create")).context["form"]
        self.assertNotEqual(form["color"].value(), self.card.color)


class NotSpendingTests(Base):
    def test_cash_through_a_merchant_isnt_spending(self):
        karim = Merchant.objects.create(user=self.me, name="Karim")
        self.entry("merchant", "100000", 0, merchant=karim)
        self.entry("spend", "3000", 0)
        self.assertEqual(sum(wt.cat_sums(CardEntry.objects.all()).values()), 3000)
        s = month_summary(self.me, self.today.replace(day=1), self.today)
        self.assertEqual((s.total, s.taken), (3000, 100000))
        self.assertContains(self.client.get(reverse("card_summary") + f"?month={self.today:%Y-%m}"), "Taken as cash")      # (the first days of a month open on the last one)

    def test_a_family_members_is(self):
        a = AddonCard.objects.create(card=self.card, name="Ma")
        self.entry("merchant", "700", 0, merchant=Merchant.objects.create(user=self.me, name="K"), holder=a)
        self.assertEqual(sum(wt.cat_sums(CardEntry.objects.all()).values()), 700)


class DashboardTests(Base):
    def test_what_to_do_comes_first(self):
        self.entry("spend", "3000", 40)
        page = self.client.get(reverse("card_dashboard"), {"part": "all"})
        html = page.content.decode()
        order = [html.index(x) for x in ('class="quick-actions', "From an SMS", 'class="card nb"', 'id="recent"')]
        self.assertEqual(order, sorted(order))

    def test_the_card_form_can_open_every_part_on_a_computer(self):
        """The dashboard's folds once hid the headings of the card form's (same class name)."""
        from pathlib import Path

        from django.conf import settings

        css = (Path(settings.BASE_DIR) / "static/css/app.css").read_text()
        self.assertNotRegex(css, r"\.cc-fold > summary\s*\{[^}]*display:\s*none")
        self.assertContains(self.client.get(reverse("card_create")), "cc-fold")

    def test_a_new_payment_starts_on_the_bill_due_first(self):
        late = self.make("Due sooner", statement_day=1, due_day=16)
        self.entry("spend", "3000", 45)
        self.entry("spend", "3000", 45, card=late)
        due = min((s for s in sv.states(self.me, self.today) if s.to_pay), key=lambda s: s.to_pay.due)
        form = self.client.get(reverse("card_entry_new", args=["pay"])).context["form"]
        self.assertEqual(str(form["card"].value()), str(due.card.pk))
