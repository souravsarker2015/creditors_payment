"""The pay plan (plan.py): which money pays which bill, through which card, never over a limit — and the numbers
(merchant's cut, card fee, room left) exactly as the app records them."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserProfile

from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry, EmiPlan, Merchant

PW = "Str0ng-pass-123"
TODAY = date(2026, 3, 6)


class MoneyMathTests(TestCase):
    def test_what_to_pay_a_merchant_so_the_bill_is_covered(self):
        self.assertEqual(pl.merchant_gross(D("91470"), D("1")), D("92394"))        # 92394 − 923.94 = 91470.06
        self.assertLess(D("92393") - sv.q(D("92393") / 100), D("91470"))          # a taka less isn't enough
        self.assertEqual(pl.merchant_gross(D("10023.50"), D("1.5")), D("10177"))        # 10,176 − 152.64 is 14 paisa short
        self.assertEqual(pl.merchant_gross(D("5000"), D("0")), D("5000"))

    def test_paying_with_another_card_adds_its_fee(self):
        self.assertEqual(pl.card_gross(D("1000"), D("1.5")), D("1015.00"))
        self.assertEqual(pl.card_gross(D("33333.33"), D("1")), D("33666.66"))

    def test_the_most_a_card_can_give_never_needs_more_than_its_room(self):
        for route, rate in (("merchant", D("1")), ("merchant", D("1.75")), ("card", D("2.5")), ("merchant", D("0"))):
            way = pl.Way(route, rate)
            for room in (D("1"), D("99.99"), D("20000"), D("12345.67"), D("200000")):
                net = pl.most_net(room, way)
                self.assertLessEqual(pl.gross(net, way) if net else 0, room, (route, rate, room))
                self.assertGreater(pl.gross(net + 1, way), room, (route, rate, room))     # and it is the most


class Base(TestCase):
    """UCB: bill on the 5th, pay by the 25th; ৳1,00,000 on the bill of 5 Mar. EBL: bill on the 20th, pay by the 10th.
    Rahim's cut is 1%."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25,
                                       opening_date=date(2026, 1, 1), late_fee=D("500"))
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10,
                                       opening_date=date(2026, 1, 1))
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("100000"), date=date(2026, 2, 10))

    def plan(self, monthly, overrides=None, today=TODAY):
        return pl.simulate(pl.prepare(self.me, today), D(monthly), overrides)

    def parts(self, bill):
        return [(p.kind, p.amount, p.card.name if p.card else None, p.charge, p.cut) for p in bill.parts]


