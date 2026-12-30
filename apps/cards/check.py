"""Before paying a merchant by card: can you pay it back next month without trouble?

You give the amount (what you pay by card, or the cash you want in hand) and the merchant's cut. Every card in use is
tried, and for each one:

    1. Does it fit? The card's free limit today, less the bank charges that come on it before that bill is due (the
       annual fee, EMI interest) — those need room too, or the card goes over its limit when they come.
    2. Next month: the pay plan (plan.simulate) is worked out again as if the payment were made on that card today.
       The cash you get is yours to spend, so it isn't counted for any bill. Every bill due up to that card's pay-by
       date must still be paid in full — by your own money, what merchants owe you, or another card's room — never
       over any card's limit. Bills that were already short before don't count against it.
    3. After that: whether a later bill can no longer be paid in full, how much more merchants' cuts the plan pays,
       and how much longer you need merchants.

Each card also gets the most it can take safely (whole hundreds, checked the same way: the amount shown has itself
been worked out, never guessed). When no single card can take the whole amount, it is split across cards and the
split is checked as a whole.
"""
import dataclasses
import math
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from . import plan as pl
from . import ready
from . import services as sv

ZERO = Decimal(0)
HUNDRED = Decimal(100)
EPS = Decimal("0.005")
MIN_PIECE = Decimal(1000)       # the smallest part of a split worth paying a merchant
WAIT = 10                       # "pay a few days later": only when the card's bill day is this close
LATEST = 60                     # the furthest ahead a payment can be checked (days)
TONES = {"good": 0, "warn": 1, "critical": 2}


def cut_of(amount, rate):
    """The merchant's cut on `amount` paid by card."""
    return sv.q(Decimal(amount) * Decimal(rate) / 100)


def gross_for(in_hand, rate):
    """What to pay by card (whole taka) so that at least `in_hand` comes back after the cut."""
    return pl.merchant_gross(Decimal(in_hand), Decimal(rate))


def _short_upto(plan, until=None):
    return sum((b.short for b in plan.bills if until is None or b.due <= until), ZERO)


def _first_new_short(before, after, until=None, after_day=None):
    """The first bill (by pay-by date) where the plan with the payment is short more than the plan without it — with
    how much more is short by then: (bill, extra), or None."""
    for b in sorted(after.bills, key=lambda b: (b.due, b.date)):
        if b.short <= 0 or (after_day is not None and b.due <= after_day):
            continue
        if until is not None and b.due > until:
            break
        extra = _short_upto(after, b.due) - _short_upto(before, b.due)
        if extra > EPS:
            return b, extra
    return None


def _hold(st, today, until):
    """Bank charges that come on the card after today and up to `until` (its annual fee, EMI interest): {kind: amount}."""
    fees = pl._annual_fees(st, today, until)
    annual = sum((v for s, v in fees.items() if s <= until), ZERO)
    interest = sum((e.owed for e in st.events if e.kind == "emi_inst" and today < e.date <= until and e.owed > 0), ZERO)
    return annual, interest


@dataclass
class CardInfo:
    """One card in use, as the check sees it."""
    card: object
    state: object
    free: Decimal                # free limit today (None: no limit set)
    bill: date                   # the bill a payment today lands on
    due: date                    # …and its pay-by date
    days: int
    hold_annual: Decimal = ZERO
    hold_interest: Decimal = ZERO
    late: bool = False           # its bill is past the pay-by date: the bank may block the card

    @property
    def hold(self):
        return self.hold_annual + self.hold_interest

    @property
    def room(self):
        """What it can take now without going over its limit later (None: no limit)."""
        return None if self.free is None else max(self.free - self.hold, ZERO)


