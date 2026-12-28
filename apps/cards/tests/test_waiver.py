"""Skipping the annual fee (services.waiver), the calendar file of pay-by dates, and the plain words on the card
pages: what the next bill will be, whether a payment clears the bill, and what to do when no one way pays it all."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.wallets.models import Wallet

from .. import alerts as al
from .. import plan as pl
from .. import services as sv
from ..forms import CardForm
from ..models import Card, CardEntry, Merchant

PW = "Str0ng-pass-123"
TODAY = date(2026, 12, 11)


class WaiverTests(TestCase):
    """UCB: bill on the 5th. A ৳3,450 fee on the April bill — skipped after 12 purchases in the year before it."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("500000"), statement_day=5, due_day=25, bill_covers="day",
                                       opening_date=date(2026, 1, 1), annual_fee=D("3450"), annual_fee_month=4, waive_count=12)
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        add = lambda kind, amount, d, **kw: CardEntry.objects.create(card=self.ucb, kind=kind, amount=D(amount), date=d, **kw)
        add("spend", "500", date(2026, 4, 5))            # on last year's fee bill: not this year's
        add("spend", "1000", date(2026, 4, 6))           # the first day that counts
        add("merchant", "20000", date(2026, 11, 10), merchant=self.rahim, fee=D("200"))
        add("cash", "5000", date(2026, 12, 1))           # money sent to bKash isn't a purchase
        add("refund", "300", date(2026, 12, 2))
        add("spend", "700", date(2026, 12, 20))          # not happened yet

    def test_counts_purchases_and_merchant_payments_in_the_card_year(self):
        w = sv.waiver(self.ucb, TODAY)
        self.assertEqual((w.start, w.end), (date(2026, 4, 6), date(2027, 4, 5)))
        self.assertEqual((w.count, w.spent), (2, D("21000")))
        self.assertEqual((w.count_left, w.done, w.pct, w.days_left), (10, False, 16, 115))
        self.assertEqual((w.months_left, w.per_month, w.tone, w.pace), (4, 3, "warn", "behind"))   # 2 of 12 with most of the year gone
        self.assertEqual(w.text, "10 more purchases on it by 5 Apr and the bank skips the ৳3,450 fee. That's about 3 a month.")

    def test_the_usual_way_counts_from_the_bill_day_to_the_day_before_the_next(self):
        Card.objects.filter(pk=self.ucb.pk).update(bill_covers="before")
        self.ucb.refresh_from_db()
        w = sv.waiver(self.ucb, TODAY)
        self.assertEqual((w.start, w.end, w.bill), (date(2026, 4, 5), date(2027, 4, 4), date(2027, 4, 5)))
        self.assertEqual(w.count, 3)                     # the purchase on 5 Apr 2026 counts now: it was on the next bill
        self.assertIn("by 4 Apr", w.text)

    def test_spending_target_and_both(self):
        self.ucb.waive_count, self.ucb.waive_spend = None, D("100000")
        w = sv.waiver(self.ucb, TODAY)
        self.assertEqual((w.spend_left, w.pct), (D("79000"), 21))
        self.assertEqual(w.text, "৳79,000 more spending on it by 5 Apr and the bank skips the ৳3,450 fee.")
        self.ucb.waive_count = 2                         # reached; the spending isn't — so not done, and the bar waits for it
        w = sv.waiver(self.ucb, TODAY)
        self.assertEqual((w.count_left, w.done, w.pct), (0, False, 21))
        self.ucb.waive_spend = D("21000")
        w = sv.waiver(self.ucb, TODAY)
        self.assertTrue(w.done)
        self.assertEqual((w.pct, w.tone), (100, "good"))
        self.assertIn("You've reached the bank's target", w.text)

    def test_close_to_the_fee_is_a_warning(self):
        self.assertEqual(sv.waiver(self.ucb, date(2027, 3, 1)).tone, "warn")
        w = sv.waiver(self.ucb, date(2027, 4, 6))        # the day after the fee bill: a new year starts from nothing
        self.assertEqual((w.start, w.end, w.count), (date(2027, 4, 6), date(2028, 4, 5), 0))

    def test_no_target_or_no_fee_month_means_nothing_to_track(self):
        self.ucb.waive_count = None
        self.assertIsNone(sv.waiver(self.ucb, TODAY))
        self.ucb.waive_count, self.ucb.annual_fee_month = 12, None
        self.assertIsNone(sv.waiver(self.ucb, TODAY))
        self.ucb.save()
        self.assertEqual(sv.waivers(self.me, TODAY), [])
        self.ucb.annual_fee_month = 4
        self.ucb.save()
        self.assertEqual([w.card for w in sv.waivers(self.me, TODAY)], [self.ucb])
        self.ucb.is_active = False                       # a card no longer used: nothing to chase
        self.ucb.save()
        self.assertEqual(sv.waivers(self.me, TODAY), [])

    def test_the_form_needs_the_fee_and_its_month(self):
        data = {"name": "EBL", "statement_day": 20, "due_day": 10, "opening_date": "2026-01-01", "color": "blue", "waive_count": 12}
        f = CardForm(data, user=self.me)
        self.assertFalse(f.is_valid())
        self.assertIn("annual_fee", f.errors)
        f = CardForm({**data, "annual_fee": "2300"}, user=self.me)
        self.assertIn("annual_fee_month", f.errors)
        f = CardForm({**data, "annual_fee": "2300", "annual_fee_month": 2, "waive_spend": "100000"}, user=self.me)
        self.assertTrue(f.is_valid(), f.errors)
        c = f.save(commit=False)
        self.assertEqual((c.waive_count, c.waive_spend), (12, D("100000")))

    def test_the_annual_fee_warning_says_how_far_to_go(self):
        alerts = al.build(self.me, date(2027, 3, 10))
        self.assertFalse([a for a in alerts if a.key.startswith("annual:")])         # the target's reminder takes its place
        a = next(a for a in alerts if a.key.startswith("waive:"))
        self.assertEqual(a.key, f"waive:{self.ucb.pk}:2027-04-05:30")                # 26 days left: the 30-day reminder
        self.assertEqual(a.title, "UCB: 9 more purchases by 5 Apr skips the ৳3,450 fee")
        self.assertEqual(a.text, "So far: 3 of 12 purchases. 9 more purchases on it by 5 Apr and the bank skips the ৳3,450 fee.")
        self.ucb.waive_count = 3
        self.ucb.save()
        a = next(a for a in al.build(self.me, date(2027, 3, 10)) if a.key.startswith("waived:"))
        self.assertEqual((a.level, a.title), ("good", "UCB: target reached — no ৳3,450 annual fee this year"))


