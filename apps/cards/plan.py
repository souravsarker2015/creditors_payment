"""The pay plan: which money pays which card bill, month by month, and when the cards are clear.

Worked out from what is recorded — the only thing saved is how much of your own money you can put in each month.

Every bill still to pay — the one waiting now, the next one (what's on the card so far) and the EMI installments to
come — is paid in date order, from:

    0. card money waiting in your wallets: sent from a card to bKash, Nagad… and not used yet (held.py),
    1. money merchants still owe you (it is yours already: their cut was taken when you paid them) — not for a bill due
       before that merchant usually gives it back (turnaround.py),
    2. your own money for that month (salary…), plus whatever was left from the months before,
    3. the rest through another card: pay a merchant's QR with it and they pay the bill (or hand you the cash), pay the
       bill with that card, or send money from it to bKash, Nagad… and pay the bill from there (Purses: only by charges
       you've saved, or been charged) — never more than the room on it. The cheapest way first, both charges of a wallet
       counted, then the card that gives the longest time to pay it back.

What goes on another card lands on that card's bill, which the plan pays the same way when its turn comes.
Paying a bill frees that much room on its card for the bills after it. A card is never planned over its limit.
If no card has room, what's left is "short": the bank adds interest (and a late fee below the minimum) and it
moves to that card's next bill.

Healthy use (Setup.healthy, when you turn it on): the bank reports what a card owes on its bill day, and owing more
than its healthy level (CardState.target, 30% of the limit as usual) can lower your credit score. So:
    · the own money for a bill goes in before its bill day when it's there by then — as much as brings the bill under the
      level (the rest by the pay-by date as usual). Same money, just sooner: it costs nothing;
    · another card is used up to its healthy level first, spread across the cards, and only then up to its limit.
Every coming bill says what its bill day will show (PlanBill.shows).
"""
import bisect
import dataclasses
import heapq
import math
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_DOWN, Decimal
from functools import lru_cache

from django.utils import timezone

from apps.core import serials

from . import choice as ch
from . import ready
from . import services as sv
from . import turnaround as tr
from . import usual as us
from .held import OWN_ROUTES, card_money, saved_plan
from .held import purses as held_purses
from .models import CardEntry, EntryKind, Merchant, PayRoute

ZERO = Decimal(0)
ONE = Decimal(1)
HORIZON = 36        # months worked out
SHOW = 12           # months shown
LEAD = 2            # use the other card this many days before the pay-by date: the merchant needs a day
MAX_LEAD = 7        # …more for a merchant who paid a bill late before (merchant_record), never more than this — and for one
                    # who takes longer than a day to give the money back, or is late after the time they gave (choice.Option.lead)
LATE_DAYS = 180     # a late bill counts this long
AGAIN = 4           # bills that can't be paid, at most, for which the plan looks again (simulate)
CRUMB = 100         # a card filled one way isn't used another way as well for less than this
POCKET = 200        # a bill short of less than this: from your own pocket, not a trip to a merchant (PlanMonth.glance)
BOTHER = 20         # taka an extra day through a wallet has to save to be worth it (Purses.ways)
SOON = 35           # bills due within this many days get the "record it" buttons


def q(x):
    return sv.q(x)


def _floor(x):
    return Decimal(x).quantize(Decimal("0.01"), rounding=ROUND_DOWN)


@lru_cache(maxsize=4096)
def month_key(d):
    return f"{d.year:04d}-{d.month:02d}"


def _month_index(d, today):
    return (d.year - today.year) * 12 + d.month - today.month


# ── Money through another card ───────────────────────────────────────────────

def merchant_gross(net, rate):
    """What to pay a merchant by card (whole taka) so that, after their cut, at least `net` comes back."""
    rate = Decimal(rate)
    if rate <= 0:
        return Decimal(math.ceil(net))
    g = Decimal(math.ceil(net * 100 / (100 - rate)))
    while g - q(g * rate / 100) < net:
        g += 1
    while g > 1 and (g - 1) - q((g - 1) * rate / 100) >= net:
        g -= 1
    return g


def card_gross(net, rate):
    """Paying a bill with another card: the payment plus that card's fee, all on that card."""
    return net + q(net * Decimal(rate) / 100)


def gross(net, way):
    if way.route == "wallet":
        return way.need(net)[0]
    return merchant_gross(net, way.rate) if way.route == "merchant" else card_gross(net, way.rate)


def most_net(room, way):
    """The most a card with `room` free can put towards a bill this way (its cut / fee included in the room)."""
    if room <= 0:
        return ZERO
    if way.route == "wallet":
        return way.most(room)
    if way.route == "merchant":
        g = Decimal(math.floor(room))
        return max(g - q(g * way.rate / 100), ZERO)
    n = _floor(room * 100 / (100 + way.rate))
    while n > 0 and card_gross(n, way.rate) > room:
        n -= Decimal("0.01")
    return max(n, ZERO)


@dataclass
class Way:
    """How money gets from one card to another bill."""
    route: str                   # "merchant": pay a merchant's QR, they pay the bill · "card": pay the bill with the card
    rate: Decimal                # · "wallet": the card → bKash, Nagad… → the bill (WalletWay)
    merchant: Merchant = None
    lead: int = field(default=None, kw_only=True)            # days before a pay-by date this merchant is paid (None: Setup.lead)
    extra: Decimal = field(default=ZERO, kw_only=True)       # % they count dearer, being often late: only for choosing (choice.py)
    then: tuple = field(default=None, kw_only=True)          # (day, rate): the cut they promised from a day to come (Merchant.promised)
    since: date = field(default=None, kw_only=True)          # this is that cut (`on_day`): not before this day

    def on_day(self, day):
        """This way as it is on `day`."""
        return replace(self, rate=self.then[1], then=None, since=self.then[0]) if self.then and self.then[0] <= day else self


@dataclass
class WalletWay(Way):
    """From a card into a mobile banking wallet, and from there to the bill: the bank's charge goes on the card, the
    wallet's comes out of what was sent. `rate` is both together, for the amount it was asked for."""
    wallet: object = None
    out: str = ""                # how it leaves the wallet (PayRoute: its bill pay, a debit card, a bank account)
    fee_in: object = None        # charges.Charge, with what has gone already in that month
    fee_out: object = None
    gone_in: Decimal = ZERO
    gone_out: Decimal = ZERO
    room: Decimal = None         # the most the wallet still takes in, and sends out, that day (None: no limit)
    on: date = None

    def need(self, net):
        """(what goes on the card, sent to the wallet, the bank's charge, the wallet's charge) for `net` to reach the bill."""
        out = self.fee_out.fee(net, self.gone_out, self.on)
        sent = Decimal(math.ceil(net + out))
        fee = self.fee_in.fee(sent, self.gone_in, self.on)
        return sent + fee, sent, fee, out

    def most(self, room):
        """The most that can reach a bill with `room` on the card and in the wallet's limits (to the taka, a little under
        at worst: a charge isn't always one plain %)."""
        n = _floor(min(room, self.room) if self.room is not None else room)
        for _try in range(40):
            if n <= 0:
                return ZERO
            total, sent, _in, _out = self.need(n)
            over = max(total - room, sent - self.room if self.room is not None else ZERO)
            if over <= 0:
                return n
            n = Decimal(math.floor(n - (over / Decimal("1.2") if over > 2 else over)))
        return ZERO


@dataclass
class Purses:
    """The mobile banking wallets the plan can send money through (charges.Book), and what each still takes."""
    wallets: list
    book: object
    limits: dict                 # wallet pk → {"in": Limit, "out": Limit} (charges.limits), used so far this month
    today: date
    cash: dict = field(default_factory=dict)       # card pk → (its cash / transfer limit, next bill day, used of it since the last)
    known: dict = field(default_factory=dict)      # (from card, to card, wallet) → [(PayRoute, Charge in, Charge out)]
    best: dict = field(default_factory=dict)       # the cheapest of those for an amount, once worked out (ways): a plan is made many times over
    days: int = 1                # what's more than a day's limit can go over this many days (split_from)
    links: dict = field(default_factory=dict)      # (card, wallet) linked just now → the first day the full amount goes (charges.new_links)

    def _known(self, src, dst, w):
        """The ways from a card to a bill through this wallet whose charges are known. A card the bank charges interest
        on from the first day isn't used: that costs more than the charge says."""
        from .charges import WAY_OF

        key = (src.pk, dst.pk, w.pk)
        if key not in self.known:
            a, out = self.book.charge(w, "in", src), []
            if a.known and a.allowed and not (a.rule and a.rule.interest_now):
                for route, way in WAY_OF.items():
                    b = self.book.charge(w, way, dst)
                    if b.known and b.allowed and (way != "debit" or b.source == "rule"):
                        out.append((route, a, b))
            self.known[key] = out
        return self.known[key]

    def _room(self, w, on, used):
        """The most that can still go through the wallet on day `on`: in and out, that day and that month."""
        left = []
        for side in ("in", "out"):
            lim = self.limits[w.pk][side]
            for most, key, now in ((lim.day, on, lim.day_used if on == self.today else ZERO),
                                   (lim.month, month_key(on), lim.month_used if month_key(on) == month_key(self.today) else ZERO)):
                if most:
                    left.append(most - now - used.get((w.pk, side, key), ZERO))
        return max(min(left), ZERO) if left else None

    def opens(self, w, src, sent, net, start, on):
        """The first day from `start` it can go through the wallet and stay within its limits: not today when today's most
        would be passed with what has gone already, nor before the month of `on` when this month's would, nor while the card has only just been linked."""
        start = max(start, self.links.get((src.pk, w.pk), start))
        for side, amount in (("in", sent), ("out", net)):
            lim = self.limits[w.pk][side]
            if start < on.replace(day=1) and lim.month and lim.month_used + amount > lim.month:
                start = on.replace(day=1)
            if start <= self.today < on and lim.day and lim.day_used + amount > lim.day:
                start = self.today + timedelta(days=1)
        return start

    def cash_left(self, card, on, used):
        """What the card's cash / transfer limit still lets go on day `on`, charge included (None: it has none). It
        starts again with each bill."""
        lim = self.cash.get(card.pk)
        if lim is None:
            return None
        s = sv.bill_for(card, on)
        return max(lim[0] - (lim[2] if s == lim[1] else ZERO) - used.get((card.pk, "cash", s), ZERO), ZERO)

    def ways(self, src, dst, amount, days, used):
        """The cheapest WalletWay of each wallet from card `src` to `dst`'s bill, for about `amount`: [(WalletWay, what it
        counts as, in % — for the order)]. `days`: the planned day first, then others it could go on when a wallet's
        daily limit is less than that; each more must save BOTHER to come before another way. `used`: what this plan has
        sent already (send)."""
        out, cash = [], self.cash_left(src, days[0], used)
        if cash is not None:
            amount = min(amount, cash)
        for w in self.wallets:
            known, left = self._known(src, dst, w), amount
            if not known:
                continue
            offers = any(c.rule is not None and c.rule.offer_rate is not None for x in known for c in x[1:])      # the day counts only for these
            for n, on in enumerate(days):
                if on < self.links.get((src.pk, w.pk), on):
                    continue
                room = self._room(w, on, used)
                ask = Decimal(math.floor(min(left, room))) if room is not None else left
                if ask < ONE:
                    continue
                gone = [(self._gone(w, "in", a, src, route, on, used), self._gone(w, "out", b, dst, route, on, used)) for route, a, b in known]
                key = (src.pk, dst.pk, w.pk, ask, on if offers else None, *gone)
                if key not in self.best:
                    rates = [q((WalletWay("wallet", ZERO, None, w, *x, *g, room, on).need(ask)[0] - ask) * 100 / ask) for x, g in zip(known, gone)]
                    at = rates.index(min(rates))
                    self.best[key] = at, rates[at]
                at, rate = self.best[key]
                best = WalletWay("wallet", rate, None, w, *known[at], *gone[at], room, on)
                out.append((n, best, best.rate + (BOTHER * 100 / ask if n else ZERO)))
                left -= ask
                if left < ONE:
                    break
        return [(way, rate) for _n, way, rate in sorted(out, key=lambda x: x[0])]          # as cheap: the day it was planned for first

    def again(self, way, src, dst, used):
        """The same way, after what has just been sent through its wallet from another card."""
        return dataclasses.replace(way, room=self._room(way.wallet, way.on, used), gone_in=self._gone(way.wallet, "in", way.fee_in, src, way.out, way.on, used),
                                   gone_out=self._gone(way.wallet, "out", way.fee_out, dst, way.out, way.on, used))

    def _gone(self, w, side, charge, card, route, on, used):
        """What has gone this way in the month of `on`, for the charges with a monthly figure in them (0 for the others)."""
        r = charge.rule
        if r is None or not (r.free_upto or (r.maximum and r.cap_upto)):
            return ZERO
        from .charges import WAY_OF

        way, month = "in" if side == "in" else WAY_OF[route], month_key(on)
        who = self.book.counts(way, charge, card.bank_id)
        return self.book.moved(w, way, charge, card.bank_id).get(month, ZERO) + used.get((w.pk, way, who, month), ZERO)

    def send(self, way, src, dst, net, used):
        """Keep in `used` that `net` goes this way. Returns what it takes (WalletWay.need)."""
        from .charges import WAY_OF, whose

        need, month = way.need(net), month_key(way.on)
        lot = (src.pk, "cash", sv.bill_for(src, way.on))
        used[lot] = used.get(lot, ZERO) + need[0]
        for side, name, card, amount in (("in", "in", src, need[1]), ("out", WAY_OF[way.out], dst, net)):
            for key in [(way.wallet.pk, side, way.on), (way.wallet.pk, side, month)] \
                    + [(way.wallet.pk, name, who, month) for who in whose(card.bank_id, card.network_id)]:
                used[key] = used.get(key, ZERO) + amount
        return need


def purses(user, today, states=(), days=1):
    """The person's Purses — None without a wallet in use. `states`: for what's used of each card's cash limit. `days`: split_from."""
    from django.utils import timezone

    from apps.wallets.models import Wallet, WalletKind

    from .charges import Book, limits, new_links

    wallets = sorted(Wallet.objects.filter(user=user, kind=WalletKind.MOBILE, is_active=True), key=lambda w: (*serials.order_key(w), w.name.lower()))
    if not wallets:
        return None
    cash = {st.card.pk: (st.card.cash_limit, st.next_bill, sv.cash_used(st.card, today, st=st)[0]) for st in states if st.card.cash_limit}
    links = {pair: timezone.localdate(x.opens) for pair, x in new_links(user).items()}
    return Purses(wallets, Book(user), limits(user, today), today, cash, days=days, links=links)


