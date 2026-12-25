"""Email & background jobs: the SMTP server an admin saves (else the .env's), and Celery beat + worker doing the
timed emails when an admin turns it on — with the pages taking over whenever the worker stops."""
import smtplib
from datetime import datetime, timedelta
from decimal import Decimal as D
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.mail import EmailMessage, EmailMultiAlternatives
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import ServerSettings, UserProfile
from apps.core import jobs, mailer
from apps.core.site_health import site_warnings

User = get_user_model()
BROKER = override_settings(CELERY_BROKER_URL="memory://")
NO_ENV = override_settings(EMAIL_HOST_USER="", EMAIL_HOST_PASSWORD="")
ENV = override_settings(EMAIL_HOST="smtp.env.example", EMAIL_PORT=587, EMAIL_USE_TLS=True, EMAIL_HOST_USER="env@example.com",
                        EMAIL_HOST_PASSWORD="env-pass", DEFAULT_FROM_EMAIL="FinTrack <env@example.com>")


def save(**kw):
    s = ServerSettings.load()
    for k, v in kw.items():
        setattr(s, k, v)
    s.save()
    return s


def ticking(minutes_ago=0):
    ServerSettings.objects.filter(pk=ServerSettings.load().pk).update(worker_seen_at=timezone.now() - timedelta(minutes=minutes_ago))


# ── Which SMTP server ───────────────────────────────────────────────────────

@NO_ENV
class SmtpChoiceTests(TestCase):
    def test_nothing_set_prints_to_the_log(self):
        self.assertIsNone(mailer.smtp_config())
        self.assertEqual(type(mailer.connection(None)).__module__, "django.core.mail.backends.console")

    @ENV
    def test_the_env_when_nothing_is_saved(self):
        cfg = mailer.smtp_config()
        self.assertEqual((cfg.source, cfg.host, cfg.user, cfg.password), ("env", "smtp.env.example", "env@example.com", "env-pass"))

    @ENV
    def test_saved_in_the_app_wins(self):
        save(smtp_host="smtp.gmail.com", smtp_user="me@gmail.com", smtp_password=mailer.lock("app-pass"), smtp_security="ssl")
        cfg = mailer.smtp_config()
        self.assertEqual((cfg.source, cfg.host, cfg.port, cfg.use_ssl, cfg.use_tls), ("admin", "smtp.gmail.com", 465, True, False))
        self.assertEqual((cfg.password, cfg.from_email), ("app-pass", "FinTrack <me@gmail.com>"))
        conn = mailer.connection(cfg)
        self.assertEqual((conn.host, conn.port, conn.username, conn.password, conn.use_ssl), ("smtp.gmail.com", 465, "me@gmail.com", "app-pass", True))

    def test_the_password_is_stored_locked(self):
        token = mailer.lock("app-pass")
        self.assertNotIn("app-pass", token)
        self.assertEqual(mailer.unlock(token), "app-pass")
        self.assertEqual(mailer.unlock(""), "")

    @ENV
    def test_locked_under_another_secret_key_falls_back_to_the_env(self):
        save(smtp_host="smtp.gmail.com", smtp_user="me@gmail.com", smtp_password=mailer.lock("app-pass"))
        with override_settings(SECRET_KEY="another-server-another-key"):
            self.assertIsNone(mailer.unlock(ServerSettings.current().smtp_password))
            self.assertEqual(mailer.smtp_config().source, "env")

    def test_its_own_sender_on_messages_left_to_the_default(self):
        save(smtp_host="smtp.gmail.com", smtp_user="me@gmail.com", smtp_password=mailer.lock("x"), from_email="Money <me@gmail.com>")
        sent = []
        with mock.patch.object(mailer, "connection", return_value=mock.Mock(send_messages=lambda ms: sent.extend(ms) or len(ms))):
            mailer.send_now([EmailMessage(subject="a", body="b", to=["x@example.com"]),
                             EmailMessage(subject="a", body="b", from_email="Other <o@example.com>", to=["x@example.com"])])
        self.assertEqual([m.from_email for m in sent], ["Money <me@gmail.com>", "Other <o@example.com>"])


# ── The background switch ──────────────────────────────────────────────────

