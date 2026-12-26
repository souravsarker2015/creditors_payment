"""A month looked back on: what the pay plan said, what you did, and what the difference cost or saved.

What the plan said is written down when the month begins (PlanMonthSaid; `remember`) — the worker does it each morning, and so
does opening the cards' page or the plan — and what a change of your own makes of it (a new amount, the salary's answer) is put on
top. Begun in the middle of a month, it's what's done already plus the plan for the rest: both columns are always the whole month.

Both sides count the same things:
  own      your own money paid to the cards (held.py: card money isn't yours). A bill paid early belongs to the month its pay-by
           date is in, as in the plan: the 2 January bill paid on 30 December is January's money
  through  what went through merchants, wallets and other cards
  cost     the merchants' cuts, the cards' fees for sending money or paying a bill, a wallet's charge for card money it sent on
  late     the bank's late fee and interest: the plan never has any

The difference splits up exactly, with r a cost per taka sent through:
  what it cost − what the plan said = late + (through − planned) × r planned + through × (r − r planned)
"""
import calendar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import plan as pl
from . import services as sv
from .held import card_money
from .models import CardEntry, ChargeType, EntryKind, PayRoute, PlanMonthSaid

ZERO = Decimal(0)
ONE = Decimal(1)
CENT = Decimal("0.01")
LATE = (ChargeType.LATE, ChargeType.INTEREST)
TRAIL = 6                    # months in the chart of what was left to pay off
SMALL = Decimal(10)          # a difference under this isn't worth a sentence
WORD_DAYS = 10               # the word about the month just ended shows this many days


def _end(month):
    return month.replace(day=calendar.monthrange(month.year, month.month)[1])


# ── What was done ────────────────────────────────────────────────────────────

@dataclass
class Done:
    own: Decimal = ZERO
    through: Decimal = ZERO
    cost: Decimal = ZERO
    late: Decimal = ZERO
    bought: Decimal = ZERO       # new purchases, less refunds
    then: Decimal = ZERO         # owed when the month began…
    now: Decimal = ZERO          # …and at its end (or today)

    @property
    def total(self):
        return self.cost + self.late


def _to_bills(st, held, today):
    """[(the bill, the payment, how much of it went to this bill)] for every bill of a card: a payment goes to the bill waiting
    then, and what's more than it to the next one (nobody's here)."""
    for b in st.bills:
        left, last = b.closing, min(sv.cutoff(st.card, sv.bill_after(st.card, b.date)), today)
        for e in st.events:                                  # in day order
            if left <= 0 or e.date > last:
                break
            if e.date > sv.cutoff(st.card, b.date) and e.kind == EntryKind.PAY and e.billable < 0:
                a = min(-e.billable, left)
                left -= a
                yield b, e, a


def _own_of(entry, amount, held):
    """How much of this payment was your own money."""
    if entry is None or entry.route in (PayRoute.MERCHANT, PayRoute.CARD) or entry.in_usd:
        return ZERO
    return amount - min(held.covered.get(entry.pk, ZERO), amount)


def done(user, start, end, states, today, held=None):
    held = held or card_money(user, today)
    rows = CardEntry.objects.filter(card__user=user, date__gte=start, date__lte=end)
    total = lambda qs, f: qs.aggregate(t=Sum(f))["t"] or ZERO
    mine = rows.filter(kind=EntryKind.MERCHANT, holder__isnull=True)                          # its amount has the cut in it
    fee_on_top = rows.filter(Q(kind=EntryKind.CASH) | Q(kind=EntryKind.PAY, route=PayRoute.CARD))
    fees = total(fee_on_top, "fee")
    x = Done(own=held.own(start, end), through=total(mine, "amount") + total(fee_on_top, "amount") + fees, cost=total(mine, "fee") + fees)
    month_end = _end(start)
    for st in states:
        for b, e, a in _to_bills(st, held, today):
            early, this = start <= e.date <= end and b.due > month_end, start <= b.due <= month_end and e.date < start
            if early or this:
                x.own += _own_of(e.entry, a, held) * (-1 if early else 1)
    # a wallet's charge for card money it sent on to a bill
    x.cost += total(rows.filter(kind=EntryKind.PAY, pk__in=[pk for pk, d, _a in held.pays if start <= d <= end and held.covered.get(pk)]), "fee")
    x.late = total(rows.filter(kind=EntryKind.CHARGE, charge_type__in=LATE), "amount")
    x.bought = total(rows.filter(kind=EntryKind.SPEND), "amount") - total(rows.filter(kind=EntryKind.REFUND), "amount")
    x.then = sum((max(sv._upto(st.events, start - timedelta(days=1), "owed"), ZERO) for st in states), ZERO)
    x.now = sum((max(sv._upto(st.events, end, "owed"), ZERO) for st in states), ZERO)
    return x


