"""The files a person picks to come with their email about the month (core/monthly_files.py)."""
from datetime import date, datetime
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone, translation

from apps.accounts.models import ServerSettings, UserProfile
from apps.cards.models import Card, CardEntry
from apps.core import monthly_files as mf, sheets
from apps.creditors.models import Creditor
from apps.expense.models import Expense
from apps.overview import month_mail
from apps.wallets.models import Wallet

FIRST, LAST = date(2026, 12, 1), date(2026, 12, 31)


def at(y, m, d, h=9):
    return timezone.make_aware(datetime(y, m, d, h))


class MonthlyFilesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", "x-long-pass-1", first_name="Rina")
        self.client.force_login(self.me)
        self.url = reverse("monthly_files")
        self.cash = Wallet.objects.create(user=self.me, name="Cash", opening_balance=D(9000), opening_date=date(2026, 1, 1))
        for day, amount in ((date(2026, 12, 10), 700), (date(2026, 11, 10), 55)):
            Expense.objects.create(user=self.me, amount=D(amount), date=day, wallet=self.cash)

    def pick(self, **picked):
        return self.client.post(self.url, {"lang": "en", **{f"f_{k.replace('__', ':')}": v for k, v in picked.items()}})

    def profile(self):
        return UserProfile.objects.get(user=self.me)

    def test_nothing_comes_until_something_is_picked(self):
        self.assertEqual(month_mail.run_due(at(2027, 1, 1)), 1)
        self.assertEqual(mail.outbox[0].attachments, [])

    def test_what_was_picked_comes_for_the_month_that_ended(self):
        self.pick(expenses="xlsx", money_report="pdf", **{f"wallet__{self.cash.pk}": "xlsx"})
        self.cash.refresh_from_db()
        self.assertEqual((self.profile().month_files, self.cash.month_file), ({"money_report": "pdf", "expenses": "xlsx", "lang": "en"}, "xlsx"))
        with mock.patch("django.utils.timezone.now", return_value=at(2027, 1, 1)):
            self.assertEqual(month_mail.run_due(at(2027, 1, 1)), 1)
        [m] = mail.outbox
        self.assertEqual(len(m.attachments), 3)
        by = {name.split("-20")[0]: body for name, body, _kind in m.attachments}
        self.assertTrue(by["money-report"].startswith(b"%PDF"))
        spent = sheets.as_text(next(b for n, b, _k in m.attachments if n.startswith("expense")))
        self.assertIn("700", spent)
        self.assertNotIn(",55", spent)
        self.assertIn("Held before", sheets.as_text(next(b for n, b, _k in m.attachments if n.lower().startswith("cash"))))
        self.assertIn("With this email: Money report, Expenses, Cash", m.body)

    def test_the_language_picked_for_them(self):
        self.client.post(self.url, {"lang": "bn", "f_expenses": "pdf"})
        with translation.override("en"):
            made = mf.make(self.me, FIRST, LAST)
            self.assertEqual(translation.get_language(), "en")
        self.assertIn("-bangla", made.files[0][0])

    def test_no_files_when_amounts_are_hidden_in_emails_or_the_admin_says_none(self):
        self.pick(expenses="pdf")
        UserProfile.objects.filter(user=self.me).update(hide_amounts_out=True)
        self.assertEqual(mf.make(self.me, FIRST, LAST).files, [])
        self.assertContains(self.client.get(self.url), "You hide amounts in emails")
        UserProfile.objects.filter(user=self.me).update(hide_amounts_out=False)
        ServerSettings.objects.update_or_create(pk=ServerSettings.load().pk, defaults={"month_files_most": 0})
        cache.clear()
        self.assertEqual(mf.make(self.me, FIRST, LAST).files, [])
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_not_more_than_the_admin_allows(self):
        s = ServerSettings.load()
        s.month_files_most = 1
        s.save()
        page = self.pick(expenses="pdf", creditors="pdf")
        self.assertContains(page, "One email carries 1 file at most")
        self.assertEqual(self.profile().month_files, {})

    def test_one_that_cannot_be_made_or_is_too_big_never_stops_the_others(self):
        self.pick(expenses="pdf", creditors="pdf", shops="pdf")
        Creditor.objects.create(user=self.me, name="Karim")
        real = mf._make

        def broken(user, f, *span):
            if f.key == "creditors":
                raise ValueError("no")
            return ("big.pdf", b"x" * (mf.MOST_BYTES + 1), "application/pdf") if f.key == "shops" else real(user, f, *span)
        with mock.patch.object(mf, "_make", broken), self.assertLogs("apps.core.monthly_files", "ERROR"):
            made = mf.make(self.me, FIRST, LAST)
        self.assertEqual((made.names, made.left), (["Expenses"], ["Creditors list", "Shops list"]))

    def test_every_kind_can_be_made(self):
        card = Card.objects.create(user=self.me, name="Visa", statement_day=5, due_day=25, limit=D(50000), opening_date=date(2026, 1, 1))
        CardEntry.objects.create(card=card, kind="spend", amount=D(900), date=date(2026, 2, 2))
        keys = [f.key for rows in mf.files(self.me).values() for f in rows]
        self.assertIn(f"card:{card.pk}", keys)
        for rows in mf.files(self.me).values():
            for f in rows:
                f.picked = "pdf"
                got = mf._make(self.me, f, FIRST, LAST)
                self.assertTrue(got and got[1].startswith(b"%PDF"), f.key)

    def test_a_new_card_without_a_bill_and_someone_elses_wallet(self):
        Card.objects.create(user=self.me, name="New", statement_day=5, due_day=25, limit=D(50000), opening_date=timezone.localdate(), month_file="pdf")
        self.assertEqual(mf.make(self.me, FIRST, LAST).left, [])
        other = Wallet.objects.create(user=User.objects.create_user("o"), name="Theirs", opening_date=FIRST)
        self.pick(**{f"wallet__{other.pk}": "pdf"})
        other.refresh_from_db()
        self.assertEqual(other.month_file, "")

    def test_files_come_even_in_a_month_with_nothing_written(self):
        self.pick(creditors="pdf")
        Expense.objects.all().delete()
        self.assertEqual(month_mail.run_due(at(2027, 3, 1)), 1)
        self.assertIn("your files", mail.outbox[0].subject)

    def test_one_now_and_the_real_one_still_comes(self):
        self.client.post(self.url, {"lang": "en", "f_expenses": "pdf", "now": "1"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.profile().month_email_sent, "")
        page = self.client.post(self.url, {"lang": "en", "f_expenses": "pdf", "now": "1"}, follow=True)
        self.assertContains(page, "sent a moment ago")
        self.assertEqual(len(mail.outbox), 1)

    def test_picking_turns_the_email_on(self):
        UserProfile.objects.filter(user=self.me).update(month_email=False)
        self.pick(expenses="pdf")
        self.assertTrue(self.profile().month_email)

    def test_the_ways_to_it(self):
        self.assertContains(self.client.get(reverse("file_looks")), self.url)