class SwitchTests(TestCase):
    def test_off_without_a_broker_even_when_switched_on(self):
        save(use_celery=True)
        ticking()
        self.assertFalse(jobs.configured())
        self.assertFalse(jobs.background())

    @BROKER
    def test_on_when_switched_on_and_the_worker_ticks(self):
        self.assertFalse(jobs.background())                 # off by default
        save(use_celery=True)
        self.assertFalse(jobs.background())                 # never ticked
        ticking(2)
        self.assertTrue(jobs.background())
        ticking(6)
        self.assertFalse(jobs.background())                 # stopped: the pages send again
        self.assertTrue(jobs.status().stopped)

    @BROKER
    def test_admins_are_warned_on_every_page_when_it_stops(self):
        admin = User.objects.create_superuser("root", "root@example.com", "pw")
        person = User.objects.create_user("rahim", "r@example.com", "pw")
        save(use_celery=True)
        ticking(20)

        def warning(user):
            request = RequestFactory().get("/", HTTP_HOST="127.0.0.1")
            request.user = user
            return site_warnings(request).get("worker_warning")

        self.assertIn("hasn't checked in since", warning(admin))
        self.assertIsNone(warning(person))
        ticking()
        self.assertIsNone(warning(admin))
        self.client.force_login(admin)
        ticking(20)
        self.assertContains(self.client.get(reverse("wallet_list")), "Check background jobs")


# ── Emails from pages go to the worker ─────────────────────────────────────

@override_settings(EMAIL_BACKEND="apps.core.mailer.Backend")
class QueueTests(TestCase):
    def setUp(self):
        self.sent = []
        patcher = mock.patch.object(mailer, "connection", return_value=mock.Mock(send_messages=lambda ms: self.sent.extend(ms) or len(ms)))
        patcher.start()
        self.addCleanup(patcher.stop)

    def message(self):
        m = EmailMultiAlternatives(subject="Hello", body="Plain", to=["a@example.com"], cc=["c@example.com"], reply_to=["r@example.com"],
                                   headers={"X-Thing": "1"})
        m.attach_alternative("<p>Html</p>", "text/html")
        m.attach("note.txt", b"bytes \xe0\xa6\x9f", "text/plain")
        return m

    def test_sent_right_away_when_off(self):
        self.assertEqual(self.message().send(), 1)
        self.assertEqual(len(self.sent), 1)

    @BROKER
    def test_handed_to_the_worker_when_on(self):
        save(use_celery=True)
        ticking()
        with mock.patch("apps.core.tasks.send_email.apply_async") as queue:
            self.assertEqual(self.message().send(), 1)
        self.assertEqual(self.sent, [])
        packed = queue.call_args.kwargs["args"][0]
        self.assertEqual(len(packed), 1)
        again = mailer.unpack(packed[0])
        self.assertEqual((again.subject, again.body, again.to, again.cc, again.reply_to), ("Hello", "Plain", ["a@example.com"], ["c@example.com"], ["r@example.com"]))
        self.assertEqual(again.extra_headers, {"X-Thing": "1"})
        self.assertEqual([tuple(a) for a in again.alternatives], [("<p>Html</p>", "text/html")])
        self.assertEqual(again.attachments[0][:2], ("note.txt", "bytes ট"))

    @BROKER
    def test_a_broken_queue_sends_it_now(self):
        save(use_celery=True)
        ticking()
        with mock.patch("apps.core.tasks.send_email.apply_async", side_effect=OSError("redis down")):
            self.assertEqual(self.message().send(), 1)
        self.assertEqual(len(self.sent), 1)

    @BROKER
    def test_inside_the_worker_it_goes_straight_out(self):
        save(use_celery=True)
        ticking()
        with mock.patch("apps.core.tasks.send_email.apply_async") as queue, mailer.direct():
            self.message().send()
        queue.assert_not_called()
        self.assertEqual(len(self.sent), 1)

    def test_the_worker_task_sends_and_retries_on_a_mail_outage(self):
        from apps.core import tasks

        packed = [mailer.pack(self.message())]
        tasks.send_email.apply(args=[packed])
        self.assertEqual([m.subject for m in self.sent], ["Hello"])
        with mock.patch.object(mailer, "send_now", side_effect=smtplib.SMTPServerDisconnected("gone")), \
                mock.patch.object(tasks.send_email, "retry", side_effect=RuntimeError("retry")) as retry:
            with self.assertRaises(RuntimeError):
                tasks.send_email.apply(args=[packed], throw=True)
        self.assertEqual(retry.call_args.kwargs["countdown"], 60)


# ── The tick ────────────────────────────────────────────────────────────────

def at(hour, minute=0):
    return timezone.make_aware(datetime.combine(timezone.localdate(), datetime.min.time()).replace(hour=hour, minute=minute))


