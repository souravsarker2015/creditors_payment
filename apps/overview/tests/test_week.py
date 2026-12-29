"""This week (overview/week.py): what to pay, who to ask and what to check in the next seven days, late first, each with its button."""
from decimal import Decimal as D

from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.creditors.models import Creditor
from apps.creditors.models import Transaction as Owed
from apps.wallets.models import Wallet

from .test_remind import Base


class WeekTests(Base):
    def week(self):
        return self.client.get(reverse("week"))

    def creditor(self, name, amount, due):
        c = Creditor.objects.create(user=self.me, name=name, due_date=self.today + self.day(due))
        Owed.objects.create(creditor=c, transaction_type="BORROW", amount=D(amount), date=self.today - self.day(60))
        return c

    @staticmethod
    def day(n):
        from datetime import timedelta

        return timedelta(days=n)

    def titles(self, r):
        return [x.title for x in r.context["late"]], [(d["n"], x.title) for d in r.context["days"] for x in d["rows"]]

    def test_empty(self):
        r = self.week()
        self.assertContains(r, "Nothing to do this week")
        self.assertEqual((r.context["pay"], r.context["get"]), (0, 0))

    def test_late_first_then_by_day_and_nothing_after_the_week(self):
        self.creditor("Bank", 5000, 2)
        self.creditor("Far", 900, 7)
        self.debtor("Late Karim", 3000, -4)
        self.debtor("Today Nila", 1000, 0)
        r = self.week()
        self.assertEqual(self.titles(r), (["Late Karim"], [(0, "Today Nila"), (2, "Bank")]))
        self.assertEqual((r.context["pay"], r.context["get"]), (D(5000), D(4000)))
        self.assertEqual(len(r.context["quiet"]), 5)

    def test_each_has_the_button_that_finishes_it_with_the_amount(self):
        c = self.creditor("Bank", 5000, 2)
        d = self.debtor("Late Karim", 3000, -4)
        r = self.week()
        url = f"{reverse('creditor_detail', args=[c.pk])}?record=REPAY&amount=5000.00"
        self.assertContains(r, url.replace("&", "&amp;"))
        self.assertContains(r, f"{reverse('debtor_detail', args=[d.pk])}?record=RECEIVE&amp;amount=3000.00#record")
        self.assertContains(r, reverse("people_remind"))
        self.assertContains(self.client.get(url), "5000.00")                     # the form opens with it

    def test_a_merchant_is_there_but_not_in_what_comes_in(self):
        m = self.merchant()
        r = self.week()
        self.assertEqual(self.titles(r)[0][0:1] and [x.title for x in r.context["late"] if x.apart], [m.name])
        self.assertEqual((r.context["get"], r.context["held"]), (0, D(20000)))

    def test_balances_to_check(self):
        w = Wallet.objects.create(user=self.me, name="Cash")
        Wallet.objects.filter(pk=w.pk).update(checked_on=self.today - self.day(60))
        ServerSettings.objects.update_or_create(pk=1, defaults={"balance_check_days": 30})
        self.assertContains(self.week(), "Check your balances")
        Wallet.objects.filter(pk=w.pk).update(checked_on=self.today)
        self.assertNotContains(self.week(), "Check your balances")

    def test_what_was_done_and_nobody_elses(self):
        self.debtor("Nila", 1000, 30, back=400)
        r = self.week()
        self.assertEqual(r.context["settled"], {"out": (0, 0), "in": (1, D(400))})
        self.assertContains(r, "money came back 1 time")
        from django.contrib.auth.models import User

        self.client.force_login(User.objects.create_user("else", password="pw"))
        self.assertIsNone(self.week().context["settled"])
