"""A dollar bill paid in taka: the bank has to be told.

On a dual-currency card the bill has two parts, taka and dollars. Pay all of it in taka and the bank keeps the
taka meant for the dollars as a credit on the taka side, while the dollar part still shows unpaid — until someone
calls customer care and asks them to move it. Forget, and the dollar part is late: a late fee, interest.

`fix_for()` finds it on a card (nothing is stored — it's worked out from the records), the pages show it with a
box to tick ("Customer care moved it"), and `send()` emails a reminder at each step before the bill's date runs
out: 7, 3 and 1 day before, then on the last day 6 h, 3 h, 1 h, 30 min and 15 min before midnight — and once
after, if it's late. With no server running on a timer, the check runs when the app is opened (EmailMiddleware
below); `manage.py send_card_alerts` runs it too, for a scheduled task (cron / Celery beat every few minutes).

Ticking the box moves that much of the taka payment to the dollar part (`apply()`): the payment record splits in
two — the same day, the same wallet — one part in taka, one in dollars. What you paid and what you owe in taka
stay the same; the dollars owed go down. `unapply()` puts a dollar payment back in taka.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.cache import cache
from django.utils import timezone
from django.utils.translation import gettext_lazy as _l

from .models import Card, CardEntry, EntryKind

log = logging.getLogger(__name__)
ZERO = Decimal(0)
CENT = Decimal("0.01")
SOURCE_DAYS = 75            # a taka payment this recent can be the one moved
# the reminders: (key, how long before the last day runs out). Days count from the start of a day.
STEPS = (("d7", timedelta(days=8)), ("d3", timedelta(days=4)), ("d1", timedelta(days=2)),
         ("h6", timedelta(hours=6)), ("h3", timedelta(hours=3)), ("h1", timedelta(hours=1)),
         ("m30", timedelta(minutes=30)), ("m15", timedelta(minutes=15)))
LABELS = {"d7": _l("7 days"), "d3": _l("3 days"), "d1": _l("1 day"), "h6": _l("6 h"), "h3": _l("3 h"), "h1": _l("1 h"),
          "m30": _l("30 min"), "m15": _l("15 min")}
_KEYS = [k for k, _b in STEPS] + ["late"]
LAST_HOUR = ("h1", "m30", "m15")  # the steps quiet hours can let through (the admin's choice)
NEXT_KEY = "usdfix-next:{}"       # when this person's cards need looking at again (cache)


def q(x):
    from .services import q as _q

    return _q(x)


@dataclass
class UsdFix:
    card: Card
    usd: Decimal             # dollars the bank should move to the dollar part
    taka: Decimal            # …the taka of your payment that pays for them
    rate: Decimal            # taka for $1, at the rate the dollars were spent at
    due: object              # the last day (the bill's pay-by date)
    billed: bool             # on a bill already (else: on the next one)
    source: CardEntry        # the taka payment to move it from
    bill_usd: Decimal = ZERO  # the dollar part of the bill

    @property
    def bank(self):
        return self.card.bank.name if self.card.bank_id else ""

    @property
    def deadline(self):
        """The last day's end, in local time."""
        return timezone.make_aware(datetime.combine(self.due + timedelta(days=1), time.min))

    def left(self, now=None):
        return self.deadline - (now or timezone.localtime())

    def late(self, now=None):
        return self.left(now) <= timedelta(0)

    def step(self, now=None):
        """The reminder due now: one of STEPS' keys, "late", or None (too early)."""
        now = now or timezone.localtime()
        if now >= self.deadline:
            return "late"
        due = [k for k, before in STEPS if now >= self.deadline - before]
        return due[-1] if due else None

    def next_step(self, now=None):
        """When the next reminder is due (None: none left)."""
        now = now or timezone.localtime()
        later = [self.deadline - before for _k, before in STEPS if self.deadline - before > now]
        if later:
            return min(later)
        return self.deadline if now < self.deadline else None

    def tone(self, now=None):
        left = self.left(now)
        return "critical" if left <= timedelta(days=1) else "warn" if left <= timedelta(days=3) else "info"

    def days(self, today=None):
        return (self.due - (today or timezone.localdate())).days

    def key(self, step):
        return f"usdfix:{self.card.pk}:{self.due:%Y%m%d}:{step}"

    # for the pages: as of now
    @property
    def left_label(self):
        now = timezone.localtime()
        return left_text(self.left(now), (self.due - now.date()).days)

    @property
    def is_late(self):
        return self.late()

    @property
    def tone_now(self):
        return self.tone()

    @property
    def last_day(self):
        return timedelta(0) < self.left() <= timedelta(days=1)

    @property
    def schedule(self):
        """The reminders: [(label, when, gone by)] — the days before, then the last day's hours."""
        now = timezone.localtime()
        return [(LABELS[k], self.deadline - before, self.deadline - before <= now, k[0] == "d") for k, before in STEPS]

    @property
    def say(self):
        """What to tell customer care."""
        from django.utils.formats import date_format
        from django.utils.translation import gettext as _

        from apps.core.templatetags.ui import dollars, money

        last4 = self.card.last4
        return (_("Hello, I paid my card bill in taka. Please adjust %(t)s of my payment of %(d)s to the USD part (%(u)s) of my card ending %(l)s.")
                if last4 else _("Hello, I paid my card bill in taka. Please adjust %(t)s of my payment of %(d)s to the USD part (%(u)s) of my card.")) % {
            "t": money(self.taka), "d": date_format(self.source.date, "j M"), "u": dollars(self.usd), "l": last4}


