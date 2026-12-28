"""The day and time a merchant said they'd give the money back (promise.py): set on the payment, counted in the plan, and — when it
isn't there by then — an email to them, an alert and an email to you, each once. No real emails: Django's test outbox."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal as D
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs
from apps.notifications.models import Notification
from apps.wallets.models import Wallet

from .. import open_money as om
from .. import plan as pl
from .. import promise as pr
from .. import services as sv
from .. import turnaround as tr
from ..forms import EntryForm
from ..models import Card, CardEntry, EntryKind, Merchant, MerchantReturn

PW = "Str0ng!pass-xyz"


def at(day, hour=12, minute=0, month=12, year=2026):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


class PromiseBase(TestCase):
    """26 Dec 2026, 3:20 pm. UCB: bill on the 20th, pay by the 10th. City: bill on the 5th, pay by the 25th."""

    def setUp(self):
        from django.contrib.auth import get_user_model

        cache.clear()
        self.go(at(26, 15, 20))
        self.me = get_user_model().objects.create_user("me", "me@example.com", PW)
        UserProfile.objects.update_or_create(user=self.me, defaults={"card_plan": {"monthly": "10000"}, "card_alerts": True})
        self.client.force_login(self.me)
        start = date(2026, 1, 1)
        self.ucb = Card.objects.create(user=self.me, name="UCB", limit=D(200000), statement_day=20, due_day=10, opening_date=start)
        self.city = Card.objects.create(user=self.me, name="City", limit=D(200000), statement_day=5, due_day=25, opening_date=start)
        self.rahim = Merchant.objects.create(user=self.me, name="Rahim", email="rahim@example.com", fee_rate=0)
        self.bank = Wallet.objects.create(user=self.me, name="Bank", kind="bank", opening_date=start)
        self.site(promise_before=0)                  # the word before the time has its own tests (test_claims.SoonTests)

    def go(self, now):
        if getattr(self, "_p", None):
            self._p.stop()
        else:
            self.addCleanup(lambda: self._p.stop())
        self._p = mock.patch("django.utils.timezone.now", return_value=now)
        self._p.start()
        self.now = now

    def pay(self, back=None, amount=50000, card=None, merchant=None, day=None, taken=None):
        e = CardEntry(card=card or self.ucb, kind=EntryKind.MERCHANT, merchant=merchant or self.rahim, amount=D(amount), date=day or timezone.localdate(), taken_at=taken)
        pr.stamp(e, back)
        e.save()
        return e

    def back(self, amount, merchant=None):
        return MerchantReturn.objects.create(merchant=merchant or self.rahim, wallet=self.bank, amount=D(amount), date=timezone.localdate())

    def look(self, now=None):
        """The worker's minute: (what run_all says, who was emailed)."""
        if now:
            self.go(now)
        mail.outbox.clear()
        n = pr.run_all(self.now)
        return n, sorted(m.to[0] for m in mail.outbox)

    def site(self, **kw):
        s = ServerSettings.current()
        for k, v in kw.items():
            setattr(s, k, v)
        s.save()


