"""Hide amounts (static/js/amounts.js): the button is there, and "Start hidden" is remembered for the person."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from apps.accounts.models import UserProfile


class HideAmountsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word")
        self.client.force_login(self.user)

    def test_the_eye_is_on_home_and_the_script_runs_before_the_page_is_drawn(self):
        r = self.client.get(reverse("home"))
        html = r.content.decode()
        self.assertGreaterEqual(html.count("data-amt-toggle"), 3)
        self.assertLess(html.index("js/amounts"), html.index("<body"))
        self.assertNotIn("data-hide-start", html.split(">", 2)[1])

    def test_start_hidden_is_saved(self):
        url = reverse("update_preferences")
        r = self.client.post(url, {"hide_amounts": "1", "next": reverse("account_settings") + "#hide-amounts"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(UserProfile.objects.get(user=self.user).hide_amounts)
        self.assertRegex(self.client.get(reverse("home")).content.decode(), r"<html[^>]* data-hide-start")
        self.client.post(url, {"theme_mode": "dark"})                        # another setting leaves it alone
        self.assertTrue(UserProfile.objects.get(user=self.user).hide_amounts)
        self.client.post(url, {"hide_amounts": "0"})
        self.assertFalse(UserProfile.objects.get(user=self.user).hide_amounts)
