"""A dollar bill paid in taka: the bank keeps the taka on the taka side and counts the dollars as unpaid until
customer care moves it. The app finds it (nothing stored), shows a box to tick, and emails reminders at 7, 3, 1 day
before the pay-by date and 6 h, 3 h, 1 h, 30 min, 15 min before it runs out — when the app is opened."""
from datetime import date, datetime
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import UserProfile
from apps.wallets.models import Wallet

from .. import services as sv
from .. import usdfix as uf
from ..models import Card, CardBank, CardEntry

PW = "Str0ng-pass-123"


def at(d, h=9, m=0):
    return timezone.make_aware(datetime(d.year, d.month, d.day, h, m))


class Base(TestCase):
    today = date(2026, 12, 16)

    def setUp(self):
        cache.clear()
        self.me = User.objects.create_user("me", "me@example.com", PW)
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_alerts": True, "card_alerts_checked_on": self.today})
        self.client.force_login(self.me)
        bank = CardBank.objects.create(user=self.me, name="City Bank")
        self.card = Card.objects.create(user=self.me, name="City Amex", bank=bank, last4="1234", statement_day=5, due_day=25,
                                        limit=D("200000"), usd_limit=D("500"), usd_rate=D("120"), opening_date=date(2026, 10, 1))
        self.wallet = Wallet.objects.create(user=self.me, name="DBBL", kind="bank", opening_balance=D("500000"), opening_date=date(2026, 10, 1))
        self.at(self.today, 10)

    def at(self, d, h=9, m=0):
        """Pretend it's that moment (views, services and the reminders all read the clock through timezone.now)."""
        for p in getattr(self, "_patches", []):
            p.stop()
        self._patches = [mock.patch("django.utils.timezone.now", return_value=at(d, h, m))]
        for p in self._patches:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in self._patches])

    def usd(self, usd, day, rate="120"):
        return CardEntry.objects.create(card=self.card, kind="spend", usd=D(usd), usd_rate=D(rate), amount=(D(usd) * D(rate)).quantize(D("0.01")), date=day)

    def spend(self, amount, day):
        return CardEntry.objects.create(card=self.card, kind="spend", amount=D(amount), date=day)

    def pay(self, amount, day):
        return CardEntry.objects.create(card=self.card, kind="pay", route="direct", wallet=self.wallet, amount=D(amount), date=day)

    def fix(self, today=None):
        today = today or self.today
        return uf.fix_for(sv.card_state(self.card, today), today)

    def bill_paid_in_taka(self, paid="13600"):
        """$30 and ৳10,000 on the bill of 5 Dec (due 25 Dec) — then the whole ৳13,600 paid in taka on 10 Dec."""
        self.usd("30", date(2026, 11, 20))
        self.spend("10000", date(2026, 11, 21))
        return self.pay(paid, date(2026, 12, 10))


class FindTests(Base):
    def test_the_whole_bill_paid_in_taka(self):
        p = self.bill_paid_in_taka()
        f = self.fix()
        self.assertEqual((f.usd, f.taka, f.rate, f.due, f.billed), (D("30"), D("3600"), D("120"), date(2026, 12, 25), True))
        self.assertEqual(f.source, p)
        self.assertEqual(f.bank, "City Bank")
        self.assertIn("৳3,600 of my payment of 10 Dec to the USD part ($30) of my card ending 1234", f.say)

    def test_only_the_taka_part_paid_is_not_this(self):
        self.bill_paid_in_taka("10000")                  # the dollars aren't paid at all: the bill shows them as left
        self.assertIsNone(self.fix())

    def test_part_of_the_dollars_paid_in_taka(self):
        self.bill_paid_in_taka("12000")
        f = self.fix()
        self.assertEqual((f.taka, f.usd), (D("2000"), D("16.67")))

    def test_the_dollars_paid_in_dollars_need_nothing(self):
        self.bill_paid_in_taka("10000")
        CardEntry.objects.create(card=self.card, kind="pay", route="direct", usd=D("30"), usd_rate=D("121"), amount=D("3630"), date=date(2026, 12, 11))
        self.assertIsNone(self.fix())

    def test_paid_in_taka_before_the_bill_was_made(self):
        self.usd("30", date(2026, 12, 1))
        self.pay("3600", date(2026, 12, 3))
        f = self.fix()
        self.assertEqual((f.usd, f.taka, f.due, f.billed), (D("30"), D("3600"), date(2026, 12, 25), True))

    def test_not_on_a_bill_yet(self):
        self.usd("30", date(2026, 12, 10))
        self.pay("3600", date(2026, 12, 12))
        f = self.fix()
        self.assertEqual((f.usd, f.due, f.billed), (D("30"), date(2027, 1, 25), False))

    def test_a_card_without_dollars_has_none(self):
        self.spend("5000", date(2026, 11, 20))
        self.pay("6000", date(2026, 12, 10))
        self.assertIsNone(self.fix())
        self.assertEqual(uf.fixes(self.me, self.today), [])