def _sources(card, today):
    """Taka payments that could be the one: newest first."""
    since = today - timedelta(days=SOURCE_DAYS)
    return [x for x in CardEntry.objects.filter(card=card, kind=EntryKind.PAY, usd__isnull=True, date__lte=today, date__gte=since,
                                                amount__gt=0).order_by("-date", "-id")]


def fix_for(state, today, sources=None):
    """A card's dollar part waiting for the bank to move a taka payment to it, or None."""
    from .services import cutoff

    card, u = state.card, state.usd
    if u is None or u.owed <= 0:
        return None
    evs = [e for e in state.events if e.date <= today]
    b = state.bill
    fix = None
    if b is not None and b.usd > CENT:
        cut = cutoff(card, b.date)
        booked = sum((e.booked for e in evs if e.date <= cut), ZERO)
        left = b.usd + sum((e.usd for e in evs if e.date > cut and e.usd < 0), ZERO)         # dollars paid since
        paid = -sum((e.owed for e in evs if e.date > cut and e.kind == EntryKind.PAY and e.entry is not None and not e.entry.in_usd), ZERO)
        credit = paid - (b.closing - booked)           # taka paid beyond the taka part
        if left > CENT and credit >= 1 and booked > 0:
            fix = (left, credit, booked / b.usd, b.due, True, b.usd)
    if fix is None and u.booked > 0:                   # not on a bill yet: taka paid ahead for dollars spent since
        credit = u.booked - state.owed
        if credit >= 1:
            fix = (u.owed, credit, u.booked / u.owed, state.next_due, False, u.owed)
    if fix is None:
        return None
    left, credit, rate, due, billed, bill_usd = fix
    taka = min(credit, left * rate)
    usd = min(left, q(taka / rate))
    srcs = _sources(card, today) if sources is None else sources
    if not srcs or usd < CENT:
        return None
    taka = q(taka)
    source = next((x for x in srcs if x.amount >= taka), None) or max(srcs, key=lambda x: x.amount)
    return UsdFix(card, usd, taka, q(rate), due, billed, source, bill_usd)


def _usd_cards(user):
    """Cards that could have one: with a dollar part, or anything recorded in dollars."""
    from django.db.models import Q

    return Card.objects.filter(Q(usd_rate__isnull=False) | Q(entries__usd__isnull=False), user=user).distinct().select_related("bank")


def fixes(user, today=None, states=None):
    """Every card of this person waiting for a dollar move, soonest first."""
    from . import services as sv

    today = today or timezone.localdate()
    if states is None:
        states = [sv.card_state(c, today) for c in _usd_cards(user)]
    out = [f for f in (fix_for(s, today) for s in states if s.usd is not None) if f]
    return sorted(out, key=lambda f: (f.due, f.card.name))


# ── Ticking it off ───────────────────────────────────────────────────────────

