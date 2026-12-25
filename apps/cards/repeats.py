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
    return to_taka(rep, rep.usd) if rep.usd else rep.amount or ZERO


def to_taka(rep, value):
    """Its own money (dollars, when it's in dollars) in taka, with the bank's fee on dollars."""
    if not rep.usd:
        return value
    rate = rep.card.usd_rate or ZERO
    fee = (rep.card.usd_fee_rate or ZERO) / 100
    return (value * rate * (1 + fee)).quantize(Decimal("0.01"))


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

    if rep.card.lost_on and on >= rep.card.lost_on:
        return None, _("the card is blocked until the new one comes")
    data = entry_data(rep, on)
    if due and due != on:
        data["note"] = due_note(rep, due)
    form = EntryForm(data, user=user, kind=EntryKind.SPEND, instance=CardEntry(repeat=rep))
    if not form.is_valid():
        errs = [str(e) for errors in form.errors.values() for e in errors]
        return None, (errs[0] if errs else _("It didn't fit."))
    from .guard import OverLimit, within

    try:
        with within([rep.card_id], on):          # the worker and a page (or two pages) at once: only what still fits
            entry = form.save()
            share_entry(entry)
    except OverLimit as err:
        return None, str(err)
    return entry, None


# ── A family plan: each family member's part (equal, or by percentage) ────────

HUNDRED = Decimal(100)
CENT = Decimal("0.01")


@dataclass
class Part:
    """One person's part of a family plan: a family member (`addon`), or you (None)."""
    addon: object
    pct: Decimal           # of each charge (an equal part of three: 33.33…)

    def of(self, amount):
        return (amount * self.pct / HUNDRED).quantize(CENT)

    @property
    def pct_text(self):
        """“50”, “33.3”: for the page."""
        return f"{self.pct.quantize(Decimal('0.1')).normalize():f}"


def share_plan(rep):
    """Who pays what part of each charge: [Part] — the family members it's shared with, then you (when you pay a part).
    Their percentages (RepeatPart) when set, else equal parts. [] when it isn't shared — or a family member uses it
    (“Who uses it?”): then it's all on their statement already."""
    if rep.holder_id:
        return []
    who = list(rep.share_with.all())
    if not who:
        return []
    pct = {p.addon_id: p.percent for p in rep.parts.all()}
    if pct:
        out = [Part(a, pct[a.pk]) for a in who if pct.get(a.pk)]
        rest = HUNDRED - sum((p.pct for p in out), ZERO)
        return out + ([Part(None, rest)] if rest > 0 else [])
    n = len(who) + (1 if rep.share_me else 0)
    return [Part(a, HUNDRED / n) for a in who] + ([Part(None, HUNDRED / n)] if rep.share_me else [])


def by_pct(rep):
    """Split by percentage (not equal parts)?"""
    return any(True for _p in rep.parts.all())


def share_amounts(rep, amount):
    """[(Part, amount)] of one charge: yours is what's left after theirs (so the parts add up to it exactly)."""
    plan = share_plan(rep)
    theirs = [(p, p.of(amount)) for p in plan if p.addon is not None]
    mine = [(p, amount - sum((a for _p, a in theirs), ZERO)) for p in plan if p.addon is None]
    return theirs + mine


