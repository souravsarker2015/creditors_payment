"""Productivity emails, for when the app isn't open:

- "Your day", once each work day when the work day starts: what's late and due,
  the day's plan, today's reminders, habits and flashcards waiting.
- Task reminders: a task whose "Remind me" time has come is emailed once — the
  browser only shows a reminder while the app is open.
- Your progress: every 3 days — from the background worker (run_progress), or
  when the Dashboard is opened if it isn't running (dashboard.py) — how the last days went, with charts made of tables (mail apps show no scripts
  or pictures drawn by the page).

Both are opt-in (Timer, focus & sounds → Emails). PythonAnywhere has no
always-on worker, so `manage.py send_work_emails` runs them from a scheduled
task; run it every hour (or more often, for reminders closer to their time).
Running it again sends nothing twice.
"""
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from django.core.mail import EmailMultiAlternatives
from django.db.models import F, Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from . import cards, services
from .models import Deck, JournalEntry, Status, Task, WorkSettings

log = logging.getLogger(__name__)

REMINDER_GRACE = timedelta(hours=3)   # a reminder older than this when the job runs is not sent any more


def _language(user):
    from apps.accounts.models import UserProfile

    return UserProfile.objects.filter(user=user).values_list("language", flat=True).first() or "en"


def _base(request=None):
    from apps.business.core.summary import site_url

    return site_url(request)


def _send(user, subject, txt, html, ctx):
    msg = EmailMultiAlternatives(subject, render_to_string(txt, ctx), None, [user.email])
    msg.attach_alternative(render_to_string(html, ctx), "text/html")
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never stop the others
        log.exception("work email to user %s", user.pk)
        return False
    return True


# ── Your day ────────────────────────────────────────────────────────────────
@dataclass
class Brief:
    user: object
    today: object
    late: list = field(default_factory=list)
    today_tasks: list = field(default_factory=list)
    plan: list = field(default_factory=list)          # tasks with a time on today's timeline
    reminders: list = field(default_factory=list)
    habits: list = field(default_factory=list)
    cards_due: int = 0
    note: str = ""                                    # "Plan for the day" from the journal
    interviews: list = field(default_factory=list)    # the job search: today's interview rounds
    job_steps: list = field(default_factory=list)     # … and the applications whose next step is due
    offer_deadlines: list = field(default_factory=list)   # … and offers to answer within the next days
    exams: list = field(default_factory=list)         # exams in the next days
    exam_due: list = field(default_factory=list)      # exam questions that came due again, by subject
    shares: list = field(default_factory=list)        # exams ahead with today's share of their questions (exam.plan)
    revise: int = 0                                   # highlights to read again today

    @property
    def worth_sending(self):
        return bool(self.late or self.today_tasks or self.plan or self.reminders or self.habits or self.cards_due or self.note
                    or self.interviews or self.job_steps or self.offer_deadlines or self.exams or self.exam_due or self.shares)

    def headline(self):
        parts = []
        if self.interviews:
            parts.append(ngettext("%(n)s interview", "%(n)s interviews", len(self.interviews)) % {"n": len(self.interviews)})
        if self.late:
            parts.append(ngettext("%(n)s late", "%(n)s late", len(self.late)) % {"n": len(self.late)})
        if self.today_tasks:
            parts.append(ngettext("%(n)s task today", "%(n)s tasks today", len(self.today_tasks)) % {"n": len(self.today_tasks)})
        if self.plan:
            parts.append(ngettext("%(n)s planned block", "%(n)s planned blocks", len(self.plan)) % {"n": len(self.plan)})
        if self.cards_due:
            parts.append(ngettext("%(n)s flashcard", "%(n)s flashcards", self.cards_due) % {"n": self.cards_due})
        due = sum(s.n for s in self.exam_due) + sum(p["today"] for p in self.shares)
        if due:
            parts.append(ngettext("%(n)s exam question", "%(n)s exam questions", due) % {"n": due})
        return " · ".join(parts) or _("A clear day")


