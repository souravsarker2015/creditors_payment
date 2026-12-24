"""Blocked for good (core/ratelimit.py): a place shut out again and again in a week is offered to the admin (the
#limits card and the bell), who can block it, take it off again, or say "Not now"."""
import time
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.notifications.models import Notification

from .. import ratelimit

User = get_user_model()
OUTSIDE = "203.0.113.7"
OTHER = "198.51.100.9"


def limits(**values):
    s = ServerSettings.load()
    for k, v in values.items():
        setattr(s, k, v)
    s.save()
    ratelimit.forget()
    return s


class StrikeTests(TestCase):
    def test_shut_outs_are_counted_for_a_week(self):
        now = time.time()
        ratelimit.strike(OUTSIDE, now - 8 * 24 * 3600)          # too old: forgotten
        self.assertEqual(ratelimit.strike(OUTSIDE, now - 3600), 1)
        self.assertEqual(ratelimit.strike(OUTSIDE, now), 2)
        self.assertEqual(ratelimit.strike(OTHER, now), 1)

    def test_offered_at_the_admins_number_and_not_when_off_blocked_or_trusted(self):
        limits(limit_block_after=3)
        for _ in range(3):
            ratelimit.strike(OUTSIDE)
        ratelimit.strike(OTHER)
        offers = ratelimit.repeat_offenders()
        self.assertEqual([(o["ip"], o["times"]) for o in offers], [(OUTSIDE, 3)])
        limits(limit_block_after=0)
        self.assertEqual(ratelimit.repeat_offenders(), [])
        limits(limit_block_after=3, limit_skip_ips="203.0.113.0/24")
        self.assertEqual(ratelimit.repeat_offenders(), [])
        limits(limit_skip_ips="", limit_block_ips=OUTSIDE)
        self.assertEqual(ratelimit.repeat_offenders(), [])

    def test_a_scanner_shut_out_again_and_again_is_offered(self):
        limits(limit_missing=5, limit_visitor=0, limit_block_after=2)
        for round_ in range(2):                    # shut out, let in by the time, shut out again
            ratelimit.let_in(OUTSIDE)
            ratelimit.cache.delete(ratelimit._bucket("missing", OUTSIDE, ratelimit.MISSING_WINDOW))
            for n in range(6):
                self.client.get(f"/wp-admin/{round_}-{n}.php", HTTP_X_REAL_IP=OUTSIDE)
        self.assertEqual([o["ip"] for o in ratelimit.repeat_offenders()], [OUTSIDE])
        self.assertIn("again", [e["kind"] for e in ratelimit.events()])


class BlockTests(TestCase):
    def test_a_blocked_place_gets_403_everywhere_and_others_dont(self):
        limits(limit_block_ips="203.0.113.0/24")
        r = self.client.get("/accounts/login/", HTTP_X_REAL_IP=OUTSIDE)
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "can't open this site", status_code=403)
        self.assertEqual(self.client.get("/api/status/", HTTP_X_REAL_IP=OUTSIDE).status_code, 403)
        self.assertEqual(self.client.get("/accounts/login/", HTTP_X_REAL_IP=OTHER).status_code, 200)
        self.assertEqual(self.client.get("/accounts/login/").status_code, 200)            # the server itself
        self.assertEqual(ratelimit.turned_away_today(), 2)

    def test_never_limit_wins_over_a_block(self):
        limits(limit_block_ips=OUTSIDE, limit_skip_ips=OUTSIDE)
        self.assertEqual(self.client.get("/accounts/login/", HTTP_X_REAL_IP=OUTSIDE).status_code, 200)

    def test_block_and_unblock(self):
        self.assertTrue(ratelimit.block(OUTSIDE))
        self.assertFalse(ratelimit.block(OUTSIDE))                    # already
        self.assertFalse(ratelimit.block("not-an-ip"))
        self.assertEqual(ServerSettings.current().limit_block_ips, OUTSIDE)
        self.assertTrue(ratelimit.blocked(OUTSIDE))
        self.assertTrue(ratelimit.unblock(OUTSIDE))
        self.assertFalse(ratelimit.unblock(OUTSIDE))
        self.assertFalse(ratelimit.blocked(OUTSIDE))

    def test_blocking_lets_the_shut_out_go_and_forgets_the_strikes(self):
        ratelimit.shut(OUTSIDE, 60)
        ratelimit.strike(OUTSIDE)
        ratelimit.block(OUTSIDE)
        self.assertIsNone(ratelimit.shut_until(OUTSIDE))
        self.assertNotIn(OUTSIDE, ratelimit.cache.get(ratelimit.STRIKES_KEY) or {})


class AdminBlockPageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("boss", "b@example.com", "x-long-pass-1")
        self.client.force_login(self.admin)
        limits(limit_block_after=2)
        ratelimit.strike(OUTSIDE)
        ratelimit.strike(OUTSIDE)

    def test_the_offer_shows_and_blocking_works(self):
        page = self.client.get(reverse("server_settings"))
        self.assertContains(page, "keeps coming back")
        self.assertContains(page, "Block for good")
        self.client.post(reverse("server_settings"), {"action": "block_ip", "ip": OUTSIDE})
        self.assertTrue(ratelimit.blocked(OUTSIDE))
        page = self.client.get(reverse("server_settings"))
        self.assertNotContains(page, "keeps coming back")
        self.assertContains(page, "Unblock")
        self.client.post(reverse("server_settings"), {"action": "unblock_ip", "ip": OUTSIDE})
        self.assertFalse(ratelimit.blocked(OUTSIDE))

    def test_not_now_forgets_it(self):
        self.client.post(reverse("server_settings"), {"action": "forgive_ip", "ip": OUTSIDE})
        self.assertEqual(ratelimit.repeat_offenders(), [])

    def test_the_admins_own_address_is_never_blocked(self):
        r = self.client.post(reverse("server_settings"), {"action": "block_ip", "ip": OTHER}, HTTP_X_REAL_IP=OTHER, follow=True)
        self.assertContains(r, "the address you're using now")
        self.assertFalse(ratelimit.blocked(OTHER))
        r = self.client.post(reverse("server_settings"), {"action": "limits", "limits-limit_block_ips": f"{OUTSIDE}\n{OTHER}"},
                             HTTP_X_REAL_IP=OTHER)
        self.assertContains(r, "That would block you too")
        self.assertEqual(ServerSettings.current().limit_block_ips, "")

    def test_the_list_is_tidied_and_a_bad_line_is_said(self):
        self.client.post(reverse("server_settings"), {"action": "limits", "limits-limit_block_ips": f"{OUTSIDE}, {OUTSIDE}\n10.1.2.0/24"})
        self.assertEqual(ServerSettings.current().limit_block_ips, f"{OUTSIDE}\n10.1.2.0/24")
        r = self.client.post(reverse("server_settings"), {"action": "limits", "limits-limit_block_ips": "my neighbour"})
        self.assertContains(r, "Write one a line")

    def test_the_admin_hears_in_the_bell(self):
        from apps.notifications import services

        services.scan(self.admin)
        n = Notification.objects.get(user=self.admin, key=f"block-offer:{OUTSIDE}")
        self.assertIn("keeps getting shut out", n.title)
        self.assertIn("#limits", n.url)


class ThirtyDayTests(TestCase):
    """A block that ends by itself: the line stays in the list with its last day, and is let go after it."""
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", "boss@example.com", "x-long-pass-1")
        self.client.force_login(self.boss)

    def test_blocked_for_30_days_then_let_in(self):
        from datetime import timedelta

        from django.utils import timezone

        today = timezone.localdate()
        self.client.post(reverse("server_settings"), {"action": "block_ip", "ip": OUTSIDE, "days": "30"})
        ratelimit.forget()
        s = ServerSettings.load()
        self.assertIn(OUTSIDE, s.limit_block_ips)
        c = ratelimit.conf()
        self.assertTrue(ratelimit.blocked(OUTSIDE, c, today))
        self.assertTrue(ratelimit.blocked(OUTSIDE, c, today + timedelta(days=30)))
        self.assertFalse(ratelimit.blocked(OUTSIDE, c, today + timedelta(days=31)))
        self.assertContains(self.client.get(reverse("server_settings")), "until")
        with mock.patch("django.utils.timezone.localdate", return_value=today + timedelta(days=31)):
            self.assertEqual(ratelimit.drop_ended(), 1)
        s = ServerSettings.load()
        self.assertNotIn(OUTSIDE, s.limit_block_ips)
        self.assertEqual(s.limit_block_until, {})
