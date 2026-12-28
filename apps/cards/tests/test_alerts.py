"""Card warnings (alerts.py) and the email that carries them (email.py): each step of a bill is said once,
nothing is emailed twice, the first page of the day sends it — and the long lists come a page at a time."""
from datetime import date, timedelta
from decimal import Decimal as D

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import alerts as al
from .. import email as em
from .. import services as sv
from ..models import BillCheck, Card, CardEntry, Merchant, MerchantReturn

PW = "Str0ng-pass-123"
MAILS = override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", SITE_URL="https://ft.example")


@MAILS
class Fixed(TestCase):
    """UCB: bill on the 5th, pay by the 25th. ৳1,00,000 spent on 10 Feb lands on the bill of 5 Mar, due 25 Mar."""

    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D("200000"), statement_day=5, due_day=25,
                                       opening_date=date(2026, 1, 1), late_fee=D("500"))
        self.cash = Wallet.objects.create(user=self.me, name="Cash", kind="cash", opening_date=date(2026, 1, 1),
                                          opening_balance=D("300000"))      # enough for the bills (else: "short" too)
        CardEntry.objects.create(card=self.ucb, kind="spend", amount=D("100000"), date=date(2026, 2, 10))
        # already checked against the bank's statement, so its reminder (test_expiry_bank_reminder.py) stays out of these
        BillCheck.objects.create(card=self.ucb, bill_date=date(2026, 3, 5), total=D("100000"))

    def keys(self, day, dashboard=None):
        out = al.build(self.me, day)
        return [a.key for a in out if dashboard is None or a.dashboard == dashboard]

    def pay(self, amount, day):
        return CardEntry.objects.create(card=self.ucb, kind="pay", route="direct", wallet=self.cash, amount=D(amount), date=day)


class BillStepsTests(Fixed):
    def test_each_step_of_a_bill_has_its_own_warning(self):
        bill = "bill:%s:2026-03-05" % self.ucb.pk
        self.assertEqual(self.keys(date(2026, 3, 6)), [f"{bill}:new"])
        self.assertEqual(self.keys(date(2026, 3, 18)), [f"{bill}:7"])
        self.assertEqual(self.keys(date(2026, 3, 22)), [f"{bill}:3"])
        self.assertEqual(self.keys(date(2026, 3, 24)), [f"{bill}:1"])
        self.assertEqual(self.keys(date(2026, 3, 25)), [f"{bill}:today"])
        self.assertEqual(self.keys(date(2026, 3, 26)), [f"{bill}:missed"])

    def test_words_and_numbers(self):
        a = al.build(self.me, date(2026, 3, 18))[0]
        self.assertEqual((a.level, a.title), ("warn", "UCB bill is due in 7 days (Wed, 25 Mar)"))
        self.assertIn("Pay ৳1,00,000 by Wed, 25 Mar and there's no interest. The least you must pay is ৳5,000", a.text)
        self.assertEqual((a.action, a.action_url), ("Pay ৳1,00,000", reverse("card_entry_add", args=[self.ucb.pk, "pay"]) + "?amount=100000.00"))
        self.assertEqual(al.build(self.me, date(2026, 3, 24))[0].level, "critical")
        late = al.build(self.me, date(2026, 3, 26))[0]
        self.assertEqual(late.title, "UCB bill is late — not even the minimum was paid")
        self.assertIn("a late fee (৳500 on this card) and interest are likely", late.text)

    def test_the_minimum_paid_is_a_warning_and_a_paid_bill_is_quiet(self):
        self.pay("5000", date(2026, 3, 20))
        a = al.build(self.me, date(2026, 3, 26))[0]
        self.assertEqual((a.key.split(":")[-1], a.level, a.title), ("partial", "warn", "UCB: ৳95,000 of the bill is still unpaid"))
        self.pay("95000", date(2026, 3, 27))
        self.assertEqual(self.keys(date(2026, 3, 28)), [])

    def test_a_new_bill_is_emailed_but_not_repeated_on_the_dashboard(self):
        self.assertEqual(self.keys(date(2026, 3, 6), dashboard=True), [])


