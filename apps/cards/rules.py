"""Bangladesh Bank's rules for credit cards (its guideline of March 2026), as far as the app can check them for you.

The circular itself couldn't be read when this was written: the rules here come from newspaper reports of it (dev_doc/04-cards/
card-rules.md lists them). So the app says "may" and "ask the bank", never "the bank broke the law", and the two numbers
(the most interest a year, the most of a limit that can be cash) are the admin's to change: ServerSettings.card_rate_cap and
card_cash_cap, 0 = don't check.

  * checks(card)      a card's own terms against them: the "Your cards" part of the rights page, and the warnings
  * most_interest()   the most interest that could be right on one bill, for a charge recorded on the card (watch._why)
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
NOTICE_DAYS = 30              # a change in interest or charges has to be told this long before
CENTRAL_TEL = "16236"         # Bangladesh Bank's complaint line (bb.org.bd → Contact)
CENTRAL_MAIL = "bb.cipc@bb.org.bd"
SLACK = Decimal("1.02")       # a day or a rounding more isn't worth a warning
SAME_RUN = 45                 # days: interest charged this recently means the days before it are charged already


@dataclass
class Caps:
    rate: Decimal             # % a year; 0: not checked
    cash: Decimal             # % of the limit; 0: not checked


def caps():
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    return Caps(Decimal(s.card_rate_cap or 0), Decimal(s.card_cash_cap or 0))


def pct(value):
    """25.00 → "25%"; 22.50 → "22.5%"."""
    return f"{Decimal(value).normalize():f}%"


# ── A card's own terms ───────────────────────────────────────────────────────

@dataclass
class Check:
    what: str                 # rate · cash
    ok: bool                  # None: not filled in on the card, nothing to check
    title: str
    text: str = ""


def rate_over(card, cap=None):
    cap = caps().rate if cap is None else cap
    return bool(cap and card.interest_rate and card.interest_rate > cap)


def cash_over(card, cap=None):
    cap = caps().cash if cap is None else cap
    return bool(cap and card.cash_limit and card.limit and card.cash_limit * 100 > card.limit * cap)


def checks(card, c=None):
    c = c or caps()
    out = []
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

def most_interest(st, e, about, rate):
    """The most interest `rate`% a year could come to for charge `e`, on the most that was owed in the days it can be about —
    or None when the app can't tell. Those days: since the interest before it, or (the first time) since the bill before the unpaid
    one, `about`, because interest then runs from the day of each purchase. Generous on purpose: only a clear excess is caught."""
    if not rate or about is None:
        return None
    before = [x.date for x in st.events if x.entry is not None and x.entry.pk != e.pk and x.kind == "charge"
              and x.entry.charge_type == e.charge_type and 20 <= (e.date - x.date).days <= SAME_RUN]
    i = st.bills.index(about)
    first = max(before) if before else (st.bills[i - 1].date if i else about.date - timedelta(days=31))
    owed = peak = ZERO
    for x in sorted(st.events, key=lambda x: (x.date, x.order)):
        if x.date > e.date or (x.entry is not None and x.entry.pk == e.pk):
            continue
        if x.date > first:
            peak = max(peak, owed)
        owed += x.owed
    peak = max(peak, owed)
    if peak <= 0:
        return None
    return (peak * rate * ((e.date - first).days + 1) / 36500).quantize(Decimal("0.01"))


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