class WaiverPlanTests(TestCase):
    """Once the target is reached, the plan leaves that year's fee out — but not the next year's."""

    def test_a_reached_target_skips_the_fee_in_the_plan(self):
        me = User.objects.create_user("me", "me@example.com", PW)
        ebl = Card.objects.create(user=me, name="EBL", limit=D("300000"), statement_day=20, due_day=10, opening_date=date(2026, 1, 1),
                                  annual_fee=D("3450"), annual_fee_month=4)
        CardEntry.objects.create(card=ebl, kind="spend", amount=D("10000"), date=date(2026, 3, 1))
        today = date(2026, 3, 6)
        fees = lambda: [d for _c, d, _f in pl.simulate(pl.prepare(me, today), D(30000)).fees]
        self.assertIn(date(2026, 4, 20), fees())
        ebl.waive_count = 1
        ebl.save()
        self.assertTrue(sv.waiver(ebl, today).done)
        self.assertNotIn(date(2026, 4, 20), fees())
        self.assertIn(date(2027, 4, 20), fees())


class PagesTests(TestCase):
    """The pages, on the real today."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = date.today()
        day = 1 if self.today.day != 1 else 2            # no bill made today
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("500000"), statement_day=day, due_day=day + 20,
                                       opening_date=self.today, interest_rate=D("24"), late_fee=D("600"))

    def test_the_next_bill_counts_what_was_paid_since(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("150000"), date=self.today)
        CardEntry.objects.create(card=self.ucb, kind="pay", route="direct", amount=D("50000"), date=self.today)
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, 'cc-now-amount">৳1,00,000<')
        self.assertContains(r, "On the next bill so far.")
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "৳1,00,000 so far")
        self.assertNotContains(r, "৳1,50,000 so far")

    def test_no_one_way_pays_it_all(self):
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("100000"), date=self.today)
        Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=self.today, opening_balance=D("100"))
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, "No single one covers ৳1,00,000")
        Wallet.objects.create(user=self.me, name="Bank", kind="bank", opening_date=self.today, opening_balance=D("200000"))
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertNotContains(r, "No single one covers")

    def test_waiver_on_the_card_and_the_dashboard(self):
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertNotContains(r, "Skip the annual fee")
        self.assertNotContains(r, "Add the target")
        self.ucb.annual_fee, self.ucb.annual_fee_month = D("3450"), 4
        self.ucb.save()
        r = self.client.get(reverse("card_detail", args=[self.ucb.pk]))
        self.assertContains(r, "Add the target")
        self.assertContains(r, reverse("card_edit", args=[self.ucb.pk]) + "#annual_fee-group")
        self.ucb.waive_count = 12
        self.ucb.save()
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("1000"), date=self.today)
        for url in (reverse("card_detail", args=[self.ucb.pk]), reverse("card_dashboard") + "?part=all"):
            r = self.client.get(url)
            self.assertContains(r, "Skip the annual fee")
            self.assertContains(r, "<b>1</b> of 12 purchases", html=False)
            self.assertContains(r, "11 more purchases on it by")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.ucb.pk])), "12 purchases a year")

    def test_the_pay_form_knows_the_bill_date_interest_and_late_fee(self):
        self.ucb.opening_date = self.today - timedelta(days=70)
        self.ucb.save()
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("40000"), date=self.today - timedelta(days=45))
        st = sv.card_state(self.ucb, self.today)
        r = self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "pay"]))
        o = r.context["guide"]["owed"][str(self.ucb.pk)]
        self.assertEqual((o["rate"], o["late"]), (24.0, 600.0))
        if st.to_pay:                                    # a bill is waiting (it is, unless it was paid in full by now)
            self.assertEqual(o["bill"], float(st.to_pay.left))
            self.assertTrue(o["due"])
        self.assertContains(r, "That pays the bill in full — no interest.")
        self.assertContains(r, "less than that and the bank adds a late fee")


class CalendarTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = date.today()
        self.ucb = Card.objects.create(user=self.me, name="UCB; Visa, Platinum", statement_day=5, due_day=25, opening_date=self.today)
        Card.objects.create(user=self.me, name="Old", statement_day=5, due_day=25, opening_date=self.today, is_active=False)

    def test_twelve_pay_by_dates_for_each_card_in_use(self):
        r = self.client.get(reverse("card_calendar"))
        self.assertEqual(r["Content-Type"], "text/calendar; charset=utf-8")
        self.assertIn("card-bills.ics", r["Content-Disposition"])
        text = r.content.decode()
        lines = text.split("\r\n")
        self.assertEqual((lines[0], lines[-2], lines[-1]), ("BEGIN:VCALENDAR", "END:VCALENDAR", ""))
        self.assertEqual(text.count("BEGIN:VEVENT"), 12)              # the stopped card has none
        self.assertEqual(text.count("BEGIN:VALARM"), 24)
        self.assertIn("SUMMARY:Pay the UCB\\; Visa\\, Platinum bill", text)
        self.assertNotIn("Old", text)
        self.assertLessEqual(max(len(x.encode()) for x in lines), 75)
        dues = [x[len("DTSTART;VALUE=DATE:"):] for x in lines if x.startswith("DTSTART")]
        self.assertEqual(len(set(dues)), 12)
        first = sv.card_state(self.ucb, self.today).next_due
        self.assertEqual(dues[0], first.strftime("%Y%m%d"))
        self.assertIn(f"UID:card-{self.ucb.pk}-{first:%Y%m%d}@", text)   # the same id each time: added again, not doubled

    def test_a_bill_already_made_has_its_amount(self):
        self.ucb.opening_date = self.today - timedelta(days=70)
        self.ucb.save()
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("40000"), date=self.today - timedelta(days=45))
        st = sv.card_state(self.ucb, self.today)
        text = self.client.get(reverse("card_calendar")).content.decode().replace("\r\n ", "")
        if st.to_pay and st.to_pay.due >= self.today:
            self.assertIn("SUMMARY:Pay the UCB\\; Visa\\, Platinum bill: ৳40\\,000", text)

    def test_bangla_lines_are_folded_between_letters(self):
        from ..views import _ics_fold

        line = "SUMMARY:" + "বিল দিন " * 30
        folded = _ics_fold(line)
        self.assertEqual(folded.replace("\r\n ", ""), line)
        self.assertTrue(all(len(x.encode()) <= 75 for x in folded.split("\r\n")))

    def test_needs_login(self):
        self.client.logout()
        r = self.client.get(reverse("card_calendar"))
        self.assertEqual(r.status_code, 302)


class WaiverNoteTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = date.today()
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("500000"), statement_day=5, due_day=25,
                                       opening_date=self.today - timedelta(days=30), annual_fee=D("3450"),
                                       annual_fee_month=self.today.month, waive_count=2)
        self.url = reverse("card_entry_add", args=[self.ucb.pk, "spend"])

    def buy(self):
        r = self.client.post(self.url, {"card": self.ucb.pk, "amount": "500", "date": self.today.isoformat(), "note": ""}, follow=True)
        return [str(m) for m in r.context["messages"]]

    def test_each_purchase_says_how_far_to_go_then_that_it_is_reached(self):
        w = sv.waiver(self.ucb, self.today)
        if not w.start <= self.today <= w.end:           # the fee bill was earlier today's month: the year starts after it
            return
        self.assertIn("1 more purchase on it by", " ".join(self.buy()))
        self.assertIn("That reaches the bank's target on UCB — it should skip the ৳3,450 annual fee.", self.buy())
        self.assertFalse(any("target" in m or "more purchase" in m for m in self.buy()))   # said once, not on every purchase after

