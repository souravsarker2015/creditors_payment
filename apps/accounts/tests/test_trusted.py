"""The trusted person (trusted.py): when they can ask, who is told, what opens and what never does."""
import re
import time
from datetime import timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts import trusted
from apps.accounts.models import EventKind, SecurityEvent, SecuritySettings, TrustedPerson, UserProfile
from apps.creditors.models import Creditor
from apps.creditors.models import Transaction as CTx
from apps.debtors.models import Debtor
from apps.debtors.models import Transaction as DTx
from apps.notifications.models import Notification
from apps.wallets.models import Wallet

PW = "pass-12345-word"
PHONE = "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"


@override_settings(SITE_URL="https://fin.example")
class TrustedTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rina", "rina@example.com", PW, first_name="Rina")
        UserProfile.objects.filter(user=self.user).update(language="en")
        today = timezone.localdate()
        d = Debtor.objects.create(user=self.user, name="Hasan", phone="01711111111")
        DTx.objects.create(debtor=d, transaction_type=DTx.LEND, amount=D("5000"), date=today)
        c = Creditor.objects.create(user=self.user, name="Uncle", phone="01822222222")
        CTx.objects.create(creditor=c, transaction_type=CTx.BORROW, amount=D("7000"), date=today)
        Wallet.objects.create(user=self.user, name="Cash", opening_balance=D("1234"), opening_date=today)
        self.helper = Client()

    def person(self, quiet=40, **kw):
        t = TrustedPerson.objects.create(**{"user": self.user, "name": "Karim", "email": "karim@example.com", "language": "en", "quiet_days": 30, "wait_days": 7,
                                            "shows": ["owed", "owe", "cards", "wallets"], "key": trusted.new_key(), "stop_key": trusted.new_key(), **kw})
        UserProfile.objects.filter(user=self.user).update(used_at=timezone.now() - timedelta(days=quiet))
        return t

    def url(self, t):
        return reverse("trusted_page", args=[t.key])

    def code_in(self, t, client=None):
        """Types the emailed code."""
        c = client or self.helper
        c.post(self.url(t), {"action": "send"})
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].subject).group()
        self.assertEqual(mail.outbox[-1].to, ["karim@example.com"])
        return c.post(self.url(t), {"action": "code", "code": code})

    def ask(self, t):
        self.code_in(t)
        self.helper.post(self.url(t), {"action": "ask"})
        t.refresh_from_db()
        return t

    def later(self, t, **ago):
        """As if they had asked that long ago."""
        back = timedelta(**ago)
        TrustedPerson.objects.filter(pk=t.pk).update(asked_at=t.asked_at - back, opens_at=t.opens_at - back)
        UserProfile.objects.filter(user=self.user).update(used_at=timezone.now() - timedelta(days=60))
        t.refresh_from_db()

    # ── the owner's side ──
    def owner(self):
        c = Client(HTTP_USER_AGENT=PHONE)
        c.post(reverse("login"), {"username": "rina", "password": PW})
        s = c.session
        s["2fa_fresh"] = time.time()
        s.save()
        return c

    FORM = {"name": "Karim", "email": "karim@example.com", "language": "bn", "quiet_days": 30, "wait_days": 7, "shows": ["owe", "cards"], "note": "Papers are in the blue box"}

    def test_adding_someone_emails_them_and_tells_the_owner(self):
        c = self.owner()
        mail.outbox.clear()
        self.assertRedirects(c.post(reverse("trusted_add"), self.FORM), reverse("trusted_people"))
        t = TrustedPerson.objects.get()
        to = {m.to[0]: m for m in mail.outbox}
        self.assertIn("https://fin.example" + self.url(t), to["karim@example.com"].body)
        self.assertIn("Karim", to["rina@example.com"].body)
        self.assertNotIn(t.key, to["rina@example.com"].body)
        self.assertIsNotNone(t.told_at)
        self.assertTrue(SecurityEvent.objects.filter(kind=EventKind.HELPER_ON).exists())
        self.assertContains(c.get(reverse("trusted_people")), "Karim")
        self.assertContains(c.get(reverse("account_settings")), "Karim")

    def test_adding_asks_is_it_you_and_needs_an_email(self):
        c = self.owner()
        s = c.session
        s.pop("2fa_fresh")
        s.save()
        self.assertIn(reverse("two_factor_confirm"), c.get(reverse("trusted_add")).url)
        User.objects.update(email="")
        s["2fa_fresh"] = time.time()
        s.save()
        self.assertEqual(c.post(reverse("trusted_add"), self.FORM).url, reverse("account_settings") + "#email")
        self.assertFalse(TrustedPerson.objects.exists())

    def test_own_email_nothing_ticked_twice_and_a_fourth_are_refused(self):
        c = self.owner()
        self.assertContains(c.post(reverse("trusted_add"), {**self.FORM, "email": "RINA@example.com"}), "your own email")
        self.assertContains(c.post(reverse("trusted_add"), {**self.FORM, "shows": []}), "Tick at least one")
        c.post(reverse("trusted_add"), self.FORM)
        self.assertContains(c.post(reverse("trusted_add"), self.FORM), "added this person already")
        for i in range(4):
            c.post(reverse("trusted_add"), {**self.FORM, "email": f"p{i}@example.com"})
        self.assertEqual(TrustedPerson.objects.count(), 3)

    def test_another_email_gets_a_new_link_and_other_changes_keep_it(self):
        c, t = self.owner(), self.person()
        key = t.key
        c.post(reverse("trusted_edit", args=[t.pk]), {**self.FORM, "wait_days": 14})
        t.refresh_from_db()
        self.assertEqual((t.key, t.wait_days), (key, 14))
        TrustedPerson.objects.update(answer="yes", answered_at=timezone.now())
        c.post(reverse("trusted_edit", args=[t.pk]), {**self.FORM, "email": "new@example.com"})
        t.refresh_from_db()
        self.assertNotEqual(t.key, key)
        self.assertEqual(t.answer, "")
        self.assertEqual(self.helper.get(reverse("trusted_page", args=[key])).status_code, 410)

    def test_someone_elses_person_cant_be_touched(self):
        t = self.person()
        User.objects.create_user("eve", "eve@example.com", PW)
        c = Client()
        c.post(reverse("login"), {"username": "eve", "password": PW})
        for name in ("trusted_remove", "trusted_send", "trusted_answer"):
            self.assertEqual(c.post(reverse(name, args=[t.pk]), {"answer": "yes"}).status_code, 404)
        self.assertEqual(c.get(reverse("trusted_preview", args=[t.pk])).status_code, 404)

    # ── their page ──
    def test_the_link_alone_shows_nothing(self):
        t = self.person(answer="yes", answered_at=timezone.now())
        r = self.helper.get(self.url(t))
        self.assertNotContains(r, "Hasan")
        self.assertNotContains(r, "1,234")
        self.assertEqual(r["Referrer-Policy"], "same-origin")
        self.assertIn("no-store", r["Cache-Control"])
        self.assertNotContains(r, "karim@example.com")
        self.assertEqual(self.helper.get(self.url(t) + "?export=pdf").status_code, 200)
        self.assertNotIn("Content-Disposition", self.helper.get(self.url(t) + "?export=pdf"))
        self.helper.post(self.url(t), {"action": "ask"})
        self.assertFalse(Notification.objects.filter(user=self.user).exists())

    def test_wrong_codes_run_out(self):
        t = self.person()
        self.helper.post(self.url(t), {"action": "send"})
        code = re.search(r"\d{6}", mail.outbox[-1].subject).group()
        wrong = "000000" if code != "000000" else "111111"
        self.assertContains(self.helper.post(self.url(t), {"action": "code", "code": wrong}), "right")
        for _ in range(40):
            r = self.helper.post(self.url(t), {"action": "code", "code": wrong})
        self.assertContains(r, "Too many wrong codes")
        r = self.helper.post(self.url(t), {"action": "code", "code": code})
        self.assertEqual(r.status_code, 200)                     # even the right one now

    def test_a_code_for_one_page_opens_no_other(self):
        t = self.person()
        other = self.person(email="z@example.com", answer="yes", answered_at=timezone.now())
        self.code_in(t)
        self.assertNotContains(self.helper.get(self.url(other)), "Hasan")

    def test_cant_ask_while_the_owner_uses_the_app(self):
        t = self.person(quiet=5)
        self.code_in(t)
        self.assertContains(self.helper.get(self.url(t)), "used FinTrack lately")
        n = len(mail.outbox)
        self.helper.post(self.url(t), {"action": "ask"})
        t.refresh_from_db()
        self.assertIsNone(t.asked_at)
        self.assertEqual(len(mail.outbox), n)

    def test_asking_tells_the_owner_everywhere(self):
        t = self.ask(self.person())
        self.assertEqual(mail.outbox[-1].to, ["rina@example.com"])
        self.assertIn("https://fin.example" + reverse("trusted_stop", args=[t.stop_key]), mail.outbox[-1].body)
        self.assertNotIn(t.key, mail.outbox[-1].body)
        self.assertEqual(Notification.objects.get(user=self.user).level, "critical")
        self.assertEqual((t.opens_at - t.asked_at).days, 7)
        self.assertContains(self.helper.get(self.url(t)), "days left")
        n = len(mail.outbox)
        self.helper.post(self.url(t), {"action": "ask"})
        self.assertEqual(len(mail.outbox), n)

    def test_no_email_out_no_days_counted(self):
        t = self.person()
        self.code_in(t)
        with mock.patch("apps.accounts.trusted._tell_owner", side_effect=OSError):
            self.helper.post(self.url(t), {"action": "ask"})
        t.refresh_from_db()
        self.assertIsNone(t.asked_at)
        self.assertFalse(SecurityEvent.objects.filter(kind=EventKind.HELPER_ASKED).exists())

    def test_reminded_half_way_and_on_the_last_day_once_each(self):
        t = self.ask(self.person())
        mail.outbox.clear()
        trusted.run_due()
        self.assertEqual(mail.outbox, [])
        self.later(t, days=4)
        trusted.run_due()
        trusted.run_due()
        self.assertEqual(len(mail.outbox), 1)
        self.later(t, days=2, hours=5)
        trusted.run_due()
        trusted.run_due()
        self.assertEqual(len(mail.outbox), 2)
        self.assertIn("tomorrow", mail.outbox[-1].subject)

    def warned(self, t):
        """The last-day reminder went out, and that day is over."""
        self.later(t, days=6, hours=5)
        trusted.run_due()
        self.later(t, days=1)

    def test_a_missed_last_reminder_goes_first_and_gives_a_day(self):
        """The server was off for the last days: never opened without that warning."""
        t = self.ask(self.person())
        self.later(t, days=30)
        mail.outbox.clear()
        trusted.run_due()
        trusted.run_due()
        t.refresh_from_db()
        self.assertEqual((t.answer, len(mail.outbox)), ("", 1))
        self.assertIn("tomorrow", mail.outbox[0].subject)
        self.assertAlmostEqual((t.opens_at - timezone.now()).total_seconds(), 86400, delta=60)
        self.later(t, days=1, minutes=5)
        trusted.run_due()
        t.refresh_from_db()
        self.assertEqual(t.answer, "yes")

    def test_with_no_worker_their_own_visit_moves_it_on(self):
        t = self.ask(self.person())
        self.later(t, days=8)
        self.assertNotContains(self.helper.get(self.url(t)), "Hasan")          # the owner is warned, one more day
        self.later(t, days=1, minutes=5)
        self.assertContains(self.helper.get(self.url(t)), "Hasan")

    def test_opens_after_the_days_and_shows_only_whats_ticked(self):
        t = self.ask(self.person(shows=["owed", "wallets"], note="Papers are in the blue box"))
        self.warned(t)
        with mock.patch("apps.core.jobs.background", return_value=True):
            self.assertNotContains(self.helper.get(self.url(t)), "Hasan")      # the worker is there: it tells both first
        mail.outbox.clear()
        trusted.run_due()
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["karim@example.com", "rina@example.com"])
        r = self.helper.get(self.url(t))
        for word in ("Hasan", "01711111111", "৳5,000", "Cash", "৳1,234", "blue box"):
            self.assertContains(r, word)
        self.assertNotContains(r, "Uncle")
        self.assertTrue(SecurityEvent.objects.filter(kind=EventKind.HELPER_SAW).exists())
        self.assertIn("opened the page", mail.outbox[-1].subject)
        n = len(mail.outbox)
        self.helper.get(self.url(t))
        self.assertEqual(len(mail.outbox), n)                                # the first look only
        for fmt in ("pdf", "xlsx"):
            f = self.helper.get(self.url(t) + "?export=" + fmt)
            self.assertIn("attachment", f["Content-Disposition"])
        # looking is not signing in
        self.assertEqual(self.helper.get(reverse("home")).status_code, 302)
        # and it ends
        TrustedPerson.objects.update(answered_at=timezone.now() - timedelta(days=31))
        self.assertNotContains(self.helper.get(self.url(t)), "Hasan")

    def test_an_owner_who_is_back_decides(self):
        t = self.ask(self.person())
        self.later(t, days=8)
        UserProfile.objects.filter(user=self.user).update(used_at=timezone.now())
        trusted.run_due()
        t.refresh_from_db()
        self.assertEqual(t.answer, "")
        self.assertContains(self.helper.get(self.url(t)), "using FinTrack again")
        c = self.owner()
        self.assertContains(c.get(reverse("home")), "Karim asks to look at your money")
        c.post(reverse("trusted_answer", args=[t.pk]), {"answer": "no", "next": "/"})
        self.assertNotContains(c.get(reverse("home")), "Karim asks")
        self.assertContains(self.helper.get(self.url(t)), "closed the page")
        UserProfile.objects.filter(user=self.user).update(used_at=timezone.now() - timedelta(days=90))
        self.helper.post(self.url(t), {"action": "ask"})
        t.refresh_from_db()
        self.assertEqual(t.answer, "no")                                     # rests for a while

    def test_the_owner_lets_them_look_and_closes_it(self):
        t, c = self.person(quiet=0), self.owner()
        c.post(reverse("trusted_answer", args=[t.pk]), {"answer": "yes"})
        self.assertEqual(mail.outbox[-1].to, ["karim@example.com"])
        self.code_in(t)
        self.assertContains(self.helper.get(self.url(t)), "Hasan")
        c.post(reverse("trusted_answer", args=[t.pk]), {"answer": "no"})
        self.assertNotContains(self.helper.get(self.url(t)), "Hasan")

    def test_no_from_the_email_needs_the_button_and_no_sign_in(self):
        t = self.ask(self.person())
        stop, c = reverse("trusted_stop", args=[t.stop_key]), Client()
        self.assertContains(c.get(stop), "Don't allow")
        t.refresh_from_db()
        self.assertEqual(t.answer, "")
        self.assertContains(c.post(stop), "can't look")
        t.refresh_from_db()
        self.assertEqual(t.answer, "no")
        self.assertContains(c.get(stop), "closed already")
        self.assertEqual(c.get(reverse("trusted_stop", args=["nope"])).status_code, 410)

    def test_the_admin_can_turn_it_all_off(self):
        t = self.ask(self.person())
        self.later(t, days=8)
        SecuritySettings.objects.update_or_create(pk=1, defaults={"trusted_people": False})
        trusted.run_due()
        t.refresh_from_db()
        self.assertEqual(t.answer, "")
        self.assertEqual(self.helper.get(self.url(t)).status_code, 410)
        c = self.owner()
        self.assertEqual(c.get(reverse("trusted_people")).status_code, 404)
        self.assertNotContains(c.get(reverse("account_settings")), "Trusted person</a>")

    def test_a_closed_account_opens_nothing(self):
        t = self.ask(self.person())
        self.later(t, days=8)
        User.objects.update(is_active=False)
        trusted.run_due()
        self.assertEqual(self.helper.get(self.url(t)).status_code, 410)

    def test_without_the_owners_email_it_never_opens_by_itself(self):
        t = self.ask(self.person())
        self.later(t, days=8)
        User.objects.update(email="")
        trusted.run_due()
        t.refresh_from_db()
        self.assertEqual(t.answer, "")

    def test_sending_the_link_again_stops_the_old_one(self):
        t, c = self.person(), self.owner()
        c.post(reverse("trusted_send", args=[t.pk]))
        new = TrustedPerson.objects.get()
        self.assertNotEqual(new.key, t.key)
        self.assertIn(new.key, mail.outbox[-1].body)
        self.assertEqual(self.helper.get(self.url(t)).status_code, 410)

    def test_a_page_that_reloads_itself_is_not_the_owner(self):
        c = self.owner()
        old = timezone.now() - timedelta(days=50)
        UserProfile.objects.filter(user=self.user).update(used_at=old)
        page = {"HTTP_ACCEPT": "text/html", "HTTP_SEC_FETCH_MODE": "navigate"}
        c.get(reverse("home"), **page)
        self.assertEqual(UserProfile.objects.get(user=self.user).used_at, old)
        c.get(reverse("home"), HTTP_SEC_FETCH_USER="?1", **page)
        self.assertGreater(UserProfile.objects.get(user=self.user).used_at, old)

    def test_the_preview_is_what_they_see(self):
        t, c = self.person(shows=["owe"]), self.owner()
        r = c.get(reverse("trusted_preview", args=[t.pk]))
        self.assertContains(r, "Uncle")
        self.assertNotContains(r, "Hasan")
        self.assertFalse(SecurityEvent.objects.filter(kind=EventKind.HELPER_SAW).exists())

    def test_a_late_bill_and_dollars_are_said_plainly(self):
        from types import SimpleNamespace as NS

        today = timezone.localdate()
        usd = NS(owed=D("1234.5"))
        states = [NS(card="City", owed=D("500"), to_pay=NS(left=D("500"), due=today - timedelta(days=3)), usd=None),
                  NS(card="Amex", owed=D("900"), to_pay=NS(left=D("900"), due=today), usd=usd),
                  NS(card="Visa", owed=D("-20"), to_pay=None, usd=NS(owed=D("0")))]
        with mock.patch("apps.cards.services.states", return_value=states):
            late, now, none = trusted._cards(self.user, today).rows
        self.assertIn("was due on", late.note)
        self.assertTrue(now.note.startswith("Pay ") and now.note.endswith("and $1,234.50 in dollars"), now.note)
        self.assertEqual((none.note, none.amount), ("No bill to pay now", D("0")))

    # ── the practice run ──

    def test_the_practice_goes_to_the_end_and_nothing_real_happens(self):
        t = self.person()
        self.client.force_login(self.user)
        self.client.post(reverse("trusted_practice_send", args=[t.pk]))
        got = mail.outbox[-1]
        self.assertEqual(got.to, ["karim@example.com"])
        self.assertIn("Rina is fine", got.body)
        url = reverse("trusted_practice", args=[t.key])
        self.assertIn(url, got.body)
        self.assertNotContains(self.helper.get(url), "Rahim")                          # a code first, like on a real day
        self.helper.post(url, {"action": "send"})
        code = re.search(r"\b\d{6}\b", mail.outbox[-1].subject).group()
        sent = len(mail.outbox)
        self.helper.post(url, {"action": "code", "code": code})
        self.assertEqual(self.helper.get(url)["Referrer-Policy"], "same-origin")
        seen = [self.helper.get(url).content.decode()]
        self.helper.post(url, {"action": "end"})                                       # no jumping over a step
        t.refresh_from_db()
        self.assertIsNone(t.practiced_at)
        for action in ("ask", "skip", "end"):
            self.helper.post(url, {"action": action})
            seen.append(self.helper.get(url).content.decode())
        self.assertIn("Rahim, a made-up friend", seen[2])
        for html in seen:
            self.assertIn("Rina is fine", html)
            for real in ("Hasan", "Uncle\"", "01711111111", "1,234", "7,000"):
                self.assertNotIn(real, html)
        t.refresh_from_db()
        self.assertIsNotNone(t.practiced_at)
        self.assertEqual((t.asked_at, t.opens_at, t.answer, t.seen_at), (None, None, "", None))
        self.assertEqual(len(mail.outbox), sent)                                       # nobody was asked
        self.assertTrue(Notification.objects.filter(user=self.user, title="Karim finished the practice run").exists())
        self.assertTrue(SecurityEvent.objects.filter(user=self.user, kind=EventKind.HELPER_TRIED).exists())
        self.assertContains(self.client.get(reverse("trusted_people")), "so they know what to do")
        self.helper.post(url, {"action": "again"})
        self.assertContains(self.helper.get(url), "Say you can")

    def test_the_practice_shows_only_the_kinds_that_are_ticked(self):
        t = self.person(shows=["owed", "sheet"])
        self.assertEqual([p.key for p in trusted.practice_parts(t)], ["owed", "call", "paper"])

    def test_the_practice_link_stops_with_the_old_link_and_with_the_feature(self):
        t = self.person()
        self.assertEqual(self.helper.get(reverse("trusted_practice", args=["nobody"])).status_code, 410)
        SecuritySettings.load()
        SecuritySettings.objects.update(trusted_people=False)
        self.assertEqual(self.helper.get(reverse("trusted_practice", args=[t.key])).status_code, 410)

    def test_only_the_owner_can_send_a_practice(self):
        t = self.person()
        self.helper.force_login(User.objects.create_user("other", password="x"))
        self.assertEqual(self.helper.post(reverse("trusted_practice_send", args=[t.pk])).status_code, 404)
        self.assertEqual(mail.outbox, [])

    def test_a_pin_in_the_note_is_stopped(self):
        from apps.accounts.forms import TrustedPersonForm

        f = TrustedPersonForm({"name": "K", "email": "k@example.com", "language": "en", "quiet_days": 30, "wait_days": 7, "shows": ["owed"], "note": "PIN 1234"}, user=self.user)
        self.assertIn("note", f.errors)
