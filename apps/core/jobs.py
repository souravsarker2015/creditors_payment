"""Background jobs: who sends the timed emails — the pages, or Celery beat and a worker.

Off (the start, and every server without Celery): as always, emails go out when someone opens a page —
the card warnings on the first page of the day, a dollar-move reminder on any page, the morning money reminder
on Home, the farm's evening summary on the farm pages. Scheduled commands (send_card_alerts…) still work too.

On (an admin's switch, Account → Email & background jobs; needs Celery installed and CELERY_BROKER_URL set):
Celery beat starts `tick` every minute, the worker runs it — every timed email goes out from there, at the hours
the admin chose, whether anyone opens the app or not — and the page triggers stand aside. Every other email
(password links, security notices, "Send one now") is handed to the worker too (core/mailer.py).

The safety net: each tick leaves the time on ServerSettings.worker_seen_at. If the worker hasn't been seen for
a few minutes (the admin's choice, 5 to begin with), the app acts as if the switch were off — the pages send
again — and admins see a warning on every page until it's back. No email waits on a stopped worker.

Quiet hours (the admin's choice, 23:00–07:00 to begin with): the worker holds timed emails until they end —
then they go. Through anyway, if the admin leaves them ticked: the last hour's dollar reminders, and task
reminders at the time they were set for. Password links and security notices are never held. Records are
still entered (no email in that).

Also from the tick: notifications on phones with the app closed (notifications/push.py), the weekly backup email (core/backup_mail.py) and the outside health check — a visit to an
address the admin pasted (healthchecks.io and the like), which emails them if the visits stop: the one failure
the app can't report itself, because the server is the thing that's down.

The beat keeps ticking while the switch is off (that's how the admin page knows the worker is there before
turning it on); a tick then only leaves the time.
"""
import importlib.util
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

log = logging.getLogger(__name__)

CARDS_EVERY = 5                       # minutes between looks at the day's card warnings (after their hour)
LAST_KEY = "jobs:last"                # what the last tick did, for the admin page
PING_KEY = "jobs:ping"                # how the last health-check visit went
PING_TIMEOUT = 10                     # seconds


def installed():
    """Celery is installed on this server."""
    return importlib.util.find_spec("celery") is not None


def configured():
    """Celery is installed and has a broker to talk to (CELERY_BROKER_URL, e.g. Redis)."""
    return installed() and bool(getattr(settings, "CELERY_BROKER_URL", ""))


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def stale(s):
    """How long without a tick before the worker counts as stopped (the admin's choice)."""
    return timedelta(minutes=s.stale_minutes or 5)


def alive(s=None, now=None):
    s = s if s is not None else _settings()
    return bool(s.worker_seen_at) and (now or timezone.now()) - s.worker_seen_at < stale(s)


def background():
    """Whether the worker does the sending right now: the switch on, Celery set up, and the worker ticking.
    Cheap where Celery isn't set up (no database query)."""
    if not configured():
        return False
    s = _settings()
    return s.use_celery and alive(s)