class FormTests(PromiseBase):
    def post(self, url=None, **data):
        d = {"card": self.ucb.pk, "merchant": self.rahim.pk, "amount": "50000", "date": "2026-12-26", "then": "later", **data}
        return self.client.post(url or reverse("card_entry_add", args=[self.ucb.pk, "merchant"]), d)

    def test_saved_with_both_times(self):
        r = self.post(taken_at="15:05", back_day="2026-12-27", back_time="17:00")
        self.assertEqual(r.status_code, 302, r.content.decode()[-1500:])
        e = CardEntry.objects.get()
        self.assertEqual((e.taken_at, e.back_at, e.back_look, e.back_told), (time(15, 5), at(27, 17), at(27, 17), 0))
        r = self.client.get(r.url)
        self.assertContains(r, "Rahim gives the money back on 27 Dec, 5:00 PM.")
        self.assertContains(r, "Not back by then? Rahim gets an email, and you get an alert and an email.")
        self.assertContains(r, "took it at 3:05 PM")
        self.assertContains(self.client.get(reverse("card_entry_detail", args=[e.pk])), "27 Dec 2026, 5:00 PM")

    def test_the_time_now_is_filled_in(self):
        r = self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "merchant"]))
        self.assertEqual((r.context["guide"]["takenAt"], r.context["guide"]["usualTime"]), ("15:20", "18:00"))
        self.assertEqual(r.context["guide"]["needBy"][str(self.ucb.pk)], "2027-02-10")
        self.assertNotIn("taken_at", self.client.get(reverse("card_entry_add", args=[self.ucb.pk, "spend"])).context["form"].fields)

    def test_none_of_it_is_needed(self):
        self.assertEqual(self.post().status_code, 302)
        e = CardEntry.objects.get()
        self.assertEqual((e.taken_at, e.back_at, e.back_look), (None, None, None))

    def test_a_day_alone_gets_the_admins_hour(self):
        self.site(promise_hour=20)
        self.post(back_day="2026-12-28")
        self.assertEqual(CardEntry.objects.get().back_at, at(28, 20))

    def test_what_cant_be(self):
        for data, name, word in (({"back_time": "17:00"}, "back_day", "Pick the day too."),
                                 ({"back_day": "2026-12-26", "back_time": "15:00", "taken_at": "14:00"}, "back_day", "over already"),
                                 ({"back_day": "2026-12-25", "back_time": "15:00"}, "back_day", "before you paid them"),
                                 ({"back_day": "2028-12-28"}, "back_day", "more than a year"),
                                 ({"back_day": "2026-12-27", "back_time": "99:00"}, "back_time", "valid time")):
            r = self.post(**data)
            self.assertEqual(r.status_code, 200, data)
            self.assertIn(word, " ".join(r.context["form"].errors[name]), data)
        self.assertFalse(CardEntry.objects.exists())

    def test_given_back_already_needs_no_time(self):
        self.post(then="back", then_wallet=self.bank.pk, back_day="2026-12-27", back_time="17:00")
        self.assertIsNone(CardEntry.objects.get().back_at)

    def test_editing(self):
        e = self.pay(at(27, 17))
        CardEntry.objects.filter(pk=e.pk).update(back_told=2, back_look=None)
        url = reverse("card_entry_edit", args=[e.pk])
        r = self.client.get(url)
        self.assertEqual((r.context["guide"]["backDay"], r.context["guide"]["backTime"]), ("2026-12-27", "17:00"))
        self.go(at(28, 9))                                                       # the time is over: the rest can still be changed
        self.assertEqual(self.post(url, back_day="2026-12-27", back_time="17:00", note="rent").status_code, 302)
        e.refresh_from_db()
        self.assertEqual((e.note, e.back_at, e.back_told, e.back_look), ("rent", at(27, 17), 2, None))       # …without starting again
        self.post(url, back_day="2026-12-29", back_time="10:30")
        e.refresh_from_db()
        self.assertEqual((e.back_at, e.back_told, e.back_look), (at(29, 10, 30), 0, at(29, 10, 30)))
        self.post(url)
        e.refresh_from_db()
        self.assertIsNone(e.back_at)

    def test_too_late_for_the_bill(self):
        r = self.client.get(self.post(back_day="2027-02-10", back_time="10:00").url)
        self.assertContains(r, "too late for the UCB bill, due 10 Feb")

    def test_the_limit_is_still_kept(self):
        r = self.post(amount="200001", back_day="2026-12-27")
        self.assertIn("amount", r.context["form"].errors)

    def test_another_kind_has_no_such_fields(self):
        for kind in EntryKind.values:
            if kind not in (EntryKind.MERCHANT, EntryKind.ADJUST):
                self.assertFalse({"taken_at", "back_day", "back_time"} & set(EntryForm(user=self.me, kind=kind).fields), kind)


