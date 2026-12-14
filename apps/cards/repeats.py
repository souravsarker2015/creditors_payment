"""Repeating purchases (CardRepeat): Netflix, a mobile package, the gym — charged to a card every month.

On its day each one is entered for you as a purchase, through the same form and checks as one you type (so it never
takes a card over its limit). If it can't be entered — no room on the card — it's marked as missed, and an alert asks
you to record it by hand or skip it. Until its day comes, it counts against your caps as "coming".
"""
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from .models import CardEntry, CardRepeat, EntryKind

ZERO = Decimal(0)
CATCH_UP = 12          # at most this many months entered in one go (a long time away)


def on_day(rep, year, month):
    """Its day in that month: the 31st is the last day of a shorter month."""
    return date(year, month, min(rep.day, monthrange(year, month)[1]))


def _months(first, last):
    y, m = first.year, first.month
    while (y, m) <= (last.year, last.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def due_days(rep, today):
    """The days it was due, after the last one dealt with, up to today (oldest first)."""
    first = rep.start
    if rep.last_made and rep.last_made >= first:
        first = rep.last_made + timedelta(days=1)
    if first > today:
        return []
    return [d for d in (on_day(rep, y, m) for y, m in _months(first, today)) if first <= d <= today][:CATCH_UP]


def next_day(rep, today):
    """The next day it's due, after today (or today, when not yet dealt with)."""
    start = max(rep.start, today)
    if rep.last_made and rep.last_made >= start:
        start = rep.last_made + timedelta(days=1)
    for y, m in _months(start, date(start.year + 1, start.month, 1)):
        d = on_day(rep, y, m)
        if d >= start:
            return d
    return None


def taka(rep):
    """What it comes to in taka: its amount — or its dollars at the card's rate (and the bank's fee on dollars)."""
    if rep.usd:
        rate = rep.card.usd_rate or ZERO
        fee = (rep.card.usd_fee_rate or ZERO) / 100
        return (rep.usd * rate * (1 + fee)).quantize(Decimal("0.01"))
    return rep.amount or ZERO


def entry_data(rep, on):
    """The purchase form's fields for it, due on `on`."""
    data = {"card": rep.card_id, "holder": rep.holder_id or "", "category": rep.category_id or "",
            "date": on.isoformat(), "note": rep.label, "splits": ""}
    if rep.usd:
        data.update({"currency": "usd", "usd": str(rep.usd), "usd_rate": "", "amount": "", "add_fee": "on"})
    else:
        data.update({"currency": "bdt", "amount": str(rep.amount or "")})
    return data


def due_note(rep, due):
    """The note of one entered on another day than its own: “Netflix (due 5 Dec)”."""
    from django.utils.formats import date_format

    return (_("%(name)s (due %(d)s)") % {"name": rep.label, "d": date_format(due, "j M")})[:200]


def make_one(rep, on, user, due=None):
    """Enter it for day `on` (`due`: its own day, when that's another). (entry, None) — or (None, the reason it couldn't be)."""
    from .forms import EntryForm

    data = entry_data(rep, on)
    if due and due != on:
        data["note"] = due_note(rep, due)
    form = EntryForm(data, user=user, kind=EntryKind.SPEND, instance=CardEntry(repeat=rep))
    if not form.is_valid():
        errs = [str(e) for errors in form.errors.values() for e in errors]
        return None, (errs[0] if errs else _("It didn't fit."))
    return form.save(), None


@dataclass
class Made:
    made: list           # CardEntry entered for you
    missed: list         # CardRepeat that couldn't be (missed_on is set; .why the reason, .new_miss: not said before)


def make_due(user, today):
    """Enter every repeating purchase that's due, once. Safe to call on every page: it claims each day first."""
    made, missed = [], []
    reps = (CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True, start__lte=today)
            .select_related("card", "category", "holder"))
    for rep in reps:
        for on in due_days(rep, today):
            rep.new_miss = rep.missed_on != on            # tried before and didn't fit: no new word about it
            # claim the day first (write first: two pages at once can't both enter it)
            if not CardRepeat.objects.filter(pk=rep.pk, last_made=rep.last_made).update(last_made=on, missed_on=None):
                break
            old, rep.last_made = rep.last_made, on
            entry, why = make_one(rep, on, user)
            if entry is None and on < today:      # it didn't fit on its day: the card had no room then — maybe it has now
                entry, _why = make_one(rep, today, user, due=on)
            if entry is None:
                CardRepeat.objects.filter(pk=rep.pk).update(last_made=old, missed_on=on)
                rep.last_made, rep.missed_on, rep.why = old, on, why
                missed.append(rep)
                break
            rep.missed_on = None
            made.append(entry)
    return Made(made, missed)


