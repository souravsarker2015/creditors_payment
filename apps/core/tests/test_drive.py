"""The second copy in Google Drive (drive.py): connecting with a code, uploading in pieces, keeping the newest, and saying why when it fails.
A small stand-in for Google answers; nothing leaves the computer."""
import hashlib
import json
import re
import shutil
import tempfile
from datetime import timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings

from .. import backup_lock, backup_mail, drive, mailer

ID = "123-abc.apps.googleusercontent.com"


class Google:
    """Google's side: the code, the key, one folder and its files."""

    def __init__(self):
        self.said, self.files, self.calls, self.parts, self.n = "authorization_pending", {}, [], b"", 0
        self.refuse_refresh = self.spoil = self.full = False

    def __call__(self, method, url, data=None, headers=None):
        self.calls.append((method, url))
        path = urlsplit(url).path
        if url == drive.CODE_URL:
            self.scope = parse_qs(data.decode())["scope"][0]
            if parse_qs(data.decode())["client_id"][0] != ID:
                return self.out(401, {"error": "invalid_client"})
            return self.out(200, {"device_code": "dev-1", "user_code": "GQVQ-JKEC", "verification_url": "https://www.google.com/device", "expires_in": 1800, "interval": 5})
        if url == drive.TOKEN_URL:
            q = {k: v[0] for k, v in parse_qs(data.decode()).items()}
            if q["grant_type"] == "refresh_token":
                return self.out(400, {"error": "invalid_grant"}) if self.refuse_refresh else self.out(200, {"access_token": "acc-2", "expires_in": 3600})
            if self.said != "yes":
                return self.out(428 if self.said == "authorization_pending" else 403, {"error": self.said})
            return self.out(200, {"access_token": "acc-1", "expires_in": 3600, "refresh_token": "refresh-secret", "scope": drive.SCOPE})
        if url == drive.REVOKE_URL:
            return self.out(200, {})
        assert headers["Authorization"].startswith("Bearer acc-"), headers
        if url.startswith(drive.UPLOAD_URL):
            if self.full:
                return self.out(403, {"error": {"message": "full", "errors": [{"reason": "storageQuotaExceeded"}]}})
            self.name, self.parts = json.loads(data)["name"], b""
            return 200, {"Location": "https://www.googleapis.com/upload/session/1"}, b""
        if path == "/upload/session/1":
            start, end, total = map(int, re.match(r"bytes (\d+)-(\d+)/(\d+)", headers["Content-Range"]).groups())
            assert start == len(self.parts) and end - start + 1 == len(data)
            self.parts += data
            if len(self.parts) < total:
                return 308, {}, b""
            self.n += 1
            self.files[f"f{self.n}"] = (self.name, self.parts)
            return self.out(200, {"id": f"f{self.n}", "md5Checksum": "bad" if self.spoil else hashlib.md5(self.parts).hexdigest()})
        if method == "POST":
            return self.out(200, {"id": "folder-1"})
        if method == "DELETE":
            self.files.pop(path.rsplit("/", 1)[1], None)
            return 204, {}, b""
        if path.endswith("/folder-1"):
            return self.out(200, {"id": "folder-1", "trashed": False})
        return self.out(200, {"files": [{"id": k, "name": v[0]} for k, v in reversed(self.files.items())]})

    @staticmethod
    def out(status, data):
        return status, {}, json.dumps(data).encode()