class PlanTests(Base):
    def test_own_money_first_then_another_card_and_its_bill_after(self):
        p = self.plan(30000)
        bills = p.bills
        ucb = bills[0]
        self.assertEqual((ucb.card, ucb.due, ucb.amount, ucb.current), (self.ucb, date(2026, 3, 25), D("100000"), True))
        self.assertEqual(self.parts(ucb), [("own", D("30000"), None, 0, 0), ("roll", D("70000"), "EBL", D("70708"), D("708"))])   # 70,708 − 1% = 70,000.92: the 92 paisa stay with Rahim
        roll = ucb.parts[1]
        self.assertEqual((roll.merchant, roll.on, roll.back_by, roll.free_after), (self.rahim, date(2026, 3, 23), date(2026, 5, 10), D("229292")))
        self.assertGreaterEqual(roll.get_back, roll.amount)                         # Rahim gives back at least what the bill needs
        ebl = bills[1]                                                             # the ৳70,708 lands on EBL's bill of 20 Apr
        self.assertEqual((ebl.card, ebl.date, ebl.due, ebl.amount), (self.ebl, date(2026, 4, 20), date(2026, 5, 10), D("70708")))
        self.assertEqual(self.parts(ebl), [("own", D("60000"), None, 0, 0), ("roll", D("10708"), "UCB", D("10817"), D("109"))])
        last = bills[2]
        self.assertEqual((last.card, last.due, last.amount, self.parts(last)), (self.ucb, date(2026, 6, 25), D("10817"), [("own", D("10817"), None, 0, 0)]))
        self.assertEqual(len(bills), 3)
        self.assertEqual(p.free_by, date(2026, 6, 25))
        self.assertEqual(p.cost, D("817"))
        self.assertEqual((p.last_roll.start, p.own_from), (date(2026, 5, 1), date(2026, 6, 1)))
        self.assertEqual(p.months[1].kept, D("30000"))                              # April: no bill, kept for May
        self.assertEqual(p.months[2].kept_before, D("30000"))

    def test_left_after_each_month_adds_up(self):
        p = self.plan(30000)
        self.assertEqual(p.total, D("100000"))
        self.assertEqual([m.left_after for m in p.months], [D("70708"), D("70708"), D("10817"), D("0")])
        self.assertEqual(self.plan(0).months[0].left_after, D("101011"))           # all of it on EBL: 1,00,000 ÷ 99%, to the taka

    def test_a_card_is_never_planned_over_its_limit(self):
        self.ebl.limit = D("20000")
        self.ebl.save()
        p = self.plan(0)
        ucb = p.bills[0]
        self.assertEqual(self.parts(ucb), [("roll", D("19800"), "EBL", D("20000"), D("200")), ("short", D("80200"), None, 0, 0)])
        self.assertEqual(ucb.parts[0].free_after, 0)
        nxt = [b for b in p.bills if b.card == self.ucb and b.date == date(2026, 4, 5)][0]
        self.assertEqual(nxt.carried, D("80200"))                                    # 19,800 ≥ the ৳5,000 minimum: no late fee
        self.assertEqual(p.first_short, ucb)
        for m in p.months:
            for card, free, over in m.rooms:
                self.assertLessEqual(free, card.limit)
                self.assertEqual(over, 0)

    def test_below_the_minimum_the_late_fee_and_interest_move_on(self):
        self.ebl.is_active = False
        self.ebl.save()
        self.ucb.interest_rate = D("24")
        self.ucb.save()
        p = self.plan(0)
        ucb = p.bills[0]
        self.assertTrue(ucb.below_min)
        nxt = [b for b in p.bills if b.card == self.ucb and b.date == date(2026, 4, 5)][0]
        self.assertEqual(nxt.carried, D("100000") + D("2000") + D("500"))           # 2% a month + the late fee

    def test_money_a_merchant_owes_pays_first(self):
        CardEntry.objects.create(card=self.ebl, kind="merchant", merchant=self.rahim, amount=D("20000"), fee_rate=D("1"),
                                 fee=D("200"), date=date(2026, 3, 1))
        p = self.plan(30000)
        ucb = [b for b in p.bills if b.card == self.ucb][0]
        self.assertEqual(self.parts(ucb)[:2], [("merchant", D("19800"), None, 0, 0), ("own", D("30000"), None, 0, 0)])
        self.assertEqual(ucb.parts[2].amount, D("50200"))
        self.assertEqual(p.owed_by_merchants, D("19800"))

    def test_a_late_bill_is_paid_first_this_month(self):
        p = self.plan(200000, today=date(2026, 3, 27))
        b = p.bills[0]
        self.assertEqual((b.late, b.pay_on, p.months[0].start), (True, date(2026, 3, 27), date(2026, 3, 1)))
        self.assertEqual(self.parts(b), [("own", D("100000"), None, 0, 0)])

    def test_a_month_can_have_its_own_amount(self):
        p = self.plan(30000, {"2026-05": D("0")})
        ebl = p.bills[1]
        self.assertEqual(self.parts(ebl)[0], ("own", D("30000"), None, 0, 0))     # only March's leftover… none, April's 30,000
        self.assertTrue(p.months[2].custom)
        self.assertEqual(p.months[2].budget, 0)

    def test_without_a_merchant_it_says_the_cut_isnt_counted(self):
        self.rahim.delete()
        p = self.plan(30000)
        self.assertTrue(p.no_way)

    def test_a_card_without_a_limit_isnt_used_for_other_bills(self):
        self.ebl.limit = None
        self.ebl.save()
        p = self.plan(0)
        self.assertEqual(p.no_limit, [self.ebl])
        self.assertEqual(self.parts(p.bills[0]), [("short", D("100000"), None, 0, 0)])

    def test_how_much_a_month_ends_the_card_cycle(self):
        setup = pl.prepare(self.me, TODAY)
        for months, need in pl.targets(setup):
            p = pl.simulate(setup, need)
            self.assertLess(p.months.index(p.last_roll) if p.last_roll else -1, months)
            less = pl.simulate(setup, need - 100)
            self.assertGreaterEqual(less.months.index(less.last_roll) if less.last_roll else -1, months)

    def test_emi_interest_still_to_come_is_kept_free(self):
        CardEntry.objects.create(card=self.ebl, kind="spend", amount=D("12000"), date=date(2026, 3, 1))
        emi = EmiPlan.objects.create(card=self.ebl, title="Phone", amount=D("12000"), months=12, rate=D("12"), start=date(2026, 3, 1))
        interest = sum((r.interest for r in sv.schedule(emi)), D(0))
        self.assertGreater(interest, 0)
        setup = pl.prepare(self.me, TODAY)
        self.assertEqual(setup.rooms[self.ebl.pk], D("300000") - D("12000") - interest)
        self.assertEqual(setup.reserves, [(self.ebl, interest)])
        self.assertEqual(sum((b.amount for b in setup.bills if b.card == self.ebl), D(0)), D("12000") + interest)   # every installment is a bill

    def test_nothing_to_pay(self):
        CardEntry.objects.all().delete()
        p = self.plan(30000)
        self.assertEqual((p.bills, p.total, p.free_by), ([], 0, None))


