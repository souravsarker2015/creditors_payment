"""The day and time a merchant said they'd give your money back — and what happens when it isn't there.

A payment through a merchant can have the time they took the card (CardEntry.taken_at; the day is its date) and the day and
time they'll give the money back (CardEntry.back_at). Until then nobody is asked anything, and the pay plan counts on the
money from that day (turnaround.arrivals). At that time (+ ServerSettings.promise_wait minutes), if services.merchant_open
says some of it is still with them:
  · they get an email, in Bangla then English, with their statement (merchant_mail.can_email) — and an SMS or WhatsApp
    message, if that's on for them (merchant_text.can_text);
  · you get an alert in the bell (and on the phone, notifications/push.py) and an email that says whether they were told.
Still not back: the same again every promise_again hours, promise_most times in all (0: nothing is sent). The money written
down as given back, or a card bill they paid, before that time: nothing goes.

Some hours before it (ServerSettings.promise_before) they get a polite word, once — not when the time was set only shortly
before. A merchant who has said on their own page that it's given, or asks for more time (claims.py), isn't reminded while that
waits for your answer.

Several payments of one merchant that are late at once go in one email. CardEntry.back_look is when to look next, back_told
how often it was said; a new time starts both again (set_time). The background worker looks every minute (core/jobs.py);
without it any page you open does, once a minute at most (PromiseMiddleware). In quiet hours only the first word goes, at the
time you set yourself (ServerSettings.quiet_promise).
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db.models import F, Q
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from . import services as sv
from .models import CardEntry, EntryKind

log = logging.getLogger(__name__)
ZERO = Decimal(0)
ONE = Decimal(1)
RETRY = 15               # minutes: no email could be sent (the mail server was down)
HOLD = 10                # minutes: looked at again this often while what they said waits for your answer
STALE = timedelta(days=7)        # the time passed this long ago and nobody looked (the server was off, an old backup restored): only you are told
LOOK_BACK = timedelta(days=30)   # written down as given back: looked at once a day this long, in case that record is deleted
AHEAD = timedelta(days=366)      # a give-back day further than this is a slip


def _settings():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current()


def when_text(at):
    """ "27 Dec, 5:00 PM" """
    return date_format(timezone.localtime(at), "j M, g:i A")


# ── Setting it ───────────────────────────────────────────────────────────────

def moment(day, at=None, s=None):
    """The day and time they said, as one moment. No time: the admin's usual one."""
    return timezone.make_aware(datetime.combine(day, at or time((s or _settings()).promise_hour)))


def problem(at, paid_on, taken_at=None, now=None):
    """Why this give-back time can't be, or "": before they were paid, over already, or a year away."""
    now = now or timezone.now()
    if at < timezone.make_aware(datetime.combine(paid_on, taken_at or time())):
        return _("That's before you paid them. Pick a later time.")
    if at <= now:
        return _("That time is over already. Put when they'll give it now.")
    if at > now + AHEAD:
        return _("That's more than a year away. Check the day.")
    return ""


def _too_near(at, s=None):
    """Set so shortly before that a word before it would only be a nuisance (they've just said it)."""
    return at is None or at - timezone.now() < timedelta(hours=(s or _settings()).promise_before + 1)


def stamp(entry, at):
    """Set it on the entry (not saved): a new time starts the reminders again."""
    if entry.back_at != at:
        entry.back_at, entry.back_look, entry.back_told, entry.back_soon = at, at, 0, _too_near(at)


def set_time(entries, at):
    """`at` for each of these payments (None: no time any more). A new time for one they've just missed: that's kept
    (back_missed), for their report card (report_card.py)."""
    pks = [e.pk for e in entries]
    if at is not None:
        CardEntry.objects.filter(pk__in=pks, back_at__lte=timezone.now()).exclude(back_at=at).update(back_missed=F("back_missed") + 1)
    CardEntry.objects.filter(pk__in=pks).update(back_at=at, back_look=at, back_told=0, back_soon=_too_near(at))


# ── What's promised, for the pages ───────────────────────────────────────────

@dataclass
class Promise:
    """Money a merchant gives back at one time."""
    merchant: object
    at: datetime
    amount: Decimal
    card: object                 # the bill it's needed for soonest
    needed_by: object
    now: datetime
    entries: list = field(default_factory=list)

    @property
    def day(self):
        return timezone.localtime(self.at).date()

    @property
    def over(self):
        return self.at <= self.now

    @property
    def days(self):
        return (self.day - timezone.localtime(self.now).date()).days

    @property
    def too_late(self):
        """On or after the pay-by date of the bill it's for."""
        return self.day >= self.needed_by