@dataclass
class Result:
    """A payment of `amount` on `info.card` today."""
    info: CardInfo
    amount: Decimal
    before: object               # plan.Plan without it
    after: object                # … and with it (None: it doesn't fit)
    first_short: object = None   # (bill, extra short) the first bill up to the pay-by date that can't be paid in full because of it
    later_short: object = None   # …or the first one after that
    safe_max: Decimal = None     # the most this card can take with nothing going wrong (None: no limit)
    next_max: Decimal = None     # the most it can take with next month fine (later trouble allowed)

    @property
    def card(self):
        return self.info.card

    @property
    def fits(self):
        r = self.info.room
        return r is None or self.amount <= r

    @property
    def over_bank(self):
        """More than the bank would let through today at all."""
        return self.info.free is not None and self.amount > self.info.free

    @property
    def free_after(self):
        r = self.info.room
        return None if r is None else r - self.amount

    @property
    def extra_cost(self):
        return max(self.after.cost - self.before.cost, ZERO) if self.after else ZERO

    @property
    def months_later(self):
        if not self.after:
            return None
        a, b = self.before.own_from, self.after.own_from
        if a is None or b is None:
            return None if b is None and a is not None else 0
        return max((b.year - a.year) * 12 + b.month - a.month, 0)

    @property
    def the_bill(self):
        """The bill it lands on, in the plan with it."""
        if not self.after:
            return None
        return next((b for b in self.after.bills if b.card.pk == self.card.pk and b.date == self.info.bill), None)

    @property
    def window(self):
        """Every bill up to its pay-by date, in the plan with it: what "next month" means here."""
        if not self.after:
            return []
        return sorted((b for b in self.after.bills if b.due <= self.info.due), key=lambda b: (b.due, b.date))

    @property
    def short_before(self):
        """Bills up to its pay-by date that can't be paid in full even without this payment."""
        return pl.unpaid([b for b in self.before.bills if b.due <= self.info.due])

    @property
    def tone(self):
        if not self.fits or self.first_short is not None:
            return "critical"
        if self.later_short is not None or self.info.late or (self.months_later is None and self.before.own_from is not None):
            return "warn"
        return "good"

    @property
    def rank(self):
        """Best first: safe, then least extra cut, then the most days to pay it back."""
        return (TONES[self.tone], self.info.late, sv.q(self.extra_cost), -self.info.days, -(self.free_after or ZERO))


@dataclass
class Check:
    amount: Decimal              # paid by card in all
    in_hand: Decimal             # what comes back after the cut
    rate: Decimal
    merchant: object
    results: list                # [Result] for every card in use, best first
    chosen: Result = None        # the card asked for, else the best one
    split: list = field(default_factory=list)   # [Result] pieces, when no single card can take it all but together they can
    together: list = field(default_factory=list)   # [Result] pieces: the most all the cards can take together, next month fine
    together_later: tuple = None # (bill, extra short) later trouble with every piece
    monthly: Decimal = ZERO
    today: date = None
    on: date = None              # the day you'll pay
    keep: bool = False           # the merchant keeps it for your bills
    own_changed: bool = False    # own money a month typed for this check (not the Pay plan's)
    better: object = None        # Result: the same on the chosen card a few days later, after its bill day

    @property
    def later(self):
        return self.on is not None and self.today is not None and self.on > self.today

    @property
    def cut(self):
        return self.amount - self.in_hand

    @property
    def best_safe(self):
        """The card that can take the most with nothing going wrong."""
        rs = [r for r in self.results if r.safe_max]
        return max(rs, key=lambda r: (r.safe_max, -TONES[r.tone])) if rs else None

    @property
    def together_total(self):
        return sum((p.amount for p in self.together), ZERO)


@dataclass
class Ctx:
    """What every try of one check shares."""
    monthly: Decimal
    overrides: dict
    before: object               # the plan without the payment
    on: date                     # the day you'll pay the merchant
    rate: Decimal
    merchant: object = None
    keep: bool = False           # the merchant keeps the money for your bills (else: the cash is yours to spend)


def card_infos(states, today, on=None):
    """Every card in use, for a payment made on day `on` (today if not given)."""
    on = max(on or today, today)
    out = []
    for st in states:
        c = st.card
        if not c.usable:
            continue
        free = sv.free_limit(c, today, today=today)      # the room now: kept from now until that day too
        s = sv.bill_for(c, on)                           # as plan._lands_on: where the app puts it once recorded
        due = sv.due_for(c, s)
        annual, interest = _hold(st, today, due)
        b = st.to_pay
        out.append(CardInfo(c, st, free, s, due, (due - on).days, annual, interest, bool(b and b.overdue)))
    return out