class SavedTests(Base):
    def test_old_months_drop_off(self):
        prof, _ = UserProfile.objects.get_or_create(user=self.me)
        prof.card_plan = {"monthly": "30000", "months": {"2026-02": "0", "2026-04": "5000"}}
        self.assertEqual(pl.saved(prof, TODAY), (D("30000"), {"2026-04": D("5000")}))
        self.assertEqual(pl.saved(None, TODAY), (D("0"), {}))


class PlanPageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.login(username="me", password=PW)
        self.url = reverse("card_plan")

    def test_page_shows_the_steps(self):
        r = self.client.get(self.url)
        self.assertContains(r, "Pay plan")
        self.assertContains(r, "Your own money for the cards each month")
        self.assertContains(r, "How the plan works")

    def test_save_the_monthly_amount_and_one_month(self):
        r = self.client.post(self.url, {"action": "monthly", "amount": "৩০,০০০"})
        self.assertRedirects(r, self.url, fetch_redirect_response=False)
        prof = UserProfile.objects.get(user=self.me)
        self.assertEqual(prof.card_plan["monthly"], "30000")
        key = pl.month_key(date.today().replace(day=1))
        self.client.post(self.url, {"action": "month", "month": key, "amount": "0"})
        prof.refresh_from_db()
        self.assertEqual(prof.card_plan["months"], {key: "0"})
        self.client.post(self.url, {"action": "reset", "month": key})
        prof.refresh_from_db()
        self.assertEqual(prof.card_plan["months"], {})

    def test_bad_amounts_and_old_months_are_refused(self):
        self.client.post(self.url, {"action": "monthly", "amount": "thirty"})
        self.assertNotIn("monthly", UserProfile.objects.get(user=self.me).card_plan)
        self.client.post(self.url, {"action": "month", "month": "2001-01", "amount": "5"})
        self.assertEqual(UserProfile.objects.get(user=self.me).card_plan.get("months"), {})
        self.client.post(self.url, {"action": "monthly", "amount": "-5"})
        self.assertNotIn("monthly", UserProfile.objects.get(user=self.me).card_plan)

    def test_dashboard_points_to_the_plan(self):
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, reverse("card_plan"))
        self.assertContains(r, "Tell the plan how much of your own money you can put in each month")


