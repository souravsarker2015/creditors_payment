"""The yearly card review (review.py, cards/review.html) and "which card for a big purchase?" — the dashboard's
"Which card to use today?" with a price, waiting for the bill day (services.wait_tip), and the purchase form."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override

from .. import alerts
from .. import review as rv
from .. import services as sv
from ..models import BillCovers, Card, CardEntry, ChargeType, EntryKind

PW = "Str0ng-pass-123"
TODAY = date(2026, 12, 14)


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)

    def card(self, name, **kw):
        kw = {"statement_day": 5, "due_day": 25, "limit": D("200000"), "opening_date": date(2026, 1, 1),
              "bill_covers": BillCovers.DAY_BEFORE, **kw}
        return Card.objects.create(user=self.me, name=name, **kw)

    def add(self, card, kind, amount, day, **kw):
        return CardEntry.objects.create(card=card, kind=kind, amount=D(amount), date=day, **kw)


class ReviewTests(Base):
    def setUp(self):
        super().setUp()
        self.ebl = self.card("EBL Visa", points_per=D("1"), points_value=D("0.25"), interest_rate=D("25"))
        self.add(self.ebl, EntryKind.SPEND, "50000", date(2026, 2, 10))
        self.add(self.ebl, EntryKind.PAY, "50000", date(2026, 3, 20), route="direct")
        self.add(self.ebl, EntryKind.CHARGE, "800", date(2026, 6, 5), charge_type=ChargeType.INTEREST)
        self.add(self.ebl, EntryKind.PAY, "800", date(2026, 7, 20), route="direct")
        self.add(self.ebl, EntryKind.CHARGE, "1000", date(2026, 7, 5), charge_type=ChargeType.ANNUAL)
        self.add(self.ebl, EntryKind.PAY, "1000", date(2026, 8, 20), route="direct")
        self.city = self.card("City Amex", annual_fee=D("2000"))
        self.old = self.card("Old card", opening_date=date(2025, 1, 1), is_active=False)
        self.add(self.old, EntryKind.SPEND, "1000", date(2025, 3, 10))
        self.add(self.old, EntryKind.PAY, "1000", date(2025, 4, 10), route="direct")

    def test_each_card_its_cost_points_and_verdict(self):
        r = rv.review(self.me, 2026, TODAY)
        self.assertEqual([c.card.name for c in r.cards], ["EBL Visa", "City Amex"])       # a card not around that year: out
        ebl, city = r.cards
        self.assertEqual((ebl.spent, ebl.buys, ebl.cost, ebl.interest), (D("50000"), 1, D("1800"), D("800")))
        self.assertEqual((ebl.points, ebl.back, ebl.net), (500, D("125.00"), D("-1675.00")))
        self.assertEqual((ebl.on_time, ebl.not_on_time, ebl.on_time_pct), (3, 0, 100))
        self.assertEqual(ebl.verdict, ("costs", "Cost you ৳1,675", "critical"))
        tips = " ".join(t for t, _l in ebl.tips)
        self.assertIn("৳800 went on interest", tips)
        self.assertIn("An annual fee of ৳1,000 was charged. Call the bank", tips)
        self.assertEqual(city.verdict[0], "idle")
        self.assertIn("it has an annual fee of ৳2,000", city.tips[0][0])
        self.assertEqual((r.worst, r.best, r.idle), (ebl, None, [city]))
        self.assertEqual((r.spent, r.cost, r.back, r.net), (D("50000"), D("1800"), D("125.00"), D("-1675.00")))

    def test_an_earlier_year(self):
        self.assertEqual(rv.years(self.me, TODAY), [2026, 2025])
        r = rv.review(self.me, 2025, TODAY)
        self.assertEqual([c.card.name for c in r.cards], ["Old card"])
        self.assertEqual(r.cards[0].verdict[0], "free")
        self.assertIsNone(r.cards[0].waiver)

    def test_a_card_that_pays_its_way_and_points_that_went(self):
        c = self.card("Prime", points_per=D("2"), points_value=D("0.5"), points_expire_months=12, opening_date=date(2025, 1, 1))
        self.add(c, EntryKind.SPEND, "10000", date(2025, 2, 10))           # 200 points, gone after 31 Jan 2026
        self.add(c, EntryKind.PAY, "10000", date(2025, 3, 1), route="direct")
        self.add(c, EntryKind.SPEND, "20000", date(2026, 2, 10))           # 400 points: ৳200 back
        self.add(c, EntryKind.CHARGE, "150", date(2026, 2, 12), charge_type=ChargeType.OTHER)
        self.add(c, EntryKind.PAY, "20150", date(2026, 3, 1), route="direct")
        cy = next(x for x in rv.review(self.me, 2026, TODAY).cards if x.card == c)
        self.assertEqual((cy.points, cy.back, cy.cost, cy.points_gone), (400, D("200.00"), D("150"), 200))
        self.assertEqual(cy.verdict, ("pays", "Gave back more than it cost", "good"))
        self.assertTrue(any("200 reward points went unused (about ৳100)" in t for t, _l in cy.tips))

    def test_bills_not_paid_on_time_are_never_called_good(self):
        c = self.card("Unpaid", points_per=D("5"), points_value=D("1"))
        self.add(c, EntryKind.SPEND, "10000", date(2026, 2, 10))            # never paid; ৳500 back in points, no cost recorded
        cy = next(x for x in rv.review(self.me, 2026, TODAY).cards if x.card == c)
        self.assertGreater(cy.not_on_time, 0)
        self.assertEqual(cy.verdict, ("late", "Bills not paid on time", "warn"))
        self.assertContains(self.client.get(reverse("card_review") + "?year=2026"), "interest may be coming on them")

    @mock.patch("apps.cards.views._today", lambda: TODAY)        # (2026 is "this year" here)
    def test_the_page(self):
        r = self.client.get(reverse("card_review") + "?year=2026")
        self.assertContains(r, "Card review 2026")
        self.assertContains(r, "Cost you the most")
        self.assertContains(r, 'href="?year=2025"')
        self.assertEqual(self.client.get(reverse("card_review") + "?year=1999").context["r"].year, TODAY.year)
        self.assertEqual(self.client.get(reverse("card_review") + "?year=x").context["r"].year, TODAY.year)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), reverse("card_review"))

    def test_nothing_yet(self):
        other = User.objects.create_user("o", "o@example.com", PW)
        self.client.force_login(other)
        self.assertContains(self.client.get(reverse("card_review")), "Nothing to review yet")

    def test_bangla(self):
        with override("bn"):
            self.client.cookies["django_language"] = "bn"
            r = self.client.get(reverse("card_review") + "?year=2026", HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "কার্ডের হিসাব-নিকাশ")

    def test_in_january_the_review_is_announced(self):
        keys = [a.key for a in alerts.build(self.me, date(2027, 1, 5))]
        self.assertIn("review:2026", keys)
        self.assertNotIn("review:2026", [a.key for a in alerts.build(self.me, date(2027, 1, 20))])
        other = User.objects.create_user("o", "o@example.com", PW)            # nothing recorded last year: nothing to announce
        self.assertNotIn("review:2026", [a.key for a in alerts.build(other, date(2027, 1, 5))])


class BigPurchaseTests(Base):
    def test_waiting_for_the_bill_day_gives_a_month_more(self):
        c = self.card("UCB", statement_day=10, due_day=1)
        self.assertEqual(sv.wait_tip(c, date(2026, 3, 7)), {"on": date(2026, 3, 10), "due": date(2026, 5, 1), "days": 3, "more": 30})
        self.assertIsNone(sv.wait_tip(c, date(2026, 3, 12)))               # just past it: already the longest time
        c.bill_covers = BillCovers.BILL_DAY
        self.assertEqual(sv.wait_tip(c, date(2026, 3, 7))["on"], date(2026, 3, 11))

    def test_the_dashboard_weighs_a_price(self):
        a = self.card("A", limit=D("50000"))
        b = self.card("B", limit=D("300000"), statement_day=20, due_day=10)
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Planning a big purchase?")
        rows = r.context["buy_js"]
        self.assertEqual({x["name"] for x in rows}, {"A", "B"})
        a_row = next(x for x in rows if x["name"] == "A")
        self.assertEqual((a_row["free"], a_row["late"]), (50000.0, False))
        self.assertTrue(set(a_row) >= {"id", "days", "due", "wait"})
        self.assertContains(r, "0% EMI")

    def test_the_purchase_form_knows_each_cards_days(self):
        a = self.card("A")
        r = self.client.get(reverse("card_entry_add", args=[a.pk, "spend"]))
        g = r.context["guide"]
        self.assertEqual(g["today"], timezone.localdate().isoformat())
        self.assertEqual(g["buy"][str(a.pk)]["name"], "A")
        self.assertContains(r, "More time to pay on")
        e = self.add(a, EntryKind.SPEND, "100", timezone.localdate())
        self.assertNotIn("buy", self.client.get(reverse("card_entry_edit", args=[e.pk])).context["guide"])   # not when editing

    def test_a_late_card_goes_last_and_says_why(self):
        late = self.card("Late", opening_date=date(2025, 1, 1))
        self.add(late, EntryKind.SPEND, "5000", date(2025, 6, 10))
        ok = self.card("Fine")
        u = sv.use_today(sv.states(self.me, timezone.localdate()), timezone.localdate())
        self.assertEqual([x.state.card.name for x in u][-1], "Late")
        self.assertTrue(u[-1].js()["late"])
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Its bill is late — pay that first")
        self.assertTrue(ok)
