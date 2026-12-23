"""The safety net around background jobs, all set by an admin on Account → Email & background jobs:
quiet hours (timed emails wait for the morning), the weekly backup by email (a copy away from the server), and the
outside health check (a service that emails you when the worker's visits stop)."""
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

from apps.accounts.forms import BackupSettingsForm, HealthSettingsForm, JobsSettingsForm
from apps.accounts.models import ServerSettings, UserProfile
from apps.core import backup_mail, jobs
from apps.core.site_health import site_warnings

User = get_user_model()
BROKER = override_settings(CELERY_BROKER_URL="memory://")
LOCMEM = override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")


def save(**kw):
    s = ServerSettings.load()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


def at(d, hour, minute=0):
    return timezone.make_aware(datetime(d.year, d.month, d.day, hour, minute))


FRIDAY = date(2026, 12, 18)          # a Friday


# ── Quiet hours ─────────────────────────────────────────────────────────────

class QuietHoursTests(TestCase):
    def test_past_midnight(self):
        s = ServerSettings(quiet_hours=True, quiet_from=23, quiet_to=7)
        self.assertTrue(s.is_quiet(at(FRIDAY, 23, 30)))
        self.assertTrue(s.is_quiet(at(FRIDAY, 6, 59)))
        self.assertFalse(s.is_quiet(at(FRIDAY, 7, 0)))
        self.assertFalse(s.is_quiet(at(FRIDAY, 22, 59)))
        self.assertEqual(s.quiet_end(at(FRIDAY, 23, 30)), at(FRIDAY + timedelta(days=1), 7))
        self.assertEqual(s.quiet_end(at(FRIDAY, 2, 0)), at(FRIDAY, 7))

    def test_within_a_day_off_and_empty(self):
        self.assertTrue(ServerSettings(quiet_from=13, quiet_to=15).is_quiet(at(FRIDAY, 14)))
        self.assertFalse(ServerSettings(quiet_from=13, quiet_to=15).is_quiet(at(FRIDAY, 15)))
        self.assertFalse(ServerSettings(quiet_hours=False).is_quiet(at(FRIDAY, 2)))
        self.assertFalse(ServerSettings(quiet_from=5, quiet_to=5).is_quiet(at(FRIDAY, 5)))

    def test_the_start_is_on_at_23_to_7(self):
        s = ServerSettings()
        self.assertEqual((s.quiet_hours, s.quiet_from, s.quiet_to, s.quiet_urgent, s.quiet_tasks), (True, 23, 7, True, True))


@BROKER
class QuietTickTests(TestCase):
    """At night the worker only runs what the admin lets through."""

    def setUp(self):
        cache.clear()

    def run_tick(self, when, **settings):
        save(use_celery=True, **settings)
        calls = []

        def note(name):
            return lambda *a, **k: calls.append((name, k)) or 0
        paths = {"apps.cards.usdfix.run_all": "dollar", "apps.cards.email.run_daily": "cards",
                 "apps.overview.reminders.run_due": "money", "apps.business.core.summary.run_due": "farm",
                 "apps.productivity.emails.run": "work", "apps.core.backup_mail.run_due": "backup",
                 "apps.core.jobs.keep_records": "records"}
        patches = [mock.patch(p, side_effect=note(n)) for p, n in paths.items()]
        for p in patches:
            p.start()
        try:
            jobs.tick(when)
        finally:
            for p in patches:
                p.stop()
        return calls

    def test_at_night_only_the_urgent_ones(self):
        calls = self.run_tick(at(FRIDAY, 0, 5), card_alert_hour=0)
        self.assertEqual([n for n, _k in calls], ["records", "dollar", "work"])
        self.assertEqual(calls[1][1]["quiet_until"], at(FRIDAY, 7))       # the dollar ones: last hour only, the rest at 7
        self.assertEqual(calls[2][1], {"briefs": False})                  # task reminders, not "Your day"
        self.assertTrue(jobs.last_run().quiet)

    def test_nothing_through_when_the_admin_says_so(self):
        calls = self.run_tick(at(FRIDAY, 0, 5), quiet_urgent=False, quiet_tasks=False)
        self.assertEqual([n for n, _k in calls], ["records"])

    def test_quiet_hours_off_everything_runs(self):
        calls = self.run_tick(at(FRIDAY, 0, 5), quiet_hours=False, card_alert_hour=0)
        self.assertEqual([n for n, _k in calls], ["records", "dollar", "cards", "money", "farm", "work"])

    def test_the_morning_after_everything_goes(self):
        calls = self.run_tick(at(FRIDAY, 7, 0), card_alert_hour=7)
        self.assertEqual([n for n, _k in calls], ["records", "dollar", "cards", "money", "farm", "work"])
        self.assertIsNone(calls[1][1].get("quiet_until"))


