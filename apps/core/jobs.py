"""Background jobs: who sends the timed emails — the pages, or Celery beat and a worker.

Off (the start, and every server without Celery): as always, emails go out when someone opens a page —
the card warnings on the first page of the day, a dollar-move reminder on any page, the morning money reminder
on Home, the farm's evening summary on the farm pages. Scheduled commands (send_card_alerts…) still work too.

On (an admin's switch, Account → Email & background jobs; needs Celery installed and CELERY_BROKER_URL set):
Celery beat starts `tick` every minute, the worker runs it — every timed email goes out from there, at the hours
the admin chose, whether anyone opens the app or not — and the page triggers stand aside. Every other email
(password links, security notices, "Send one now") is handed to the worker too (core/mailer.py).

The safety net: each tick leaves the time on ServerSettings.worker_seen_at. If the worker hasn't been seen for
STALE, the app acts as if the switch were off — the pages send again — and admins see a warning on every page
until it's back. No email waits on a stopped worker.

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

log = logging.getLogger(__name__)

STALE = timedelta(minutes=5)          # no tick for this long: the worker counts as stopped
CARDS_EVERY = 5                       # minutes between looks at the day's card warnings (after their hour)
LAST_KEY = "jobs:last"                # what the last tick did, for the admin page


def installed():
    """Celery is installed on this server."""
    return importlib.util.find_spec("celery") is not None


def configured():
    """Celery is installed and has a broker to talk to (CELERY_BROKER_URL, e.g. Redis)."""
    return installed() and bool(getattr(settings, "CELERY_BROKER_URL", ""))


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def alive(s=None, now=None):
    s = s if s is not None else _settings()
    return bool(s.worker_seen_at) and (now or timezone.now()) - s.worker_seen_at < STALE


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
    so one failing doesn't stop the others. Returns {job: result} for the log."""
    from apps.accounts.models import ServerSettings

    from . import mailer

    now = timezone.localtime(now)
    s = ServerSettings.load()
    ServerSettings.objects.filter(pk=s.pk).update(worker_seen_at=timezone.now())
    if not s.use_celery or not configured():
        return {}
    done = {}
    with mailer.direct():
        for name, run in _due_jobs(s, now):
            try:
                done[name] = run()
            except Exception:  # noqa: BLE001 — the next job, and the next tick, still run
                log.exception("background job %s", name)
                done[name] = "failed"
    cache.set(LAST_KEY, {"at": timezone.now().isoformat(), "done": {k: _count(v) for k, v in done.items()}}, 60 * 60 * 24)
    return done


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
    return LastRun(parse_datetime(data["at"]), data["done"]) if data else None


def check_now():
    """Ask the worker to tick right away. True when it was handed over."""
    try:
        from .tasks import tick as tick_task

        tick_task.apply_async(retry=False)
    except Exception:  # noqa: BLE001
        log.exception("asking the worker to check now")
        return False
    return True


def keep_records(today):
    """Once an hour from the worker: repeating card purchases and goal auto-saves that fell due are entered for
    everyone, so the emails and plans are right even when nobody opens the app. Pages still do it too (same claim,
    never twice). Returns how many records were entered."""
    from django.contrib.auth import get_user_model

    from apps.cards.repeats import make_due
    from apps.goals.services import run_due_autosaves

    users = get_user_model().objects.filter(is_active=True)
    entered = 0
    for user in users.filter(cards__repeats__is_active=True).distinct():
        entered += len(make_due(user, today).made)
    for user in users.filter(savings_goals__autosave__is_active=True).distinct():
        entered += run_due_autosaves(user, today)[0]
    return entered


def _due_jobs(s, now):
    from apps.business.core import summary as farm
    from apps.cards import email as card_email
    from apps.cards import usdfix
    from apps.overview import reminders
    from apps.productivity import emails as work_emails

    today = now.date()
    if cache.add(f"jobs:records:{today}:{now.hour}", 1, 60 * 70):
        yield "records", lambda: keep_records(today)
    yield "dollar reminders", lambda: usdfix.run_all(now, skip_waiting=_shared_cache())
    if now.hour >= s.card_alert_hour and cache.add(f"jobs:cards:{today}:{now.hour}:{now.minute // CARDS_EVERY}", 1, 60 * 10):
        yield "card warnings", lambda: card_email.run_daily(today)
    yield "money reminders", lambda: reminders.run_due(now)
    yield "farm summaries", lambda: farm.run_due(now)
    yield "work emails", lambda: work_emails.run(now)
