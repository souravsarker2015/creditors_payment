"""The merchant cycle from start to end, the way it's really used — every number worked out by hand:

  City Amex ৳3,00,000 (bill on the 5th, pay by the 25th) · EBL Visa ৳2,00,000 (bill on the 12th, pay by the 2nd)
  · UCB ৳2,00,000 (bill on the 20th, pay by the 10th). Rahim's cut is 1.5%. ৳30,000 of salary a month for the cards.

  1 Dec: pay Rahim ৳2,13,198 with City Amex; he gives ৳2,10,000 back to the bank account (sent home).
  The 5 Dec City bill (৳2,13,198, by 25 Dec) is paid with ৳30,000 of salary and the rest through UCB — and so on,
  month after month, until the cards are clear. Doing what the plan says, and recording it, keeps the plan the same.
"""
from datetime import date
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import plan as pl
from .. import services as sv
from ..models import Card, CardEntry, EntryKind, Merchant, MerchantReturn

PW = "Str0ng-pass-123"


class CycleBase(TestCase):
    today = date(2026, 12, 16)

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.set_today(self.today)
        start = date(2026, 1, 1)
        self.city = Card.objects.create(user=self.me, name="City Amex", limit=D("300000"), statement_day=5, due_day=25, opening_date=start)
        self.ebl = Card.objects.create(user=self.me, name="EBL Visa", limit=D("200000"), statement_day=12, due_day=2, opening_date=start)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=20, due_day=10, opening_date=start)
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1.5"))
        self.bank = Wallet.objects.create(user=self.me, name="Bank account", kind="bank", opening_date=start)
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"monthly": "30000"}})

    def set_today(self, d):
        for p in getattr(self, "_patches", []):
            p.stop()
        self._patches = [mock.patch("apps.cards.views._today", return_value=d), mock.patch("django.utils.timezone.localdate", return_value=d)]
        for p in self._patches:
            p.start()
            self.addCleanup(p.stop)
        self.now = d

    def add(self, kind, card, **data):
        data.setdefault("date", self.now.isoformat())
        r = self.client.post(reverse("card_entry_add", args=[card.pk, kind]), {"card": card.pk, **data})
        self.assertEqual(r.status_code, 302, r.content.decode()[-3000:] if r.status_code == 200 else r.status_code)
        return r

    def plan(self):
        profile = UserProfile.objects.get(user=self.me)
        return pl.simulate(pl.prepare(self.me, self.now), *pl.saved(profile, self.now))

    def steps(self, b):
        return [(p.kind, p.amount, p.card.name if p.card else None, p.charge, p.cut) for p in b.parts]

    def take_cash(self):
        """1 Dec: ৳2,13,198 to Rahim by City Amex; ৳2,10,000 back to the bank account (his cut, 1.5%, is ৳3,197.97 —
        the 3 paisa he doesn't hand back are his too)."""
        self.set_today(date(2026, 12, 1))
        self.add("merchant", self.city, merchant=self.rahim.pk, amount="213198", fee_rate="1.5", then="back",
                 then_wallet=self.bank.pk, then_amount="210000")
        self.set_today(self.today)