@dataclass
class Status:
    installed: bool
    configured: bool
    on: bool
    seen_at: object
    alive: bool

    @property
    def seen_minutes(self):
        """Whole minutes since the worker's last tick (None: never)."""
        return None if self.seen_at is None else int((timezone.now() - self.seen_at).total_seconds() // 60)

    @property
    def background(self):
        return self.configured and self.on and self.alive

    @property
    def stopped(self):
        """Switched on but not working: the pages are sending meanwhile."""
        return self.on and not self.background


def status(s=None):
    s = s if s is not None else _settings()
    return Status(installed(), configured(), s.use_celery, s.worker_seen_at, alive(s))


def warning(s=None):
    """For admins, on every page: the switch is on but the worker isn't doing the work. None when all is well."""
    if not installed():
        return None
    s = s if s is not None else _settings()
    if not s.use_celery:
        return None
    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    if not configured():
        return _("Background jobs are on, but CELERY_BROKER_URL isn't set on the server. Emails are going out when pages open until it is.")
    if alive(s):
        return None
    if s.worker_seen_at:
        return _("The background worker hasn't checked in since %(when)s. Emails are going out when pages open until it's back.") % {
            "when": date_format(timezone.localtime(s.worker_seen_at), "j M, H:i")}
    return _("Background jobs are on, but the worker hasn't started yet. Emails are going out when pages open until it does.")


def _shared_cache():
    """The cache is one for the pages and the worker (Redis, files), not each process's own memory."""
    return "locmem" not in settings.CACHES.get("default", {}).get("BACKEND", "").lower()


def tick(now=None):
    """Beat → worker, every minute: leave the time, then (switch on) send whatever is due. Each job on its own,
    so one failing doesn't stop the others. Then the health check's visit. Returns {job: result} for the log."""
    from apps.accounts.models import ServerSettings

    from . import mailer

    now = timezone.localtime(now)
    s = ServerSettings.load()
    ServerSettings.objects.filter(pk=s.pk).update(worker_seen_at=timezone.now())
    done = {}
    if s.use_celery and configured():
        quiet = s.is_quiet(now)
        with mailer.direct():
            for name, run in _due_jobs(s, now, quiet):
                try:
                    done[name] = run()
                except Exception:  # noqa: BLE001 — the next job, and the next tick, still run
                    log.exception("background job %s", name)
                    done[name] = "failed"
        cache.set(LAST_KEY, {"at": timezone.now().isoformat(), "quiet": quiet,
                             "done": {k: _count(v) for k, v in done.items()}}, 60 * 60 * 24)
    failed = sorted(k for k, v in done.items() if v == "failed")
    if s.ping_url and failed and fail_url(s.ping_url):
        ping(fail_url(s.ping_url), body="FinTrack: these jobs failed — " + ", ".join(failed))
    elif s.ping_url and (now.hour * 60 + now.minute) % max(s.ping_every or 1, 1) == 0:
        ping(s.ping_url)
    return done


# ── The outside health check ────────────────────────────────────────────────

def fail_url(url):
    """healthchecks.io (hc-ping.com, or a self-hosted one at /ping/…) takes "<address>/fail": the check turns red and
    emails you at once, with what failed. Other services: None (they only hear about a stopped worker)."""
    from urllib.parse import urlsplit

    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    if not (host == "hc-ping.com" or host.endswith(".hc-ping.com") or parts.path.startswith("/ping/")):
        return None
    if parts.query:
        return None
    path = parts.path.rstrip("/")
    if path.endswith(("/fail", "/start", "/log")):
        return None
    return f"{parts.scheme}://{parts.netloc}{path}/fail"


def ping(url, body=None):
    """Visit the health check's address (with `body`, a POST: what failed). Returns (ok, error text); remembers it
    for the admin page. Never raises."""
    import urllib.error
    import urllib.request

    ok, error = False, ""
    try:
        data = body.encode("utf-8")[:10000] if body else None
        req = urllib.request.Request(url, data=data, headers={"User-Agent": "FinTrack-health-check"})
        with urllib.request.urlopen(req, timeout=PING_TIMEOUT) as resp:   # noqa: S310 — an admin's http(s) address
            ok = 200 <= resp.status < 400
            error = "" if ok else f"HTTP {resp.status}"
    except urllib.error.HTTPError as exc:
        error = f"HTTP {exc.code}"
    except Exception as exc:  # noqa: BLE001 — no answer, a bad name…
        error = (getattr(exc, "reason", None) and str(exc.reason)) or exc.__class__.__name__
    try:
        cache.set(PING_KEY, {"at": timezone.now().isoformat(), "ok": ok, "error": str(error)[:200],
                             "failed": body or ""}, 60 * 60 * 24 * 7)
    except Exception:  # noqa: BLE001
        log.exception("noting the health check")
    if not ok:
        log.warning("health check ping to %s failed: %s", url, error)
    return ok, error


@dataclass
class LastPing:
    at: object
    ok: bool
    error: str
    failed: str = ""           # the jobs reported as failed with it ("" for a plain visit)


def last_ping():
    from django.utils.dateparse import parse_datetime

    data = cache.get(PING_KEY)
    return LastPing(parse_datetime(data["at"]), data["ok"], data["error"], data.get("failed", "")) if data else None


def _count(result):
    """A job's result as one number of things done (emails sent, records entered), or "failed"."""
    if result == "failed":
        return result
    if isinstance(result, dict):
        return sum(v for k, v in result.items() if k in ("sent", "summaries", "briefs", "reminders", "entered") and isinstance(v, int))
    return int(result or 0)


@dataclass
class LastRun:
    at: object
    done: dict
    quiet: bool = False

    @property
    def busy(self):
        """[(job, how many)] of the jobs that did something."""
        return [(k, v) for k, v in self.done.items() if v]

    @property
    def failed(self):
        return [k for k, v in self.done.items() if v == "failed"]


def last_run():
    """What the worker's last tick did (None: nothing known — the cache is the worker's own, or it never ran)."""
    from django.utils.dateparse import parse_datetime

    data = cache.get(LAST_KEY)
    return LastRun(parse_datetime(data["at"]), data["done"], data.get("quiet", False)) if data else None


def check_now():
    """Ask the worker to tick right away. True when it was handed over."""
    try:
        from .tasks import tick as tick_task

        tick_task.apply_async(retry=False)
    except Exception:  # noqa: BLE001
        log.exception("asking the worker to check now")
        return False
    return True


def pages_do_it():
    """Whether opening a page should enter what fell due (regular income and spending, card repeats, auto-saves):
    yes, unless the worker is doing it (background jobs on and the worker ticking). The user's own actions — saving
    a schedule that starts today — always enter it at once."""
    return not background()


def keep_records(today):
    """Once an hour from the worker: what fell due is entered for everyone — regular income and spending, repeating
    card purchases, auto-debits, goal auto-saves — so the totals, plans and emails are right even when nobody opens the app. Each
    person gets one notification per kind of thing entered. Pages do it too when the worker isn't running (same
    claim on each date: never twice). Returns how many records were entered."""
    from django.contrib.auth import get_user_model
    from django.urls import reverse
    from django.utils import translation

    from apps.cards.care import record_auto_pay
    from apps.cards.repeats import make_due
    from apps.expense.models import Expense, RecurringExpense, generate_due_recurring_expense
    from apps.goals.services import run_due_autosaves
    from apps.income.models import IncomeTransaction, RecurringIncome, generate_due_recurring_income
    from apps.notifications import services as notify

    from .templatetags.ui import money

    started = timezone.now()
    users = get_user_model().objects.filter(is_active=True)
    entered = 0

    def for_cards(user):
        """(words, address) when the money that came in should be asked about for the cards (cards/salary.py)."""
        from apps.accounts.models import UserProfile
        from apps.cards import salary

        data = UserProfile.objects.filter(user=user).values_list("card_plan", flat=True).first() or {}
        return (_("Tap to say how much of it is for your cards this month."), reverse("card_plan") + "#income") if salary.words(user, today, data) else None

    def told(user, rows, one, many, url, ask=None):
        """One notification for what was entered: the thing itself when it's one, else how many and how much."""
        rows = list(rows)
        if not rows:
            return
        with translation.override(notify._language(user)):
            total = money(sum(r[1] for r in rows))
            if len(rows) == 1:
                more = ask(user) if ask else None
                notify.entered(user, one % {"name": rows[0][0], "amount": total}, more[0] if more else _("Entered for you on its day."), more[1] if more else url)
            else:
                notify.entered(user, many % {"n": len(rows), "amount": total}, ", ".join(sorted({str(r[0]) for r in rows}))[:400], url)

    due_income = RecurringIncome.objects.filter(is_active=True, next_run_date__lte=today).values_list("source__user", flat=True)
    for user in users.filter(pk__in=due_income):
        n = generate_due_recurring_income(user)
        entered += n
        if n:
            told(user, IncomeTransaction.objects.filter(source__user=user, recurring_source__isnull=False, created_at__gte=started)
                 .values_list("source__name", "amount"),
                 _("Income entered: %(name)s, %(amount)s"), _("%(n)s regular income entries entered: %(amount)s in all"),
                 reverse("recurring_income_list"), for_cards)
    due_spend = RecurringExpense.objects.filter(is_active=True, next_run_date__lte=today).values_list("user", flat=True)
    for user in users.filter(pk__in=due_spend):
        n = generate_due_recurring_expense(user)
        entered += n
        if n:
            told(user, Expense.objects.filter(user=user, recurring_source__isnull=False, created_at__gte=started)
                 .values_list("category__name", "amount"),
                 _("Spending entered: %(name)s, %(amount)s"), _("%(n)s regular spending entries entered: %(amount)s in all"),
                 reverse("recurring_expense_list"))
    for user in users.filter(cards__repeats__is_active=True).distinct():
        done = make_due(user, today)
        entered += len(done.made)
        told(user, [(e.note or (e.repeat.label if e.repeat else ""), e.amount) for e in done.made],
             _("Card purchase entered: %(name)s, %(amount)s"), _("%(n)s repeating card purchases entered: %(amount)s in all"),
             reverse("card_repeats"))
    from apps.cards.models import Card

    for user in users.filter(pk__in=Card.objects.filter(is_active=True, auto_pay_write=True, auto_pay_wallet__isnull=False).values("user")):
        with translation.override(notify._language(user)):
            for e in record_auto_pay(user, today):
                entered += 1
                notify.entered(user, _("Auto-debit entered: %(amount)s to %(card)s") % {"amount": money(e.amount), "card": e.card},
                               _("From %(wallet)s, on the pay-by day. Check it against the bank's SMS — if the bank didn't take it, delete it and pay the bill yourself.") % {
                                   "wallet": e.wallet}, reverse("card_entry_detail", args=[e.pk]), key=f"autopay:{e.pk}")
    for user in users.filter(savings_goals__autosave__is_active=True).distinct():
        n, reached = run_due_autosaves(user, today)
        entered += n
        with translation.override(notify._language(user)):
            if n:
                notify.entered(user, ngettext("%(n)s auto-save deposit was added to your goals.",
                                              "%(n)s auto-save deposits were added to your goals.", n) % {"n": n},
                               _("Saved for you on its day."), reverse("goal_list"))
            for name in reached:
                notify.goal_reached(user, name, reverse("goal_list"))
    return entered


def upkeep(now):
    """Once a day from the worker: old things the app keeps are let go — notifications past the admin's days,
    the recycle bin past its 30 days, note copies past their months, ended sign-in sessions. (Without the worker,
    the pages that show them do it as before.) Returns how many were removed."""
    from django.contrib.auth import get_user_model
    from django.contrib.sessions.models import Session

    from apps.notifications.services import prune
    from apps.productivity.note_history import sweep
    from apps.trash.services import purge_old

    from . import ratelimit
    from .models import OfflineReceipt
    from .offline import KEEP_DAYS

    from apps.accounts import history

    gone = prune(now=now) + ratelimit.drop_ended() + history.prune(now)
    purge_old()
    from apps.productivity.models import Note

    for user in get_user_model().objects.filter(is_active=True, pk__in=Note.objects.values("owner")):
        gone += sweep(user)
    gone += Session.objects.filter(expire_date__lt=now).delete()[0]
    gone += OfflineReceipt.objects.filter(created_at__lt=now - timedelta(days=KEEP_DAYS)).delete()[0]
    return gone


def _due_jobs(s, now, quiet=False):
    """The jobs to run this tick. In quiet hours only what the admin lets through (and records: no email)."""
    from apps.business.core import summary as farm
    from apps.cards import email as card_email
    from apps.cards import ready as plans
    from apps.cards import usdfix
    from apps.overview import month_mail, reminders
    from apps.productivity import emails as work_emails

    from . import backup_mail

    today = now.date()
    if cache.add(f"jobs:records:{today}:{now.hour}", 1, 60 * 70):
        yield "records", lambda: keep_records(today)
    if s.notify_on and cache.add(f"jobs:notify:{today}:{now.hour}", 1, 60 * 70):
        from apps.notifications.services import scan_all

        yield "notifications", lambda: scan_all(today)
    if s.notify_on and s.push_on:
        from apps.notifications import push

        yield "phone notifications", lambda: push.run_due(now, quiet)
    if cache.add(f"jobs:upkeep:{today}", 1, 60 * 60 * 25):
        yield "upkeep", lambda: upkeep(now)
    # a new day (or a new version) is a new pay plan: ready before it's opened. Each hour, for what the jobs changed: one that's the same costs little
    if cache.add(f"jobs:plans:{today}:{now.hour}:{plans.code()}", 1, 60 * 70):
        yield "pay plans", plans.warm_all
    if s.trial_due(now) and cache.add(f"jobs:trial:{today}:{now.hour}", 1, 60 * 70):       # no email in it: quiet hours are the best time
        from . import backup_trial

        yield "backup trial", backup_trial.weekly
    # the regular backup: at night only if the admin lets it; a failure is tried again the next hour
    if s.often_due(now) and (not quiet or s.backup_often_quiet) and cache.add(f"jobs:often:{today}:{now.hour}", 1, 60 * 70):
        yield "regular backup", lambda: backup_mail.run_often(now)
    if not quiet:
        yield "dollar reminders", lambda: usdfix.run_all(now, skip_waiting=_shared_cache())
    elif s.quiet_urgent:
        yield "dollar reminders", lambda: usdfix.run_all(now, skip_waiting=_shared_cache(), quiet_until=s.quiet_end(now))
    if s.promise_most or s.promise_before:  # a merchant's give-back time (it minds the quiet hours itself)
        from apps.cards import promise

        yield "merchant promises", lambda: promise.run_all(now)
    if quiet:
        if s.quiet_tasks:
            yield "work emails", lambda: work_emails.run(now, briefs=False)
        return
    if now.hour >= s.card_alert_hour and cache.add(f"jobs:cards:{today}:{now.hour}:{now.minute // CARDS_EVERY}", 1, 60 * 10):
        yield "card warnings", lambda: card_email.run_daily(today)
    from apps.accounts import safety_mail, trusted

    yield "trusted people", lambda: trusted.run_due(now)
    yield "money reminders", lambda: reminders.run_due(now)
    yield "farm summaries", lambda: farm.run_due(now)
    yield "work emails", lambda: work_emails.run(now)
    if now.hour >= s.remind_hour and cache.add(f"jobs:progress:{today}:{now.hour}", 1, 60 * 70):
        yield "progress emails", lambda: work_emails.run_progress(now)
    if s.month_email_on and now.hour >= s.remind_hour and now.day <= month_mail.UNTIL and cache.add(f"jobs:month:{today}:{now.hour}", 1, 60 * 70):
        yield "month emails", lambda: month_mail.run_due(now)
    if s.safety_email_on and now.hour >= s.remind_hour and safety_mail.FROM <= now.day <= safety_mail.UNTIL and cache.add(f"jobs:safety:{today}:{now.hour}", 1, 60 * 70):
        yield "security summaries", lambda: safety_mail.run_due(now)
    if s.notify_on and s.digest_on and now.hour >= s.digest_hour and cache.add(f"jobs:digest:{today}:{now.hour}:{now.minute // 10}", 1, 60 * 15):
        from apps.notifications import digest

        yield "morning summary", lambda: digest.run_due(now)
    if s.backup_due(now) and cache.add(f"jobs:backup:{today}:{now.hour}", 1, 60 * 70):    # a failure: again in an hour
        yield "weekly backup", lambda: backup_mail.run_due(now)