class StepTests(Base):
    def setUp(self):
        super().setUp()
        self.bill_paid_in_taka()
        self.f = self.fix()

    def test_the_steps(self):
        f, d = self.f, date
        self.assertIsNone(f.step(at(d(2026, 12, 17), 23)))
        self.assertEqual(f.step(at(d(2026, 12, 18), 0)), "d7")
        self.assertEqual(f.step(at(d(2026, 12, 22), 10)), "d3")
        self.assertEqual(f.step(at(d(2026, 12, 24), 10)), "d1")
        self.assertEqual(f.step(at(d(2026, 12, 25), 17, 59)), "d1")
        self.assertEqual(f.step(at(d(2026, 12, 25), 18, 30)), "h6")
        self.assertEqual(f.step(at(d(2026, 12, 25), 21)), "h3")
        self.assertEqual(f.step(at(d(2026, 12, 25), 23, 10)), "h1")
        self.assertEqual(f.step(at(d(2026, 12, 25), 23, 30)), "m30")
        self.assertEqual(f.step(at(d(2026, 12, 25), 23, 50)), "m15")
        self.assertEqual(f.step(at(d(2026, 12, 26), 0, 1)), "late")
        self.assertEqual(f.next_step(at(d(2026, 12, 25), 18, 30)), at(d(2026, 12, 25), 21))
        self.assertEqual(f.next_step(at(d(2026, 12, 25), 23, 50)), at(d(2026, 12, 26), 0))

    def test_time_left_in_words(self):
        f = self.f
        self.assertEqual(uf.left_text(f.left(at(date(2026, 12, 18), 9)), 7), "7 days")
        self.assertEqual(uf.left_text(f.left(at(date(2026, 12, 25), 18, 40))), "5 h 20 min")
        self.assertEqual(uf.left_text(f.left(at(date(2026, 12, 25), 23, 48))), "12 min")