class OtherWarningsTests(Fixed):
    def test_over_the_limit(self):
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="interest", amount=D("100470"), date=date(2026, 3, 10))
        a = [a for a in al.build(self.me, date(2026, 3, 12)) if a.key.startswith("over:")][0]
        self.assertEqual((a.level, a.title), ("critical", "UCB is ৳470 over its limit"))
        self.assertIn("Pay at least ৳470 before using this card again", a.text)
        self.assertIn("Paying its bill fixes this too.", a.text)       # ৳1,00,000 still to pay on the March bill

    def test_merchant_money_needed_for_the_bill(self):
        shop = Merchant.objects.create(user=self.me, name="Rahim", fee_rate=D("1"))
        CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=shop, amount=D("50000"), fee=D("500"), date=date(2026, 2, 12))
        a = [a for a in al.build(self.me, date(2026, 3, 22)) if a.key.startswith("merchant:")][0]
        self.assertEqual((a.level, a.title), ("warn", "Rahim owes you ৳49,500 — needed in 3 days (Wed, 25 Mar)"))
        self.assertEqual(a.action_url, reverse("card_return_new") + f"?merchant={shop.pk}")
        late = [a for a in al.build(self.me, date(2026, 3, 26)) if a.key.startswith("merchant:")][0]
        self.assertEqual((late.level, late.title), ("critical", "Rahim still owes you ৳49,500"))
        MerchantReturn.objects.create(merchant=shop, wallet=self.cash, amount=D("49500"), date=date(2026, 3, 26))
        self.assertFalse([a for a in al.build(self.me, date(2026, 3, 27)) if a.key.startswith("merchant:")])

    def test_not_enough_money_for_this_weeks_bills(self):
        shop = Merchant.objects.create(user=self.me, name="Rahim")
        CardEntry.objects.create(card=self.ucb, kind="merchant", merchant=shop, amount=D("30000"), date=date(2026, 2, 12))
        Wallet.objects.filter(pk=self.cash.pk).update(opening_balance=D("40000"))
        ebl = Card.objects.create(user=self.me, name="EBL", limit=D("100000"), statement_day=20, due_day=10, opening_date=date(2026, 1, 1))
        r = al.ready(self.me, date(2026, 3, 20), sv.states(self.me, date(2026, 3, 20)), sv.merchant_rows(self.me, date(2026, 3, 20)))
        self.assertEqual((r.due, r.wallets, r.merchants, r.short, r.spare), (D("130000"), D("40000"), D("30000"), D("60000"), D("0")))
        a = [a for a in al.build(self.me, date(2026, 3, 20)) if a.key.startswith("short:")][0]
        self.assertEqual(a.title, "Not enough money ready for this week's bills — short by ৳60,000")
        self.assertIn("EBL has ৳1,00,000 free", a.text)
        self.assertEqual(ebl.name, "EBL")

    def test_enough_money_is_no_warning(self):
        Wallet.objects.filter(pk=self.cash.pk).update(opening_balance=D("150000"))
        r = al.ready(self.me, date(2026, 3, 20), sv.states(self.me, date(2026, 3, 20)), [])
        self.assertEqual((r.short, r.spare), (D("0"), D("50000")))
        self.assertFalse([a for a in al.build(self.me, date(2026, 3, 20)) if a.key.startswith("short:")])

    def test_over_the_healthy_level_far_from_the_bill_day_is_only_for_the_dashboard(self):
        a = [a for a in al.build(self.me, date(2026, 2, 12)) if a.key.startswith("use:")][0]     # 50% used, the bill day weeks away
        self.assertFalse(a.email)                                     # emailed only near the bill day (test_healthy_use.py)
        self.assertFalse([a for a in al.build(self.me, date(2026, 2, 12)) if a.key.startswith("used:")])

    def test_annual_fee_and_expiry(self):
        Card.objects.filter(pk=self.ucb.pk).update(annual_fee=D("2000"), annual_fee_month=4, expiry="05/26")
        keys = self.keys(date(2026, 3, 28))
        self.assertIn(f"annual:{self.ucb.pk}:2026", keys)
        self.assertIn(f"expiry:{self.ucb.pk}:05/26", keys)