class Base(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fintrack-drive-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        dirs = override_settings(BACKUP_DIR=self.tmp / "backups", MEDIA_ROOT=self.tmp / "media")
        dirs.enable()
        self.addCleanup(dirs.disable)
        cache.clear()
        self.google = Google()
        p = mock.patch.object(drive, "_http", self.google)
        p.start()
        self.addCleanup(p.stop)
        self.admin = get_user_model().objects.create_superuser("boss", "boss@example.com", "pw-12345-long")
        self.client.force_login(self.admin)
        ServerSettings.load()

    def connect(self, **more):
        ServerSettings.objects.update(drive_client_id=ID, drive_client_secret=mailer.lock("shh"), drive_token=mailer.lock("refresh-secret"),
                                      drive_token_at=timezone.now() - timedelta(days=30), drive_on=True, **more)

    def s(self):
        return ServerSettings.current()


class ConnectTests(Base):
    def start(self, **kw):
        return self.client.post(reverse("server_settings"), {"action": "drive_start", "drive-drive_client_id": ID, "drive-secret": "shh", **kw})

    def test_code_then_yes(self):
        self.assertRedirects(self.start(), reverse("server_settings") + "#drive", fetch_redirect_response=False)
        self.assertEqual(self.google.scope, drive.SCOPE)
        self.assertContains(self.client.get(reverse("server_settings")), "GQVQ-JKEC")
        poll = lambda: self.client.post(reverse("server_settings_drive")).json()
        self.assertEqual(poll()["state"], "waiting")
        self.google.said = "yes"
        self.assertEqual(poll()["state"], "waiting")            # asked too soon: Google isn't asked again yet
        cache.delete(drive.PENDING_KEY + ":asked")
        self.assertEqual(poll()["state"], "connected")
        s = self.s()
        self.assertTrue(drive.ready(s))
        for kept in (s.drive_token, s.drive_client_secret):
            self.assertNotIn("secret", kept)
            self.assertNotIn("shh", kept)
        self.assertNotContains(self.client.get(reverse("server_settings")), "GQVQ-JKEC")

    def test_no_and_a_wrong_client(self):
        self.start()
        self.google.said = "access_denied"
        out = self.client.post(reverse("server_settings_drive")).json()
        self.assertEqual(out["state"], "failed")
        self.assertIsNone(drive.pending())
        self.assertContains(self.start(**{"drive-drive_client_id": "9-z.apps.googleusercontent.com"}), "know that client ID")
        self.assertContains(self.start(**{"drive-drive_client_id": "nonsense"}), "ends with .apps.googleusercontent.com")

    def test_only_admins(self):
        self.client.force_login(get_user_model().objects.create_user("someone", password="pw-12345-long"))
        self.assertEqual(self.client.post(reverse("server_settings_drive")).status_code, 302)

    def test_disconnect_forgets_the_key_and_tells_google(self):
        self.connect()
        self.client.post(reverse("server_settings"), {"action": "drive_off"})
        self.assertEqual(self.s().drive_token, "")
        self.assertIn(("POST", drive.REVOKE_URL), self.google.calls)


class CopyTests(Base):
    def test_a_weekly_backup_goes_to_both_places(self):
        self.connect()
        with mock.patch.object(drive, "PIECE", 5000):
            r = backup_mail.send()
        self.assertTrue(r.on_drive)
        (name, blob), = self.google.files.values()
        self.assertEqual(blob, r.path.read_bytes())
        self.assertEqual(name, r.path.name)
        self.assertEqual(self.s().drive_error, "")
        self.assertIsNotNone(self.s().drive_sent_at)
        self.assertIn("Google Drive too", mail.outbox[0].body)

    def test_locked_there_too(self):
        self.connect(backup_lock=mailer.lock("long-password"))
        r = backup_mail.send()
        (name, blob), = self.google.files.values()
        self.assertTrue(name.endswith(backup_lock.SUFFIX))
        self.assertTrue(backup_lock.is_locked(blob))
        sealed, opened = self.tmp / "a.locked", self.tmp / "a.zip"
        sealed.write_bytes(blob)
        backup_lock.unlock_file(sealed, opened, "long-password")
        self.assertEqual(opened.read_bytes(), r.path.read_bytes())

    def test_too_big_for_email_still_goes(self):
        self.connect()
        with mock.patch.object(backup_mail, "max_bytes", return_value=10):
            r = backup_mail.send()
        self.assertEqual((r.attached, r.on_drive), (False, True))
        self.assertEqual(mail.outbox[0].attachments, [])

    def test_only_the_newest_stay_and_other_kinds_are_left(self):
        self.connect(drive_keep=2)
        self.google.files = {"a": ("weekly-backup-1.zip", b""), "b": ("weekly-backup-2.zip", b""), "c": ("auto-backup-1.zip", b""), "d": ("holiday.jpg", b"")}
        ServerSettings.objects.update(drive_folder="folder-1")
        backup_mail.drive_now()
        self.assertEqual(sorted(self.google.files), ["b", "c", "d", "f1"])

    def test_a_failure_leaves_the_email_and_says_why(self):
        self.connect()
        self.google.full = True
        self.assertFalse(backup_mail.send().on_drive)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("full", self.s().drive_error)
        from apps.notifications.services import _for_admins

        self.assertTrue(any(row[5].startswith("drive:") for row in _for_admins(self.admin, self.s())))

    def test_a_copy_that_came_out_different_is_removed(self):
        self.connect()
        self.google.spoil = True
        self.assertFalse(backup_mail.drive_now())
        self.assertEqual(self.google.files, {})

    def test_the_connection_ended_after_a_week_says_how_to_fix_it(self):
        self.connect()
        ServerSettings.objects.update(drive_token_at=timezone.now() - timedelta(days=7))
        self.google.refuse_refresh = True
        backup_mail.drive_now()
        self.assertIn("Publish app", self.s().drive_error)

    def test_drive_alone_is_enough(self):
        self.connect(backup_often_hours=6)
        backup_mail.send_often_now()
        self.assertEqual(mail.outbox, [])
        self.assertEqual(len(self.google.files), 1)

    def test_not_connected_nothing_changes(self):
        self.assertFalse(backup_mail.send().on_drive)
        self.assertEqual(self.google.calls, [])
