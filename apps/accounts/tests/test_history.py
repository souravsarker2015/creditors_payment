"""The security history (history.py): what's written, what isn't, and who sees it."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts import history
from apps.accounts.models import EventKind as K
from apps.accounts.models import SecurityEvent, SecuritySettings, SignIn
from apps.creditors.models import Creditor

PW = "pass-12345-word"
PHONE = "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"


class HistoryTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rina", "rina@example.com", PW)
        self.client = Client(HTTP_USER_AGENT=PHONE)

    def sign_in(self, password=PW, client=None):
        return (client or self.client).post(reverse("login"), {"username": "rina", "password": password})

    def kinds(self, user=None):
        return list(SecurityEvent.objects.filter(user=user or self.user).order_by("pk").values_list("kind", flat=True))

    def page(self, show=""):
        return self.client.get(reverse("security_history"), {"show": show} if show else {})

    def test_signing_in_and_out_and_a_wrong_password(self):
        self.sign_in("wrong-one")
        self.sign_in("wrong-two")
        self.sign_in()
        self.client.post(reverse("logout"))
        self.client.get(reverse("logout"))
        self.assertEqual(self.kinds(), [K.WRONG_PASSWORD, K.SIGN_IN, K.SIGN_OUT])
        self.assertEqual(SecurityEvent.objects.get(kind=K.WRONG_PASSWORD).count, 2)      # one line, twice
        self.sign_in()
        r = self.page()
        self.assertContains(r, "Wrong password")
        self.assertContains(r, "2 times")
        self.assertContains(r, "Chrome on Android")
        self.assertContains(r, "Today")
        self.assertNotContains(r, "wrong-one")

    def test_the_wrong_password_of_nobody_is_not_kept(self):
        self.client.post(reverse("login"), {"username": "nobody", "password": "x"})
        self.assertFalse(SecurityEvent.objects.exists())

    def test_changes_are_written(self):
        self.sign_in()
        url = reverse("account_settings")
        self.client.post(url, {"action": "email", "email-email": "new@example.com", "email-password": PW})
        self.client.post(url, {"action": "password", "pw-old_password": PW, "pw-new_password1": "other-98765-word", "pw-new_password2": "other-98765-word"})
        self.assertEqual(self.kinds(), [K.SIGN_IN, K.EMAIL, K.PASSWORD])
        self.assertContains(self.page("change"), "new@example.com")
        self.assertNotContains(self.page("in"), "new@example.com")

    def test_everyone_sees_only_their_own(self):
        other = User.objects.create_user("karim", "karim@example.com", PW)
        history.add(None, other, K.NOT_ME)
        self.sign_in()
        r = self.page()
        self.assertEqual([e.kind for e in r.context["page_obj"]], [K.SIGN_IN])
        self.client.logout()
        self.assertEqual(self.page().status_code, 302)

    def test_an_admin_doing_it_is_named(self):
        boss = User.objects.create_superuser("boss", "boss@example.com", PW)

        class R:
            META, COOKIES, session, user = {"REMOTE_ADDR": "10.0.0.9"}, {}, {}, boss
        history.add(R, self.user, K.PASSWORD)
        self.sign_in()
        self.assertContains(self.page("change"), "by boss")

    def test_downloading_everything_and_deleting_something_big(self):
        self.sign_in()
        r = self.client.post(reverse("my_data"), {})
        self.assertIn("attachment", r.get("Content-Disposition", ""))
        self.assertIn(K.DATA_OUT, self.kinds())
        from apps.wallets.models import Wallet

        w = Wallet.objects.create(user=self.user, name="Old purse", opening_date=timezone.localdate())
        self.client.post(reverse("wallet_delete", args=[w.pk]))
        self.assertFalse(Wallet.objects.filter(pk=w.pk).exists())
        self.assertContains(self.page("data"), "Old purse")

    def test_a_small_delete_is_not_a_security_line(self):
        self.sign_in()
        c = Creditor.objects.create(user=self.user, name="Someone")
        self.client.post(reverse("creditor_delete", args=[c.pk]))
        self.assertEqual(self.kinds(), [K.SIGN_IN])

    def test_sign_ins_from_before_the_history_are_shown(self):
        old = timezone.now() - timedelta(days=9)
        SignIn.objects.create(user=self.user, session_key="x", user_agent=PHONE, ip="10.1.1.1", created_at=old, last_seen=old, ended_at=old + timedelta(hours=2))
        self.sign_in()
        rows = [(e.kind, e.ip) for e in history.lines(self.user)]
        self.assertEqual(rows[1:], [(K.SIGN_OUT, "10.1.1.1"), (K.SIGN_IN, "10.1.1.1")])
        self.assertEqual(rows[0][0], K.SIGN_IN)

    def test_old_ones_go_after_the_admins_days(self):
        SecuritySettings.objects.update_or_create(pk=1, defaults={"history_days": 90})
        now = timezone.now()
        for days in (89, 91):
            SecurityEvent.objects.create(user=self.user, kind=K.SIGN_IN, first_at=now - timedelta(days=days), at=now - timedelta(days=days))
        history.prune(now)
        self.assertEqual(SecurityEvent.objects.count(), 1)

    def test_wrong_tries_are_told_on_the_account_page(self):
        self.sign_in("nope-nope")
        self.sign_in()
        self.assertContains(self.client.get(reverse("account_settings")), "1 wrong try this week")
        self.assertContains(self.page(), "1 wrong try in the last 7 days")

    def test_every_kind_has_a_chip_an_icon_and_words(self):
        for kind in K:
            self.assertIn(history._group(kind), history.ICONS, kind)
            for data in ({}, {"what": "mine", "how": "password", "n": 2, "to": "a@b.co", "by": "app", "pin": True, "name": "X", "auto": True, "link": True, "new": True}):
                history.text(SecurityEvent(kind=kind, data=data))

    def test_many_lines_come_in_pages(self):
        self.sign_in()
        now = timezone.now()
        SecurityEvent.objects.bulk_create([SecurityEvent(user=self.user, kind=K.SIGN_IN, first_at=now - timedelta(hours=i), at=now - timedelta(hours=i)) for i in range(90)])
        r = self.client.get(reverse("security_history") + "?page=2")
        self.assertEqual(len(r.context["page_obj"].object_list), 40)
        self.assertContains(r, "data-again")