def promises(rows, now=None):
    """[Promise] of the money merchants still hold, soonest first. `rows`: services.merchant_rows."""
    now, out = now or timezone.now(), {}
    for r in rows:
        if r.owed < ONE:
            continue
        for o in sv.merchant_open(r):
            if o.entry.back_at is None:
                continue
            p = out.get((r.merchant.pk, o.entry.back_at))
            if p is None:
                p = out[r.merchant.pk, o.entry.back_at] = Promise(r.merchant, o.entry.back_at, ZERO, o.card, o.needed_by, now)
            p.amount += o.left
            p.entries.append(o.entry)
            if o.needed_by < p.needed_by:
                p.card, p.needed_by = o.card, o.needed_by
    return sorted(out.values(), key=lambda p: (p.at, p.merchant.name.lower()))


def _you_get_email(user):
    profile = getattr(user, "profile", None)
    return bool(user.email and profile is not None and profile.card_alerts)


def told_text(user, m, s=None, ways=None):
    """What happens before that time, and if it isn't back by then, in a sentence or two ("" when the admin turned both off)."""
    from django.utils.translation import ngettext

    from . import merchant_mail as mm
    from . import merchant_text as mt

    s = s or _settings()
    after = _after_text(user, m, s, ways)
    if not s.promise_before or not (mm.can_email(m) or mt.can_text(m, ways)):
        return after
    return (ngettext("%(m)s gets a polite word %(n)s hour before.", "%(m)s gets a polite word %(n)s hours before.", s.promise_before) % {
        "m": m.name, "n": s.promise_before} + " " + after).strip()


def _after_text(user, m, s, ways):
    from . import merchant_mail as mm
    from . import merchant_text as mt

    if not s.promise_most:
        return ""
    v = {"m": m.name}
    if mm.can_email(m):
        return (_("Not back by then? %(m)s gets an email, and you get an alert and an email.") if _you_get_email(user) else
                _("Not back by then? %(m)s gets an email, and you get an alert.")) % v
    if mt.can_text(m, ways):
        return (_("Not back by then? %(m)s gets a message, and you get an alert and an email.") if _you_get_email(user) else
                _("Not back by then? %(m)s gets a message, and you get an alert.")) % v
    return _("Not back by then? You get an alert and an email.") if _you_get_email(user) else _("Not back by then? You get an alert.")


# ── Its time has come ────────────────────────────────────────────────────────

@dataclass
class Late:
    """A merchant's money that should have been here by now."""
    row: object                  # services.MerchantRow
    items: list                  # [services.OpenMoney] past their time, oldest first
    n: int                       # which time this is said: 1, 2…

    @property
    def merchant(self):
        return self.row.merchant

    @property
    def amount(self):
        return min(sum((o.left for o in self.items), ZERO), self.row.owed)

    @property
    def at(self):
        """The first time they missed."""
        return min(o.entry.back_at for o in self.items)

    @property
    def need(self):
        return min(self.items, key=lambda o: o.needed_by)

    @property
    def key(self):
        """For the bell: once for each time it's said."""
        return f"card:promise:{self.merchant.pk}:{int(max(o.entry.back_at for o in self.items).timestamp())}:{self.n}"


def _late(row, until):
    items = [o for o in sv.merchant_open(row) if o.entry.back_at is not None and o.entry.back_at <= until] if row.owed >= ONE else []
    return Late(row, items, max(max(o.entry.back_told for o in items), 1)) if items else None


def _bell(late):
    """(title, text, url) of the alert."""
    from django.urls import reverse

    v = {"m": late.merchant.name, "a": money(late.amount), "t": when_text(late.at), "c": late.need.card.name, "d": date_format(late.need.needed_by, "j M")}
    return (_("%(m)s hasn't given back %(a)s") % v,
            _("They said %(t)s, and nothing is written down. It's needed for the %(c)s bill by %(d)s. Got it? Write it down, or give them a new time.") % v,
            reverse("card_merchant_detail", args=[late.merchant.pk]) + "#reminders")


