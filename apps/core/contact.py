"""What was said about money between you and a person: a reminder you opened for them, the day they said they'd pay, the month's
account you sent. One line each, in a table of the app the person belongs to (DebtorContact, MerchantContact, AddonContact,
MemberContact: all this abstract model), so it goes with them into backups and out with them when they're deleted.

From those lines and the payments:
  * the "Reminders and payments" card on their page (`history`): both in one list, how often you reminded since they last paid, how
    soon money usually comes after a reminder, and how many of their promises they kept;
  * the promise that still counts (`open_promises`): until its money has come, or they give another day.
A promise is about an amount: what came in after it was made is taken off. All of it there: kept, and it stops counting.
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from statistics import median

from django.db import models
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, ngettext, pgettext

ZERO = Decimal(0)
SHOWN = 5                 # lines of the history card before "Show all"


class What(models.TextChoices):
    REMINDED = "reminded", gettext_lazy("Reminded")
    PROMISED = "promised", gettext_lazy("Gave a day")
    ACCOUNT = "account", gettext_lazy("Month's account sent")


class How(models.TextChoices):
    WHATSAPP = "whatsapp", "WhatsApp"
    SMS = "sms", gettext_lazy("SMS")
    CALL = "call", gettext_lazy("Call")


class Contact(models.Model):
    """`person` is added by each app's own table (related_name="contacts")."""

    what = models.CharField(gettext_lazy("What"), max_length=10, choices=What.choices, default=What.REMINDED)
    how = models.CharField(gettext_lazy("How"), max_length=10, choices=How.choices, blank=True, default="")
    date = models.DateField(gettext_lazy("Date"), default=timezone.localdate)
    day = models.DateField(gettext_lazy("Which day"), null=True, blank=True)          # the day they promised, or the 1st of the month whose account it was
    amount = models.DecimalField(gettext_lazy("Amount"), max_digits=12, decimal_places=2, null=True, blank=True)     # what they promised
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True
        ordering = ["-date", "-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_what_display()} {self.date}"


# ── Writing ─────────────────────────────────────────────────────────────────

def remind(person, how="", today=None):
    """A reminder was opened for them: once a day for each way of sending it. The day stays on the person too (`reminded_on`: the lists)."""
    today = today or timezone.localdate()
    how = how if how in How.values else ""
    type(person).objects.filter(pk=person.pk).update(reminded_on=today)
    if not person.contacts.filter(what=What.REMINDED, date=today, how=how).exists():
        person.contacts.create(what=What.REMINDED, how=how, date=today)


def not_sent(person, today=None):
    """It wasn't sent after all: today's lines go, and "last reminded" is the time before again."""
    person.contacts.filter(what=What.REMINDED, date=today or timezone.localdate()).delete()
    recount(person)


def recount(person):
    last = person.contacts.filter(what=What.REMINDED).order_by("-date").values_list("date", flat=True).first()
    type(person).objects.filter(pk=person.pk).update(reminded_on=last)


def account_sent(person, month, how="", today=None):
    """The month's account was opened to be sent: kept once for a month, the last time it was sent."""
    person.contacts.filter(what=What.ACCOUNT, day=month).delete()
    person.contacts.create(what=What.ACCOUNT, day=month, how=how if how in How.values else "", date=today or timezone.localdate())


def no_day(person, open_now, today=None):
    """They have no day any more. One written down today was a slip of the finger: it goes. An older one stays in the history, and a line
    without a day says it doesn't count from here on. `open_now(person)`: the promise that counts, asked afresh."""
    today = today or timezone.localdate()
    now = open_now(person)
    if now and now.said == today:
        now.row.delete()
        now = open_now(person)
    if now:
        person.contacts.create(what=What.PROMISED, date=today)


# ── The promise that counts ─────────────────────────────────────────────────

@dataclass
class Promise:
    row: object
    left: Decimal                # still to come of what they promised
    today: date

    @property
    def day(self):
        return self.row.day

    @property
    def said(self):
        return self.row.date

    @property
    def days(self):
        return (self.day - self.today).days

    @property
    def over(self):
        return self.days < 0

    @property
    def is_today(self):
        return self.days == 0

    @property
    def tone(self):
        return "critical" if self.over else "warn" if self.is_today else "info"

    @property
    def words(self):
        d = date_format(self.day, "j M")
        if self.over:
            return _("Said %(d)s, it hasn't come") % {"d": d}
        return _("Said they'd pay today") if self.is_today else _("Says they'll pay %(d)s") % {"d": d}


def open_promises(contacts, payments, today=None):
    """{person id: Promise}: each one's latest promise, if some of its money is still to come. `contacts`: the lines to look in;
    `payments(ids)`: [(person id, when it was written down, amount)] of the money that came from them."""
    today = today or timezone.localdate()
    last = {}
    for row in contacts.filter(what=What.PROMISED).order_by("created_at", "pk"):
        last[row.person_id] = row
    last = {who: row for who, row in last.items() if row.day}          # no day: "they have no day now" (no_day)
    if not last:
        return {}
    got = {}
    for who, at, amount in payments(list(last)):
        if at > last[who].created_at:
            got[who] = got.get(who, ZERO) + amount
    out = {}
    for who, row in last.items():
        left = (row.amount or ZERO) - got.get(who, ZERO)
        if row.amount is None or left > 0:
            out[who] = Promise(row, left if row.amount is not None else ZERO, today)
    return out


def day_choices(today):
    """The days people usually say, for the buttons: today, tomorrow, in a week, and the 1st, 5th, 10th… that come next."""
    out = [(today, _("Today")), (today + timedelta(days=1), _("Tomorrow"))]
    seen = {d for d, _name in out}
    for n in range(2, 40):
        d = today + timedelta(days=n)
        if d not in seen and (d.day in (1, 5, 10, 15, 20, 25) or n == 7):
            out.append((d, date_format(d, "D, j M")))
        if len(out) == 8:
            break
    return out


# ── The history ─────────────────────────────────────────────────────────────

@dataclass
class Line:
    day: date
    icon: str
    tone: str
    title: str
    meta: str = ""
    amount: Decimal = None
    pk: int = None               # a line that can be taken out (a payment is changed in its own list)
    order: tuple = ()


@dataclass
class History:
    lines: list = field(default_factory=list)
    since: int = 0               # days you reminded them on since they last paid
    last_paid: date = None
    usual: int = None            # days money usually takes to come after the first reminder
    kept: int = 0
    promised: int = 0            # promises whose day has passed

    @property
    def first(self):
        return self.lines[:SHOWN]

    @property
    def rest(self):
        return self.lines[SHOWN:]

    @property
    def facts(self):
        out = []
        if self.since:
            out.append(ngettext("Reminded on %(n)s day since they last paid", "Reminded on %(n)s days since they last paid", self.since) % {"n": self.since}
                       if self.last_paid else ngettext("Reminded on %(n)s day so far", "Reminded on %(n)s days so far", self.since) % {"n": self.since})
        if self.usual is not None:
            out.append(_("Usually pays on the day you remind them") if self.usual == 0 else
                       ngettext("Usually pays %(n)s day after a reminder", "Usually pays %(n)s days after a reminder", self.usual) % {"n": self.usual})
        if self.promised:
            out.append(_("Kept their word %(k)s of %(n)s times") % {"k": self.kept, "n": self.promised})
        return out


def _payment_parts(p):
    return (*p, "")[:4]


def history(person, payments, today=None, paid_title=None, extra=()):
    """`payments`: [(day, when written down, amount, a few words)] of the money that came, oldest or newest first. `extra`: Lines of the
    app's own (what it sent by itself). `person.reminded_on` from before these lines were kept is shown too."""
    today = today or timezone.localdate()
    rows = list(person.contacts.all())
    pays = sorted((_payment_parts(p) for p in payments), key=lambda p: (p[0], p[1]))
    out = History(lines=list(extra), last_paid=pays[-1][0] if pays else None)
    out.lines += [Line(d, "arrow-down", "good", paid_title or _("They paid"), note, amount, order=(at,)) for d, at, amount, note in pays]

    days = {}
    for r in rows:
        if r.what == What.REMINDED:
            days.setdefault(r.date, []).append(r)
    old = getattr(person, "reminded_on", None)
    if old and old not in days:
        days[old] = []
    for d, same in days.items():
        ways = " · ".join(dict.fromkeys(str(r.get_how_display()) for r in reversed(same) if r.how))
        out.lines.append(Line(d, "bell", "info", _("You reminded them"), ways, pk=same[0].pk if same else None, order=(same[0].created_at,) if same else ()))
    paid_days = [p[0] for p in pays]
    out.since = sum(1 for d in days if out.last_paid is None or d > out.last_paid)
    waits, before = [], None
    for d in dict.fromkeys(paid_days):
        first = min((x for x in days if (before is None or x > before) and x <= d), default=None)
        if first:
            waits.append((d - first).days)
        before = d
    if len(waits) >= 2:
        out.usual = round(median(waits))

    promises = sorted((r for r in rows if r.what == What.PROMISED), key=lambda r: (r.created_at, r.pk))
    for r, after in zip(promises, [*promises[1:], None]):
        if not r.day:
            continue
        came = [p for p in pays if p[1] > r.created_at and (after is None or p[1] <= after.created_at)]
        whole = r.amount or Decimal("0.01")
        in_time, all_of_it = sum((p[2] for p in came if p[0] <= r.day), ZERO) >= whole, sum((p[2] for p in came), ZERO) >= whole
        if in_time:
            state, tone = pgettext("a promise", "kept"), "good"
        elif all_of_it:
            state, tone = pgettext("a promise", "came late"), "warn"
        elif after is not None and after.date <= r.day:
            state, tone = pgettext("a promise", "then gave another day") if after.day else pgettext("a promise", "doesn't count any more"), "muted"
        elif r.day < today:
            state, tone = pgettext("a promise", "it didn't come"), "critical"
        else:
            state, tone = pgettext("a promise", "waiting"), "info"
        if in_time or r.day < today and not (after is not None and after.date <= r.day):
            out.promised += 1
            out.kept += in_time
        out.lines.append(Line(r.date, "calendar", tone, _("Said they'd pay on %(d)s") % {"d": date_format(r.day, "j M")}, state, r.amount, r.pk, (r.created_at,)))
    for r in rows:
        if r.what == What.ACCOUNT and r.day:
            out.lines.append(Line(r.date, "note", "info", _("You sent the account of %(m)s") % {"m": date_format(r.day, "F Y")},
                                  str(r.get_how_display()) if r.how else "", pk=r.pk, order=(r.created_at,)))
    start = timezone.make_aware(datetime(1970, 1, 1))
    out.lines.sort(key=lambda x: (x.day, x.order[0] if x.order and x.order[0] else start), reverse=True)
    return out