def piece_text(p):
    """ "Part 1 of 2 — bKash takes ৳50,000 a day" for a Part or a Glance; "" when it goes in one."""
    from django.utils.translation import gettext as _

    from apps.core.templatetags.ui import money

    if not p.piece:
        return ""
    v = {"n": p.piece[0], "of": p.piece[1], "w": p.wallet.name, "a": money(p.a_day)}
    return _("Part %(n)s of %(of)s — %(w)s takes %(a)s a day") % v if p.a_day else _("Part %(n)s of %(of)s, on another day") % v


SPLIT_DAYS = (1, 2, 3, 5, 7)


def split_from(data):
    """Over how many days a big amount may go through a wallet: what you chose (card_plan["split"]), else the admin's."""
    from apps.accounts.models import ServerSettings

    try:
        n = int((data or {}).get("split") or 0)
    except (TypeError, ValueError):
        n = 0
    return n if 1 <= n <= max(SPLIT_DAYS) else max(ServerSettings.current().split_days, 1)


def wallets_from(data):
    """May the plan send money through bKash, Nagad…? Yes, until you turn it off (card_plan["wallets"])."""
    return bool((data or {}).get("wallets", True))


# ── The plan ─────────────────────────────────────────────────────────────────

@dataclass
class Part:
    """One piece of paying a bill."""
    kind: str                    # held (card money waiting in a wallet) · merchant (money a merchant owes you) · own · roll (another card) · short
    amount: Decimal              # what reaches the bill
    merchant: Merchant = None
    card: object = None          # roll: the card used
    route: str = ""
    rate: Decimal = ZERO
    charge: Decimal = ZERO       # roll: what goes on that card
    cut: Decimal = ZERO          # roll: the merchant's cut, or the card's fee
    on: date = None              # roll: the day to do it
    back_by: date = None         # roll: the pay-by date of that card's bill it lands on
    free_after: Decimal = None   # roll: room left on that card after it
    start: date = None           # roll: the first day it can be done — it lands on the same bill of that card, and the
                                 # card has the room every day from then on (a payment it waits for comes first)
    after: object = None         # roll: that card's own bill (PlanBill) to pay first — it frees the room this needs
    lead: int = LEAD             # roll: days before the pay-by date it was planned for (more for a merchant who was late)
    before: date = None          # own: paid before this day, the bill (statement) day — so the bill shows less of the limit
    wallet: object = None        # held, and roll through bKash, Nagad…: the wallet,
    out: str = ""                # …how it leaves it (PayRoute),
    sent: Decimal = ZERO         # …what the card sends there,
    fee_in: Decimal = ZERO       # …the bank's charge for that (on the card),
    fee_out: Decimal = ZERO      # …and the wallet's (out of what was sent)
    piece: tuple = None          # …"1 of 2": the bill goes through that wallet over some days (_day_by_day),
    a_day: Decimal = ZERO        # …because it takes no more than this a day
    sure: bool = True            # held: the wallet's charge is known (else it's counted as nothing, and the step says so)
    kept: bool = False           # held: you kept it for a bill when a merchant handed it back
    src: object = None           # own, this month: the cheapest wallet to pay it from (services.Route) — own_sources
    comes: date = None           # merchant: the day it should be here, as long as they usually take (None: any day)
    tight: bool = False          # roll: later than is safe with this merchant — no card can take it on their usual day

    @property
    def out_text(self):
        return dict(PayRoute.choices).get(self.out, "")

    @property
    def piece_text(self):
        return piece_text(self)

    @property
    def get_back(self):
        """Through a merchant: what they owe you for it (the charge less their cut)."""
        return self.charge - self.cut


@dataclass
class PlanBill:
    card: object
    date: date                   # the bill (statement) day
    due: date
    amount: Decimal = ZERO
    min_due: Decimal = None      # None: worked out from the amount when its turn comes
    late: bool = False           # its pay-by date has passed
    current: bool = False        # the bill waiting now (else: one still to come)
    carried: Decimal = ZERO      # short from an earlier bill, with the bank's interest / late fee, that moved here
    annual: Decimal = ZERO       # the card's annual fee, expected on this bill (not recorded yet)
    usual: Decimal = ZERO        # everyday shopping still to come, expected on this bill (usual.py)
    pay_on: date = None
    parts: list = field(default_factory=list)
    spare: Decimal = ZERO        # room left on the other cards once this bill was paid
    # healthy use — a bill still to be made: the share of the limit its bill day shows (with the money paid before it),
    # and the card's level. None: made already, or the card has no limit.
    shows: int = None
    level: int = None
    shows_before: int = None     # …what it would show without the money paid before the bill day
    over_by: Decimal = ZERO      # what more, paid before the bill day, would bring it under the level (whole ৳100s)

    def _sum(self, kind):
        return sum((p.amount for p in self.parts if p.kind == kind), ZERO)

    @property
    def own(self):
        return self._sum("own")

    @property
    def from_merchants(self):
        return self._sum("merchant")

    @property
    def rolled(self):
        return self._sum("roll")

    @property
    def short(self):
        return self._sum("short")

    @property
    def paid(self):
        return self.amount - self.short

    @property
    def cut(self):
        return sum((p.cut for p in self.parts), ZERO)

    @property
    def below_min(self):
        return self.short > 0 and self.min_due is not None and self.paid < self.min_due

    @property
    def early(self):
        """Own money paid before the bill day (healthy use)."""
        return sum((p.amount for p in self.parts if p.kind == "own" and p.before), ZERO)

    @property
    def early_by(self):
        """The last day to pay it: the day before the bill day."""
        return self.date - timedelta(days=1)

    @property
    def healthy(self):
        return None if self.shows is None else self.shows <= self.level

    @property
    def tone(self):
        if self.shows is None:
            return None
        return "good" if self.healthy else "critical" if self.shows > max(sv.USE_HIGH, self.level) else "warn"


@dataclass
class Glance:
    """One thing to do in a month, for the summary: "UCB → pay Rahim ৳1,85,988 between 20 and 23 Dec; they pay the
    City bill". Parts of the month's bills done the same way are put together when one go can do them all."""
    kind: str                    # merchant (money a merchant owes you) · own · roll (another card) · short
    amount: Decimal = ZERO       # what reaches the bills
    charge: Decimal = ZERO       # roll: what goes on the card
    cut: Decimal = ZERO          # roll: the merchant's cut / the card's fee
    card: object = None          # roll: the card used
    route: str = ""
    merchant: Merchant = None
    rate: Decimal = ZERO
    bills: list = field(default_factory=list)   # [(card whose bill it pays, how much of it)]
    start: date = None           # roll: do it on or after this day…
    on: date = None              # …and by this one
    back_by: date = None         # roll: the pay-by date of the bill it lands on (the latest of them)
    after: list = field(default_factory=list)   # roll: that card's own bills to pay first (PlanBill)
    items: list = field(default_factory=list)   # [(PlanBill, Part)] — each one recorded on its own ("Mark as done")
    before: date = None          # own: before this bill day (healthy use) — `on` is the day before it
    wallet: object = None        # roll through bKash, Nagad…: these are the Part's
    out: str = ""
    sent: Decimal = ZERO
    fee_in: Decimal = ZERO
    fee_out: Decimal = ZERO
    sure: bool = True
    piece: tuple = None
    a_day: Decimal = ZERO
    kept: bool = False           # held: you kept it for this bill when a merchant handed it over
    comes: date = None           # merchant: the last of it should be here by then
    tight: bool = False          # roll: a day later than is safe with this merchant (Part.tight)
    pocket: bool = False         # own: only a few taka short, too little to go to a merchant for (POCKET)

    @property
    def out_text(self):
        return dict(PayRoute.choices).get(self.out, "")

    @property
    def piece_text(self):
        """ "Part 1 of 2 — bKash takes ৳50,000 a day" (a big amount goes through a wallet over some days)."""
        return piece_text(self)

    def _add(self, bill, p):
        self.items.append((bill, p))
        self.amount += p.amount
        self.charge += p.charge
        self.cut += p.cut
        self.sent += p.sent
        self.fee_in += p.fee_in
        self.fee_out += p.fee_out
        for i, (c, a) in enumerate(self.bills):
            if c.pk == bill.card.pk:
                self.bills[i] = (c, a + p.amount)
                break
        else:
            self.bills.append((bill.card, p.amount))
        self.sure = self.sure and p.sure
        self.tight = self.tight or p.tight
        self.piece, self.a_day, self.kept = p.piece, p.a_day, self.kept or p.kept
        if p.comes is not None:
            self.comes = max(self.comes or p.comes, p.comes)
        if p.kind == "held":
            self.on = bill.due if self.on is None else min(self.on, bill.due)
        if p.kind == "own":
            by = p.before - timedelta(days=1) if p.before else bill.due
            self.on = by if self.on is None else min(self.on, by)                 # pay it by this day
        if p.kind == "roll":
            self.start = p.start if self.start is None else max(self.start, p.start)
            self.on = p.on if self.on is None else min(self.on, p.on)
            self.back_by = p.back_by if self.back_by is None else max(self.back_by, p.back_by)
            if p.after is not None and p.after not in self.after:
                self.after.append(p.after)

    @property
    def due(self):
        """The earliest pay-by date of the bills it pays."""
        return min((b.due for b, _p in self.items), default=None)

    @property
    def missed(self):
        """Through another card, and the planned day has passed (LEAD days before the pay-by date — the merchant needs
        a day): it's for today now, the bill is due within LEAD days or late. The plan has already found the safe way
        for today (paying straight from a card first: _candidates)."""
        return self.kind == "roll" and any(p.on > b.due - timedelta(days=p.lead) for b, p in self.items)

    @property
    def planned(self):
        """The day it was planned for, before it was missed."""
        return self.due - timedelta(days=max(p.lead for _b, p in self.items)) if self.items else None

    @property
    def late(self):
        return self.kind == "roll" and any(b.due < p.on for b, p in self.items)

    # A heads-up for the merchant, a day before the step opens: they know the money (and the bill) is coming.

    @property
    def tells(self):
        """Through a named merchant (not straight from the card)."""
        return self.kind == "roll" and self.route == "merchant" and self.merchant is not None and self.start is not None

    @property
    def tell_from(self):
        """The day before the step opens: from then until its last day, the plan offers the heads-up."""
        return self.start - timedelta(days=1) if self.tells else None

    @property
    def tell_text(self):
        """ "Hi Rahim, heads-up: I'll pay you ৳1,85,988 by card by 23 Dec, for the City Amex bill (৳1,83,198) due
        25 Dec. Please pay it the same day. Thanks!" """
        if not self.tells:
            return ""
        from django.utils.formats import date_format
        from django.utils.translation import gettext as _

        from apps.core.templatetags.ui import money

        v = {"m": self.merchant.name, "t": money(self.charge), "on": date_format(self.on, "j M"), "d": date_format(self.due, "j M")}
        if len(self.bills) == 1:
            c, a = self.bills[0]
            return _("Hi %(m)s, heads-up: I'll pay you %(t)s by card by %(on)s, for the %(c)s bill (%(a)s) due %(d)s. "
                     "Please pay it the same day. Thanks!") % {**v, "c": c.name, "a": money(a)}
        return _("Hi %(m)s, heads-up: I'll pay you %(t)s by card by %(on)s, for these bills: %(list)s — the first is due "
                 "%(d)s. Please pay them the same day. Thanks!") % {
            **v, "list": ", ".join(f"{c.name} {money(a)}" for c, a in self.bills)}

    @property
    def tell_key(self):
        """Where card_plan["told"] remembers the heads-up was sent: the merchant's name and the step's last day (its
        first day moves along once it's open)."""
        return f"{self.merchant.name}|{self.on:%Y-%m-%d}" if self.tells else ""

    @property
    def tell_link(self):
        from .watch import wa_link

        return wa_link(self.tell_text, self.merchant.phone) if self.tells else ""


@dataclass
class PlanMonth:
    start: date
    budget: Decimal              # your own money for this month
    custom: bool                 # changed for this month only
    bills: list = field(default_factory=list)
    kept: Decimal = ZERO         # own money not needed yet: kept for the next bills
    kept_before: Decimal = ZERO  # own money kept from the months before, there to use this month
    left_after: Decimal = ZERO   # still to pay on all cards after this month
    rooms: list = field(default_factory=list)   # [(card, free after this month, over its limit)]
    paid: Decimal = ZERO         # this month: own money already paid to the cards — taken off `budget`
    payday: date = None          # the day this month's own money comes (None: not set — there all month)

    @property
    def key(self):
        return month_key(self.start)

    @property
    def whole(self):
        """All of this month's own money: what's paid already, and what's left to put in."""
        return self.budget + self.paid

    def _sum(self, attr):
        return sum((getattr(b, attr) for b in self.bills), ZERO)

    @property
    def total(self):
        return self._sum("amount")

    @property
    def own(self):
        return self._sum("own")

    @property
    def from_merchants(self):
        return self._sum("from_merchants")

    @property
    def rolled(self):
        return self._sum("rolled")

    @property
    def cut(self):
        return self._sum("cut")

    @property
    def short(self):
        return self._sum("short")

    @property
    def glance(self):
        """What to do this month, in short: [Glance] — what merchants owe you, your own money, each card to use (how
        much, when, for which bills), and what can't be paid. Steps through the same card the same way are one,
        when their days meet (each step's days are safe however the others are done, so any day all allow is)."""
        out = []
        for b in self.bills:
            for p in b.parts:
                g = None
                if p.kind == "roll":
                    # (through a wallet each stays its own: one go of both could pass the wallet's daily limit)
                    g = next((x for x in out if x.kind == "roll" and p.route != "wallet" and x.card.pk == p.card.pk and x.route == p.route
                              and x.merchant == p.merchant and x.rate == p.rate and max(x.start, p.start) <= min(x.on, p.on)), None)
                elif p.kind == "own":
                    g = next((x for x in out if x.kind == "own" and x.before == p.before and (p.before is None or x.card == b.card)), None)
                elif p.kind == "held":
                    g = next((x for x in out if x.kind == "held" and x.wallet == p.wallet and x.out == p.out), None)
                elif p.kind == "short":
                    g = next((x for x in out if x.kind == p.kind), None)
                else:
                    g = next((x for x in out if x.kind == "merchant" and x.merchant == p.merchant), None)
                if g is None:
                    g = Glance(p.kind, card=b.card if p.before else p.card, route=p.route, merchant=p.merchant, rate=p.rate, before=p.before,
                               wallet=p.wallet, out=p.out)
                    out.append(g)
                g._add(b, p)
        for g in out:                                       # ৳17 through a merchant helps nobody: said as your own money, a row of its own
            if g.kind == "roll" and g.route != "card" and g.charge < POCKET:       # (charge and cut stay: the plan has it on that card until it's paid)
                g.kind, g.pocket, g.start, g.on = "own", True, None, g.due
        order = {"held": -1, "merchant": 0, "own": 1, "roll": 2, "short": 3}
        return sorted(out, key=lambda g: (order[g.kind], g.on or date.min, -g.charge))

    @property
    def uses(self):
        """{card: what goes on it this month} — "Use EBL ৳1,62,437"."""
        out = {}
        for b in self.bills:
            for p in b.parts:
                if p.kind == "roll":
                    out[p.card] = out.get(p.card, ZERO) + p.charge
        return sorted(out.items(), key=lambda kv: -kv[1])


