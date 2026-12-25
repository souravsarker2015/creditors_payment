"""Notifications with the app closed (push.py): who gets what, when, and what happens to a device that's gone. No push service is reached."""
import base64
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs, mailer

from .. import push
from ..models import Kind, Level, Notification, PushDevice

User = get_user_model()
URL = "https://fcm.googleapis.com/fcm/send/abc"
P256 = base64.urlsafe_b64encode(b"\x04" + b"k" * 64).decode().rstrip("=")
AUTH = base64.urlsafe_b64encode(b"a" * 16).decode().rstrip("=")
CHROME = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36"


class Gone(Exception):
    def __init__(self, status):
        self.response = mock.Mock(status_code=status)


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("me", password="pw-12345-long")
        UserProfile.objects.get_or_create(user=self.me)
        self.client.force_login(self.me)
        ServerSettings.load()
        p = mock.patch.object(jobs, "background", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.post = mock.patch.object(push, "_post")
        self.sent = self.post.start()
        self.addCleanup(self.post.stop)

    def device(self, user=None, endpoint=URL):
        return PushDevice.objects.create(user=user or self.me, endpoint=endpoint, p256dh=P256, auth=AUTH, name="Phone",
                                         created_at=timezone.now() - timedelta(hours=1))

    def note(self, title="UCB bill due", level=Level.WARN, **kw):
        return Notification.objects.create(user=self.me, kind=Kind.CARD, level=level, title=title, body="Pay ৳5,000", **kw)

    def texts(self):
        return [json.loads(c.args[1]) for c in self.sent.call_args_list]


class DeviceTests(Base):
    def add(self, **kw):
        return self.client.post(reverse("notifications_push"), {"endpoint": URL, "p256dh": P256, "auth": AUTH, **kw}, HTTP_USER_AGENT=CHROME)

    def test_a_device_signs_up_once_and_stops(self):
        self.assertEqual(self.add().json(), {"ok": True})
        self.add()
        d = PushDevice.objects.get()
        self.assertEqual((d.user, d.name), (self.me, "Chrome on Android"))
        self.add(off="1")
        self.assertFalse(PushDevice.objects.exists())

    def test_only_the_browsers_own_services(self):
        for bad in ("http://fcm.googleapis.com/x", "https://evil.example/fcm.googleapis.com", "https://fcm.googleapis.com.evil.example/x",
                    "https://127.0.0.1/", "nonsense"):
            self.assertEqual(self.add(endpoint=bad).status_code, 400, bad)
        self.assertEqual(self.add(p256dh="short").status_code, 400)
        self.assertEqual(self.add(endpoint="https://web.push.apple.com/abc").status_code, 200)

    def test_a_shared_phone_belongs_to_the_last_person(self):
        other = User.objects.create_user("other", password="pw-12345-long")
        self.device(other)
        self.add()
        self.assertEqual(PushDevice.objects.get().user, self.me)

    def test_the_page_offers_it_lists_devices_and_removes_one(self):
        d = self.device()
        page = self.client.get(reverse("notifications"))
        key = ServerSettings.current().push_public
        self.assertEqual(len(base64.urlsafe_b64decode(key + "=")), 65)
        self.assertContains(page, f"ntfDevice('{key}')")
        self.assertContains(page, "Devices that get them")
        self.client.post(reverse("notifications_push_remove", args=[d.pk]))
        self.assertFalse(PushDevice.objects.exists())

    def test_someone_elses_device_is_left_alone(self):
        d = self.device(User.objects.create_user("other", password="pw-12345-long"))
        self.client.post(reverse("notifications_push_remove", args=[d.pk]))
        self.assertTrue(PushDevice.objects.filter(pk=d.pk).exists())

    def test_not_offered_without_the_worker_or_when_switched_off(self):
        with mock.patch.object(jobs, "background", return_value=False):
            self.assertEqual(self.add().status_code, 409)
            self.assertNotContains(self.client.get(reverse("notifications")), "With FinTrack closed")
        ServerSettings.objects.update(push_on=False)
        self.assertEqual(self.add().status_code, 409)

    def test_the_keys_are_kept_locked_and_made_again_when_unreadable(self):
        private, public = push.keys()
        s = ServerSettings.current()
        self.assertNotIn(private, s.push_key)
        self.assertEqual(mailer.unlock(s.push_key), private)
        self.assertEqual(push.keys(), (private, public))
        ServerSettings.objects.update(push_key="made with another secret")
        self.assertNotEqual(push.keys()[1], public)


class SendingTests(Base):
    def test_each_goes_once(self):
        self.device()
        n = self.note()
        self.assertEqual(push.run_due(), 1)
        self.assertEqual(push.run_due(), 0)
        text = self.texts()[0]
        self.assertEqual((text["title"], text["body"], text["url"], text["unread"]), ("UCB bill due", "Pay ৳5,000", reverse("notification_open", args=[n.pk]), 1))

    def test_only_what_needs_me_unless_everything_is_picked(self):
        self.device()
        self.note("Salary entered", Level.GOOD)
        self.assertEqual(push.run_due(), 0)
        UserProfile.objects.filter(user=self.me).update(push_everything=True)
        self.note("Rent entered", Level.GOOD)
        self.assertEqual(push.run_due(), 1)
        self.assertEqual([t["title"] for t in self.texts()], ["Rent entered"])

    def test_read_old_and_from_before_the_device_are_left(self):
        self.device()
        self.note(read_at=timezone.now())
        self.note(created_at=timezone.now() - timedelta(days=2))
        self.note(created_at=timezone.now() - timedelta(hours=3))
        self.assertEqual(push.run_due(), 0)

    def test_many_at_once_are_one(self):
        self.device()
        for i in range(5):
            self.note(f"Thing {i}", Level.CRITICAL if i == 4 else Level.WARN)
        self.assertEqual(push.run_due(), 1)
        text = self.texts()[0]
        self.assertIn("5 new things", text["title"])
        self.assertTrue(text["body"].startswith("Thing 4"))

    def test_quiet_hours(self):
        self.device()
        self.note()
        self.note("Late!", Level.CRITICAL)
        self.assertEqual(push.run_due(quiet=True), 0)
        ServerSettings.objects.update(push_quiet_critical=True)
        self.assertEqual(push.run_due(quiet=True), 1)
        self.assertEqual(push.run_due(), 1)
        self.assertEqual([t["title"] for t in self.texts()], ["Late!", "UCB bill due"])

    def test_the_lock_screen_can_hide_what_its_about(self):
        self.device()
        self.client.post(reverse("notifications_settings"), {"kind": Kind.values, "push_shown": "1", "push_what": "needs"})
        self.note()
        push.run_due()
        self.assertNotIn("UCB", self.sent.call_args.args[1])

    def test_a_device_thats_gone_is_forgotten_and_a_failing_one_kept_two_weeks(self):
        d = self.device()
        self.sent.side_effect = Gone(500)
        self.assertEqual(push.send(self.me, "Hi"), 0)
        d.refresh_from_db()
        self.assertIsNotNone(d.failing_since)
        PushDevice.objects.update(failing_since=timezone.now() - timedelta(days=15))
        push.send(self.me, "Hi")
        self.assertFalse(PushDevice.objects.exists())
        self.device()
        self.sent.side_effect = Gone(410)
        push.send(self.me, "Hi")
        self.assertFalse(PushDevice.objects.exists())

    def test_the_real_message_is_sealed_and_signed(self):
        """Through pywebpush itself, with only the last step — the visit to the push service — replaced."""
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

        self.post.stop()
        self.addCleanup(self.post.start)
        phone = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        d = self.device()
        PushDevice.objects.filter(pk=d.pk).update(p256dh=push._b64(phone))
        with mock.patch("requests.post", return_value=mock.Mock(status_code=201)) as visit:
            self.assertEqual(push.send(self.me, "UCB bill due", "Pay ৳5,000"), 1)
        self.assertEqual(visit.call_args.args[0], URL)
        self.assertNotIn(b"UCB", visit.call_args.kwargs["data"])
        self.assertIn(ServerSettings.current().push_public, str(visit.call_args.kwargs["headers"]))
