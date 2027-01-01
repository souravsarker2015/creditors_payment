"""Why is this bill higher (or lower) than the last one? What each bill is made of, side by side (cards/_bill_change.html).

Every taka on a bill is in exactly one of the groups, so they always add up to it: what was left of the bill before, then what
was bought, paid to merchants, sent to bKash, and so on. Only reads services.Bill; nothing is saved.
"""
from dataclasses import dataclass
from decimal import Decimal

from django.utils.translation import gettext_lazy as _

ZERO = Decimal(0)
LITTLE = Decimal("0.05")     # a change under 5% of the last bill: "about the same"
TOP = 3                      # the biggest purchases shown

GROUPS = (                   # (key, name, icon, services.Event.kind)
    ("left", _("Left from the bill before"), "undo", ()),
    ("shop", _("Shopping"), "cart", ("spend",)),
    ("merchant", _("Through merchants"), "banknotes", ("merchant",)),
    ("cash", _("To bKash and cash"), "phone", ("cash",)),
    ("cards", _("Other cards' bills"), "cards", ("pay_other",)),
    ("fees", _("Interest and bank fees"), "percent", ("charge", "emi_fee", "fx")),
    ("emi", _("EMI installments"), "repeat", ("emi_inst", "emi_close")),
    ("back", _("Refunds"), "undo", ("refund",)),
    ("moved", _("Moved into an EMI"), "repeat", ("emi_move",)),
    ("other", _("Owed at the start, corrections"), "edit", ()),
)
KIND = {k: key for key, _name, _icon, kinds in GROUPS for k in kinds}


@dataclass
class Row:
    key: str
    name: str
    icon: str
    now: Decimal
    was: Decimal

    @property
    def diff(self):
        return self.now - self.was


@dataclass
class Change:
    bill: object
    before: object              # the bill before it; None: this is the first
    rows: list                  # those with something in them, the biggest change first
    top: list                   # the biggest purchases on this bill

    @property
    def diff(self):
        return self.bill.closing - self.before.closing if self.before else ZERO

    @property
    def same(self):
        return not self.before or abs(self.diff) <= max(abs(self.before.closing) * LITTLE, Decimal(1))

    @property
    def main(self):
        """What moved it the most, in the same direction as the bill itself. None: about the same."""
        if self.same:
            return None
        up = self.diff > 0
        return max((r for r in self.rows if r.diff and (r.diff > 0) == up), key=lambda r: abs(r.diff), default=None)

    @property
    def most(self):
        """The biggest figure in the rows: what the bars are drawn against."""
        return max((max(abs(r.now), abs(r.was)) for r in self.rows), default=ZERO)

    @property
    def bars(self):
        """[(row, this bill's share of the widest bar in %, the last bill's)]"""
        m = self.most or 1
        return [(r, int(abs(r.now) * 100 / m), int(abs(r.was) * 100 / m)) for r in self.rows]

    @property
    def gap(self):
        return abs(self.diff)


def parts(bill):
    """{group: what it puts on the bill}. They add up to `bill.closing`."""
    out = {key: ZERO for key, *_rest in GROUPS}
    out["left"] = bill.opening - bill.payments
    for e in bill.events:
        if e.kind == "pay" and e.billable < 0:       # counted above: it paid the bill before
            continue
        out[KIND.get(e.kind, "other")] += e.billable
    return out


def change(bills, bill):
    """`bills`: services.CardState.bills (oldest first), `bill` one of them."""
    i = next(n for n, b in enumerate(bills) if b is bill)
    before = bills[i - 1] if i else None
    now, was = parts(bill), parts(before) if before else {}
    rows = [Row(key, name, icon, now[key], was.get(key, ZERO)) for key, name, icon, _kinds in GROUPS if now[key] or was.get(key)]
    if before:
        rows.sort(key=lambda r: -abs(r.diff))
    top = sorted((e for e in bill.events if e.kind == "spend" and e.billable > 0), key=lambda e: -e.billable)[:TOP]
    return Change(bill, before, rows, top)