def unpaid(bills):
    """What can't be paid of these bills, each taka once (Plan.unpaid says why)."""
    fresh, most, left = ZERO, ZERO, {}
    for b in bills:
        fresh += max(b.short - b.carried, ZERO)
        left[b.card.pk] = b.short
        most = max(most, sum(left.values(), ZERO))
    return min(fresh, most)


@dataclass
class Plan:
    months: list
    total: Decimal               # everything still to pay on the cards (EMIs to come included; not yearly fees to come)
    monthly: Decimal
    today: date
    free_by: date = None         # all paid by this day (None: not within HORIZON months)
    cost: Decimal = ZERO         # merchants' cuts and card fees the plan pays on the way
    short: Decimal = ZERO
    no_way: bool = False         # no merchant (or card-to-card rate) to count a cut with
    no_limit: list = field(default_factory=list)   # cards in use without a limit: not used to pay other bills
    way: Way = None              # the cheapest merchant
    owed_by_merchants: Decimal = ZERO
    reserves: list = field(default_factory=list)   # [(card, EMI interest kept free on it)]
    fees: list = field(default_factory=list)       # [(card, bill date, annual fee)] the next expected one on each card
    emi_due: date = None         # the pay-by date of the bill with the last EMI installment
    payday: int = None           # the day of the month your own money comes (None: not set)
    lead: int = LEAD             # days before a pay-by date the steps through another card are planned
    way_late: object = None      # MerchantRecord of the merchant used, when they paid a bill late lately
    way_slow: object = None      # turnaround.Turn of the merchant used, when it's their days that make `lead` longer
    waits: list = field(default_factory=list)      # [Wait] money a merchant holds that comes too late for a bill
    paid_now: Decimal = ZERO     # own money already paid to the cards this month
    waiting: list = field(default_factory=list)    # [(wallet, card money in it that's for the bills)]
    healthy: bool = False        # kept each card under its healthy level on its bill days, where it could
    wallets: bool = False        # could send money through bKash, Nagad… (Setup.purses)
    by_day: bool = False         # the ways through another card picked by what they cost for every day gained (simulate)
    weighed: Decimal = ZERO      # `cost`, with what an often late merchant counts dearer (Way.extra): to compare two plans
    usual: Decimal = ZERO        # everyday shopping counted, a month (0: not counted). Then `free_by` is the day all but that is paid
    setup: object = field(default=None, repr=False, compare=False)       # what it was worked out from: to work out another beside it
    overrides: dict = field(default=None, repr=False, compare=False)     # …with these months' own amounts

    @property
    def cost_name(self):
        from django.utils.translation import gettext as _

        return _("Cuts and charges") if self.charged else _("Merchants' cut")

    @property
    def through(self):
        """The steps through a mobile banking wallet: [Part]."""
        return [p for b in self.bills for p in b.parts if p.route == "wallet"]

    @property
    def charged(self):
        """A wallet's charge is in the cost, not only merchants' cuts."""
        return any(p.route == "wallet" or (p.kind == "held" and p.cut) for b in self.bills for p in b.parts)

    @property
    def shown(self):
        return self.months[:SHOW]

    @property
    def hidden(self):
        return max(len(self.months) - SHOW, 0)

    @property
    def last_roll(self):
        """The last month a bill still needs another card (or is short); None if none ever does."""
        return next((m for m in reversed(self.months) if m.rolled or m.short), None)

    @property
    def own_from(self):
        """The first month your own money (and what merchants owe you) pays every bill by itself."""
        last = self.last_roll
        if last is None:
            return self.months[0].start if self.months else None
        i = self.months.index(last)
        return self.months[i + 1].start if i + 1 < len(self.months) else None

    @property
    def emis(self):
        """The cards are clear when the last EMI installment is paid: its bill is the last one."""
        return self.free_by is not None and self.emi_due is not None and self.emi_due >= self.free_by

    @property
    def first_short(self):
        return next((b for m in self.months for b in m.bills if b.short > 0), None)

    @property
    def unpaid(self):
        """What can't be paid, each taka once: the figure to show. (`short` counts what moves to the next bill again there, every month
        it stays unpaid: right for telling which of two plans is worse, far too much to tell a person.) Without the bank's interest and
        late fees on it; never more than is unpaid at one time."""
        return unpaid(self.bills)

    @property
    def soon(self):
        """The bills to act on now: late, or due within SOON days — in order."""
        until = self.today + timedelta(days=SOON)
        return [b for m in self.months for b in m.bills if b.due <= until]

    @property
    def bills(self):
        return [b for m in self.months for b in m.bills]

    # ── Healthy use: the bill days ahead ──
    @property
    def bill_days(self):
        """The coming bills of cards with a limit, by their bill day, in the months shown."""
        return sorted((b for m in self.shown for b in m.bills if b.shows is not None), key=lambda b: (b.date, b.card.name.lower()))

    @property
    def days_ok(self):
        return sum(1 for b in self.bill_days if b.healthy)

    @property
    def days_over(self):
        return [b for b in self.bill_days if not b.healthy]

    @property
    def early_total(self):
        return sum((b.early for b in self.bill_days), ZERO)


@dataclass
class Wait:
    """Money a merchant holds that isn't expected before a bill's pay-by date, so that bill is paid another way."""
    merchant: Merchant
    amount: Decimal              # …of it that would have paid that bill
    ready: date
    bill: PlanBill
    days: int = 0                # how long they take (turnaround.Turn.safe); 0: `ready` is the day they said themselves


@dataclass
class Setup:
    """Everything the plan needs from the database, read once (the plan itself is worked out many times)."""
    today: date
    cards: dict                  # pk → Card
    bills: list                  # [PlanBill] to start from
    rooms: dict                  # pk → free now (cards in use with a limit)
    ways: dict                   # pk → [Way] the card can pay other bills with
    merchants: list              # [(Merchant, owed, needed card pk)] with money still to come back
    total: Decimal
    no_way: bool
    no_limit: list
    way: Way = None
    beyond: bool = False         # an EMI runs past HORIZON months
    reserves: list = field(default_factory=list)   # [(card, EMI interest still to come, kept free for it)]
    fees: list = field(default_factory=list)       # [(card, bill date, annual fee)] the next expected one on each card
    paid_now: Decimal = ZERO     # own money already paid to the cards this month (from a wallet: bank, cash, bKash…)
    emi_due: date = None         # the pay-by date of the bill with the last EMI installment still to come
    payday: int = None           # the day of the month your own money comes (salary…); None: there all month
    lead: int = LEAD             # days before a pay-by date to use another card (more for a merchant who was late)
    way_late: object = None      # MerchantRecord of `way`'s merchant, when they paid a bill late lately
    healthy: bool = False        # keep each card under its healthy level on its bill days (card_plan["healthy"])
    levels: dict = field(default_factory=dict)  # pk → (limit, healthy amount, level %) — cards in use with a limit
    emis: dict = field(default_factory=dict)    # pk → [(day, amount)] EMI installments still to come: owed until billed
    coming: dict = field(default_factory=dict)  # pk → (next bill day, repeating purchases still to come before it)
    purses: Purses = None        # the wallets a step can go through; None: none, or turned off (card_plan["wallets"])
    held: list = field(default_factory=list)       # [held.Purse] card money waiting in the wallets
    pot: Decimal = ZERO          # own money kept from the months before this one (kept_from_before)
    usual: dict = field(default_factory=dict)      # pk → everyday shopping a month counted on that card (usual.py); empty: not counted
    usual_bills: list = field(default_factory=list)     # [PlanBill] …on each bill to come, by pay-by date
    board: list = field(default_factory=list)      # [choice.Option] every merchant in use, the one to try first, first
    memo: dict = field(default_factory=dict, repr=False, compare=False)      # _back
    picks: dict = field(default_factory=dict)      # choice.via_key → Way: the merchant you picked for that bill (card_plan["via"])
    turns: dict = field(default_factory=dict)      # merchant pk → turnaround.Turn
    arrivals: dict = field(default_factory=dict)   # merchant pk → [(day, amount, card pk)] what isn't expected back yet (turnaround.arrivals)
    said: set = field(default_factory=set)         # {(merchant pk, day)} of those: the day they said themselves (promise.py)
    way_slow: object = None      # the Turn of `way`'s merchant, when that's what makes `lead` longer
    refused: dict = field(default_factory=dict)    # choice.via_key → {merchant pk: "no" or "late"}: who can't do that bill (card_plan["no"])
    backup: dict = field(default_factory=dict)     # …→ [Way] the merchants to try for it instead of the usual ones
    keep: bool = False           # read from the database: its answers may be kept ready (ready.py)
    marked: object = field(default=None, init=False, repr=False, compare=False)      # its fingerprint, once made (ready.mark)


def paid_this_month(user, today, money=None):
    """Own money paid to the cards this month so far — from a wallet, not through a merchant or another card, nor with
    money that came out of a card (held.py)."""
    return (money or card_money(user, today)).own(today.replace(day=1), today)


KEPT_FROM = "2026-12"    # a plan saved before the kept money was remembered: counted from this month on
KEPT_MONTHS = 36         # …and never looked back further than this


def kept_from_before(data, today, states, money):
    """Own money the plan told you to keep in the months before this one, and still not paid to a card: "January has no
    bill — keep the ৳30,000 for February's". Without it the plan would forget that money on the first of the month, and
    send that much more through a merchant.

    Month by month from the last time it was set (card_plan["kept"]: {"month", "amount"}): what was kept + that month's own
    money − what went to the cards from your own money. Never more than all you owed at the end of the month: with nothing
    left to pay, there's nothing it's kept for. You can say what's really there (views: action "kept")."""
    if not data or not ("monthly" in data or data.get("months")):
        return ZERO
    rec = data.get("kept") or {}
    now, start = month_key(today), rec.get("month") or KEPT_FROM
    try:
        pot = max(Decimal(str(rec.get("amount") or 0)), ZERO)
        first = date(int(start[:4]), int(start[5:7]), 1)
        monthly = max(Decimal(str(data.get("monthly") or 0)), ZERO)
        overrides = {k: Decimal(str(v)) for k, v in (data.get("months") or {}).items()}
    except (ArithmeticError, TypeError, ValueError):
        return ZERO
    if (today.year - first.year) * 12 + today.month - first.month > KEPT_MONTHS:
        first, pot = _add_months(today, -KEPT_MONTHS), ZERO
    while month_key(first) < now:
        end = _add_months(first, 1) - timedelta(days=1)
        pot = max(pot + budget_for(month_key(first), monthly, overrides)[0] - money.own(first, end), ZERO)
        if pot > 0:
            pot = min(pot, sum((max(sv._upto(st.events, end, "owed"), ZERO) for st in states), ZERO))
        first = _add_months(first, 1)
    return pot


def pot_now(setup, monthly, overrides):
    """What's still there of the money kept from before: what you've paid this month past the month's own money came out
    of it."""
    budget = budget_for(month_key(setup.today), monthly, overrides or {})[0]
    return max(setup.pot - max(setup.paid_now - budget, ZERO), ZERO)


def set_kept(data, today, amount):
    """Write down what's kept at the start of this month — before anything that would change how it's worked out (the
    monthly amount, a month's own amount), and when you say what's really there."""
    data["kept"] = {"month": month_key(today), "amount": f"{max(Decimal(amount), ZERO):f}"}


def payday_of(user):
    """The day of the month your own money comes, as saved with the plan (card_plan["payday"]); None if not set."""
    data = saved_plan(user)
    return payday_from(data)


def payday_from(data):
    try:
        d = int((data or {}).get("payday") or 0)
    except (TypeError, ValueError):
        return None
    return d if 1 <= d <= 31 else None


def payday_in(d, payday):
    """The payday in the month of `d` (the 31st is the last day of a shorter month)."""
    import calendar

    return date(d.year, d.month, min(payday, calendar.monthrange(d.year, d.month)[1]))


def lead_of(merchant_pk, records, turns, words=None):
    """Days before a pay-by date to pay this merchant: LEAD, more for one who paid a bill late lately, takes longer to give the
    money back, or was late after the time they gave (choice.Word)."""
    word = (words or {}).get(merchant_pk)
    return max(records[merchant_pk].lead if merchant_pk in records else LEAD, turns[merchant_pk].lead if merchant_pk in turns else LEAD,
               min(LEAD + word.safe, ch.MOST_LEAD) if word else LEAD)


def moment_of(today):
    """Now — or the end of `today`, when it's another day that's asked about."""
    now = timezone.now()
    return now if timezone.localdate(now) == today else timezone.make_aware(datetime.combine(today, time.max))


def merchant_options(user, records=None, turns=None, words=None):
    """[choice.Option] for every merchant in use, the one to try first, first."""
    from apps.accounts.models import ServerSettings

    records, turns, words, late = records or {}, turns or {}, words or {}, None
    out = []
    for m in Merchant.objects.filter(user=user, is_active=True):
        rate, word, extra = sv.merchant_rate(m), words.get(m.pk), ZERO
        if word and word.often:
            late = ServerSettings.current().late_extra if late is None else late
            extra = Decimal(late)
        out.append(ch.Option(m, rate, lead_of(m.pk, records, turns, words), extra, word,
                             turns.get(m.pk), records.get(m.pk), LEAD, m.promised))
    return ch.order(out)


