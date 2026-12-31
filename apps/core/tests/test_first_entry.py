"""Adding a creditor, a debtor or a shop with the amount in one go (first_entry.py), what's said after an entry, and the old due date."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.shops.models import Shop, Transaction as ST
from apps.wallets import services as wallets
from apps.wallets.models import Wallet

ALL = (("creditor", Creditor, "BORROW", "REPAY"), ("debtor", Debtor, "LEND", "RECEIVE"), ("shop", Shop, "PURCHASE", "PAYMENT"))


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        self.today = timezone.localdate()

    def add(self, key, query="", follow=True, **data):
        page = self.client.get(reverse(f"{key}_create"))
        category = page.context["form"]["category"].value() or page.context["form"].fields["category"].queryset.first().pk
        return self.client.post(reverse(f"{key}_create") + query, {"name": "Karim", "category": category, **data}, follow=follow)


class FirstAmountTests(Base):
    def test_the_amount_is_written_down_with_them(self):
        day = self.today - timedelta(days=9)
        for key, model, kind, _back in ALL:
            with self.subTest(key):
                r = self.add(key, first_amount="5000", first_date=day.isoformat())
                person = model.objects.get(name="Karim")
                t = person.transactions.get()
                self.assertEqual((t.transaction_type, t.amount, t.date, t.wallet, person.remaining), (kind, 5000, day, None, 5000))
                self.assertRedirects(r, reverse(f"{key}_detail", args=[person.pk]))
                self.assertContains(r, "৳5,000")
                self.assertEqual(len(r.context["messages"]), 1)

    def test_without_an_amount_as_before(self):
        for key, model, _kind, _back in ALL:
            with self.subTest(key):
                r = self.add(key, first_date=self.today.isoformat())
                self.assertFalse(model.objects.get(name="Karim").transactions.exists())
                self.assertContains(r, "added successfully")

    def test_no_day_means_today(self):
        self.add("creditor", first_amount="10")
        self.assertEqual(CT.objects.get().date, self.today)

    def test_a_wallet_follows(self):
        cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=self.today - timedelta(days=30), opening_balance=D(1000))
        self.add("creditor", first_amount="500", first_wallet=cash.pk)
        self.assertEqual(wallets.balances(self.me)[cash.pk], 1500)
        self.add("debtor", first_amount="200", first_wallet=cash.pk)
        self.assertEqual(wallets.balances(self.me)[cash.pk], 1300)
        self.assertNotIn("first_wallet", self.client.get(reverse("shop_create")).context["form"].fields)

    def test_not_someone_elses_wallet(self):
        w = Wallet.objects.create(user=User.objects.create_user("x", password="pw-12345!"), name="Cash", kind="cash", opening_date=self.today)
        Wallet.objects.create(user=self.me, name="Mine", kind="cash", opening_date=self.today)
        r = self.add("creditor", first_amount="500", first_wallet=w.pk)
        self.assertIn("first_wallet", r.context["form"].errors)
        self.assertFalse(Creditor.objects.exists())

    def test_a_bad_amount_saves_nobody(self):
        for bad in ("0", "-5", "abc"):
            r = self.add("creditor", first_amount=bad)
            self.assertIn("first_amount", r.context["form"].errors)
        self.assertFalse(Creditor.objects.exists())

    def test_came_to_write_a_repayment(self):
        """From "I paid back" with someone new: their first amount, then the repayment form."""
        r = self.add("creditor", "?record=REPAY", follow=False, first_amount="5000")
        self.assertIn("record=REPAY", r.url)
        r = self.client.post(reverse("creditor_create") + "?record=BORROW", {"name": "Salam", "category": Creditor.objects.get().category_id, "first_amount": "70"})
        self.assertEqual(r.url, reverse("creditor_detail", args=[Creditor.objects.get(name="Salam").pk]))        # written already

    def test_changing_someone_has_no_first_amount(self):
        for key, model, _kind, _back in ALL:
            with self.subTest(key):
                self.add(key)
                page = self.client.get(reverse(f"{key}_edit", args=[model.objects.get().pk]))
                self.assertFalse([n for n in page.context["form"].fields if n.startswith("first_")])
                self.assertNotContains(page, 'name="first_amount"')

    def test_every_field_is_on_the_page_once(self):
        for key, *_x in ALL:
            with self.subTest(key):
                page = self.client.get(reverse(f"{key}_create"))
                html = page.content.decode()
                for n in page.context["form"].fields:
                    self.assertGreaterEqual(html.count(f'name="{n}"'), 1, n)


class EntryFormTests(Base):
    def test_changing_an_entry_shows_its_own_fields(self):
        """The same template as the person's form, with none of its parts."""
        for key, _model, _kind, _back in ALL:
            with self.subTest(key):
                self.add(key, first_amount="5000")
                tx = {"creditor": CT, "debtor": DT, "shop": ST}[key].objects.get()
                url = reverse({"creditor": "transaction_edit", "debtor": "debtor_transaction_edit", "shop": "shop_transaction_edit"}[key], args=[tx.pk])
                page = self.client.get(url)
                for n in page.context["form"].fields:
                    self.assertContains(page, f'name="{n}"')
                self.assertNotContains(page, 'id="more"')
                self.client.post(url, {"transaction_type": tx.transaction_type, "amount": "4000", "date": tx.date.isoformat()})
                tx.refresh_from_db()
                self.assertEqual(tx.amount, 4000)


class SaidTests(Base):
    def write(self, key, person, kind, amount, day=None):
        return self.client.post(reverse(f"{key}_detail", args=[person.pk]), {"transaction_type": kind, "amount": amount, "date": (day or self.today).isoformat()}, follow=True)

    def test_whats_left_is_said(self):
        for key, model, out, back in ALL:
            with self.subTest(key):
                p = model.objects.create(user=self.me, name="Karim")
                self.assertContains(self.write(key, p, out, "1000"), "৳1,000 now.")
                self.assertContains(self.write(key, p, back, "400"), "still owe")
                r = self.write(key, p, back, "600")
                self.assertTrue(any(w in r.content.decode() for w in ("Well done!", "All settled!")))

    def test_a_new_debt_after_all_was_settled_takes_the_old_day_off(self):
        old = self.today - timedelta(days=20)
        for key, model, out, back in ALL:
            with self.subTest(key):
                p = model.objects.create(user=self.me, name="Karim", due_date=old)
                self.write(key, p, out, "1000", self.today - timedelta(days=40))
                p.refresh_from_db()
                self.assertEqual(p.due_date, old)                  # that debt's own day
                self.write(key, p, back, "1000", self.today - timedelta(days=21))
                self.assertContains(self.write(key, p, out, "300"), "The old due date")
                p.refresh_from_db()
                self.assertIsNone(p.due_date)

    def test_the_day_stays_while_something_is_open(self):
        old = self.today - timedelta(days=20)
        c = Creditor.objects.create(user=self.me, name="Karim", due_date=old)
        CT.objects.create(creditor=c, transaction_type="BORROW", amount=D(1000), date=self.today - timedelta(days=40))
        self.write("creditor", c, "BORROW", "300")
        c.refresh_from_db()
        self.assertEqual(c.due_date, old)

    def test_a_day_still_to_come_stays(self):
        c = Creditor.objects.create(user=self.me, name="Karim", due_date=self.today + timedelta(days=5))
        self.write("creditor", c, "BORROW", "300")
        c.refresh_from_db()
        self.assertEqual(c.due_date, self.today + timedelta(days=5))
