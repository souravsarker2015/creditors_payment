"""Own money the plan told you to keep is still there next month (plan.kept_from_before), and a month you set yourself isn't
counted again once it's paid. The cards and sums are test_plan_cycle's: City ৳2,13,198 by 25 Dec, ৳30,000 a month."""
from datetime import date
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import ai
from .. import plan as pl
from ..models import CardEntry, EntryKind
from ..views import _spare
from .test_plan_cycle import CycleBase

DEC, JAN, FEB = date(2026, 12, 23), date(2027, 1, 31), date(2027, 2, 1)


class KeptTests(CycleBase):
    def setUp(self):
        super().setUp()
        self.take_cash()
        self.set_today(DEC)
        self.add("pay", self.city, source="wallet", wallet=self.bank.pk, route="direct", amount="30000")
        self.add("merchant", self.ucb, merchant=self.rahim.pk, amount="185988", fee_rate="1.5", then="bill",
                 then_card=self.city.pk, then_amount="183198")

    def post(self, **data):
        return self.client.post(reverse("card_plan"), data, follow=True)

    def first(self):
        p = self.plan()
        b = p.bills[0]
        return (b.card, b.own, b.rolled), p.months[0]

    def test_the_first_of_the_month_forgets_nothing(self):
        self.set_today(JAN)
        before = self.plan()
        self.set_today(FEB)
        after = self.plan()
        # January's ৳30,000 (no bill) and February's: UCB's ৳1,85,988 = 60,000 + 1,25,988 through City
        for p in (before, after):
            self.assertEqual((p.bills[0].own, p.bills[0].rolled, p.free_by, p.cost), (D(60000), D(125988), before.free_by, before.cost))
        self.assertEqual((after.months[0].kept_before, after.months[0].budget), (D(30000), D(30000)))
        self.assertContains(self.client.get(reverse("card_plan")), "The plan counts ৳30,000 you kept from the months before. Is it still there?")
        self.assertIn("plus ৳30,000 kept from the months before", ai.facts(ai.context(self.me, self.now)))
        self.assertEqual(pl.pace(after, FEB).meant, D(60000))

    def test_its_gone(self):
        self.set_today(FEB)
        r = self.post(action="kept", amount="0")
        self.assertContains(r, "nothing kept from before")
        self.assertContains(r, "Money kept from before?")
        self.assertEqual(self.first()[0], (self.ucb, D(30000), D(155988)))
        self.post(action="kept", amount="12,500")
        self.assertEqual(self.first()[0], (self.ucb, D(42500), D(143488)))
        self.assertContains(self.post(action="kept", amount="abc"), "Enter an amount in taka")
        self.assertEqual(self.first()[0][1], D(42500))

    def test_a_new_monthly_amount_changes_only_from_now_on(self):
        self.set_today(FEB)
        self.post(action="monthly", amount="50000")
        self.assertEqual(self.first()[0], (self.ucb, D(80000), D(105988)))          # ৳30,000 kept in January, not ৳50,000
        self.set_today(date(2027, 2, 8))
        self.add("pay", self.ucb, source="wallet", wallet=self.bank.pk, route="direct", amount="80000")
        m = self.plan().months[0]
        self.assertEqual((m.paid, m.budget, m.kept_before), (D(50000), 0, 0))         # February's ৳50,000, and the ৳30,000 kept

    def test_a_month_you_set_is_counted_once(self):
        """February set to ৳20,000 beforehand, then paid: nothing more of it is there to put in."""
        self.post(action="month", month="2027-02", amount="20000")
        self.set_today(date(2027, 2, 8))
        self.assertEqual(self.first()[0][1], D(50000))
        self.add("pay", self.ucb, source="wallet", wallet=self.bank.pk, route="direct", amount="50000")
        (_c, own, _r), m = self.first()
        self.assertEqual((own, m.budget, m.paid, m.kept_before), (0, 0, D(20000), 0))
        # "still to put in": ৳5,000 more this month, on top of what's paid
        self.post(action="month", month="2027-02", amount="5000")
        (_c, own, _r), m = self.first()
        self.assertEqual((own, m.budget, m.whole), (D(5000), D(5000), D(55000)))
        self.set_today(date(2027, 3, 1))
        self.assertEqual(self.plan().months[0].kept_before, D(5000))                 # said but not paid: still there

    def test_nothing_owed_nothing_kept(self):
        """All clear at the end of a month: what's left of the salary is yours — a purchase later starts from nothing."""
        self.set_today(date(2027, 1, 25))
        self.add("pay", self.ucb, source="wallet", wallet=self.bank.pk, route="direct", amount="185988")
        self.set_today(date(2027, 6, 10))
        CardEntry.objects.create(card=self.ebl, kind=EntryKind.SPEND, amount=D(75000), date=date(2027, 6, 5))
        p = self.plan()
        self.assertEqual((p.months[0].kept_before, p.bills[0].amount), (0, D(75000)))

    def test_never_more_kept_than_owed(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={"monthly": "300000"})
        self.set_today(FEB)
        self.assertEqual(self.plan().months[0].kept_before, D(185988))

    def test_a_plan_never_saved_keeps_nothing(self):
        UserProfile.objects.filter(user=self.me).update(card_plan={})
        self.set_today(FEB)
        self.assertEqual(self.plan().months[0].kept_before, 0)
        for bad in ({"monthly": "x"}, {"monthly": "30000", "kept": {"month": "soon", "amount": "1"}}, {"monthly": "30000", "kept": {"month": "2027-01", "amount": "?"}}):
            UserProfile.objects.filter(user=self.me).update(card_plan=bad)
            self.assertEqual(self.client.get(reverse("card_plan")).status_code, 200)

    def test_spare_money_is_what_the_plan_doesnt_count_on(self):
        self.set_today(FEB)
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=0)
        setup = pl.prepare(self.me, FEB)
        plan = pl.simulate(setup, D(30000))
        self.assertEqual(_spare(setup, plan, D(100000), FEB), D(40000))               # less ৳30,000 kept and ৳30,000 of February
        self.assertEqual(_spare(setup, plan, D(50000), FEB), 0)