def _add(setup, card_pk, amount, cx):
    """The setup with `amount` paid to the merchant on that card — and, if they keep it for your bills, what they owe."""
    cur = pl.with_purchase(setup, card_pk, amount, cx.on)
    if cx.keep and cx.merchant is not None and amount > 0:
        net = Decimal(amount) - cut_of(amount, cx.rate)
        cur = dataclasses.replace(cur, merchants=list(cur.merchants) + [(cx.merchant, net, card_pk)])
    return cur


def _try(setup, info, amount, cx, until=None):
    """The plan with `amount` paid on `info.card`, and what goes wrong. "Next month" is every bill up to its pay-by
    date (or `until`, when later: the pay-by date of other pieces of a split)."""
    until = max(info.due, until or info.due)
    r = Result(info, Decimal(amount), cx.before, None)
    if not r.fits:
        return r
    r.after = pl.simulate(_add(setup, info.card.pk, amount, cx), cx.monthly, cx.overrides) if amount > 0 else cx.before
    r.first_short = _first_new_short(cx.before, r.after, until=until)
    if r.first_short is None:
        r.later_short = _first_new_short(cx.before, r.after, after_day=until)
    return r


def _most(setup, info, cx, strict, until=None):
    """The most `info.card` can take (whole hundreds — or every last taka of its room) with nothing going wrong
    (`strict`), or with next month fine. Every amount returned has been worked out itself."""
    if info.room is None:
        return None
    asked = (info.card.pk, info.room, info.bill, info.due, info.hold_annual, info.hold_interest, info.late, strict, until, cx.on, cx.rate, cx.keep,
             cx.merchant and cx.merchant.pk, cx.monthly, cx.overrides, ready.mark(cx.before.setup)[:1] if ready.mark(cx.before.setup) else None)
    return ready.keep(setup, "most", asked, lambda: _find_most(setup, info, cx, strict, until))


def _find_most(setup, info, cx, strict, until):

    until = max(info.due, until or info.due)
    near = pl._month_index(until, setup.today) + 1       # months to work out when only next month counts: much quicker

    def ok(a):
        if 0 < a <= info.room:
            soon = pl.simulate(_add(setup, info.card.pk, a, cx), cx.monthly, cx.overrides, horizon=near)
            if _first_new_short(cx.before, soon, until=until) is not None:
                return False
            if not strict:
                return True
        r = _try(setup, info, a, cx, until)
        return r.fits and r.first_short is None and (not strict or r.later_short is None)

    top = Decimal(math.floor(info.room))
    if top <= 0:
        return ZERO
    if ok(top):
        return top
    lo, hi = ZERO, Decimal(math.floor(top / HUNDRED)) * HUNDRED
    if hi > 0 and ok(hi):
        return hi
    while hi - lo > HUNDRED:                             # ok(lo), not ok(hi)
        mid = Decimal(math.floor((lo + hi) / 200)) * HUNDRED
        if mid <= lo:
            break
        if ok(mid):
            lo = mid
        else:
            hi = mid
    return lo


def _split(setup, infos, amount, cx):
    """Spread `amount` over the cards: each round, the card that can take the most with next month still fine takes
    it (all of what's left, if it can), with the pieces before it counted in. Stops when it's all placed or no card
    can take more. Per-card safe amounts don't add up — this is the real total."""
    pieces, left, cur = [], Decimal(amount), setup
    used = set()
    while left >= 1:
        best = None
        for info in infos:
            if info.card.pk in used or info.room is None or info.room < 1:
                continue
            until = max([p.info.due for p in pieces], default=info.due)
            take = min(_most(cur, info, cx, strict=False, until=until) or ZERO, left)
            if take < min(MIN_PIECE, left):              # a payment of a few taka isn't worth making
                continue
            r = _try(cur, info, take, cx, until)
            if best is None or (-take, r.rank) < (-best.amount, best.rank):
                best = r
        if best is None:
            break
        pieces.append(best)
        used.add(best.card.pk)
        cur = _add(cur, best.card.pk, best.amount, cx)
        left -= best.amount
    return pieces