def brief(user, today=None):
    today = today or timezone.localdate()
    open_tasks, _done = services.today_tasks(user, today)
    lo, hi = services.day_bounds(today)
    b = Brief(user=user, today=today)
    b.late = [t for t in open_tasks if t.due_date and t.due_date < today][:15]
    b.today_tasks = [t for t in open_tasks if not (t.due_date and t.due_date < today)][:20]
    b.plan = list(Task.objects.filter(owner=user, scheduled_at__gte=lo, scheduled_at__lt=hi).exclude(status=Status.DONE)
                  .select_related("project").order_by("scheduled_at")[:15])
    b.reminders = list(Task.objects.filter(owner=user, remind_at__gte=lo, remind_at__lt=hi).exclude(status=Status.DONE).order_by("remind_at")[:10])
    rows, _span = services.habit_rows(user, today, days=1)
    b.habits = [r["habit"] for r in rows if r["due_today"] and not r["done_today"]]
    if Deck.objects.filter(owner=user, is_archived=False).exists():
        b.cards_due = cards.due_count(user, today)
    b.note = (JournalEntry.objects.filter(owner=user, date=today).values_list("plan", flat=True).first() or "").strip()
    from . import exam, highlights
    from .models import ExamSubject, JobApplication, JobRound, JobStage

    b.interviews = list(JobRound.objects.filter(application__owner=user, at__gte=lo, at__lt=hi).select_related("application").order_by("at"))
    b.job_steps = list(JobApplication.objects.filter(owner=user, next_on__lte=today).exclude(stage__in=(JobStage.ACCEPTED, JobStage.CLOSED))
                       .order_by("next_on")[:10])
    b.offer_deadlines = list(JobApplication.objects.filter(owner=user, stage=JobStage.OFFER, offer_deadline__gte=today,
                                                           offer_deadline__lte=today + timedelta(days=3)).order_by("offer_deadline"))
    b.exams = list(ExamSubject.objects.filter(owner=user, exam_date__gte=today, exam_date__lte=today + timedelta(days=7)).order_by("exam_date"))
    plans = exam.plans(user, today)
    b.shares = [p for p in plans.values() if p["today"]][:6]
    shared = {p["subject"].pk for p in b.shares}
    b.exams = [x for x in b.exams if x.pk not in shared]
    b.exam_due = [x for x in exam.due_today(user, today) if x.pk not in plans][:6]
    b.revise = len(highlights.revision(user, today)["rows"])
    return b


def send_brief(user, today=None, request=None, force=False):
    """Email one person their day. Returns "sent", "nothing" or "failed"."""
    today = today or timezone.localdate()
    s = WorkSettings.for_user(user)
    if not user.email:
        return "failed"
    with translation.override(_language(user)):
        b = brief(user, today)
        if not (b.worth_sending or force):
            WorkSettings.objects.filter(pk=s.pk).update(daily_email_sent_on=today)
            return "nothing"
        base = _base(request)
        ctx = {"b": b, "user": user, "base": base, "today_url": reverse("work:today"), "review_url": reverse("work:card_review"),
               "settings_url": reverse("work:settings")}
        subject = _("Your day, %(date)s: %(headline)s") % {"date": date_format(today, "D j M"), "headline": b.headline()}
        sent = _send(user, subject, "work/email/brief.txt", "work/email/brief.html", ctx)
    if not sent:
        return "failed"
    WorkSettings.objects.filter(pk=s.pk).update(daily_email_sent_on=today)
    return "sent"


def briefs_due(now=None):
    """People whose "Your day" should go now: turned on, a work day, their day has started, not sent yet today."""
    now = timezone.localtime(now)
    today = now.date()
    out = []
    for s in (WorkSettings.objects.filter(daily_email=True, owner__is_active=True).exclude(owner__email="")
              .filter(Q(daily_email_sent_on__isnull=True) | Q(daily_email_sent_on__lt=today)).select_related("owner")):
        if s.is_work_day(today) and now.time() >= s.day_start:
            out.append(s.owner)
    return out


# ── Task reminders ──────────────────────────────────────────────────────────
def reminders_due(now=None):
    """{user: [tasks]} whose reminder time has come (in the last few hours) and that weren't emailed for it."""
    now = now or timezone.now()
    tasks = (Task.objects.filter(remind_at__lte=now, remind_at__gt=now - REMINDER_GRACE, owner__is_active=True,
                                 owner__work_settings__reminder_emails=True)
             .exclude(status=Status.DONE).exclude(owner__email="")
             .filter(Q(reminder_sent_at__isnull=True) | Q(reminder_sent_at__lt=F("remind_at")))
             .select_related("owner", "project").order_by("remind_at"))
    out = {}
    for t in tasks:
        out.setdefault(t.owner, []).append(t)
    return out


