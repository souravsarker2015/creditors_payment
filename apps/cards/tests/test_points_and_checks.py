"""Reward points per card (Card.points_*, PointsMove), a bill checked against the bank's statement (BillCheck), and the
"which card for this dollar purchase?" data on the purchase page."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from .. import services as sv
from ..models import BillCheck, Card, CardEntry, EntryKind, Merchant, PointsMove

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.start = self.today - timedelta(days=100)
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="City Amex", statement_day=5, due_day=25, limit=D("100000"),
                                        points_per=D("1"), points_value=D("0.25"), points_opening=500, opening_date=self.start)

    def add(self, kind, amount, day=None, **kw):
        return CardEntry.objects.create(card=self.card, kind=kind, amount=D(amount), date=day or self.today, **kw)

    def points(self):
        return sv.points_state(Card.objects.get(pk=self.card.pk), self.today)


class PointsTests(Base):
    def test_purchases_earn_rounded_down_each(self):
        self.add("spend", "1550")                     # 15
        self.add("spend", "99")                       # 0
        m = Merchant.objects.create(user=self.me, name="Rahim Store")
        self.add("merchant", "20000", merchant=m)     # 200 — QR payments count
        self.add("cash", "5000")                      # bKash: none
        self.add("refund", "300")                     # −3
        p = self.points()
        self.assertEqual((p.earned, p.balance), (212, 712))
        self.assertEqual(p.worth, D("178.00"))

    def test_qr_payments_can_be_left_out(self):
        Card.objects.filter(pk=self.card.pk).update(points_on_qr=False)
        m = Merchant.objects.create(user=self.me, name="Rahim Store")
        self.add("merchant", "20000", merchant=m)
        self.assertEqual(self.points().earned, 0)

    def test_dollar_purchases_earn_on_their_taka(self):
        Card.objects.filter(pk=self.card.pk).update(usd_rate=D("120"))
        self.add("spend", "3600", usd=D("30"), usd_rate=D("120"))
        self.assertEqual(self.points().earned, 36)

    def test_use_points_as_a_bill_credit(self):
        self.add("spend", "10000")                    # 100 → 600 on the card
        url = reverse("card_points", args=[self.card.pk, "use"])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {"points": "400", "how": "bill", "value": "100", "date": self.today.isoformat()})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.points().balance, 200)
        credit = CardEntry.objects.get(kind=EntryKind.REFUND)
        self.assertEqual(credit.amount, D("100"))
        self.assertIn("400 points", credit.note)
        self.assertEqual(self.points().earned, 100)   # the credit is paid with points: it takes no points back
        self.assertEqual(PointsMove.objects.get().credit, credit)

    def test_use_for_a_voucher_records_no_refund(self):
        self.client.post(reverse("card_points", args=[self.card.pk, "use"]), {"points": "200", "how": "other", "value": "50",
                                                                            "date": self.today.isoformat()})
        self.assertFalse(CardEntry.objects.exists())
        self.assertEqual(self.points().balance, 300)

    def test_cant_use_more_than_there_are(self):
        r = self.client.post(reverse("card_points", args=[self.card.pk, "use"]), {"points": "900", "how": "other", "date": self.today.isoformat()})
        self.assertIn("Only 500 points", str(r.context["form"].errors["points"]))

    def test_bonus_and_match_the_bank(self):
        self.client.post(reverse("card_points", args=[self.card.pk, "bonus"]), {"points": "1000", "date": self.today.isoformat()})
        self.assertEqual(self.points().balance, 1500)
        self.client.post(reverse("card_points", args=[self.card.pk, "fix"]), {"bank": "1420", "date": self.today.isoformat()})
        self.assertEqual(self.points().balance, 1420)
        self.assertEqual(PointsMove.objects.get(kind="fix").points, -80)
        r = self.client.post(reverse("card_points", args=[self.card.pk, "fix"]), {"bank": "1420", "date": self.today.isoformat()})
        self.assertIn("nothing to correct", str(r.context["form"].errors["bank"]))

    def test_delete_a_points_record(self):
        m = PointsMove.objects.create(card=self.card, kind="bonus", points=100, date=self.today)
        self.client.post(reverse("card_points_delete", args=[m.pk]))
        self.assertFalse(PointsMove.objects.exists())

    def test_deleting_a_bill_credit_record_takes_its_credit_off_too(self):
        self.add("spend", "10000")
        self.client.post(reverse("card_points", args=[self.card.pk, "use"]),
                         {"points": "400", "how": "bill", "value": "100", "date": self.today.isoformat()})
        m = PointsMove.objects.get()
        r = self.client.post(reverse("card_points_delete", args=[m.pk]), follow=True)
        self.assertContains(r, "bill credit is taken off the card too")
        self.assertFalse(PointsMove.objects.exists())
        self.assertFalse(CardEntry.objects.filter(kind=EntryKind.REFUND).exists())
        self.assertEqual(self.points().balance, 600)              # the points are back, and none taken by a stray refund

    def test_deleting_the_credit_from_the_records_gives_the_points_back(self):
        self.add("spend", "10000")
        self.client.post(reverse("card_points", args=[self.card.pk, "use"]),
                         {"points": "400", "how": "bill", "value": "100", "date": self.today.isoformat()})
        r = self.client.post(reverse("card_entry_delete", args=[CardEntry.objects.get(kind=EntryKind.REFUND).pk]), follow=True)
        self.assertContains(r, "The 400 reward points it used are back.")
        self.assertFalse(PointsMove.objects.exists())
        self.assertEqual(self.points().balance, 600)

    def test_the_purchase_page_follows_the_amount_for_its_points_line(self):
        for kind in ("spend", "refund"):
            r = self.client.get(reverse("card_entry_add", args=[self.card.pk, kind]))
            self.assertContains(r, 'x-model="amount"')          # without it the line never sees what's typed
            self.assertEqual(r.context["guide"]["points"][str(self.card.pk)], {"per": 1.0, "qr": True})
        with override("bn"):
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "প্রায় %(n)s রিওয়ার্ড পয়েন্ট পাবেন")

    def test_pages_show_points(self):
        self.add("spend", "2000")
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertContains(r, "Reward points")
        self.assertContains(r, "520")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertEqual([p.balance for p in r.context["points"]], [520])
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]))
        self.assertEqual(r.context["guide"]["points"][str(self.card.pk)], {"per": 1.0, "qr": True})

    def test_a_card_without_points_has_no_panel(self):
        Card.objects.filter(pk=self.card.pk).update(points_per=None)
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        self.assertIsNone(r.context["points"])
        self.assertEqual(self.client.get(reverse("card_points", args=[self.card.pk, "use"])).status_code, 302)


class BillCheckTests(Base):
    def setUp(self):
        super().setUp()
        self.add("spend", "10000", day=self.start + timedelta(days=5))
        st = sv.card_state(self.card, self.today)
        self.bill = st.bills[-1]
        self.url = reverse("card_bill_check", args=[self.card.pk, self.bill.date.isoformat()])

    def test_a_matching_statement(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        r = self.client.post(self.url, {"total": str(self.bill.closing), "min_due": str(self.bill.min_due), "due": self.bill.due.isoformat()})
        self.assertRedirects(r, self.url + "?done=1", fetch_redirect_response=False)
        r = self.client.get(self.url + "?done=1")
        self.assertTrue(r.context["ok"])
        self.assertContains(r, "Matches the bank")
        r = self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=bills")
        self.assertContains(r, "matches the bank")

    def test_the_bank_shows_more(self):
        self.client.post(self.url, {"total": str(self.bill.closing + 350)})
        r = self.client.get(self.url + "?done=1")
        self.assertFalse(r.context["ok"])
        self.assertEqual(r.context["total"].diff, D("350"))
        self.assertContains(r, "Record a bank charge of")
        _f, end = sv.covers(self.card, self.bill.date)
        self.assertContains(r, f"amount=350.00&amp;date={end.isoformat()}")

    def test_the_bank_shows_less(self):
        self.client.post(self.url, {"total": str(self.bill.closing - 200)})
        r = self.client.get(self.url + "?done=1")
        self.assertEqual(r.context["less"], D("200"))
        self.assertContains(r, "Record a refund / cashback")

    def test_just_match_the_bank(self):
        self.client.post(self.url, {"total": str(self.bill.closing + 350)})
        owed = sv.card_state(self.card, self.today).owed
        self.client.post(reverse("card_bill_check_fix", args=[self.card.pk, self.bill.date.isoformat()]))
        st = sv.card_state(Card.objects.get(pk=self.card.pk), self.today)
        self.assertEqual(st.bills[-1].closing, self.bill.closing + 350)
        self.assertEqual(st.owed, owed + 350)
        r = self.client.get(self.url + "?done=1")
        self.assertTrue(r.context["ok"])

    def test_minimum_and_due_date_differ(self):
        self.client.post(self.url, {"total": str(self.bill.closing), "min_due": "1000", "due": (self.bill.due + timedelta(days=2)).isoformat()})
        r = self.client.get(self.url + "?done=1")
        rows = {x.key: x for x in r.context["rows"]}
        self.assertFalse(rows["min_due"].ok)
        self.assertEqual(rows["due"].diff, 2)
        self.assertEqual(r.context["min_rate"], D("10.00"))

    def test_rounding_is_not_a_difference(self):
        self.client.post(self.url, {"total": str(self.bill.closing + D("0.40"))})
        self.assertTrue(self.client.get(self.url + "?done=1").context["ok"])

    def test_a_bill_not_made_yet(self):
        r = self.client.get(reverse("card_bill_check", args=[self.card.pk, (self.today + timedelta(days=40)).isoformat()]))
        self.assertEqual(r.status_code, 302)

    def test_the_newest_bill_is_suggested_for_checking(self):
        r = self.client.get(reverse("card_detail", args=[self.card.pk]))
        latest = sv.card_state(self.card, self.today).bills[-1]
        if (self.today - latest.date).days <= 20 and latest.closing:
            self.assertEqual(r.context["to_check"].date, latest.date)
            BillCheck.objects.create(card=self.card, bill_date=latest.date, total=latest.closing)
            self.assertIsNone(self.client.get(reverse("card_detail", args=[self.card.pk])).context["to_check"])

    def test_a_charge_dated_from_the_check(self):
        _f, end = sv.covers(self.card, self.bill.date)
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "charge"]) + f"?amount=350&date={end.isoformat()}")
        self.assertEqual(r.context["form"].initial["date"], end)

    def test_bangla(self):
        with override("bn"):
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(self.url, HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "স্টেটমেন্টের PDF বেছে নিন")


class DollarPickTests(Base):
    def test_cards_with_dollar_parts_carry_name_fee_and_days(self):
        Card.objects.filter(pk=self.card.pk).update(usd_rate=D("120"), usd_limit=D("500"), usd_fee_rate=D("2"))
        other = Card.objects.create(user=self.me, name="EBL Visa", statement_day=20, due_day=10, limit=D("200000"), usd_rate=D("121"),
                                    usd_limit=D("300"), opening_date=self.start)
        r = self.client.get(reverse("card_entry_add", args=[self.card.pk, "spend"]) + "?currency=usd")
        u = r.context["guide"]["usd"]
        self.assertEqual((u[str(other.pk)]["name"], u[str(other.pk)]["fee"], u[str(other.pk)]["active"]), ("EBL Visa", 0.0, True))
        expect = (sv.due_for(other, sv.bill_for(other, self.today)) - self.today).days
        self.assertEqual(u[str(other.pk)]["days"], expect)
        self.assertContains(r, "A better card for this?")
