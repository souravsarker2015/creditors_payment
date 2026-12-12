"""Check before paying a merchant (check.py): the answer must match what the app works out once the payment is really
recorded, never put a card over its limit, and every "safe up to" amount must itself have been checked."""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import check as ck
from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry, Merchant, MerchantReturn

PW = "Str0ng-pass-123"
TODAY = date(2026, 3, 6)


class Base(TestCase):
    """UCB: bill on the 5th, pay by the 25th, ৳1,00,000 on the bill of 5 Mar. EBL: bill on the 20th, pay by the 10th.
    City: bill on the 12th, pay by the 2nd. Rahim's cut is 1%. Own money: ৳30,000 a month."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25,
                                       opening_date=date(2026, 1, 1), late_fee=D("500"), interest_rate=D("24"))
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10,
                                       opening_date=date(2026, 1, 1))
        self.city = Card.objects.create(user=self.me, name="City", limit=D("100000"), statement_day=12, due_day=2,
                                        opening_date=date(2026, 1, 1))
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("100000"), date=date(2026, 2, 10))
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"monthly": "30000"}})

    def run_check(self, amount, card=None, today=TODAY, rate="1", in_hand=None):
        return ck.check(self.me, today, None if in_hand else D(amount), D(rate), self.rahim, card.pk if card else None,
                        in_hand=D(in_hand) if in_hand else None)

    @staticmethod
    def shape(plan):
        return [(b.card.name, b.date, b.due, b.amount, [(p.kind, p.amount, p.card.name if p.card else None, p.charge, p.cut, p.on)
                                                        for p in b.parts]) for b in plan.bills]

    def record(self, card, amount, on=TODAY, rate=D("1")):
        """Pay Rahim `amount` by card and take the cash home — as the check assumes."""
        cut = sv.q(D(amount) * rate / 100)
        CardEntry.objects.create(card=card, kind="merchant", amount=D(amount), fee_rate=rate, fee=cut, merchant=self.rahim, date=on)
        MerchantReturn.objects.create(merchant=self.rahim, amount=D(amount) - cut, date=on)

    def plan_now(self, today=TODAY):
        return pl.simulate(pl.prepare(self.me, today), D("30000"))


class SameAsRecordedTests(Base):
    def test_the_plan_it_shows_is_the_plan_after_recording_it(self):
        r = self.run_check("50000", card=self.ebl).chosen
        self.assertEqual((r.card, r.info.bill, r.info.due, r.tone), (self.ebl, date(2026, 3, 20), date(2026, 4, 10), "good"))
        self.record(self.ebl, "50000")
        self.assertEqual(self.shape(r.after), self.shape(self.plan_now()))

    def test_on_the_bill_day_it_goes_on_next_months_bill_as_recorded(self):
        day = date(2026, 3, 5)                                 # UCB's bill day, the usual way: a payment today is on April's bill
        r = self.run_check("20000", card=self.ucb, today=day).chosen
        self.assertEqual((r.info.bill, r.info.due), (date(2026, 4, 5), date(2026, 4, 25)))
        self.record(self.ucb, "20000", on=day)
        st = sv.card_state(self.ucb, day)
        self.assertEqual((st.bill.closing, st.next_new), (D("100000"), D("20000")))
        after = [(n, s, d, a, parts) for n, s, d, a, parts in self.shape(self.plan_now(day))]
        self.assertEqual([(n, s, d, a) for n, s, d, a, _p in self.shape(r.after)], [(n, s, d, a) for n, s, d, a, _p in after])

    def test_on_the_bill_day_it_lands_on_that_days_bill_as_recorded(self):
        Card.objects.filter(pk=self.ucb.pk).update(bill_covers="day")
        self.ucb.refresh_from_db()
        day = date(2026, 3, 5)                                 # a bank that counts the bill day: a payment today is on today's bill
        r = self.run_check("20000", card=self.ucb, today=day).chosen
        self.assertEqual((r.info.bill, r.info.due), (date(2026, 3, 5), date(2026, 3, 25)))
        self.assertEqual(r.the_bill.amount, D("120000"))
        self.record(self.ucb, "20000", on=day)
        self.assertEqual(sv.card_state(self.ucb, day).bill.closing, D("120000"))
        after = [(n, s, d, a, parts) for n, s, d, a, parts in self.shape(self.plan_now(day))]
        self.assertEqual([(n, s, d, a) for n, s, d, a, _p in self.shape(r.after)], [(n, s, d, a) for n, s, d, a, _p in after])

    def test_cash_in_hand_works_out_what_to_pay_by_card(self):
        c = self.run_check(None, in_hand="49500")
        self.assertEqual((c.amount, c.in_hand, c.cut), (D("50000"), D("49500.00"), D("500.00")))
        c = self.run_check(None, in_hand="10023.50", rate="1.5")
        self.assertEqual(c.amount, D("10177"))                  # a taka less leaves less than asked in hand
        self.assertGreaterEqual(c.in_hand, D("10023.50"))
        self.assertLess(D("10176") - ck.cut_of(D("10176"), D("1.5")), D("10023.50"))


class LimitTests(Base):
    def test_never_more_than_the_room_on_the_card(self):
        free = sv.free_limit(self.city, TODAY, today=TODAY)
        self.assertEqual(free, D("100000"))
        fits = self.run_check("100000", card=self.city).chosen
        over = self.run_check("100000.01", card=self.city).chosen
        self.assertTrue(fits.fits)
        self.assertEqual(fits.free_after, 0)
        self.assertEqual((over.fits, over.over_bank, over.tone, over.after), (False, True, "critical", None))

    def test_the_annual_fee_before_the_pay_by_date_keeps_room(self):
        self.city.annual_fee, self.city.annual_fee_month = D("3000"), 3     # on City's bill of 12 Mar, before 2 Apr
        self.city.save()
        r = self.run_check("98000", card=self.city).chosen
        self.assertEqual((r.info.hold_annual, r.info.room), (D("3000"), D("97000")))
        self.assertFalse(r.fits)
        self.assertFalse(r.over_bank)                           # the bank would let it through — then the fee puts it over
        self.assertTrue(self.run_check("97000", card=self.city).chosen.fits)

    def test_no_card_is_planned_over_its_limit(self):
        c = self.run_check("150000")
        for r in c.results:
            if r.after:
                for m in r.after.months:
                    for card, free, over in m.rooms:
                        self.assertEqual(over, 0, (r.card, card, m.key))


class VerdictTests(Base):
    def test_short_next_month_is_a_no(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "0"})
        r = self.run_check("300000", card=self.ebl).chosen            # all EBL's room: UCB's bill and this one can't both roll
        self.assertEqual(r.tone, "critical")
        bill, extra = r.first_short
        self.assertLessEqual(bill.due, r.info.due)
        self.assertGreater(extra, 0)

    def test_the_best_card_gives_the_most_days_when_both_are_safe(self):
        c = self.run_check("1000")
        self.assertEqual(c.chosen.tone, "good")
        good = [r for r in c.results if r.tone == "good"]
        self.assertEqual(good[0], c.chosen)
        self.assertEqual(c.results, sorted(c.results, key=lambda r: r.rank))

    def test_too_much_for_all_cards_shows_the_most_they_can_take_together(self):
        c = self.run_check("320000")
        self.assertEqual((c.chosen.tone, c.split), ("critical", []))
        self.assertTrue(c.together)
        self.assertLess(c.together_total, D("320000"))
        setup = pl.prepare(self.me, TODAY)
        before = pl.simulate(setup, D("30000"))
        for p in c.together:
            setup = pl.with_purchase(setup, p.card.pk, p.amount)
        self.assertIsNone(ck._first_new_short(before, pl.simulate(setup, D("30000")), until=max(p.info.due for p in c.together)))

    def test_safe_up_to_is_checked_and_a_hundred_more_is_not(self):
        c = self.run_check("0")
        for r in c.results:
            self.assertIsNotNone(r.safe_max)
            if r.safe_max >= 1:
                self.assertEqual(self.run_check(str(r.safe_max), card=r.card).chosen.tone, "good", r.card)
            if r.safe_max + 100 <= r.info.room:
                self.assertNotEqual(self.run_check(str(r.safe_max + 100), card=r.card).chosen.tone, "good", r.card)
            self.assertGreaterEqual(r.next_max, r.safe_max)

    def test_a_split_covers_it_and_works_as_a_whole(self):
        self.ebl.limit = D("120000")
        self.ebl.save()
        c = self.run_check("180000")
        self.assertEqual(c.chosen.tone, "critical")              # no card has ৳1,80,000 free
        self.assertEqual([(p.card, p.amount) for p in c.split], [(self.ebl, D("120000")), (self.ucb, D("60000"))])
        setup = pl.prepare(self.me, TODAY)
        before = pl.simulate(setup, D("30000"))
        for p in c.split:
            self.assertLessEqual(p.amount, p.info.room)
            self.assertGreaterEqual(p.amount, ck.MIN_PIECE)
            setup = pl.with_purchase(setup, p.card.pk, p.amount)
        after = pl.simulate(setup, D("30000"))
        last = max(p.info.due for p in c.split)
        self.assertIsNone(ck._first_new_short(before, after, until=last))


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="me", password=PW)
        self.p = mock.patch("apps.cards.views._today", return_value=TODAY)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_needs_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("card_check")).status_code, 302)

    def test_before_an_amount_it_shows_what_is_safe(self):
        r = self.client.get(reverse("card_check"))
        self.assertContains(r, "How much is safe today")
        self.assertContains(r, "safe up to")
        self.assertContains(r, "Rahim · 1%")

    def test_a_yes_has_the_record_button_with_the_amount_merchant_and_cut(self):
        r = self.client.get(reverse("card_check"), {"amount": "5000", "merchant": self.rahim.pk, "rate": "1"})
        self.assertContains(r, "You can pay it back next month")
        url = reverse("card_entry_add", args=[r.context["ck"].chosen.card.pk, "merchant"])
        self.assertContains(r, f"{url}?amount=5000&amp;merchant={self.rahim.pk}&amp;fee_rate=1")
        form = self.client.get(f"{url}?amount=5000&merchant={self.rahim.pk}&fee_rate=1.25")
        self.assertEqual(str(form.context["form"].initial["fee_rate"]), "1.25")

    def test_too_much_says_no_and_shows_the_split_or_the_most(self):
        Card.objects.filter(pk=self.ebl.pk).update(limit=D("120000"))
        r = self.client.get(reverse("card_check"), {"amount": "180000"})
        self.assertContains(r, "split it over 2 cards")
        r = self.client.get(reverse("card_check"), {"amount": "900000"})
        self.assertContains(r, "No — it doesn")
        self.assertContains(r, "All cards together: up to")

    def test_a_bad_amount_or_cut_is_explained(self):
        self.assertContains(self.client.get(reverse("card_check"), {"amount": "abc"}), "Enter an amount in taka")
        self.assertContains(self.client.get(reverse("card_check"), {"amount": "1000", "rate": "150"}), "below 100")

    def test_no_card_yet(self):
        Card.objects.all().delete()
        self.assertContains(self.client.get(reverse("card_check")), "Add your card first.")
