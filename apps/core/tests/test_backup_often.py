"""The backup by email every few hours (core/backup_mail.run_often), besides the weekly one: the admin picks how
often — 3, 6, 12, 24 or any number of hours — and the address; by default only when something has changed; quiet
hours wait for the morning unless allowed; failures are told on every admin page and in the bell."""
import shutil
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.forms import OftenBackupForm
from apps.accounts.models import ServerSettings
from apps.core import backup_mail, jobs
from apps.core.site_health import site_warnings

User = get_user_model()
BROKER = override_settings(CELERY_BROKER_URL="memory://")


def save(**kw):
    s = ServerSettings.load()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


def at(d, hour, minute=0):
    return timezone.make_aware(datetime(d.year, d.month, d.day, hour, minute))


DAY = date(2026, 12, 18)


class PeriodTests(TestCase):
    def test_counted_from_midnight(self):
        s = ServerSettings(backup_often_hours=6)
        self.assertEqual(s.often_period(at(DAY, 5, 59)), at(DAY, 0))
        self.assertEqual(s.often_period(at(DAY, 6, 0)), at(DAY, 6))
        self.assertEqual(s.often_period(at(DAY, 23, 10)), at(DAY, 18))
        self.assertEqual(s.often_next(at(DAY, 23, 10)), at(DAY + timedelta(days=1), 0))
        s.backup_often_hours = 24
        self.assertEqual(s.often_period(at(DAY, 15)), at(DAY, 0))

    def test_any_number_of_hours(self):
        s = ServerSettings(backup_often_hours=5)            # doesn't divide a day: steady from 1 Jan, never drifting
        a = s.often_period(at(DAY, 12))
        self.assertEqual(s.often_next(at(DAY, 12)) - a, timedelta(hours=5))
        self.assertEqual(s.often_period(a + timedelta(hours=4, minutes=59)), a)

    def test_due_once_a_period(self):
        s = ServerSettings(backup_often_hours=3)
        self.assertTrue(s.often_due(at(DAY, 10)))
        s.backup_often_checked_at = at(DAY, 9, 1)
        self.assertFalse(s.often_due(at(DAY, 11, 59)))
        self.assertTrue(s.often_due(at(DAY, 12)))
        self.assertFalse(ServerSettings().often_due(at(DAY, 12)))       # off by default


