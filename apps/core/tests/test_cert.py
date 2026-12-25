"""The site's own HTTPS certificate (core/cert.py): asked of the web server, kept for an hour, shown on the server page."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings
from apps.core import cert, server_status


def made(left, life=160):
    now = timezone.now()
    return cert.Cert(now - timedelta(hours=life - left), now + timedelta(hours=left))


class CertTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    def at(self, url="https://203.0.113.9"):
        return mock.patch("apps.business.core.summary.site_url", return_value=url)

    def test_what_is_left(self):
        c = made(40)
        self.assertEqual((c.left_pct, c.expired, c.low(25), c.low(30), c.low(0)), (25, False, False, True, False))
        self.assertTrue(made(-1).expired)

    def test_asked_once_an_hour(self):
        with self.at(), mock.patch.object(cert, "_ask", return_value=made(100)) as ask:
            a, b = cert.current(), cert.current()
        self.assertEqual(ask.call_count, 1)
        self.assertAlmostEqual((a.end - b.end).total_seconds(), 0, delta=1)

    def test_its_own_address_out_of_reach_then_from_inside(self):
        with self.at(), mock.patch.object(cert, "_ask", side_effect=[OSError("no"), made(100)]) as ask:
            self.assertIsNotNone(cert.current())
        self.assertEqual([c.args[0] for c in ask.call_args_list], ["203.0.113.9", "127.0.0.1"])

    def test_not_https_or_no_answer(self):
        with self.at("http://127.0.0.1:8000"), mock.patch.object(cert, "_ask") as ask:
            self.assertIsNone(cert.current())
        ask.assert_not_called()
        cache.clear()
        with self.at(), mock.patch.object(cert, "_ask", side_effect=OSError("no")) as ask:
            self.assertIsNone(cert.current())
            self.assertIsNone(cert.current())
        self.assertEqual(ask.call_count, 2)                      # both addresses, once: "couldn't" is kept too

    def test_the_server_page_and_its_warnings(self):
        self.client.force_login(get_user_model().objects.create_superuser("root", password="pw-12345-long"))
        with mock.patch.object(cert, "current", return_value=made(20)):
            self.assertContains(self.client.get(reverse("server_settings")), "HTTPS certificate")
            got = server_status._certificate(ServerSettings.current())
        self.assertTrue(got["low"])
        with mock.patch.object(cert, "current", side_effect=RuntimeError):
            self.assertEqual(self.client.get(reverse("server_settings")).status_code, 200)
