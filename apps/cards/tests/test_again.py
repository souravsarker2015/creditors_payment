"""The same as before (again.py): what's recorded again and again, one tap to fill the form in — and a late bill your own wallets can pay."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.urls import reverse

from apps.wallets.models import Wallet

from .. import again
from ..models import Card, CardEntry, CardRepeat, Merchant
from .test_merchants import Base


class SameTests(Base):
    def ago(self, days):
        return self.today - timedelta(days=days)

    def same(self, kind="merchant", card=None):
        return [(s.entry.card.name, s.what, s.entry.amount, s.times) for s in again.same(self.me, kind, self.today, card)]

    def test_the_most_often_first_then_the_latest(self):
        for d in (1, 2, 5):
            self.qr(self.ucb, "20000", day=self.ago(d))
        self.qr(self.ebl, "8000", day=self.ago(1))
        self.qr(self.ebl, "9000", day=self.ago(3))
        self.assertEqual(self.same(), [("UCB", "Rahim Store", D(20000), 3), ("EBL", "Rahim Store", D(8000), 1), ("EBL", "Rahim Store", D(9000), 1)])
        self.assertEqual([x[2] for x in self.same(card=self.ebl)], [D(8000), D(9000)])

    def test_one_tap_fills_the_form(self):
        self.qr(self.ucb, "20000", day=self.ago(1))
        page = self.client.get(reverse("card_entry_new", args=["merchant"]))
        self.assertContains(page, "The same as before?")
        url = page.context["same"][0].url
        self.assertContains(page, f'href="{url}"')
        form = self.client.get(url)
        self.assertEqual((form.context["guide"]["card"], form.context["guide"]["merchant"], form.context["guide"]["amount"]), (str(self.ucb.pk), str(self.shop.pk), "20000.00"))
        self.assertEqual(form.context["form"]["date"].value(), self.today)
        self.assertContains(form, 'aria-current="true"')
        self.assertEqual(CardEntry.objects.count(), 1)                # nothing's saved by the tap

    def test_a_payment_with_no_percent_gets_the_agreed_cut(self):
        e = self.qr(self.ucb, "20000", day=self.ago(1))
        CardEntry.objects.filter(pk=e.pk).update(fee_rate=None)
        self.assertEqual(self.client.get(reverse("card_entry_new", args=["merchant"]) + f"?copy={e.pk}").context["guide"]["rate"], "1.50")

    def test_not_what_cant_be_done_again(self):
        gone = Merchant.objects.create(user=self.me, name="Gone", is_active=False)
        self.qr(self.ucb, "100", merchant=gone)
        self.qr(self.ucb, "200", day=self.ago(again.DAYS + 1))
        old = Card.objects.create(user=self.me, name="Old", limit=D(1000), statement_day=1, due_day=20, is_active=False)
        self.qr(old, "300")
        rep = CardRepeat.objects.create(card=self.ucb, name="Netflix", amount=D(500), day=1)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(500), note="Netflix", repeat=rep, date=self.today)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(70), date=self.today)
        other = User.objects.create_user("other", password="x")
        theirs = Card.objects.create(user=other, name="Theirs", limit=D(1000), statement_day=1, due_day=20)
        CardEntry.objects.create(card=theirs, kind="spend", amount=D(900), note="Shoes", date=self.today)
        self.assertEqual((self.same(), self.same("spend"), self.same("pay")), ([], [], []))
        self.assertNotContains(self.client.get(reverse("card_entry_new", args=["merchant"])), "The same as before?")

    def test_not_over_a_form_that_came_filled_in(self):
        self.qr(self.ucb, "20000", day=self.ago(1))
        self.assertEqual(self.client.get(reverse("card_entry_new", args=["merchant"]) + "?amount=500").context["same"], [])

    def test_a_purchase_is_known_by_its_note(self):
        for note in ("Shwapno", " shwapno "):
            CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(840), note=note, date=self.today)
        self.assertEqual([x[3] for x in self.same("spend")], [2])


class OwnMoneyTests(Base):
    def setUp(self):
        super().setUp()
        Card.objects.filter(pk=self.ebl.pk).update(is_active=False)
        due = self.today - timedelta(days=5)                    # a pay-by day a few days ago, whatever today is
        Card.objects.filter(pk=self.ucb.pk).update(due_day=due.day, statement_day=(due - timedelta(days=18)).day)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(9000), note="TV", date=self.today - timedelta(days=45))

    def test_said_when_your_wallets_can_pay_the_late_bill(self):
        url = reverse("card_today")
        self.assertNotContains(self.client.get(url), "in your own wallets")
        Wallet.objects.filter(pk=self.cash.pk).update(opening_balance=D(20000))
        r = self.client.get(url)
        self.assertEqual(r.context["first"][1].kind, "short")          # (no merchant can carry it either)
        self.assertContains(r, "You have ৳20,000 in your own wallets. The late bills need ৳9,000.")


class MonthsTests(Base):
    def test_a_month_gone_by_can_be_looked_at(self):
        first = self.today.replace(day=1)
        last = first - timedelta(days=1)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(700), date=last)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D(300), date=last.replace(day=1) - timedelta(days=1))
        url = reverse("card_categories")
        page = self.client.get(url, {"month": f"{last:%Y-%m}"})
        t = page.context["t"]
        self.assertEqual((t.start, t.upto, t.now, t.before, t.whole), (last.replace(day=1), last, D(700), D(300), True))
        self.assertContains(page, "the month before")
        self.assertContains(self.client.get(url), f"?month={last:%Y-%m}")
        self.assertEqual(self.client.get(url, {"month": f"{self.today + timedelta(days=70):%Y-%m}"}).context["t"].whole, False)

    def test_odd_months(self):
        for month in ("1-1", "0-0", "abc", "9999-12", "2026-13"):
            for name in ("card_categories", "card_summary"):
                self.assertEqual(self.client.get(reverse(name), {"month": month}).status_code, 200, (name, month))