class QuietFormTests(TestCase):
    def form(self, **over):
        data = {"jobs-use_celery": "0", "jobs-card_alert_hour": "8", "jobs-remind_hour": "7", "jobs-summary_hour": "20",
                "jobs-quiet_hours": "on", "jobs-quiet_from": "23", "jobs-quiet_to": "7", "jobs-stale_minutes": "5"}
        data.update(over)
        return JobsSettingsForm(data, instance=ServerSettings.load(), prefix="jobs")

    def test_the_start_is_fine(self):
        self.assertTrue(self.form().is_valid())

    def test_a_daily_email_inside_the_quiet_hours_is_refused(self):
        f = self.form(**{"jobs-remind_hour": "6"})
        self.assertFalse(f.is_valid())
        self.assertIn("06:00 is inside the quiet hours", f.errors["remind_hour"][0])

    def test_the_same_start_and_end(self):
        f = self.form(**{"jobs-quiet_to": "23"})
        self.assertFalse(f.is_valid())
        self.assertIn("quiet_to", f.errors)

    def test_quiet_hours_off_any_hour(self):
        data = {"jobs-remind_hour": "3"}
        f = self.form(**data)
        self.assertFalse(f.is_valid())
        f = JobsSettingsForm({**f.data, "jobs-quiet_hours": ""}, instance=ServerSettings.load(), prefix="jobs")
        self.assertTrue(f.is_valid(), f.errors)

    def test_the_weekly_backup_inside_new_quiet_hours(self):
        save(backup_day=4, backup_hour=6)
        f = self.form(**{"jobs-quiet_to": "8"})
        self.assertFalse(f.is_valid())
        self.assertIn("weekly backup (06:00)", f.errors["quiet_to"][0])


# ── The weekly backup by email ──────────────────────────────────────────────