def apply(fix, usd=None, taka=None):
    """The bank moved it: that much of the taka payment becomes a dollar payment. `usd` / `taka`: what the bank
    actually moved, if it says (default: all of it, at the rate the dollars were spent at — no rate difference).
    Returns (the dollar payment record, dollars moved)."""
    from django.db import transaction

    from .services import _entries, usd_walk

    src = fix.source
    usd = min(fix.usd, usd) if usd else fix.usd
    with transaction.atomic():
        src = CardEntry.objects.select_for_update().get(pk=src.pk)
        owed, booked, _fx = usd_walk(fix.card, _entries(fix.card), src.date)
        given = taka
        usd = min(usd, owed) if owed > 0 else usd
        if given:
            taka = q(given)
        elif owed > 0 and usd >= owed:
            taka = q(booked)                                   # all of them: off at exactly what they took
        elif owed > 0:
            taka = q(booked * usd / owed)
        else:
            taka = q(usd * fix.rate)
        if taka >= src.amount:                                 # the whole payment was for the dollars
            if taka > src.amount:
                usd = q(src.amount * usd / taka)
                taka = src.amount
            src.usd, src.usd_rate = usd, q(taka / usd)
            src.save(update_fields=["usd", "usd_rate"])
            return src, usd
        src.amount -= taka                                     # (its fee stays with the taka part)
        src.save(update_fields=["amount"])
        part = CardEntry.objects.get(pk=src.pk)
        part.pk = None
        part.amount, part.usd, part.usd_rate, part.fee, part.fee_rate = taka, usd, q(taka / usd), ZERO, None
        part.on_statement = False
        part.save()
        return part, usd


def unapply(entry):
    """A dollar payment that was really taka (or moved by mistake): back in taka — into the taka payment it was split
    from (the same day, the same way), or on its own. What you owe in taka doesn't change."""
    from django.db import transaction

    with transaction.atomic():
        twin = (CardEntry.objects.select_for_update()
                .filter(card=entry.card, kind=EntryKind.PAY, usd__isnull=True, date=entry.date, route=entry.route,
                        wallet_id=entry.wallet_id, merchant_id=entry.merchant_id, from_card_id=entry.from_card_id)
                .exclude(pk=entry.pk).order_by("id").first())
        if twin is None:
            entry.usd = entry.usd_rate = None
            entry.save(update_fields=["usd", "usd_rate"])
            return entry
        twin.amount += entry.amount
        twin.save(update_fields=["amount"])
        entry.delete()
        return twin


# ── Reminders by email ───────────────────────────────────────────────────────

def forget(user_id):
    """A record changed: look again on the next page."""
    try:
        cache.delete(NEXT_KEY.format(user_id))
    except Exception:  # noqa: BLE001
        log.exception("dollar move check")


def wanted(request):
    """Whether this page visit should look for dollar moves to remind about — cheap: no card maths."""
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated or not user.email or request.method != "GET":
        return False
    profile = getattr(user, "profile", None)
    if profile is None or not profile.card_alerts:
        return False
    from apps.core import jobs

    if jobs.background():           # the worker looks every minute
        return False
    nxt = cache.get(NEXT_KEY.format(user.pk))
    if nxt is not None and timezone.now() < nxt:
        return False
    return cache.add(f"usdfix-lock:{user.pk}", 1, 90)           # two tabs at once: one looks


def run_all(now=None, skip_waiting=False, quiet_until=None):
    """Everyone's dollar-move reminders whose step has come (`send_card_alerts` and the background worker).
    `skip_waiting`: pass over people whose next step, remembered in the cache, hasn't come yet — only safe when
    that cache is shared with the pages (a new payment clears it there). `quiet_until`: quiet hours until then —
    only the last hour's steps go; the rest wait for the end. Returns how many emails went."""
    from django.contrib.auth import get_user_model

    moment = now or timezone.now()
    sent = 0
    for user in (get_user_model().objects.filter(is_active=True, profile__card_alerts=True, cards__isnull=False)
                 .exclude(email="").distinct()):
        if skip_waiting:
            nxt = cache.get(NEXT_KEY.format(user.pk))
            if nxt is not None and moment < nxt:
                continue
        sent += send(user, now, quiet_until=quiet_until) == "sent"
    return sent


