"""Money that won't be paid (core/let_go.py): the balance goes down, and nothing that counts money moved knows of it."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor, Transaction as CT
from apps.debtors.models import Debtor, Transaction as DT
from apps.overview.pay_back import paid_now
from apps.overview import report
from apps.shops.models import Shop, Transaction as ST
from apps.wallets.models import Wallet
from apps.wallets.services import balances


class LetGoTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.wallet = Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(500))
        self.people = {}
        for kind, model, tx, out in (("creditor", Creditor, CT, CT.BORROW), ("debtor", Debtor, DT, DT.LEND), ("shop", Shop, ST, ST.PURCHASE)):
            p = model.objects.create(user=self.me, name=f"The {kind}")
            tx.objects.create(**{kind: p}, transaction_type=out, amount=D(1000), date=self.today)
            self.people[kind] = p

    def let(self, kind, amount="400", **more):
        return self.client.post(reverse("people_let_go", args=[kind, self.people[kind].pk]), {"amount": amount, **more}, follow=True)

    def test_each_kind(self):
        for kind, name in (("creditor", "They let you off"), ("debtor", "You let it go"), ("shop", "Discount")):
            page = self.let(kind, note="for the family")
            self.assertEqual(self.people[kind].remaining, 600, kind)
            tx = self.people[kind].transactions.get(let_go=True)
            self.assertEqual((tx.get_transaction_type_display(), tx.wallet, tx.note, tx.date), (name, None, "for the family", self.today))
            self.assertContains(page, name)
            self.assertContains(page, "600")
            self.assertEqual(self.client.get(reverse("slip", args=[kind, tx.pk])).status_code, 404)     # no money was handed over
        self.assertEqual(balances(self.me)[self.wallet.pk], 500)

    def test_all_of_it(self):
        self.assertContains(self.let("debtor", "1000"), "Nothing is left between you")
        self.assertContains(self.let("debtor", "1"), "nothing left between you")
        self.assertEqual(self.people["debtor"].remaining, 0)

    def test_what_is_refused(self):
        for amount in ("", "0", "-5", "abc", "1000.01"):
            self.let("creditor", amount)
        self.assertEqual(self.people["creditor"].remaining, 1000)
        self.assertEqual(self.client.get(reverse("people_let_go", args=["creditor", 1])).status_code, 405)
        self.assertEqual(self.client.post(reverse("people_let_go", args=["family", 1])).status_code, 404)
        self.client.force_login(User.objects.create_user("other", password="pw-12345!"))
        self.assertEqual(self.client.post(reverse("people_let_go", args=["creditor", self.people["creditor"].pk]), {"amount": "5"}).status_code, 404)

    def test_it_is_not_money_paid(self):
        self.let("creditor")
        self.let("shop")
        self.assertEqual(paid_now(self.me, self.today), 0)
        self.assertEqual(report.Ledger(self.me).shops.count(), 0)
        CT.objects.create(creditor=self.people["creditor"], transaction_type=CT.REPAY, amount=D(100), date=self.today)
        self.assertEqual(paid_now(self.me, self.today), 100)

    def test_the_overviews_tell_it_apart(self):
        for kind, url in (("creditor", "dashboard"), ("debtor", "debtor_dashboard"), ("shop", "shop_dashboard")):
            self.let(kind)
            page = self.client.get(reverse(url))
            seen = page.context
            self.assertEqual((seen["in_month"]["this_month"], seen["in_12"], seen["let_12"], seen["net_12"]), (0, 0, 400, 600), kind)

    def test_editing_keeps_what_it_is(self):
        self.let("creditor")
        tx = CT.objects.get(let_go=True)
        url = reverse("transaction_edit", args=[tx.pk])
        self.assertNotContains(self.client.get(url), 'name="wallet"')
        self.client.post(url, {"amount": "300", "date": self.today.isoformat(), "note": "", "transaction_type": "BORROW", "wallet": self.wallet.pk})
        tx.refresh_from_db()
        self.assertEqual((tx.amount, tx.transaction_type, tx.let_go, tx.wallet), (D(300), CT.REPAY, True, None))

    def test_an_ordinary_entry_keeps_its_name(self):
        self.assertEqual(self.people["creditor"].transactions.get().get_transaction_type_display(), "Borrowed")
