"""Amounts hidden in emails and notifications (core/masking.py): who gets ••• and who must not."""
from unittest import mock

from django.contrib.auth.models import User
from django.core.mail import EmailMultiAlternatives
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs, mailer
from apps.core.masking import mask
from apps.notifications import push
from apps.notifications.models import Kind, Notification


class MaskTests(SimpleTestCase):
    def test_the_words_stay_and_the_numbers_go(self):
        for text, want in [("Pay ৳1,25,000.50 by 5 Jan", "Pay ৳••• by 5 Jan"), ("−৳500 and $1,234.50", "−৳••• and $•••"), ("৳১২,৫০০ দিন", "৳••• দিন"), ("about ৳1.2L more", "about ৳••• more"),
                           ("৳ 5,000, then ৳20.", "৳ •••, then ৳•••."), ("123456 is your code", "123456 is your code"), ("card •••• 1234, 3 days", "card •••• 1234, 3 days"),
                           ("<b>৳</b> logo", "<b>৳</b> logo"), ("", "")]:
            self.assertEqual(mask(text), want)


class EmailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", "Rina@example.com", "pass-12345-word")
        UserProfile.objects.filter(user=self.user).update(hide_amounts_out=True, language="en")
        self.box = mock.Mock()
        self.box.send_messages.side_effect = lambda m: self.out.extend(m) or len(m)
        self.out = []
        p = mock.patch.object(mailer, "connection", return_value=self.box)
        p.start()
        self.addCleanup(p.stop)

    def send(self, to, bcc=None, subject="Pay ৳5,000 today", body="You owe ৳5,000."):
        msg = EmailMultiAlternatives(subject, body, None, to, bcc=bcc)
        msg.attach_alternative(f"<html><body><p>{body}</p></body></html>", "text/html")
        msg.attach("paper.csv", "5000", "text/csv")
        mailer.Backend().send_messages([msg])
        return msg

    def test_their_email_says_dots_and_why(self):
        msg = self.send(["Rina <rina@example.com>"])
        got = self.out[0]
        self.assertEqual(got.subject, "Pay ৳••• today")
        self.assertIn("You owe ৳•••.", got.body)
        self.assertIn("because you asked for it", got.body)
        html = got.alternatives[0][0]
        self.assertNotIn("5,000", html)
        self.assertLess(html.index("because you asked for it"), html.index("</body>"))
        self.assertEqual(len(got.attachments), 1)
        self.assertIn("5,000", msg.subject)                       # the message of whoever sent it isn't changed

    def test_someone_else_gets_the_amounts(self):
        User.objects.create_user("other", "other@example.com", "x")
        self.send(["other@example.com"])
        self.assertIn("৳5,000", self.out[0].body)
        self.assertNotIn("because you asked", self.out[0].body)

    def test_a_merchant_keeps_the_amounts_and_the_owners_copy_does_not(self):
        self.send(["shop@example.com"], bcc=["rina@example.com", "boss@example.com"])
        self.assertEqual([(m.to, m.bcc) for m in self.out], [(["shop@example.com"], ["boss@example.com"]), (["rina@example.com"], [])])
        self.assertIn("৳5,000", self.out[0].body)
        self.assertIn("৳•••", self.out[1].body)

    def test_an_email_without_amounts_stays_as_it_is(self):
        msg = self.send(["rina@example.com"], subject="123456 is your code", body="Type it.")
        self.assertIs(self.out[0], msg)

    def test_the_worker_gets_it_masked_already(self):
        with mock.patch.object(jobs, "background", return_value=True), mock.patch("apps.core.tasks.send_email.apply_async") as later:
            self.send(["rina@example.com"])
        self.assertEqual(self.out, [])
        self.assertNotIn("5,000", str(later.call_args.kwargs["args"][0][0]["alternatives"]))

    def test_trouble_never_stops_an_email(self):
        with mock.patch("apps.core.masking._language_of", side_effect=ValueError), self.assertLogs("apps.core.masking", "ERROR"):
            self.send(["rina@example.com"])
        self.assertEqual(len(self.out), 1)


class NotificationTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rina", "rina@example.com", "pass-12345-word")
        self.client.force_login(self.user)
        n = Notification.objects.create(user=self.user, kind=Kind.DUE, title="Pay ৳900 to Hasan", body="৳900 is late")
        self.after = n.pk - 1

    def new(self):
        return self.client.get(reverse("notifications_count") + f"?after={self.after}").json()["new"][0]

    def test_the_pop_up_of_an_open_page(self):
        self.assertEqual(self.new()["title"], "Pay ৳900 to Hasan")
        UserProfile.objects.filter(user=self.user).update(hide_amounts_out=True)
        self.assertEqual((self.new()["title"], self.new()["body"]), ("Pay ৳••• to Hasan", "৳••• is late"))

    def test_the_phones_lock_screen(self):
        UserProfile.objects.filter(user=self.user).update(hide_amounts_out=True)
        with mock.patch.object(push, "_post") as post, mock.patch.object(push, "keys", return_value=("a", "b")):
            push.send(self.user, "Pay ৳900 to Hasan", "৳900 is late", devices=[mock.Mock(pk=0, failing_since=None)])
        self.assertIn("Pay ৳••• to Hasan", post.call_args.args[1])
        self.assertNotIn("900", post.call_args.args[1].replace("unread", ""))

    def test_the_switch_is_on_both_pages_and_other_choices_leave_it_alone(self):
        profile = lambda: UserProfile.objects.get(user=self.user)  # noqa: E731
        self.client.post(reverse("update_preferences"), {"hide_amounts_out": "1"})
        self.assertTrue(profile().hide_amounts_out)
        self.client.post(reverse("update_preferences"), {"theme_mode": "dark"})
        self.client.post(reverse("notifications_settings"), {"kind": ["due"]})              # an old page without the box
        self.assertTrue(profile().hide_amounts_out)
        self.assertContains(self.client.get(reverse("notifications")), 'name="hide_amounts_out" value="1" checked')
        self.client.post(reverse("notifications_settings"), {"kind": ["due"], "hide_shown": "1"})
        self.assertFalse(profile().hide_amounts_out)

    def test_the_monthly_summary_has_its_switch(self):
        ServerSettings.load()
        with mock.patch.object(jobs, "background", return_value=True):
            self.assertContains(self.client.get(reverse("notifications")), 'name="safety_email" value="1" checked')
        self.client.post(reverse("notifications_settings"), {"kind": ["due"], "safety_shown": "1"})
        self.assertFalse(UserProfile.objects.get(user=self.user).safety_email)
