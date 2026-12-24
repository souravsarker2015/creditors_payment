"""The morning email: what's waiting in the bell that needs this person, on a day they haven't opened FinTrack.

From the background worker only (core/jobs.py), at the admin's hour (ServerSettings.digest_hour; digest_on turns it
off for everyone). Each person can turn it off on their Notifications page (UserProfile.notify_email).

What goes in: unread heads-ups and needs-you notifications (Level.WARN, Level.CRITICAL), newest first. Kinds that
already have an email of their own are left out — money due and running short for someone with the morning money
reminder on, card warnings for someone with card warnings by email on — so nothing comes twice.

It goes at most once a day, only when at least one of them is new since the last one (digest_sent_at), and not at
all on a day the person has already opened the app (a sign-in seen since midnight): they've seen the bell.
"""
import logging
from datetime import datetime, time

from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import ngettext

from .models import Kind, Level, Notification

log = logging.getLogger(__name__)
URGENT = (Level.WARN, Level.CRITICAL)
MAX_ITEMS = 8


def _profile(user):
    from apps.accounts.models import UserProfile

    profile, _created = UserProfile.objects.get_or_create(user=user)
    return profile


def left_out(profile):
    """Kinds another email already brings this person."""
    out = set()
    if getattr(profile, "money_reminders", False):
        out |= {Kind.DUE, Kind.SHORT}
    if getattr(profile, "card_alerts", False):
        out.add(Kind.CARD)
    from apps.productivity.models import WorkSettings

    if WorkSettings.objects.filter(owner=profile.user_id, daily_email=True).exists():      # "Your day" has them
        out.add(Kind.WORK)
    return out


def items(user, profile=None):
    profile = profile or _profile(user)
    qs = Notification.objects.filter(user=user, read_at__isnull=True, level__in=URGENT).exclude(kind__in=left_out(profile))
    return qs.order_by("-created_at", "-pk")


def _start_of_day(now):
    return timezone.make_aware(datetime.combine(timezone.localtime(now).date(), time.min))


def opened_today(user, now):
    from apps.accounts.models import SignIn

    return SignIn.objects.filter(user=user, last_seen__gte=_start_of_day(now)).exists()


def send(user, now=None, force=False):
    """Email this person their morning summary. Returns "sent", "nothing", "seen" (opened the app today), "off"
    or "failed". `force` (a test) skips the once-a-day and opened-today checks."""
    from apps.business.core.summary import site_url

    from .services import _language

    now = timezone.localtime(now)
    profile = _profile(user)
    if not user.email or not user.is_active or not profile.notify_email:
        return "off"
    if not force:
        if profile.digest_sent_at and profile.digest_sent_at >= _start_of_day(now):
            return "nothing"
        if opened_today(user, now):
            return "seen"
    found = items(user, profile)
    since = profile.digest_sent_at
    if not found.exists() or (not force and since and not found.filter(created_at__gt=since).exists()):
        return "nothing"
    shown = list(found[:MAX_ITEMS])
    base = site_url()
    for n in shown:
        n.link = base + reverse("notification_open", args=[n.pk])     # opening it marks it read
    total = found.count()
    with translation.override(_language(user)):
        ctx = {"user": user, "items": shown, "total": total, "more": total - len(shown), "base": base,
               "today": date_format(now, "l, j F Y"), "bell": base + reverse("notifications"),
               "settings": base + reverse("notifications") + "#choose"}
        subject = ngettext("FinTrack: %(n)s thing needs you", "FinTrack: %(n)s things need you", total) % {"n": total}
        msg = EmailMultiAlternatives(subject, render_to_string("notifications/email/digest.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("notifications/email/digest.html", ctx), "text/html")
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never stop the worker
        log.exception("morning summary to user %s", user.pk)
        return "failed"
    type(profile).objects.filter(pk=profile.pk).update(digest_sent_at=now)
    return "sent"


def due(s, now):
    return bool(s.notify_on and s.digest_on and timezone.localtime(now).hour >= s.digest_hour)


def run_due(now=None):
    """The worker: everyone's morning summary that's due today and hasn't gone. Returns how many went."""
    from apps.accounts.models import ServerSettings

    now = timezone.localtime(now)
    s = ServerSettings.current()
    if not due(s, now):
        return 0
    start = _start_of_day(now)
    people = (get_user_model().objects.filter(is_active=True, profile__notify_email=True).exclude(email="")
              .filter(Q(profile__digest_sent_at__isnull=True) | Q(profile__digest_sent_at__lt=start))
              .filter(notifications__read_at__isnull=True, notifications__level__in=URGENT).distinct())
    n = 0
    for user in people:
        try:
            n += send(user, now) == "sent"
        except Exception:  # noqa: BLE001 — one person's trouble leaves the others
            log.exception("morning summary for user %s", user.pk)
    return n
