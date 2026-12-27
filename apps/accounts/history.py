"""The security history: every sign-in and sign-out, wrong password or PIN, change to how the account is protected, copy of
the data taken, big thing deleted, and what a trusted person did. Each person sees only their own (Account & security →
Security history).

  * add() writes one line, with the device and internet address it came from. It never stops what it reports.
  * The same wrong try from the same place within the hour is one line with a count, so someone guessing can't fill the page.
  * Kept for the admin's number of days (SecuritySettings.history_days).
  * Sign-ins from before there was a history come from the sign-in rows (SignIn), so the page isn't empty at the start.
"""
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from .models import EventKind as K
from .models import SecurityEvent, SecuritySettings, SignIn, SignInHow

log = logging.getLogger(__name__)
SAME_FOR = timedelta(hours=1)
REPEATS = {K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN, K.HELPER_SAW, K.HELPER_TRIED}

# The chips on the page: key, name, the kinds in it.
GROUPS = [
    ("in", gettext_lazy("Sign-ins"), (K.SIGN_IN,)),
    ("out", gettext_lazy("Sign-outs"), (K.SIGN_OUT, K.OUT_DEVICE, K.OUT_ALL, K.PIN_OUT)),
    ("wrong", gettext_lazy("Wrong tries"), (K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN, K.PIN_OUT)),
    ("change", gettext_lazy("Changes"), (K.PASSWORD, K.EMAIL, K.USERNAME, K.TWO_STEP_ON, K.TWO_STEP_OFF, K.TWO_STEP_APP, K.MAIL_CODES_ON, K.MAIL_CODES_OFF,
                                         K.NEW_CODES, K.TRUST_FORGOT, K.PASSKEY_ON, K.PASSKEY_OFF, K.LOCK_ON, K.LOCK_SET, K.LOCK_OFF, K.NOT_ME)),
    ("data", gettext_lazy("Data"), (K.DATA_OUT, K.DATA_IN, K.DELETED)),
    ("helper", gettext_lazy("Trusted person"), (K.HELPER_ON, K.HELPER_SET, K.HELPER_OFF, K.HELPER_ASKED, K.HELPER_YES, K.HELPER_NO, K.HELPER_SAW, K.HELPER_TRIED)),
]
ICONS = {"in": "check", "out": "arrow-right", "wrong": "alert", "change": "key", "data": "archive", "helper": "users"}
BAD = {K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN, K.PIN_OUT, K.NOT_ME}
WARN = {K.TWO_STEP_OFF, K.LOCK_OFF, K.DATA_OUT, K.DATA_IN, K.DELETED, K.HELPER_ASKED}


def _place(request, sign_in):
    """Where it was done: this browser."""
    from apps.core.ratelimit import client_ip

    if request is None or not hasattr(request, "META"):
        return {}
    agent = request.META.get("HTTP_USER_AGENT", "")[:300]
    if sign_in is None and getattr(request, "session", None) is not None:
        from .signins import DEVICE_COOKIE, SESSION_KEY

        sign_in = SignIn.objects.filter(pk=request.session.get(SESSION_KEY)).only("device").first() if request.session.get(SESSION_KEY) else None
        device = sign_in.device if sign_in else request.COOKIES.get(DEVICE_COOKIE, "")[:32]
    else:
        device = sign_in.device if sign_in else ""
    return {"ip": client_ip(request), "user_agent": agent, "device": device}


def add(request, user, kind, *, sign_in=None, **data):
    """One line in `user`'s history. An admin doing it for them is named."""
    try:
        now = timezone.now()
        who = getattr(request, "user", None)
        by = who.get_username() if who is not None and who.is_authenticated and who.pk != user.pk else ""
        place = _place(request, sign_in)
        with transaction.atomic():
            if kind in REPEATS and SecurityEvent.objects.filter(
                    pk__in=list(SecurityEvent.objects.filter(user=user, kind=kind, at__gte=now - SAME_FOR, data=data, **place).values_list("pk", flat=True)[:1])
            ).update(count=F("count") + 1, at=now):
                return
            SecurityEvent.objects.create(user=user, kind=kind, data=data, by=by, first_at=now, at=now, **place)
    except Exception:  # noqa: BLE001 — a history line is never worth a failed sign-in
        log.exception("Couldn't write %s in the history of user %s", kind, user.pk)


def keep_days():
    row = SecuritySettings.objects.filter(pk=1).only("history_days").first()
    return row.history_days if row else 365


def prune(now=None):
    return SecurityEvent.objects.filter(at__lt=(now or timezone.now()) - timedelta(days=keep_days())).delete()[0]


# ── The page ────────────────────────────────────────────────────────────────

def _group(kind):
    return next(key for key, _name, kinds in reversed(GROUPS) if kind in kinds)


def _before(user, first):
    """Sign-ins and sign-outs from before the history began, as lines of it."""
    out = []
    rows = SignIn.objects.filter(user=user, created_at__gte=timezone.now() - timedelta(days=keep_days()))
    if first:
        first -= timedelta(seconds=30)                       # that sign-in's own row is written a moment before its line
        rows = rows.filter(created_at__lt=first)
    for r in rows:
        base = {"user": user, "device": r.device, "user_agent": r.user_agent, "ip": r.ip}
        out.append(SecurityEvent(kind=K.SIGN_IN, data={"how": r.how}, at=r.created_at, first_at=r.created_at, **base))
        if r.ended_at and (first is None or r.ended_at < first):
            out.append(SecurityEvent(kind=K.SIGN_OUT, at=r.ended_at, first_at=r.ended_at, **base))
    return out