def _way(option):
    return Way("merchant", option.rate, option.merchant, lead=option.lead, extra=option.extra, then=option.then)


def _no_way(ways, purse, rooms, cards):
    """Is there nothing to pay a bill of one card with another?"""
    return not any(ways.values()) and not (purse and any(purse._known(cards[a], cards[b], w) for a in rooms for b in cards if a != b for w in purse.wallets))


def with_board(setup, board):
    """The same setup with other merchants to pick from, or other cuts: `board` [choice.Option]. (`setup` itself isn't changed.)"""
    board = ch.order(board)
    through, by = [_way(o) for o in ch.useful(board)], {o.merchant.pk: o for o in board}
    best = through[0] if through else None
    ways = {pk: [*(through if any(w.route == "merchant" for w in ws) else ()), *(w for w in ws if w.route != "merchant")] for pk, ws in setup.ways.items()}
    same = best is not None and setup.way is not None and best.merchant.pk == setup.way.merchant.pk
    return replace(
        setup, board=board, ways=ways, way=best, lead=best.lead if best else LEAD, way_late=setup.way_late if same else None, way_slow=setup.way_slow if same else None,
        no_way=_no_way(ways, setup.purses, setup.rooms, setup.cards) and len(setup.rooms) > 0,
        picks={k: _way(by[w.merchant.pk]) for k, w in setup.picks.items() if w.merchant.pk in by},
        backup={k: [_way(o) for o in ch.useful([o for o in board if o.merchant.pk not in setup.refused.get(k, ())])] for k in setup.backup})


def _best_merchant(user):
    """The cheapest merchant's Way, or None."""
    rows = sorted(merchant_options(user), key=lambda o: o.rate)
    return _way(rows[0]) if rows else None


def _refused(data, board):
    """(Setup.refused, Setup.backup) from card_plan["no"]: who can't do which bill, and who's worth trying for it then."""
    by, out, instead = {o.merchant.name: o for o in board}, {}, {}
    for k, names in ch.no_from(data).items():
        pks = {by[n].merchant.pk: why for n, why in names.items() if n in by}
        if pks:
            out[k] = pks
            instead[k] = [_way(o) for o in ch.useful([o for o in board if o.merchant.pk not in pks])]
    return out, instead


def _picks(data, board):
    """{choice.via_key: Way} — the merchants you picked yourself for a bill, those still in use."""
    by = {o.merchant.name: o for o in board}
    no = ch.no_from(data)
    return {k: _way(by[name]) for k, name in ch.via_from(data).items() if name in by and name not in no.get(k, ())}


def refusals(plan):
    """Who can't do a bill that's still to pay: [{"m": Merchant, "bill": PlanBill, "why": "no" or "late", "key"}] — to undo it."""
    setup, out = plan.setup, []
    if setup is None or not setup.refused:
        return out
    who = {o.merchant.pk: o.merchant for o in setup.board}
    for b in plan.bills:
        key = ch.via_key(b.card, b.date)
        out += [{"m": who[pk], "bill": b, "why": why, "key": key} for pk, why in setup.refused.get(key, {}).items()]
    return out


@dataclass
class MerchantRecord:
    """How a merchant has done paying your card bills (merchant_record): on time, or after the pay-by date."""
    merchant_id: int
    on_time: int = 0
    late: list = field(default_factory=list)     # [(card, the bill's pay-by date, days late)], newest first
    ok: list = field(default_factory=list)       # the pay-by dates of those on time

    @property
    def recent(self):
        return [x for x in self.late if x[1] >= self._since]

    _since: date = date.min

    @property
    def worst(self):
        """The most days late within LATE_DAYS (0: none)."""
        return max((d for _c, _due, d in self.recent), default=0)

    @property
    def lead(self):
        """Days before a pay-by date to ask them: LEAD, plus the most they were late lately — at most MAX_LEAD."""
        return min(LEAD + self.worst, MAX_LEAD)


def merchant_record(states, today):
    """{merchant pk: MerchantRecord} — from the bills a merchant paid (a payment recorded as "a merchant paid it"):
    on time if it reached by the pay-by date; late if the bill wasn't covered by then and theirs came after (the days
    after it). Over the last year."""
    out = {}
    year_ago = today - timedelta(days=365)
    for st in states:
        c = st.card
        for b in st.bills:
            if b.closing <= 0 or b.due < year_ago or b.due >= today:
                continue
            cut, end = sv.cutoff(c, b.date), sv.cutoff(c, sv.bill_after(c, b.date))
            by_due = -sum((e.billable for e in st.events if cut < e.date <= b.due and e.lowers), ZERO)
            for e in st.events:
                x = e.entry
                if not (cut < e.date <= end and x is not None and x.kind == EntryKind.PAY and x.route == PayRoute.MERCHANT
                        and x.merchant_id):
                    continue
                r = out.setdefault(x.merchant_id, MerchantRecord(x.merchant_id, _since=today - timedelta(days=LATE_DAYS)))
                if e.date > b.due and by_due < b.closing - ONE:
                    r.late.append((c, b.due, (e.date - b.due).days))
                else:
                    r.on_time += 1
                    r.ok.append(b.due)
    for r in out.values():
        r.late.sort(key=lambda x: x[1], reverse=True)
    return out


def _card_way(card):
    """Paying a bill with this card, at the fee used last time — only once it has been done (else the fee isn't known)."""
    paid = [x for x in sv._paid_for(card) if x.route == PayRoute.CARD and x.kind == EntryKind.PAY and x.fee_rate is not None]
    return Way("card", Decimal(max(paid, key=lambda x: (x.date, x.pk)).fee_rate)) if paid else None


def healthy_from(data):
    """Keep the cards healthy on their bill days? Off until you turn it on (card_plan["healthy"]): it changes how the
    plan splits the steps through other cards, and may cost a little more in cuts — the plan page shows what it changes
    first."""
    return bool((data or {}).get("healthy", False))


def prepare(user, today, states=None, merchant_rows=None):
    states = sv.states(user, today) if states is None else states
    data = saved_plan(user)
    end = _add_months(today, HORIZON)
    cards, bills, rooms, ways, no_limit, reserves, fees = {}, [], {}, {}, [], [], []
    levels, emis, coming = {}, {}, {}
    records = merchant_record(states, today)
    rows = sv.merchant_rows(user, today) if merchant_rows is None else merchant_rows
    turned = tr.turns(rows, today, data)
    words = ch.words(rows, moment_of(today), records, data)
    board = merchant_options(user, records, turned, words)
    through = [_way(o) for o in ch.useful(board)]
    best = through[0] if through else None
    beyond, emi_due = False, None
    for st in states:
        c = st.card
        cards[c.pk] = c
        b = st.to_pay
        if b:
            left_min = max(b.min_due - b.paid, ZERO) if b.status == sv.OPEN else b.min_due
            bills.append(PlanBill(c, b.date, b.due, b.left, min_due=left_min, late=b.due < today, current=True))
        upcoming = {}
        if st.next_new > 0:
            upcoming[st.next_bill] = st.next_new
        reserve = ZERO
        for e in st.events:
            if e.date <= today or e.kind not in ("emi_inst", "emi_close"):
                continue
            if e.billable > 0:
                emis.setdefault(c.pk, []).append((e.date, e.billable))
            emi_due = max(emi_due or date.min, sv.due_for(c, sv.bill_for(c, e.date)))
            reserve += e.owed if e.kind == "emi_inst" else ZERO       # EMI interest still to come: it will take room
            if e.date <= sv.cutoff(c, st.next_bill):
                continue                                              # already in next_new
            s = sv.bill_for(c, e.date)
            if sv.due_for(c, s) > end:
                beyond = True
                continue
            upcoming[s] = upcoming.get(s, ZERO) + e.billable
        annual = _annual_fees(st, today, end)
        fee_room = sum(annual.values(), ZERO)
        for s, fee in annual.items():
            upcoming[s] = upcoming.get(s, ZERO) + fee
        if annual:
            first = min(annual)
            fees.append((c, first, annual[first]))
        # more paid than is billed (a bill paid in full, then turned into EMI; a refund): the bank takes it off the next bills, one after another
        credit = -(st.billable + sum((e.billable for e in st.events if today < e.date <= sv.cutoff(c, st.next_bill) and e.kind in ("emi_inst", "emi_close")), ZERO))
        if credit > 0:
            emis[c.pk] = _less(emis.get(c.pk, ()), credit)
            upcoming = dict(_less(sorted(upcoming.items()), credit))
            annual = {s: min(fee, upcoming[s]) for s, fee in annual.items() if s in upcoming}
        for s, amount in sorted(upcoming.items()):
            if amount > 0:
                bills.append(PlanBill(c, s, sv.due_for(c, s), amount, late=sv.due_for(c, s) < today, annual=annual.get(s, ZERO)))
        if c.usable:         # blocked, or being closed: its bills go on, but nothing new goes on it
            if c.limit is None:
                no_limit.append(c)
            else:
                # below 0 when over the limit: paying it frees less. The annual fees to come take room too.
                rooms[c.pk] = (st.available or ZERO) - reserve - fee_room
                levels[c.pk] = (c.limit, st.target_amount, st.target)
                if st.coming:
                    coming[c.pk] = (st.next_bill, st.coming_sum)
                if reserve > 0:
                    reserves.append((c, reserve))
                ways[c.pk] = [w for w in (*through, _card_way(c)) if w is not None]
    usual, usual_rows = {}, []
    if bills and (a := us.amount_from(data)):
        usual = us.shares(states, today, a)
        usual_rows, keep = us.bills(states, today, end, usual)
        for pk, x in keep.items():
            if pk in rooms:
                rooms[pk] -= x
    in_hand = card_money(user, today, data)
    owing = sorted((r for r in rows if r.owed > 0), key=lambda r: (r.needed_by or date.max, r.merchant.name.lower()))
    purse = purses(user, today, states, split_from(data)) if len(rooms) > 1 and wallets_from(data) else None
    no_way = _no_way(ways, purse, rooms, cards)
    record, turn = (records.get(best.merchant.pk), turned.get(best.merchant.pk)) if best else (None, None)
    lead = best.lead if best else LEAD
    late = record if record and record.worst and record.lead >= lead else None
    refused, backup = _refused(data, board)
    return Setup(today, cards, bills, rooms, ways, [(r.merchant, r.owed, r.needed_card.pk if r.needed_card else None) for r in owing],
                 sum((b.amount - b.annual for b in bills), ZERO), no_way and len(rooms) > 0, no_limit, best, beyond, reserves, fees,
                 paid_this_month(user, today, in_hand), emi_due, payday_from(data), lead, late,
                 healthy=healthy_from(data), levels=levels, emis=emis, coming=coming, purses=purse,
                 held=held_purses(user, in_hand, cards.values(), purse.book if purse else None) if bills else [],
                 pot=kept_from_before(data, today, states, in_hand), usual=usual, usual_bills=usual_rows,
                 board=board, picks=_picks(data, board), turns=turned, arrivals=tr.arrivals(owing, turned, today), said=tr.said_days(owing), way_slow=turn if turn and turn.lead >= lead > LEAD and late is None else None,
                 refused=refused, backup=backup, keep=True)


def _less(rows, credit):
    """[(day, amount)] with what's been paid ahead taken off, the soonest first; those it covers whole are gone."""
    out = []
    for d, a in rows:
        off = min(a, max(credit, ZERO))
        credit -= off
        if a > off:
            out.append((d, a - off))
    return out


def _annual_fees(st, today, end):
    """{bill date: fee} — the card's annual fee (and its add-on cards') on the bill of its month, each year still to come within the plan.
    Not counted for a year it is already recorded in (a bank charge "Annual fee" within a few months of that bill),
    nor for one the bank's target is already reached for (services.waiver_for), nor in a free first year. With its VAT."""
    c = st.card
    fees = sv.fee_cards(c) if c.is_active else []
    if not fees:
        return {}
    charges = [e.entry for e in st.events if e.entry is not None and e.entry.kind == EntryKind.CHARGE and e.entry.charge_type == "annual"]
    owners = sv.fee_owners(fees, charges)
    out = {}
    for f in fees:
        done = [e.date for e in charges if owners.get(e.pk) is f]
        for y in range(today.year, end.year + 1):
            s = sv.bill_on(f, y, f.annual_fee_month)
            if s < st.next_bill or sv.due_for(f, s) > end or sv.fee_free(f, s):
                continue
            w = sv.waiver_for(f, s, today)
            if w and w.done:                          # the bank's target is reached: it won't charge that one
                continue
            if any(s - timedelta(days=120) <= d <= s + timedelta(days=60) for d in done):
                continue
            out[s] = out.get(s, ZERO) + f.annual_due
    return out


def _add_months(d, n):
    y, m = sv._step(d.year, d.month, n)
    return date(y, m, 1)


def budget_for(key, monthly, overrides):
    v = overrides.get(key)
    return (Decimal(v), True) if v is not None else (Decimal(monthly), False)


def simulate(setup, monthly, overrides=None, horizon=HORIZON):
    """The plan for putting `monthly` of your own money in each month (`overrides`: {"2027-01": amount} for a month
    that's different — all of that month's money, what's paid already included). Pure: reads only `setup`, so it can be worked out again and again.

    Which card and merchant pays a bill is worked out two ways, and the one that costs less in all is the plan (Plan.by_day):
    the cheapest for each bill — or the least for every day it gains. The cheapest for one bill can be the dearer way in the end:
    a slow merchant is paid early, so the money is due back sooner and has to go through a card more often."""
    plan = _settled(setup, monthly, overrides, horizon)
    if plan.last_roll is None or not _mixed(setup):
        return plan
    other = _settled(setup, monthly, overrides, horizon, True, plan if plan.free_by else None)
    if other is None or other.short > plan.short + ONE:
        return plan
    better = other.short <= plan.short - ONE or (other.free_by is not None, -other.weighed) > (plan.free_by is not None, -plan.weighed + ONE)
    return other if better else plan


def simulate_kept(setup, monthly, overrides=None):
    """simulate, kept ready for the pages (ready.py)."""
    return ready.keep(setup, "plan", (monthly, overrides), lambda: simulate(setup, monthly, overrides))


def _mixed(setup):
    """Is there more than one price to choose from?"""
    return setup.purses is not None or len({r + w.extra for ways in (*setup.ways.values(), *setup.backup.values()) for w in ways
                                            for r in (w.rate, *(w.then[1:] if w.then else ()))}) > 1


