"""Reminding a merchant by email that the money they hold is needed soon — and you with a copy.

You pay a merchant by card (QR / POS); they hand the money back later, less their cut. That money is on a card bill,
so you need it back by the bill's pay-by date: paid on 7 Dec with the bill made on the 6th, it's on the 6 Jan bill,
due 20 Jan — 44 days, each card its own (services.merchant_open works it out from the card's own dates).

Each merchant with an email (and "Email them a reminder" on) gets, while they still hold money:
  * one email on each of the admin's days before it's needed (ServerSettings.merchant_mail_days, e.g. 2, 1),
  * one on the day itself (merchant_mail_today),
  * and once it's late, again every few days (merchant_mail_late; 0 = never).
Each step goes once (Merchant.mail_sent); you get a copy (Bcc), and their reply comes to you (Reply-To).
The email is in Bangla, with English under it. The daily card check runs it (email.run_daily and the first page
of the day); the merchant's page has "Email a reminder now".

Each reminder brings their statement as a PDF. "Email the statement" sends it on its own, and on the admin's day of
the month (ServerSettings.merchant_statement_day; 0 = off) — or the merchant's own day (Merchant.statement_day; 0 =
never) — each merchant gets it by themselves — when they hold money
or something moved in the last month — once a month (Merchant.mail_sent "statement:<YYYY-MM>"; a day the worker
missed still goes within STATEMENT_LATE_DAYS).
"""
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from apps.core import theirs
from apps.core.templatetags.ui import money

from . import services as sv
from .models import Merchant

log = logging.getLogger(__name__)
KEEP_DAYS = 200          # sent steps are remembered this long


@dataclass
class Step:
    key: str             # "<needed by>:<step>" — each one is emailed once
    kind: str            # before · today · late · now (the button)
    days: int            # to the day it's needed (− once past)


def settings():
    """(days before, on the day?, late again every n days) — the admin's."""
    from apps.accounts.models import ServerSettings, day_list

    s = ServerSettings.current()
    try:
        days = day_list(s.merchant_mail_days)
    except ValueError:
        days = []
    return days, s.merchant_mail_today, s.merchant_mail_late


def step_for(row, today, conf=None):
    """Today's reminder for a merchant (a MerchantRow), or None: not owed, no date, or not one of the days."""
    if row.owed <= 0 or not row.needed_by:
        return None
    days, on_day, late = conf or settings()
    left = (row.needed_by - today).days
    due = row.needed_by.isoformat()
    if left < 0:
        if not late:
            return None
        return Step(f"{due}:late{(-left - 1) // late}", "late", left)
    if left == 0:
        return Step(f"{due}:d0", "today", 0) if on_day else None
    near = [d for d in days if left <= d]
    return Step(f"{due}:d{min(near)}", "before", left) if near else None


def can_email(m):
    return bool(m.email and m.mail_on and m.is_active)


def _who(user):
    return (user.get_full_name() or user.username).strip()


def message(user, row, step, today):
    """The email (EmailMultiAlternatives): in Bangla, then in English."""
    from apps.business.core.summary import site_url

    from . import claims

    m = row.merchant
    open_, link = sv.merchant_open(row), claims.link(m, site_url())
    parts = {}
    for lang in ("bn", "en"):
        with translation.override(lang):
            ctx = {"m": m, "row": row, "open": open_, "step": step, "who": _who(user), "today": today,
                   "owed": money(row.owed), "due": date_format(row.needed_by, "l, j F Y"), "lang": lang, "link": link,
                   "late_days": -step.days if step.days < 0 else 0}
            parts[lang] = (render_to_string("cards/email/merchant_part.html", ctx), render_to_string("cards/email/merchant_part.txt", ctx),
                           _subject(row, step))
    subject = f"{parts['bn'][2]} · {parts['en'][2]}"
    text = parts["bn"][1].strip() + "\n\n— — —\n\n" + parts["en"][1].strip() + "\n"
    html = render_to_string("cards/email/merchant.html", {"bn": mark_safe(parts["bn"][0]), "en": mark_safe(parts["en"][0]),
                                                          "subject": subject, "who": _who(user)})
    msg = EmailMultiAlternatives(subject, text, None, [m.email], bcc=[user.email] if user.email else None,
                                 reply_to=[user.email] if user.email else None)
    msg.attach_alternative(html, "text/html")
    _attach_statement(msg, user, row, today)
    return msg


