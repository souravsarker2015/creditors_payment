"""Repeating purchases (CardRepeat): Netflix, a mobile package, the gym — charged to a card every month.

On its day each one is entered for you as a purchase, through the same form and checks as one you type (so it never
takes a card over its limit). If it can't be entered — no room on the card — it's marked as missed, and an alert asks
you to record it by hand or skip it. Until its day comes, it counts against your caps as "coming".
"""
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from .models import CardEntry, CardRepeat, EntryKind

ZERO = Decimal(0)
CATCH_UP = 12          # at most this many months entered in one go (a long time away)
TRIAL_DAYS = 5         # a free trial ending: a word this many days before
STOP_DAYS = 7          # set to stop: a word to cancel it with the provider this many days before it would be charged again


def on_day(rep, year, month):
    """Its day in that month: the 31st is the last day of a shorter month."""
    return date(year, month, min(rep.day, monthrange(year, month)[1]))


def in_cycle(rep, year, month):
    """Charged that month? Every month; or every 3, 6, 12 months counted from the month of its start."""
    every = rep.every or 1
    return every == 1 or (year * 12 + month - rep.start.year * 12 - rep.start.month) % every == 0


def charged_on(rep, d):
    """Is `d` (its day in that month) one it's charged on: in its cycle, from its start, not after its stop."""
    return d >= rep.start and in_cycle(rep, d.year, d.month) and not (rep.until and d > rep.until)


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
    return [d for d in (on_day(rep, y, m) for y, m in _months(first, today)) if first <= d <= today and charged_on(rep, d)][:CATCH_UP]


def next_day(rep, today):
    """The next day it's due, after today (or today, when not yet dealt with)."""
    start = max(rep.start, today)
    if rep.last_made and rep.last_made >= start:
        start = rep.last_made + timedelta(days=1)
    for y, m in _months(start, date(start.year + 1, start.month, 1)):
        d = on_day(rep, y, m)
        if d >= start and in_cycle(rep, y, m):
            return None if rep.until and d > rep.until else d
    return None


def cutoff(rep):
    """Set to stop: the day it would be charged next, after its last one — cancel with the provider before it. Else None."""
    if not rep.until:
        return None
    first = max(rep.until + timedelta(days=1), rep.start)
    for y, m in _months(first, date(first.year + 1, first.month, 1)):
        d = on_day(rep, y, m)
        if d >= first and in_cycle(rep, y, m):
            return d
    return None


def per_month(rep, value=None):
    """What it comes to a month, spread out (a yearly ৳12,000 is ৳1,000 a month). `value`: dollars, else taka."""
    value = taka(rep) if value is None else value
    every = rep.every or 1
    return value if every == 1 else (value / every).quantize(Decimal("0.01"))


def charges_in(rep, year, month):
    """Charged in that month (by its plan — what's entered already or not)?"""
    return charged_on(rep, on_day(rep, year, month))