def _settled(setup, monthly, overrides, horizon, by_day=False, than=None):
    """_run — and when something stays unpaid, another look. Your own money goes to the bill due first. When a bill after it can't
    be paid then, while that first one still had room on another card, as much is kept back for it — if less stays unpaid that
    way. `than`: a plan to be better than (None when it can't be)."""
    under = (than.short + ONE, than.weighed if than.short < ONE else None) if than else None
    plan, keep = _run(setup, monthly, overrides, horizon, by_day=by_day, under=under), {}
    if plan is None:
        return None
    seen = set()
    while plan.short >= ONE and len(seen) < AGAIN:
        bills = plan.bills
        b = next((b for b in bills if b.short >= ONE and not b.carried and (b.card.pk, b.date) not in seen), None)
        if b is None:
            break
        key = (b.card.pk, b.date)
        seen.add(key)
        # as much of the own money in the bills before it as could have gone through another card instead
        first = [x for x in bills if (x.due, x.date) < (b.due, b.date)]
        want = min(b.short, sum((min(x.own, x.spare) for x in first), ZERO))
        before = sum((x.short for x in first), ZERO)
        for _try in range(2):
            if want < CRUMB:
                break
            new = {**keep, key: keep.get(key, ZERO) + want}
            other = _run(setup, monthly, overrides, horizon, new, (key, before, plan.short - ONE), by_day)
            if isinstance(other, Plan):
                plan, keep = other, new
                break
            want = _floor(want / 2 if other is None else want - other)                        # those bills can't take that much another way
    return plan


def _run(setup, monthly, overrides, horizon, keep=None, unless=None, by_day=False, under=None):
    """One walk through the bills, in the order they're due. `keep`: {(card pk, bill day): own money kept back for that bill}.
    `unless`: (that bill, what's unpaid before it now, the most that may stay unpaid in all): given up as soon as it's no use —
    returns how much too much was kept back, or None. `by_day`: the ways through another card in the order of what they cost for
    every day gained, not of what they cost. `under`: (most unpaid, most cost or None) — None is returned once it's past that."""
    today = setup.today
    keep = {k: (sv.due_for(setup.cards[k[0]], k[1]), v) for k, v in keep.items()} if keep else {}
    overrides = overrides or {}
    monthly = Decimal(monthly or 0)
    rooms = dict(setup.rooms)
    owed_back, waits = tr.lots(setup.merchants, setup.arrivals), {}
    in_hand = {p.wallet.pk: p.hand() for p in setup.held}
    end = _add_months(today, horizon)
    months = [PlanMonth(_add_months(today, k), *budget_for(month_key(_add_months(today, k)), monthly, overrides)) for k in range(horizon)]
    if setup.payday:
        for m in months:
            m.payday = payday_in(m.start, setup.payday)
    pot = setup.pot                                          # kept from the months before
    if months and setup.paid_now > 0:
        # what you've paid to the cards from your own money this month is this month's money already: the rest of it
        # is what's left to put in — and what was more than this month's came out of what you'd kept
        pot = pot_now(setup, monthly, overrides)
        months[0].paid = min(setup.paid_now, months[0].budget)
        months[0].budget -= months[0].paid
    used = ZERO                                              # own money used so far
    heap, pending, n = [], {}, 0
    sent = {}                                                # through each wallet, by day and month (Purses)
    moves = {pk: [] for pk in rooms}                         # pk → [(day, change in room)], by day
    reached = today                                          # the latest day a bill so far is paid on
    tight = setup.lead > LEAD or any((w.lead or 0) > LEAD for ws in setup.ways.values() for w in ws) or bool(setup.picks or setup.backup)

    def moved(pk, day, change, bill=None):
        bisect.insort(moves[pk], (day, change, bill), key=lambda x: x[0])

    def earliest(pk, charge, first, on):
        """(the first day from `first` on that `charge` can go on card `pk` and stay within its limit every day until
        `on`, the bill of that card to pay first for it). Walking back from now: a payment to the card that freed the
        room it needs must come first. What else goes on the card counts as done already — any other step may be done
        early too, on the same day as this one, and together they must still fit."""
        cur = rooms[pk]
        for day, change, bill in reversed(moves[pk]):
            if day < first:
                break
            if change <= 0:
                continue                                       # another step (or the bank's interest): taken as done
            if cur - change < charge:                          # before this payment, the room wasn't there yet
                return max(day, first), bill
            cur -= change
        return first, None

    def push(b):
        nonlocal n
        key = (b.card.pk, b.date)
        if key in pending:
            pending[key].amount += b.amount
            pending[key].carried += b.carried
            pending[key].annual += b.annual
            pending[key].usual += b.usual
            return pending[key]
        pending[key] = b
        heapq.heappush(heap, (max(b.due, today), b.date, n, key))
        n += 1
        return b

    coming, at = setup.usual_bills, 0

    def more():
        """Is there a bill to pay before `end`? Everyday shopping joins its bill only when that bill's turn comes: until
        then it isn't owed yet (PlanMonth.left_after)."""
        nonlocal at
        while at < len(coming) and coming[at].due < end and (not heap or max(coming[at].due, today) <= heap[0][0]):
            b = coming[at]
            push(PlanBill(b.card, b.date, b.due, b.amount, usual=b.usual))
            at += 1
        return bool(heap) and heap[0][0] < end

    for b in setup.bills:
        push(PlanBill(b.card, b.date, b.due, b.amount, b.min_due, b.late, b.current, annual=b.annual))
    cost = short = extra_cost = ZERO
    first = last = None
    last_k = bill_k = cur = 0

    def close(j):
        m = months[j]
        m.kept = max(pot + sum((x.budget for x in months[:j + 1]), ZERO) - used, ZERO)
        m.left_after = sum((x.amount - x.annual for x in pending.values()), ZERO)      # (a fee of a year to come isn't owed yet)
        m.rooms = [(setup.cards[pk], max(r, ZERO), max(-r, ZERO)) for pk, r in rooms.items()]   # (card, free, over its limit)

    while more():
        k = _month_index(heap[0][0], today)
        while cur < k:                                       # the months before this bill's month are done
            close(cur)
            cur += 1
        when, _d, _n, key = heapq.heappop(heap)
        b = pending.pop(key)
        if unless and key == unless[0] and short - unless[1] >= ONE:
            return short - unless[1]                         # the bills before it couldn't all go another way
        month = months[k]
        # (not before a bill of another card is paid: the room that frees may be needed)
        b.pay_on = max(today, min(b.due - timedelta(days=LEAD), max(b.due - timedelta(days=setup.lead), reached)))
        if b.min_due is None:
            b.min_due = sv._min_due(b.card, b.amount)
        left = b.amount
        # 0. card money waiting in your wallets: it's there now, so it can go any day
        for purse in sorted(setup.held, key=lambda p: b.card.pk not in p.marks) if setup.held else ():       # what's kept for this very bill first
            hand = in_hand[purse.wallet.pk]
            got = purse.pay(b.card.pk, purse.there(hand, b.card.pk), left, today) if left >= ONE else None
            if got is None:
                continue
            net, fee, route, sure = got
            b.parts.append(Part("held", net, cut=fee, on=today, wallet=purse.wallet, out=route, sent=net + fee, fee_out=fee, sure=sure, kept=purse.kept))
            purse.spend(hand, b.card.pk, net + fee)
            cost += fee
            left -= net
            if setup.purses is not None and purse.wallet.pk in setup.purses.limits:      # it's part of what the wallet may send out today
                for when in (today, month_key(today)):
                    sent[(purse.wallet.pk, "out", when)] = sent.get((purse.wallet.pk, "out", when), ZERO) + net
        # 1. money merchants still owe you — the one owing it for this card first. Not what isn't expected before the
        #    pay-by date: it stays for the bills after it
        gone = {pk for pk, why in setup.refused.get(ch.via_key(b.card, b.date), {}).items() if why == "late"} if setup.refused else ()      # you're not waiting for them
        for row in sorted(owed_back, key=lambda r: r[2] != b.card.pk):
            if left <= 0:
                break
            if row[0].pk in gone:
                continue
            take = min(left, row[1])
            if take > 0 and (row[3] is None or row[3] < b.due):
                same = next((x for x in b.parts if x.kind == "merchant" and x.merchant.pk == row[0].pk), None)
                if same:
                    same.amount += take
                    same.comes = max(filter(None, (same.comes, row[3])), default=None)
                else:
                    b.parts.append(Part("merchant", take, merchant=row[0], comes=row[3]))
                row[1] -= take
                left -= take
        for row in owed_back if left >= ONE and setup.arrivals else ():
            if row[1] >= ONE and row[3] is not None and row[0].pk not in gone and (row[0].pk, b.card.pk, b.date) not in waits:
                waits[row[0].pk, b.card.pk, b.date] = Wait(row[0], min(left, sum((x[1] for x in owed_back if x[0].pk == row[0].pk), ZERO)), row[3], b,
                                                           0 if (row[0].pk, row[3]) in setup.said or row[0].pk not in setup.turns else setup.turns[row[0].pk].safe)
        # 2. your own money: what's left from the months before, and this month's once it has come — by the day before
        #    the pay-by date (money that comes on the day itself is too late to be sure)
        have = pot + sum((m.budget for m in months[:k]), ZERO) - used
        if month.payday is None or month.payday <= max(today, b.due - timedelta(days=1)):
            have += month.budget
        keep.pop(key, None)
        have -= sum((v for due, v in keep.values() if due >= b.due), ZERO)                     # kept back for a bill still to come
        take = min(left, max(have, ZERO))
        # healthy use: a bill still to be made shows what's owed on its bill day — part of the own money goes in before
        # that day, when it's there by then, to bring it under the card's level
        lv = setup.levels.get(b.card.pk)
        early = ZERO
        if lv and not b.current and b.date >= today:
            shown = b.amount + _owed_besides(setup, b.card, b.date)
            over = shown - lv[1]
            if setup.healthy and over > 0 and take > 0 and b.date > today:
                early = min(take, Decimal(math.ceil(over / 100) * 100), max(pot + own_by(months, b.date - timedelta(days=1), today) - used, ZERO))
                early = early if early >= ONE else ZERO
            b.level, b.shows_before, b.shows = lv[2], _pct(shown, lv), _pct(shown - early, lv)
            rest = shown - early - lv[1]
            b.over_by = Decimal(math.ceil(rest / 100) * 100) if rest > 0 else ZERO
        if take > 0:
            if early > 0:
                b.parts.append(Part("own", early, before=b.date))
            if take > early:
                b.parts.append(Part("own", take - early))
            used += take
            left -= take
        # 3. through another card, never past its room — keeping each under its healthy level first, when asked to. A merchant
        #    is paid on their own day (Way.lead). Last: on a later day than is safe with them, rather than not at all
        for full, late in ((False, False), (True, False), (True, True)) if setup.healthy else ((True, False), (True, True)):
            if left <= 0 or (late and not tight):
                break
            base = max(today, b.due - timedelta(days=LEAD)) if late else b.pay_on
            todo, again = _candidates(setup, rooms, b, base, left, sent, late, by_day), set()
            tried = set()
            while todo:
                rank, pk, way, back_by = todo.pop(0)
                room = rooms[pk]                             # another way of the same card may have used some
                cap = room if full else room - _keep_free(setup, pk)
                on = base if late else _day_for(setup, way, b)
                if way.route == "wallet":
                    on = way.on
                    way, most = setup.purses.again(way, setup.cards[pk], b.card, sent), setup.purses.cash_left(setup.cards[pk], on, sent)
                    cap = cap if most is None else min(cap, most)
                net = min(left, most_net(cap, way))
                again_same = way.route != "wallet" and pk in tried
                if way.route != "wallet":
                    tried.add(pk)
                if net < ONE or (again_same and net < CRUMB and net < left):
                    continue                                 # (…nor a few taka more, another way, from a card that's full)
                charge = gross(net, way)
                if charge > cap:                             # rounding up to the taka: never over the room
                    continue
                cut = charge - net          # a card's fee, or the merchant's cut with the paisa they don't hand back
                if way.route == "wallet" and todo and (pk, way.wallet.pk, on) not in again:
                    now = (rank[0], (cut * 100 / net + (BOTHER * 100 / net if on != base else ZERO)) / (_gained(b, back_by) if by_day else 1), *rank[2:])
                    if now[1] > rank[1] + Decimal("0.02") / (_gained(b, back_by) if by_day else 1) and now > todo[0][0]:      # only a little is left for it now: its least charge makes another way cheaper
                        again.add((pk, way.wallet.pk, on))
                        todo = sorted([*todo, (now, pk, way, back_by)], key=lambda x: x[0])
                        continue
                card = setup.cards[pk]
                s, due = _back(setup, card, on)
                start, wait = earliest(pk, charge, max(today, sv.covers(card, s)[0]), on)
                if way.since is not None:                    # the lower cut they promised: from its day on
                    start = max(start, way.since)
                if start > on:                               # that day the room isn't there yet
                    continue
                through = {}
                if way.route == "wallet":
                    _all, amount, fee_in, fee_out = setup.purses.send(way, setup.cards[pk], b.card, net, sent)
                    through = {"wallet": way.wallet, "out": way.out, "sent": amount, "fee_in": fee_in, "fee_out": fee_out}
                    start = setup.purses.opens(way.wallet, card, amount, net, start, on)
                rooms[pk] = room - charge
                moved(pk, on, -charge)
                same = next((x for x in b.parts if x.kind == "roll" and x.card.pk == pk and x.route == way.route
                             and x.merchant == way.merchant and (x.wallet == through["wallet"] and x.out == way.out if through else x.rate == way.rate) and x.on == on), None)
                if same:                                     # the same card again, past its healthy level: one step
                    same.amount += net
                    same.charge += charge
                    same.cut += cut
                    same.free_after = rooms[pk]
                    same.start = max(same.start, start)
                    same.after = same.after or wait
                    for name in ("sent", "fee_in", "fee_out") if through else ():
                        setattr(same, name, getattr(same, name) + through[name])
                else:
                    b.parts.append(Part("roll", net, merchant=way.merchant, card=card, route=way.route, rate=way.rate, charge=charge,
                                        cut=cut, on=on, back_by=back_by, free_after=rooms[pk], start=start, after=wait,
                                        lead=_lead_for(setup, way, b, on, late), tight=late and way.route == "merchant" and _needs(setup, way) > LEAD, **through))
                for x in b.parts:                            # two ways of one card: both leave it with the same room in the end
                    if x.kind == "roll" and x.card.pk == pk:
                        x.free_after = rooms[pk]
                cost += cut
                extra_cost += charge * way.extra / 100
                left -= net
                push(PlanBill(card, s, due, charge))
                if left <= 0:
                    break
        # 4. nothing left to pay it with: it moves to the card's next bill, with the bank's charges
        if left > 0:
            b.parts.append(Part("short", left))
            short += left
            if unless and short > unless[2]:
                return None
            c = b.card
            extra = q(left * c.interest_rate / 1200) if c.interest_rate else ZERO
            if c.late_fee and b.amount - left < b.min_due:
                extra += c.late_fee
            nxt = sv.bill_after(c, b.date)
            push(PlanBill(c, nxt, sv.due_for(c, nxt), left + extra, carried=left + extra))
            if c.pk in rooms:
                rooms[c.pk] -= extra
                moved(c.pk, b.pay_on, -extra)
        if under and (short > under[0] or (under[1] is not None and cost + extra_cost > under[1])):
            return None
        b.spare = sum((r for pk, r in rooms.items() if r > 0 and pk != b.card.pk and setup.ways.get(pk)), ZERO)
        b.pay_on = reached = max([b.pay_on] + [p.on for p in b.parts if p.kind == "roll" and p.route != "wallet"])
        if b.card.pk in rooms:
            # paying the bill frees that much room on its card — but the room for everyday shopping is kept free all along
            # (usual.py), so that part frees none: the next month's needs it
            freed = b.amount - left - b.usual
            rooms[b.card.pk] += freed
            moved(b.card.pk, b.pay_on, freed, b)
        month.bills.append(b)
        first = first or b.due
        if b.amount - b.usual - b.annual >= ONE:             # a debt — not only that month's shopping, or a yearly fee to come
            last, last_k = b.due, k
        if not b.usual:
            bill_k = k
    done = not heap and not setup.beyond
    # the cards are clear once the last debt is paid: a yearly fee two years on, or next month's shopping, isn't a debt yet.
    # Shown until then, with a bill of the first year after it, or two months of shopping
    stop = max(last_k, min(cur, last_k + 2) if setup.usual else min(bill_k, SHOW - 1)) if done else horizon - 1
    while cur <= stop:
        close(cur)
        cur += 1
    if months:
        months[0].kept_before = pot
    for i in range(1, stop + 1):
        months[i].kept_before = months[i - 1].kept
    if setup.purses is not None:
        _day_by_day(setup, [b for m in months[:stop + 1] for b in m.bills])
    plan = Plan(months[:stop + 1], setup.total, monthly, today, free_by=(last or first) if done else None, cost=cost, short=short,
                no_way=setup.no_way, no_limit=setup.no_limit, way=setup.way,
                owed_by_merchants=sum((m[1] for m in setup.merchants), ZERO), reserves=setup.reserves, fees=setup.fees,
                emi_due=setup.emi_due, payday=setup.payday, lead=setup.lead, way_late=setup.way_late, way_slow=setup.way_slow, waits=list(waits.values()),
                paid_now=setup.paid_now, healthy=setup.healthy, wallets=setup.purses is not None,
                waiting=[(p.wallet, p.left) for p in setup.held], setup=setup, overrides=overrides, usual=sum(setup.usual.values(), ZERO),
                by_day=by_day, weighed=cost + extra_cost)
    return plan