class EmailTests(Fixed):
    def test_sent_once_then_only_for_something_new(self):
        self.assertEqual(em.send(self.me, date(2026, 3, 18)), "sent")
        m = mail.outbox[-1]
        self.assertEqual(m.to, ["me@example.com"])
        self.assertEqual(m.subject, "Credit cards — 18 Mar: UCB bill is due in 7 days (Wed, 25 Mar)")
        self.assertIn("Coming up · New", m.body)
        self.assertIn("Pay ৳1,00,000: https://ft.example/cards/%s/record/pay/?amount=100000.00" % self.ucb.pk, m.body)
        self.assertIn("Can you pay this week's bills?", m.body)
        html = m.alternatives[0][0]
        self.assertIn("UCB bill is due in 7 days", html)
        self.assertIn("https://ft.example/cards/", html)
        self.assertEqual(em.send(self.me, date(2026, 3, 18)), "nothing")        # the same again: nothing
        self.assertEqual(em.send(self.me, date(2026, 3, 20)), "nothing")        # still the "a week" step
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(em.send(self.me, date(2026, 3, 22)), "sent")           # 3 days left: new
        self.assertIn("UCB bill is due in 3 days", mail.outbox[-1].subject)
        self.assertEqual(UserProfile.objects.get(user=self.me).card_alerts_checked_on, date(2026, 3, 22))

    def test_new_ones_first_and_marked(self):
        em.send(self.me, date(2026, 3, 18))
        CardEntry.objects.create(card=self.ucb, kind="charge", charge_type="interest", amount=D("100470"), date=date(2026, 3, 19))
        self.assertEqual(em.send(self.me, date(2026, 3, 19)), "sent")
        body = mail.outbox[-1].body
        self.assertLess(body.index("UCB is ৳470 over its limit"), body.index("UCB bill is due in 6 days"))
        self.assertIn("Do this now · New", body)
        self.assertIn("Coming up\n", body)                                       # emailed before: not marked new

    def test_no_cards_no_email_and_force(self):
        other = User.objects.create_user("other", "o@example.com", PW)
        self.assertEqual(em.send(other, date(2026, 3, 18)), "nothing")
        self.assertEqual(em.send(other, date(2026, 3, 18), force=True), "sent")
        self.assertIn("all is well", mail.outbox[-1].subject)
        self.assertEqual(em.send(User.objects.create_user("x", "", PW), force=True), "failed")

    def test_in_bangla(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"language": "bn"})
        em.send(self.me, date(2026, 3, 26))
        self.assertIn("UCB বিলের সময় পার হয়ে গেছে", mail.outbox[-1].subject)
        self.assertIn("এখনই করুন", mail.outbox[-1].body)

    def test_old_keys_are_forgotten(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_alerts_sent": {"bill:1:2025-01-05:7": "2025-01-01"}})
        em.send(self.me, date(2026, 3, 18))
        self.assertEqual(list(UserProfile.objects.get(user=self.me).card_alerts_sent), [f"bill:{self.ucb.pk}:2026-03-05:7"])

    def test_scheduled_task(self):
        from django.core.management import call_command
        from io import StringIO

        out = StringIO()
        call_command("send_card_alerts", "--date", "2026-03-18", stdout=out)
        self.assertIn("sent 1", out.getvalue())
        call_command("send_card_alerts", "--date", "2026-03-18", stdout=out)
        self.assertEqual(len(mail.outbox), 1)


@MAILS
class FirstPageOfTheDayTests(TestCase):
    """Opening the app: the first page sends today's warnings, after the page; later pages don't."""

    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        today = timezone.localdate()
        self.card = Card.objects.create(user=self.me, name="UCB", limit=D("1000"), statement_day=5, due_day=25, opening_date=today - timedelta(days=40))
        CardEntry.objects.create(card=self.card, kind="charge", charge_type="interest", amount=D("1200"), date=today)   # over the limit

    def test_first_page_sends_and_the_rest_dont(self):
        self.assertEqual(self.client.get(reverse("home")).status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("UCB is ৳200 over its limit", mail.outbox[0].subject)
        self.assertIn("http://testserver/cards/", mail.outbox[0].body)
        self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.client.get(reverse("home"))
        self.assertEqual(len(mail.outbox), 1)

    def test_turned_off_or_no_email_sends_nothing(self):
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_alerts": False})
        self.client.get(reverse("home"))
        self.assertEqual(mail.outbox, [])
        UserProfile.objects.filter(user=self.me).update(card_alerts=True)
        User.objects.filter(pk=self.me.pk).update(email="")
        cache.clear()
        self.client.get(reverse("home"))
        self.assertEqual(mail.outbox, [])

    def test_a_form_post_or_a_signed_out_visit_sends_nothing(self):
        self.client.post(reverse("card_alerts"), {"action": "off"})
        self.client.logout()
        self.client.get(reverse("login"))
        self.assertEqual(mail.outbox, [])

    def test_on_off_and_send_now(self):
        r = self.client.post(reverse("card_alerts"), {"action": "off"})
        self.assertRedirects(r, reverse("card_dashboard") + "#email-warnings", fetch_redirect_response=False)
        self.assertFalse(UserProfile.objects.get(user=self.me).card_alerts)
        self.assertContains(self.client.get(reverse("card_dashboard"), {"part": "all"}), "Turn on")
        self.client.post(reverse("card_alerts"), {"action": "on"})
        self.assertTrue(UserProfile.objects.get(user=self.me).card_alerts)
        mail.outbox = []
        self.client.post(reverse("card_alerts"), {"action": "send"})
        self.assertEqual(len(mail.outbox), 1)

    def test_the_dashboard_shows_the_same_warnings(self):
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "UCB is ৳200 over its limit")
        self.assertContains(r, "Email warnings")
        self.assertContains(r, "Sent to me@example.com")


class UseTodayTests(TestCase):
    def test_the_card_whose_bill_day_just_passed_gives_the_longest_time(self):
        me = User.objects.create_user("me", "me@example.com", PW)
        ucb = Card.objects.create(user=me, name="UCB", limit=D("200000"), statement_day=5, due_day=25, opening_date=date(2026, 1, 1))
        ebl = Card.objects.create(user=me, name="EBL", limit=D("300000"), statement_day=20, due_day=10, opening_date=date(2026, 1, 1))
        full = Card.objects.create(user=me, name="City", limit=D("1000"), statement_day=12, due_day=2, opening_date=date(2026, 1, 1))
        CardEntry.objects.create(card=full, kind="spend", amount=D("1000"), date=date(2026, 3, 1))
        day = date(2026, 3, 11)
        rows = sv.use_today(sv.states(me, day), day)
        self.assertEqual([(u.state.card.name, u.bill, u.due, u.days) for u in rows],
                         [("UCB", date(2026, 4, 5), date(2026, 4, 25), 45), ("EBL", date(2026, 3, 20), date(2026, 4, 10), 30)])
        self.assertEqual(ebl.name, "EBL")
        self.assertEqual(ucb.name, "UCB")


class PagesTests(TestCase):
    """Long lists come 40 (records), 12 (bills) or 30 (merchants, history) at a time; the rest load on scrolling."""

    def setUp(self):
        self.me = User.objects.create_user("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.card = Card.objects.create(user=self.me, name="Prime", limit=D("900000"), statement_day=5, due_day=25, opening_date=date(2024, 1, 1))
        self.shop = Merchant.objects.create(user=self.me, name="Karim")
        d = date(2024, 1, 10)
        while d < date(2026, 1, 10):
            CardEntry.objects.create(card=self.card, kind="merchant", merchant=self.shop, amount=D("1000"), date=d)
            CardEntry.objects.create(card=self.card, kind="spend", amount=D("100"), date=d + timedelta(days=1))
            MerchantReturn.objects.create(merchant=self.shop, amount=D("1000"), date=d + timedelta(days=2))
            d += timedelta(days=30)

    def test_card_records_and_bills(self):
        url = reverse("card_detail", args=[self.card.pk])
        r = self.client.get(url + "?tab=records")
        self.assertEqual((len(r.context["rows"]), r.context["row_count"], r.context["page_obj"].paginator.num_pages), (40, 50, 2))
        self.assertContains(r, 'data-next="?tab=records&page=2"')
        self.assertEqual(len(self.client.get(url + "?tab=records&page=2").context["rows"]), 10)
        r = self.client.get(url + "?tab=records&show=spend")
        self.assertEqual({e.kind for e in r.context["rows"]}, {"spend"})
        self.assertEqual(r.context["page_obj"].paginator.count, 25)
        self.assertEqual(r.context["page_obj"].paginator.num_pages, 1)            # 25 fit on one page: no pager
        self.assertContains(r, '<a href="?tab=records&amp;show=spend" class="chip is-active" aria-current="true">')
        self.assertEqual(self.client.get(url + "?tab=records&show=nonsense").context["show"], "all")
        r = self.client.get(url + "?tab=bills")
        self.assertEqual((len(r.context["bills"]), r.context["bills_count"]), (12, r.context["bills_page"].paginator.count))
        self.assertContains(r, 'data-next="?tab=bills&bpage=2"')
        self.assertGreater(len(self.client.get(url + "?tab=bills&bpage=2").context["bills"]), 0)

    def test_merchant_history(self):
        r = self.client.get(reverse("card_merchant_detail", args=[self.shop.pk]))
        self.assertEqual((len(r.context["moves"]), r.context["page_obj"].paginator.count), (30, 50))
        last = self.client.get(reverse("card_merchant_detail", args=[self.shop.pk]) + "?page=2").context["moves"]
        self.assertEqual((len(last), last[-1]["balance"]), (20, D("1000")))   # the oldest: owed after the first payment