class CycleTests(CycleBase):
    def test_taking_the_cash(self):
        self.take_cash()
        e = CardEntry.objects.get(kind=EntryKind.MERCHANT)
        self.assertEqual((e.amount, e.fee), (D("213198"), D("3198.00")))         # 3,197.97 + the 3 paisa he keeps
        self.assertEqual(MerchantReturn.objects.get().amount, D("210000"))
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), 0)              # nothing left owing: no "৳0.03"
        st = sv.card_state(self.city, self.today)
        self.assertEqual((st.to_pay.date, st.to_pay.due, st.to_pay.left), (date(2026, 12, 5), date(2026, 12, 25), D("213198")))
        self.assertEqual(st.available, D("86802"))

    def test_the_plan_month_by_month(self):
        self.take_cash()
        p = self.plan()
        city, ucb, city2 = p.bills[:3]
        # December: the City bill — ৳30,000 of salary, the rest through UCB (its bill comes last: 10 Feb, against EBL's 2 Feb)
        self.assertEqual((city.card, city.due, city.amount), (self.city, date(2026, 12, 25), D("213198")))
        self.assertEqual(self.steps(city), [("own", D("30000"), None, 0, 0), ("roll", D("183198"), "UCB", D("185988"), D("2790"))])
        roll = city.parts[1]
        # 1,85,988 − 1.5% (2,789.82) = 1,83,198.18 ≥ 1,83,198; a taka less (1,85,987 → 1,83,197.19) isn't enough
        self.assertEqual((roll.on, roll.start, roll.back_by, roll.free_after), (date(2026, 12, 23), date(2026, 12, 20), date(2027, 2, 10), D("14012")))
        self.assertIsNone(roll.after)
        # January: no bill — its ৳30,000 is kept. February: the ৳1,85,988 on UCB (bill of 20 Jan, by 10 Feb)
        self.assertEqual((ucb.card, ucb.date, ucb.due, ucb.amount), (self.ucb, date(2027, 1, 20), date(2027, 2, 10), D("185988")))
        self.assertEqual(self.steps(ucb), [("own", D("60000"), None, 0, 0), ("roll", D("125988"), "City Amex", D("127907"), D("1919"))])
        self.assertEqual((ucb.parts[1].start, ucb.parts[1].on, ucb.parts[1].back_by), (date(2027, 2, 5), date(2027, 2, 8), date(2027, 3, 25)))
        # March: the ৳1,27,907 on City — 99,398 − 1,490.97 = 97,907.03 ≥ 97,907 (and 99,397 gives 97,906.04)
        self.assertEqual((city2.card, city2.due, city2.amount), (self.city, date(2027, 3, 25), D("127907")))
        self.assertEqual(self.steps(city2), [("own", D("30000"), None, 0, 0), ("roll", D("97907"), "UCB", D("99398"), D("1491"))])
        # each bill is smaller by the salary less the cut, until the salary pays it all
        self.assertIsNotNone(p.free_by)
        self.assertLess(p.free_by, date(2028, 1, 1))
        for b in p.bills:
            self.assertEqual(sum((x.amount for x in b.parts), 0), b.amount)
            self.assertEqual(b.short, 0)
        # every taka is accounted for: what was owed + the cuts = the salary put in
        own = sum((x.amount for b in p.bills for x in b.parts if x.kind == "own"), D(0))
        self.assertEqual(own, D("213198") + p.cost)

    def test_the_month_in_short(self):
        self.take_cash()
        p = self.plan()
        dec, jan, feb = p.months[:3]
        own, roll = dec.glance
        self.assertEqual((own.kind, own.amount, [(c.name, a) for c, a in own.bills]), ("own", D("30000"), [("City Amex", D("30000"))]))
        self.assertEqual((roll.kind, roll.card, roll.merchant, roll.charge, roll.amount, roll.cut), ("roll", self.ucb, self.rahim, D("185988"), D("183198"), D("2790")))
        self.assertEqual((roll.start, roll.on, roll.back_by), (date(2026, 12, 20), date(2026, 12, 23), date(2027, 2, 10)))
        self.assertEqual(jan.glance, [])
        self.assertEqual(jan.kept, D("30000"))
        self.assertEqual([g.kind for g in feb.glance], ["own", "roll"])
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "What to do, this month and next")
        self.assertContains(page, "<strong>UCB</strong>: pay Rahim <strong>৳1,85,988</strong> by card", html=False)
        self.assertContains(page, "they pay the City Amex bill ৳1,83,198")
        self.assertContains(page, "Between 20 Dec and 23 Dec")
        self.assertContains(page, "Clear it with the UCB bill by 10 Feb")
        self.assertContains(page, "No bill is due. Your ৳30,000 is kept for the next bills.")
        dash = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(dash, "<strong>UCB</strong>: pay Rahim <strong>৳1,85,988</strong> by card", html=False)

    def test_doing_what_the_plan_says_keeps_the_plan(self):
        self.take_cash()
        before = self.plan()
        # 23 Dec: ৳30,000 of salary to the City bill, and Rahim is paid ৳1,85,988 by UCB — he pays the rest of the City bill
        self.set_today(date(2026, 12, 23))
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="30000")
        self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="185988", fee_rate="1.5", then="bill",
                 then_card=self.city.pk, then_amount="183198")
        self.assertIsNone(sv.card_state(self.city, self.now).to_pay)                      # the City bill is paid in full
        self.assertEqual(sv.merchant_owed(self.rahim, self.now), 0)                       # no 18 paisa left "owing"
        self.assertEqual(CardEntry.objects.get(card=self.ucb, kind=EntryKind.MERCHANT).fee, D("2790.00"))
        after = self.plan()
        # this month's salary is spent already: the plan doesn't count it again
        self.assertEqual((after.months[0].paid, after.months[0].budget), (D("30000"), D("0")))
        # and what's left to do is just what the plan said before
        rest = [(b.card.pk, b.date, b.amount, self.steps(b)) for b in before.bills[1:]]
        self.assertEqual([(b.card.pk, b.date, b.amount, self.steps(b)) for b in after.bills], rest)
        self.assertEqual(after.free_by, before.free_by)
        page = self.client.get(reverse("card_plan"))
        self.assertContains(page, "Already paid to the cards from your own money in December: ৳30,000. It's counted as December's money")

    def test_a_month_with_less_salary(self):
        self.take_cash()
        self.client.post(reverse("card_plan"), {"action": "month", "month": "2027-02", "amount": "10000"})
        p = self.plan()
        ucb = next(b for b in p.bills if b.card == self.ucb)
        self.assertEqual(ucb.own, D("40000"))                    # January's ৳30,000 kept + February's ৳10,000
        self.assertEqual(ucb.rolled, D("145988"))
        self.assertTrue(p.months[2].custom)

    def test_window_waits_for_the_bill_that_frees_the_room(self):
        """EBL is full until its own bill is paid; a step through EBL waits for that payment — never before it."""
        self.take_cash()
        CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, amount=D("190000"), date=date(2026, 12, 1))   # bill of 12 Dec, by 2 Jan
        CardEntry.objects.create(card=self.ucb, kind=EntryKind.SPEND, amount=D("199000"), date=date(2026, 12, 1))   # UCB nearly full
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "200000"})
        p = self.plan()
        for b in p.bills:
            for x in b.parts:
                if x.kind == "roll" and x.after is not None:
                    self.assertEqual(x.after.card, x.card)
                    self.assertGreaterEqual(x.start, x.after.pay_on)