@BROKER
class TickTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_off_it_only_checks_in(self):
        with mock.patch.object(jobs, "_due_jobs") as due:
            self.assertEqual(jobs.tick(at(9)), {})
        due.assert_not_called()
        self.assertTrue(jobs.alive())

    def run_tick(self, when, **settings):
        save(use_celery=True, **settings)
        calls = []
        names = {"apps.cards.usdfix.run_all": "dollar", "apps.cards.email.run_daily": "cards",
                 "apps.overview.reminders.run_due": "money", "apps.business.core.summary.run_due": "farm",
                 "apps.productivity.emails.run": "work"}
        patches = [mock.patch(path, side_effect=lambda *a, _n=name, **k: calls.append(_n) or 0) for path, name in names.items()]
        for p in patches:
            p.start()
        try:
            jobs.tick(when)
        finally:
            for p in patches:
                p.stop()
        return calls

    def test_on_everything_due_runs(self):
        self.assertEqual(self.run_tick(at(9), card_alert_hour=8), ["dollar", "cards", "money", "farm", "work"])

    def test_card_warnings_wait_for_their_hour_and_then_every_few_minutes(self):
        self.assertNotIn("cards", self.run_tick(at(7, 30), card_alert_hour=8))
        self.assertIn("cards", self.run_tick(at(8, 0), card_alert_hour=8))
        self.assertNotIn("cards", self.run_tick(at(8, 1), card_alert_hour=8))     # same five minutes
        self.assertIn("cards", self.run_tick(at(8, 5), card_alert_hour=8))

    def test_one_job_failing_doesnt_stop_the_rest(self):
        save(use_celery=True)
        with mock.patch("apps.cards.usdfix.run_all", side_effect=RuntimeError("boom")), \
                mock.patch("apps.cards.email.run_daily", return_value={}), mock.patch("apps.overview.reminders.run_due", return_value=0), \
                mock.patch("apps.business.core.summary.run_due", return_value=0), mock.patch("apps.productivity.emails.run", return_value={}) as work:
            done = jobs.tick(at(9))
        self.assertEqual(done["dollar reminders"], "failed")
        work.assert_called_once()

    def test_a_job_that_runs_too_long_is_stopped_and_the_rest_still_run(self):
        from celery.exceptions import SoftTimeLimitExceeded
        from django.conf import settings as dj

        self.assertLess(dj.CELERY_TASK_SOFT_TIME_LIMIT, dj.CELERY_TASK_TIME_LIMIT)     # asked to stop before it's ended
        save(use_celery=True)
        with mock.patch("apps.cards.usdfix.run_all", side_effect=SoftTimeLimitExceeded()), \
                mock.patch("apps.cards.email.run_daily", return_value={}), mock.patch("apps.overview.reminders.run_due", return_value=0), \
                mock.patch("apps.business.core.summary.run_due", return_value=0), mock.patch("apps.productivity.emails.run", return_value={}) as work:
            done = jobs.tick(at(9))
        self.assertEqual(done["dollar reminders"], "failed")
        work.assert_called_once()

    def test_a_real_morning_reminder_goes_out_from_the_worker(self):
        from apps.creditors.models import Creditor, Transaction as CT

        user = User.objects.create_user("rahim", "rahim@example.com", "pw")
        UserProfile.objects.filter(user=user).update(money_reminders=True)
        c = Creditor.objects.create(user=user, name="Karim bhai", due_date=timezone.localdate() - timedelta(days=2))
        CT.objects.create(creditor=c, transaction_type=CT.BORROW, amount=D("5000"), date=timezone.localdate() - timedelta(days=30))
        save(use_celery=True, remind_hour=9)
        jobs.tick(at(8, 59))
        self.assertEqual(len(mail.outbox), 0)
        jobs.tick(at(9, 0))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Karim bhai", mail.outbox[0].body)
        jobs.tick(at(9, 1))
        self.assertEqual(len(mail.outbox), 1)                # once a day