class Dirs(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = Path(tempfile.mkdtemp(prefix="fintrack-often-"))
        cls._dirs = override_settings(BACKUP_DIR=cls.tmp / "backups", MEDIA_ROOT=cls.tmp / "media")
        cls._dirs.enable()

    @classmethod
    def tearDownClass(cls):
        cls._dirs.disable()
        shutil.rmtree(cls.tmp, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        cache.clear()
        for p in (self.tmp / "backups").glob("*.zip"):
            p.unlink()
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw-12345-long")


class SendTests(Dirs):
    def test_only_to_its_own_address(self):
        save(backup_often_hours=6, backup_often_to="safe@example.com, second@example.com")
        self.assertEqual(backup_mail.run_often(at(DAY, 9)), 1)
        self.assertEqual([m.to for m in mail.outbox], [["safe@example.com"], ["second@example.com"]])   # not the admin
        m = mail.outbox[0]
        self.assertIn("FinTrack backup — 18 Dec 2026, 09:00", m.subject)
        self.assertIn("every 6 hours when something has changed", m.body)
        name, blob, kind = m.attachments[0]
        self.assertTrue(name.startswith("auto-backup-"))
        self.assertIn("manifest.json", zipfile.ZipFile(self.tmp / "backups" / name).namelist())
        s = ServerSettings.current()
        self.assertIsNotNone(s.backup_often_sent_at)
        self.assertEqual((len(s.backup_often_hash), s.backup_often_error), (64, ""))
        self.assertEqual(backup_mail.run_often(at(DAY, 11)), 0)          # the same period: once
        self.assertEqual(len(mail.outbox), 2)

    def test_nothing_changed_nothing_sent(self):
        save(backup_often_hours=3, backup_often_to="safe@example.com")
        backup_mail.run_often(at(DAY, 9))
        # what changes by itself isn't a change: the worker's heartbeat, a notification, a sign-in
        ServerSettings.objects.filter(pk=1).update(worker_seen_at=timezone.now())
        from apps.notifications.models import Notification
        Notification.objects.create(user=self.admin, kind="app", title="x")
        User.objects.filter(pk=self.admin.pk).update(last_login=timezone.now())
        self.assertEqual(backup_mail.run_often(at(DAY, 12)), 0)
        self.assertEqual(len(mail.outbox), 1)
        s = ServerSettings.current()
        self.assertGreater(s.backup_often_checked_at, s.backup_often_sent_at)     # it did look
        User.objects.create_user("rina", password="pw-12345-long")             # a real change
        self.assertEqual(backup_mail.run_often(at(DAY, 15)), 1)
        self.assertEqual(len(mail.outbox), 2)

    def test_every_time_when_asked(self):
        save(backup_often_hours=3, backup_often_to="safe@example.com", backup_often_changes_only=False)
        backup_mail.run_often(at(DAY, 9))
        backup_mail.run_often(at(DAY, 12))
        self.assertEqual(len(mail.outbox), 2)

    def test_keeps_its_own_copies(self):
        save(backup_often_hours=1, backup_often_to="safe@example.com", backup_often_keep=2, backup_often_changes_only=False,
             backup_keep=4)
        for h in (9, 10, 11):                  # names are to the second: an hour apart in life, not in a test
            with mock.patch("apps.core.backup.backup_filename", return_value=f"auto-backup-2026-12-18-{h:02d}0000.zip"):
                backup_mail.run_often(at(DAY, h))
        names = sorted(p.name for p in (self.tmp / "backups").glob("*.zip"))
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.startswith("auto-backup-") for n in names))

    def test_a_failure_is_remembered_and_told(self):
        save(backup_often_hours=6, backup_often_to="safe@example.com")
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("mail server down")):
            with self.assertRaises(OSError):
                backup_mail.run_often(at(DAY, 9))
        s = ServerSettings.current()
        self.assertEqual(s.backup_often_error, "mail server down")
        self.assertTrue(s.often_due(at(DAY, 10)))                          # tried again
        self.assertIn("mail server down", backup_mail.overdue_often(s))
        request = RequestFactory().get("/", HTTP_HOST="localhost")
        request.user = self.admin
        self.assertIn("mail server down", site_warnings(request)["often_warning"])
        from apps.notifications.services import scan
        with mock.patch("apps.core.server_status.room", return_value={"disk_pct": 1, "disk_high": False, "memory_pct": 1, "memory_high": False}):
            scan(self.admin)
        self.assertTrue(self.admin.notifications.filter(key__startswith="often-late:").exists())
        backup_mail.run_often(at(DAY, 10))                                  # it goes: all well again
        self.assertIsNone(backup_mail.overdue_often(ServerSettings.current(), at(DAY, 11)))   # the test's day, not today's clock

    def test_late_when_the_worker_stops(self):
        s = save(backup_often_hours=3, backup_often_to="safe@example.com", quiet_hours=False)
        s.backup_often_checked_at = timezone.now() - timedelta(hours=6)
        self.assertIsNone(backup_mail.overdue_often(s))
        s.backup_often_checked_at = timezone.now() - timedelta(hours=8)
        self.assertIn("hasn't run since", backup_mail.overdue_often(s))
        s.quiet_hours = True                                                # waiting out an 8-hour night is fine
        self.assertIsNone(backup_mail.overdue_often(s))