# ── Healthy use in the plan ──────────────────────────────────────────────────

def _owed_besides(setup, card, s):
    """On the card on bill day `s` besides what the plan has on that bill: the EMI installments still to be billed after
    it (they take room on the limit until then), and — on the next bill — the repeating purchases still to come."""
    end = sv.cutoff(card, s)
    out = sum((a for d, a in setup.emis.get(card.pk, ()) if d > end), ZERO)
    nxt, extra = setup.coming.get(card.pk, (None, ZERO))
    return out + (extra if nxt == s else ZERO)


def _keep_free(setup, pk):
    """What must stay free on a card for it to stay at its healthy level (the limit less the healthy amount)."""
    lv = setup.levels.get(pk)
    return lv[0] - lv[1] if lv else ZERO


def _pct(amount, lv):
    """`amount` as a share of the limit — rounded up when over the healthy level (like CardState.use_pct)."""
    limit, healthy, _level = lv
    x = max(amount, ZERO) * 100 / limit
    return max(0, min(100, math.ceil(x) if amount > healthy else int(x)))


def own_by(months, day, today):
    """Own money there by `day` (from the months of the plan): every month before its month, and its month's once
    payday has come (no payday: there all month)."""
    k = _month_index(day, today)
    if k < 0:
        return ZERO
    out = sum((m.budget for m in months[:k]), ZERO)
    if k < len(months) and (months[k].payday is None or months[k].payday <= day):
        out += months[k].budget
    return out


def _day_by_day(setup, bills):
    """What goes through one wallet, a day at a time: no two steps are open on a day that together would pass its daily
    limit — "৳50,000 on the 20th, the rest on the 21st". The one needed first goes first."""
    steps = {}
    for b in bills:
        mine = {}
        for p in b.parts:
            if p.route == "wallet":
                steps.setdefault(p.wallet.pk, []).append(p)
                mine.setdefault(p.wallet.pk, []).append(p)
        for ps in mine.values():
            if len({p.on for p in ps}) > 1:
                ps.sort(key=lambda p: p.on)
                lims = [x.day for x in setup.purses.limits[ps[0].wallet.pk].values() if x.day]
                for n, p in enumerate(ps, 1):
                    p.piece, p.a_day = (n, len(ps)), min(lims, default=ZERO)
    if not steps:
        return
    out = {}
    for b in bills:
        for p in b.parts:
            if p.kind == "held":
                out[p.wallet.pk] = out.get(p.wallet.pk, ZERO) + p.amount
    for w, ps in steps.items():
        if len(ps) < 2 and not out.get(w):
            continue
        most = setup.purses.limits[w]
        sides = [(most["in"].day, {setup.today: most["in"].day_used}, "sent"), (most["out"].day, {setup.today: most["out"].day_used + out.get(w, ZERO)}, "amount")]
        for p in sorted(ps, key=lambda p: (p.on, p.start)):
            d = p.start
            while d < p.on and any(lim and gone.get(d, ZERO) + getattr(p, name) > lim for lim, gone, name in sides):
                d += timedelta(days=1)
            p.start = d
            for _lim, gone, name in sides:
                gone[d] = gone.get(d, ZERO) + getattr(p, name)


def _needs(setup, way):
    """Days before a pay-by date this way has to be used."""
    return setup.lead if way.lead is None else way.lead


def _back(setup, card, day):
    """(the bill a purchase on `day` lands on, its pay-by date) — asked thousands of times for the same few days."""
    key = (card.pk, day)
    if key not in setup.memo:
        s = sv.bill_for(card, day)
        setup.memo[key] = (s, sv.due_for(card, s))
    return setup.memo[key]


def _day_for(setup, way, bill):
    """The day to use it for `bill`: a merchant their own days before the pay-by date, anything else on the bill's planned day."""
    return bill.pay_on if way.route != "merchant" or way.lead is None else max(setup.today, bill.due - timedelta(days=way.lead))


def _lead_for(setup, way, bill, on, late):
    """Part.lead: the days it was planned for — less on an extra day after it (a wallet's limit), or on a tight one."""
    if way.route == "merchant" and not late:
        return _needs(setup, way)
    need = LEAD if late else setup.lead
    return min(need, (bill.due - on).days) if on > max(setup.today, bill.due - timedelta(days=need)) else need


def _gained(bill, back_by):
    return max((back_by - bill.due).days, 1)


def _candidates(setup, rooms, bill, on, left=ZERO, sent=None, late=False, by_day=False):
    """The other cards that can pay part of `bill`: [(order, card pk, Way, that card's pay-by date)] — cheapest first, then the
    longest time to pay back. A card can be there more than once: through each merchant worth trying (choice.useful) on that
    merchant's own day, straight from it, and each wallet it can send through (which takes only so much a day: more of it on the
    days around `on`, Purses.days). The merchant you picked for this bill comes before all of them.
    Past a merchant's day (Way.lead days before the pay-by date: the planned day was missed, or the bill is late), the ways that
    still make it come first, then the quickest merchant. `late`: everything on day `on`, whatever days they need.
    `by_day`: by the cost of every day gained, instead of the cost."""
    key = ch.via_key(bill.card, bill.date) if setup.picks or setup.backup else None
    pick, instead, out = setup.picks.get(key), setup.backup.get(key), []
    for place, (pk, room) in enumerate(rooms.items()):       # (as good: in the cards' own order)
        if pk == bill.card.pk or room < ONE:
            continue
        card, ways, use = setup.cards[pk], [], setup.ways.get(pk, ())
        if instead is not None:                              # someone said no for this bill: the others
            use = [*instead, *(w for w in use if w.route != "merchant")]
        for w in ([pick, *(w for w in use if w.merchant != pick.merchant)] if pick else use):
            day = on if late else _day_for(setup, w, bill)
            back_by = _back(setup, card, day)[1]
            if back_by <= bill.due:
                continue                                     # its own bill would come first: no time gained
            need, mine = _needs(setup, w), w is pick
            rush = w.route == "merchant" and day > bill.due - timedelta(days=need)
            w = w.on_day(day)
            ways.append((w, w.rate + w.extra, back_by, (-1, 0) if mine else (1, need) if rush else (0, 0), need))
        s, back = _back(setup, card, on) if setup.purses is not None else (None, bill.due)
        if back > bill.due:
            days = [on]
            if setup.purses.days > 1:                        # the days before it on the same bill of that card, then those after it that still make it
                first = max(setup.today, sv.covers(card, s)[0])
                days += [d for n in range(1, setup.purses.days) if (d := on - timedelta(days=n)) >= first]
                days += [d for n in range(1, setup.purses.days) if (d := on + timedelta(days=n)) < bill.due and sv.bill_for(card, d) == s]
            ways += [(w, rate, back, (0, 0), setup.lead) for w, rate in setup.purses.ways(card, bill.card, min(left, room), days[:setup.purses.days], sent or {})]
        out += [((first, rate / _gained(bill, back_by) if by_day else rate, -(back_by - on).days, need, -room, place, n), pk, way, back_by) for n, (way, rate, back_by, first, need) in enumerate(ways)]
    return sorted(out, key=lambda x: x[0])


def needed_for(setup, months, overrides=None):
    """The least own money a month (in hundreds) that ends the card-to-card cycle within `months` months: after
    that, every bill is paid in full without another card. None if no amount can."""
    if not setup.bills:
        return None
    horizon = min(HORIZON, months + 14)

    def done(p):
        if not p.months or (p.free_by is None and len(p.months) < horizon):
            return False
        last = p.last_roll
        return last is None or p.months.index(last) < months

    def quick(s):
        return done(_run(setup, s, overrides, horizon))

    def ok(s):
        return done(simulate(setup, s, overrides, horizon))

    def least(ok, lo, hi):
        while hi - lo > 100:
            mid = Decimal(math.floor((lo + hi) / 200) * 100)
            if mid <= lo:
                break
            if ok(mid):
                hi = mid
            else:
                lo = mid
        return hi

    hi = Decimal(math.ceil((sum((b.amount for b in setup.bills), ZERO) + sum(setup.usual.values(), ZERO)) / 100) * 100)
    if not ok(hi):
        return None
    if ok(ZERO):
        return ZERO
    # nearly always the same with one walk as with all of simulate: looked for with the quick one, then checked
    at = least(quick, ZERO, hi) if quick(hi) else hi
    if at < hi and not ok(at):
        return least(ok, at, hi)
    return at if at <= 100 or not ok(at - 100) else least(ok, ZERO, at - 100)


def targets(setup, overrides=None):
    """How much own money a month ends the card-to-card cycle in 3, 6 and 12 months."""
    return ready.keep(setup, "targets", (overrides,), lambda: _targets(setup, overrides))


def _targets(setup, overrides):
    out = []
    for n in (3, 6, 12):
        need = needed_for(setup, n, overrides)
        if need and (not out or need < out[-1][1]):
            out.append((n, need))
    return out


def own_sources(user, bills, held=None):
    """Where to pay the own money of these bills from: the cheapest wallet that has it, with its charge (Part.src)."""
    from .charges import Book

    book, held = Book(user), balances_of(user) if held is None else held
    for b in bills:
        for p in b.parts:
            if p.kind == "own":
                routes = sv.pay_routes(user, p.amount, 1, b.card, book, held)
                p.src = routes[0] if routes and routes[0].known and routes[0].enough else None


def balances_of(user, setup=None, held=None):
    """What's in each wallet — with `setup`, less the card money waiting there for the bills: that isn't your own."""
    from apps.wallets.services import balances

    held = dict(balances(user) if held is None else held)
    for p in setup.held if setup else ():
        held[p.wallet.pk] = held.get(p.wallet.pk, ZERO) - p.left
    return held


# ── Clear sooner: a bit more of your own money each month ──────────────────────

SOONER = (1000, 2000, 3000, 5000, 7500, 10000, 15000, 20000, 25000, 30000, 40000, 50000, 75000, 100000, 150000, 200000)


def sooner(setup, monthly, overrides=None):
    """The plan at the usual amount, and with each extra in SOONER on top of it (months set by hand stay as they are):
    [(extra, Plan)] from 0. An extra that changes nothing the person sees (when merchants are needed until, when the
    cards are clear, the cut) is left out, and it stops once a merchant is needed this month at most (more only makes
    this month's step smaller) or the extra is more than all that's owed. Only the first entry when more money changes
    nothing."""
    if not setup.bills:
        return []
    out = [(ZERO, simulate(setup, monthly, overrides))]

    def seen(p):
        return (p.last_roll and p.last_roll.start, p.free_by, q(p.cost), q(p.short))

    for x in SOONER:
        p = simulate(setup, monthly + x, overrides)
        if seen(p) != seen(out[-1][1]):
            out.append((Decimal(x), p))
        if p.last_roll is None or p.last_roll is p.months[0] or x >= setup.total:
            break
    return out


LESS = (1000, 3000, 5000, 10000, 15000, 20000, 25000, 30000, 40000, 50000, 75000, 100000, 150000, 200000)


