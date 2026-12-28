"""Card dates (services.coming_dates, the Card dates page, the dashboard strip) and the record of bills paid in full on
time (services.pay_record)."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .. import services as sv
from ..models import Card, CardEntry, Merchant

PW = "Str0ng-pass-123"
TODAY = date(2026, 3, 6)


def spend(card, amount, on):
    return CardEntry.objects.create(card=card, kind="spend", amount=D(amount), date=on)


def pay(card, amount, on):
    return CardEntry.objects.create(card=card, kind="pay", route="direct", amount=D(amount), date=on)


class Base(TestCase):
    """UCB: bill on the 5th, pay by the 25th — ৳10,000 on the bill of 5 Mar. EBL: bill on the 20th, pay by the 10th —
    ৳4,000 on it so far. City: bill on the 12th, pay by the 2nd — nothing on it."""

    COVERS = "day"           # these count the bill day too; DayBeforeTests: the usual way

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        kw = {"opening_date": date(2025, 1, 1), "bill_covers": self.COVERS}
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25, color="green", **kw)
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10, **kw)
        self.city = Card.objects.create(user=self.me, name="City", limit=D("100000"), statement_day=12, due_day=2, **kw)
        spend(self.ucb, "10000", date(2026, 2, 10))
        spend(self.ebl, "4000", date(2026, 3, 1))

    def items(self, today=TODAY, days=56):
        return sv.coming_dates(sv.states(self.me, today), today, sv.merchant_rows(self.me, today), days=days)

    def find(self, items, kind, card):
        return [x for x in items if x.kind == kind and x.card == card]


class ComingDatesTests(Base):
    def test_the_open_bill_is_due_on_its_pay_by_day_with_what_is_left(self):
        due = self.find(self.items(), "due", self.ucb)
        x = due[0]
        self.assertEqual((x.day, x.amount, x.known, x.min_due, x.bill), (date(2026, 3, 25), D("10000.00"), True, D("500.00"), date(2026, 3, 5)))

    def test_a_bill_not_made_yet_shows_what_is_on_it_so_far(self):
        items = self.items()
        bill = self.find(items, "bill", self.ebl)[0]
        self.assertEqual((bill.day, bill.amount, bill.known, bill.due), (date(2026, 3, 20), D("4000.00"), False, date(2026, 4, 10)))
        due = self.find(items, "due", self.ebl)[0]
        self.assertEqual((due.day, due.amount, due.known), (date(2026, 4, 10), D("4000.00"), False))

    def test_the_best_day_is_the_day_after_each_bill_day(self):
        best = self.find(self.items(), "best", self.ucb)
        self.assertEqual([(x.day, x.due, x.days) for x in best],
                         [(date(2026, 3, 6), date(2026, 4, 25), 50), (date(2026, 4, 6), date(2026, 5, 25), 49)])
        # and it really is the best: the day before, the same spending is due a month sooner
        self.assertEqual(sv.due_for(self.ucb, sv.bill_for(self.ucb, date(2026, 3, 5))), date(2026, 3, 25))

    def test_an_empty_next_bill_has_no_pay_by_day(self):
        items = self.items()
        self.assertEqual(self.find(items, "due", self.city), [])
        self.assertEqual(self.find(items, "bill", self.city)[0].amount, D("0"))

    def test_a_later_bill_is_shown_without_an_amount(self):
        later = [x for x in self.find(self.items(), "bill", self.ebl) if x.day == date(2026, 4, 20)]
        self.assertEqual((later[0].amount, later[0].known), (None, False))

    def test_a_late_bill_shows_today(self):
        items = self.items(today=date(2026, 3, 27))
        late = self.find(items, "late", self.ucb)
        self.assertEqual((late[0].day, late[0].amount, late[0].due), (date(2026, 3, 27), D("10000.00"), date(2026, 3, 25)))
        self.assertEqual(items[0].kind, "late")

    def test_a_paid_bill_shows_paid_on_its_pay_by_day(self):
        pay(self.ucb, "10000", date(2026, 3, 6))
        items = self.items()
        self.assertEqual(self.find(items, "due", self.ucb), [])
        paid = self.find(items, "paid", self.ucb)
        self.assertEqual((paid[0].day, paid[0].amount), (date(2026, 3, 25), D("10000.00")))

    def test_a_bill_made_today(self):
        items = self.items(today=date(2026, 3, 20))
        bill = [x for x in self.find(items, "bill", self.ebl) if x.day == date(2026, 3, 20)][0]
        self.assertEqual((bill.amount, bill.known, bill.due), (D("4000.00"), True, date(2026, 4, 10)))
        best = self.find(items, "best", self.ebl)[0]
        self.assertEqual((best.day, best.due, best.days), (date(2026, 3, 21), date(2026, 5, 10), 50))

    def test_merchant_money_is_needed_by_the_bill_it_was_for(self):
        rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        CardEntry.objects.create(card=self.city, kind="merchant", amount=D("20000"), fee_rate=D("1"), fee=D("200"), merchant=rahim,
                                 date=date(2026, 3, 3))
        x = [x for x in self.items() if x.kind == "merchant"][0]
        self.assertEqual((x.day, x.amount, x.merchant, x.card, x.late), (date(2026, 4, 2), D("19800.00"), rahim, self.city, False))

    def test_annual_fee_and_expiry_in_the_window(self):
        Card.objects.filter(pk=self.city.pk).update(annual_fee=D("3000"), annual_fee_month=4, expiry="04/26")
        items = self.items()
        self.assertEqual([(x.day, x.amount) for x in self.find(items, "annual", self.city)], [(date(2026, 4, 1), D("3000.00"))])
        self.assertEqual([x.day for x in self.find(items, "expiry", self.city)], [date(2026, 4, 30)])

    def test_stopped_cards_and_the_window(self):
        Card.objects.filter(pk=self.city.pk).update(is_active=False)
        items = self.items(days=14)
        self.assertFalse(any(x.card == self.city for x in items))
        self.assertTrue(all(TODAY <= x.day <= date(2026, 3, 20) for x in items))
        self.assertEqual([x.gap for x in items], [(x.day - TODAY).days for x in items])
        self.assertEqual(items, sorted(items, key=lambda x: (x.day, sv.DATE_ORDER[x.kind], x.card.name)))


class DayBeforeTests(Base):
    """Banks that count up to the day before the bill day: the best day to start using a card is the bill day itself."""
    COVERS = "before"

    def test_the_best_day_is_the_bill_day(self):
        best = self.find(self.items(today=date(2026, 3, 4)), "best", self.ucb)
        self.assertEqual([(x.day, x.due, x.days) for x in best[:2]],
                         [(date(2026, 3, 5), date(2026, 4, 25), 51), (date(2026, 4, 5), date(2026, 5, 25), 50)])

    def test_a_bill_says_up_to_which_day_it_counts(self):
        bill = self.find(self.items(), "bill", self.ebl)[0]
        self.assertEqual((bill.day, bill.cut, bill.amount, bill.due), (date(2026, 3, 20), date(2026, 3, 19), D("4000.00"), date(2026, 4, 10)))

    def test_a_bill_made_yesterday_and_paid(self):
        pay(self.ucb, "10000", date(2026, 3, 5))                    # paid on the bill day: pays that bill
        paid = self.find(self.items(), "paid", self.ucb)
        self.assertEqual((paid[0].day, paid[0].amount), (date(2026, 3, 25), D("10000.00")))


class PayRecordTests(Base):
    def record(self, today=date(2026, 7, 1)):
        return sv.pay_record(sv.states(self.me, today), today)

    def test_on_time_late_partial_and_missed(self):
        pay(self.ucb, "10000", date(2026, 3, 20))                   # UCB bill of 5 Mar: in full on time
        spend(self.ucb, "10000", date(2026, 3, 10))
        pay(self.ucb, "10000", date(2026, 4, 28))                   # UCB bill of 5 Apr: in full, 3 days late
        spend(self.ucb, "20000", date(2026, 4, 10))
        pay(self.ucb, "1000", date(2026, 5, 20))                    # UCB bill of 5 May: only the minimum by its date
        pay(self.ucb, "19000", date(2026, 6, 20))                   # the rest went on the bill of 5 Jun: paid on time
        pay(self.ebl, "4000", date(2026, 4, 5))                     # EBL bill of 20 Mar: on time
        spend(self.ebl, "5000", date(2026, 4, 1))
        pay(self.ebl, "5000", date(2026, 5, 15))                    # EBL bill of 20 Apr: in full, late
        spend(self.city, "2000", date(2026, 5, 1))
        pay(self.city, "100", date(2026, 6, 10))                    # City bill of 12 May: not even the minimum by 2 Jun
        r = self.record()                                           # (City's bill of 12 Jun is still open: not counted)
        self.assertEqual((r.on_time, r.late, r.partial, r.missed, r.total), (3, 2, 1, 1, 7))
        self.assertEqual((r.streak, r.tone), (1, "critical"))      # the latest (UCB, due 25 Jun) on time; before it City missed

    def test_an_unpaid_bill_is_missed_again_on_every_bill_it_stays_on(self):
        pay(self.ucb, "10000", date(2026, 3, 20))
        r = self.record(today=date(2026, 6, 15))                    # EBL's ৳4,000 never paid: bills of 20 Mar, Apr, May
        self.assertEqual((r.on_time, r.missed, r.streak), (1, 3, 0))

    def test_a_streak_and_a_bill_not_yet_due(self):
        pay(self.ucb, "10000", date(2026, 3, 20))
        pay(self.ebl, "4000", date(2026, 4, 5))
        spend(self.ucb, "3000", date(2026, 6, 1))                   # bill of 5 Jun, due 25 Jun — still open on 20 Jun
        r = self.record(today=date(2026, 6, 20))
        self.assertEqual((r.on_time, r.total, r.streak, r.tone), (2, 2, 2, "good"))

    def test_older_than_a_year_does_not_count(self):
        pay(self.ucb, "10000", date(2026, 3, 28))                   # late
        pay(self.ebl, "4000", date(2026, 4, 5))
        self.assertEqual(self.record(today=date(2027, 3, 1)).late, 1)
        r = self.record(today=date(2027, 4, 1))
        self.assertEqual((r.late, r.total), (0, 1))


@mock.patch("apps.cards.views._today", return_value=TODAY)
class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="me", password=PW)

    def test_login_needed(self, _t):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("card_dates")).status_code, 302)

    def test_dates_page(self, _t):
        r = self.client.get(reverse("card_dates"))
        self.assertContains(r, "Card dates")
        self.assertContains(r, 'id="d-2026-03-25"')
        self.assertContains(r, "Pay UCB: ৳10,000")
        self.assertContains(r, "Best day to start using UCB")
        self.assertContains(r, f'{reverse("card_check")}?card={self.ucb.pk}&amp;on=2026-03-06')
        self.assertContains(r, "?weeks=16")
        self.assertNotContains(r, 'id="d-2026-06-')
        r = self.client.get(reverse("card_dates") + "?weeks=16")
        self.assertContains(r, 'id="d-2026-06-')
        self.assertNotContains(r, f"on=2026-06-")                   # past the 60 days the check takes: no Check link

    def test_no_card(self, _t):
        Card.objects.all().delete()
        self.assertContains(self.client.get(reverse("card_dates")), "No card yet")

    def test_dashboard_strip_and_record(self, _t):
        pay(self.ebl, "4000", date(2026, 3, 2))                     # nothing billed yet: no record
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "Coming up on your cards")
        self.assertEqual(len(r.context["strip"]), 14)
        self.assertNotContains(r, "cc-ontime")

    def test_record_on_the_card(self, _t):
        with mock.patch("apps.cards.views._today", return_value=date(2026, 4, 1)):
            pay(self.ucb, "10000", date(2026, 3, 20))
            r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
            self.assertContains(r, "1 bill in the last year — paid in full on time")
            self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "1 bill in the last year — paid in full on time")