class EmailTests(Base):
    def setUp(self):
        super().setUp()
        self.bill_paid_in_taka()

    def test_each_step_once_and_a_missed_one_isnt_sent_later(self):
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 16), 9)), "nothing")       # 9 days before: too early
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 18), 9)), "sent")
        m = mail.outbox[-1]
        self.assertIn("7 days left: call the bank to move ৳3,600 to City Amex's dollar part", m.subject)
        self.assertIn("Call City Bank: move ৳3,600 to the dollar part ($30)", m.body)
        self.assertIn("/cards/%s/#usd-fix" % self.card.pk, m.body)
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 18), 15)), "nothing")      # the same step: once
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 21, 5)), "sent")       # 3 h before (d3, d1, h6 missed)
        self.assertIn("2 h 55 min left", mail.outbox[-1].subject)
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 22)), "nothing")
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 23, 46)), "sent")
        self.assertIn("14 min left", mail.outbox[-1].subject)
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 26), 8)), "sent")
        self.assertIn("Late: City Amex's dollar part still shows unpaid", mail.outbox[-1].subject)
        self.assertEqual(len(mail.outbox), 4)

    def test_ticked_off_no_more(self):
        uf.apply(self.fix())
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 23, 50)), "nothing")
        self.assertEqual(mail.outbox, [])

    def test_alerts_off_sends_nothing(self):
        UserProfile.objects.filter(user=self.me).update(card_alerts=False)
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 23, 50)), "nothing")

    def test_opening_the_app_sends_it_and_looks_again_at_the_next_step(self):
        self.at(date(2026, 12, 25), 18, 10)
        UserProfile.objects.filter(user=self.me).update(card_alerts_checked_on=date(2026, 12, 25))     # (the day's other email: sent)
        self.client.get(reverse("card_today"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("5 h 50 min left", mail.outbox[0].subject)
        cache.delete(f"usdfix-lock:{self.me.pk}")
        self.at(date(2026, 12, 25), 20)
        self.client.get(reverse("card_today"))                 # before the next step: not even looked at
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(cache.get(uf.NEXT_KEY.format(self.me.pk)), at(date(2026, 12, 25), 21))
        cache.delete(f"usdfix-lock:{self.me.pk}")
        self.at(date(2026, 12, 25), 21, 1)
        self.client.get(reverse("card_today"))
        self.assertEqual(len(mail.outbox), 2)

    def test_a_new_payment_looks_again_at_once(self):
        cache.set(uf.NEXT_KEY.format(self.me.pk), at(date(2026, 12, 27), 0))
        self.pay("100", date(2026, 12, 16))
        self.assertIsNone(cache.get(uf.NEXT_KEY.format(self.me.pk)))

    def test_the_scheduled_command_sends_them_too(self):
        self.at(date(2026, 12, 24), 9)
        call_command("send_card_alerts", stdout=mock.MagicMock())
        self.assertTrue(any("1 day left" in m.subject for m in mail.outbox))


class QuietHoursTests(Base):
    """Quiet hours (the worker, at night): only the last hour's steps go; the rest wait for the morning."""

    def setUp(self):
        super().setUp()
        self.bill_paid_in_taka()            # the last day: 25 Dec (it runs out at midnight)

    def test_a_midnight_step_waits_for_the_morning(self):
        night, morning = at(date(2026, 12, 24), 0, 5), at(date(2026, 12, 24), 7)
        self.assertEqual(uf.send(self.me, night, quiet_until=morning), "nothing")          # "1 day left": held
        self.assertEqual(cache.get(uf.NEXT_KEY.format(self.me.pk)), morning)               # …and looked at again at 7
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 24), 7, 1)), "sent")
        self.assertIn("1 day left", mail.outbox[-1].subject)

    def test_the_last_hour_comes_through(self):
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 25), 23, 5), quiet_until=at(date(2026, 12, 26), 7)), "sent")
        self.assertIn("55 min left", mail.outbox[-1].subject)

    def test_late_waits_too(self):
        uf.send(self.me, at(date(2026, 12, 25), 23, 50))                                    # the last steps: done
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 26), 0, 5), quiet_until=at(date(2026, 12, 26), 7)), "nothing")
        self.assertEqual(uf.send(self.me, at(date(2026, 12, 26), 7, 2)), "sent")
        self.assertIn("Late:", mail.outbox[-1].subject)


