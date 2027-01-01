"""A shared bill (debtors/split.py): the records it makes, changes and takes back."""
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.debtors.models import Debtor, SplitBill, SplitShare, Transaction
from apps.expense.models import Expense, ExpenseCategory
from apps.trash.models import DeletedItem
from apps.wallets.models import Wallet
from apps.wallets.services import balances


class SplitTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("spl", password="x")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.wallet = Wallet.objects.create(user=self.user, name="Cash", opening_balance=5000, opening_date=self.today)
        self.food = ExpenseCategory.objects.create(user=self.user, name="Food")
        self.karim = Debtor.objects.create(user=self.user, name="Karim", phone="01711000000")

    def data(self, *people, **kw):
        return {"title": "Dinner", "amount": "1800", "date": self.today, "payer": "me", "wallet": self.wallet.pk, "category": self.food.pk, "how": "even",
                "who": [str(p[0]) for p in people], "name": [p[1] for p in people], "part": [str(p[2]) for p in people], **kw}

    def split(self, *people, url=None, **kw):
        return self.client.post(url or reverse("split_new"), self.data(*people, **kw))

    def cash(self):
        return balances(self.user)[self.wallet.pk]

    def test_you_paid(self):
        r = self.split((self.karim.pk, "Karim", 600), ("", "Rina Begum", 600))
        b = SplitBill.objects.get()
        self.assertRedirects(r, reverse("split_detail", args=[b.pk]))
        self.assertEqual((b.mine, b.people, b.payer, b.expense.amount, b.expense.category, b.expense.note), (600, 3, "", 600, self.food, "Dinner"))
        rina = Debtor.objects.get(name="Rina Begum")
        self.assertEqual([(d.remaining, d.transactions.get().wallet) for d in (self.karim, rina)], [(600, self.wallet)] * 2)
        self.assertEqual(self.cash(), 3200)                              # the whole bill left the wallet, once
        page = self.client.get(reverse("split_detail", args=[b.pk]))
        self.assertEqual([m["ask"] if isinstance(m, dict) else m.ask for m in page.context["rows"]], [600, 600])
        text = page.context["rows"][0].message.text
        for word in ("Karim", "Dinner", "৳600", "৳1,800"):
            self.assertIn(word, text)
        self.assertIn("wa.me/8801711000000", page.content.decode())

    def test_the_same_name_is_the_same_person(self):
        Debtor.objects.filter(pk=self.karim.pk).update(is_active=False)
        self.split(("", " karim ", 900))
        self.karim.refresh_from_db()
        self.assertEqual((Debtor.objects.count(), self.karim.is_active, self.karim.remaining), (1, True, 900))

    def test_you_were_not_part_of_it(self):
        self.split((self.karim.pk, "Karim", 1000), ("", "Rina", 800), without_me="1")
        b = SplitBill.objects.get()
        self.assertEqual((b.mine, b.people, b.expense), (0, 2, None))
        self.assertFalse(Expense.objects.exists())
        self.assertEqual(self.cash(), 3200)

    def test_what_it_refuses(self):
        for people, kw in (([], {}), ([(self.karim.pk, "Karim", 0)], {}), ([(self.karim.pk, "Karim", 1900)], {}), ([("", "A", 100), ("", "a", 100)], {}),
                           ([(self.karim.pk, "Karim", 1000)], {"without_me": "1"}), ([(self.karim.pk, "Karim", "x")], {}), ([(self.karim.pk, "Karim", 100)], {"amount": ""}),
                           ([], {"payer": "friend", "friend": "", "mine": "100"}), ([], {"payer": "friend", "friend": "Rafi", "mine": "5000"}), ([], {"payer": "friend", "friend": "Rafi", "mine": "nan"})):
            r = self.split(*people, **kw)
            self.assertEqual(r.status_code, 200, (people, kw))
            self.assertTrue(r.context["form"].errors, (people, kw))
        self.assertFalse(SplitBill.objects.exists() or Transaction.objects.exists() or Expense.objects.exists() or CreditorTx.objects.exists())

    def test_someone_elses_debtor_is_not_touched(self):
        theirs = Debtor.objects.create(user=User.objects.create_user("other"), name="Hasan")
        self.split((theirs.pk, "Hasan", 900))
        self.assertEqual((theirs.transactions.count(), Debtor.objects.filter(user=self.user, name="Hasan").count()), (0, 1))

    def test_changing_it_changes_the_records(self):
        self.split((self.karim.pk, "Karim", 600), ("", "Rina", 600))
        b, ids = SplitBill.objects.get(), set(Transaction.objects.values_list("pk", flat=True))
        url = reverse("split_edit", args=[b.pk])
        self.assertEqual([p["name"] for p in self.client.get(url).context["state"]["people"]], ["Karim", "Rina"])
        self.split((self.karim.pk, "Karim", 500), ("", "Nila", 500), url=url, title="Dinner at Star", amount="1500")
        b.refresh_from_db()
        self.assertEqual((b.title, b.total, b.mine, b.expense.amount, b.expense.note), ("Dinner at Star", 1500, 500, 500, "Dinner at Star"))
        self.assertEqual((self.karim.remaining, Debtor.objects.get(name="Rina").remaining, Debtor.objects.get(name="Nila").remaining), (500, 0, 500))
        self.assertIn(self.karim.transactions.get().pk, ids)              # changed, not made again
        self.assertEqual((Expense.objects.count(), self.cash()), (1, 3500))

    def test_a_record_you_deleted_stays_deleted(self):
        self.split((self.karim.pk, "Karim", 600), ("", "Rina", 600))
        b = SplitBill.objects.get()
        self.karim.transactions.all().delete()
        b.expense.delete()
        self.assertContains(self.client.get(reverse("split_detail", args=[b.pk])), "was deleted")
        self.split((self.karim.pk, "Karim", 700), ("", "Rina", 600), url=reverse("split_edit", args=[b.pk]))
        self.assertEqual((self.karim.transactions.count(), Expense.objects.count()), (0, 0))

    def test_a_friend_paid(self):
        r = self.split(payer="friend", friend="Rafi", mine="450", sharers="4", wallet="")
        b = SplitBill.objects.get()
        self.assertRedirects(r, reverse("split_detail", args=[b.pk]))
        rafi = Creditor.objects.get(name="Rafi")
        self.assertEqual((rafi.remaining, b.mine, b.people, b.payer, b.expense.amount, b.expense.wallet, b.borrowed.wallet), (450, 450, 4, "Rafi", 450, None, None))
        self.assertEqual(self.cash(), 5000)                               # nothing left your wallets yet
        self.client.post(reverse("split_edit", args=[b.pk]), self.data(mine="500", sharers="4", wallet=""))
        self.assertEqual((rafi.remaining, Expense.objects.get().amount), (500, 500))

    def test_a_friend_paid_and_only_your_part_is_known(self):
        self.split(payer="friend", friend="Rafi", mine="450", sharers="1", wallet="", amount="")
        b = SplitBill.objects.get()
        self.assertEqual((b.total, b.mine, b.expense.amount), (450, 450, 450))
        self.assertNotContains(self.client.get(reverse("split_detail", args=[b.pk])), "The whole bill was")

    def test_deleted_with_everything_and_back(self):
        self.split((self.karim.pk, "Karim", 600), ("", "Rina", 600))
        b = SplitBill.objects.get()
        self.client.post(reverse("split_delete", args=[b.pk]))
        self.assertEqual((SplitBill.objects.count(), Transaction.objects.count(), Expense.objects.count(), self.cash()), (0, 0, 0, 5000))
        self.client.post(reverse("trash_restore", args=[DeletedItem.objects.get().pk]))
        b = SplitBill.objects.get()
        self.assertEqual((Transaction.objects.count(), b.expense.amount, self.karim.remaining, self.cash()), (2, 600, 600, 3200))
        self.assertEqual(sorted(s.entry.amount for s in SplitShare.objects.all()), [600, 600])

    def test_a_debtor_deleted_later(self):
        self.split((self.karim.pk, "Karim", 600))
        self.karim.delete()
        b = SplitBill.objects.get()
        self.assertEqual(self.client.get(reverse("split_detail", args=[b.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("split_edit", args=[b.pk])).status_code, 200)

    def test_paid_back(self):
        self.split((self.karim.pk, "Karim", 600))
        self.karim.transactions.create(transaction_type="RECEIVE", amount=600, date=self.today)
        r = self.client.get(reverse("split_detail", args=[SplitBill.objects.get().pk]))
        self.assertEqual((r.context["ask"], r.context["paid_n"]), (0, 1))
        self.assertContains(r, "Paid you back")

    def test_starting_from_another_and_the_list(self):
        self.assertContains(self.client.get(reverse("split_list")), "one of you paid")
        self.split((self.karim.pk, "Karim", 600))
        b = SplitBill.objects.get()
        r = self.client.get(reverse("split_new") + f"?like={b.pk}")
        self.assertEqual([p["name"] for p in r.context["state"]["people"]], ["Karim"])
        self.assertEqual(r.context["form"]["category"].value(), self.food.pk)
        self.assertEqual([p["name"] for p in self.client.get(reverse("split_new") + f"?with={self.karim.pk}").context["state"]["people"]], ["Karim"])
        self.assertContains(self.client.get(reverse("split_list")), "Dinner")
        self.assertContains(self.client.get(reverse("search") + "?q=dinner"), "Shared bill")

    def test_without_wallets(self):
        Wallet.objects.all().delete()
        self.split((self.karim.pk, "Karim", 600), wallet="")
        self.assertEqual(self.karim.remaining, 600)

    def test_your_own_words(self):
        from apps.core.models import MessageText

        MessageText.objects.create(user=self.user, key="split", lang="en", text="{name}, {title}: {amount} of {total}. {me}")
        self.split((self.karim.pk, "Karim", 600))
        r = self.client.get(reverse("split_detail", args=[SplitBill.objects.get().pk]))
        self.assertEqual(r.context["rows"][0].message.text, "Karim, Dinner: ৳600 of ৳1,800. spl")
        self.assertContains(self.client.get(reverse("message_words")), "Your part of a bill")

    def test_only_yours(self):
        b = SplitBill.objects.create(user=User.objects.create_user("else"), title="X", date=self.today, total=D(1))
        for name in ("split_detail", "split_edit"):
            self.assertEqual(self.client.get(reverse(name, args=[b.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("split_delete", args=[b.pk])).status_code, 404)
