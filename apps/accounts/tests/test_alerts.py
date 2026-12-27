"""Security emails with "This wasn't me" (alerts.py), device names, and signing a device out."""
import re
from datetime import timedelta

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts import signins
from apps.accounts.models import Passkey, SecurityAlert, SecuritySettings, SignIn, TwoFactor
from apps.notifications.models import Notification, PushDevice

PHONE = "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"
LAPTOP = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36"
PW = "pass-12345-word"


class AlertBase(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rina", "rina@example.com", PW)
        self.mine, self.other = self.client_class(headers={"user-agent": PHONE}), self.client_class(headers={"user-agent": LAPTOP})
        self.enter(self.mine)
        mail.outbox.clear()

    def enter(self, client, password=PW):
        client.post(reverse("login"), {"username": "rina", "password": password, "remember_me": "on"})
        return client.session.get(signins.SESSION_KEY)

    def link(self, message=None):
        body = (message or mail.outbox[-1]).body
        return re.search(r"https?://[^/]+(/accounts/not-me/\S+)", body).group(1)

    def signed_in(self, client):
        return client.get(reverse("account_settings")).status_code == 200


class NotMeTests(AlertBase):
    def test_the_whole_way(self):
        self.enter(self.other)
        note = mail.outbox[-1]
        self.assertIn("new device", note.body)
        self.assertIn("This wasn't me", note.alternatives[0][0].replace("&#x27;", "'"))
        url, fresh = self.link(), self.client_class()
        self.assertContains(fresh.get(url), "Was this you?")
        self.assertTrue(self.signed_in(self.other))                 # looking changes nothing: mail programs open links by themselves
        r = fresh.post(url, {"answer": "not"}, follow=True)
        self.assertContains(r, "Choose a new one now")
        self.assertFalse(self.signed_in(self.other))
        self.assertFalse(self.signed_in(self.mine))
        self.assertIsNone(self.enter(self.other))                   # the old password is dead at once
        r = fresh.post(r.redirect_chain[-1][0], {"new_password1": "fresh-Word-778", "new_password2": "fresh-Word-778"}, follow=True)
        self.assertEqual(r.status_code, 200)
        self.assertIsNotNone(self.enter(self.mine, "fresh-Word-778"))
        self.assertEqual(fresh.get(url).status_code, 410)           # once

    def test_forgot_password_still_works_after_it(self):
        self.enter(self.other)
        self.client_class().post(self.link(), {"answer": "not"})
        mail.outbox.clear()
        self.client_class().post(reverse("password_reset"), {"email": "rina@example.com"})
        self.assertEqual(len(mail.outbox), 1)

    def test_an_email_changed_by_them_goes_back(self):
        self.enter(self.other)
        self.other.post(reverse("account_settings"), {"action": "email", "email-email": "thief@example.com", "email-password": PW})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "thief@example.com")
        self.assertEqual(mail.outbox[-1].to, ["rina@example.com"])
        Passkey.objects.create(user=self.user, site="x.example.com", key_id="k", data="d")
        url = self.link(mail.outbox[0])                             # even from the first email
        self.assertContains(self.client_class().get(url), "ri•••@example.com")
        self.client_class().post(url, {"answer": "not"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "rina@example.com")
        self.assertFalse(Passkey.objects.exists())

    def test_an_email_the_owner_changed_stays(self):
        self.enter(self.other)
        self.mine.post(reverse("account_settings"), {"action": "email", "email-email": "rina2@example.com", "email-password": PW})
        self.client_class().post(self.link(mail.outbox[0]), {"answer": "not"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "rina2@example.com")

    def test_it_never_turns_two_step_off(self):
        TwoFactor.objects.create(user=self.user, enabled=True, enabled_at=timezone.now(), secret="x")
        SecurityAlert.objects.all().delete()
        self.mine.post(reverse("account_settings"), {"action": "password", "pw-old_password": PW, "pw-new_password1": "fresh-Word-778", "pw-new_password2": "fresh-Word-778"})
        self.client_class().post(self.link(), {"answer": "not"})
        self.assertTrue(TwoFactor.objects.get(user=self.user).enabled)

    def test_old_made_up_and_closed(self):
        self.enter(self.other)
        url, c = self.link(), self.client_class()
        self.assertEqual(c.get("/accounts/not-me/made-up/").status_code, 410)
        SecuritySettings.objects.update_or_create(pk=1, defaults={"alert_days": 3})
        SecurityAlert.objects.update(created_at=timezone.now() - timedelta(days=4))
        self.assertEqual(c.post(url, {"answer": "not"}).status_code, 410)
        self.assertTrue(self.signed_in(self.mine))
        SecurityAlert.objects.update(created_at=timezone.now())
        User.objects.update(is_active=False)
        self.assertEqual(c.get(url).status_code, 410)

    def test_it_was_me(self):
        self.enter(self.other)
        self.assertContains(self.client_class().post(self.link(), {"answer": "me"}), "nothing to do")
        self.assertTrue(self.signed_in(self.other))
        self.assertNotContains(self.mine.get(reverse("home")), "Did you sign in on")

    def test_the_page_speaks_the_accounts_language(self):
        self.user.profile.language = "bn"
        self.user.profile.save()
        self.enter(self.other)
        self.assertEqual(mail.outbox[-1].subject, "আপনার FinTrack অ্যাকাউন্টে নতুন সাইন ইন")      # and the email, not the new browser's
        c = self.client_class()
        self.assertContains(c.get(self.link()), "এটা কি আপনি ছিলেন?")
        self.assertContains(c.post(self.link(), {"answer": "not"}, follow=True), "পুরনো পাসওয়ার্ড আর কাজ করবে না")

    def test_only_the_links_hash_is_kept(self):
        self.enter(self.other)
        token = self.link().rstrip("/").split("/")[-1]
        self.assertFalse(SecurityAlert.objects.filter(token=token).exists())


class AskedOnADeviceTests(AlertBase):
    def test_asked_where_they_already_were_and_not_on_the_new_one(self):
        self.enter(self.other)
        self.assertContains(self.mine.get(reverse("home")), "Did you sign in on Chrome on Linux?")
        self.assertNotContains(self.other.get(reverse("home")), "Did you sign in on")
        self.assertTrue(Notification.objects.filter(user=self.user, kind="safety", level="critical").exists())

    def test_the_new_one_cannot_answer_for_itself(self):
        self.enter(self.other)
        a = SecurityAlert.objects.get(kind="device")
        self.other.post(reverse("security_alert_answer", args=[a.pk]), {"answer": "me"})
        again = self.client_class(headers={"user-agent": LAPTOP})     # nor by signing in once more with no cookies
        self.enter(again)
        again.post(reverse("security_alert_answer", args=[a.pk]), {"answer": "me"})
        a.refresh_from_db()
        self.assertEqual(a.answer, "")

    def test_no_signs_the_others_out_and_leads_to_the_password(self):
        User.objects.update(email="")                                  # works without an email address
        self.enter(self.other)
        a = SecurityAlert.objects.get(kind="device")
        self.assertIsNone(a.token)
        r = self.mine.post(reverse("security_alert_answer", args=[a.pk]), {"answer": "not"})
        self.assertRedirects(r, reverse("account_settings") + "#password", fetch_redirect_response=False)
        self.assertFalse(self.signed_in(self.other))
        self.assertTrue(self.signed_in(self.mine))
        self.assertNotContains(self.mine.get(reverse("home")), "Did you sign in on")

    def test_not_somebody_elses(self):
        self.enter(self.other)
        a = SecurityAlert.objects.get(kind="device")
        User.objects.create_user("karim", "k@example.com", PW)
        c = self.client_class()
        c.post(reverse("login"), {"username": "karim", "password": PW})
        self.assertEqual(c.post(reverse("security_alert_answer", args=[a.pk]), {"answer": "not"}).status_code, 404)


class DeviceListTests(AlertBase):
    def test_a_name_stays_with_the_device(self):
        pk = self.enter(self.other)
        self.mine.post(reverse("name_device", args=[pk]), {"name": "  Office   laptop "})
        self.assertContains(self.mine.get(reverse("account_settings")), "Office laptop")
        self.other.get(reverse("logout"))
        self.assertEqual(SignIn.objects.get(pk=self.enter(self.other)).name, "Office laptop")
        self.mine.post(reverse("name_device", args=[pk + 999]), {"name": "x"})

    def test_new_and_long_unused(self):
        pk = self.enter(self.other)
        self.assertContains(self.mine.get(reverse("account_settings")), "New</span>")
        SignIn.objects.filter(pk=pk).update(created_at=timezone.now() - timedelta(days=25), last_seen=timezone.now() - timedelta(days=20))
        self.assertContains(self.mine.get(reverse("account_settings")), "Not used for 20 days")

    def test_a_signed_out_phone_gets_no_more_notifications(self):
        pk = self.enter(self.other)
        here, there = (SignIn.objects.get(pk=c.session[signins.SESSION_KEY]).device for c in (self.mine, self.other))
        for i, (device, name) in enumerate(((here, "Chrome on Android"), (there, "Chrome on Linux"), ("", "Chrome on Linux"))):
            PushDevice.objects.create(user=self.user, endpoint=f"https://fcm.googleapis.com/{i}", p256dh="a", auth="b", name=name, sign_in_device=device)
        self.mine.post(reverse("sign_out_device", args=[pk]))
        self.assertFalse(self.signed_in(self.other))
        self.assertEqual(list(PushDevice.objects.values_list("sign_in_device", flat=True)), [here])
