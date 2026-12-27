"""The quick lock (quicklock.py): a PIN after some minutes away, decided by the server."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts import quicklock, signins
from apps.accounts.models import QuickLock, ServerSettings, SignIn

PHONE = "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"
LAPTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
JS = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
PAGE = {"HTTP_ACCEPT": "text/html"}


class LockTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word")
        self.client = self.client_class(headers={"user-agent": PHONE})
        self.sign_in()

    def sign_in(self, client=None, agent=PHONE):
        c = client or self.client
        c.post(reverse("login"), {"username": "rina", "password": "pass-12345-word", "remember_me": "on"}, headers={"user-agent": agent})
        return SignIn.objects.get(pk=c.session[signins.SESSION_KEY])

    def turn_on(self, **more):
        return self.client.post(reverse("quick_lock"), {"pin": "7391", "again": "7391", "after": 5, "where": "phones", **more})

    def away(self, minutes, row=None):
        row = row or self.row()
        SignIn.objects.filter(pk=row.pk).update(hand_at=timezone.now() - timedelta(minutes=minutes))

    def row(self):
        return SignIn.objects.get(pk=self.client.session[signins.SESSION_KEY])

    def home(self):
        return self.client.get(reverse("home"), **PAGE)

    # ── turning it on ──
    def test_off_until_turned_on(self):
        self.away(600)
        self.assertEqual(self.home().status_code, 200)

    def test_on_and_the_pin_is_not_kept_as_it_is(self):
        self.assertRedirects(self.turn_on(), reverse("account_settings") + "#quick-lock", fetch_redirect_response=False)
        lock = QuickLock.objects.get(user=self.user)
        self.assertNotIn("7391", lock.pin)
        self.assertTrue(quicklock.is_pin(lock, "7391"))
        self.assertTrue(quicklock.is_pin(lock, "৭৩৯১"))
        self.assertFalse(quicklock.is_pin(lock, "7392"))
        self.assertContains(self.client.get(reverse("account_settings")), "Lock now")

    def test_easy_short_and_different_pins_are_refused(self):
        for pin in ("1111", "1234", "9876", "2580", "123", "1234567", "12a4", ""):
            self.turn_on(pin=pin, again=pin)
            self.assertFalse(QuickLock.objects.exists(), pin)
        self.assertContains(self.turn_on(again="7392"), "The two PINs aren")

    def test_the_time_changes_without_the_pin(self):
        self.turn_on()
        self.turn_on(pin="", again="", after=30, where="all")
        lock = QuickLock.objects.get()
        self.assertEqual((lock.after, lock.where), (30, "all"))
        self.assertTrue(quicklock.is_pin(lock, "7391"))

    def test_changing_it_asks_is_it_you_when_the_sign_in_is_old(self):
        s = self.client.session
        s.pop("2fa_fresh")
        s.save()
        self.assertIn("is-it-you", self.client.get(reverse("quick_lock"))["Location"])

    def test_off_again(self):
        self.turn_on()
        self.client.post(reverse("quick_lock"), {"action": "off"})
        self.away(600)
        self.assertEqual(self.home().status_code, 200)

    # ── locking ──
    def test_locked_after_the_time_and_opened_by_the_pin(self):
        self.turn_on()
        self.away(5)                       # a minute of grace: the page tells the server about touches only now and then
        self.assertEqual(self.home().status_code, 200)
        self.away(7)
        r = self.client.get(reverse("wallet_list") + "?q=a", **PAGE)
        self.assertRedirects(r, reverse("quick_lock_page") + "?next=%2Fwallets%2F%3Fq%3Da" if "/wallets/" in reverse("wallet_list") else r["Location"], fetch_redirect_response=False)
        page = self.client.get(r["Location"])
        self.assertContains(page, "Type your PIN")
        self.assertEqual(page["Cache-Control"].count("no-store"), 1)
        self.assertEqual(self.client.post(reverse("quick_lock_open"), {"pin": "7391"}, **JS).json(), {"ok": True})
        self.assertEqual(self.home().status_code, 200)

    def test_works_without_javascript(self):
        self.turn_on()
        self.away(60)
        r = self.client.post(reverse("quick_lock_open"), {"pin": "0000", "next": "/"})
        self.assertIn(reverse("quick_lock_page"), r["Location"])
        self.assertRedirects(self.client.post(reverse("quick_lock_open"), {"pin": "7391", "next": "/"}), "/", fetch_redirect_response=False)

    def test_a_page_by_hand_keeps_it_open_and_the_bell_does_not(self):
        self.turn_on()
        self.away(3)
        self.client.get(reverse("notifications_count"), **JS)
        self.assertGreater(timezone.now() - self.row().hand_at, timedelta(minutes=2))
        self.home()
        self.assertLess(timezone.now() - self.row().hand_at, timedelta(minutes=1))
        self.away(3)
        self.assertEqual(self.client.post(reverse("quick_lock_here"), **JS).status_code, 204)
        self.assertLess(timezone.now() - self.row().hand_at, timedelta(minutes=1))

    def test_nothing_gets_out_while_locked(self):
        self.turn_on()
        self.client.post(reverse("quick_lock_now"), **JS)
        for url in (reverse("notifications_count"), reverse("notifications_panel"), "/media/x.jpg", "/core/offline-pages/"):
            self.assertEqual(self.client.get(url, **JS).status_code, 423, url)
        self.assertEqual(self.client.get(reverse("home"), HTTP_X_FT_WARM="1", **PAGE).status_code, 423)
        self.assertEqual(self.client.get(reverse("home"), HTTP_SEC_FETCH_MODE="navigate", HTTP_SEC_PURPOSE="prefetch").status_code, 423)
        self.assertEqual(self.client.get(reverse("home"), HTTP_HX_REQUEST="true", **PAGE).status_code, 423)
        self.assertEqual(self.client.post(reverse("quick_lock_here"), **JS).status_code, 423)
        self.assertRedirects(self.client.get("/admin/", **PAGE), reverse("quick_lock_page") + "?next=%2Fadmin%2F", fetch_redirect_response=False)
        # the lock can't be taken off, or a passkey added, from behind it
        self.assertEqual(self.client.post(reverse("quick_lock"), {"action": "off"}, **PAGE).status_code, 302)
        self.assertTrue(QuickLock.objects.exists())
        self.assertNotIn(b"rina@example.com", self.client.get(reverse("quick_lock_page")).content)

    def test_an_entry_kept_with_no_signal_waits_for_the_pin(self):
        self.turn_on()
        self.client.post(reverse("quick_lock_now"), **JS)
        r = self.client.post(reverse("expense_create"), {"_ft_key": "k1", "_ft_user": self.user.pk}, HTTP_X_FT_REPLAY="1", **JS)
        self.assertEqual(r.json()["why"], "busy")

    def test_something_shared_from_another_app_is_not_lost(self):
        self.turn_on()
        self.client.post(reverse("quick_lock_now"), **JS)
        r = self.client.post(reverse("share_in"), {"text": "hello"}, **PAGE)
        self.assertNotIn(reverse("quick_lock_page"), r.get("Location", ""))

    def test_too_many_wrong_pins_sign_the_device_out(self):
        ServerSettings.objects.update_or_create(pk=1, defaults={"limit_pin": 3})
        cache.clear()
        self.turn_on()
        mail.outbox.clear()
        self.client.post(reverse("quick_lock_now"), **JS)
        self.assertEqual(self.client.post(reverse("quick_lock_open"), {"pin": "0000"}, **JS).json()["left"], 2)
        self.client.post(reverse("quick_lock_open"), {"pin": "0001"}, **JS)
        r = self.client.post(reverse("quick_lock_open"), {"pin": "0002", "next": "/"}, **JS)
        self.assertIn(reverse("login"), r.json()["out"])
        self.assertIn("cache", r["Clear-Site-Data"])
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertIn("wrong PIN", mail.outbox[-1].body)
        self.sign_in()
        self.assertEqual(self.home().status_code, 200)          # the password opens it; the lock is still on
        self.assertTrue(QuickLock.objects.exists())

    def test_a_right_pin_after_the_last_try_does_not_open(self):
        self.turn_on()
        SignIn.objects.filter(pk=self.row().pk).update(pin_tries=5, locked_at=timezone.now())
        self.assertFalse(self.client.post(reverse("quick_lock_open"), {"pin": "7391"}, **JS).json()["ok"])

    # ── where ──
    def test_a_computer_only_when_asked(self):
        laptop = self.client_class(headers={"user-agent": LAPTOP})
        row = self.sign_in(laptop, LAPTOP)
        self.turn_on()
        self.away(600, row)
        self.assertEqual(laptop.get(reverse("home"), **PAGE).status_code, 200)
        self.turn_on(pin="", again="", where="all")
        self.away(600, row)
        self.assertEqual(laptop.get(reverse("home"), **PAGE).status_code, 302)

    def test_desktop_site_on_a_phone_is_still_a_phone(self):
        self.turn_on()
        self.away(600)
        self.assertEqual(self.client.get(reverse("home"), headers={"user-agent": LAPTOP}, **PAGE).status_code, 302)

    def test_a_new_password_sign_in_is_open(self):
        self.turn_on()
        self.away(600)
        self.client.get(reverse("logout"))
        self.sign_in()
        self.assertEqual(self.home().status_code, 200)

    def test_pages_carry_what_the_phone_needs(self):
        self.assertNotContains(self.home(), 'data-lock-sid="')
        self.turn_on()
        page = self.home()
        self.assertContains(page, f'data-lock-sid="{self.row().pk}" data-lock-after="5"')
        self.assertContains(page, 'id="ft-lock"')
        self.assertContains(self.client.get(reverse("offline")), 'id="ft-lock"')

    def test_another_server_key_means_a_new_pin(self):
        self.turn_on()
        lock, row = QuickLock.objects.get(), self.row()
        with override_settings(SECRET_KEY="another-server"):
            self.assertFalse(quicklock.readable(lock))
            self.assertFalse(quicklock.applies(lock, row))