def _attach_statement(msg, user, row, today):
    """Their statement as a PDF (in Bangla, or the language set for them): what they hold, payment by payment. Left out if it can't be made —
    the reminder still goes."""
    from django.utils.text import slugify

    from .statements import merchant_pdf

    try:
        pdf = merchant_pdf(user, row, today, theirs.of(row.merchant) or "bn")
    except Exception:  # noqa: BLE001
        log.exception("merchant statement for %s", row.merchant.pk)
        return
    name = slugify(row.merchant.name) or "merchant"
    msg.attach(f"statement-{name}-{today:%Y-%m-%d}.pdf", pdf, "application/pdf")


def send_statement(user, row, today=None):
    """"Email the statement": their statement as a PDF with a short note, in Bangla then English; you get a copy.
    Returns "sent", "failed" or "no-email". (Goes whatever they owe — "all settled" is worth sending too.)"""
    today = today or timezone.localdate()
    m = row.merchant
    if not m.email:
        return "no-email"
    parts = {}
    for lang in ("bn", "en"):
        with translation.override(lang):
            ctx = {"m": m, "row": row, "who": _who(user), "today": today, "owed": money(max(row.owed, 0)), "owed_now": row.owed > 0,
                   "due": date_format(row.needed_by, "l, j F Y") if row.needed_by else ""}
            parts[lang] = (render_to_string("cards/email/merchant_statement_part.html", ctx),
                           render_to_string("cards/email/merchant_statement_part.txt", ctx),
                           _("Your statement from %(who)s") % {"who": _who(user)})
    subject = f"{parts['bn'][2]} · {parts['en'][2]}"
    text = parts["bn"][1].strip() + "\n\n— — —\n\n" + parts["en"][1].strip() + "\n"
    html = render_to_string("cards/email/merchant.html", {"bn": mark_safe(parts["bn"][0]), "en": mark_safe(parts["en"][0]),
                                                          "subject": subject, "who": _who(user)})
    msg = EmailMultiAlternatives(subject, text, None, [m.email], bcc=[user.email] if user.email else None,
                                 reply_to=[user.email] if user.email else None)
    msg.attach_alternative(html, "text/html")
    _attach_statement(msg, user, row, today)
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never break the page
        log.exception("merchant statement email %s for user %s", m.pk, user.pk)
        return "failed"
    return "sent"


def _subject(row, step):
    v = {"a": money(row.owed), "d": date_format(row.needed_by, "j M")}
    if step.kind == "late":
        return _("Overdue: %(a)s was needed by %(d)s") % v
    if step.kind == "today":
        return _("Today: %(a)s is needed") % v
    return _("Reminder: %(a)s needed by %(d)s") % v


def send(user, row, step, today):
    """Email this merchant now; remember the step. Returns "sent" or "failed"."""
    m = row.merchant
    try:
        message(user, row, step, today).send()
    except Exception:  # noqa: BLE001 — a mail outage must never break a page or the worker
        log.exception("merchant reminder %s for user %s", m.pk, user.pk)
        return "failed"
    _remember(m, step.key, today)
    return "sent"


def run(user, today=None):
    """Today's reminders to this person's merchants, and each one's monthly statement on its day. Returns how many went."""
    today = today or timezone.localdate()
    if not Merchant.objects.filter(user=user, is_active=True).exclude(email="").exists():
        return 0
    from . import claims

    conf, n, usual = settings(), 0, usual_day()
    rows = sv.merchant_rows(user, today)
    said = {w.merchant.pk for w in claims.waiting(rows)}         # they say it's given: your answer first
    for row in rows:
        m = row.merchant
        if can_email(m) and m.pk not in said:
            st = step_for(row, today, conf)
            if st and st.key not in (m.mail_sent or {}):
                n += send(user, row, st, today) == "sent"
        if (statement_day(today, day_for(m, usual)) and statement_wanted(row, today)
                and statement_key(today) not in (m.mail_sent or {})):
            if send_statement(user, row, today) == "sent":
                _remember(m, statement_key(today), today)
                n += 1
    return n


# ── The monthly statement (ServerSettings.merchant_statement_day, or the merchant's own day) ──

STATEMENT_LATE_DAYS = 5      # the worker was down on the day: it still goes within this many days, not later


def usual_day():
    """The admin's day for every merchant (0 = off)."""
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().merchant_statement_day or 0


def day_for(m, usual=None):
    """This merchant's statement day (0 = none): their own (0 = never), else the admin's while their reminders are on.
    Needs an email and the merchant in use."""
    if not (m.email and m.is_active):
        return 0
    if m.statement_day is not None:
        return m.statement_day
    if not m.mail_on:
        return 0
    return usual_day() if usual is None else usual


