"""Emailed backups locked with a password (core/backup_lock.py): sealed before they're attached, opened on the
Backup & restore page or with `manage.py unlock_backup`; no password set — a plain .zip, as before."""
import io
import os
import shutil
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.accounts.models import ServerSettings
from apps.core import backup_lock, backup_mail, mailer

User = get_user_model()
PASSWORD = "a-long-backup-pass"


class LockFileTests(TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fintrack-lock-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def roundtrip(self, data):
        src, sealed, back = self.tmp / "a.zip", self.tmp / "a.zip.locked", self.tmp / "b.zip"
        src.write_bytes(data)
        backup_lock.lock_file(src, sealed, PASSWORD)
        self.assertTrue(backup_lock.is_locked_file(sealed))
        self.assertNotIn(data[:64], sealed.read_bytes()) if data else None
        backup_lock.unlock_file(sealed, back, PASSWORD)
        return back.read_bytes()

    def test_small_empty_and_many_pieces(self):
        for data in (b"", b"hello", os.urandom(backup_lock.PIECE), os.urandom(backup_lock.PIECE * 2 + 17)):
            self.assertEqual(self.roundtrip(data), data)

    def test_a_wrong_password_opens_nothing(self):
        src, sealed, back = self.tmp / "a", self.tmp / "a.locked", self.tmp / "b"
        src.write_bytes(b"secret records")
        backup_lock.lock_file(src, sealed, PASSWORD)
        with self.assertRaises(backup_lock.WrongPassword):
            backup_lock.unlock_file(sealed, back, "not-the-password")
        self.assertFalse(back.exists())

    def test_a_file_cut_short_or_changed_is_refused(self):
        src, sealed, back = self.tmp / "a", self.tmp / "a.locked", self.tmp / "b"
        src.write_bytes(os.urandom(backup_lock.PIECE + 100))
        backup_lock.lock_file(src, sealed, PASSWORD)
        whole = sealed.read_bytes()
        first_piece_end = len(backup_lock.MAGIC) + backup_lock.SALT_SIZE + 4 + 12 + backup_lock.PIECE + 16
        for broken in (whole[:first_piece_end], whole[:-5], whole[:200] + bytes([whole[200] ^ 1]) + whole[201:]):
            sealed.write_bytes(broken)
            with self.assertRaises(backup_lock.WrongPassword):
                backup_lock.unlock_file(sealed, back, PASSWORD)


class Dirs(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = Path(tempfile.mkdtemp(prefix="fintrack-lockmail-"))
        cls._dirs = override_settings(BACKUP_DIR=cls.tmp / "backups", MEDIA_ROOT=cls.tmp / "media")
        cls._dirs.enable()

    @classmethod
    def tearDownClass(cls):
        cls._dirs.disable()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        for p in (self.tmp / "backups").glob("*"):
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw-12345-long")

    def lock(self, password=PASSWORD):
        s = ServerSettings.load()
        s.backup_lock = mailer.lock(password) if password else ""
        s.save()


class EmailTests(Dirs):
    def test_no_password_a_plain_zip_as_before(self):
        backup_mail.send()
        name, blob, kind = mail.outbox[0].attachments[0]
        self.assertTrue(name.endswith(".zip"))
        self.assertEqual(kind, "application/zip")
        self.assertIn("manifest.json", zipfile.ZipFile(io.BytesIO(blob)).namelist())
        self.assertNotIn("locked", mail.outbox[0].body)

    def test_with_a_password_only_the_sealed_copy_is_emailed(self):
        self.lock()
        result = backup_mail.send()
        self.assertTrue(result.locked)
        m = mail.outbox[0]
        name, blob, kind = m.attachments[0]
        self.assertTrue(name.endswith(".zip.locked"))
        self.assertEqual(kind, "application/octet-stream")
        self.assertTrue(backup_lock.is_locked(blob))
        self.assertFalse(zipfile.is_zipfile(io.BytesIO(blob)))
        self.assertIn("locked with your backup password", m.body)
        self.assertIn("unlock_backup", m.body)
        self.assertIn("&#128274;", m.alternatives[0][0])
        self.assertTrue(zipfile.is_zipfile(result.path))           # the copy on the server stays plain, for restoring here
        sealed = self.tmp / name
        sealed.write_bytes(blob)
        back = self.tmp / "opened.zip"
        backup_lock.unlock_file(sealed, back, PASSWORD)
        self.assertEqual(back.read_bytes(), result.path.read_bytes())

    def test_the_regular_backup_is_locked_too(self):
        self.lock()
        s = ServerSettings.load()
        s.backup_often_hours, s.backup_often_to = 6, "safe@example.com"
        s.save()
        backup_mail.send(often=True)
        self.assertTrue(mail.outbox[0].attachments[0][0].endswith(".locked"))

    def test_a_password_this_server_cant_read_never_sends_it_plain(self):
        s = ServerSettings.load()
        s.backup_lock = "gAAAA-not-readable-here"
        s.save()
        with self.assertRaises(backup_mail.LockUnreadable):
            backup_mail.send()
        self.assertEqual(mail.outbox, [])


class OpensAgainTests(Dirs):
    """Every backup is opened as a restore would open it before it's emailed or takes an older one's place."""

    def files(self):
        return sorted(p.name for p in (self.tmp / "backups").glob("*") if p.is_file())

    def test_a_file_that_doesnt_open_isnt_sent_and_the_old_one_stays(self):
        backup_mail.send()
        before = self.files()
        mail.outbox.clear()
        with mock.patch("apps.core.backup.read_backup", side_effect=ValueError("bad zip")), self.assertRaises(backup_mail.Damaged) as c:
            backup_mail.send()
        self.assertIn("bad zip", str(c.exception))
        self.assertEqual((mail.outbox, self.files()), ([], before))

    def test_a_locked_copy_that_doesnt_open_isnt_sent(self):
        self.lock()
        with mock.patch("apps.core.backup_lock.unlock_file", side_effect=backup_lock.WrongPassword()), self.assertRaises(backup_mail.Damaged):
            backup_mail.send()
        self.assertEqual(mail.outbox, [])


class RestoreTests(Dirs):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.lock()
        backup_mail.send()
        name, blob, kind = mail.outbox[0].attachments[0]
        self.name, self.blob = name, blob

    def upload(self, password=None):
        from django.core.files.uploadedfile import SimpleUploadedFile

        data = {"backup": SimpleUploadedFile(self.name, self.blob, content_type="application/octet-stream")}
        if password is not None:
            data["backup_password"] = password
        return self.client.post(reverse("backup_upload"), data, follow=True)

    def test_the_restore_page_asks_for_the_password(self):
        r = self.upload()
        self.assertContains(r, "This backup is locked")
        r = self.upload("wrong-wrong-wrong")
        self.assertContains(r, "That password doesn")
        r = self.upload(PASSWORD)
        self.assertEqual(r.resolver_match.url_name, "backup_preview")
        waiting = list((self.tmp / "backups" / ".incoming").glob("*"))
        self.assertEqual(len(waiting), 1)                              # only the opened copy waits for the confirm step
        self.assertTrue(zipfile.is_zipfile(waiting[0]))

    def test_the_page_says_it_takes_locked_files(self):
        page = self.client.get(reverse("backup_home"))
        self.assertContains(page, ".locked")
        self.assertContains(page, 'name="backup_password"')

    def test_unlock_backup_on_any_computer(self):
        sealed = self.tmp / self.name
        sealed.write_bytes(self.blob)
        out = self.tmp / "restored.zip"
        with mock.patch("getpass.getpass", return_value=PASSWORD):
            call_command("unlock_backup", str(sealed), "--out", str(out), stdout=io.StringIO())
        self.assertIn("manifest.json", zipfile.ZipFile(out).namelist())
        with mock.patch("getpass.getpass", return_value="nope-nope-nope"), self.assertRaises(CommandError):
            call_command("unlock_backup", str(sealed), "--out", str(self.tmp / "again.zip"), stdout=io.StringIO())
        with self.assertRaises(CommandError):
            call_command("backup_restore", str(sealed), "--yes", stdout=io.StringIO())


class AdminPageTests(Dirs):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_set_change_and_remove(self):
        url = reverse("server_settings")
        self.assertContains(self.client.get(url), "Lock emailed backups with a password")
        r = self.client.post(url, {"action": "backup_lock", "lock-password": "short", "lock-again": "short"})
        self.assertEqual(ServerSettings.current().backup_lock, "")
        r = self.client.post(url, {"action": "backup_lock", "lock-password": PASSWORD, "lock-again": PASSWORD + "x"})
        self.assertContains(r, "The two don")
        self.client.post(url, {"action": "backup_lock", "lock-password": PASSWORD, "lock-again": PASSWORD})
        s = ServerSettings.current()
        self.assertNotIn(PASSWORD, s.backup_lock)                    # kept encrypted, like the mail password
        self.assertEqual(backup_lock.password(s), PASSWORD)
        page = self.client.get(url)
        self.assertNotContains(page, PASSWORD)
        self.assertContains(page, "Remove the password")
        self.client.post(url, {"action": "backup_lock_clear"})
        self.assertEqual(ServerSettings.current().backup_lock, "")