def share_entry(entry):
    """A purchase of a family plan: each family member's part (CardShare), made anew (its amount may have changed)."""
    from .models import CardShare

    entry.shares.all().delete()
    rep = entry.repeat
    if rep is None or entry.kind != EntryKind.SPEND:
        return []
    parts = [(p, a) for p, a in share_amounts(rep, entry.amount) if p.addon is not None]
    return CardShare.objects.bulk_create([CardShare(entry=entry, addon=p.addon, amount=a) for p, a in parts])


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
    reps = (CardRepeat.objects.filter(card__user=user, card__is_active=True, card__lost_on__isnull=True, is_active=True)
            .select_related("card", "category", "holder"))                       # a blocked card can't be charged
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
    fee_year: Decimal = ZERO    # the bank's fee on them over the next twelve months, in taka
    fee_card: object = None     # a dollar card with a lower fee…
    fee_save: Decimal = ZERO    # …and what moving them all there would save in a year, in taka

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

    def fee(card):
        return card.usd_fee_rate or ZERO

    def fees(r, rate):        # its fee over the next twelve months at `rate` %, in taka at its card's rate
        n = sum(1 for y, m in months if charges_in(r, y, m))
        return r.usd * n * (r.card.usd_rate or ZERO) * rate / 100

    out.fee_year = sum((fees(r, fee(r.card)) for r in live), ZERO).quantize(Decimal("1"))
    best = min(dollar_cards, key=fee, default=None)
    if best is not None:
        save = sum((fees(r, fee(r.card) - fee(best)) for r in live if fee(r.card) > fee(best)), ZERO).quantize(Decimal("1"))
        if save > 0:
            out.fee_card, out.fee_save = best, save
    q = quota_state(user, today)
    if q.limit:
        out.quota, out.left = q.limit, max(q.limit - q.spent, ZERO)
        out.rest = sum((r.usd * times_left(r, today) for r in live if not r.missed_on), ZERO)
    return out


# ── Pay yearly and save ──────────────────────────────────────────────────────

@dataclass
class Saving:
    """A monthly plan that costs more over a year than its yearly price."""
    rep: object
    now: Decimal           # a year of it as it's paid now (dollars, when in dollars)
    offer: Decimal         # the yearly price
    from_other: bool       # the price is another account's yearly plan of the same thing

    @property
    def save(self):
        return self.now - self.offer

    @property
    def save_taka(self):
        return to_taka(self.rep, self.save)

    @property
    def pct(self):
        return int(self.save * 100 / self.now) if self.now else 0


def yearly_offer(rep, reps):
    """(the yearly price, from another account?) — its own, or what another account of it pays yearly. (None, False)."""
    if rep.yearly_price:
        return rep.yearly_price, False
    k = key_of(rep.name)
    for r in reps:
        if r.pk != rep.pk and r.every == 12 and key_of(r.name) == k and bool(r.usd) == bool(rep.usd) and (r.usd or r.amount):
            return r.usd or r.amount, True
    return None, False