def text(e):
    """The rest of the line, in the reader's language."""
    d, kind = e.data or {}, e.kind
    parts = []
    if kind == K.SIGN_IN and d.get("how") in SignInHow.values:
        parts.append(str(SignInHow(d["how"]).label))
    if d.get("new"):
        parts.append(_("for the first time on this device"))
    if kind == K.EMAIL and d.get("to"):
        parts.append(_("to %(email)s") % {"email": d["to"]})
    if kind == K.PASSWORD and d.get("link"):
        parts.append(_("with a link from an email"))
    if kind == K.TWO_STEP_ON:
        parts.append(_("codes from an app") if d.get("by") == "app" else _("codes by email"))
    if kind == K.LOCK_SET and d.get("pin"):
        parts.append(_("a new PIN"))
    if kind in (K.DATA_OUT, K.DATA_IN):
        parts.append({"mine": _("your own records"), "all": _("everyone's records"), "work": _("tasks, notes and study"),
                      "farm": _("the farm's records")}.get(d.get("what"), ""))
    if kind == K.DELETED and d.get("what") == "trash":
        parts.append(_("everything in Recently deleted, for good"))
    if d.get("auto"):
        parts.append(_("by itself, after the days to say no"))
    if d.get("name"):
        parts.append(d["name"])
    if kind == K.OUT_ALL and d.get("n"):
        parts.append(ngettext("%(n)s device", "%(n)s devices", d["n"]) % {"n": d["n"]})
    return " · ".join(p for p in parts if p)


def lines(user, group=""):
    """Every line, newest first, ready to show. `group`: one of the chips."""
    from .signins import describe

    events = SecurityEvent.objects.filter(user=user)
    first = events.order_by("at").values_list("first_at", flat=True).first()
    rows = only(list(events) + _before(user, first), group)
    rows.sort(key=lambda e: e.at, reverse=True)
    names = dict(SignIn.objects.filter(user=user).exclude(Q(name="") | Q(device="")).order_by("created_at").values_list("device", "name"))
    for e in rows:
        e.group = _group(e.kind)
        e.icon = ICONS[e.group]
        e.tone = "critical" if e.kind in BAD else "warn" if e.kind in WARN else "good" if e.group == "in" else ""
        e.more = text(e)
        e.where = names.get(e.device) or (describe(e.user_agent) if e.user_agent else "")
        e.day = timezone.localtime(e.at).date()
    return rows


def only(rows, group):
    """The lines of one chip. No such chip: all of them."""
    kinds = next((kinds for key, _name, kinds in GROUPS if key == group), None)
    return rows if kinds is None else [e for e in rows if e.kind in kinds]


# ── One month ───────────────────────────────────────────────────────────────

def month_of(text, today):
    """"2026-12" → 1 December 2026. None for anything else, or a month that hasn't come."""
    try:
        first = date.fromisoformat(f"{text}-01") if len(text) == 7 else None
    except ValueError:
        return None
    return first if first and first <= today else None


@dataclass
class Month:
    """A month of the history in numbers: the tiles on the page, and the monthly email (safety_mail.py)."""
    start: date
    rows: list = field(default_factory=list)            # its lines, newest first

    def _of(self, *kinds):
        return [e for e in self.rows if e.kind in kinds]

    @property
    def sign_ins(self):
        return len(self._of(K.SIGN_IN))

    @property
    def new(self):
        """Sign-ins on a device never used before."""
        return [e for e in self._of(K.SIGN_IN) if (e.data or {}).get("new")]

    @property
    def wrong(self):
        return sum(e.count for e in self._of(K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN))

    @property
    def wrong_by(self):
        """[(kind's name, how many)]: passwords, codes, PINs."""
        out = [(K(k).label, sum(e.count for e in self._of(k))) for k in (K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN)]
        return [(name, n) for name, n in out if n]

    @property
    def copies(self):
        """Copies of the data taken, and backups put back."""
        return self._of(K.DATA_OUT, K.DATA_IN)

    @property
    def changes(self):
        """What was changed about the account, big deletions, and the trusted person's doings."""
        return [e for e in self.rows if e.group in ("change", "helper") or e.kind in (K.DELETED, K.PIN_OUT, K.OUT_ALL, K.OUT_DEVICE)]

    @property
    def quiet(self):
        return not (self.new or self.wrong or self.copies or self.changes)


def month(user, start, rows=None):
    """The month that begins on `start`. rows: lines(user), when the page has them already."""
    rows = lines(user) if rows is None else rows
    return Month(start, [e for e in rows if (e.day.year, e.day.month) == (start.year, start.month)])


def wrong_lately(user, days=7):
    """How many wrong tries this week, for the account page."""
    from django.db.models import Sum

    return SecurityEvent.objects.filter(user=user, kind__in=[K.WRONG_PASSWORD, K.WRONG_CODE, K.WRONG_PIN], at__gte=timezone.now() - timedelta(days=days)) \
        .aggregate(n=Sum("count"))["n"] or 0