class MoreTests(Base):
    def test_a_roll_says_from_which_day_it_lands_on_the_same_bill(self):
        p = self.plan(30000)
        roll = p.bills[0].parts[1]                       # EBL, done by 23 Mar: on EBL's bill of 20 Apr if done from 20 Mar
        self.assertEqual((roll.start, roll.on), (date(2026, 3, 20), date(2026, 3, 23)))
        back = p.bills[1].parts[1]                       # UCB, done by 8 May: on UCB's bill of 5 Jun if done from 5 May
        self.assertEqual((back.start, back.on), (date(2026, 5, 5), date(2026, 5, 8)))
        Card.objects.filter(user=self.me).update(bill_covers="day")      # a bank that counts the bill day: the day after
        p = self.plan(30000)
        self.assertEqual((p.bills[0].parts[1].start, p.bills[1].parts[1].start), (date(2026, 3, 21), date(2026, 5, 6)))

    def test_the_annual_fee_to_come_is_on_its_bill_and_takes_room(self):
        self.ebl.annual_fee, self.ebl.annual_fee_month = D("3450"), 4
        self.ebl.save()
        p = self.plan(30000)
        self.assertEqual(p.fees, [(self.ebl, date(2026, 4, 20), D("3450"))])
        ebl = next(b for b in p.bills if b.card == self.ebl and b.date == date(2026, 4, 20))
        self.assertEqual((ebl.amount, ebl.annual), (D("70708") + D("3450"), D("3450")))
        roll = p.bills[0].parts[1]
        self.assertEqual(roll.free_after, D("300000") - 3 * D("3450") - D("70708"))   # 2026, 2027 and 2028 within the plan
        # the next years' fees keep their room (above), but aren't a debt: the plan ends when what's owed is paid
        self.assertEqual([b.date for b in p.bills if b.annual and b.date.year > 2026], [])
        self.assertLess(p.free_by, date(2027, 4, 1))

    def test_an_annual_fee_already_recorded_isnt_counted_again(self):
        self.ebl.annual_fee, self.ebl.annual_fee_month = D("3450"), 4
        self.ebl.save()
        CardEntry.objects.create(card=self.ebl, kind="charge", charge_type="annual", amount=D("3450"), date=date(2026, 3, 1))
        p = self.plan(30000)
        self.assertEqual(p.fees, [(self.ebl, date(2027, 4, 20), D("3450"))])
        self.assertFalse(any(b.annual for b in p.bills if b.date == date(2026, 4, 20)))

    def test_thinking_of_buying_something(self):
        setup = pl.prepare(self.me, TODAY)
        bills_before = [(b.card.pk, b.date, b.amount) for b in setup.bills]
        rooms_before = dict(setup.rooms)
        w = pl.what_if(setup, D("30000"), {}, self.ucb, D("50000"), sv.free_limit(self.ucb, TODAY, today=TODAY))
        self.assertEqual([(b.card.pk, b.date, b.amount) for b in setup.bills], bills_before)    # the setup isn't changed
        self.assertEqual(setup.rooms, rooms_before)
        self.assertTrue(w.fits)
        self.assertEqual((w.free, w.free_after), (D("100000"), D("50000")))
        self.assertEqual((w.bill, w.due), (date(2026, 4, 5), date(2026, 4, 25)))                 # UCB's next bill
        self.assertEqual(w.after.total, w.before.total + D("50000"))
        self.assertGreater(w.extra_cost, 0)
        self.assertEqual(w.before.cost, D("817"))
        self.assertIn(w.tone, ("warn", "critical"))
        too_much = pl.what_if(setup, D("30000"), {}, self.ucb, D("150000"), D("100000"))
        self.assertFalse(too_much.fits)
        self.assertEqual(too_much.tone, "critical")
        easy = pl.what_if(setup, D("200000"), {}, self.ebl, D("1000"), D("300000"))
        self.assertEqual((easy.tone, easy.extra_cost, easy.months_later), ("good", D("0"), 0))

    def test_money_in_wallets_that_would_save_the_cut(self):
        from ..views import _wallet_hint

        setup = pl.prepare(self.me, TODAY)
        plan = pl.simulate(setup, D("30000"))
        h = _wallet_hint(setup, plan, D("30000"), {}, D("50000"), TODAY)
        self.assertEqual((h["extra"], h["amount"], h["after"], h["save"]), (D("50000"), D("80000"), D("203"), D("614")))
        h = _wallet_hint(setup, plan, D("30000"), {}, D("200000"), TODAY)          # the least that saves it all
        self.assertEqual((h["extra"], h["amount"], h["after"], h["save"]), (D("70000"), D("100000"), D("0"), D("817")))
        self.assertIsNone(_wallet_hint(setup, plan, D("30000"), {}, D("50"), TODAY))
        self.assertIsNone(_wallet_hint(setup, pl.simulate(setup, D("100000")), D("100000"), {}, D("50000"), TODAY))


