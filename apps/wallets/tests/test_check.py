"""Check your balances (wallets/check.py): one page for every wallet and card."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.cards.models import Card, CardEntry
from apps.expense.models import Expense
from apps.notifications import sources
from apps.trash.models import DeletedItem
from apps.wallets import check, services
from apps.wallets.models import Adjustment, Wallet

User = get_user_model()


class CheckTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.today = date.today()
        old = self.today - timedelta(days=60)
        self.cash = Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(1000), opening_date=old)
        self.bank = Wallet.objects.create(user=self.me, name="City Bank", kind="bank", opening_balance=D(50000), opening_date=old)
        self.gone = Wallet.objects.create(user=self.me, name="Old box", opening_balance=D(5), opening_date=old, is_active=False)
        self.card = Card.objects.create(user=self.me, name="EBL Visa", limit=D(100000), statement_day=5, due_day=20)
        CardEntry.objects.create(card=self.card, kind="spend", amount=D(3000), date=self.today - timedelta(days=2))
        self.url = reverse("wallet_check")

    def key(self, thing):
        return ("c" if isinstance(thing, Card) else "w") + str(thing.pk)

    def test_every_wallet_and_card_in_use_is_there(self):
        r = self.client.get(self.url)
        for text in ("Cash", "City Bank", "EBL Visa", "The app says ৳1,000", "The app says you owe ৳3,000", "never checked"):
            self.assertContains(r, text)
        self.assertNotContains(r, "Old box")

    def test_only_what_is_typed_is_put_right(self):
        r = self.client.post(self.url, {self.key(self.cash): "940", self.key(self.card): "3150.50", self.key(self.bank): ""}, follow=True)
        self.assertContains(r, "2 checked.")
        self.assertContains(r, "checked today", 2)
        self.assertEqual(services.balances(self.me)[self.cash.pk], D(940))
        self.assertEqual(services.balances(self.me)[self.bank.pk], D(50000))
        fix = CardEntry.objects.get(kind="adjust")
        self.assertEqual((fix.card, fix.amount), (self.card, D("150.50")))
        self.bank.refresh_from_db()
        self.assertIsNone(self.bank.checked_on)

    def test_a_card_over_its_limit_is_said_at_once(self):
        r = self.client.post(self.url, {self.key(self.card): "101500"}, follow=True)
        self.assertContains(r, "over its limit")
        self.assertContains(self.client.get(reverse("card_detail", args=[self.card.pk])), "Last matched to the real thing")

    def test_the_same_is_a_check_too_and_changes_nothing(self):
        r = self.client.post(self.url, {self.key(self.cash): "1000", self.key(self.card): "3000"}, follow=True)
        self.assertContains(r, "All of it matches")
        self.assertFalse(Adjustment.objects.exists() or CardEntry.objects.filter(kind="adjust").exists())
        self.cash.refresh_from_db()
        self.assertEqual(self.cash.checked_on, self.today)

    def test_nothing_typed_or_a_wrong_number_saves_nothing(self):
        self.assertContains(self.client.post(self.url, {}, follow=True), "Type what at least one of them shows")
        r = self.client.post(self.url, {self.key(self.cash): "abc", self.key(self.bank): "1"})
        self.assertContains(r, "Enter a number.")
        self.assertFalse(Adjustment.objects.exists())

    def test_someone_elses_is_left_alone(self):
        other = User.objects.create_user("them", password="pw12345!")
        theirs = Wallet.objects.create(user=other, name="Theirs", opening_balance=D(7))
        self.client.post(self.url, {self.key(theirs): "0", self.key(self.cash): "1000"})
        theirs.refresh_from_db()
        self.assertIsNone(theirs.checked_on)
        self.assertFalse(Adjustment.objects.exists())

    def test_its_own_page_counts_as_a_check(self):
        self.client.post(reverse("wallet_correct", args=[self.cash.pk]), {"actual": "1000"})
        self.client.post(reverse("card_correct", args=[self.card.pk]), {"actual": "3000"})
        self.cash.refresh_from_db(); self.card.refresh_from_db()
        self.assertEqual((self.cash.checked_on, self.card.checked_on), (self.today, self.today))

    def test_a_correction_can_be_removed_and_brought_back(self):
        a = Adjustment.objects.create(wallet=self.cash, amount=D(-60))
        url = reverse("wallet_adjustment_delete", args=[a.pk])
        self.assertContains(self.client.get(reverse("wallet_detail", args=[self.cash.pk])), url)
        self.client.post(url)
        self.assertEqual(services.balances(self.me)[self.cash.pk], D(1000))
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        self.assertEqual(services.balances(self.me)[self.cash.pk], D(940))
        other = User.objects.create_user("them", password="pw12345!")
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("wallet_adjustment_delete", args=[Adjustment.objects.get().pk])).status_code, 404)

    def test_the_bell_asks_after_a_while(self):
        s = ServerSettings.current()
        s.balance_check_days = 30
        self.assertEqual(sources.balances(self.me, self.today, s), [])                       # added today: not yet
        self.assertEqual(len(sources.balances(self.me, self.today + timedelta(days=30), s)), 1)
        Wallet.objects.filter(pk=self.cash.pk).update(checked_on=self.today + timedelta(days=10))
        self.assertEqual(sources.balances(self.me, self.today + timedelta(days=30), s), [])
        self.assertIn("40", sources.balances(self.me, self.today + timedelta(days=50), s)[0][3])
        s.balance_check_days = 0
        self.assertEqual(sources.balances(self.me, self.today + timedelta(days=500), s), [])

    def test_nothing_to_check(self):
        other = User.objects.create_user("them", password="pw12345!")
        self.client.force_login(other)
        self.assertContains(self.client.get(self.url), "Nothing to check yet")
        self.assertEqual(check.last_checked(other), None)


class SoonerTests(TestCase):
    """Corrected in two of its last three checks: asked about after half of the days."""

    def setUp(self):
        self.me = User.objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.today = date.today()
        self.s = ServerSettings.current()
        self.s.balance_check_days = 30
        self.s.save()
        self.bkash = self.wallet("bKash", ("-40", "0", "-55"))
        self.cash = self.wallet("Cash", ("0", "0", "-300"))

    def wallet(self, name, fixes, ago=15):
        return Wallet.objects.create(user=self.me, name=name, opening_balance=D(100), checked_on=self.today - timedelta(days=ago), match_log=[
            {"day": (self.today - timedelta(days=ago + 30 * i)).isoformat(), "balance": "100.00", "fixed": f} for i, f in enumerate(fixes)])

    def test_only_the_one_that_is_often_wrong(self):
        self.assertEqual(check.sooner(self.me, self.today, 30), [self.bkash])
        self.assertEqual(check.sooner(self.me, self.today - timedelta(days=1), 30), [])
        self.assertEqual(check.sooner(self.me, self.today, 0), [])
        Wallet.objects.filter(pk=self.bkash.pk).update(is_active=False)
        self.assertEqual(check.sooner(self.me, self.today, 30), [])

    def test_cents_and_older_ones_dont_count(self):
        self.wallet("Nagad", ("0.40", "-0.90", "-55"))
        self.wallet("Rocket", ("0", "0", "-70", "-80", "-90"))
        self.assertEqual(check.sooner(self.me, self.today, 30), [self.bkash])

    def test_the_bell_says_it_and_the_whole_check_comes_first(self):
        (n,) = sources.balances(self.me, self.today, self.s)
        self.assertEqual(n[2], "bKash: check it a bit sooner")
        self.assertEqual(sources.balances(self.me, self.today + timedelta(days=1), self.s)[0][5], n[5])           # the same key: said once
        later = self.today + timedelta(days=15)
        self.assertEqual(sources.balances(self.me, later, self.s)[0][2], "Do your balances still match?")

    def test_the_page_says_how_often(self):
        r = self.client.get(reverse("wallet_check"))
        self.assertContains(r, "Corrected in most of its last checks: look at it every 15 days.", 1)
        self.assertContains(self.client.get(reverse("week")), "bKash: check it a bit sooner")