class ItsTimeTests(PromiseBase):
    def test_at_that_minute_both_are_told_once(self):
        self.pay(at(27, 17), taken=time(15, 5))
        self.assertEqual(self.look(at(27, 16, 59)), (0, []))
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(self.look(at(27, 17)), (1, ["me@example.com", "rahim@example.com"]))
        to_him = next(m for m in mail.outbox if m.to == ["rahim@example.com"])
        self.assertIn("৳50,000 was to be back by 27 Dec, 5:00 PM", to_him.subject)
        self.assertIn("You said you'd give back ৳50,000 by 27 Dec, 5:00 PM. me hasn't received it yet.", to_him.body)
        self.assertEqual((to_him.reply_to, to_him.bcc), (["me@example.com"], []))                # you get your own
        self.assertEqual([a[2] for a in to_him.attachments], ["application/pdf"])
        mine = next(m for m in mail.outbox if m.to == ["me@example.com"])
        self.assertIn("Rahim hasn't given back ৳50,000", mine.subject)
        self.assertIn("Rahim was emailed just now at rahim@example.com", mine.body)
        self.assertIn("needed for the UCB bill by 10 Feb", mine.alternatives[0][0])
        (n,) = Notification.objects.filter(user=self.me)
        self.assertEqual((n.title, n.level), ("Rahim hasn't given back ৳50,000", "critical"))
        for m in (1, 2, 60):
            self.assertEqual(self.look(at(27, 17) + timedelta(minutes=m)), (0, []))

    def test_again_each_day_three_times_in_all(self):
        self.pay(at(27, 17))
        sent = [t for t in range(0, 24 * 7) if self.look(at(27, 17) + timedelta(hours=t))[0]]
        self.assertEqual(sent, [0, 24, 48])
        self.assertEqual(Notification.objects.count(), 3)

    def test_money_back_or_a_bill_paid_before_it(self):
        self.pay(at(27, 17))
        self.back(50000)
        self.assertEqual(self.look(at(27, 17)), (0, []))
        e = self.pay(at(28, 17), amount=20000)
        CardEntry.objects.create(card=self.city, kind=EntryKind.PAY, route="merchant", merchant=self.rahim, amount=D(20000), date=date(2026, 12, 27))
        self.assertEqual(self.look(at(28, 17)), (0, []))
        self.assertFalse(Notification.objects.exists())
        e.refresh_from_db()
        self.assertEqual((e.back_told, e.back_look), (0, at(29, 17)))              # a look once a day, for a while
        MerchantReturn.objects.all().delete()                                      # written down by mistake
        self.assertEqual(self.look(at(29, 17, 5))[0], 1)

    def test_part_of_it_back(self):
        self.pay(at(27, 17))
        self.back(30000)
        self.look(at(27, 17))
        self.assertIn("৳20,000", mail.outbox[0].subject)

    def test_the_paisa_they_keep_isnt_late_money(self):
        self.pay(at(27, 17), amount=D("50000.40"))
        self.back(50000)
        self.assertEqual(self.look(at(27, 17)), (0, []))

    def test_two_payments_go_in_one_email(self):
        self.pay(at(27, 17), amount=10000)
        self.pay(at(27, 17), amount=15000)
        self.pay(at(29, 9), amount=7000)
        self.assertEqual(self.look(at(27, 17))[0], 1)
        self.assertIn("৳25,000", next(m for m in mail.outbox if m.to == ["me@example.com"]).subject)
        self.assertIn("Another ৳7,000 is with you too, for later.", next(m for m in mail.outbox if m.to != ["me@example.com"]).body)

    def test_a_new_time_starts_again(self):
        e = self.pay(at(27, 17))
        self.look(at(27, 17))
        pr.set_time([e], at(28, 10))
        self.assertEqual(self.look(at(28, 9, 59))[0], 0)
        self.assertEqual(self.look(at(28, 10))[0], 1)

    def test_no_email_for_them(self):
        Merchant.objects.filter(pk=self.rahim.pk).update(email="", phone="01711000000")
        self.pay(at(27, 17))
        self.assertEqual(self.look(at(27, 17)), (1, ["me@example.com"]))
        self.assertIn("Rahim has no email saved", mail.outbox[0].body)
        self.assertIn("https://wa.me/8801711000000", mail.outbox[0].alternatives[0][0])

    def test_their_reminders_off(self):
        Merchant.objects.filter(pk=self.rahim.pk).update(mail_on=False)
        self.pay(at(27, 17))
        self.assertEqual(self.look(at(27, 17))[1], ["me@example.com"])

    def test_your_card_emails_off(self):
        UserProfile.objects.filter(user=self.me).update(card_alerts=False)
        self.pay(at(27, 17))
        self.assertEqual(self.look(at(27, 17))[1], ["rahim@example.com"])
        self.assertEqual(mail.outbox[0].bcc, ["me@example.com"])                   # a copy, as with their other reminders
        self.assertEqual(Notification.objects.count(), 1)

    def test_on_their_phone_too(self):
        from apps.core import texting

        Merchant.objects.filter(pk=self.rahim.pk).update(phone="01711000000", text_via=texting.SMS)
        self.pay(at(27, 17))
        with mock.patch("apps.cards.merchant_text.can_text", return_value=True), mock.patch("apps.core.texting.send", return_value=texting.Result(True)) as send:
            self.look(at(27, 17))
        self.assertEqual(send.call_args.args[:2], (texting.SMS, "01711000000"))
        self.assertIn("50,000", send.call_args.args[2])

    def test_the_mail_server_down(self):
        e = self.pay(at(27, 17))
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("down")), self.assertLogs("apps.cards.promise", "ERROR"):
            self.assertEqual(self.look(at(27, 17))[0], 0)
        e.refresh_from_db()
        self.assertEqual((e.back_told, e.back_look), (0, at(27, 17, 15)))
        self.assertEqual(self.look(at(27, 17, 15))[0], 1)
        self.assertEqual(Notification.objects.count(), 1)

    def test_a_time_long_past_isnt_sent_to_them(self):
        """The server was off for a while, or an old backup was restored: only you hear."""
        self.pay(at(27, 17))
        self.assertEqual(self.look(at(8, 9, month=1, year=2027)), (1, ["me@example.com"]))

    def test_two_workers_at_once(self):
        self.pay(at(27, 17))
        self.go(at(27, 17))
        real, twice = pr._late, []

        def late(row, until):
            if not twice:
                twice.append(pr.run(self.me, self.now))
            return real(row, until)

        with mock.patch.object(pr, "_late", side_effect=late):
            self.assertEqual(pr.run(self.me, self.now), 1)
        self.assertEqual((twice, len(mail.outbox)), ([0], 2))

    def test_quiet_hours(self):
        self.pay(at(27, 23, 30))
        self.assertEqual(self.look(at(27, 23, 30))[0], 1)                          # the time you set: it goes
        self.assertEqual(self.look(at(28, 23, 30))[0], 0)                          # the next ones wait for the morning
        self.assertEqual(self.look(at(29, 7, 0))[0], 1)
        self.site(quiet_promise=False)
        self.pay(at(29, 23, 30), amount=3000)
        self.assertEqual(self.look(at(29, 23, 45))[0], 0)
        self.assertEqual(self.look(at(30, 7, 1))[0], 1)

    def test_the_admins_numbers(self):
        self.site(promise_wait=30, promise_again=0)
        self.pay(at(27, 17))
        self.assertEqual([self.look(at(27, 17) + timedelta(minutes=m))[0] for m in (0, 29, 30, 31, 24 * 60 + 40)], [0, 0, 1, 0, 0])
        self.site(promise_most=0)
        self.pay(at(29, 17))
        self.assertEqual(self.look(at(29, 18)), (0, []))
        self.assertEqual((pr.bells(self.me, self.now), pr.told_text(self.me, self.rahim)), ([], ""))

    def test_someone_elses_merchant(self):
        from django.contrib.auth import get_user_model

        other = get_user_model().objects.create_user("other", "other@example.com", PW)
        e = self.pay(at(27, 17))
        self.client.force_login(other)
        self.assertEqual(self.client.post(reverse("card_promise", args=[self.rahim.pk]), {"day": "2026-12-29"}).status_code, 404)
        e.refresh_from_db()
        self.assertEqual(e.back_at, at(27, 17))
        self.assertEqual(pr.run(other, at(27, 18)), 0)

    def test_the_worker_runs_it(self):
        self.pay(at(27, 17))
        self.go(at(27, 17))
        s = ServerSettings.current()
        names = [n for n, _f in jobs._due_jobs(s, timezone.localtime(self.now))]
        self.assertIn("merchant promises", names)
        self.assertIn("merchant promises", [n for n, _f in jobs._due_jobs(s, timezone.localtime(at(27, 23, 5)), quiet=True)])

    def test_without_the_worker_a_page_does(self):
        self.pay(at(27, 17))
        self.go(at(27, 17, 1))
        with mock.patch.object(jobs, "background", return_value=True):
            self.client.get(reverse("card_merchants"))
        self.assertEqual([m for m in mail.outbox if m.to == ["rahim@example.com"]], [])
        self.client.get(reverse("card_merchants"))
        self.assertEqual(len([m for m in mail.outbox if m.to == ["rahim@example.com"]]), 1)

    def test_the_bell_puts_itself_right(self):
        from apps.notifications.services import scan

        self.pay(at(27, 17))
        self.look(at(27, 17))
        scan(self.me, timezone.localdate())
        rows = Notification.objects.filter(user=self.me, key__startswith="card:promise:")
        self.assertEqual([n.read_at for n in rows], [None])                        # said once, still open
        self.back(50000)
        scan(self.me, timezone.localdate())
        self.assertIsNotNone(rows.get().read_at)