def savings(reps):
    """Plans still paying monthly (or every 3 or 6 months) that a yearly price beats — most saved first."""
    out = []
    for r in reps:
        if not r.is_active or not r.card.is_active or r.every == 12:
            continue
        offer, other = yearly_offer(r, reps)
        now = (r.usd or r.amount or ZERO) * (12 // (r.every or 1))
        if offer and now > offer:
            out.append(Saving(r, now, offer, other))
    out.sort(key=lambda x: -x.save_taka)
    return out


# ── Still using these? (once a quarter) ──────────────────────────────────────

CHECK_DAYS = 91


def to_check(reps, today):
    """Repeating purchases not looked at for a quarter: still using them? Dearest first."""
    out = []
    for r in reps:
        if not r.is_active or not r.card.is_active or (r.trial_until and r.trial_until >= today):
            continue
        since = r.checked_on or max(r.start, r.created_at.date())
        if (today - since).days >= CHECK_DAYS:
            out.append(r)
    out.sort(key=lambda r: -per_month(r))
    return out


# ── The month, day by day ────────────────────────────────────────────────────

LATE_DAYS = 7          # charged this close before a bill's last day: little time to pay


@dataclass
class CalCharge:
    rep: object
    on: date
    taka: Decimal
    pay_by: date           # the pay-by date of the bill it lands on
    days: int              # days from the charge to that
    done: bool             # entered already

    @property
    def short(self):
        return self.days < 30


@dataclass
class CalDay:
    on: date
    charges: list
    bills: list            # cards whose bill is made this day
    in_month: bool
    today: bool

    @property
    def total(self):
        return sum((c.taka for c in self.charges), ZERO)

    @property
    def weekend(self):
        return self.on.weekday() in (4, 5)          # Friday, Saturday


@dataclass
class CalTip:
    """Charges in the last days before a card's bill closes: little time to pay. From the day after, much more."""
    card: object
    charges: list
    closes: date           # the bill's last day
    days_now: int          # about how long to pay them now (the least)
    days_after: int        # charged the day after the bill's last day

    @property
    def total(self):
        return sum((c.taka for c in self.charges), ZERO)


@dataclass
class MonthPlan:
    month: date
    weeks: list            # [[CalDay × 7]]
    days: list             # CalDay with charges or a bill, in order
    tips: list
    prev: date = None
    next: date = None

    @property
    def charges(self):
        return [c for d in self.days for c in d.charges]

    @property
    def total(self):
        return sum((c.taka for c in self.charges), ZERO)

    @property
    def busiest(self):
        d = max(self.days, key=lambda d: d.total, default=None)
        return d if d is not None and len(d.charges) > 1 else None


def month_plan(user, month, today):
    """What repeating purchases are charged on which day of `month` (its 1st), with each card's bill day — and where
    they bunch up just before a bill closes."""
    import calendar

    from . import services as sv
    from .models import Card

    y, m = month.year, month.month
    reps = list(CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card", "category", "holder"))
    cards = list(Card.objects.filter(user=user, is_active=True))
    by_day = {}
    for r in reps:
        d = on_day(r, y, m)
        if not charged_on(r, d):
            continue
        bill = sv.bill_for(r.card, d)
        pay_by = sv.due_for(r.card, bill)
        by_day.setdefault(d, []).append(CalCharge(r, d, taka(r), pay_by, (pay_by - d).days, bool(r.last_made and r.last_made >= d)))
    bills = {}
    for c in cards:
        bills.setdefault(sv.bill_on(c, y, m), []).append(c)
    weeks = []
    for week in calendar.Calendar(firstweekday=6).monthdatescalendar(y, m):
        weeks.append([CalDay(d, sorted(by_day.get(d, []), key=lambda c: -c.taka) if d.month == m else [],
                             bills.get(d, []) if d.month == m else [], d.month == m, d == today) for d in week])
    days = [d for w in weeks for d in w if d.in_month and (d.charges or d.bills)]
    tips = []
    for c in cards:
        late = [x for d in days for x in d.charges if x.rep.card_id == c.pk and 0 <= (sv.cutoff(c, sv.bill_for(c, x.on)) - x.on).days < LATE_DAYS]
        if late:
            closes = sv.cutoff(c, sv.bill_for(c, late[0].on))
            after = closes + timedelta(days=1)
            tips.append(CalTip(c, late, closes, min(x.days for x in late), (sv.due_for(c, sv.bill_for(c, after)) - after).days))
    prev = (month - timedelta(days=1)).replace(day=1)
    nxt = (month + timedelta(days=32)).replace(day=1)
    return MonthPlan(month, weeks, days, tips, prev if month_ok(prev, today) else None, nxt if month_ok(nxt, today) else None)


def month_ok(month, today):
    """A month the calendar shows: eleven back to twelve ahead."""
    n = (month.year - today.year) * 12 + month.month - today.month
    return -11 <= n <= 12


# ── Its price over the past year ─────────────────────────────────────────────

@dataclass
class PriceStep:
    price: Decimal         # its own money (dollars, when it's in dollars)
    on: date               # the first charge at this price


@dataclass
class PriceHistory:
    rep: object
    steps: list            # PriceStep, oldest first — at least two, each a different price

    @property
    def first(self):
        return self.steps[0].price

    @property
    def last(self):
        return self.steps[-1].price

    @property
    def change(self):
        return self.last - self.first

    @property
    def up(self):
        return self.change > 0

    @property
    def pct(self):
        return int((abs(self.change) / self.first * 100).quantize(Decimal(1))) if self.first else 0

    @property
    def year_more(self):
        """What the change comes to over a year, in taka (less, when it went down)."""
        return to_taka(self.rep, self.change) * 12 / (self.rep.every or 1)


def price_history(rep, entries, today):
    """How its price changed over the past year, from what was entered for it (the one before the year gives where it
    started). None when it stayed the same. `entries`: its purchases, oldest first."""
    since = today - timedelta(days=365)
    rows = []
    for e in entries:
        if e.kind != EntryKind.SPEND or e.date < rep.start or e.date > today:     # (a new start — a switch to yearly — starts afresh)
            continue
        if bool(rep.usd) != e.in_usd:
            continue                                       # put in the other money: no price to compare
        rows.append((e.date, e.usd if rep.usd else e.amount))
    before = [x for x in rows if x[0] < since]
    rows = before[-1:] + [x for x in rows if x[0] >= since]
    steps = []
    for d, price in rows:
        if not steps or steps[-1].price != price:
            steps.append(PriceStep(price, d))
    return PriceHistory(rep, steps) if len(steps) > 1 else None


def price_histories(reps, today):
    """{repeat id: PriceHistory} for those whose price changed over the past year."""
    by_rep = {}
    since = today - timedelta(days=400)
    for e in (CardEntry.objects.filter(repeat__in=[r.pk for r in reps], kind=EntryKind.SPEND, date__gte=since)
              .only("id", "repeat_id", "kind", "date", "amount", "usd", "usd_rate").order_by("date", "id")):
        by_rep.setdefault(e.repeat_id, []).append(e)
    out = {}
    for r in reps:
        h = price_history(r, by_rep.get(r.pk, []), today)
        if h:
            out[r.pk] = h
    return out


# ── Where to cancel it ───────────────────────────────────────────────────────

# A known service's own page to cancel or manage it (checked December 2026). Matched on the words of its name.
CANCEL_LINKS = [
    (("netflix",), "https://www.netflix.com/cancelplan"),
    (("youtube",), "https://www.youtube.com/paid_memberships"),
    (("spotify",), "https://support.spotify.com/article/cancel-premium/"),
    (("claude",), "https://claude.ai/settings/billing"),
    (("chatgpt", "openai"), "https://help.openai.com/en/articles/7232927-how-do-i-cancel-my-chatgpt-plus-subscription"),
    (("gemini", "google ai", "google one"), "https://support.google.com/gemini/answer/14517446"),
    (("microsoft 365", "office 365"), "https://account.microsoft.com/services"),
    (("github",), "https://github.com/settings/copilot"),
    (("canva",), "https://www.canva.com/settings/billing-and-plans"),
    (("adobe", "photoshop", "lightroom", "acrobat"), "https://account.adobe.com/plans"),
    (("dropbox",), "https://www.dropbox.com/account/plan"),
    (("zoom",), "https://zoom.us/billing"),
    (("linkedin",), "https://www.linkedin.com/premium/manage/"),
    (("icloud", "apple"), "https://support.apple.com/en-us/118428"),
    (("google play",), "https://play.google.com/store/account/subscriptions"),
]
# Bought in the phone's app store: cancelled there, not with the service
STORE_LINKS = [("Google Play", "https://play.google.com/store/account/subscriptions"), ("Apple", "https://support.apple.com/en-us/118428")]


def known_link(name):
    words = f" {key_of(name or '')} "
    for keys, url in CANCEL_LINKS:
        if any(f" {k} " in words for k in keys):
            return url
    return ""


def cancel_link(rep):
    """Where to cancel it: the page you saved — or a known service's own page. "" when neither."""
    return rep.manage_url or known_link(rep.name)


# ── Who they're for: a year of subscriptions, person by person ───────────────

@dataclass
class PersonCost:
    addon: object          # a family member (AddonCard) — or you (None)
    items: list            # [(CardRepeat, their part of a year in taka, percent or None (all of it))], most first
    bar: int = 0           # % of the one who pays most (for the bar)

    @property
    def year(self):
        return sum((a for _r, a, _p in self.items), ZERO)

    @property
    def month(self):
        return (self.year / 12).quantize(CENT)

    @property
    def key(self):
        return f"p-{self.addon.pk}" if self.addon else "p-me"


def per_person(reps):
    """What each person's subscriptions cost a year — theirs (“Who uses it?”) and their parts of family plans. You
    first, then the rest, most first. Those still paid only, on cards in use."""
    people = {}
    for r in reps:
        if not r.is_active or not r.card.is_active:
            continue
        year = per_month(r) * 12
        if r.holder_id:
            parts = [(r.holder, year, None)]
        else:
            split = share_amounts(r, year)
            parts = [(p.addon, a, p.pct) for p, a in split] if split else [(None, year, None)]
        for who, amount, pct in parts:
            key = who.pk if who else None
            people.setdefault(key, PersonCost(who, [])).items.append((r, amount, pct))
    out = list(people.values())
    for p in out:
        p.items.sort(key=lambda x: -x[1])
    out.sort(key=lambda p: (p.addon is not None, -p.year))
    top = max((p.year for p in out), default=ZERO)
    for p in out:
        p.bar = int(p.year / top * 100) if top > 0 else 0
    return out


# ── For the phone's calendar ─────────────────────────────────────────────────

def coming_charges(user, today, months=12):
    """Every charge of the next `months` months, not entered yet: [(CardRepeat, day)], soonest first. Paused ones,
    missed ones (waiting on you), those on a blocked card and those after their stop date aren't."""
    reps = (CardRepeat.objects.filter(card__user=user, card__is_active=True, card__lost_on__isnull=True, is_active=True, missed_on__isnull=True)
            .select_related("card"))
    out = []
    for r in reps:
        for y, m in next_months(today, months + 1):
            d = on_day(r, y, m)
            if today <= d < today + timedelta(days=months * 365 // 12) and charged_on(r, d) and not (r.last_made and r.last_made >= d):
                out.append((r, d))
    out.sort(key=lambda x: (x[1], x[0].name))
    return out


# ── More time to pay: charged just after a bill closes ───────────────────────

DAY_GAIN = 14          # suggest a new charge day when it gives at least this many more days to pay…
SHORT_PAY = 30         # …to one with less than this many days to pay now (charged in a bill's last days)


def pay_days(card, d):
    """Days from a charge on `d` to the pay-by date of the bill it lands on."""
    from . import services as sv

    return (sv.due_for(card, sv.bill_for(card, d)) - d).days


def best_date(card, d):
    """In the month of `d`: the day after its bill closes — a charge then has the most time to pay. Kept to the 28th
    at most (every month has it): else the 1st of the month after."""
    from . import services as sv

    first = sv.cutoff(card, sv.bill_on(card, d.year, d.month)) + timedelta(days=1)
    return first if first.day <= 28 else (first.replace(day=28) + timedelta(days=4)).replace(day=1)


@dataclass
class DayTip:
    rep: object
    on: date               # its next charge
    days_now: int          # time to pay it now
    day: int               # the better day of the month
    days_then: int         # time to pay on that day

    @property
    def gain(self):
        return self.days_then - self.days_now


def better_days(reps, today):
    """Repeating purchases charged just before a bill closes, that would get far more time to pay a few days later —
    if the provider lets you change the billing date. [DayTip], most gained first."""
    out = []
    for r in reps:
        if not r.is_active or not r.card.is_active or r.day_fixed or r.missed_on or (r.trial_until and r.trial_until >= today):
            continue
        on = next_day(r, today)
        if on is None:
            continue
        b = best_date(r.card, on)
        if b.day == r.day:
            continue
        tip = DayTip(r, on, pay_days(r.card, on), b.day, pay_days(r.card, b))
        if tip.days_now < SHORT_PAY and tip.gain >= DAY_GAIN:
            out.append(tip)
    out.sort(key=lambda t: (-t.gain, -taka(t.rep)))
    return out


def move_day(rep, day, today):
    """You changed its billing date with the provider: from now on it's charged on `day` — first on the first such day
    after today (the provider sorts out the days between)."""
    rep.day = day
    rep.last_made = max(rep.last_made or today, today)
    rep.day_fixed = False
    rep.save(update_fields=["day", "last_made", "day_fixed"])
    return next_day(rep, today + timedelta(days=1))


# ── Paid every six months or yearly: renews soon ─────────────────────────────

RENEW_DAYS = 14


def renewals(reps, today):
    """Paid every 6 or 12 months, charged again within RENEW_DAYS: [(CardRepeat, day)], soonest first. Not those on a
    free trial or set to stop before then (they have their own word)."""
    out = []
    for r in reps:
        if not r.is_active or not r.card.is_active or r.card.lost_on or (r.every or 1) < 6 or r.missed_on or (r.trial_until and r.trial_until >= today):
            continue
        on = next_day(r, today)
        if on is not None and (on - today).days <= RENEW_DAYS and not (r.until and r.until < on):
            out.append((r, on))
    out.sort(key=lambda x: x[1])
    return out


def unseen(reps, today):
    """Entered here every month, but not among the ones you ticked on the bank's last two statements you went through:
    [(CardRepeat, [bill day, the newest first])]. A bill counts as gone through when anything on it was ticked."""
    from . import services as sv

    out, cards = [], {}
    for r in reps:
        if not r.is_active or not r.card.is_active or (r.every or 1) != 1 or on_hold(r, today):
            continue
        if r.card_id not in cards:
            c, day, bills = r.card, sv.last_bill(r.card, today), []
            for _n in range(4):
                rows = on_bill(c, *sv.covers(c, day))
                if any(e.on_statement for e in rows):
                    bills.append((day, rows))
                day = sv.bill_before(c, day)
            cards[r.card_id] = bills[:2]
        bills = cards[r.card_id]
        mine = [[e for e in rows if e.repeat_id == r.pk] for _day, rows in bills]
        if len(bills) == 2 and all(m and not any(e.on_statement for e in m) for m in mine):
            out.append((r, [day for day, _rows in bills]))
    return out


# ── Family plans: does each one still use it? (they say so from a link) ──────

ASK_DAYS = 91          # a "yes" older than this: ask again
ASK_SALT = "cards.family-plans"
ASK_LINK_DAYS = 120    # how long the link you send works


def ask_token(addon):
    from django.core import signing

    return signing.dumps(addon.pk, salt=ASK_SALT)


def addon_from(token):
    """The family member a link was made for — None when it's wrong, too old, or their card is gone."""
    from django.core import signing

    from .models import AddonCard

    try:
        pk = signing.loads(token, salt=ASK_SALT, max_age=timedelta(days=ASK_LINK_DAYS))
    except (signing.BadSignature, ValueError, TypeError):
        return None
    return AddonCard.objects.filter(pk=pk, is_active=True, card__is_active=True).select_related("card").first()


def plans_of(addon):
    """The family plans a family member pays a part of, in use: [(CardRepeat, their part a month in taka)]."""
    out = []
    for r in (CardRepeat.objects.filter(share_with=addon, is_active=True, card__is_active=True).select_related("card")
              .prefetch_related("share_with", "parts").order_by("name", "id")):
        part = next((a for p, a in share_amounts(r, per_month(r)) if p.addon and p.addon.pk == addon.pk), None)
        if part is not None:
            out.append((r, part))
    return out


def answer(rep, addon, uses, today):
    """Keep a family member's answer (the latest only). Written first, no read before (SQLite)."""
    from django.db import IntegrityError

    from .models import PlanAnswer

    if not PlanAnswer.objects.filter(repeat=rep, addon=addon).update(uses=uses, on=today):
        try:
            PlanAnswer.objects.create(repeat=rep, addon=addon, uses=uses, on=today)
        except IntegrityError:                     # sent twice at once: the other one is in
            PlanAnswer.objects.filter(repeat=rep, addon=addon).update(uses=uses, on=today)


def ask_text(addon, plans, url):
    from django.utils.translation import ngettext

    return ngettext("Hi %(name)s! Do you still use %(plans)s? It's a family plan we share. Tap to say yes or no: %(url)s",
                    "Hi %(name)s! Do you still use %(plans)s? They're family plans we share. Tap to say yes or no for each: %(url)s",
                    len(plans)) % {"name": addon.name, "plans": ", ".join(r.label for r, _a in plans), "url": url}


@dataclass
class Member:
    addon: object
    answer: object = None  # PlanAnswer or None
    today: date = None

    @property
    def state(self):
        """"yes" (said so lately) · "no" · "ask" (never asked, or long ago)."""
        a = self.answer
        if a is not None and not a.uses:
            return "no"
        if a is not None and (self.today - a.on).days <= ASK_DAYS:
            return "yes"
        return "ask"


@dataclass
class PlanRow:
    rep: object
    members: list          # Member

    @property
    def noes(self):
        return [m for m in self.members if m.state == "no"]

    @property
    def stale(self):
        """No one has said lately that they still use it."""
        return not any(m.state == "yes" for m in self.members)


def family_plans(reps, today):
    """Every family plan in use, with what each family member last said. [PlanRow] — those someone left first."""
    from .models import PlanAnswer

    rows = []
    for r in reps:
        if not r.is_active or not r.card.is_active:
            continue
        who = [p.addon for p in share_plan(r) if p.addon is not None]
        if who:
            rows.append(PlanRow(r, [Member(a, None, today) for a in who]))
    if not rows:
        return []
    got = {(x.repeat_id, x.addon_id): x for x in PlanAnswer.objects.filter(repeat__in=[row.rep.pk for row in rows])}
    for row in rows:
        for m in row.members:
            m.answer = got.get((row.rep.pk, m.addon.pk))
    rows.sort(key=lambda row: (not row.noes, not row.stale, row.rep.name))
    return rows


# ── A break: "Pause for 2 months", back on by itself ─────────────────────────

HOLD_MONTHS = (1, 2, 3, 6)
BACK_DAYS = 5          # a word this many days before a break ends


def upcoming(rep, first, n):
    """Its next `n` charge days from `first` on (by its plan — whatever's entered), fewer when it stops before."""
    out = []
    for y, m in _months(first, date(first.year + n * (rep.every or 1) // 12 + 2, 1, 1)):
        d = on_day(rep, y, m)
        if d >= first and charged_on(rep, d):
            out.append(d)
            if len(out) == n:
                break
        elif rep.until and d > rep.until:
            break
    return out


def hold_plan(rep, today, months):
    """A break of `months` charges: ([the days skipped], the first one charged again) — None when it can't (not
    monthly, missed, or it stops before then)."""
    if (rep.every or 1) != 1 or rep.missed_on or not rep.is_active:
        return None
    first = next_day(rep, today)
    if first is None:
        return None
    days = upcoming(rep, first, months + 1)
    return (days[:months], days[months]) if len(days) == months + 1 else None


def hold(rep, today, months):
    """Put it on a break: the next `months` charges aren't entered; it's back on by itself after. (skipped, back) or None."""
    plan = hold_plan(rep, today, months)
    if plan is None:
        return None
    skip, back = plan
    rep.last_made, rep.hold_until = skip[-1], back
    rep.save(update_fields=["last_made", "hold_until"])
    return plan


def end_hold(rep, today):
    """Back from a break now: entered again from its next day (what was skipped stays skipped)."""
    if rep.last_made and rep.last_made >= today:
        rep.last_made = today - timedelta(days=1)
    rep.hold_until = None
    rep.save(update_fields=["last_made", "hold_until"])
    return next_day(rep, today)


def on_hold(rep, today):
    return bool(rep.is_active and rep.hold_until and rep.hold_until > today and rep.last_made and rep.last_made < rep.hold_until)


# ── Free trials, all in one place ────────────────────────────────────────────

@dataclass
class Trial:
    rep: object
    ends: date
    days: int              # days left
    length: int            # days from when it was added to its end (for the bar)

    @property
    def soon(self):
        return self.days <= TRIAL_DAYS

    @property
    def pct(self):
        """How much of the trial is gone, for the bar."""
        return 100 if self.length <= 0 else max(0, min(100, int((self.length - self.days) * 100 / self.length)))


def trials(reps, today):
    """Every free trial still running: [Trial], the one that ends first first."""
    out = []
    for r in reps:
        if r.is_active and r.card.is_active and r.trial_until and r.trial_until >= today:
            added = r.created_at.date() if getattr(r, "created_at", None) else today
            out.append(Trial(r, r.trial_until, (r.trial_until - today).days, (r.trial_until - added).days))
    out.sort(key=lambda t: (t.ends, t.rep.name))
    return out


# ── On a bill: was each one charged? ─────────────────────────────────────────

def on_bill(card, first, end):
    """The repeating purchases entered on a card between `first` and `end` (a bill's days), to tick off against the
    bank's statement. [CardEntry], by day."""
    return list(CardEntry.objects.filter(card=card, kind=EntryKind.SPEND, repeat__isnull=False, date__gte=first, date__lte=end)
                .select_related("repeat", "category").order_by("date", "id"))


# ── Still to come before a bill closes: on its bill day too ──────────────────

@dataclass
class Coming:
    """A repeating purchase the bank charges before the card's next bill closes."""
    rep: CardRepeat
    day: date
    amount: Decimal                # in taka (dollars at the card's rate, with the bank's fee)

    @property
    def name(self):
        return self.rep.label


def before_bill(card, today, end, reps=None, n=3):
    """The repeating purchases still to be charged on `card` from `today` to `end` (the last day of its next bill), not
    entered yet: [Coming], soonest first. Missed ones (waiting on you) and paused ones aren't counted. `reps`: the card's
    repeating purchases, when read already."""
    if not card.is_active or card.lost_on or end is None or end < today:         # blocked: nothing can be charged on it
        return []
    reps = list(card.repeats.filter(is_active=True)) if reps is None else reps
    out = []
    for r in reps:
        if not r.is_active or r.missed_on or r.card_id != card.pk:
            continue
        r.card = card                                     # its rate and fee, without reading the card again
        for d in upcoming(r, today, n):
            if d > end:
                break
            if r.last_made and r.last_made >= d:
                continue                                  # entered already (or skipped on a break): it's in what's owed
            a = taka(r)
            if a > 0:
                out.append(Coming(r, d, a))
    out.sort(key=lambda x: (x.day, x.rep.name))
    return out


# ── Month by month: what subscriptions took, and the dollars on each card ────

CHART_MONTHS, CHART_LINES = 12, 6


def by_month(user, today):
    """The last 12 calendar months, two ways: {"subs": Series (taka, by subscription), "usd": Series (dollars, by card)} — each a list of
    months {start, total, pct, lines: [(name, amount)]}, or left out with nothing in it. For the chart on the subscriptions page."""
    from django.db.models import Sum
    from django.db.models.functions import TruncMonth

    first = date(today.year - 1, today.month, 1) + timedelta(days=31)
    first = first.replace(day=1)
    months = [date(first.year + (first.month - 1 + i) // 12, (first.month - 1 + i) % 12 + 1, 1) for i in range(CHART_MONTHS)]
    rows = CardEntry.objects.filter(card__user=user, date__gte=first, date__lte=today).annotate(m=TruncMonth("date")).order_by()
    subs, usd = {}, {}
    for m, name, a in (rows.filter(repeat__isnull=False, kind=EntryKind.SPEND).values("m", "repeat__name").annotate(a=Sum("amount"))
                       .values_list("m", "repeat__name", "a")):
        subs.setdefault(m, {})[name] = a
    for m, name, kind, a in (rows.filter(usd__isnull=False, kind__in=(EntryKind.SPEND, EntryKind.CHARGE, EntryKind.REFUND))
                             .values("m", "card__name", "kind").annotate(a=Sum("usd")).values_list("m", "card__name", "kind", "a")):
        per = usd.setdefault(m, {})
        per[name] = per.get(name, ZERO) + (-a if kind == EntryKind.REFUND else a)

    def series(found):
        if not any(v > 0 for per in found.values() for v in per.values()):
            return None
        totals = [max(sum(found.get(m, {}).values(), ZERO), ZERO) for m in months]
        top, out = max(totals), []
        for m, total in zip(months, totals):
            lines = sorted(((n, a) for n, a in found.get(m, {}).items() if a), key=lambda t: -t[1])
            if len(lines) > CHART_LINES:
                lines = lines[:CHART_LINES - 1] + [(_("Others"), sum((a for _n, a in lines[CHART_LINES - 1:]), ZERO))]
            out.append({"start": m, "total": total, "pct": int(total * 100 / top) if top else 0, "lines": lines})
        return out

    return {k: s for k, s in (("subs", series(subs)), ("usd", series(usd))) if s}