def send(user, now=None, request=None, quiet_until=None):
    """Email a reminder for each dollar move whose next step has come (each step once). Returns "sent", "nothing"
    or "failed"; remembers when to look again. `quiet_until`: see run_all."""
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.urls import reverse
    from django.utils import translation
    from django.utils.translation import gettext as _

    from apps.accounts.models import UserProfile
    from apps.business.core.summary import site_url

    now = now or timezone.localtime()
    today = now.date()
    profile, _c = UserProfile.objects.get_or_create(user=user)
    lang = profile.language or "en"
    with translation.override(lang):
        found = fixes(user, today)
        nxt = [t for t in (f.next_step(now) for f in found) if t]
        midnight = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min))
        sent = dict(profile.card_alerts_sent or {})
        todo = [(f, f.step(now)) for f in found]
        todo = [(f, s) for f, s in todo if s and f.key(s) not in sent]
        if quiet_until is not None:
            held = [(f, s) for f, s in todo if s not in LAST_HOUR]
            todo = [(f, s) for f, s in todo if s in LAST_HOUR]
            if held:                                          # look again when the quiet hours end
                nxt.append(quiet_until)
        cache.set(NEXT_KEY.format(user.pk), min(nxt + [midnight]), 60 * 60 * 25)
        if not todo or not user.email or not profile.card_alerts:
            return "nothing"
        base = site_url(request)
        rows = [{"f": f, "step": s, "left": left_text(f.left(now), (f.due - today).days), "late": s == "late",
                 "page": base + reverse("card_detail", args=[f.card.pk]) + "#usd-fix"} for f, s in todo]
        first = rows[0]
        if first["late"]:
            subj = _("Late: %(c)s's dollar part still shows unpaid — call the bank today") % {"c": first["f"].card.name}
        else:
            subj = _("%(left)s left: call the bank to move %(t)s to %(c)s's dollar part") % {
                "left": first["left"], "t": money_text(first["f"].taka), "c": first["f"].card.name}
        ctx = {"rows": rows, "user": user, "base": base, "now": now}
        msg = EmailMultiAlternatives(subj, render_to_string("cards/email/usd_fix.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("cards/email/usd_fix.html", ctx), "text/html")
        push_words = subj, reverse("card_detail", args=[first["f"].card.pk]) + "#usd-fix"
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage must never break a page
        log.exception("dollar move reminder to user %s", user.pk)
        return "failed"
    if any(s in LAST_HOUR for _f, s in todo):                 # minutes count: on the phone too, whether the app is open or not
        from apps.notifications import push

        if push.offered():
            with translation.override(lang):
                push.send(user, push_words[0], _("Tap to see what to say to the bank."), push_words[1], tag="usd-fix", urgent=True)
    fresh = dict(UserProfile.objects.get(pk=profile.pk).card_alerts_sent or {})     # the daily warnings may have just saved theirs
    for f, s in todo:                                         # a step missed (the app wasn't opened) isn't sent later
        for k in _KEYS[:_KEYS.index(s) + 1]:
            fresh.setdefault(f.key(k), today.isoformat())
    UserProfile.objects.filter(pk=profile.pk).update(card_alerts_sent=fresh)
    return "sent"


def money_text(x):
    from apps.core.templatetags.ui import money

    return money(x)


def left_text(left, days=None):
    """"7 days", "5 h 20 min", "12 min" — how long is left. `days`: whole days to the last day (from the dates), so
    the day a week before reads "7 days"; on the last day, hours and minutes."""
    from django.utils.translation import gettext as _, ngettext

    secs = int(left.total_seconds())
    if secs <= 0:
        return _("No time")
    if days is None:
        days = secs // 86400
    if days >= 1:
        return ngettext("%(n)s day", "%(n)s days", days) % {"n": days}
    hours, rest = divmod(secs, 3600)
    mins = rest // 60
    if hours:
        return (_("%(h)s h %(m)s min") % {"h": hours, "m": mins}) if mins else (_("%(h)s h") % {"h": hours})
    return _("%(m)s min") % {"m": max(mins, 1)}


class EmailMiddleware:
    """On any page: if a dollar move's next reminder has come, email it once the page is on its way."""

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
                log.exception("dollar move check")
        return response


def _after(user, base):
    from .email import _Base

    try:
        send(user, request=_Base(base))
    except Exception:  # noqa: BLE001 — never break the page
        log.exception("dollar move reminder to user %s", user.pk)