@BROKER
class PagesStandAsideTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rahim", "rahim@example.com", "pw")
        UserProfile.objects.filter(user=self.user).update(card_alerts=True)

    def test_the_card_warning_and_dollar_checks_stand_aside_while_the_worker_runs(self):
        from apps.cards import email as card_email
        from apps.cards import usdfix

        request = RequestFactory().get("/")
        request.user = User.objects.get(pk=self.user.pk)
        self.assertTrue(usdfix.wanted(request))
        cache.clear()
        save(use_celery=True)
        ticking()
        self.assertFalse(card_email.wanted(request))
        self.assertFalse(usdfix.wanted(request))
        ticking(30)                                            # the worker stopped: the pages again
        self.assertTrue(usdfix.wanted(request))

    def test_the_hours_are_the_admins(self):
        from apps.business.core import summary
        from apps.overview import reminders

        self.assertEqual((reminders.remind_hour(), summary.summary_hour()), (7, 20))
        save(remind_hour=6, summary_hour=21)
        self.assertTrue(reminders.due(at(6)))
        self.assertEqual(summary.due_day(at(20, 30)), timezone.localdate() - timedelta(days=1))
        self.assertEqual(summary.due_day(at(21)), timezone.localdate())


# ── The admin page ─────────────────────────────────────────────────────────

@NO_ENV
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class AdminPageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw")
        self.url = reverse("server_settings")

    JOBS_DEFAULTS = {"jobs-quiet_hours": "on", "jobs-quiet_from": "23", "jobs-quiet_to": "7", "jobs-quiet_urgent": "on",
                     "jobs-quiet_tasks": "on", "jobs-stale_minutes": "5"}

    def post(self, action, **data):
        payload = {"action": action, **(self.JOBS_DEFAULTS if action == "jobs" else {})}
        payload.update(data)
        return self.client.post(self.url, payload)

    def test_only_admins(self):
        person = User.objects.create_user("rahim", "r@example.com", "pw")
        self.client.force_login(person)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.admin)
        r = self.client.get(self.url)
        self.assertContains(r, "Email & background jobs")
        self.assertContains(r, "No email server yet")
        self.assertContains(r, "When a page opens")
        self.assertContains(self.client.get(reverse("account_settings")), self.url)

    def test_save_the_server_and_keep_the_password(self):
        self.client.force_login(self.admin)
        r = self.post("mail", **{"mail-smtp_host": " smtp.gmail.com ", "mail-smtp_port": "", "mail-smtp_security": "tls",
                                 "mail-smtp_user": "me@gmail.com", "mail-new_password": "abcd efgh ijkl mnop", "mail-from_email": ""})
        self.assertEqual(r.status_code, 302)
        s = ServerSettings.current()
        self.assertEqual((s.smtp_host, s.smtp_user, mailer.unlock(s.smtp_password)), ("smtp.gmail.com", "me@gmail.com", "abcd efgh ijkl mnop"))
        page = self.client.get(self.url)
        self.assertNotContains(page, "abcd efgh")                 # never shown again
        self.assertContains(page, "Saved. Leave it empty to keep it.")
        self.assertContains(page, "Set here")
        self.post("mail", **{"mail-smtp_host": "smtp.gmail.com", "mail-smtp_security": "tls", "mail-smtp_user": "me@gmail.com",
                             "mail-new_password": "", "mail-from_email": "Money <me@gmail.com>"})
        s = ServerSettings.current()
        self.assertEqual((mailer.unlock(s.smtp_password), s.from_email), ("abcd efgh ijkl mnop", "Money <me@gmail.com>"))
        self.post("mail_clear")
        s = ServerSettings.current()
        self.assertEqual((s.smtp_host, s.smtp_user, s.smtp_password), ("", "", ""))

    def test_what_isnt_right_is_said(self):
        self.client.force_login(self.admin)
        r = self.post("mail", **{"mail-smtp_host": "", "mail-smtp_security": "tls", "mail-smtp_user": "me@gmail.com", "mail-new_password": ""})
        self.assertContains(r, "Fill in the server")
        r = self.post("mail", **{"mail-smtp_host": "smtp.gmail.com", "mail-smtp_security": "tls", "mail-smtp_user": "me@gmail.com",
                                 "mail-new_password": "", "mail-smtp_port": "70000", "mail-from_email": "not an address"})
        self.assertContains(r, "Type the password for this username.")
        self.assertContains(r, "A port is a number from 1 to 65535.")
        self.assertContains(r, "An email address")

    def test_saving_never_undoes_the_workers_tick(self):
        self.client.force_login(self.admin)
        ticking()
        seen = ServerSettings.current().worker_seen_at
        self.post("jobs", **{"jobs-use_celery": "0", "jobs-card_alert_hour": "9", "jobs-remind_hour": "7", "jobs-summary_hour": "20"})
        self.assertEqual(ServerSettings.current().worker_seen_at, seen)
        self.assertEqual(ServerSettings.current().card_alert_hour, 9)

    def test_background_needs_celery_and_a_broker(self):
        self.client.force_login(self.admin)
        r = self.post("jobs", **{"jobs-use_celery": "1", "jobs-card_alert_hour": "8", "jobs-remind_hour": "7", "jobs-summary_hour": "20"})
        self.assertContains(r, "Set CELERY_BROKER_URL on the server first")
        self.assertFalse(ServerSettings.current().use_celery)
        with BROKER:
            r = self.post("jobs", **{"jobs-use_celery": "1", "jobs-card_alert_hour": "8", "jobs-remind_hour": "7", "jobs-summary_hour": "20"})
            self.assertTrue(ServerSettings.current().use_celery)
            self.assertContains(self.client.get(r.url), "the worker isn")       # not ticking yet
            ticking()
            page = self.client.get(self.url)
            self.assertContains(page, "Background worker")
            self.assertContains(page, "The worker checked in less than a minute ago")

    def test_the_test_email(self):
        self.client.force_login(self.admin)
        r = self.post("test")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["root@example.com"])
        self.assertContains(self.client.get(r.url), "Sent to root@example.com")
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=smtplib.SMTPAuthenticationError(535, b"no")):
            r = self.post("test")
        self.assertContains(self.client.get(r.url), "didn&#x27;t accept the username or password")