def _whole(out, setup, pieces, cx):
    """The pieces checked together: next month (up to the last one's pay-by date) must be fine — if not, the last
    piece is dropped until it is. Later trouble is kept to warn about. Puts them in out.together; False if none work."""
    pieces = list(pieces)
    while pieces:
        cur = setup
        for p in pieces:
            cur = _add(cur, p.card.pk, p.amount, cx)
        after = pl.simulate(cur, cx.monthly, cx.overrides)
        last = max(p.info.due for p in pieces)
        if _first_new_short(cx.before, after, until=last) is None:
            out.together = pieces
            out.together_later = _first_new_short(cx.before, after, after_day=last)
            return True
        pieces.pop()
    return False


def _better_day(setup, r, cx, today):
    """Paying a few days later, just after the card's bill day, gives a whole month more to pay it back. The day,
    if it is within WAIT days and the plan is at least as good then: Result for that day, or None."""
    from datetime import timedelta

    day = sv.cutoff(r.card, r.info.bill) + timedelta(days=1)        # the first day that goes on the next bill
    if r.tone == "critical" or (day - cx.on).days > WAIT or day <= cx.on:
        return None
    later = dataclasses.replace(cx, on=day)
    info = card_infos([r.info.state], today, day)[0]
    alt = _try(setup, info, r.amount, later)
    return alt if TONES[alt.tone] <= TONES[r.tone] else None


def check(user, today, amount, rate, merchant=None, card_pk=None, in_hand=None, states=None, on=None, monthly=None, keep=False):
    """`amount`: paid by card (or None with `in_hand`: the cash wanted, after the cut). `card_pk`: the card asked for
    (None: the app picks). `on`: the day you'll pay (today if not given). `monthly`: own money a month for this check
    (the Pay plan's if not given). `keep`: the merchant keeps the money for your bills."""
    from apps.accounts.models import UserProfile

    rate = Decimal(rate or 0)
    if amount is None:
        amount = gross_for(in_hand, rate)
    amount = Decimal(amount)
    on = max(on or today, today)
    profile = UserProfile.objects.filter(user=user).first()
    saved, overrides = pl.saved(profile, today)
    monthly = saved if monthly is None else Decimal(monthly)
    states = sv.states(user, today) if states is None else states
    setup = pl.prepare(user, today, states)
    before = pl.simulate_kept(setup, monthly, overrides)
    cx = Ctx(monthly, overrides, before, on, rate, merchant, bool(keep and merchant is not None))
    infos = card_infos(states, today, on)
    results = []
    for info in infos:
        r = _try(setup, info, amount, cx)
        r.safe_max = _most(setup, info, cx, strict=True)
        r.next_max = r.safe_max if r.safe_max is None else _most(setup, info, cx, strict=False)
        results.append(r)
    results.sort(key=lambda r: r.rank)
    chosen = next((r for r in results if r.card.pk == card_pk), None) if card_pk else (results[0] if results else None)
    out = Check(amount, amount - cut_of(amount, rate), rate, merchant, results, chosen, monthly=monthly, today=today,
                on=on, keep=cx.keep, own_changed=monthly != saved)
    if chosen is not None and amount > 0:
        out.better = _better_day(setup, chosen, cx, today)
    if chosen is not None and chosen.tone == "critical" and not card_pk:
        pieces = _split(setup, infos, amount, cx)
        if _whole(out, setup, pieces, cx):
            if out.together_total >= amount and len(pieces) > 1:
                out.split, out.together = pieces, []
            elif out.together_total >= amount:
                out.together = []
    if amount == 0 and len(infos) > 1 and all(i.room is not None for i in infos):
        _whole(out, setup, _split(setup, infos, sum((i.room for i in infos), ZERO), cx), cx)
    return out
