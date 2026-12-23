"""Auto-debit (Card.auto_pay): the bank takes the bill from an account by itself on the pay-by day. The reminders say
so, warn when the account holds too little (with "Move money to …"), and after the day offer to record the payment."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.wallets.models import Wallet

from .. import alerts as al
from ..models import Card, CardEntry


class AutoPayTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", "x-long-pass-1")
        self.client.force_login(self.me)
        self.bank = Wallet.objects.create(user=self.me, name="DBBL Savings", kind="bank", opening_balance=D("50000"),
                                          opening_date=date(2026, 1, 1))
        self.card = Card.objects.create(user=self.me, name="City Visa", limit=D("200000"), statement_day=5, due_day=20,
                                        opening_date=date(2026, 1, 1), auto_pay="full", auto_pay_wallet=self.bank)
        CardEntry.objects.create(card=self.card, kind="spend", amount=D("30000"), date=date(2026, 11, 20))

    def bill_alerts(self, day):
        return [a for a in al.build(self.me, day) if a.key.startswith(f"bill:{self.card.pk}:")]

    def test_the_whole_bill_with_enough_there_is_only_a_note(self):
        [a] = [a for a in self.bill_alerts(date(2026, 12, 19)) if not a.key.endswith(":new")]
        self.assertIn("The bank takes ৳30,000 from DBBL Savings by itself", a.text)
        self.assertEqual(a.level, "info")

    def test_too_little_in_the_account_is_a_warning_with_move_money(self):
        Wallet.objects.filter(pk=self.bank.pk).update(opening_balance=D("10000"))
        early = self.bill_alerts(date(2026, 12, 6))
        short = next(a for a in early if a.key.endswith(":autopay-short"))
        self.assertIn("keep ৳30,000 in DBBL Savings", short.title)
        self.assertIn("৳20,000 short", short.text)
        self.assertIn(f"to={self.bank.pk}", short.action_url)
        self.assertIn("amount=20000", short.action_url)
        late = next(a for a in self.bill_alerts(date(2026, 12, 19)) if not a.key.endswith((":new", ":autopay-short")))
        self.assertIn("put ৳20,000 more there", late.text)
        self.assertNotEqual(late.level, "info")

    def test_only_the_minimum_says_to_pay_the_rest(self):
        Card.objects.filter(pk=self.card.pk).update(auto_pay="min")
        [a] = [a for a in self.bill_alerts(date(2026, 12, 19)) if not a.key.endswith(":new")]
        self.assertIn("That's only the minimum", a.text)

    def test_after_the_day_record_the_banks_payment(self):
        [a] = [a for a in self.bill_alerts(date(2026, 12, 22)) if a.key.endswith(":missed")]
        self.assertIn("If the bank took it from DBBL Savings", a.text)
        self.assertIn(f"wallet={self.bank.pk}", a.action_url)
        page = self.client.get(a.action_url)
        self.assertEqual(page.status_code, 200)

    def test_without_auto_debit_nothing_changes(self):
        Card.objects.filter(pk=self.card.pk).update(auto_pay="", auto_pay_wallet=None)
        texts = " ".join(a.text for a in self.bill_alerts(date(2026, 12, 19)))
        self.assertNotIn("auto-debit", texts)

    def test_the_form_needs_the_account_and_the_page_shows_it(self):
        data = {"name": "City Visa", "limit": "200000", "statement_day": "5", "due_day": "20", "bill_covers": "before",
                "opening_balance": "0", "opening_date": "2026-01-01", "color": "blue", "use_alerts": "on", "auto_pay": "full"}
        r = self.client.post(reverse("card_edit", args=[self.card.pk]), data)
        self.assertContains(r, "Pick the account the bank takes it from.")
        data["auto_pay_wallet"] = str(self.bank.pk)
        self.assertEqual(self.client.post(reverse("card_edit", args=[self.card.pk]), data).status_code, 302)
        page = self.client.get(reverse("card_detail", args=[self.card.pk]) + "?tab=details")
        self.assertContains(page, "Whole bill, from DBBL Savings")

    def test_move_money_opens_the_transfer_filled_in(self):
        page = self.client.get(reverse("wallet_transfer") + f"?to={self.bank.pk}&amount=20000")
        self.assertEqual(page.context["form"].initial["to_wallet"], str(self.bank.pk))
        self.assertEqual(page.context["form"].initial["amount"], D("20000.00"))
