"""Credit card warnings by email.

The first page someone opens each day (CardAlertMiddleware) checks their cards
(alerts.build). If there's a warning they haven't been emailed yet — a bill
coming near, a bill missed, a card over its limit, a merchant who still has
money a bill needs… — one email goes out with all of today's warnings, the new
ones marked. A day with nothing new sends nothing, and nothing is ever sent
twice. The email is sent after the page has gone to the browser, so opening
the app is never slowed down by it.

Early each month a short summary of the month just ended goes out too (send_summary), once — with this
month's pay plan in a few lines (alerts.plan_digest) when one is saved.

People can turn it off (or send one now, to see it) on the Credit cards page.
`manage.py send_card_alerts` does the same for everyone, for a scheduled task.
"""
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from apps.accounts.models import UserProfile
from apps.core.templatetags.ui import money
from apps.core.flow import once_an_hour

from . import alerts as al
from . import services as sv

log = logging.getLogger(__name__)
KEEP_DAYS = 120          # a sent key is remembered this long (a bill's steps are all within ~50 days)


def _profile(user):
    profile, _created = UserProfile.objects.get_or_create(user=user)
    return profile


def subject(today, todo):
    crit = [a for a in todo if a.level == "critical"]
    first = (crit or todo)[0]
    more = len(todo) - 1
    head = first.title + (ngettext(" (+%(n)s more)", " (+%(n)s more)", more) % {"n": more} if more else "")
    return _("Credit cards — %(date)s: %(head)s") % {"date": date_format(today, "j M"), "head": head}