class PagesTests(PromiseBase):
    def test_setting_a_time_on_their_page(self):
        a, b = self.pay(amount=10000), self.pay(amount=5000)
        url = reverse("card_promise", args=[self.rahim.pk])
        self.client.post(url, {"entry": a.pk, "day": "2026-12-28", "time": "11:30"})
        a.refresh_from_db(), b.refresh_from_db()
        self.assertEqual((a.back_at, b.back_at), (at(28, 11, 30), None))
        self.client.post(url, {"day": "2026-12-29", "time": ""})                   # no payment said: all they hold; no time: 6 pm
        a.refresh_from_db(), b.refresh_from_db()
        self.assertEqual((a.back_at, b.back_at), (at(29, 18), at(29, 18)))
        for bad in ({"day": ""}, {"day": "2026-12-26", "time": "10:00"}, {"day": "2026-12-28", "time": "25:99"}, {"day": "9999-99-99"}, {"day": "2026-01-01"}):
            self.client.post(url, bad)
            a.refresh_from_db()
            self.assertEqual(a.back_at, at(29, 18), bad)
        self.client.post(url, {"entry": a.pk, "day": "", "clear": "1"})
        a.refresh_from_db()
        self.assertEqual((a.back_at, a.back_look), (None, None))
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_whats_coming_back_is_listed(self):
        self.pay(at(27, 17))
        for name in ("card_dashboard", "card_plan", "card_today"):
            r = self.client.get(reverse(name), {"part": "all"})
            self.assertEqual([(p.merchant, p.amount, p.days) for p in r.context["promises"]], [(self.rahim, D(50000), 1)], name)
            self.assertContains(r, "Money coming back to you", msg_prefix=name)
        self.assertContains(self.client.get(reverse("card_merchants")), "They'll give it back 27 Dec, 5:00 PM")

    def test_asked_from_that_time_not_before(self):
        self.pay(at(29, 17), day=date(2026, 12, 20))
        ask = lambda: [(b.promised, b.told) for b in om.waiting(sv.merchant_rows(self.me, timezone.localdate()), timezone.localdate(), self.data())]      # noqa: E731
        self.go(at(29, 16, 59))
        self.assertEqual(ask(), [])                                                # nine days old, and still not asked
        self.go(at(29, 17))
        self.assertEqual(ask(), [(at(29, 17), False)])
        self.assertContains(self.client.get(reverse("card_today")), "They said 29 Dec, 5:00 PM.")
        self.look()
        self.assertEqual(ask(), [(at(29, 17), True)])

    def data(self):
        return UserProfile.objects.get(user=self.me).card_plan

    def test_a_new_time_after_not_yet(self):
        self.pay(day=date(2026, 12, 20))
        self.client.post(reverse("card_money_back", args=[self.rahim.pk]), {"answer": "notyet"})
        self.client.post(reverse("card_promise", args=[self.rahim.pk]), {"day": "2026-12-27", "time": "09:00"})
        self.assertEqual(self.data()["back_quiet"], {})
        self.go(at(27, 9))
        self.assertEqual(len(om.waiting(sv.merchant_rows(self.me, date(2026, 12, 27)), date(2026, 12, 27), self.data())), 1)

    def test_let_them_keep_it_and_the_time_goes(self):
        e = self.pay(at(26, 15), day=date(2026, 12, 20))
        self.client.post(reverse("card_money_back", args=[self.rahim.pk]), {"answer": "hold"})
        e.refresh_from_db()
        self.assertIsNone(e.back_at)

    def test_the_plan_counts_on_that_day(self):
        CardEntry.objects.create(card=self.city, kind=EntryKind.SPEND, amount=D(40000), date=date(2026, 12, 27))       # on the 5 Jan bill, by the 25th
        self.go(at(28, 10))

        def bill():
            p = pl.simulate(pl.prepare(self.me, timezone.localdate()), D(0), {})
            b = next(b for b in p.bills if b.card == self.city and b.due == date(2027, 1, 25))
            return [x.comes for x in b.parts if x.kind == "merchant"], [(w.ready, w.days) for w in p.waits if w.bill is b]

        e = self.pay(day=date(2026, 12, 21))
        self.assertEqual(bill(), ([None], []))                                     # nothing known: any day
        pr.set_time([e], at(24, 9, month=1, year=2027))
        self.assertEqual(bill(), ([date(2027, 1, 24)], []))
        pr.set_time([e], at(25, 9, month=1, year=2027))                            # on the pay-by date: too late to be sure
        self.assertEqual(bill(), ([], [(date(2027, 1, 25), 0)]))
        self.assertEqual(tr.said(CardEntry.objects.get(pk=e.pk)), date(2027, 1, 25))

    def test_a_missed_day_falls_back_on_their_usual(self):
        e = self.pay(at(27, 9), day=date(2026, 12, 26))
        rows, t = sv.merchant_rows(self.me, date(2026, 12, 28)), {self.rahim.pk: tr.Turn([5, 5])}
        self.assertEqual(tr.arrivals(rows, t, date(2026, 12, 28)), {self.rahim.pk: [(date(2026, 12, 31), D(50000), self.ucb.pk)]})
        self.assertEqual(tr.arrivals(rows, {}, date(2026, 12, 28)), {})
        self.assertIsNotNone(e.back_at)

    def test_in_bangla(self):
        UserProfile.objects.filter(user=self.me).update(language="bn")
        self.pay(at(27, 17))
        self.look(at(27, 17))
        mine = next(m for m in mail.outbox if m.to == ["me@example.com"])
        self.assertNotIn("hasn't given back", mine.subject)
        him = next(m for m in mail.outbox if m.to == ["rahim@example.com"])
        self.assertIn(" · ", him.subject)
        self.assertNotIn("You said", him.body.split("— — —")[0])