def slower(setup, monthly, overrides=None, now=None):
    """The other way: the plan with less of your own money each month — [(less, Plan)], the least money first, down to
    nothing at all. `now`: the plan at the usual amount."""
    if not setup.bills or monthly < ONE:
        return []
    out, was = [], now or simulate(setup, monthly, overrides)
    for x in [Decimal(x) for x in LESS if x < monthly][:8] + [monthly]:
        p = simulate(setup, monthly - x, overrides)
        if (p.last_roll and p.last_roll.start, p.free_by, q(p.cost), q(p.short)) != (was.last_roll and was.last_roll.start, was.free_by, q(was.cost), q(was.short)):
            out.append((x, p))
            was = p
    return out[::-1]


# ── Thinking of buying something? ────────────────────────────────────────────

def with_purchase(setup, card_pk, amount, on=None):
    """The same setup as if `amount` were spent on the card today (or on day `on`): it lands on the bill of that day
    and takes that much room from now on. (Pure: `setup` itself isn't changed.)"""
    import copy

    card = setup.cards[card_pk]
    amount = Decimal(amount)
    s = _lands_on(setup, card, on)
    bills = [copy.copy(b) for b in setup.bills]
    for b in bills:
        b.parts = []
        if b.card.pk == card_pk and b.date == s and not b.current:
            b.amount += amount
            break
    else:
        bills.append(PlanBill(card, s, sv.due_for(card, s), amount))
    rooms = dict(setup.rooms)
    if card_pk in rooms:
        rooms[card_pk] -= amount
    return dataclasses.replace(setup, bills=bills, rooms=rooms, total=setup.total + amount)


def _lands_on(setup, card, on=None):
    """The bill something bought on `card` today (or on day `on`) lands on — the same one the app puts it on once it's
    recorded (on the bill day itself, that day's bill: services.bills counts everything up to and including it)."""
    return sv.bill_for(card, max(on or setup.today, setup.today))


@dataclass
class WhatIf:
    """Buying `amount` on `card` today: does it fit, and how the plan changes."""
    card: object
    amount: Decimal
    free: Decimal                # free on the card now (None: no limit)
    before: Plan
    after: Plan
    bill: date = None            # the bill it lands on
    due: date = None

    @property
    def fits(self):
        return self.free is None or self.amount <= self.free

    @property
    def free_after(self):
        return None if self.free is None else self.free - self.amount

    @property
    def extra_cost(self):
        return self.after.cost - self.before.cost

    @property
    def short(self):
        return self.after.short > self.before.short

    @property
    def months_later(self):
        """How many months longer you need merchants (0: no change)."""
        a, b = self.before.own_from, self.after.own_from
        if a is None or b is None:
            return None if b is None and a is not None else 0
        return max((b.year - a.year) * 12 + b.month - a.month, 0)

    @property
    def tone(self):
        if not self.fits or self.short or self.months_later is None:
            return "critical"
        if self.months_later or self.extra_cost >= 1:
            return "warn"
        return "good"


def what_if(setup, monthly, overrides, card, amount, free):
    before = simulate(setup, monthly, overrides)
    after = simulate(with_purchase(setup, card.pk, amount), monthly, overrides) if card.pk in setup.cards else before
    s = _lands_on(setup, card)
    return WhatIf(card, Decimal(amount), free, before, after, s, sv.due_for(card, s))


def wallet_done(bill, p, back):
    """"Mark as done" for a step through a wallet: the form for the money sent there, which leads to the one for the bill
    (views.entry_add_view reads `pay…`), and then back."""
    from urllib.parse import urlencode

    from django.urls import reverse

    return reverse("card_entry_add", args=[p.card.pk, "cash"]) + "?" + urlencode({
        "wallet": p.wallet.pk, "amount": f"{p.sent:f}", "paycard": bill.card.pk, "payroute": p.out, "payamount": f"{p.amount:f}", "next": back})


def held_done(bill, p, back):
    """"Mark as done" for card money waiting in a wallet: the form for paying the bill from it, filled in."""
    from urllib.parse import urlencode

    from django.urls import reverse

    return reverse("card_entry_add", args=[bill.card.pk, "pay"]) + "?" + urlencode({
        "wallet": p.wallet.pk, "route": p.out, "amount": f"{p.amount:f}", "next": back})


# ── The saved monthly amount ─────────────────────────────────────────────────

def saved(profile, today):
    """(monthly, {month: amount}) from the profile, dropping months that are over."""
    data = (getattr(profile, "card_plan", None) or {}) if profile else {}
    try:
        monthly = Decimal(str(data.get("monthly", 0)))
    except Exception:
        monthly = ZERO
    now = month_key(today)
    months = {}
    for k, v in (data.get("months") or {}).items():
        try:
            if k >= now:
                months[k] = Decimal(str(v))
        except Exception:
            continue
    return max(monthly, ZERO), months


# ── How far you've come ──────────────────────────────────────────────────────

MILESTONES = (25, 50, 75, 100)


@dataclass
class Progress:
    """What you owed on all the cards when you started counting (`since`, card_plan["since"]) against now — worked out
    from what's recorded, so it's never out of date. Cards that owed then and owe nothing now are `cleared`."""
    since: date
    then: Decimal                # owed on all the cards at the start of `since` (EMIs still to come included)
    now: Decimal
    own: Decimal                 # your own money paid to the cards since then (from a wallet)
    cleared: list = field(default_factory=list)   # cards that owed then and are clear now

    @property
    def down(self):
        return self.then - self.now

    @property
    def up(self):
        return max(self.now - self.then, ZERO)

    @property
    def since_iso(self):
        return self.since.isoformat()

    @property
    def pct(self):
        """How much of `then` is paid off, 0–100 (whole: a glance)."""
        if self.then <= 0:
            return 0
        return max(0, min(100, int(self.down * 100 / self.then)))

    @property
    def milestone(self):
        """The highest of 25 · 50 · 75 · 100 % reached (0: none yet)."""
        return max((m for m in MILESTONES if self.pct >= m), default=0)

    @property
    def all_clear(self):
        return self.then > 0 and self.now < ONE

    @property
    def next_goal(self):
        """(the next of 25 · 50 · 75 · 100 %, how much less owed reaches it) — None once all is paid off."""
        for m in MILESTONES:
            if self.pct < m:
                return m, max(self.now - q(self.then * (100 - m) / 100), ZERO)
        return None


def since_from(data, today):
    """The day progress is counted from: card_plan["since"], else the first of last month."""
    try:
        d = date.fromisoformat((data or {}).get("since") or "")
        if d <= today:
            return d
    except (TypeError, ValueError):
        pass
    y, m = sv._step(today.year, today.month, -1)
    return date(y, m, 1)


def progress(user, today, states, since):
    """Progress from `since` (Progress). None when nothing was owed then — there's nothing to count against."""
    before = since - timedelta(days=1)
    then = now = ZERO
    cleared = []
    for st in states:
        t = max(sv._upto(st.events, before, "owed"), ZERO)
        n = max(st.owed, ZERO)
        then += t
        now += n
        if t >= ONE and n < ONE:
            cleared.append(st.card)
    if then < ONE:
        return None
    return Progress(since, then, now, card_money(user, today).own(since, today), cleared)


def cheers(prog, data):
    """What's worth a cheer that hasn't been dismissed (card_plan["cheered"]): [(key, kind, value)] — a card cleared
    ("card", Card), every card clear ("all", None), a milestone reached ("pct", 25…75). Keys use the card's name and
    the `since` day, not ids: a backup restored elsewhere gets new ids."""
    if prog is None:
        return []
    done = set((data or {}).get("cheered") or [])
    tag = prog.since.isoformat()
    out = []
    if prog.all_clear:
        out.append((f"all@{tag}", "all", None))
    else:
        out += [(f"card:{c.name}@{tag}", "card", c) for c in prog.cleared]
        if prog.milestone and prog.milestone < 100:
            out.append((f"pct:{prog.milestone}@{tag}", "pct", prog.milestone))
    return [x for x in out if x[0] not in done]


# ── This month's pace ────────────────────────────────────────────────────────

PACE_DAYS = 7            # the last week of the month: still to put in is worth a word


@dataclass
class Pace:
    """This month's own money: what the plan counts on (`meant`), what's in so far, and what's still to go to this
    month's bills (`bills`: [(card, amount, pay-by date)]) — "৳18,000 of ৳30,000 so far"."""
    month: date
    meant: Decimal
    so_far: Decimal
    bills: list
    days_left: int               # days left in the month after today

    @property
    def key(self):
        return month_key(self.month)

    @property
    def left(self):
        return sum((a for _c, a, _d in self.bills), ZERO)

    @property
    def kept(self):
        """Not needed this month: for the next bills."""
        return max(self.meant - self.so_far - self.left, ZERO)

    @property
    def pct(self):
        return max(0, min(100, int(self.so_far * 100 / self.meant))) if self.meant > 0 else 0

    @property
    def done(self):
        return self.left < ONE

    @property
    def behind(self):
        """The last week, and some of this month's bills still wait for your own money."""
        return self.days_left < PACE_DAYS and not self.done


def pace(plan, today):
    """This month's Pace (None when the plan counts on no own money this month)."""
    import calendar

    if not plan.months:
        return None
    m = plan.months[0]
    meant = plan.paid_now + m.budget + m.kept_before
    if meant < ONE:
        return None
    rows = {}
    for b in m.bills:
        for p in b.parts:
            if p.kind == "own" and p.amount > 0:
                c, a, d = rows.get(b.card.pk, (b.card, ZERO, b.due))
                rows[b.card.pk] = (c, a + p.amount, min(d, b.due))
    days_left = calendar.monthrange(today.year, today.month)[1] - today.day
    return Pace(m.start, meant, plan.paid_now, sorted(rows.values(), key=lambda x: x[2]), days_left)


# ── Your wins: the steps reached, with their days ────────────────────────────

def wins(states, prog, today):
    """Each step reached since prog.since, with the first day it was: [(day, kind, value)] newest first — "pct" (25 · 50 ·
    75 · 100 % of what was owed then paid off) and "card" (a card that owed then, clear). Worked out day by day from
    what's recorded (a step stays won even if new spending takes it back later)."""
    if prog is None or prog.then <= 0:
        return []
    start = prog.since - timedelta(days=1)
    evs = [sorted((e for e in st.events if start < e.date <= today), key=lambda e: e.date) for st in states]
    owed = [max(sv._upto(st.events, start, "owed"), ZERO) for st in states]
    raw = [sv._upto(st.events, start, "owed") for st in states]
    days = sorted({e.date for es in evs for e in es})
    idx = [0] * len(states)
    out, got = [], set()
    for d in days:
        for i, es in enumerate(evs):
            while idx[i] < len(es) and es[idx[i]].date <= d:
                raw[i] += es[idx[i]].owed
                idx[i] += 1
            if owed[i] >= ONE and raw[i] < ONE and ("card", i) not in got:
                got.add(("card", i))
                out.append((d, "card", states[i].card))
        total = sum((max(r, ZERO) for r in raw), ZERO)
        for m in MILESTONES:
            if ("pct", m) not in got and total <= prog.then * (100 - m) / 100:
                got.add(("pct", m))
                out.append((d, "pct", m))
    out.sort(key=lambda x: (x[0], x[1] == "pct", x[2] if x[1] == "pct" else 0), reverse=True)
    return out


# ── Your year on the cards ───────────────────────────────────────────────────

@dataclass
class YearJourney:
    """One calendar year of paying the cards off (the current one up to today): what was owed at its start and at its
    end, your own money that went in (month by month), the merchants' cut and card fees paid on the way, and the
    steps won (`wins`). For the card review page and a word in January."""
    year: int
    start: date
    end: date
    then: Decimal                # owed on all the cards when the year began
    now: Decimal                 # …and at its end (today, this year)
    own: Decimal                 # your own money paid to the cards in the year
    cut: Decimal                 # merchants' cuts on money taken through them
    fees: Decimal                # the card's fees for money taken out or a bill paid from another card
    charges: Decimal             # the bank's charges (interest, late fee, annual fee…)
    months: list                 # [(first of the month, own money paid)]
    wins: list = field(default_factory=list)       # plan.wins within the year

    @property
    def down(self):
        return self.then - self.now

    @property
    def up(self):
        return max(self.now - self.then, ZERO)

    @property
    def pct(self):
        return max(0, min(100, int(self.down * 100 / self.then))) if self.then > 0 else 0

    @property
    def best(self):
        """The month the most of your own money went in: (month, amount), or None."""
        m = max(self.months, key=lambda x: x[1], default=None)
        return m if m and m[1] >= ONE else None

    @property
    def top(self):
        return max((a for _m, a in self.months), default=ZERO)

    @property
    def bars(self):
        """[(month, amount, % of the best month)] for the chart."""
        top = self.top or ONE
        return [(m, a, round(float(a * 100 / top), 1)) for m, a in self.months]

    @property
    def cost(self):
        """What the year's card juggling cost: the merchants' cut, the card fees and the bank's charges."""
        return self.cut + self.fees + self.charges

    @property
    def empty(self):
        return self.then < ONE and self.own < ONE and self.now < ONE


def year_journey(user, year, today, states):
    """YearJourney for `year` (None for a year still to come)."""
    from django.db.models import Q, Sum

    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    if end < start:
        return None
    before = start - timedelta(days=1)
    then = sum((max(sv._upto(st.events, before, "owed"), ZERO) for st in states), ZERO)
    now = sum((max(sv._upto(st.events, end, "owed"), ZERO) for st in states), ZERO)
    money = card_money(user, today)
    own = money.own(start, end)
    t = CardEntry.objects.filter(card__user=user, date__gte=start, date__lte=end).aggregate(
        cut=Sum("fee", filter=Q(kind=EntryKind.MERCHANT)),
        fees=Sum("fee", filter=Q(kind=EntryKind.PAY, route=PayRoute.CARD) | Q(kind=EntryKind.CASH)),
        charges=Sum("amount", filter=Q(kind=EntryKind.CHARGE)))
    cut, fees, charges = (t[k] or ZERO for k in ("cut", "fees", "charges"))
    by_month = money.own_by_month(start, end)
    months = [(date(year, k, 1), by_month.get(k, ZERO)) for k in range(1, end.month + 1)]
    won = wins(states, Progress(start, then, now, own), end) if then >= ONE else []
    return YearJourney(year, start, end, then, now, own, cut, fees, charges, months, won)


# ── Was the merchant on time? ────────────────────────────────────────────────

ASK_DAYS = 10            # a bill a merchant was to pay (or cash to hand back) is asked about this long after its day
ASK_KEEP = 60            # answers remembered (card_plan["asked"], card_plan["cash_late"])


