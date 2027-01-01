"""A bank's offer message read into the offer form (offer_sms.py), and never mistaken for money that moved (sms.is_offer)."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.test import SimpleTestCase
from django.urls import reverse

from .. import offer_sms as osm
from .. import offers as of
from .. import sms as sm
from ..models import Card, CardBank, CardOffer
from .test_charges import Base as Cards

T = date(2026, 12, 25)

# message → kind, rate, fixed, most, least, last day, shop, a word of the note
SAID = (
    ("Enjoy 15% cashback up to BDT 250 at Shwapno with EBL credit cards. Min. spend BDT 2,000. Valid till 31 Dec 2026. T&C apply.", "back", 15, None, 250, 2000, (2026, 12, 31), "Shwapno", ""),
    ("Get flat BDT 100 discount on foodpanda orders of BDT 500 or more with BRAC Bank credit cards. Use code BRAC100. Offer valid till 31 December.", "off", None, 100, None, 500, (2026, 12, 31), "foodpanda", "code BRAC100"),
    ("Dear Cardholder, Buy 1 Get 1 buffet dinner at Sheraton Dhaka with your City Bank Amex Platinum Card. Offer ends 15-Jan-27. Call 16234.", "bogo", None, None, None, None, (2027, 1, 15), "Sheraton Dhaka", ""),
    ("0% EMI up to 12 months at Star Tech with MTB cards till 30/01/2027. Minimum purchase Tk 10,000", "emi", None, None, None, 10000, (2027, 1, 30), "Star Tech", "up to 12 months"),
    ("10% Cashback or BDT 500 (whichever is lower) per transaction at Daraz. Period: 10-31 December 2026", "back", 10, None, 500, None, (2026, 12, 31), "Daraz", ""),
    ("স্বপ্ন-তে ইবিএল কার্ডে ১০% ক্যাশব্যাক, সর্বোচ্চ ৫০০ টাকা। ন্যূনতম ২,০০০ টাকা কেনাকাটায়। মেয়াদ ৩১ ডিসেম্বর ২০২৬ পর্যন্ত।", "back", 10, None, 500, 2000, (2026, 12, 31), "স্বপ্ন", ""),
    ("15% Cashback at Shwapno, Agora & Meena Bazar. Max BDT 250 per day and BDT 1,000 per month. 1-31 Jan 2027. Trust Bank", "back", 15, None, 250, None, (2027, 1, 31), "Shwapno, Agora & Meena Bazar", "৳1,000 a month"),
    ("UCB Credit Card: Enjoy 25% cashback (max. BDT 1500) at any restaurant every Thu-Sat till 20 Jan'27. Cashback will be credited by 28 Feb 2027.", "back", 25, None, 1500, None, (2027, 1, 20), "any restaurant", "Thursday–Saturday"),
    ("Weekend offer! 12% off at KFC, PIZZA HUT with EBL Mastercard. Max discount Tk 300, twice per card per month. Valid: 1 Dec 2026 to 28 Feb 2027.", "off", 12, None, 300, None, (2027, 2, 28), "KFC, Pizza Hut", "2 times a month"),
    ("Get Tk.500 cashback on spending Tk 5000 at Bata from 20 to 31 Dec with your EBL Visa card.", "back", None, 500, None, 5000, (2026, 12, 31), "Bata", ""),
    ("ENJOY 15% DISCOUNT AT APEX WITH UCB CARDS. OFFER VALID TILL 05-01-2027. MIN PURCHASE BDT 3,000/-. MAX DISCOUNT BDT 750/-.", "off", 15, None, 750, 3000, (2027, 1, 5), "Apex", ""),
    ("Pay with your card at Unimart and save Tk 300 on bills above Tk 3,000 throughout January.", "off", None, 300, None, 3000, (2027, 1, 31), "Unimart", ""),
    ("Save up to 20% at 30+ dining outlets with your SCB Visa Card this month.", "off", 20, None, None, None, (2026, 12, 31), "30+ dining outlets", "up to"),
    ("Shwapno: 5% cashback on EBL cards. T&C", "back", 5, None, None, None, None, "Shwapno", ""),
)
HAPPENED = (
    "You have received cashback of BDT 500 for purchase at Shwapno", "BDT 2,500 spent on card ****1234 at SHWAPNO. Enjoy 0% EMI, call 16230",
    "Dear customer, 10% cashback of BDT 300 has been credited to your card ending 1234", "Refund of BDT 1,200 from Daraz has been posted",
    "BDT 500 debited. Avail limit BDT 5000. Get 10% off at KFC", "Bill BDT 5000 due 5 Jan. Pay now and enjoy 0% interest", "123456 is your OTP. Enjoy 10% off at KFC",
)


class Reading(SimpleTestCase):
    def test_every_way_of_saying_it(self):
        num = lambda v: None if v is None else D(v)
        for text, kind, rate, fixed, most, least, until, shop, note in SAID:
            x = osm.read(text, T)
            self.assertEqual((x.kind, x.rate, x.fixed, x.most, x.least, x.until, x.shop),
                             (kind, num(rate), num(fixed), num(most), num(least), until and date(*until), shop), text)
            self.assertIn(note, x.note, text)
            self.assertTrue(sm.is_offer(text), text)
            self.assertEqual(sm.read_new(text, T).nothing, "offer", text)

    def test_what_happened_is_not_an_offer(self):
        for text in HAPPENED:
            self.assertFalse(sm.is_offer(text), text)

    def test_a_day_with_no_year(self):
        for said, day in (("till 20 Dec", date(2026, 12, 20)), ("till 5 Jan", date(2027, 1, 5)), ("till 25 Dec", T), ("till Feb 3", date(2027, 2, 3)), ("till 31 Feb", None)):
            self.assertEqual(osm.read(f"10% off at KFC {said}", T).until, day, said)
        self.assertEqual(osm.read("10% off at KFC till 20 Dec", date(2027, 1, 3)).until, date(2026, 12, 20))      # an old message: it's over
        self.assertTrue(osm.read("10% off at KFC till 20 Dec", date(2027, 1, 3)).over)

    def test_nothing_in_it(self):
        for text in ("", "hello", "????", "১" * 3000, "%%% at at at", "BDT BDT 0 off"):
            x = osm.read(text, T)
            self.assertFalse(x.rate or x.fixed or x.until, text)
            self.assertTrue(x.missing)


class ThePage(Cards):
    def setUp(self):
        super().setUp()
        self.add = reverse("card_offer_add")
        self.text = "Enjoy 15% cashback up to BDT 250 at Shwapno with EBL credit cards. Min. spend BDT 2,000."

    def read(self, text, **kw):
        return self.client.post(self.add, {"action": "read", "sms": text}, **kw)

    def test_filled_in_then_saved(self):
        r = self.read(self.text)
        self.assertContains(r, "Filled in from the message")
        self.assertContains(r, "say: the last day.")
        first = r.context["form"].initial
        self.assertEqual((first["who"], first["rate"], first["most"], first["shop"]), (f"c-{self.card.pk}", 15, 250, "Shwapno"))
        self.assertFalse(CardOffer.objects.exists())                       # nothing before Save
        self.client.post(self.add, {k: v for k, v in first.items()})
        o = CardOffer.objects.get()
        self.assertEqual((o.card, o.rate, o.most, o.least, o.note), (self.card, D(15), D(250), D(2000), ""))

    def test_whose_card(self):
        cards = lambda: list(Card.objects.filter(user=self.me).select_related("bank", "network").order_by("name"))
        who = lambda t: osm.read(t, T, cards())
        CardBank.objects.filter(pk=self.ebl.pk).update(name="Eastern Bank Ltd.")
        self.assertEqual(who("10% off at KFC with EBL cards").who, f"c-{self.card.pk}")                      # named another way
        self.assertEqual(who("10% off at KFC with ইবিএল কার্ড").who, f"c-{self.card.pk}")
        two = Card.objects.create(user=self.me, name="EBL Signature", bank=self.ebl, limit=D("1000"), statement_day=1, due_day=20, last4="7788")
        self.assertEqual(who("10% off at KFC with EBL cards").who, f"b-{self.ebl.pk}")
        self.assertEqual(who("10% off at KFC with EBL Signature cards").who, f"c-{two.pk}")
        self.assertEqual(who("10% off at KFC with your card ending 7788").who, f"c-{two.pk}")
        x = who("10% off at KFC with Dhaka Bank cards")
        self.assertEqual((x.who, x.bank), ("", "Dhaka Bank"))
        self.assertContains(self.read("10% off at KFC with Dhaka Bank cards"), "from Dhaka Bank, and none of your cards")

    def test_a_fixed_amount(self):
        data = {"who": f"c-{self.card.pk}", "shop": "foodpanda", "kind": "off", "fixed": "100", "least": "500"}
        self.assertContains(self.client.post(self.add, {**data, "rate": "10"}), "One of the two")
        self.assertContains(self.client.post(self.add, {**data, "fixed": ""}), "or a fixed amount below")
        self.assertContains(self.client.post(self.add, {**data, "most": "50"}, follow=True), "৳100 off")
        x = of.live(self.me, self.today)[0]
        self.assertEqual((x.offer.most, x.js()["fixed"], [x.gain(D(a)) for a in (399, 400, 9000)]), (None, 100.0, [D(0), D(100), D(100)]))      # charged: ৳500 less the ৳100

    def test_from_the_sms_reader_and_the_phone(self):
        r = self.client.post(reverse("card_sms"), {"sms": self.text})
        self.assertContains(r, "Filled in from the message")
        many = f"{self.text}\n\nBDT 2,500.00 spent on your card ****1234 at SHWAPNO on 24-DEC-26."
        r = self.client.post(reverse("card_sms"), {"sms": many})
        self.assertEqual(([s.why for s in r.context["skips"]], len(r.context["rows"])), (["offer"], 1))
        self.assertContains(r, "Save the offer")
        from apps.core.share import card_sms
        self.assertEqual(card_sms(self.me, self.text), self.text)
        self.assertEqual(card_sms(self.me, "KFC: 20% off today only! Show this message."), "")               # a shop's own advert

    def test_bad_input_and_over(self):
        self.assertContains(self.read(""), "Nothing could be read from it")
        with mock.patch("django.utils.timezone.localdate", return_value=T):
            self.assertContains(self.read("10% off at KFC. Offer ended 15 Dec 2026."), "This offer ended on 15 Dec 2026")
        r = self.read(self.text + "\n\n10% off at KFC with EBL cards till 31 Dec.\n\nBuy 1 get 1 at Radisson with EBL cards.")
        self.assertContains(r, "You pasted 2 more offers")
        self.assertContains(self.read("<script>alert(1)</script> 10% off at <b>KFC</b>"), "&lt;script&gt;")