# ── What the plan said ───────────────────────────────────────────────────────

def how(b):
    """[[kind, amount, who]]: how the plan pays a bill, its pieces of one kind together."""
    out = {}
    for p in b.parts:
        who = p.merchant.name if p.merchant else ""
        if p.kind == "roll":
            who = _("%(c)s and %(m)s") % {"c": p.card.name, "m": p.merchant.name} if p.merchant else p.card.name
        elif p.kind == "held":
            who = p.wallet.name
        out[(p.kind, who)] = out.get((p.kind, who), ZERO) + p.amount
    return [[k, f"{a:.2f}", who] for (k, who), a in out.items()]


def _rest(plan, today):
    """What the plan still has for this month: {"own", "through", "cost"} and its bills."""
    month, end = today.replace(day=1), _end(today)
    own = through = cost = ZERO
    bills = []
    for b in plan.bills:
        for p in b.parts:
            if p.kind == "own" and (b.due <= end or p.before and p.before <= end):            # (before its bill day: this month's payment)
                own += p.amount
            elif p.kind == "roll" and p.on and p.on <= end:
                through, cost = through + p.charge, cost + p.cut
            elif p.kind == "held":
                cost += p.cut
        if month <= b.due <= end:
            bills.append({"card": b.card.name, "date": b.date.isoformat(), "due": b.due.isoformat(), "amount": f"{b.amount:.2f}", "how": how(b)})
    return {"own": own.quantize(CENT), "through": through.quantize(CENT), "cost": cost.quantize(CENT)}, bills


def remember(user, today, plan=None, was=None, states=None):
    """Write down what the plan says for this month, once: what's done already and the plan for the rest. Later, when you change
    the plan yourself, give it as it `was` and as it is now (`plan`): only what your change makes of the rest is put on top —
    what went another way before it stays a difference. Nothing without a plan of your own. Returns the row, or None."""
    from apps.accounts.models import UserProfile

    month = today.replace(day=1)
    old = PlanMonthSaid.objects.filter(user=user, month=month).first()
    if old is not None and (was is None or plan is None):
        return old
    if old is not None:
        (now, bills), (before, _b) = _rest(plan, today), _rest(was, today)
        for k in ("own", "through", "cost"):
            setattr(old, k, max(getattr(old, k) + now[k] - before[k], ZERO))
        have = {(b["card"], b["date"]) for b in bills}         # the bills paid already aren't in the plan any more: as they were said
        old.bills = [b for b in old.bills if isinstance(b, dict) and (b.get("card"), b.get("date")) not in have] + bills
        old.save()
        return old
    profile = UserProfile.objects.filter(user=user).first()
    data = (profile.card_plan if profile else None) or {}
    if "monthly" not in data and not data.get("months"):
        return None
    states = sv.states(user, today) if states is None else states
    if not states:
        return None
    if plan is None:
        plan = pl.simulate_kept(pl.prepare(user, today, states), *pl.saved(profile, today))
    got, bills = _rest(plan, today)
    so_far = done(user, month, today, states, today)
    for k in got:
        got[k] = max(got[k] + getattr(so_far, k), ZERO)
    row, _made = PlanMonthSaid.objects.get_or_create(user=user, month=month, defaults={
        **got, "bills": bills, "made_on": today, "free_by": plan.free_by, "clear_known": True})
    return row


# ── Side by side ─────────────────────────────────────────────────────────────

@dataclass
class BillLine:
    card: str
    due: date
    amount: Decimal              # as the bank's bill had it (or, still to be made, as the plan did)
    said: list                   # [words]
    did: list
    state: str                   # "paid" · "late" · "part" · "missed" · "open"
    on: date = None              # the day it was paid in full
    pk: int = None               # the card's


