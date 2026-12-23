"""Reminding a merchant by email (cards/merchant_mail.py): paid by card on 7 Dec, the bill made on the 6th — so the money
is on the 6 Jan bill, due 20 Jan, and needed back by then. They hear 2 and 1 days before, on the day and while it's late;
you get a copy, and your own warning on the same days."""
from datetime import date
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import email as em
from .. import merchant_mail as mm
from .. import services as sv
from ..models import Card, CardEntry, Merchant, MerchantReturn

PW = "Str0ng-pass-123"


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW, first_name="Sourov", last_name="Sarker")
        self.city = Card.objects.create(user=self.me, name="City Amex", limit=D("500000"), statement_day=6, due_day=20,
                                        opening_date=date(2026, 1, 1))
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim Store", fee_rate=D("1"), email="rahim@example.com")
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D("100000"), fee=D("1000"),
                                 date=date(2026, 12, 7))

    def row(self, day):
        return sv.merchant_rows(self.me, day, only=Merchant.objects.get(pk=self.rahim.pk))[0]


class OpenMoneyTests(Base):
    def test_each_payment_is_needed_by_its_cards_pay_by_date(self):
        o = sv.merchant_open(self.row(date(2027, 1, 10)))
        self.assertEqual(len(o), 1)
        self.assertEqual((o[0].left, o[0].bill, o[0].needed_by, o[0].days), (D("99000"), date(2027, 1, 6), date(2027, 1, 20), 44))

    def test_what_came_back_pays_the_oldest_first(self):
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D("20000"), fee=D("200"),
                                 date=date(2027, 1, 8))      # on the 6 Feb bill
        cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=date(2026, 1, 1))
        MerchantReturn.objects.create(merchant=self.rahim, wallet=cash, amount=D("99000"), date=date(2027, 1, 9))
        o = sv.merchant_open(self.row(date(2027, 1, 10)))
        self.assertEqual([(x.left, x.needed_by) for x in o], [(D("19800"), date(2027, 2, 20))])


class StepTests(Base):
    def step(self, day, conf=([2, 1], True, 3)):
        s = mm.step_for(self.row(day), day, conf)
        return s.key.split(":")[1] if s else None

    def test_the_days(self):
        self.assertIsNone(self.step(date(2027, 1, 10)))
        self.assertEqual(self.step(date(2027, 1, 18)), "d2")
        self.assertEqual(self.step(date(2027, 1, 19)), "d1")
        self.assertEqual(self.step(date(2027, 1, 20)), "d0")
        self.assertEqual(self.step(date(2027, 1, 21)), "late0")
        self.assertEqual(self.step(date(2027, 1, 23)), "late0")
        self.assertEqual(self.step(date(2027, 1, 24)), "late1")      # every 3 days
        self.assertIsNone(self.step(date(2027, 1, 20), ([2, 1], False, 3)))
        self.assertIsNone(self.step(date(2027, 1, 21), ([2, 1], True, 0)))
        self.assertEqual(self.step(date(2027, 1, 13), ([7, 2], True, 3)), "d7")