def ask_key(x):
    """What an answer is saved under in card_plan["asked"]: a bill paid by a merchant — the card's name, the day and
    the amount; cash handed back (MerchantReturn) — "back", the merchant's name, the day and the amount. Not ids: a
    backup restored elsewhere gets new ids."""
    if isinstance(x, CardEntry):
        return f"{x.card.name}|{x.date.isoformat()}|{x.amount:f}"
    return f"back|{x.merchant.name}|{x.date.isoformat()}|{x.amount:f}"


def merchant_asks(user, today, data):
    """What a merchant was to do, marked done on the day itself (or before it): from the day after, ask whether they
    really did — on time, later (which day) or not yet. Oldest first:
      · a bill they were to pay (CardEntry, `.ask = "bill"`, `.due` = the pay-by date of the bill it pays) — the answers
        fill in their record (merchant_record);
      · cash they were to hand back (MerchantReturn, `.ask = "back"`) — a late one is kept in card_plan["cash_late"]."""
    from apps.core.once import once

    asked = frozenset((data or {}).get("asked") or [])
    return list(once(("merchant_asks", user.pk, today, asked), lambda: _merchant_asks(user, today, asked)))


def _merchant_asks(user, today, asked):
    from django.utils.timezone import localtime

    from .models import MerchantReturn

    since = today - timedelta(days=ASK_DAYS)
    out = []
    for e in (CardEntry.objects.filter(card__user=user, kind=EntryKind.PAY, route=PayRoute.MERCHANT, merchant__isnull=False,
                                       date__lt=today, date__gte=since).select_related("card", "merchant")):
        if localtime(e.created_at).date() > e.date or ask_key(e) in asked:
            continue                     # entered afterwards (they knew by then), or answered
        e.ask, e.due = "bill", sv.due_for(e.card, sv.bill_before(e.card, sv.bill_for(e.card, e.date)))
        out.append(e)
    for r in MerchantReturn.objects.filter(merchant__user=user, date__lt=today, date__gte=since, amount__gte=ONE) \
            .select_related("merchant", "wallet"):
        if localtime(r.created_at).date() > r.date or ask_key(r) in asked:
            continue
        r.ask = "back"
        out.append(r)
    out.sort(key=lambda x: (x.date, x.ask, x.pk))
    return out


def remember_ask(data, x, late_days=0, was=None):
    """card_plan with this answer kept (the last ASK_KEEP). Cash handed back `late_days` after the day it was marked
    (`was`) is kept in card_plan["cash_late"]: [merchant's name, that day, days late]."""
    data = dict(data or {})
    keys = [k for k in (data.get("asked") or []) if k != ask_key(x)] + [ask_key(x)]
    data["asked"] = keys[-ASK_KEEP:]
    if late_days > 0 and was is not None:
        data["cash_late"] = ((data.get("cash_late") or []) + [[x.merchant.name, was.isoformat(), late_days]])[-ASK_KEEP:]
    return data


def cash_late(data, name, today):
    """[(the day the cash was marked, days late)] for the merchant called `name`, within LATE_DAYS, newest first."""
    out = []
    for row in (data or {}).get("cash_late") or []:
        try:
            n, d, days = row[0], date.fromisoformat(row[1]), int(row[2])
        except (TypeError, ValueError, IndexError):
            continue
        if n == name and d >= today - timedelta(days=LATE_DAYS):
            out.append((d, days))
    return sorted(out, reverse=True)


# ── Who pays on time: the merchants side by side ─────────────────────────────

@dataclass
class BoardRow:
    """One merchant on the check page's "Who pays on time": their cut, and how they've done (merchant_record, the
    answers about cash handed back)."""
    merchant: Merchant
    rate: Decimal
    on_time: int = 0             # bills paid by the pay-by date, the last year
    late: list = field(default_factory=list)       # [(card, pay-by date, days late)] within LATE_DAYS
    cash: int = 0                # cash handed back, the last year
    cash_late: list = field(default_factory=list)  # [(day, days late)] within LATE_DAYS
    best: bool = False
    turn: object = None          # turnaround.Turn: how long they take to give the money back
    word: object = None          # choice.Word: how they've kept the times they gave themselves

    @property
    def tone(self):
        if self.late or self.cash_late or (self.word and self.word.safe):
            return "warn"
        return "good" if self.on_time or self.cash else "muted"

    @property
    def worst(self):
        return max([d for _c, _due, d in self.late] + [d for _d, d in self.cash_late] + [self.word.safe if self.word else 0], default=0)


def merchant_board(user, merchants, states, data, today):
    """BoardRow for each merchant ([(Merchant, rate)]): never late first, then new ones, then those late lately — the
    cheapest first within each. The cheapest never-late one with a record is the `best` pick."""
    from django.db.models import Count

    from .models import MerchantReturn

    records = merchant_record(states, today)
    cash = dict(MerchantReturn.objects.filter(merchant__user=user, date__gte=today - timedelta(days=365), date__lte=today)
                .values_list("merchant").annotate(n=Count("id")).values_list("merchant", "n"))
    held = sv.merchant_rows(user, today)
    rows, turned, words = [], tr.turns(held, today, data), ch.words(held, moment_of(today), None, data)
    for m, rate in merchants:
        r = records.get(m.pk)
        rows.append(BoardRow(m, Decimal(rate), r.on_time if r else 0, r.recent if r else [], cash.get(m.pk, 0),
                             cash_late(data, m.name, today), turn=turned.get(m.pk), word=words.get(m.pk)))
    order = {"good": 0, "muted": 1, "warn": 2}
    rows.sort(key=lambda x: (order[x.tone], x.rate, x.worst, max(x.turn.safe, 1) if x.turn else 1, -(x.on_time + x.cash), x.merchant.name))
    if rows and rows[0].tone == "good" and len(rows) > 1:
        rows[0].best = True
    return rows


# ── Keeping them clear: card debt that builds up again ───────────────────────

GUARD_DAYS = 365         # a clearing this long ago doesn't count any more


@dataclass
class Guard:
    """Every card was clear on `cleared_on` (paid off — something was owed before), and `owed` is on them again now:
    "৳40,000 on your cards since you cleared them". `due` is the first pay-by date it has to be paid by, `bills` what
    that comes to; `needs_merchant`: your own money doesn't cover it — the plan uses another card again. `family`: what
    each add-on card holder spent since then (less their refunds), the most first — [(name, amount)]."""
    cleared_on: date
    owed: Decimal
    due: date = None
    bills: Decimal = ZERO
    needs_merchant: bool = False
    family: list = field(default_factory=list)
    family_cards: dict = field(default_factory=dict)       # {name: their add-on card} — for "Cap Mitu at ৳10,000 a month"

    def caps(self):
        """[(name, amount, add-on card, cap suggestions)] for the family rows."""
        out = []
        for name, a in self.family:
            card = self.family_cards.get(name)
            tips = []
            if card is not None and card.month_cap is None:
                for share in (Decimal("0.5"), Decimal("0.75")):
                    x = max((a * share // 1000) * 1000, Decimal(1000))
                    if x not in tips:
                        tips.append(x)
            out.append((name, a, card, tips))
        return out

    @property
    def tone(self):
        return "warn" if self.needs_merchant else "info"


def guard(states, today, plan=None):
    """Guard — or None: never cleared (or not within GUARD_DAYS), or nothing owed again."""
    evs = sorted(((e.date, e.owed) for st in states for e in st.events if e.date <= today), key=lambda x: x[0])
    total, had, cleared = ZERO, False, None
    i = 0
    while i < len(evs):
        d = evs[i][0]
        while i < len(evs) and evs[i][0] == d:
            total += evs[i][1]
            i += 1
        if total >= ONE:
            had = True
        elif had:
            cleared = d                  # clear at the end of this day, after owing before
    owed = sum((max(st.owed, ZERO) for st in states), ZERO)
    if cleared is None or owed < ONE or (today - cleared).days > GUARD_DAYS:
        return None
    g = Guard(cleared, owed)
    dues = [(st.to_pay.due, st.to_pay.left) for st in states if st.to_pay and st.to_pay.left >= ONE]
    dues += [(st.next_due, st.next_new) for st in states if getattr(st, "next_new", ZERO) >= ONE and st.next_due]
    if dues:
        g.due = min(d for d, _a in dues)
        g.bills = sum((a for d, a in dues if d == g.due), ZERO)
    g.needs_merchant = bool(plan is not None and plan.last_roll)
    g.family = family_since(states, cleared, today, g.family_cards)
    return g


def family_since(states, after, today, cards=None):
    """What each add-on card holder (CardEntry.holder) put on the cards after `after` up to today, less their refunds:
    [(name, amount)], the most first — only those with something left. `cards`: a dict to fill with {name: the add-on
    card they spent the most on} (to offer a monthly cap)."""
    kinds = (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT, EntryKind.REFUND)
    sums, by_card = {}, {}
    for st in states:
        for e in st.events:
            x = e.entry
            if (x is not None and x.holder_id and x.kind in kinds and e.kind != "pay_other" and after < e.date <= today
                    and e.owed):
                sums[x.holder.name] = sums.get(x.holder.name, ZERO) + e.owed
                by_card[x.holder] = by_card.get(x.holder, ZERO) + e.owed
    if cards is not None:
        for h, a in sorted(by_card.items(), key=lambda r: r[1]):
            if h.is_active:
                cards[h.name] = h
    return sorted(((n, a) for n, a in sums.items() if a >= ONE), key=lambda r: (-r[1], r[0]))


# ── A bill just made: what it is, and how the plan pays it ───────────────────

FRESH_DAYS = 3           # a bill made this many days ago or fewer is "new" — the statement-day word


@dataclass
class FreshBill:
    """A card's bill made in the last FRESH_DAYS days, still to pay: "Your City Amex bill is ready: ৳1,83,198, pay by
    25 Dec — your plan covers it from your own money". `bill`: the plan's PlanBill for it (None without a plan)."""
    card: object
    made: date
    due: date
    amount: Decimal
    bill: PlanBill = None
    bill_total: Decimal = None       # the bill's own figure (what the bank's statement should say)

    @property
    def checked(self):
        """The bank's statement typed in for it (the bill check), with `ok`: does it say the same? None if not yet."""
        from .models import BillCheck

        c = BillCheck.objects.filter(card=self.card, bill_date=self.made).order_by("-id").first()
        if c is not None:
            c.ok = self.bill_total is not None and abs(c.total - self.bill_total) < ONE
        return c

    def _parts(self, kind):
        return [p for p in (self.bill.parts if self.bill else []) if p.kind == kind]

    @property
    def own(self):
        return sum((p.amount for p in self._parts("own")), ZERO)

    @property
    def merchants(self):
        """[(Merchant, amount)] — money merchants owe you that pays it."""
        return [(p.merchant, p.amount) for p in self._parts("merchant")]

    @property
    def held(self):
        """[Part] — card money waiting in a wallet."""
        return self._parts("held")

    @property
    def rolls(self):
        """[Part] — through another card."""
        return self._parts("roll")

    @property
    def short(self):
        return sum((p.amount for p in self._parts("short")), ZERO)

    @property
    def all_own(self):
        return self.bill is not None and self.own >= ONE and not self.merchants and not self.held and not self.rolls and self.short < ONE

    @property
    def tone(self):
        if self.short >= ONE:
            return "warn"
        return "good" if self.all_own else "info"


def fresh_bills(states, plan, today):
    """FreshBill for each card whose bill was made in the last FRESH_DAYS days and isn't paid yet, soonest due first."""
    out = []
    for st in states:
        b = st.to_pay
        if b is None or b.left < ONE or not 0 <= (today - b.date).days <= FRESH_DAYS or b.due < today:
            continue
        pb = next((x for x in plan.bills if x.current and x.card.pk == st.card.pk and x.date == b.date), None) if plan else None
        out.append(FreshBill(st.card, b.date, b.due, b.left, pb, b.closing))
    return sorted(out, key=lambda f: (f.due, f.card.name))


TOLD_KEEP_DAYS = 60       # a heads-up sent is remembered this long (card_plan["told"])


def told_from(data):
    """The heads-ups you've sent merchants: {Glance.tell_key: the day}."""
    out = {}
    for k, v in ((data or {}).get("told") or {}).items():
        try:
            out[k] = date.fromisoformat(v)
        except (TypeError, ValueError):
            continue
    return out



# ── Does the plan cover the bills due soon? ──────────────────────────────────

@dataclass
class Cover:
    """How the plan pays every bill due by `until`, when it can: the answer to "short for the bills due by 2 Jan"."""
    until: date
    own: Decimal = ZERO
    ready: Decimal = ZERO        # money merchants hold, and card money kept in the wallets
    rolls: list = field(default_factory=list)      # [(Part, card whose bill it pays)]

    @property
    def by(self):
        """The first day one of the steps through another card has to be done."""
        return min((p.on for p, _c in self.rolls), default=None)


def cover(plan, until):
    """Cover — or None: no plan, nothing due by then, or some of it can't be paid."""
    if plan is None or until is None:
        return None
    due = [b for b in plan.bills if b.due <= until]
    if not due or any(b.short >= ONE for b in due):
        return None
    out = Cover(until)
    for b in due:
        out.own += b.own
        out.ready += b.from_merchants + b._sum("held")
        out.rolls += [(p, b.card) for p in b.parts if p.kind == "roll"]
    return out


def cover_text(c, wallets=None):
    """ "৳30,000 from your own money · ৳1,82,742 on UCB through Rahim Store, by 31 Dec." """
    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    from apps.core.templatetags.ui import money

    bits = []
    if c.ready >= 1:
        bits.append(_("%(a)s from merchants and money kept for bills") % {"a": money(c.ready)})
    if c.own >= 1:
        bits.append(_("%(a)s from your own money") % {"a": money(c.own)})
    for p, _card in c.rolls:
        v = {"a": money(p.charge), "c": p.card.name, "m": p.merchant.name if p.merchant else p.wallet.name if p.wallet else "", "d": date_format(p.on, "j M")}
        bits.append((_("%(a)s on %(c)s through %(m)s, by %(d)s") if v["m"] else _("%(a)s on %(c)s, by %(d)s")) % v)
    text = " · ".join(bits) + "."
    if wallets is not None and c.own - wallets >= 1:
        text += " " + _("Your wallets here show %(a)s, so have the %(b)s ready.") % {"a": money(wallets), "b": money(c.own)}
    return text
