"""A person's own language: their messages, statement, slip and (a merchant's) page are in it."""
from datetime import timedelta
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from apps.cards.models import Merchant
from apps.cards.views import _remind_text
from apps.core import nudges
from apps.creditors.models import Creditor, Transaction
from apps.debtors.models import Debtor, DebtorCategory
from apps.debtors.models import Transaction as Lent
from apps.household import month_end
from apps.household.models import HouseholdMember, Purchase

User = get_user_model()


class TheirsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("t", password="pw")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        self.bn = Debtor.objects.create(user=self.user, name="Karim", name_bn="করিম", phone="01711000000", language="bn")
        self.any = Debtor.objects.create(user=self.user, name="Rahim", phone="01711000001")
        for d in (self.bn, self.any):
            Lent.objects.create(debtor=d, transaction_type=Lent.LEND, amount=D(500), date=self.today)

    def test_each_message_in_their_own(self):
        with translation.override("en"):
            self.assertIn("করিম", nudges.owes_you(self.bn, D(500), lang="en").text)
            self.assertIn("Hello Rahim", nudges.owes_you(self.any, D(500), lang="en").text)
            self.assertEqual(translation.get_language(), "en")
        page = self.client.get(reverse("people_remind") + "?say=en&show=all")
        said = {r.person.name: r.message.text for r in page.context["rows"]}
        self.assertIn("করিম", said["Karim"])
        self.assertIn("Hello Rahim", said["Rahim"])

    def test_you_owe_and_the_month_of_a_member(self):
        c = Creditor.objects.create(user=self.user, name="C", name_bn="সি", language="bn")
        self.assertIn("সি", nudges.you_owe(c, D(5), lang="en").text)
        m = HouseholdMember.objects.create(user=self.user, name="Ma", language="bn")
        Purchase.objects.create(user=self.user, buyer=m, amount=D(90), date=self.today)
        text = month_end.accounts(self.user, self.today.replace(day=1), self.today, "en")[0].message.text
        self.assertNotIn("Hello", text)

    def test_the_slip_starts_in_theirs_and_can_be_changed_for_once(self):
        tx = self.bn.transactions.get()
        url = reverse("slip", args=["debtor", tx.pk])
        page = self.client.get(url)
        self.assertEqual(page.context["lang"], "bn")
        self.assertContains(page, "file_lang=bn&theirs=1")
        self.assertEqual(self.client.get(url + "?say=en").context["lang"], "en")
        self.assertEqual(self.client.get(url).context["lang"], "bn")
        self.assertNotIn("message_language", self.client.session)

    def test_their_statement_is_in_it_and_yours_isnt_changed(self):
        url = reverse("debtor_statement", args=[self.bn.pk])
        self.assertContains(self.client.get(url), "file_lang=bn&theirs=1")
        r = self.client.get(url + "?export=xlsx&file_lang=bn&theirs=1")
        self.assertIn("-bangla", r["Content-Disposition"])
        self.user.profile.refresh_from_db()
        self.assertEqual(self.user.profile.file_lang, "")
        self.assertNotContains(self.client.get(reverse("debtor_statement", args=[self.any.pk])), "theirs=1")

    def test_a_merchant(self):
        m = Merchant.objects.create(user=self.user, name="Shop", language="bn", link_key="k" * 24)
        plain = Merchant.objects.create(user=self.user, name="Other", link_key="p" * 24)
        with translation.override("en"):
            self.assertNotIn("Hi ", _remind_text(m, D(900), due=self.today + timedelta(days=2)))
            self.assertIn("Hi Other", _remind_text(plain, D(900)))
        self.client.logout()
        for key, lang in (("k", "bn"), ("p", "bn")):
            self.assertContains(self.client.get(reverse("card_merchant_page", args=[key * 24])), f'<html lang="{lang}">')
        Merchant.objects.filter(pk=m.pk).update(language="en")
        url = reverse("card_merchant_page", args=["k" * 24])
        self.assertContains(self.client.get(url), '<html lang="en">')
        self.assertContains(self.client.get(url + "?lang=bn"), '<html lang="bn">')

    def test_the_forms_ask(self):
        for name in ("creditor_create", "debtor_create", "shop_create", "contributor_create", "household_member_create", "card_merchant_add"):
            self.assertContains(self.client.get(reverse(name)), 'name="language"', msg_prefix=name)
        cat = DebtorCategory.objects.create(user=self.user, name="Friends")
        self.client.post(reverse("debtor_edit", args=[self.any.pk]), {"name": "Rahim", "phone": "", "category": cat.pk, "language": "en"})
        self.any.refresh_from_db()
        self.assertEqual(self.any.language, "en")


class WalletFileTests(TestCase):
    def setUp(self):
        from apps.expense.models import Expense, ExpenseCategory
        from apps.wallets.models import Wallet

        self.user = User.objects.create_user("w", password="pw")
        self.client.force_login(self.user)
        self.today = timezone.localdate()
        first = self.today.replace(day=1)
        self.w = Wallet.objects.create(user=self.user, name="bKash 2", number="01711000000", opening_balance=1000, opening_date=first - timedelta(days=100))
        cat = ExpenseCategory.objects.create(user=self.user, name="Food")
        for day, amount in ((first - timedelta(days=40), 100), (first - timedelta(days=1), 200), (first, 50)):
            Expense.objects.create(user=self.user, wallet=self.w, category=cat, amount=amount, date=day)
        self.url = reverse("wallet_detail", args=[self.w.pk])

    def sheet(self, **q):
        import io

        import openpyxl

        r = self.client.get(self.url, {"export": "xlsx", **q})
        return [[v for v in row if v is not None] for row in openpyxl.load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True)]

    def test_the_figures_follow_each_other(self):
        now = {k: self.client.get(self.url, {"when": k}).context["seen"] for k in ("", "month", "last")}
        self.assertEqual((now[""].before, now[""].went, now[""].after), (1000, 350, 650))
        self.assertEqual((now["last"].before, now["last"].went, now["last"].after), (900, 200, 700))
        self.assertEqual((now["month"].before, now["month"].after), (700, 650))

    def test_the_file(self):
        flat = [v for row in self.sheet(when="last") for v in row]
        for there in (900, 200, 700, "Held before"):
            self.assertIn(there, flat)
        self.assertNotIn(50, flat)
        text = "\n".join(str(v) for row in self.sheet(file_lang="bn") for v in row)
        self.assertIn("৳৬৫০", text)
        self.assertIn("bKash 2", text)
        self.assertIn("01711000000", text)
        self.assertTrue(self.client.get(self.url, {"export": "pdf"}).content.startswith(b"%PDF"))

    def test_nothing_in_a_period(self):
        from apps.expense.models import Expense

        Expense.objects.filter(date__gte=self.today.replace(day=1) - timedelta(days=5)).delete()
        page = self.client.get(self.url, {"when": "month"})
        self.assertContains(page, "Nothing went in or out in these days")
        self.assertEqual((page.context["seen"].before, page.context["seen"].after), (900, 900))
        self.assertTrue(self.client.get(self.url, {"export": "pdf", "when": "month"}).content.startswith(b"%PDF"))