def send(user, today=None, request=None, force=False):
    """Email this person today's card warnings if any is new. Returns "sent", "nothing" or "failed".
    `force` (the "Send one now" button) sends today's warnings even when none is new — or says all is well."""
    from apps.business.core.summary import site_url

    today = today or timezone.localdate()
    profile = _profile(user)
    if not user.email:
        return "failed"
    sent = dict(profile.card_alerts_sent or {})
    lang = profile.language or "en"
    with translation.override(lang):
        states = sv.states(user, today)
        if not states and not force:
            UserProfile.objects.filter(pk=profile.pk).update(card_alerts_checked_on=today)
            return "nothing"
        merchants = sv.merchant_rows(user, today)
        todo = [a for a in al.build(user, today, states, merchants) if a.email]
        for a in todo:
            a.new = a.key not in sent
        if not any(a.new for a in todo) and not force:
            UserProfile.objects.filter(pk=profile.pk).update(card_alerts_checked_on=today)
            return "nothing"
        todo.sort(key=lambda a: (not a.new, al.LEVELS[a.level], a.when or today))
        ready = al.ready(user, today, states, merchants)
        to_pay = sorted((s for s in states if s.to_pay), key=lambda s: s.to_pay.due)
        ctx = {
            "user": user, "today": today, "alerts": todo, "base": site_url(request), "ready": ready,
            "new_count": sum(1 for a in todo if a.new),
            "owed": sum((max(s.owed, sv.ZERO) for s in states), sv.ZERO),
            "to_pay": to_pay, "billed": sum((s.to_pay.left for s in to_pay), sv.ZERO),
            "free": sum((max(s.available, sv.ZERO) for s in states if s.card.is_active and s.available is not None), sv.ZERO),
            "has_limit": any(s.card.limit is not None for s in states if s.card.is_active),
            "merchants_owed": sum((m.owed for m in merchants if m.owed > 0), sv.ZERO),
            "page": reverse("card_dashboard"),
            "states": states,
        }
        subj = subject(today, todo) if todo else _("Credit cards — %(date)s: all is well") % {"date": date_format(today, "j M")}
        msg = EmailMultiAlternatives(subj, render_to_string("cards/email/alerts.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("cards/email/alerts.html", ctx), "text/html")
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never break a page
        log.exception("card warnings to user %s", user.pk)
        return "failed"
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    sent = {k: v for k, v in sent.items() if v >= cutoff}
    sent.update({a.key: today.isoformat() for a in todo})
    UserProfile.objects.filter(pk=profile.pk).update(card_alerts_sent=sent, card_alerts_checked_on=today)
    return "sent"


def summary_due(profile, today):
    """Whether the month-just-ended summary may still go to this person: its switch on, early in the month, not sent."""
    from . import summary as sm
    from . import watch as wt

    if not getattr(profile, "card_summary_email", False) or today.day > sm.EMAIL_BY_DAY:
        return False
    return f"summary:{wt.prev_month(today):%Y-%m}" not in (profile.card_alerts_sent or {})


def send_summary(user, today=None, request=None, force=False, month=None):
    """Early in a month (to day summary.EMAIL_BY_DAY): one short email about the month just ended — each card by
    category, the caps, who still owes. Once per month (key "summary:YYYY-MM"), only with its switch on
    (UserProfile.card_summary_email). `force` ("Email it to me"): now, for `month` (default the month just ended).
    Returns "sent", "nothing" or "failed"."""
    from apps.business.core.summary import site_url

    from . import summary as sm
    from . import watch as wt

    today = today or timezone.localdate()
    if not user.email:
        return "failed" if force else "nothing"
    profile = _profile(user)
    if not force and not summary_due(profile, today):
        return "nothing"
    month = (month or wt.prev_month(today)).replace(day=1)
    key = f"summary:{month:%Y-%m}"
    lang = profile.language or "en"
    with translation.override(lang):
        s = sm.month_summary(user, month, today)
        if s.empty and not force:             # nothing on the cards that month: nothing to send — and no asking again
            _mark_sent(profile, key, today)
            return "nothing"
        base = site_url(request)
        try:
            plan = al.plan_digest(user, today)        # this month's pay plan, in a few lines
        except Exception:  # noqa: BLE001 — the month's summary goes out without it
            log.exception("pay plan for the card summary of user %s", user.pk)
            plan = None
        try:
            from . import month_review

            back_on = month_review.review(user, month, today, plan=lambda: _plan(user, today))       # what the plan said, what was done
        except Exception:  # noqa: BLE001
            log.exception("the month's review for the card summary of user %s", user.pk)
            back_on = None
        ctx = {"back_on": back_on if back_on and back_on.said else None, "closer": back_on.closer if back_on else None, "user": user, "s": s, "base": base, "page": reverse("card_summary") + f"?month={month:%Y-%m}", "today": today,
               "plan": plan, "plan_page": reverse("card_plan")}
        subj = (_("Your cards in %(m)s so far: %(a)s spent") if s.so_far else _("Your cards in %(m)s: %(a)s spent")) % {
            "m": date_format(month, "F"), "a": money(s.total)}
        msg = EmailMultiAlternatives(subj, render_to_string("cards/email/summary.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("cards/email/summary.html", ctx), "text/html")
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never break a page
        log.exception("card month summary to user %s", user.pk)
        return "failed"
    if not force or month == wt.prev_month(today):
        _mark_sent(profile, key, today)
    return "sent"


def _plan(user, today):
    from . import plan as pl

    return pl.simulate_kept(pl.prepare(user, today), *pl.saved(_profile(user), today))


def _mark_sent(profile, key, today):
    sent = dict(UserProfile.objects.get(pk=profile.pk).card_alerts_sent or {})       # send() may have just saved its keys
    sent[key] = today.isoformat()
    UserProfile.objects.filter(pk=profile.pk).update(card_alerts_sent=sent)


def run_daily(today=None):
    """For everyone whose cards weren't checked today: repeating purchases due are entered, then today's warnings
    (switch on), then early in a month the summary of the month just ended. `send_card_alerts` and the background
    worker (core/jobs.py) both use it. Returns counts."""
    from .repeats import make_due

    today = today or timezone.localdate()
    counts = {"sent": 0, "nothing": 0, "failed": 0, "summaries": 0}
    for user in pending(today):
        make_due(user, today)       # repeating purchases due: entered first
        _remember_plan(user, today)
        if user.profile.card_alerts:
            counts[send(user, today)] += 1
        counts["summaries"] += send_summary(user, today) == "sent"
    counts["merchants"] = run_merchants(today)
    return counts


def _remember_plan(user, today):
    """What the pay plan says for the month that has begun, kept to look back on (month_review.py)."""
    from . import month_review

    try:
        month_review.remember(user, today)
    except Exception:  # noqa: BLE001 — the day's warnings go out without it
        log.exception("this month's pay plan of user %s", user.pk)


def run_merchants(today=None):
    """Reminders to merchants who still hold someone's money (merchant_mail), whatever that person's own email
    switches say — each one goes once, so running it again the same day sends nothing new."""
    from . import merchant_mail

    today = today or timezone.localdate()
    from django.db.models import Q

    wants = Q(card_merchants__mail_on=True) | Q(card_merchants__statement_day__gt=0)     # reminders, or a statement day of their own
    # One filter(): every condition on the same merchant (an exclude() would drop a person with any merchant lacking an email).
    users = get_user_model().objects.filter(wants, is_active=True, card_merchants__is_active=True,
                                            card_merchants__email__gt="").distinct()
    n = 0
    for user in users:
        try:
            n += merchant_mail.run(user, today)
        except Exception:  # noqa: BLE001 — one person's trouble leaves the others
            log.exception("merchant reminders for user %s", user.pk)
    return n + run_texts(today)


def run_texts(today):
    """The same reminders by SMS and WhatsApp (merchant_text), when the admin has turned one on."""
    from apps.core import texting

    from . import merchant_text

    ways, n = texting.ways(), 0
    if ways:
        for user in get_user_model().objects.filter(is_active=True, card_merchants__is_active=True, card_merchants__text_via__in=ways).distinct():
            try:
                n += merchant_text.run(user, today)
            except Exception:  # noqa: BLE001 — one person's trouble leaves the others
                log.exception("merchant messages for user %s", user.pk)
    return n


def pending(today=None):
    """People whose cards haven't been checked today."""
    from django.db.models import Q

    today = today or timezone.localdate()
    not_today = Q(profile__card_alerts_checked_on__isnull=True) | Q(profile__card_alerts_checked_on__lt=today)
    return (get_user_model().objects.filter(is_active=True, cards__isnull=False).exclude(email="")
            .filter(Q(profile__card_alerts=True) & not_today | Q(profile__card_summary_email=True))
            .distinct())


def wanted(request):
    """Whether this page visit should check (and maybe email) this person's card warnings — cheap, no card maths."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.email or request.method != "GET":
        return False
    from apps.core import jobs

    if jobs.background():           # the worker sends them at the hour the admin chose
        return False
    profile = getattr(user, "profile", None)
    today = timezone.localdate()
    if profile is None:
        return False
    warn = profile.card_alerts and not (profile.card_alerts_checked_on and profile.card_alerts_checked_on >= today)
    if not warn and not summary_due(profile, today):
        return False
    return once_an_hour(f"card-alerts:{user.pk}:{today}")


class CardAlertMiddleware:
    """On the first page of the day: card warnings by email, sent once the page is on its way."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if response.status_code == 200 and "text/html" in response.get("Content-Type", "") \
                and not request.headers.get("X-FT-More") and not request.headers.get("HX-Request"):
            try:
                if wanted(request):
                    user, base = request.user, request.build_absolute_uri("/")
                    response._resource_closers.append(lambda: _after(user, base))
            except Exception:  # noqa: BLE001
                log.exception("card warnings check")
        return response


class _Base:
    """Enough of a request for site_url() once the real one is done."""

    def __init__(self, base):
        self.base = base

    def build_absolute_uri(self, path="/"):
        return self.base.rstrip("/") + path


def _after(user, base):
    try:
        from .repeats import make_due

        make_due(user, timezone.localdate())       # repeating purchases due today: entered before the warnings are worked out
        profile = _profile(user)
        if profile.card_alerts:
            send(user, request=_Base(base))
        send_summary(user, request=_Base(base))
        from . import merchant_mail

        merchant_mail.run(user)                     # merchants holding your money: their reminders, if today is a day
        from . import merchant_text

        merchant_text.run(user)
    except Exception:  # noqa: BLE001 — never break the page
        log.exception("card warnings to user %s", user.pk)