def coming(user, today, holder=False):
    """Repeating purchases still to come this month (not entered yet): [(CardRepeat, day)], soonest first.
    `holder`: an AddonCard — only theirs; False — everyone's."""
    reps = CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card", "category", "holder")
    if holder is not False:
        reps = reps.filter(holder=holder)
    end = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    out = []
    for rep in reps:
        if rep.missed_on:
            continue                      # waiting on you: it's in the alerts, not "coming"
        d = next_day(rep, today)
        if d is not None and today <= d < end and d >= rep.start and not (rep.last_made and rep.last_made >= d):
            out.append((rep, d))
    out.sort(key=lambda x: (x[1], x[0].name))
    return out


def coming_by_cat(user, today, holder=False):
    """{category id: taka still coming this month from repeating purchases}."""
    out = {}
    for rep, _d in coming(user, today, holder):
        out[rep.category_id] = out.get(rep.category_id, ZERO) + taka(rep)
    return out


def missed(user):
    return CardRepeat.objects.filter(card__user=user, is_active=True, missed_on__isnull=False).select_related("card")


# ── The price changed (Netflix went up) ──────────────────────────────────────

def new_price(rep, last=None):
    """The latest purchase it entered (or you recorded for it), when its amount isn't the repeat's any more; else None."""
    last = last if last is not None else rep.entries.filter(kind=EntryKind.SPEND).order_by("-date", "-id").first()
    if last is None:
        return None
    if rep.usd:
        return last if last.usd and last.usd != rep.usd else None
    return last if not last.in_usd and last.amount != rep.amount else None


def price_text(rep, last):
    from apps.core.templatetags.ui import money, usd

    fmt = usd if rep.usd else money
    return _("%(name)s is set at %(old)s a month, but the last one was %(new)s.") % {
        "name": rep.label, "old": fmt(rep.usd or rep.amount), "new": fmt(last.usd if rep.usd else last.amount)}


# ── Looks like a subscription ────────────────────────────────────────────────

HINT_MONTHS = 4        # looked back this many months (this one too)…
HINT_TIMES = 3         # …and the same note on the same card in at least this many of them
HINT_SPREAD = Decimal("1.15")      # amounts within 15% of each other


@dataclass
class Likely:
    card: object
    key: str             # the note's words (watch.norm_note), joined
    name: str            # the note as last written
    amount: Decimal      # the last amount
    day: int             # the usual day of the month
    months: int          # in how many of the months
    category_id: int = None
    holder_id: int = None
    this_month: bool = False
    usd: Decimal = None  # bought in dollars: the last one's dollars
    per_month: int = 1   # most times in one month: 3 — likely three accounts of the same thing

    @property
    def dismiss(self):
        return f"{self.card.pk}:{self.key}"

    def add_url(self, today):
        from urllib.parse import urlencode

        from django.urls import reverse

        start = (today.replace(day=28) + timedelta(days=4)).replace(day=1) if self.this_month else today
        q = {"name": self.name[:60], "card": self.card.pk, "day": self.day, "start": start.isoformat()}
        if self.usd:
            q["usd"] = f"{self.usd.normalize():f}"
        else:
            q["amount"] = f"{self.amount.normalize():f}"
        if self.category_id:
            q["category"] = self.category_id
        if self.holder_id:
            q["holder"] = self.holder_id
        return reverse("card_repeats") + "?" + urlencode(q) + "#add"


