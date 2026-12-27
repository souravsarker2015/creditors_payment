"""The PIN before big actions (bigstep.py)."""
import re
import time

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts import bigstep, quicklock
from apps.accounts.models import EventKind, QuickLock, SecurityEvent, SecuritySettings
from apps.wallets.models import Wallet

PW = "pass-12345-word"
LAPTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
JS = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class BigStepTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_superuser("rina", "rina@example.com", PW)
        self.client = Client(HTTP_USER_AGENT=LAPTOP)
        self.client.post(reverse("login"), {"username": "rina", "password": PW})
        QuickLock.objects.create(user=self.user, pin=quicklock.keep_pin("7391"), digits=4, after=5, where="phones")
        self.wallet = Wallet.objects.create(user=self.user, name="Purse", opening_date=timezone.localdate())
        self.delete = reverse("wallet_delete", args=[self.wallet.pk])

    def pin(self, pin="7391", **more):
        return self.client.post(reverse("pin_page"), {"pin": pin, "next": reverse("home"), **more}, **JS)

    def there(self):
        return Wallet.objects.filter(pk=self.wallet.pk).exists()

    def test_asked_first_on_a_computer_too(self):
        r = self.client.post(self.delete, HTTP_REFERER="http://testserver" + reverse("wallet_list"))
        self.assertTrue(self.there())
        self.assertEqual(r.url, reverse("pin_page") + "?next=%2Fwallets%2F&for=wallet_delete")
        self.assertContains(self.client.get(r.url), "To delete this wallet")
        r = self.client.post(reverse("pin_page"), {"pin": "7391", "next": reverse("wallet_list")})
        self.assertRedirects(r, reverse("wallet_list"))
        self.client.post(self.delete)
        self.assertFalse(self.there())

    def test_a_pin_counts_for_the_admins_minutes(self):
        self.assertEqual(self.pin().json(), {"ok": True, "for": 300})
        s = self.client.session
        s[bigstep.OK] = {"at": time.time() - 301, "once": False}
        s.save()
        self.client.post(self.delete)
        self.assertTrue(self.there())

    def test_every_time_means_one_action(self):
        SecuritySettings.objects.update_or_create(pk=1, defaults={"pin_minutes": 0})
        other = Wallet.objects.create(user=self.user, name="Bank", opening_date=timezone.localdate())
        self.assertEqual(self.pin().json()["for"], 0)
        self.client.post(self.delete)
        self.assertFalse(self.there())
        self.client.post(reverse("wallet_delete", args=[other.pk]))
        self.assertTrue(Wallet.objects.filter(pk=other.pk).exists())

    def test_wrong_ones_count_and_sign_out(self):
        for left in (4, 3, 2, 1):
            self.assertEqual(self.pin("0000").json()["left"], left)
        out = self.pin("0000").json()
        self.assertTrue(out["out"].startswith(reverse("login")))
        self.assertEqual(self.client.get(reverse("home")).status_code, 302)
        kinds = list(SecurityEvent.objects.filter(user=self.user).values_list("kind", "count"))
        self.assertIn((EventKind.WRONG_PIN, 5), kinds)
        self.assertIn((EventKind.PIN_OUT, 1), kinds)

    def test_not_asked_without_a_lock_or_with_it_unticked(self):
        QuickLock.objects.update(big=False)
        self.client.post(self.delete)
        self.assertFalse(self.there())
        QuickLock.objects.all().delete()
        self.assertEqual(self.client.post(reverse("my_data"), {}).status_code, 200)

    def test_downloads_ask_and_small_things_dont(self):
        for url in (reverse("my_data"), reverse("backup_download")):
            self.assertIn(reverse("pin_page"), self.client.post(url, {}).url)
        self.assertEqual(self.client.get(reverse("wallet_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("backup_home")).status_code, 200)

    def test_a_script_and_a_replay_are_told_no(self):
        self.assertEqual(self.client.post(self.delete, **JS).status_code, 428)
        r = self.client.post(self.delete, HTTP_X_FT_REPLAY="1")
        self.assertEqual(r.json()["ok"], False)
        self.assertTrue(self.there())

    def test_another_site_as_the_way_back_is_ignored(self):
        r = self.client.post(self.delete, HTTP_REFERER="https://evil.example/x")
        self.assertIn("next=%2F&", r.url)
        r = self.client.post(reverse("pin_page"), {"pin": "7391", "next": "https://evil.example/"})
        self.assertEqual(r.url, reverse("home"))

    def test_the_page_gets_the_same_list_as_the_server(self):
        r = self.client.get(reverse("wallet_list"))
        self.assertContains(r, 'id="ft-pin"')
        self.assertContains(r, 'id="ft-big"')
        found = {b.name: (methods.split(), path) for b, (methods, path, _why) in zip(bigstep.BIG, bigstep.patterns())}
        for b in bigstep.BIG:
            args = ["backup-2026-12-27.zip"] if b.name == "backup_file" else [7] * b.args
            try:
                url = reverse(b.name, args=args)
            except Exception:  # noqa: BLE001 — an address that wants a word, not a number
                url = reverse(b.name, args=["abc"] * b.args)
            self.assertTrue(re.match(found[b.name][1], url), b.name)
            self.assertFalse(re.match(found[b.name][1], url + "more/x/"), b.name)
        QuickLock.objects.all().delete()
        self.assertNotContains(self.client.get(reverse("wallet_list")), 'id="ft-pin"')

    def test_the_tick_is_saved(self):
        s = self.client.session
        s["2fa_fresh"] = time.time()
        s.save()
        self.client.post(reverse("quick_lock"), {"pin": "", "again": "", "after": 5, "where": "phones"})
        self.assertFalse(QuickLock.objects.get().big)
        self.client.post(reverse("quick_lock"), {"pin": "", "again": "", "after": 5, "where": "phones", "big": "on"})
        self.assertTrue(QuickLock.objects.get().big)
        self.assertContains(self.client.get(reverse("quick_lock")), "To delete this card")
