"""The server status API and the admin page's server section (apps/core/server_status.py): off until an admin turns
it on, a token shown once and kept only as its hash, an address list, /api/health/ for uptime monitors, a limit of
questions a minute — and nothing secret in the answer."""
import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.core import server_status as ss

User = get_user_model()
LINES = {"status-status_rate": "30", "status-status_disk_warn": "90", "status-status_memory_warn": "90"}


def save(**kw):
    s = ServerSettings.load()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


CALM = {"disk_pct": 40.0, "disk_high": False, "memory_pct": 40.0, "memory_high": False}


class ApiTests(TestCase):
    def setUp(self):
        room = mock.patch.object(ss, "room", return_value=CALM)     # not this machine's disk (a test patches its own)
        room.start()
        self.addCleanup(room.stop)
        cache.clear()

    def turn_on(self, **kw):
        s = save(status_api_on=True, **kw)
        return ss.new_token(s)

    def test_off_it_isnt_there(self):
        self.assertEqual(self.client.get("/api/status/").status_code, 404)
        self.assertEqual(self.client.get("/api/health/").status_code, 404)

    def test_needs_the_token(self):
        token = self.turn_on()
        self.assertEqual(self.client.get("/api/status/").status_code, 401)
        self.assertEqual(self.client.get("/api/status/", HTTP_AUTHORIZATION="Bearer wrong").status_code, 401)
        r = self.client.get("/api/status/", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        for part in ("app", "server", "database", "cache", "jobs", "backups", "usage", "ai", "warnings", "ok"):
            self.assertIn(part, data)
        self.assertTrue(data["database"]["ok"])
        self.assertIn("no-store", r["Cache-Control"])
        self.assertEqual(self.client.get("/api/status/", HTTP_X_STATUS_TOKEN=token).status_code, 200)

    def test_only_the_hash_is_kept(self):
        token = self.turn_on()
        s = ServerSettings.current()
        self.assertNotIn(token, (s.status_token_hash, s.status_token_hint))
        self.assertEqual(s.status_token_hint, token[-4:])
        ss.new_token(s)                                            # a new one: the old one stops working
        self.assertEqual(self.client.get("/api/status/", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 401)

    def test_nothing_secret_in_the_answer(self):
        token = self.turn_on(smtp_password="secret-mail-pass", ai_key="secret-ai-key", smtp_user="me@example.com")
        User.objects.create_user("rina", email="rina@example.com", password="pw-12345-long")
        body = self.client.get("/api/status/", HTTP_AUTHORIZATION=f"Bearer {token}").content.decode()
        for secret in ("secret-mail-pass", "secret-ai-key", "me@example.com", "rina@example.com", token, "SECRET_KEY"):
            self.assertNotIn(secret, body)

    def test_addresses(self):
        token = self.turn_on(status_ips="10.0.0.0/8")
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        self.assertEqual(self.client.get("/api/status/", REMOTE_ADDR="203.0.113.7", **auth).status_code, 403)
        self.assertEqual(self.client.get("/api/status/", REMOTE_ADDR="10.1.2.3", **auth).status_code, 200)

    def test_too_many_questions(self):
        token = self.turn_on()
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        codes = [self.client.get("/api/health/", **auth).status_code for _ in range(31)]
        self.assertEqual(codes[-1], 429)
        self.assertEqual(set(codes[:-1]), {200})
        cache.clear()
        save(status_rate=10)                                # the admin's number
        codes = [self.client.get("/api/health/", **auth).status_code for _ in range(11)]
        self.assertEqual((codes[-2], codes[-1]), (200, 429))

    def test_health_open_or_with_the_token(self):
        token = self.turn_on()
        r = self.client.get("/api/health/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "database": True, "cache": True, "worker": "off"})
        save(status_health_open=False)
        self.assertEqual(self.client.get("/api/health/").status_code, 401)
        self.assertEqual(self.client.get("/api/health/", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)

    def test_a_signed_in_admin_needs_no_token(self):
        save(status_api_on=True)
        admin = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-long")
        self.client.force_login(admin)
        self.assertEqual(self.client.get("/api/status/").status_code, 200)
        self.client.force_login(User.objects.create_user("rina", password="pw-12345-long"))
        self.assertEqual(self.client.get("/api/status/").status_code, 401)

    def test_warnings(self):
        data = ss.snapshot()
        data["server"]["disk"]["used_pct"] = 95
        data["jobs"]["switch"], data["jobs"]["worker_alive"] = True, False
        s = ServerSettings.current()
        warnings = ss._warnings(data, s)
        self.assertTrue(any("disk" in w for w in warnings))
        self.assertTrue(any("worker" in w for w in warnings))
        data["server"]["disk"]["used_pct"] = 82
        self.assertFalse(any("disk" in w for w in ss._warnings(data, s)))
        s.status_disk_warn = 80                             # the admin's line
        self.assertTrue(any("disk" in w for w in ss._warnings(data, s)))

    def test_admins_hear_of_a_full_disk_in_the_bell(self):
        from apps.notifications.models import Notification
        from apps.notifications.services import scan

        admin = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-long")
        rina = User.objects.create_user("rina", password="pw-12345-long")
        full = {"disk_pct": 96.0, "disk_high": True, "memory_pct": 50.0, "memory_high": False}
        with mock.patch.object(ss, "room", return_value=full):
            scan(admin)
            scan(admin)                                     # once a week, not every hour
            scan(rina)
        self.assertEqual(list(Notification.objects.filter(user=admin).values_list("title", flat=True)),
                         ["The server's disk is 96.0% full"])
        self.assertFalse(Notification.objects.filter(user=rina).exists())
        with mock.patch.object(ss, "room", return_value=dict(full, disk_high=False)):
            scan(admin)                                     # room again: the notice is put away
        self.assertFalse(Notification.objects.get(user=admin).is_unread)


class AdminPageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser("boss", "boss@example.com", "pw-12345-long")
        self.client.force_login(self.admin)
        self.url = reverse("server_settings")

    def test_the_page_shows_the_server(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'id="status"')
        self.assertContains(r, 'id="notify"')
        self.assertContains(r, "Memory")

    def test_turning_on_makes_a_token_shown_once(self):
        r = self.client.post(self.url, {"action": "status", "status-status_api_on": "on", "status-status_ips": "",
                                         "status-status_health_open": "on", **LINES}, follow=True)
        self.assertTrue(ServerSettings.current().status_api_on)
        token = r.context["new_token"]
        self.assertTrue(token.startswith("fts_"))
        self.assertContains(r, token)
        self.assertNotContains(self.client.get(self.url), token)             # once
        self.assertEqual(self.client.get("/api/status/", HTTP_AUTHORIZATION=f"Bearer {token}").status_code, 200)

    def test_bad_addresses_are_refused_good_ones_tidied(self):
        r = self.client.post(self.url, {"action": "status", "status-status_ips": "not-an-ip", **LINES})
        self.assertContains(r, "isn&#x27;t a list of IP addresses")
        self.client.post(self.url, {"action": "status", "status-status_ips": "10.0.0.1  192.168.1.0/24", **LINES,
                                    "status-status_disk_warn": "80"})
        s = ServerSettings.current()
        self.assertEqual((s.status_ips, s.status_disk_warn), ("10.0.0.1, 192.168.1.0/24", 80))

    def test_remove_the_token(self):
        ss.new_token(save(status_api_on=True))
        self.client.post(self.url, {"action": "status_token_forget"})
        self.assertEqual(ServerSettings.current().status_token_hash, "")

    def test_notification_settings(self):
        self.client.post(self.url, {"action": "notify", "notify-notify_due_days": "5", "notify-notify_keep_days": "30",
                                    "notify-notify_poll": "120"})
        s = ServerSettings.current()
        self.assertEqual((s.notify_on, s.notify_due_days, s.notify_keep_days, s.notify_poll), (False, 5, 30, 120))

    def test_not_for_everyone(self):
        self.client.force_login(User.objects.create_user("rina", password="pw-12345-long"))
        r = self.client.post(self.url, {"action": "status_token"})
        self.assertNotEqual(r.status_code, 200)
        self.assertEqual(ServerSettings.current().status_token_hash, "")
        self.assertTrue(json.dumps({}))