@dataclass
class Closer:
    """How much closer to clear the month brought you: what was left to pay off when it began and at its end, and the day the cards
    would be clear, as the plan had it then and has it now."""
    then: Decimal                # left to pay off (`left`) when the month began…
    now: Decimal                 # …and at its end, or today
    held: Decimal                # with merchants at its end: already taken off `now`
    was_by: date = None          # clear by, when it began,
    is_by: date = None           # …and at its end: None with `known` — not within 3 years
    known: bool = False          # both of those days are on record
    trail: list = field(default_factory=list)      # [(the last day of a month, left to pay off)], the oldest first

    @property
    def down(self):
        return self.then - self.now

    @property
    def size(self):
        return abs(self.down)

    @property
    def clear(self):
        return self.now < ONE

    @property
    def pct(self):
        """How much of what was left the month took off."""
        return max(0, min(100, int(self.down * 100 / self.then))) if self.then >= ONE else 0

    @property
    def tone(self):
        return "good" if self.clear or self.down >= SMALL or self.sooner[0] and not self.sooner[1] else "warn" if self.down <= -SMALL else "muted"

    @property
    def sooner(self):
        """("2 months sooner", is it worse?) — ("", False) when it's the same day or not known."""
        if not self.known or self.was_by == self.is_by:
            return "", False
        if self.is_by is None:
            return _("much later"), True
        if self.was_by is None:
            return _("within 3 years now"), False
        return apart(self.is_by, self.was_by)

    @property
    def words(self):
        """The month in one line: "৳12,000 closer to clear · Cards clear by 3 March 2027 (2 months sooner)". "" with nothing to say."""
        if self.then < ONE and self.now < ONE:
            return ""
        if self.clear:
            return _("All your cards are clear")
        a = money(self.size)
        out = (_("%(a)s closer to clear") % {"a": a} if self.down >= ONE else _("%(a)s more to pay off") % {"a": a} if self.down <= -ONE else
               _("As much left as before"))
        if self.known:
            out += " · " + (_("Cards clear by %(d)s") % {"d": date_format(self.is_by, "j M Y")} if self.is_by else _("Cards clear in more than 3 years"))
            if self.sooner[0]:
                out += f" ({self.sooner[0]})"
        return out

    @property
    def bars(self):
        """[(day, amount, % of the most)] for the chart."""
        top = max((a for _d, a in self.trail), default=ZERO) or ONE
        return [(d, a, round(float(a * 100 / top), 1)) for d, a in self.trail]


def apart(new, old):
    """("3 months sooner", is it worse?) between two days — in days when they're in the same month."""
    k = (old.year - new.year) * 12 + old.month - new.month
    if k:
        return ((ngettext("%(n)s month sooner", "%(n)s months sooner", k) if k > 0 else ngettext("%(n)s month later", "%(n)s months later", -k)) % {"n": abs(k)}, k < 0)
    d = (old - new).days
    if not d:
        return "", False
    return (ngettext("%(n)s day sooner", "%(n)s days sooner", d) if d > 0 else ngettext("%(n)s day later", "%(n)s days later", -d)) % {"n": abs(d)}, d < 0


def left(user, day, states):
    """(left to pay off at the end of `day`, how much merchants held then): what the cards owed, less the money merchants still had to
    give back. A bill sent on through a merchant is on two cards until they pay it — that isn't more debt."""
    owed = sum((max(sv._upto(st.events, day, "owed"), ZERO) for st in states), ZERO)
    held = min(sum((max(r.owed, ZERO) for r in sv.merchant_rows(user, day)), ZERO), owed)
    return owed - held, held


def closer(user, month, today, states, plan=None, months=TRAIL):
    """Closer for `month`. `plan`: a callable giving today's plan — only asked when the month's end is now."""
    month = month.replace(day=1)
    end, before = _end(month), month - timedelta(days=1)
    upto = min(end, today)
    trail, day = [], upto
    for _k in range(months):
        trail.append((day, *left(user, day, states)))
        day = day.replace(day=1) - timedelta(days=1)
    now, held = trail[0][1:]
    then = trail[1][1] if len(trail) > 1 else left(user, before, states)[0]
    rows = [(d, a) for d, a, _h in reversed(trail)]
    while rows and rows[0][1] < ONE:                         # before there was anything on the cards
        rows.pop(0)
    x = Closer(then, now, held, trail=rows if len(rows) > 1 else [])
    said = {r.month: r for r in PlanMonthSaid.objects.filter(user=user, month__in=[month, end + timedelta(days=1)])}
    was, after = said.get(month), said.get(end + timedelta(days=1))
    if was is None or not was.clear_known:
        return x
    x.was_by = was.free_by
    if after is not None and after.clear_known:
        x.is_by, x.known = after.free_by, True
    elif plan is not None and today <= end + timedelta(days=WORD_DAYS) and (p := plan()) is not None:
        x.is_by, x.known = p.free_by, True
    return x


