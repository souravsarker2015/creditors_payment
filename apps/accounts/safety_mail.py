"""The account's month by email: devices that were new, wrong passwords and PINs, copies of the data, and what was changed.

From the background worker only (core/jobs.py), once, from the 2nd of the next month — the 1st has the money email
(overview/month_mail.py) — at the admin's morning hour. On for everyone unless the admin turns it off
(ServerSettings.safety_email_on) or the person does (Notifications → Choose what you get).

The numbers are history.month()'s, the same as at the top of Security history. A quiet month says so in one line; a month in
which nobody used the account sends nothing. No amounts, and no link that does anything by itself.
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

from . import history
from .models import AlertKind, SecurityAlert, ServerSettings, UserProfile

log = logging.getLogger(__name__)
FROM, UNTIL = 2, 8          # days of the month: a worker that was down on the 2nd still sends it
MOST = 5                    # lines of one kind


def offered():
    """Would anybody get it: the admin has it on, and there's a worker to send it."""
    from apps.core import jobs

    return ServerSettings.current().safety_email_on and jobs.background()


def headline(m):
    """"1 new device, 3 wrong tries"; "all quiet"."""
    said = []
    if m.new:
        said.append(ngettext("%(n)s new device", "%(n)s new devices", len(m.new)) % {"n": len(m.new)})
    if m.wrong:
        said.append(ngettext("%(n)s wrong try", "%(n)s wrong tries", m.wrong) % {"n": m.wrong})
    if m.copies:
        said.append(ngettext("%(n)s copy of your data", "%(n)s copies of your data", len(m.copies)) % {"n": len(m.copies)})
    if m.changes and not said:
        said.append(ngettext("%(n)s change", "%(n)s changes", len(m.changes)) % {"n": len(m.changes)})
    return ", ".join(said) or _("all quiet")


def _answered(user, m):
    """Which new devices they already said were theirs."""
    mine = set(SecurityAlert.objects.filter(user=user, kind=AlertKind.DEVICE, answer="me").values_list("device", flat=True))
    for e in m.new:
        e.mine = bool(e.device) and e.device in mine
    return any(not e.mine for e in m.new)


def context(user, start):
    """What the email says, in the language that's on."""
    from . import signins, twofactor

    m = history.month(user, start)
    unsure = _answered(user, m)
    open_now = signins.active(user, None)
    todo = next((c for c in twofactor.checkup(user, twofactor.enabled_for(user)) if not c["ok"]), None)
    return {"m": m, "user": user, "month": date_format(start, "F Y"), "headline": headline(m), "unsure": unsure,
            "new": m.new[:MOST], "copies": m.copies[:MOST], "changes": m.changes[:MOST], "more": max(len(m.changes) - MOST, 0),
            "devices": len(open_now), "todo": todo}


def send(user, today=None):
    """Last month, to one person. "sent", "nothing" (the account wasn't used: not asked again) or "failed"."""
    from apps.business.core.summary import site_url

    today = today or timezone.localdate()
    if not user.email:
        return "failed"
    start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    mark = f"{start:%Y-%m}"
    lang = UserProfile.objects.filter(user=user).values_list("language", flat=True).first() or "en"
    with translation.override(lang):
        ctx = context(user, start)
        if not ctx["m"].rows:
            UserProfile.objects.filter(user=user).update(safety_email_sent=mark)
            return "nothing"
        base = site_url()
        ctx |= {"base": base, "page": f"{base}{reverse('security_history')}?month={mark}", "account": base + reverse("account_settings"),
                "settings_url": base + reverse("notifications") + "#choose"}
        subject = _("Your account in %(month)s: %(headline)s") % {"month": date_format(start, "F"), "headline": ctx["headline"]}
        msg = EmailMultiAlternatives(subject, render_to_string("accounts/email/safety_month.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("accounts/email/safety_month.html", ctx), "text/html")
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage never stops the others: tried again in an hour
        log.exception("security summary to user %s", user.pk)
        return "failed"
    UserProfile.objects.filter(user=user).update(safety_email_sent=mark)
    return "sent"


def run_due(now=None):
    """The worker: everyone's summary of last month that hasn't gone. Returns how many went."""
    today = timezone.localtime(now).date()
    if not FROM <= today.day <= UNTIL:
        return 0
    mark = f"{today.replace(day=1) - timedelta(days=1):%Y-%m}"
    people = (get_user_model().objects.filter(is_active=True, profile__safety_email=True).exclude(email="")
              .exclude(profile__safety_email_sent__gte=mark).select_related("profile"))
    return sum(send(user, today) == "sent" for user in people)