def next_months(today, n=12):
    return list(_months(today, date(today.year + (today.month + n - 2) // 12, (today.month + n - 2) % 12 + 1, 1)))[:n]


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
    ended: list = field(default_factory=list)    # CardRepeat set to stop, paused now: its last one is past


def end_due(user, today):
    """Paused by themselves: those set to stop whose next charge would be today or before. [CardRepeat]"""
    out = []
    for rep in CardRepeat.objects.filter(card__user=user, is_active=True, until__isnull=False, missed_on__isnull=True).select_related("card"):
        c = cutoff(rep)
        if (c is None or c <= today) and rep.until < today:
            if CardRepeat.objects.filter(pk=rep.pk, is_active=True).update(is_active=False, missed_on=None):
                out.append(rep)
    return out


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
    return Made(made, missed, end_due(user, today))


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
    """One service paid for more than one account: Claude Pro × 3 (paused ones too)."""
    name: str
    key: str
    reps: list

    @property
    def live(self):
        return [r for r in self.reps if r.is_active]

    @property
    def n(self):
        return len(self.reps)

    @property
    def n_live(self):
        return len(self.live)

    @property
    def usd(self):
        return sum((per_month(r, r.usd) for r in self.live if r.usd), ZERO)

    @property
    def all_usd(self):
        return all(r.usd for r in self.reps)

    @property
    def taka(self):
        return sum((per_month(r) for r in self.live), ZERO)

    @property
    def year(self):
        return self.taka * 12

    @property
    def chips(self):
        """(account or "", still paying) for each."""
        return [(r.account, r.is_active) for r in self.reps]

    @property
    def unnamed(self):
        return sum(1 for r in self.reps if not r.account)


def groups(reps):
    """The services among `reps` bought for more than one account (on cards in use) — dearest first."""
    by = {}
    for r in reps:
        if r.card.is_active:
            by.setdefault(key_of(r.name), []).append(r)
    out = [Group(rs[0].name, k, rs) for k, rs in by.items() if len(rs) > 1]
    out.sort(key=lambda g: (-g.taka, g.name))
    return out


def times_left(rep, today):
    """How many more times it's charged this year, from today on (not entered yet)."""
    n = 0
    for m in range(today.month, 13):
        d = on_day(rep, today.year, m)
        if d >= today and charged_on(rep, d) and not (rep.last_made and rep.last_made >= d):
            n += 1
    return n


def peak(reps, card, today, extra=None):
    """The most dollars charged to `card` in one month of the next twelve (`extra`: one more repeat on it)."""
    on = [r for r in reps if r.card_id == card.pk and r.usd] + ([extra] if extra is not None else [])
    return max((sum((r.usd for r in on if charges_in(r, y, m)), ZERO) for y, m in next_months(today)), default=ZERO)


@dataclass
class Over:
    card: object
    usd: Decimal                # the most dollars in one month on it
    move: object = None         # a repeat to move…
    to: object = None           # …to this card, which has dollar room for it


@dataclass
class DollarCheck:
    month: Decimal              # dollars a month, every card (yearly ones spread out)
    over: list                  # [Over]: more in one month than the card's dollar limit
    quota: Decimal = None       # the yearly dollar quota (None: not set)
    left: Decimal = None        # of it, not used yet this year
    rest: Decimal = ZERO        # what repeats still take of it by 31 December
    year_need: Decimal = ZERO   # the next twelve months of them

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


def _move(live, card, top, today, cards):
    """The repeat on `card` best moved to another dollar card with room, so `card` fits its dollar limit: (rep, to) or (None, None)."""
    need = top - card.usd_limit
    mine = sorted((r for r in live if r.card_id == card.pk), key=lambda r: r.usd)
    fits = []
    for r in mine:
        for to in cards:
            if to.pk != card.pk and (not to.usd_limit or peak(live, to, today, extra=_on(r, to)) <= to.usd_limit):
                fits.append((r, to))
                break
    for r, to in fits:                        # the smallest that's enough
        if r.usd >= need:
            return r, to
    return fits[-1] if fits else (None, None)


def _on(rep, card):
    """A stand-in for `rep` charged to another card (not saved)."""
    from copy import copy

    x = copy(rep)
    x.card_id = card.pk
    return x


def dollar_check(user, reps, today):
    """Dollar subscriptions against each card's dollar limit (the dearest month ahead) and the yearly dollar quota.
    None when nothing repeats in dollars."""
    from .models import Card
    from .services import quota_state

    live = [r for r in reps if r.usd and r.is_active and r.card.is_active]
    if not live:
        return None
    months = next_months(today)
    cards = {r.card_id: r.card for r in live}
    dollar_cards = [c for c in Card.objects.filter(user=user, is_active=True).order_by("id") if c.has_usd]
    over = []
    for card in cards.values():
        top = peak(live, card, today)
        if card.usd_limit and top > card.usd_limit:
            r, to = _move(live, card, top, today, dollar_cards)
            over.append(Over(card, top, r, to))
    over.sort(key=lambda o: -o.usd)
    month = sum((per_month(r, r.usd) for r in live), ZERO)
    out = DollarCheck(month, over, year_need=sum((r.usd for r in live for y, m in months if charges_in(r, y, m)), ZERO))
    q = quota_state(user, today)
    if q.limit:
        out.quota, out.left = q.limit, max(q.limit - q.spent, ZERO)
        out.rest = sum((r.usd * times_left(r, today) for r in live if not r.missed_on), ZERO)
    return out