class SendTests(Base):
    def test_once_a_step_with_a_copy_to_you(self):
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 1)
        m = mail.outbox[-1]
        self.assertEqual((m.to, m.bcc, m.reply_to), (["rahim@example.com"], ["me@example.com"], ["me@example.com"]))
        self.assertIn("Reminder: ৳99,000 needed by 20 Jan", m.subject)
        self.assertIn("Dear Rahim Store,", m.body)
        self.assertIn("Sourov Sarker needs the ৳99,000 back by", m.body)
        html = m.alternatives[0][0]
        self.assertIn("In English", html)
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 0)          # not twice
        self.assertEqual(mm.run(self.me, date(2027, 1, 19)), 1)          # the next day's
        self.assertEqual(set(Merchant.objects.get(pk=self.rahim.pk).mail_sent), {"2027-01-20:d2", "2027-01-20:d1"})

    def test_late_says_so(self):
        mm.run(self.me, date(2027, 1, 22))
        self.assertIn("Overdue: ৳99,000 was needed by 20 Jan", mail.outbox[-1].subject)
        self.assertIn("2 days ago", mail.outbox[-1].body)

    def test_no_email_or_switched_off_or_paid_back(self):
        Merchant.objects.filter(pk=self.rahim.pk).update(mail_on=False)
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 0)
        Merchant.objects.filter(pk=self.rahim.pk).update(mail_on=True, email="")
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 0)
        Merchant.objects.filter(pk=self.rahim.pk).update(email="rahim@example.com")
        MerchantReturn.objects.create(merchant=self.rahim, amount=D("99000"), date=date(2027, 1, 15))
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 0)
        self.assertEqual(mail.outbox, [])

    def test_the_admins_days(self):
        s = ServerSettings.load()
        s.merchant_mail_days = "5"
        s.save()
        self.assertEqual(mm.run(self.me, date(2027, 1, 18)), 1)          # 2 days left: within 5
        self.assertIn("2027-01-20:d5", Merchant.objects.get(pk=self.rahim.pk).mail_sent)

    def test_the_daily_run_reaches_them_whatever_your_own_switches(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_alerts": False})
        self.assertEqual(em.run_merchants(date(2027, 1, 19)), 1)

    def test_the_merchant_hears_in_bangla_too(self):
        mm.run(self.me, date(2027, 1, 19))
        self.assertIn("প্রিয় Rahim Store,", mail.outbox[-1].body)


class YourAlertTests(Base):
    def test_your_warning_on_the_same_days(self):
        keys = [a.key for a in al.build(self.me, date(2027, 1, 18)) if a.key.startswith("merchant:")]
        self.assertEqual(keys, [f"merchant:{self.rahim.pk}:2027-01-20:2"])
        a = next(a for a in al.build(self.me, date(2027, 1, 18)) if a.key.startswith("merchant:"))
        self.assertIn("Rahim Store is reminded by email too.", a.text)
        self.assertEqual(al.merchant_step(5, [2, 1]), "7")
        self.assertEqual(al.merchant_step(30, [2, 1]), "new")


class PageTests(TestCase):
    """On the real today."""

    def setUp(self):
        from datetime import timedelta

        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        today = date.today()
        self.city = Card.objects.create(user=self.me, name="City Amex", limit=D("500000"), statement_day=6, due_day=20,
                                        opening_date=today - timedelta(days=200))
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim Store", fee_rate=D("1"))
        CardEntry.objects.create(card=self.city, kind="merchant", merchant=self.rahim, amount=D("50000"), fee=D("500"), date=today)

    def test_the_page_and_the_button(self):
        url = reverse("card_merchant_detail", args=[self.rahim.pk])
        r = self.client.get(url)
        self.assertContains(r, "What they hold, and by when")
        self.assertContains(r, "Add Rahim Store's email and they're reminded by themselves")
        r = self.client.post(reverse("card_merchant_edit", args=[self.rahim.pk]),
                             {"name": "Rahim Store", "fee_rate": "1", "phone": "", "email": "rahim@example.com", "mail_on": "on", "note": ""})
        self.assertEqual(Merchant.objects.get(pk=self.rahim.pk).email, "rahim@example.com")
        r = self.client.get(url)
        self.assertContains(r, "Email reminders are on")
        r = self.client.post(reverse("card_merchant_mail", args=[self.rahim.pk]), follow=True)
        self.assertContains(r, "Emailed Rahim Store at rahim@example.com — you got a copy.")
        # only the merchant's: near 31 Dec the first page of the day also sends the person's own year-end card email
        self.assertEqual(len([m for m in mail.outbox if m.to == ["rahim@example.com"]]), 1)
        self.assertContains(self.client.get(url), "Last one:")

    def test_the_admin_sets_the_days(self):
        self.me.is_superuser = self.me.is_staff = True
        self.me.save()
        r = self.client.post(reverse("server_settings"), {"action": "carduse", "carduse-merchant_mail_days": "1,3",
                                                          "carduse-merchant_mail_late": "7", "carduse-merchant_mail_today": "on"})
        self.assertRedirects(r, reverse("server_settings") + "#carduse", fetch_redirect_response=False)
        s = ServerSettings.current()
        self.assertEqual((s.merchant_mail_days, s.merchant_mail_late, s.merchant_mail_today), ("3, 1", 7, True))

    def test_bangla(self):
        from django.utils import translation

        self.addCleanup(translation.activate, "en")
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("card_merchant_detail", args=[self.rahim.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "কবে লাগবে")
