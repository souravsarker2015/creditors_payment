"""Bangladesh Bank's rules for credit cards, as far as the app can check them for you: BRPD-1 Circular 9 of 15 March 2026,
"Guidelines on Credit Card Operations". (P) below is its paragraph; dev_doc/04-cards/card-rules.md goes through all of them.

The app says "as I read it" and "ask the bank", never "the bank broke the law". The numbers are the admin's to change when the
rules do (ServerSettings.card_rate_cap, card_cash_cap, card_credit_cap, card_answer_days, card_dormant_months; 0 = don't check).

  * checks(card)      a card's own terms against them: the "Your cards" part of the rights page, and the warnings
  * most_interest()   the most interest that could be right on one bill, for a charge recorded on the card (watch._why)
  * no_new_debt(), fees_only()   when a late fee isn't allowed (watch._why)
  * credit_over()     more paid ahead than a card may hold
  * terms: what the bank changed (note_terms, read_terms), kept in the card's history as a CardChange
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from .models import Card, CardChange

ZERO = Decimal(0)
SOURCE = "https://www.bangladeshtradeportal.gov.bd/kcfinder/upload/files/Legal_1774420785bn_BD.pdf"      # the circular, 18 pages
NOTICE_DAYS = 30              # a change in interest or charges has to be told this long before (7g)
BILL_DAYS = 14                # at least this many days between a bill and its interest (10b)
REFUND_DAYS = 7               # working days: a transaction after the loss was reported comes back (12g)
CLOSE_DAYS = 7                # working days: a card with nothing owed is closed (16c)
CENTRAL_TEL = "16236"         # Bangladesh Bank's complaint line (bb.org.bd → Contact)
CENTRAL_MAIL = "bb.cipc@bb.org.bd"
SLACK = Decimal("1.02")       # a day or a rounding more isn't worth a warning
SAME_RUN = 45                 # days: cash taken in the last two of these can still be what interest is about
APART = 15                    # days: interest this close to another is the same bill's, in two parts


@dataclass
class Caps:
    rate: Decimal             # % a year; 0: not checked
    cash: Decimal             # % of the limit; 0: not checked
    credit: Decimal = ZERO    # % of the limit that may be paid ahead; 0: not checked


def caps():
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    return Caps(Decimal(s.card_rate_cap or 0), Decimal(s.card_cash_cap or 0), Decimal(s.card_credit_cap or 0))


def pct(value):
    """25.00 → "25%"; 22.50 → "22.5%"."""
    return f"{Decimal(value).normalize():f}%"


# ── A card's own terms ───────────────────────────────────────────────────────

@dataclass
class Check:
    what: str                 # rate · cash · days
    ok: bool                  # None: not filled in on the card, nothing to check
    title: str
    text: str = ""


def rate_over(card, cap=None):
    cap = caps().rate if cap is None else cap
    return bool(cap and card.interest_rate and card.interest_rate > cap)


def cash_over(card, cap=None):
    cap = caps().cash if cap is None else cap
    return bool(cap and card.cash_limit and card.limit and card.cash_limit * 100 > card.limit * cap)


def bill_days(card):
    """The fewest days from a bill to its pay-by day over a year: a short February makes them fewer."""
    from . import services as sv

    return min((sv.due_for(card, s) - s).days for s in (sv.bill_on(card, 2027, m) for m in range(1, 13)))


def checks(card, c=None):
    c = c or caps()
    out = []
    n = bill_days(card)
    if n < BILL_DAYS:
        out.append(Check("days", False, _("Only %(n)s days from the bill to the pay-by date, not the %(m)s promised") % {"n": n, "m": BILL_DAYS},
                         _("Check both days on your last bill, and put them right under Edit card. If they're right, ask the bank.")))
    else:
        out.append(Check("days", True, _("%(n)s days to pay a bill: at least %(m)s are yours") % {"n": n, "m": BILL_DAYS}))
    if c.rate:
        if not card.interest_rate:
            out.append(Check("rate", None, _("Interest: not filled in"), _("Put the rate under Edit card, and the app checks it for you.")))
        elif rate_over(card, c.rate):
            out.append(Check("rate", False, _("Interest %(r)s a year — over the %(cap)s allowed") % {"r": pct(card.interest_rate), "cap": pct(c.rate)},
                             _("Check it on your last bill. If it's right, ask the bank why it's over.")))
        else:
            out.append(Check("rate", True, _("Interest %(r)s a year — within the %(cap)s allowed") % {"r": pct(card.interest_rate), "cap": pct(c.rate)}))
    if c.cash and card.cash_limit and card.limit:
        part = pct((card.cash_limit * 100 / card.limit).quantize(Decimal("1")))
        out.append(Check("cash", False, _("Cash up to %(p)s of the limit — more than the %(cap)s allowed") % {"p": part, "cap": pct(c.cash)},
                         _("The bank may refuse the part over it. Don't count on it for a bill.")) if cash_over(card, c.cash) else
                   Check("cash", True, _("Cash up to %(p)s of the limit — within the %(cap)s allowed") % {"p": part, "cap": pct(c.cash)}))
    return out


# ── Interest charged on a card ───────────────────────────────────────────────

UNPAID = ("late", "partial", "missed")     # Bill.status: not paid in full by its date
NEW_DEBT = ("spend", "cash", "merchant", "pay_other", "emi_move", "emi_inst", "emi_close", "open")     # "transactional liability"


def _unpaid_from(st, about):
    """The pay-by day interest can run from on the day `about` was the last bill due: that of the first of the unpaid bills in a row
    up to it. None when they were paid."""
    i, start = st.bills.index(about), None
    if about.status not in UNPAID:                   # paid by now: interest of the unpaid ones before it can still come
        i -= 1
    while i >= 0 and st.bills[i].status in UNPAID:
        start = st.bills[i].due
        i -= 1
    return start


def most_interest(st, e, about, rate):
    """The most interest `rate`% a year could come to for charge `e`, or None when the app can't tell. Counted day by day, from the
    interest before it or else from the day after the unpaid bill's pay-by date (7f), on what was unpaid of the bills whose date had
    gone (7c) and any cash taken (it has no free days), without the late fees (7l-ii). Payments are taken off the late fees first,
    and nothing bought since counts: `about` is the last bill due by then (watch._bill_before)."""
    if not rate or about is None:
        return None
    evs = [x for x in st.events if x.date <= e.date and not (x.entry is not None and x.entry.pk == e.pk)]
    evs.sort(key=lambda x: (x.date, x.order))
    before = [x.date for x in evs if x.entry is not None and x.kind == "charge" and x.entry.charge_type == e.charge_type and (e.date - x.date).days >= APART]
    cash = [x.date for x in evs if x.kind == "cash" and (e.date - x.date).days <= SAME_RUN * 2]
    since = _unpaid_from(st, about)
    starts = [d for d in (since, min(cash) - timedelta(days=1) if cash else None) if d]
    if not starts:
        return None
    first = max([min(starts), *[d for d in before if d > min(starts)]])
    total, day = ZERO, first + timedelta(days=1)
    while day <= e.date:
        total += _bears(st, evs, day)
        day += timedelta(days=1)
    return (total * rate / 36500).quantize(Decimal("0.01")) if total > 0 else None


def _bears(st, evs, day):
    """What may carry interest on this day: the last bill whose pay-by date is gone, and the cash since, less what was paid. A payment is
    taken off that bill first, then off what still has free days, and off the cash last: the most the bank could count, never less."""
    from . import services as sv

    b = next((x for x in reversed(st.bills) if x.due < day), None)
    cut = sv.cutoff(st.card, b.date) if b else None
    fees, owed, free, cash = ZERO, max(b.closing, ZERO) if b else ZERO, ZERO, ZERO
    for x in evs:
        if x.date > day:
            break
        if x.billable < 0 and x.date == day:
            continue                                     # the bank may count the day it's paid too
        late = x.kind == "charge" and x.entry is not None and x.entry.charge_type == "late"
        after = cut is None or x.date > cut
        if x.fresh:                                      # an EMI of something bought since: off what still has free days
            free = max(free + x.billable, ZERO) if after else free
        elif x.billable < 0:
            fees = max(fees + x.billable, ZERO)
            if after:
                left = -x.billable
                owed, left = max(owed - left, ZERO), max(left - owed, ZERO)
                free, left = max(free - left, ZERO), max(left - free, ZERO)
                cash = max(cash - left, ZERO)
        elif late and not after:
            fees += x.billable
        elif after and x.kind == "cash":
            cash += x.billable
        elif after:
            free += x.billable
    return max(owed - fees, ZERO) + cash


def no_new_debt(st, one, other):
    """Nothing was bought, taken out or put on EMI between the bills `one` and `other`: the same missed debt (7l-i)."""
    from . import services as sv

    a, b = sv.cutoff(st.card, one.date), sv.cutoff(st.card, other.date)
    return not any(x.billable > 0 and x.kind in NEW_DEBT and a < x.date <= b for x in st.events)


def fees_only(st, b):
    """All that was unpaid of the bill on its pay-by date was the bank's own fees: no penalty may be added (7k-ii)."""
    from . import services as sv

    cut, owed, debt = sv.cutoff(st.card, b.date), ZERO, ZERO
    for x in sorted(st.events, key=lambda x: (x.date, x.order)):
        if x.date > b.due or x.date > cut and not x.lowers:
            continue
        if x.billable > 0 and not (x.kind == "charge"):
            debt += x.billable
        elif x.billable < 0:
            debt = max(debt + x.billable, ZERO)
        owed += x.billable
    return owed > 0 and debt <= 0


