"""Zakat given: the amount and wallet written down once (as an expense), kept by zakat day, and the day moved on."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.expense.models import Expense, ExpenseCategory
from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet
from apps.wallets.services import balances

from .. import services
from ..models import ZakatPayment, ZakatSettings


class GivenTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="x-long-pass-1")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.bank = Wallet.objects.create(user=self.me, name="Bank", kind="bank", opening_balance=D("1000000"), opening_date=self.today - timedelta(days=400))
        self.on = self.today + timedelta(days=5)
        self.s = ZakatSettings.objects.create(user=self.me, silver_price=D("150"), zakat_on=self.on)      # ৳25,000 due

    def pay(self, amount, **data):
        data = {"action": "paid", "amount": amount, "wallet": self.bank.pk, "date": self.today.isoformat(), "day": self.on.isoformat(), **data}
        return self.client.post(reverse("zakat"), data, follow=True)

    def zakat_on(self):
        self.s.refresh_from_db()
        return self.s.zakat_on

    def test_the_page_starts_with_the_amount_due(self):
        f = self.client.get(reverse("zakat")).context["paid_form"]
        self.assertEqual((f.initial["amount"], f.fields["day"].choices[0][0]), ("25000", self.on.isoformat()))

    def test_all_of_it_in_one_go(self):
        r = self.pay("25000", done="1", note="Madrasa")
        e = Expense.objects.get()
        self.assertEqual((e.amount, e.wallet, e.category.name, e.note), (D("25000"), self.bank, "Zakat", "Madrasa"))
        self.assertEqual(balances(self.me)[self.bank.pk], D("975000"))
        self.assertEqual(self.zakat_on(), self.on + timedelta(days=354))
        self.assertContains(r, "All of the ৳25,000 worked out is given.")
        self.assertContains(r, "Madrasa")

    def test_in_parts_the_rest_is_still_told(self):
        self.pay("10000")
        self.assertEqual(self.zakat_on(), self.on)                            # not all given: the day stays
        r = self.client.get(reverse("zakat"))
        self.assertContains(r, "৳25,000 was worked out · ৳15,000 still to give")
        self.assertEqual(r.context["paid_form"].initial["amount"], "15000")
        self.pay("15000", done="1")
        [g] = services.given(self.me)
        self.assertEqual((g.paid, g.due, g.left, len(g.payments)), (D("25000"), D("25000"), 0, 2))

    def test_the_years_are_apart(self):
        self.pay("5000", day=(self.on - timedelta(days=354)).isoformat())
        self.pay("25000", done="1")
        self.assertEqual([g.day for g in services.given(self.me)], [self.on, self.on - timedelta(days=354)])

    def test_deleting_the_expense_takes_it_off_and_undo_brings_it_back(self):
        self.pay("25000")
        self.client.post(reverse("expense_delete", args=[Expense.objects.get().pk]))
        self.assertEqual((ZakatPayment.objects.count(), services.given(self.me)), (0, []))
        from apps.trash.services import restore

        restore(DeletedItem.objects.get())
        p = ZakatPayment.objects.get()
        self.assertEqual((p.expense.amount, p.zakat_day), (D("25000"), self.on))

    def test_their_own_category_is_used(self):
        mine = ExpenseCategory.objects.create(user=self.me, name="যাকাত")
        self.pay("100")
        self.assertEqual(Expense.objects.get().category, mine)
        self.assertEqual(ExpenseCategory.objects.count(), 1)

    def test_paid_without_writing_it_down(self):
        self.client.post(reverse("zakat"), {"action": "moved"})
        self.assertEqual((self.zakat_on(), Expense.objects.count()), (self.on + timedelta(days=354), 0))
        self.client.post(reverse("zakat"), {"action": "moved"})               # a second tap doesn't skip a year
        self.assertEqual(self.zakat_on(), self.on + timedelta(days=354))

    def test_wrong_input_writes_nothing(self):
        theirs = Wallet.objects.create(user=User.objects.create_user("other"), name="Theirs", kind="cash", opening_date=self.today)
        for data in ({"amount": ""}, {"amount": "0"}, {"amount": "-5"}, {"amount": "5", "wallet": theirs.pk}, {"amount": "5", "day": "2020-01-01"},
                     {"amount": "5", "date": (self.today + timedelta(days=1)).isoformat()}):
            with self.subTest(data=data):
                self.assertEqual(self.pay(**data).status_code, 200)
                self.assertEqual(Expense.objects.count(), 0)

    def test_no_day_and_no_wallet_kept_by_calendar_year(self):
        ZakatSettings.objects.update(zakat_on=None)
        Wallet.objects.all().delete()
        self.client.post(reverse("zakat"), {"action": "paid", "amount": "500", "date": self.today.isoformat()})
        [g] = services.given(self.me)
        self.assertEqual((g.day, g.year, g.paid), (None, self.today.year, D("500")))
        self.assertContains(self.client.get(reverse("zakat")), "Zakat you've given")

    def test_older_expenses_go_into_the_list(self):
        z = ExpenseCategory.objects.create(user=self.me, name="যাকাত")
        food = ExpenseCategory.objects.create(user=self.me, name="Food")
        add = lambda who, cat, note="", days=400: Expense.objects.create(user=who, category=cat, amount=D("3000"), date=self.today - timedelta(days=days), note=note)
        a, b, _other = add(self.me, z), add(self.me, food, "Zakat to a neighbour", 30), add(self.me, food, "Rice")
        karim = User.objects.create_user("karim", password="x-long-pass-1")
        theirs = add(karim, None, "zakat")
        self.assertEqual(list(self.client.get(reverse("zakat")).context["older"]), [b, a])
        r = self.client.post(reverse("zakat"), {"action": "listed", "expense": [a.pk, theirs.pk, "x"]}, follow=True)
        self.assertEqual(ZakatPayment.objects.get().expense, a)                 # only my own, and only the ticked one
        self.assertEqual(list(r.context["older"]), [b])
        self.assertEqual(r.context["given"][0].year, a.date.year)
        self.assertEqual(Expense.objects.filter(user=self.me).count(), 3)       # nothing is written twice
        self.client.post(reverse("zakat"), {"action": "listed", "expense": [a.pk]})
        self.assertEqual(ZakatPayment.objects.count(), 1)