def send_reminders(user, tasks, request=None, now=None):
    now = now or timezone.now()
    with translation.override(_language(user)):
        base = _base(request)
        ctx = {"tasks": tasks, "user": user, "base": base, "settings_url": reverse("work:settings")}
        subject = (_("Reminder: %(title)s") % {"title": tasks[0].title} if len(tasks) == 1
                   else _("%(n)s reminders: %(title)s and more") % {"n": len(tasks), "title": tasks[0].title})
        sent = _send(user, subject[:200], "work/email/reminder.txt", "work/email/reminder.html", ctx)
    if sent:
        Task.objects.filter(pk__in=[t.pk for t in tasks]).update(reminder_sent_at=now)
    return sent


def run(now=None, briefs=True):
    """Everything due now. Returns counts for the command's report. `briefs` False (quiet hours): only the task
    reminders — "Your day" waits."""
    counts = {"briefs": 0, "quiet": 0, "reminders": 0, "failed": 0}
    for user in (briefs_due(now) if briefs else []):
        result = send_brief(user, timezone.localtime(now).date())
        counts["briefs" if result == "sent" else "quiet" if result == "nothing" else "failed"] += 1
    for user, tasks in reminders_due(now).items():
        if send_reminders(user, tasks, now=now):
            counts["reminders"] += len(tasks)
        else:
            counts["failed"] += 1
    return counts


# ── Your progress (every 3 days, from the Dashboard) ────────────────────────
def progress_due(s, now=None):
    now = now or timezone.now()
    return s.progress_email and (s.progress_email_sent_at is None or now - s.progress_email_sent_at >= dashboard_every())


def dashboard_every():
    from .dashboard import EMAIL_EVERY

    return EMAIL_EVERY


def send_progress(user, days=3, request=None, force=False, now=None):
    """Email one person how the last `days` days went (to yesterday: a whole day each). Returns "sent", "not due",
    "off" or "failed". Claimed first (one statement), so two tabs opening the Dashboard at once send it once."""
    from . import dashboard

    now = now or timezone.now()
    s = WorkSettings.for_user(user)
    if not user.email:
        return "failed"
    if not force:
        if not s.progress_email:
            return "off"
        due = Q(progress_email_sent_at__isnull=True) | Q(progress_email_sent_at__lte=now - dashboard.EMAIL_EVERY)
        if not WorkSettings.objects.filter(pk=s.pk, progress_email=True).filter(due).update(progress_email_sent_at=now):
            return "not due"
    before = s.progress_email_sent_at
    with translation.override(_language(user)):
        end = timezone.localdate(now) - timedelta(days=1) if days <= 7 else timezone.localdate(now)
        r = dashboard.report(user, days=days, end=end)
        peak = max([b["focus"] + b["other"] + b["read"] for b in r["bars"]] + [1])
        ctx = {"r": r, "user": user, "base": _base(request), "dashboard_url": reverse("work:dashboard"), "settings_url": reverse("work:settings"),
               "scale": 100 / peak if peak > 100 else 1}
        subject = _("Your last %(n)s days: %(headline)s") % {"n": days, "headline": r["highlights"][0][1]}
        sent = _send(user, subject, "work/email/progress.txt", "work/email/progress.html", ctx)
    if not sent:
        if not force:                 # it can go next time
            WorkSettings.objects.filter(pk=s.pk).update(progress_email_sent_at=before)
        return "failed"
    if force:
        WorkSettings.objects.filter(pk=s.pk).update(progress_email_sent_at=now)
    s.progress_email_sent_at = now
    return "sent"


def run_progress(now=None):
    """Everyone's progress email that's due (the background worker, once an hour): people who use Productivity and had
    something in those days — nobody is told about three empty days. Returns how many went."""
    from . import dashboard
    from .access import can_use

    now = now or timezone.now()
    due = Q(progress_email_sent_at__isnull=True) | Q(progress_email_sent_at__lte=now - dashboard.EMAIL_EVERY)
    sent = 0
    for s in WorkSettings.objects.filter(due, progress_email=True, owner__is_active=True).exclude(owner__email="").select_related("owner"):
        if not can_use(s.owner) or not _was_busy(s.owner, timezone.localdate(now)):
            continue
        sent += send_progress(s.owner, now=now) == "sent"
    return sent


def _was_busy(user, today):
    """Anything done in the last three whole days: a task finished, focus time, reading, cards."""
    from . import dashboard

    return bool(dashboard.collect(user, today - timedelta(days=3), today - timedelta(days=1))["active"])