def bells(user, now=None):
    """[(kind, level, title, text, url, key)] for the bell's own check (notifications/sources.py): the same keys the reminder
    uses, so it's there once, and marked read by itself when the money is written down."""
    from apps.notifications.models import Kind, Level

    from . import claims

    s, now = _settings(), now or timezone.now()
    if not s.promise_most:
        return []
    until = now - timedelta(minutes=s.promise_wait)
    ids = set(CardEntry.objects.filter(card__user=user, kind=EntryKind.MERCHANT, merchant__isnull=False, back_at__lte=until).values_list("merchant", flat=True))
    if not ids:
        return []
    out, rows = [], sv.merchant_rows(user, timezone.localtime(now).date())
    ids -= {w.merchant.pk for w in claims.waiting(rows)}              # they've said it's given: that's asked instead
    for row in rows:
        if row.merchant.pk in ids and (late := _late(row, until)):
            title, text, url = _bell(late)
            out.append((Kind.CARD, Level.CRITICAL, title, text, url, late.key))
    return out


def _due(s, now):
    """The payments to look at now."""
    qs = CardEntry.objects.filter(kind=EntryKind.MERCHANT, merchant__isnull=False, back_at__isnull=False, card__user__is_active=True,
                                  back_look__lte=now - timedelta(minutes=s.promise_wait))
    if s.is_quiet(now):
        return qs.filter(back_told=0) if s.quiet_promise else qs.none()
    return qs


def run_all(now=None):
    """Everyone's (the background worker, every minute). Returns how many merchants' money was said to be late."""
    from django.contrib.auth import get_user_model

    s, now = _settings(), now or timezone.now()
    ids = set(_due(s, now).values_list("card__user", flat=True)) if s.promise_most else set()
    late = sum(run(u, now) for u in get_user_model().objects.filter(pk__in=ids)) if ids else 0
    ids = set(_near(s, now).values_list("card__user", flat=True))
    for u in get_user_model().objects.filter(pk__in=ids) if ids else ():
        run_soon(u, now)
    return late


def run(user, now=None, request=None):
    """This person's merchants whose time has come: told, once for each time. Returns how many merchants."""
    s, now = _settings(), now or timezone.now()
    if not s.promise_most:
        return 0
    by = {}
    for e in _due(s, now).filter(card__user=user):
        by.setdefault(e.merchant_id, []).append(e)
    if not by:
        return 0
    from . import claims

    wait, done = timedelta(minutes=s.promise_wait), 0
    rows = sv.merchant_rows(user, timezone.localtime(now).date())
    said = {w.merchant.pk for w in claims.waiting(rows)}
    for row in rows:
        mine = by.get(row.merchant.pk)
        if not mine:
            continue
        if row.merchant.pk in said:                  # they say it's given, or ask for more time: your answer first
            CardEntry.objects.filter(pk__in=[e.pk for e in mine]).update(back_look=now - wait + timedelta(minutes=HOLD))
            continue
        open_ = {o.entry.pk for o in sv.merchant_open(row)} if row.owed >= ONE else set()
        claimed = []
        for e in mine:
            here = CardEntry.objects.filter(pk=e.pk, back_look=e.back_look)          # another worker or page may have just taken it
            if e.pk not in open_:                                                    # it's back
                here.update(back_look=now + timedelta(days=1) if now < e.back_at + LOOK_BACK else None)
                continue
            more = s.promise_again and e.back_told + 1 < s.promise_most
            if here.update(back_told=F("back_told") + 1, back_look=now - wait + timedelta(hours=s.promise_again) if more else None):
                claimed.append(e)
        if not claimed:
            continue
        fresh = sv.merchant_rows(user, timezone.localtime(now).date(), only=row.merchant)[0]
        late = _late(fresh, now - wait)
        if late is None:                      # its time was moved this very moment
            continue
        old = all(now - e.back_look > STALE for e in claimed)
        if tell(user, late, now, merchant_too=not old, request=request):
            done += 1
        else:                                 # no email went: once more in a while, not counted
            CardEntry.objects.filter(pk__in=[e.pk for e in claimed], back_told__gt=0).update(back_told=F("back_told") - 1,
                                                                                            back_look=now - wait + timedelta(minutes=RETRY))
    return done


# ── A polite word before it ──────────────────────────────────────────────────

@dataclass
class Near:
    """Money a merchant gives back in a few hours."""
    row: object
    items: list

    merchant = Late.merchant
    amount = Late.amount
    at = Late.at