@LOCMEM
class BackupMailTests(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = Path(tempfile.mkdtemp(prefix="fintrack-weekly-"))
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
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw")
        User.objects.create_user("rahim", "rahim@example.com", "pw")        # not an admin: never gets it

    def test_attached_with_a_copy_on_the_server(self):
        r = backup_mail.send(at(FRIDAY, 9))
        self.assertTrue(r.attached)
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual(m.to, ["root@example.com"])
        self.assertIn("FinTrack backup — 18 Dec 2026", m.subject)
        self.assertIn("Hello root,", m.body)
        self.assertIn("Keep it private", m.body)
        name, blob, kind = m.attachments[0]
        self.assertEqual((name, kind), (r.path.name, "application/zip"))
        self.assertTrue(name.startswith("weekly-backup-"))
        self.assertIn("manifest.json", zipfile.ZipFile(r.path).namelist())
        self.assertEqual(blob, r.path.read_bytes())
        self.assertIsNotNone(ServerSettings.current().backup_sent_at)

    def test_too_big_links_to_the_server_copy(self):
        save(backup_max_mb=1)
        with mock.patch.object(backup_mail, "max_bytes", return_value=10):
            r = backup_mail.send(at(FRIDAY, 9))
        self.assertFalse(r.attached)
        m = mail.outbox[0]
        self.assertEqual(m.attachments, [])
        self.assertIn("too big to attach", m.subject)
        self.assertIn(r.path.name, m.body)
        self.assertIn(reverse("backup_home"), m.body)

    def test_also_send_to_each_once(self):
        save(backup_to="copy@example.com, ROOT@example.com")
        backup_mail.send()
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["copy@example.com", "root@example.com"])
        extra = next(m for m in mail.outbox if m.to == ["copy@example.com"])
        self.assertIn("Hello,", extra.body)

    def test_keeps_only_the_newest_copies(self):
        save(backup_keep=2)
        names = []
        for minute in range(3):
            with mock.patch("apps.core.backup.backup_filename", return_value=f"weekly-backup-2026-12-18-09000{minute}.zip"):
                names.append(backup_mail.send().path.name)
        left = sorted(p.name for p in (self.tmp / "backups").glob("weekly-backup-*.zip"))
        self.assertEqual(len(left), 2)
        self.assertIn(names[-1], left)

    def test_no_one_to_send_to(self):
        User.objects.filter(pk=self.admin.pk).update(email="")
        with self.assertRaises(backup_mail.NoOneToSend):
            backup_mail.send()
        self.assertEqual(backup_mail.run_due(at(FRIDAY, 9)), 0)

    def test_due_on_its_day_from_its_hour_once(self):
        save(backup_day=4, backup_hour=9)
        self.assertEqual(backup_mail.run_due(at(FRIDAY, 8, 59)), 0)
        self.assertEqual(backup_mail.run_due(at(FRIDAY - timedelta(days=1), 10)), 0)
        with mock.patch("django.utils.timezone.now", return_value=at(FRIDAY, 9, 1)):
            self.assertEqual(backup_mail.run_due(at(FRIDAY, 9, 1)), 1)
            self.assertEqual(backup_mail.run_due(at(FRIDAY, 15)), 0)            # once that day
        self.assertEqual(len(mail.outbox), 1)

    def test_off_never(self):
        self.assertFalse(ServerSettings.current().backup_on)
        self.assertEqual(backup_mail.run_due(at(FRIDAY, 9)), 0)

    def test_the_scheduled_command(self):
        out = StringIO()
        call_command("email_backup", "--if-due", stdout=out)
        self.assertIn("off", out.getvalue())
        save(backup_day=timezone.localdate().weekday(), backup_hour=0)
        call_command("email_backup", "--if-due", stdout=out)
        self.assertIn("Backup emailed to root@example.com", out.getvalue())
        call_command("email_backup", "--if-due", stdout=out)
        self.assertIn("Not due now", out.getvalue())
        self.assertEqual(len(mail.outbox), 1)

    def test_overdue_warns_the_admins(self):
        now = timezone.now()
        s = save(backup_day=4)
        self.assertIsNone(backup_mail.overdue(s, now))
        ServerSettings.objects.filter(pk=1).update(backup_sent_at=now - timedelta(days=9))
        self.assertIn("hasn't gone out since", backup_mail.overdue(ServerSettings.current(), now))
        req = RequestFactory().get("/", HTTP_HOST="localhost")
        req.user = self.admin
        self.assertIn("backup_warning", site_warnings(req))