# ── Paid ahead ───────────────────────────────────────────────────────────────

def credit_most(card, c=None):
    """The most that may stand on the card as your own money (6h). None: no limit to count it from, or not checked."""
    cap = (c or caps()).credit
    return (card.limit * cap / 100).quantize(Decimal("0.01")) if cap and card.limit else None


def credit_over(st, c=None):
    """How much more than that is on it now (0 when it isn't)."""
    most = credit_most(st.card, c)
    return max(-st.owed - most, ZERO) if most is not None and st.owed < 0 else ZERO


# ── What the bank changed ────────────────────────────────────────────────────

# the terms a bank changes, and which way is worse for you; money or %
TERMS = (("interest_rate", "%"), ("late_fee", "৳"), ("annual_fee", "৳"), ("min_due_rate", "%"), ("min_due_floor", "৳"),
         ("transfer_fee_rate", "%"), ("usd_fee_rate", "%"))
UNITS = dict(TERMS)
COSTS = {"interest_rate", "late_fee", "annual_fee", "transfer_fee_rate", "usd_fee_rate"}    # a bigger minimum isn't a cost


@dataclass
class Term:
    name: str
    was: Decimal
    now: Decimal

    @property
    def label(self):
        return Card._meta.get_field(self.name).verbose_name

    def _show(self, v):
        return pct(v) if UNITS[self.name] == "%" else money(v)

    @property
    def was_text(self):
        return self._show(self.was)

    @property
    def now_text(self):
        return self._show(self.now)

    @property
    def worse(self):
        return self.name in COSTS and self.now > self.was

    @property
    def text(self):
        return _("%(what)s %(was)s → %(now)s") % {"what": self.label, "was": self.was_text, "now": self.now_text}


