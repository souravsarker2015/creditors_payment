"""The calendar in the top bar (templates/partials/nav_calendar.html, static/js/navcal.js): a button beside the
calculator on every page opens it; it runs in the browser only. These check the pieces it needs are on the page,
in English and in Bangla."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone


class NavCalendarTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", password="pw-12345!")
        self.client.force_login(self.user)

    def test_the_button_beside_the_calculator_opens_the_calendar(self):
        r = self.client.get(reverse("home"))
        html = r.content.decode()
        self.assertContains(r, 'popovertarget="ncal"')
        self.assertContains(r, '<dialog id="ncal" class="ncal" popover')
        self.assertContains(r, "js/navcal.js")
        self.assertContains(r, 'aria-keyshortcuts="Alt+K"')
        self.assertLess(html.index("toggle-calculator"), html.index('popovertarget="ncal"'))   # right after the calculator
        self.assertContains(r, "<b data-ncal-day>%d</b>" % timezone.localdate().day)        # today's date on the icon
        self.assertContains(r, "Victory Day")
        self.assertContains(r, "Ogrohayon")

    def test_in_bangla(self):
        self.client.cookies["django_language"] = "bn"
        r = self.client.get(reverse("home"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertContains(r, "বিজয় দিবস")
        self.assertContains(r, "অগ্রহায়ণ")
        self.assertContains(r, "দিন গুনুন")
        self.assertContains(r, "{n} আগে")

    def test_signed_out_pages_have_none(self):
        self.client.logout()
        r = self.client.get(reverse("login"))
        self.assertNotContains(r, 'id="ncal"')