@BROKER
class WorkerTests(Dirs):
    def tick(self, when, **kw):
        save(use_celery=True, backup_often_hours=3, backup_often_to="safe@example.com", **kw)
        with mock.patch.object(backup_mail, "run_often", return_value=1) as run:
            jobs.tick(when)
        return run

    def test_the_worker_sends_it(self):
        self.tick(at(DAY, 9)).assert_called_once()
        self.assertEqual(dict(jobs.last_run().busy).get("regular backup"), 1)

    def test_at_night_it_waits_unless_allowed(self):
        self.tick(at(DAY, 2)).assert_not_called()
        cache.clear()
        self.tick(at(DAY, 2), backup_often_quiet=True).assert_called_once()

    def test_a_failure_waits_an_hour(self):
        save(use_celery=True, backup_often_hours=3, backup_often_to="safe@example.com")
        with mock.patch.object(backup_mail, "run_often", side_effect=OSError) as run:
            jobs.tick(at(DAY, 9))
            jobs.tick(at(DAY, 9, 1))
            jobs.tick(at(DAY, 10, 0))
        self.assertEqual(run.call_count, 2)

    def test_the_command_for_a_server_without_the_worker(self):
        save(backup_often_hours=6, backup_often_to="safe@example.com", quiet_hours=False)
        out = StringIO()
        call_command("email_backup", "--if-due", stdout=out)
        self.assertIn("Regular backup emailed.", out.getvalue())
        call_command("email_backup", "--regular", stdout=out)
        self.assertEqual(len(mail.outbox), 2)


class FormTests(TestCase):
    def form(self, **data):
        return OftenBackupForm({f"often-{k}": v for k, v in data.items()}, instance=ServerSettings.load(), prefix="often")

    def test_presets_and_any_number(self):
        f = self.form(every="6", backup_often_to="a@example.com")
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().backup_often_hours, 6)
        f = self.form(every="custom", backup_often_hours="8", backup_often_to="a@example.com")
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().backup_often_hours, 8)
        self.assertEqual(OftenBackupForm(instance=ServerSettings.current()).fields["every"].initial, "custom")

    def test_what_it_refuses(self):
        self.assertIn("backup_often_hours", self.form(every="custom", backup_often_to="a@example.com").errors)
        self.assertIn("backup_often_hours", self.form(every="custom", backup_often_hours="721", backup_often_to="a@example.com").errors)
        self.assertIn("backup_often_to", self.form(every="3").errors)
        self.assertIn("backup_often_to", self.form(every="3", backup_often_to="not-an-address").errors)

    def test_off_clears_the_hours(self):
        save(backup_often_hours=3, backup_often_to="a@example.com")
        f = self.form(every="off", backup_often_to="a@example.com")
        self.assertTrue(f.is_valid(), f.errors)
        self.assertIsNone(f.save().backup_often_hours)


class PageTests(Dirs):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        self.url = reverse("server_settings")

    def test_save_and_see_it(self):
        r = self.client.post(self.url, {"action": "often", "often-every": "12", "often-backup_often_to": "safe@example.com",
                                        "often-backup_often_keep": "5", "often-backup_often_changes_only": "on"}, follow=True)
        s = ServerSettings.current()
        self.assertEqual((s.backup_often_hours, s.backup_often_to, s.backup_often_keep, s.backup_often_changes_only, s.backup_often_quiet),
                         (12, "safe@example.com", 5, True, False))
        self.assertContains(r, "A backup goes to safe@example.com every 12 hours.")
        self.assertContains(r, 'id="often"')
        self.assertContains(r, "Next look")

    def test_send_one_now(self):
        save(backup_often_hours=6, backup_often_to="safe@example.com")
        r = self.client.post(self.url, {"action": "often_now"}, follow=True)
        self.assertEqual(mail.outbox[0].to, ["safe@example.com"])
        self.assertContains(r, "Backup emailed to safe@example.com")
        self.assertContains(r, "auto-backup-")                               # the copy, to download

    def test_send_one_now_needs_an_address(self):
        r = self.client.post(self.url, {"action": "often_now"}, follow=True)
        self.assertEqual(mail.outbox, [])
        self.assertContains(r, "Give an address")

    def test_only_admins(self):
        self.client.force_login(User.objects.create_user("rina", password="pw-12345-long"))
        self.client.post(self.url, {"action": "often", "often-every": "3", "often-backup_often_to": "x@example.com"})
        self.assertIsNone(ServerSettings.current().backup_often_hours)