def likely(user, today, dismissed=()):
    """Purchases that look like a monthly subscription not set up yet: the same note on the same card in
    HINT_TIMES of the last HINT_MONTHS months, at about the same amount. Most months first."""
    from .watch import norm_note

    first = today.replace(day=1)
    for _i in range(HINT_MONTHS - 1):
        first = (first - timedelta(days=1)).replace(day=1)
    rows = (CardEntry.objects.filter(card__user=user, card__is_active=True, kind=EntryKind.SPEND, repeat__isnull=True,
                                     date__gte=first, date__lte=today).exclude(note="")
            .select_related("card").order_by("date", "id"))
    groups = {}
    for e in rows:
        key = " ".join(norm_note(e.note))
        if key:
            groups.setdefault((e.card_id, key), []).append(e)
    have = {(r.card_id, " ".join(norm_note(r.name))) for r in CardRepeat.objects.filter(card__user=user)}
    out = []
    for (card_id, key), es in groups.items():
        months = {(e.date.year, e.date.month) for e in es}
        if len(months) < HINT_TIMES or (card_id, key) in have or f"{card_id}:{key}" in dismissed:
            continue
        amounts = [e.amount for e in es]
        if min(amounts) <= 0 or max(amounts) > min(amounts) * HINT_SPREAD:
            continue
        days = sorted(e.date.day for e in es)
        last = es[-1]
        per = {}
        for e in es:
            per[(e.date.year, e.date.month)] = per.get((e.date.year, e.date.month), 0) + 1
        out.append(Likely(last.card, key, last.note, last.amount, days[len(days) // 2], len(months),
                          last.category_id, last.holder_id, (last.date.year, last.date.month) == (today.year, today.month),
                          last.usd if last.in_usd else None, max(per.values())))
    out.sort(key=lambda x: (-x.months, -x.amount))
    return out


# ── Popular subscriptions, more than one account, dollars ────────────────────

# One tap fills these in. Usual prices in dollars a month — the form says to put what the bill says.
AI_PRESETS = [("Claude Pro", "20"), ("Claude Max", "100"), ("ChatGPT Plus", "20"), ("ChatGPT Pro", "200"),
              ("Gemini (Google AI Pro)", "19.99")]


def key_of(name):
    from .watch import norm_note

    return " ".join(norm_note(name)) or name.strip().lower()


@dataclass
class Group:
    """One service paid for more than one account: Claude Pro × 3."""
    name: str
    reps: list

    @property
    def n(self):
        return len(self.reps)

    @property
    def usd(self):
        return sum((r.usd for r in self.reps if r.usd), ZERO)

    @property
    def all_usd(self):
        return all(r.usd for r in self.reps)

    @property
    def taka(self):
        return sum((taka(r) for r in self.reps), ZERO)

    @property
    def year(self):
        return self.taka * 12

    @property
    def accounts(self):
        return [r.account for r in self.reps if r.account]

    @property
    def unnamed(self):
        return sum(1 for r in self.reps if not r.account)


def groups(reps):
    """The services among `reps` (still paying) bought for more than one account — dearest first."""
    by = {}
    for r in reps:
        if r.is_active and r.card.is_active:
            by.setdefault(key_of(r.name), []).append(r)
    out = [Group(rs[0].name, rs) for rs in by.values() if len(rs) > 1]
    out.sort(key=lambda g: (-g.taka, g.name))
    return out


def times_left(rep, today):
    """How many more times it's charged this year, from today on (not entered yet)."""
    n = 0
    for m in range(today.month, 13):
        d = on_day(rep, today.year, m)
        if d >= today and d >= rep.start and not (rep.last_made and rep.last_made >= d):
            n += 1
    return n


@dataclass
class DollarCheck:
    month: Decimal              # dollars a month, every card
    over: list                  # [(card, dollars a month)]: more than the card's dollar limit
    quota: Decimal = None       # the yearly dollar quota (None: not set)
    left: Decimal = None        # of it, not used yet this year
    rest: Decimal = ZERO        # what repeats still take of it by 31 December
    year_need: Decimal = ZERO   # a whole year of them

    @property
    def after(self):
        return None if self.left is None else self.left - self.rest

    @property
    def short(self):
        return self.after is not None and self.after < 0

    @property
    def short_by(self):
        return -self.after if self.short else ZERO

    @property
    def quota_pct(self):
        return min(int(self.year_need * 100 / self.quota), 999) if self.quota else 0


def dollar_check(user, reps, today):
    """Dollar subscriptions against each card's dollar limit (a month's worth) and the yearly dollar quota.
    None when nothing repeats in dollars."""
    from .services import quota_state

    live = [r for r in reps if r.usd and r.is_active and r.card.is_active]
    if not live:
        return None
    per = {}
    for r in live:
        per[r.card] = per.get(r.card, ZERO) + r.usd
    over = sorted(((c, v) for c, v in per.items() if c.usd_limit and v > c.usd_limit), key=lambda t: -t[1])
    q = quota_state(user, today)
    month = sum(per.values(), ZERO)
    out = DollarCheck(month, over, year_need=month * 12)
    if q.limit:
        out.quota, out.left = q.limit, max(q.limit - q.spent, ZERO)
        out.rest = sum((r.usd * times_left(r, today) for r in live if not r.missed_on), ZERO)
    return out