class TickTests(Base):
    def test_ticking_it_off_splits_the_payment(self):
        p = self.bill_paid_in_taka()
        before = sv.card_state(self.card, self.today)
        r = self.client.post(reverse("card_usd_fix", args=[self.card.pk]), {"next": reverse("card_dashboard")})
        self.assertRedirects(r, reverse("card_dashboard"), fetch_redirect_response=False)
        p.refresh_from_db()
        part = CardEntry.objects.get(card=self.card, kind="pay", usd__isnull=False)
        self.assertEqual((p.amount, p.usd), (D("10000"), None))
        self.assertEqual((part.amount, part.usd, part.usd_rate, part.date, part.wallet), (D("3600"), D("30"), D("120"), p.date, self.wallet))
        st = sv.card_state(self.card, self.today)
        self.assertEqual((st.owed, st.paid), (before.owed, before.paid))         # the same in taka
        self.assertEqual(st.usd.owed, D("0"))
        self.assertFalse([e for e in st.events if e.kind == "fx"])               # no rate difference
        self.assertIsNone(self.fix())

    def test_a_payment_only_for_the_dollars_turns_into_dollars(self):
        self.usd("30", date(2026, 11, 20))
        p = self.pay("3600", date(2026, 12, 10))
        uf.apply(self.fix())
        p.refresh_from_db()
        self.assertEqual((p.amount, p.usd, p.usd_rate), (D("3600"), D("30"), D("120")))
        self.assertEqual(CardEntry.objects.filter(kind="pay").count(), 1)

    def test_the_bank_moved_it_at_another_rate(self):
        self.bill_paid_in_taka()
        self.client.post(reverse("card_usd_fix", args=[self.card.pk]), {"usd": "30", "taka": "3660"})
        part = CardEntry.objects.get(card=self.card, kind="pay", usd__isnull=False)
        self.assertEqual((part.amount, part.usd_rate), (D("3660"), D("122")))
        st = sv.card_state(self.card, self.today)
        self.assertEqual(st.usd.owed, D("0"))
        self.assertEqual([e.owed for e in st.events if e.kind == "fx"], [D("60")])

    def test_part_moved_the_rest_still_waits(self):
        self.bill_paid_in_taka()
        r = self.client.post(reverse("card_usd_fix", args=[self.card.pk]), {"usd": "10"}, follow=True)
        self.assertContains(r, "$20 more is still to move")
        self.assertEqual(self.fix().usd, D("20"))

    def test_back_in_taka(self):
        p = self.bill_paid_in_taka()
        part, _u = uf.apply(self.fix())
        r = self.client.get(reverse("card_entry_detail", args=[part.pk]))
        self.assertContains(r, "Paid in taka, really?")
        r = self.client.post(reverse("card_usd_unfix", args=[part.pk]))
        self.assertRedirects(r, reverse("card_entry_detail", args=[p.pk]), fetch_redirect_response=False)
        p.refresh_from_db()
        self.assertEqual((p.amount, p.usd), (D("13600"), None))
        self.assertFalse(CardEntry.objects.filter(pk=part.pk).exists())
        self.assertEqual(self.fix().usd, D("30"))

    def test_nothing_to_move(self):
        r = self.client.post(reverse("card_usd_fix", args=[self.card.pk]), follow=True)
        self.assertContains(r, "Nothing to move on City Amex")

    def test_someone_elses_card(self):
        other = User.objects.create_user("x", "x@example.com", PW)
        c = Card.objects.create(user=other, name="Theirs", statement_day=5, due_day=25, usd_rate=D("120"))
        self.assertEqual(self.client.post(reverse("card_usd_fix", args=[c.pk])).status_code, 404)


class PageTests(Base):
    def test_shown_on_the_dashboard_today_and_the_card(self):
        self.bill_paid_in_taka()
        for url in (reverse("card_dashboard"), reverse("card_today"), reverse("card_detail", args=[self.card.pk])):
            r = self.client.get(url)
            self.assertContains(r, "Call City Bank: move <strong>৳3,600</strong> to the dollar part", msg_prefix=url)
            self.assertContains(r, "Customer care moved it — the dollar part is paid")
            self.assertContains(r, "9 days left")
            self.assertContains(r, reverse("card_usd_fix", args=[self.card.pk]))
        self.assertContains(r, "but the bank still counts $30 in dollars as unpaid")

    def test_the_last_day_counts_down(self):
        self.bill_paid_in_taka()
        self.at(date(2026, 12, 25), 20)
        r = self.client.get(reverse("card_today"))
        self.assertContains(r, 'data-tone="critical"')
        self.assertContains(r, "4 h left")
        self.assertContains(r, 'x-text="left"')

    def test_late(self):
        self.bill_paid_in_taka()
        self.at(date(2026, 12, 27), 9)
        r = self.client.get(reverse("card_dashboard"), {"part": "all"})
        self.assertContains(r, "ask them to take off any late fee")

    def test_paying_in_taka_says_so(self):
        self.usd("30", date(2026, 11, 20))
        self.spend("10000", date(2026, 11, 21))
        r = self.client.post(reverse("card_entry_add", args=[self.card.pk, "pay"]),
                             {"card": self.card.pk, "date": "2026-12-16", "amount": "13600", "route": "direct", "wallet": self.wallet.pk}, follow=True)
        self.assertContains(r, "$30 of City Amex&#x27;s bill is in dollars. Call City Bank&#x27;s customer care")