@dataclass
class Review:
    month: date
    end: date
    so_far: bool
    did: Done
    said: PlanMonthSaid = None
    bills: list = field(default_factory=list)
    today: date = None
    closer: Closer = None

    @property
    def diff(self):
        """What it cost more (+) or less (−) than the plan said."""
        return (self.did.total - self.said.cost).quantize(CENT) if self.said else ZERO

    @property
    def size(self):
        return abs(self.diff)

    @property
    def tone(self):
        return "good" if self.diff < SMALL else "warn"

    @property
    def from_later(self):
        """The plan was made some days into the month."""
        return bool(self.said and self.said.made_on.day > 3)

    @property
    def empty(self):
        d = self.did
        return not self.bills and self.said is None and not (d.own or d.through or d.late)

    @property
    def on_time(self):
        return sum(1 for b in self.bills if b.state == "paid")

    @property
    def came_due(self):
        return sum(1 for b in self.bills if b.state != "open")

    @property
    def own_diff(self):
        return self.did.own - self.said.own if self.said else ZERO

    @property
    def rates(self):
        """(planned, real): what every ৳100 sent through a merchant or another card cost. None without any."""
        r = lambda cost, through: (cost * 100 / through).quantize(CENT) if through >= ONE else None
        return (r(self.said.cost, self.said.through) if self.said else None), r(self.did.cost, self.did.through)

    @property
    def parts(self):
        """`diff` split up: (late fees and interest, more or less sent through, a dearer or cheaper way). They add up to it."""
        if not self.said:
            return ZERO, ZERO, ZERO
        s, d = self.said, self.did
        planned = s.cost / s.through if s.through >= ONE else None
        if planned is None:                                 # nothing was to go through: whatever did is "more sent"
            return d.late, (d.cost - s.cost).quantize(CENT), ZERO
        more = ((d.through - s.through) * planned).quantize(CENT)
        return d.late, more, (d.cost - s.cost - more).quantize(CENT)

    @property
    def why(self):
        """[(tone, sentence)] the biggest first."""
        if not self.said or self.so_far:
            return []
        late, more, way = self.parts
        out = []
        if late >= ONE:
            out.append((late, "warn", _("Late fee and interest: %(a)s. The plan has none, because every bill is paid in full by its date.") % {"a": money(late)}))
        if abs(more) >= SMALL:
            gap = abs(self.did.through - self.said.through)
            own = self.own_diff
            if more > 0:
                text = _("%(a)s more went through merchants and other cards than planned: %(c)s more in cuts and charges.") % {"a": money(gap), "c": money(more)}
                if own <= -100:
                    text += " " + _("You put in %(a)s less of your own money than planned.") % {"a": money(-own)}
            else:
                text = _("%(a)s less went through merchants and other cards than planned: %(c)s saved.") % {"a": money(gap), "c": money(-more)}
                if own >= 100:
                    text += " " + _("You put in %(a)s more of your own money than planned.") % {"a": money(own)}
            out.append((abs(more), "warn" if more > 0 else "good", text))
        if abs(way) >= SMALL:
            a, b = self.rates
            text = (_("The way you used was dearer than the plan counted: %(b)s%% instead of %(a)s%%. That cost %(c)s.") if way > 0 else
                    _("The way you used was cheaper than the plan counted: %(b)s%% instead of %(a)s%%. That saved %(c)s.")) % {
                        "a": _rate(a), "b": _rate(b or ZERO), "c": money(abs(way))}
            out.append((abs(way), "warn" if way > 0 else "good", text))
        return [(t, x) for _a, t, x in sorted(out, key=lambda r: -r[0])]

    @property
    def headline(self):
        m = date_format(self.month, "F")
        if self.said is None:
            return _("%(m)s: %(a)s of your own money paid to the cards, %(c)s in cuts, charges and late fees.") % {
                "m": m, "a": money(self.did.own), "c": money(self.did.total)}
        if self.so_far:
            return _("%(m)s so far: %(a)s of %(b)s of your own money paid, and %(c)s of the planned %(d)s in cuts and charges.") % {
                "m": m, "a": money(self.did.own), "b": money(self.said.own), "c": money(self.did.total), "d": money(self.said.cost)}
        if self.size < SMALL:
            return _("%(m)s went just as the plan said: %(c)s in cuts and charges.") % {"m": m, "c": money(self.did.total)} if self.did.total >= ONE else \
                _("%(m)s went just as the plan said, and it cost nothing.") % {"m": m}
        return (_("%(m)s cost %(a)s more than the plan said.") if self.diff > 0 else _("%(m)s cost %(a)s less than the plan said.")) % {"m": m, "a": money(self.size)}