def _near(s, now):
    """The payments whose time is close, with someone to tell. Not in quiet hours: at their end, if it's still before the time."""
    if not s.promise_before or s.is_quiet(now):
        return CardEntry.objects.none()
    return CardEntry.objects.filter(Q(merchant__mail_on=True) & ~Q(merchant__email="") | ~Q(merchant__text_via=""),
                                    kind=EntryKind.MERCHANT, merchant__is_active=True, card__user__is_active=True, back_soon=False,
                                    back_at__gt=now, back_at__lte=now + timedelta(hours=s.promise_before))


def run_soon(user, now=None, request=None):
    """This person's merchants who give money back in a few hours: a polite word, once. Returns how many merchants."""
    from apps.business.core.summary import site_url

    from . import claims
    from . import merchant_mail as mm
    from . import merchant_text as mt

    s, now, by, done = _settings(), now or timezone.now(), {}, 0
    for e in _near(s, now).filter(card__user=user):
        by.setdefault(e.merchant_id, set()).add(e.pk)
    if not by:
        return 0
    rows = sv.merchant_rows(user, timezone.localtime(now).date())
    said = {w.merchant.pk for w in claims.waiting(rows)}
    for row in rows:
        m, pks = row.merchant, by.get(row.merchant.pk)
        if not pks or m.pk in said:
            continue
        items = [o for o in sv.merchant_open(row) if o.entry.pk in pks] if row.owed >= ONE else []
        rows_ = CardEntry.objects.filter(pk__in=pks, back_soon=False)
        if not items:                                     # it's back already
            rows_.update(back_soon=True)
            continue
        email, text = mm.can_email(m), mt.can_text(m)
        if not (email or text) or not cache.add(f"promise-soon:{m.pk}:{int(now.timestamp()) // (RETRY * 60)}", 1, RETRY * 60) or not rows_.update(back_soon=True):
            continue
        near, went = Near(row, items), False
        if email:
            went = _send(lambda: soon_message(user, near, now, claims.link(m, site_url(request))), user)
        if text:
            try:
                went = mt.send_soon(user, near).ok or went
            except Exception:  # noqa: BLE001
                log.exception("word before a give-back time to merchant %s", m.pk)
        if went:
            done += 1
        else:                                             # the mail server was down: tried again in a while
            CardEntry.objects.filter(pk__in=pks).update(back_soon=False)
    return done


def soon_message(user, near, now, link=""):
    from django.template.loader import render_to_string

    from . import merchant_mail as mm

    def part(lang):
        ctx = {"m": near.merchant, "who": mm._who(user), "amount": money(near.amount), "when": when_text(near.at), "now": now, "link": link, "lang": lang}
        return (render_to_string("cards/email/promise_soon_part.html", ctx), render_to_string("cards/email/promise_soon_part.txt", ctx),
                _("A reminder: %(a)s by %(t)s") % {"a": money(near.amount), "t": when_text(near.at)})

    return both_ways(user, near.merchant, part)


