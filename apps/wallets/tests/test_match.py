"""Matching a wallet's records with its app or statement (wallets/match.py): ticks for today, what differs, where it may be."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.expense.models import Expense, ExpenseCategory
from apps.wallets import services
from apps.wallets.models import Adjustment, Transfer, Wallet

User = get_user_model()


class MatchTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw12345!")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        old = self.today - timedelta(days=200)
        self.bkash = Wallet.objects.create(user=self.me, name="bKash", kind="mobile", opening_balance=D(10000), opening_date=old)
        self.cash = Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(1000), opening_date=old)
        self.food = ExpenseCategory.objects.create(user=self.me, name="Food")
        self.url = reverse("wallet_match", args=[self.bkash.pk])

    def spend(self, amount, note="", days=1, wallet=None):
        return Expense.objects.create(user=self.me, category=self.food, amount=D(amount), note=note, wallet=wallet or self.bkash, date=self.today - timedelta(days=days))

    def refs(self):
        return [m.ref for m in services.history(self.bkash)[0]]

    def send(self, bank, seen=(), shown=None, url=None, hx=True):
        return self.client.post(url or self.url, {"bank": bank, "seen": seen, "shown": self.refs() if shown is None else shown},
                                headers={"HX-Request": "true"} if hx else {})

    def ref(self, e):
        return f"expense.expense:{e.pk}"

    def test_every_record_has_a_name_of_its_own(self):
        self.spend(100)
        self.spend(100)
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.cash, amount=D(500), fee=D(9), date=self.today)
        refs = [m.ref for m in services.movements(self.me)]
        self.assertEqual(len(refs), 4)
        self.assertEqual(len(set(refs)), 4)
        self.assertTrue(all(refs))

    def test_the_page_lists_what_is_in_the_days_picked(self):
        self.spend(100, "Lunch")
        self.spend(200, "Long ago", days=60)
        r = self.client.get(self.url)
        self.assertContains(r, "Lunch")
        self.assertNotContains(r, "Long ago")
        self.assertContains(self.client.get(self.url + "?days=90"), "Long ago")
        self.assertEqual(self.client.get(self.url + "?days=rubbish").status_code, 200)

    def test_the_one_that_explains_it_is_said(self):
        self.spend(350, "Lunch")
        self.spend(120, "Rickshaw")
        r = self.send("9880")                                    # the app says 9,530; without the lunch it would match
        self.assertContains(r, "350 more")
        self.assertContains(r, "Food, ")
        self.assertContains(r, "is exactly the difference")

    def test_what_is_left_unticked_is_found(self):
        a, b, c = self.spend(350), self.spend(120), self.spend(80)
        r = self.send("9650", seen=[self.ref(a)])                 # b and c never went through
        self.assertContains(r, "Found: the 2 you didn't tick are exactly the difference.")
        self.assertTrue(b and c)

    def test_ticks_stay_for_today_and_nothing_is_saved_with_the_money(self):
        a = self.spend(350, "Lunch")
        self.send("9000", seen=[self.ref(a)])
        r = self.client.get(self.url)
        self.assertContains(r, f'value="{self.ref(a)}" checked')
        self.assertContains(r, 'value="9000"')
        box = self.client.session["wallet_match"]
        self.assertEqual(box[str(self.bkash.pk)]["ticks"], [self.ref(a)])
        s = self.client.session
        box[str(self.bkash.pk)]["day"] = "2020-01-01"
        s["wallet_match"] = box
        s.save()
        self.assertNotContains(self.client.get(self.url), f'value="{self.ref(a)}" checked')
        self.assertFalse(Adjustment.objects.exists())

    def test_ticks_of_other_days_and_made_up_ones(self):
        a, old = self.spend(350), self.spend(100, days=60)
        self.send("", seen=[self.ref(old)], url=self.url + "?days=90")
        self.send("", seen=[self.ref(a), "nonsense"], shown=[self.ref(a), "nonsense"])
        self.assertEqual(self.client.session["wallet_match"][str(self.bkash.pk)]["ticks"], sorted([self.ref(a), self.ref(old)]))

    def test_matching_counts_as_checked(self):
        Wallet.objects.filter(pk=self.bkash.pk).update(checked_on=self.today - timedelta(days=5))
        self.spend(350, "Lunch")
        self.assertContains(self.client.get(self.url), "the last check")
        self.assertContains(self.send("9650"), "It matches.")
        self.bkash.refresh_from_db()
        self.assertEqual(self.bkash.checked_on, self.today)
        self.assertContains(self.client.get(self.url), "the last check")          # the same days as before, all of today

    def test_a_forgotten_charge(self):
        Transfer.objects.create(user=self.me, from_wallet=self.bkash, to_wallet=self.cash, amount=D(2000), date=self.today)
        r = self.send("7963")                                    # 8,000 less 37, which is 1.85% of 2,000
        self.assertContains(r, "1.85% of ৳2,000")
        self.assertContains(self.send("7995"), "Sending money often costs ৳5.")

    def test_all_ticked_offers_to_write_it_down_or_correct_it(self):
        a = self.spend(350)
        r = self.send("9400", seen=[self.ref(a)])
        self.assertContains(r, "went out that isn")
        self.assertContains(r, f"?wallet={self.bkash.pk}&amp;amount=250.00&amp;next=")
        r = self.client.post(reverse("wallet_correct", args=[self.bkash.pk]), {"actual": "9400", "note": "Matched", "next": self.url})
        self.assertRedirects(r, self.url)
        self.assertEqual(services.balances(self.me)[self.bkash.pk], D(9400))

    def test_the_expense_form_starts_filled_in_and_comes_back(self):
        url = reverse("expense_create") + f"?wallet={self.bkash.pk}&amount=250.00&next={self.url}"
        r = self.client.get(url)
        self.assertContains(r, 'value="250.00"')
        self.assertContains(r, f'href="{self.url}"')
        r = self.client.post(url, {"category": self.food.pk, "amount": "250", "date": self.today.isoformat(), "wallet": self.bkash.pk, "note": "", "paid_with": "wallet"})
        self.assertRedirects(r, self.url)
        self.assertRedirects(self.client.get(url.replace(self.url, "https://evil.example/")) and self.client.post(
            reverse("expense_create") + "?next=https://evil.example/", {"category": self.food.pk, "amount": "1", "date": self.today.isoformat(), "paid_with": "wallet"}),
            reverse("expense_list"))

    def test_not_an_amount(self):
        self.assertContains(self.send("abc"), "isn't an amount")
        self.assertRedirects(self.send("abc", hx=False), self.url + "?days=30")

    def test_corrections_are_not_ticked(self):
        Adjustment.objects.create(wallet=self.bkash, amount=D(-50), date=self.today, note="Checked")
        r = self.client.get(self.url)
        self.assertContains(r, "1 correction in these days")
        self.assertNotContains(r, 'name="seen"')

    def test_someone_elses_wallet(self):
        other = Wallet.objects.create(user=User.objects.create_user("you", password="pw12345!"), name="Theirs")
        self.assertEqual(self.client.get(reverse("wallet_match", args=[other.pk])).status_code, 404)

    def test_which_wallet(self):
        r = self.client.get(reverse("wallet_match_start"))
        self.assertContains(r, "bKash")
        self.assertContains(r, "Cash")
        self.cash.delete()
        self.assertContains(self.client.get(reverse("wallet_match_start")), "The balance it shows now")

    def test_links_to_it(self):
        self.spend(10)
        self.assertContains(self.client.get(reverse("wallet_detail", args=[self.bkash.pk])), self.url)
        self.assertContains(self.client.get(reverse("wallet_check")), f"{self.url}?bank=")