def _rate(x):
    return f"{x or ZERO:f}".rstrip("0").rstrip(".") if "." in f"{x or ZERO:f}" else f"{x or ZERO:f}"


def say(kind, amount, who):
    a = money(amount)
    return {"own": _("%(a)s of your own"), "roll": _("%(a)s through %(w)s"), "merchant": _("%(a)s that %(w)s owes you"), "held": _("%(a)s waiting in %(w)s"),
            "short": _("%(a)s couldn't be paid")}.get(kind, "%(a)s") % {"a": a, "w": who}


def _paid_how(pays, held):
    """{(kind, who): amount}: how the bill was really paid — your own money, card money from a wallet, a merchant, another card."""
    out = {}
    for ev, a in pays:
        e = ev.entry
        if e is None:
            continue
        if e.route == PayRoute.MERCHANT:
            k = ("merchant", e.merchant.name if e.merchant else _("a merchant"))
            out[k] = out.get(k, ZERO) + a
        elif e.route == PayRoute.CARD:
            k = ("roll", e.from_card.name if e.from_card else _("another card"))
            out[k] = out.get(k, ZERO) + a
        else:
            got = min(held.covered.get(e.pk, ZERO), a)
            if got:
                k = ("held", e.wallet.name if e.wallet else "")
                out[k] = out.get(k, ZERO) + got
            if a - got > 0:
                out[("own", "")] = out.get(("own", ""), ZERO) + a - got
    return out


def _lines(states, month, end, today, said, held):
    told = {(b.get("card"), b.get("date")): b for b in (said.bills if said else []) if isinstance(b, dict)}
    out = []
    for st in states:
        pays = {}
        for b, e, a in _to_bills(st, held, today):
            pays.setdefault(b.date, []).append((e, a))
        for b in st.bills:
            if not month <= b.due <= end or b.closing <= 0:
                continue
            t = told.pop((st.card.name, b.date.isoformat()), None)
            state = {sv.PAID: "paid", sv.LATE: "late", sv.PARTIAL: "part", sv.MISSED: "missed"}.get(b.status, "open")
            how = _paid_how(pays.get(b.date, ()), held)
            on = None
            if state in ("paid", "late"):
                left = b.closing
                for e in sorted((e for e in st.events if e.date > sv.cutoff(st.card, b.date) and e.lowers and e.date <= today), key=lambda e: e.date):
                    left += e.billable
                    if left <= 0:
                        on = e.date
                        break
            words = {"held": _("%(a)s of card money from %(w)s"), "merchant": _("%(a)s paid by %(w)s")}
            did = [words[k] % {"a": money(a), "w": w} if k in words else say(k, a, w) for (k, w), a in how.items()]
            out.append(BillLine(st.card.name, b.due, b.closing, _told(t), did, state, on, st.card.pk))
    if end >= today:                                        # bills of this month still to be made
        for (card, _d), t in told.items():
            try:
                due, amount = date.fromisoformat(t["due"]), Decimal(t["amount"])
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
            if due >= today:
                out.append(BillLine(card, due, amount, _told(t), [], "open"))
    return sorted(out, key=lambda x: (x.due, x.card.lower()))


def _told(t):
    out = []
    for row in (t or {}).get("how") or []:
        try:
            kind, amount, who = row
            out.append(say(kind, Decimal(amount), who))
        except (TypeError, ValueError, ArithmeticError):
            continue
    return out


def review(user, month, today, states=None, plan=None, months=TRAIL):
    """Review of `month` (this one: so far). None for one still to come. `plan`: see closer."""
    month = month.replace(day=1)
    if month > today:
        return None
    states = sv.states(user, today) if states is None else states
    end = _end(month)
    upto = min(end, today)
    held = card_money(user, today)
    said = PlanMonthSaid.objects.filter(user=user, month=month).first()
    return Review(month, upto, end > today, done(user, month, upto, states, today, held), said, _lines(states, month, end, today, said, held), today,
                  closer(user, month, today, states, plan, months))


def last_month(user, today, states=None, plan=None):
    """The month just ended, in its first WORD_DAYS days — when there was a plan for it. Else None."""
    if today.day > WORD_DAYS:
        return None
    month = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if not PlanMonthSaid.objects.filter(user=user, month=month).exists():
        return None
    return review(user, month, today, states, plan, 2)          # (no chart in one line)