class WhatIfPageTests(PlanPageTests):
    def test_check_a_purchase_on_the_page(self):
        r = self.client.get(self.url, {"try_card": self.ebl.pk, "try_amount": "20,000"})
        self.assertContains(r, "Thinking of buying something?")
        self.assertContains(r, "Free on the card after")
        self.assertIsNotNone(r.context["whatif"])
        self.assertEqual(r.context["whatif"].amount, D("20000"))
        r = self.client.get(self.url, {"try_card": "999", "try_amount": "20000"})
        self.assertIsNone(r.context["whatif"])
        self.assertContains(r, "Pick the card you&#x27;d buy it with.")

    def test_a_card_over_its_limit_is_called_out(self):
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="other", amount=D("100470"), date=date.today())
        r = self.client.get(self.url)
        self.assertContains(r, "UCB is ৳470 over its limit")


class MerchantThenTests(TestCase):
    """Through a merchant, with what they did with the money — in one go."""

    def setUp(self):
        from apps.wallets.models import Wallet

        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.today = date.today()
        start = date(2026, 1, 1) if self.today > date(2026, 1, 1) else self.today
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25, opening_date=start)
        self.ebl = Card.objects.create(user=self.me, name="EBL", limit=D("300000"), statement_day=20, due_day=10, opening_date=start)
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        self.cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=start)
        self.url = reverse("card_entry_add", args=[self.ucb.pk, "merchant"])

    def post(self, **extra):
        data = {"card": self.ucb.pk, "merchant": self.rahim.pk, "amount": "10000", "fee_rate": "1", "fee": "",
                "date": self.today.isoformat(), "note": "", "then": "later"}
        data.update(extra)
        return self.client.post(self.url, data)

    def test_they_paid_a_card_bill(self):
        r = self.post(then="bill", then_card=self.ebl.pk)
        self.assertRedirects(r, reverse("card_detail", args=[self.ebl.pk]), fetch_redirect_response=False)
        pay = CardEntry.objects.get(card=self.ebl)
        self.assertEqual((pay.kind, pay.route, pay.merchant, pay.amount, pay.date), ("pay", "merchant", self.rahim, D("9900"), self.today))
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), D("0"))
        self.assertEqual(CardEntry.objects.get(card=self.ucb).fee, D("100"))

    def test_they_gave_some_of_it_back(self):
        from ..models import MerchantReturn

        self.post(then="back", then_wallet=self.cash.pk, then_amount="5000")
        back = MerchantReturn.objects.get()
        self.assertEqual((back.merchant, back.wallet, back.amount), (self.rahim, self.cash, D("5000")))
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), D("4900"))

    def test_later_saves_only_the_card_payment(self):
        self.post()
        self.assertEqual(CardEntry.objects.count(), 1)

    def test_mistakes_are_caught_and_nothing_is_saved(self):
        for extra, field in (({"then": "bill"}, "then_card"), ({"then": "bill", "then_card": self.ucb.pk}, "then_card"),
                             ({"then": "back"}, "then_wallet"),
                             ({"then": "bill", "then_card": self.ebl.pk, "then_amount": "9900.01"}, "then_amount"),
                             ({"then": "back", "then_wallet": self.cash.pk, "then_amount": "0"}, "then_amount")):
            r = self.post(**extra)
            self.assertEqual(r.status_code, 200, extra)
            self.assertIn(field, r.context["form"].errors, extra)
        self.assertEqual(CardEntry.objects.count(), 0)

    def test_a_link_fills_it_in_and_editing_has_no_then(self):
        r = self.client.get(self.url, {"amount": "92394", "merchant": self.rahim.pk, "then": "bill", "then_card": self.ebl.pk,
                                       "then_amount": "91470"})
        f = r.context["form"]
        self.assertEqual((f["then"].value(), str(f["then_card"].value()), f["then_amount"].value()), ("bill", str(self.ebl.pk), "91470"))
        self.post()
        e = CardEntry.objects.get()
        r = self.client.get(reverse("card_entry_edit", args=[e.pk]))
        self.assertNotIn("then", r.context["form"].fields)