@LOCMEM
class BackupFormAndPageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw")
        self.client.force_login(self.admin)
        self.url = reverse("server_settings")

    def form(self, **over):
        data = {"backup-backup_day": "4", "backup-backup_hour": "9", "backup-backup_to": "", "backup-backup_keep": "4",
                "backup-backup_max_mb": "18"}
        data.update(over)
        return BackupSettingsForm(data, instance=ServerSettings.load(), prefix="backup")

    def test_checks(self):
        self.assertTrue(self.form().is_valid())
        self.assertTrue(self.form(**{"backup-backup_day": ""}).is_valid())
        self.assertIn("isn't an email address", self.form(**{"backup-backup_to": "a@b.com, nope"}).errors["backup_to"][0])
        self.assertIn("backup_keep", self.form(**{"backup-backup_keep": "0"}).errors)
        self.assertIn("backup_max_mb", self.form(**{"backup-backup_max_mb": "500"}).errors)
        self.assertIn("inside the quiet hours", self.form(**{"backup-backup_hour": "3"}).errors["backup_hour"][0])

    def test_saved_from_the_page(self):
        r = self.client.post(self.url, {"action": "backup", "backup-backup_day": "4", "backup-backup_hour": "10",
                                        "backup-backup_to": "copy@example.com;  other@example.com", "backup-backup_keep": "6",
                                        "backup-backup_max_mb": "18"}, follow=True)
        s = ServerSettings.current()
        self.assertEqual((s.backup_day, s.backup_hour, s.backup_keep), (4, 10, 6))
        self.assertEqual(s.backup_to, "copy@example.com, other@example.com")
        self.assertContains(r, "A backup will be emailed every Friday at 10:00")
        self.assertContains(r, "Fridays at 10:00")

    def test_email_one_now(self):
        tmp = Path(tempfile.mkdtemp(prefix="fintrack-now-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        with override_settings(BACKUP_DIR=tmp):
            r = self.client.post(self.url, {"action": "backup_now"}, follow=True)
        self.assertContains(r, "Backup emailed to root@example.com")
        self.assertEqual(len(mail.outbox), 1)

    def test_the_page_shows_it_all(self):
        r = self.client.get(self.url)
        for text in ("Weekly backup by email", "Outside health check", "Quiet hours", "Email me a backup now",
                     "How to set it up", "Count the worker as stopped after"):
            self.assertContains(r, text)

    def test_the_backup_page_points_to_it(self):
        r = self.client.get(reverse("backup_home"))
        self.assertContains(r, "Weekly backup by email")
        self.assertContains(r, reverse("server_settings") + "#backup")


# ── The outside health check ────────────────────────────────────────────────

class FakeResponse:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@BROKER
class HealthCheckTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_the_worker_visits_it(self):
        save(ping_url="https://hc-ping.com/abc")
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as visit:
            jobs.tick(at(FRIDAY, 9, 3))
        req = visit.call_args[0][0]
        self.assertEqual(req.full_url, "https://hc-ping.com/abc")
        self.assertEqual(req.get_header("User-agent"), "FinTrack-health-check")
        self.assertTrue(jobs.last_ping().ok)

    def test_every_few_minutes_as_chosen(self):
        save(ping_url="https://hc-ping.com/abc", ping_every=5)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as visit:
            jobs.tick(at(FRIDAY, 9, 3))
            visit.assert_not_called()
            jobs.tick(at(FRIDAY, 9, 5))
            visit.assert_called_once()

    def test_no_address_no_visit(self):
        with mock.patch("urllib.request.urlopen") as visit:
            jobs.tick(at(FRIDAY, 9))
        visit.assert_not_called()

    def test_a_failed_visit_is_remembered_and_never_breaks_the_tick(self):
        import urllib.error

        save(ping_url="https://hc-ping.com/abc")
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Name or service not known")):
            jobs.tick(at(FRIDAY, 9))
        last = jobs.last_ping()
        self.assertFalse(last.ok)
        self.assertIn("Name or service not known", last.error)

    def test_a_failed_job_tells_healthchecks_at_once(self):
        def jobs_today(s, now, quiet=False):
            yield "card warnings", lambda: 1
            yield "weekly backup", lambda: (_ for _ in ()).throw(RuntimeError("mail server down"))

        save(ping_url="https://hc-ping.com/abc", ping_every=5, use_celery=True)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()) as visit, \
                mock.patch.object(jobs, "_due_jobs", jobs_today):
            jobs.tick(at(FRIDAY, 9, 3))                       # not a ping minute: the failure still goes now
        req = visit.call_args[0][0]
        self.assertEqual(req.full_url, "https://hc-ping.com/abc/fail")
        self.assertIn(b"weekly backup", req.data)
        self.assertEqual(jobs.last_ping().failed, "FinTrack: these jobs failed — weekly backup")

    def test_only_services_that_understand_fail(self):
        self.assertEqual(jobs.fail_url("https://hc-ping.com/abc/"), "https://hc-ping.com/abc/fail")
        self.assertEqual(jobs.fail_url("https://hc.example.org/ping/5f2a"), "https://hc.example.org/ping/5f2a/fail")
        self.assertIsNone(jobs.fail_url("https://uptime.example.com/api/push/xyz?status=up"))
        self.assertIsNone(jobs.fail_url("https://betterstack.example/heartbeat/abc"))
        self.assertIsNone(jobs.fail_url(""))

    def test_form_and_test_button(self):
        self.assertIn("ping_url", HealthSettingsForm({"health-ping_url": "ftp://x.example", "health-ping_every": "1"}, prefix="health").errors)
        admin = User.objects.create_superuser("root", "root@example.com", "pw")
        self.client.force_login(admin)
        with mock.patch("urllib.request.urlopen", return_value=FakeResponse()):
            r = self.client.post(reverse("server_settings"), {"action": "health", "then": "test",
                                                              "health-ping_url": "https://hc-ping.com/abc", "health-ping_every": "2"}, follow=True)
        self.assertContains(r, "The health check service answered")
        s = ServerSettings.current()
        self.assertEqual((s.ping_url, s.ping_every), ("https://hc-ping.com/abc", 2))
        self.assertContains(r, "The service answered at")


class StaleChoiceTests(TestCase):
    def test_the_admin_chooses_when_the_worker_counts_as_stopped(self):
        s = save(stale_minutes=10, worker_seen_at=timezone.now() - timedelta(minutes=7))
        self.assertTrue(jobs.alive(s))
        s = save(stale_minutes=5)
        self.assertFalse(jobs.alive(s))