# ── What the admin sees: recent emails, the last look, check now ───────────

@NO_ENV
class SeeingItWorkTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser("root", "root@example.com", "pw")
        self.client.force_login(self.admin)
        self.url = reverse("server_settings")

    def test_each_email_is_listed_with_how_it_went(self):
        ok = mock.Mock(send_messages=lambda ms: len(ms))
        with mock.patch.object(mailer, "connection", return_value=ok):
            mailer.send_now([EmailMessage(subject="Card warnings — 17 Dec", body="b", to=["a@example.com"])])
        bad = mock.Mock(send_messages=mock.Mock(side_effect=smtplib.SMTPAuthenticationError(535, b"bad login")))
        with mock.patch.object(mailer, "connection", return_value=bad), self.assertRaises(smtplib.SMTPAuthenticationError):
            mailer.send_now([EmailMessage(subject="Reminder: call the bank", body="b", to=["a@example.com"])])
        rows = mailer.recent()
        self.assertEqual([(r["subject"], r["status"], r["via"]) for r in rows],
                         [("Reminder: call the bank", "failed", "app"), ("Card warnings — 17 Dec", "logged", "app")])
        self.assertIn("SMTPAuthenticationError", rows[0]["error"])
        page = self.client.get(self.url)
        self.assertContains(page, "Recent emails")
        self.assertContains(page, "Reminder: call the bank")
        self.assertContains(page, "not sent")

    def test_the_list_keeps_the_last_thirty(self):
        for i in range(35):
            mailer.note([EmailMessage(subject=f"n{i}", body="", to=["a@example.com"])], "sent", "worker")
        rows = mailer.recent()
        self.assertEqual((len(rows), rows[0]["subject"], rows[-1]["subject"]), (30, "n34", "n5"))

    @BROKER
    def test_the_last_look_and_check_now(self):
        save(use_celery=True, quiet_hours=False, card_alert_hour=0)   # runs at the real clock: any hour of the day or night
        with mock.patch("apps.cards.usdfix.run_all", return_value=2), mock.patch("apps.cards.email.run_daily", return_value={"sent": 1, "summaries": 0}), \
                mock.patch("apps.overview.reminders.run_due", return_value=0), mock.patch("apps.business.core.summary.run_due", side_effect=RuntimeError), \
                mock.patch("apps.productivity.emails.run", return_value={"briefs": 0, "reminders": 0}), mock.patch.object(jobs, "keep_records", return_value=3), \
                mock.patch("apps.notifications.services.scan_all", return_value=0):     # nothing new (not this machine's disk)
            jobs.tick()
        run = jobs.last_run()
        self.assertEqual(dict(run.busy), {"records": 3, "dollar reminders": 2, "card warnings": 1, "farm summaries": "failed"})
        page = self.client.get(self.url)
        self.assertContains(page, "dollar reminders: <strong>2</strong>", html=False)
        self.assertContains(page, "failed (see the server log)")
        with mock.patch("apps.core.tasks.tick.apply_async") as queued:
            r = self.client.post(self.url, {"action": "check_now"})
        queued.assert_called_once()
        self.assertContains(self.client.get(r.url), "Asked the worker to look now")

    def test_check_now_needs_a_running_worker(self):
        r = self.client.post(self.url, {"action": "check_now"})
        self.assertContains(self.client.get(r.url), "The worker isn")

    @override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
    def test_save_and_send_a_test_in_one_go(self):
        r = self.client.post(self.url, {"action": "mail", "then": "test", "mail-smtp_host": "smtp.gmail.com", "mail-smtp_security": "tls",
                                        "mail-smtp_user": "me@gmail.com", "mail-new_password": "pw pw", "mail-from_email": ""})
        self.assertEqual(ServerSettings.current().smtp_host, "smtp.gmail.com")
        self.assertEqual([m.subject for m in mail.outbox], ["FinTrack: test email"])
        self.assertContains(self.client.get(r.url), "Sent to root@example.com")

    def test_the_setup_steps_can_be_copied(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'data-cmd="CELERY_BROKER_URL=redis://127.0.0.1:6379/0"')
        self.assertContains(page, "https://myaccount.google.com/apppasswords")