def statement_day(today, day=None):
    """This month's statement day when it's today or the last few days (a missed day still goes), else None.
    31 means the month's last day. day: the merchant's (day_for); left out, the admin's."""
    import calendar

    day = usual_day() if day is None else day
    if not day:
        return None
    day = min(day, calendar.monthrange(today.year, today.month)[1])
    return day if 0 <= today.day - day <= STATEMENT_LATE_DAYS else None


def by_hand(user, today, rows=None):
    """[MerchantRow] of those with a phone and no email whose statement day is here (their own day, else the admin's) and who haven't
    been sent it this month: you send it yourself, by WhatsApp (alerts "wastmt:")."""
    usual, out = usual_day(), []
    if not Merchant.objects.filter(user=user, is_active=True, email="").exclude(phone="").exists():
        return out
    for row in rows if rows is not None else sv.merchant_rows(user, today):
        m = row.merchant
        if m.email or not m.phone or not m.is_active or statement_key(today) in (m.mail_sent or {}):
            continue
        if statement_day(today, usual if m.statement_day is None else m.statement_day) and statement_wanted(row, today):
            out.append(row)
    return out


def statement_text(user, row, today):
    """What a WhatsApp statement says, in Bangla: what they hold, payment by payment, and when it's needed."""
    with translation.override("bn"):
        lines = [_("Your account with %(who)s up to %(d)s") % {"who": _who(user), "d": date_format(today, "j F Y")}]
        if row.owed > 0:
            for o in sv.merchant_open(row):
                lines.append("• " + _("%(d)s: %(a)s, needed by %(due)s") % {"d": date_format(o.entry.date, "j M"), "a": money(o.left), "due": date_format(o.needed_by, "j M")})
            lines.append(_("In all you hold %(a)s of mine.") % {"a": money(row.owed)})
        else:
            lines.append(_("Everything is settled. Thank you!"))
    return "\n".join(lines)


def mark_sent(m, today):
    """"I've sent it": this month's statement is done."""
    _remember(m, statement_key(today), today)


def statement_key(today):
    return f"statement:{today:%Y-%m}"


def statement_wanted(row, today):
    """Worth a statement: they hold money now, or something moved in the last month (a settled month is news too)."""
    return row.owed > 0 or bool(row.last and (today - row.last).days <= 35)


def next_statement(today, m=None):
    """For the merchant's page: the day their next monthly statement goes, or None (off). m left out: the admin's day."""
    import calendar
    from datetime import date

    day = day_for(m) if m is not None else usual_day()
    if not day:
        return None
    this = date(today.year, today.month, min(day, calendar.monthrange(today.year, today.month)[1]))
    if this >= today:
        return this
    y, mo = (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    return date(y, mo, min(day, calendar.monthrange(y, mo)[1]))


def _remember(m, key, today):
    cutoff = (today - timedelta(days=KEEP_DAYS)).isoformat()
    sent = {k: v for k, v in (Merchant.objects.get(pk=m.pk).mail_sent or {}).items() if v >= cutoff}
    sent[key] = today.isoformat()
    Merchant.objects.filter(pk=m.pk).update(mail_sent=sent)
    m.mail_sent = sent


def send_now(user, row, today=None):
    """The merchant page's "Email a reminder now". Returns "sent", "failed", "nothing" (nothing owed) or "no-email"."""
    today = today or timezone.localdate()
    if not row.merchant.email:
        return "no-email"
    if row.owed <= 0 or not row.needed_by:
        return "nothing"
    left = (row.needed_by - today).days
    kind = "late" if left < 0 else "today" if left == 0 else "before"
    return send(user, row, Step(f"{row.needed_by.isoformat()}:now{today.isoformat()}", kind, left), today)


def last_sent(m):
    """The day the last reminder went to this merchant, or None."""
    days = [v for k, v in (m.mail_sent or {}).items() if not k.startswith("statement:")]
    return max(days) if days else None


def plan_text(row, today, conf=None):
    """For the merchant's page: when the next reminder goes, in a sentence — or "" when none is coming."""
    if row.owed <= 0 or not row.needed_by or not can_email(row.merchant):
        return ""
    days, on_day, late = conf or settings()
    left = (row.needed_by - today).days
    v = {"m": row.merchant.name, "e": row.merchant.email}
    if left < 0:
        return (_("Late: %(m)s is reminded at %(e)s every %(n)s days until it's back.") % {**v, "n": late} if late
                else _("Late — reminders after the day are off (admin)."))
    ahead = [d for d in days if d <= left] + ([0] if on_day else [])
    if not ahead:
        return ""
    when = [date_format(row.needed_by - timedelta(days=d), "j M") for d in sorted(ahead, reverse=True)]
    return _("%(m)s gets a reminder at %(e)s on %(days)s — you get a copy.") % {**v, "days": ", ".join(when)}