class PaisaTests(CycleBase):
    """The paisa a merchant keeps when they hand back a round amount are their cut — also when the money back or the
    bill they paid is recorded on its own, later."""

    def pay_rahim(self, card, amount):
        self.set_today(date(2026, 12, 1))
        self.add("merchant", card, merchant=self.rahim.pk, amount=amount, fee_rate="1.5", then="later")
        self.set_today(self.today)
        return CardEntry.objects.filter(kind=EntryKind.MERCHANT).latest("id")

    def test_money_back_recorded_later(self):
        e = self.pay_rahim(self.city, "213198")
        self.assertEqual(e.fee, D("3197.97"))
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), D("210000.03"))
        r = self.client.post(reverse("card_return_new"), {"merchant": self.rahim.pk, "wallet": self.bank.pk, "amount": "210000",
                                                          "date": self.today.isoformat()}, follow=True)
        self.assertContains(r, "All settled")
        e.refresh_from_db()
        self.assertEqual(e.fee, D("3198.00"))
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), 0)
        self.assertEqual(sv.card_state(self.city, self.today).available, D("86802"))    # the card owes the same

    def test_bill_they_paid_recorded_later(self):
        e = self.pay_rahim(self.ucb, "185988")
        self.assertEqual(e.fee, D("2789.82"))
        self.add("pay", self.city, source="merchant", merchant=self.rahim.pk, amount="183198")
        e.refresh_from_db()
        self.assertEqual(e.fee, D("2790.00"))                                           # = the plan's cut
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), 0)

    def test_a_taka_or_more_is_still_owed(self):
        self.pay_rahim(self.city, "213198")
        self.client.post(reverse("card_return_new"), {"merchant": self.rahim.pk, "wallet": self.bank.pk, "amount": "209999",
                                                      "date": self.today.isoformat()})
        self.assertEqual(sv.merchant_owed(self.rahim, self.today), D("1.03"))
        self.assertEqual(CardEntry.objects.get(kind=EntryKind.MERCHANT).fee, D("3197.97"))