class KeepRecordsTests(TestCase):
    def test_repeating_purchases_and_auto_saves_are_entered_for_everyone(self):
        from apps.cards.models import Card, CardRepeat
        from apps.goals.models import AutoSave, SavingsGoal

        user = User.objects.create_user("rahim", "r@example.com", "pw")
        quiet = User.objects.create_user("karim", "k@example.com", "pw")         # nothing repeating: not looked at
        Card.objects.create(user=quiet, name="EBL", limit=D("1000"), statement_day=5, due_day=25)
        card = Card.objects.create(user=user, name="City Amex", limit=D("100000"), statement_day=5, due_day=25)
        CardRepeat.objects.create(card=card, name="Netflix", amount=D("1200"), day=8)
        goal = SavingsGoal.objects.create(user=user, name="Laptop", target_amount=D("100000"))
        AutoSave.objects.create(goal=goal, amount=D("5000"), next_run_date=timezone.localdate())
        made = mock.Mock(note="Netflix", amount=D("1200"), repeat=None)
        with mock.patch("apps.cards.repeats.make_due", return_value=mock.Mock(made=[made])) as make, \
                mock.patch("apps.goals.services.run_due_autosaves", return_value=(2, [])) as autosave:
            self.assertEqual(jobs.keep_records(timezone.localdate()), 3)
        self.assertEqual([c.args[0] for c in make.call_args_list], [user])
        self.assertEqual([c.args[0] for c in autosave.call_args_list], [user])


    def test_a_salary_entered_by_itself_asks_about_the_cards(self):
        """The regular salary's notification leads to "how much of it is for your cards?" — only for someone with a card."""
        from apps.cards.models import Card
        from apps.income.models import IncomeSource, RecurringIncome

        today = timezone.localdate()
        for name in ("rahim", "karim"):
            user = User.objects.create_user(name, f"{name}@example.com", "pw")
            RecurringIncome.objects.create(source=IncomeSource.objects.create(user=user, name="Salary"), amount=D("80000"), frequency="MONTHLY",
                                           next_run_date=today)
        Card.objects.create(user=User.objects.get(username="rahim"), name="City Amex", limit=D("100000"), statement_day=5, due_day=25)
        with mock.patch("apps.notifications.services.entered") as told:
            self.assertEqual(jobs.keep_records(today), 2)
        said = {c.args[0].username: c.args[1:] for c in told.call_args_list}
        self.assertEqual(said["rahim"], ("Income entered: Salary, ৳80,000", "Tap to say how much of it is for your cards this month.", reverse("card_plan") + "#income"))
        self.assertEqual(said["karim"], ("Income entered: Salary, ৳80,000", "Entered for you on its day.", reverse("recurring_income_list")))


class AttachmentTimeoutTests(TestCase):
    """A backup (a file attached) waits longer for the mail server's "got it" than a plain message: Gmail checks the
    file first, and a 15-second wait gave up while the mail was still arriving ("not sent", yet it came)."""

    def test_a_file_waits_longer(self):
        from django.core.mail import EmailMessage

        from apps.core import mailer

        plain = EmailMessage("Hi", "Text", None, ["a@example.com"])
        backup = EmailMessage("Backup", "Text", None, ["a@example.com"])
        backup.attach("b.zip", b"PK", "application/zip")
        self.assertEqual(mailer.timeout_for([plain]), 15)
        self.assertEqual(mailer.timeout_for([plain, backup]), 120)
        cfg = mailer.Smtp("env", "smtp.example.com", 587, "u", "p", True, False, "x@example.com")
        self.assertEqual(mailer.connection(cfg, timeout=120).timeout, 120)
        self.assertEqual(mailer.connection(cfg).timeout, 15)