def both_ways(user, m, part, bcc=None):
    """An email to a merchant in Bangla, then English. `part(lang)`: (html, text, subject) in that language."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.safestring import mark_safe

    from . import merchant_mail as mm

    parts = {}
    for lang in ("bn", "en"):
        with translation.override(lang):
            parts[lang] = part(lang)
    subject = f"{parts['bn'][2]} · {parts['en'][2]}"
    msg = EmailMultiAlternatives(subject, parts["bn"][1].strip() + "\n\n— — —\n\n" + parts["en"][1].strip() + "\n", None, [m.email],
                                 bcc=bcc, reply_to=[user.email] if user.email else None)
    msg.attach_alternative(render_to_string("cards/email/merchant.html", {"bn": mark_safe(parts["bn"][0]), "en": mark_safe(parts["en"][0]),
                                                                         "subject": subject, "who": mm._who(user)}), "text/html")
    return msg


# ── Said ─────────────────────────────────────────────────────────────────────

def tell(user, late, now, merchant_too=True, request=None):
    """The bell, the merchant, then you. False when emails were to go and not one did."""
    from apps.accounts.models import UserProfile
    from apps.business.core.summary import site_url
    from apps.notifications import services as notify
    from apps.notifications.models import Kind, Level

    from . import claims
    from . import merchant_mail as mm
    from . import merchant_text as mt

    profile, _created = UserProfile.objects.get_or_create(user=user)
    m, tried, went = late.merchant, 0, 0
    with translation.override(profile.language or "en"):
        title, text, url = _bell(late)
        notify.add(user, Kind.CARD, title, body=text, url=url, level=Level.CRITICAL, key=late.key)
    you = bool(user.email and profile.card_alerts)
    how = ""                                  # how the merchant was told: email · text · failed
    if merchant_too and mm.can_email(m):
        tried += 1
        ok = _send(lambda: merchant_message(user, late, now, copy=not you, link=claims.link(m, site_url(request))), user)
        went += ok
        how = "email" if ok else "failed"
    if merchant_too and mt.can_text(m):
        try:
            if mt.send_promise(user, late).ok:
                went, tried, how = went + 1, tried + 1, how if how == "email" else "text"
        except Exception:  # noqa: BLE001 — a gateway's trouble must not stop your own email
            log.exception("give-back message to merchant %s", m.pk)
    if you:
        tried += 1
        went += _send(lambda: your_message(user, late, now, how, request), user)
    return went > 0 or tried == 0


def _send(make, user):
    try:
        make().send()
    except Exception:  # noqa: BLE001 — a mail outage must never break a page or the worker
        log.exception("give-back time email for user %s", user.pk)
        return False
    return True


def merchant_message(user, late, now, copy=False, link=""):
    """The merchant's email: in Bangla, then in English, with their statement. `copy`: you get none of your own, so a copy of this.
    `link`: their own page (claims.py)."""
    from django.template.loader import render_to_string

    from . import merchant_mail as mm

    def part(lang):
        ctx = {"m": late.merchant, "late": late, "who": mm._who(user), "amount": money(late.amount), "when": when_text(late.at), "now": now,
               "rest": max(late.row.owed - late.amount, ZERO), "link": link, "lang": lang}
        return (render_to_string("cards/email/promise_merchant_part.html", ctx), render_to_string("cards/email/promise_merchant_part.txt", ctx),
                _("%(a)s was to be back by %(t)s") % {"a": money(late.amount), "t": when_text(late.at)})

    msg = both_ways(user, late.merchant, part, bcc=[user.email] if copy and user.email else None)
    mm._attach_statement(msg, user, late.row, timezone.localtime(now).date())
    return msg


def ask_text(late_or_promise):
    """The WhatsApp words you can send yourself."""
    x = late_or_promise
    return _("Hi %(m)s, you said %(a)s would be back by %(t)s. Can you give it today?") % {"m": x.merchant.name, "a": money(x.amount), "t": when_text(x.at)}


def your_message(user, late, now, how, request=None):
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.urls import reverse

    from apps.business.core.summary import site_url

    from .watch import wa_link

    profile = user.profile
    with translation.override(profile.language or "en"):
        base, m = site_url(request), late.merchant
        page = reverse("card_merchant_detail", args=[m.pk])
        ctx = {"user": user, "late": late, "m": m, "now": now, "amount": money(late.amount), "when": when_text(late.at), "how": how,
               "base": base, "got": base + reverse("card_return_new") + f"?merchant={m.pk}", "time": base + page + "#reminders", "edit": base + reverse("card_merchant_edit", args=[m.pk]),
               "wa": wa_link(ask_text(late), m.phone) if m.phone and how != "text" else ""}
        subject = _("%(m)s hasn't given back %(a)s (they said %(t)s)") % {"m": m.name, "a": money(late.amount), "t": when_text(late.at)}
        msg = EmailMultiAlternatives(subject, render_to_string("cards/email/promise.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("cards/email/promise.html", ctx), "text/html")
    return msg


# ── Without the background worker: on any page ───────────────────────────────

class PromiseMiddleware:
    """On any page: a merchant's time has come? They're told once the page is on its way."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if (request.method == "GET" and response.status_code == 200 and "text/html" in response.get("Content-Type", "")
                and not request.headers.get("X-FT-More") and not request.headers.get("HX-Request")):
            try:
                if wanted(request):
                    user, base = request.user, request.build_absolute_uri("/")
                    response._resource_closers.append(lambda: _after(user, base))
            except Exception:  # noqa: BLE001
                log.exception("give-back time check")
        return response


def wanted(request):
    """Whether this visit should look: no worker, and not looked in the last minute. One light query."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return False
    from apps.core import jobs

    if jobs.background() or not cache.add(f"promise-look:{user.pk}", 1, 60):
        return False
    s, now = _settings(), timezone.now()
    return bool(s.promise_most and _due(s, now).filter(card__user=user).exists() or _near(s, now).filter(card__user=user).exists())


def _after(user, base):
    from .email import _Base

    try:
        run(user, request=_Base(base))
        run_soon(user, request=_Base(base))
    except Exception:  # noqa: BLE001 — never break the page
        log.exception("give-back time for user %s", user.pk)