def terms_of(card):
    return {name: None if (v := getattr(card, name)) is None else Decimal(v) for name, _u in TERMS}


def write_terms(rows):
    """Kept as "interest_rate:24>27;late_fee:500>800", so it reads right in either language later."""
    return ";".join(f"{t.name}:{t.was.normalize():f}>{t.now.normalize():f}" for t in rows)


def read_terms(note):
    out = []
    for part in (note or "").split(";"):
        name, _c, rest = part.partition(":")
        was, _g, now = rest.partition(">")
        if name in UNITS:
            try:
                out.append(Term(name, Decimal(was), Decimal(now)))
            except InvalidOperation:
                continue
    return out


@transaction.atomic
def note_terms(card, was, on):
    """Keeps what changed on the card's terms since `was` (terms_of(), before the form). Changed again the same day (a typo put
    right): one line, from what it was that morning; back to the same: no line. Returns the Terms changed now."""
    now = terms_of(card)
    # filled in for the first time, or emptied: you wrote it down, the bank didn't change it
    moved = [Term(n, was[n], now[n]) for n, _u in TERMS if was.get(n) is not None and now[n] is not None and was[n] != now[n]]
    if not moved:
        return []
    line = card.changes.filter(kind=CardChange.TERMS, date=on).first()
    rows = {t.name: t for t in read_terms(line.note)} if line else {}
    for t in moved:
        rows[t.name] = Term(t.name, rows[t.name].was if t.name in rows else t.was, t.now)
    keep = [t for t in rows.values() if t.was != t.now]
    if line and not keep:
        line.delete()
    elif line:
        line.note = write_terms(keep)
        line.save(update_fields=["note"])
    elif keep:
        CardChange.objects.create(card=card, kind=CardChange.TERMS, date=on, note=write_terms(keep))
    return moved
