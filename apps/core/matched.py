"""What a wallet or a card held when it last matched, so the next check starts from there.

When the app and the bank say the same (wallets/match.py, cards/match.py, "Check your balances", a correction), the balance and the last
records are noted on it (`matched`, a small JSON). At the next check since() tells what is new, what of the earlier ones was changed or
removed, and whether something older moved: those are the only places a difference can come from.

Each check is also one line of `match_log`: the day, what it held and by how much it had to be corrected (past() for the page).

The note has days, amounts and names, no record numbers: a backup put back gives new numbers, and this still holds.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from .templatetags.ui import money, signed_money

ZERO = Decimal(0)
DAYS = 120                     # how far back the records are noted one by one…
KEEP = 150                     # …and at most this many: what is older is one sum
LOG = 36                       # checks remembered: three years of monthly ones
NEAR = 1                       # under a taka is rounding, as in cards/match.py


@dataclass
class Move:
    date: date
    amount: Decimal            # what it did to the balance
    title: str
    thing: object = None       # the record itself


@dataclass
class Changed:
    was: Move
    now: Move                  # None: removed

    @property
    def change(self):
        return (self.now.amount if self.now else ZERO) - self.was.amount


@dataclass
class Since:
    day: date
    balance: Decimal           # what it held then
    new: list                  # [Move] written down after it matched, oldest first
    changed: list              # [Changed] was there when it matched
    older: Decimal = ZERO      # what the older ones (or the opening balance) moved by, all together

    def has(self, thing):
        return any(m.thing is thing for m in self.new)

    @property
    def older_moved(self):
        return abs(self.older) >= NEAR

    @property
    def total(self):
        return sum((m.amount for m in self.new), ZERO)


def note(moves, balance, day):
    """The note for `matched`. moves: every [Move] of it, oldest first."""
    recent = [m for m in moves if m.date >= day - timedelta(days=DAYS)]
    while len(recent) > KEEP and recent[0].date != recent[-1].date:            # whole days only
        recent = [m for m in recent if m.date != recent[0].date]
    first = recent[0].date if recent else day
    return {"day": day.isoformat(), "balance": str(balance), "first": first.isoformat(), "lang": translation.get_language() or "",
            "before": str(balance - sum((m.amount for m in recent), ZERO)), "last": [[m.date.isoformat(), str(m.amount), m.title[:60]] for m in recent]}


def keep(thing, moves, balance, day, fixed=ZERO):
    """It matches: noted on the wallet or card, which counts as checked that day. `fixed`: the correction it took, if it did. Returns what
    was noted before."""
    before, said, log = thing.matched, note(moves, balance, day), _logged(thing.match_log, balance, day, fixed)
    if said != before or thing.checked_on != day or log != thing.match_log:
        type(thing).objects.filter(pk=thing.pk).update(checked_on=day, matched=said, match_log=log)
        thing.checked_on, thing.matched, thing.match_log = day, said, log
    return before


def _logged(log, balance, day, fixed):
    """The log with this check in it, newest first: one line a day, its corrections added up."""
    log = list(log or [])
    if log and log[0]["day"] == day.isoformat():
        fixed += Decimal(log[0]["fixed"])
        log = log[1:]
    return [{"day": day.isoformat(), "balance": f"{balance:.2f}", "fixed": f"{fixed:.2f}"}, *log][:LOG]


@dataclass
class Check:
    day: date
    balance: Decimal
    fixed: Decimal             # 0: it matched by itself

    @property
    def size(self):
        return abs(self.fixed)


@dataclass
class Past:
    checks: list               # [Check], newest first

    @property
    def clean(self):
        return sum(1 for c in self.checks if not c.fixed)

    @property
    def often_off(self):
        """Corrected in at least two of its last three checks: something is forgotten again and again. Cents don't count."""
        return sum(1 for c in self.checks[:3] if c.size >= NEAR) >= 2

    @property
    def off(self):
        """All the corrections together, + and − apart from each other's cancelling: how much went unwritten."""
        return sum((c.size for c in self.checks), ZERO)


def past(thing):
    """The earlier checks of a wallet or card, or None before the first."""
    rows = [Check(date.fromisoformat(r["day"]), Decimal(r["balance"]), Decimal(r["fixed"])) for r in thing.match_log or []]
    return Past(rows) if rows else None


def since(kept, moves, balance):
    """What happened to it after it was noted, or None when it never was."""
    if not kept:
        return None
    first = date.fromisoformat(kept["first"])
    last = [Move(date.fromisoformat(d), Decimal(a), t) for d, a, t in kept["last"]]
    there = Counter((m.date, m.amount) for m in last)
    new, near = [], ZERO
    for m in moves:
        if m.date >= first:
            near += m.amount
            if there[m.date, m.amount]:
                there[m.date, m.amount] -= 1
                continue
            new.append(m)
    gone = []
    for m in reversed(last):                                                   # of two alike it's the later one that went
        if there[m.date, m.amount]:
            there[m.date, m.amount] -= 1
            gone.append(m)
    named = kept.get("lang") == (translation.get_language() or "")              # titles are in the language of that day
    changed, taken = [], []
    for g in reversed(gone):
        now = next((m for m in new if not any(m is t for t in taken)
                    and ((m.title[:60] == g.title or not named) and m.date == g.date or m.title[:60] == g.title and m.amount == g.amount)), None)
        taken += [now] if now else []
        changed.append(Changed(g, now))
    return Since(date.fromisoformat(kept["day"]), Decimal(kept["balance"]), new, changed, balance - near - Decimal(kept["before"]))


def _named(m):
    return f"{m.title}, {date_format(m.date, 'j M')}"


def reasons(s, diff):
    """[(icon, text, record or None)]: what was done to the earlier records that explains `diff` (the bank's figure less the app's)."""
    out = []
    if s is None or not diff:
        return out
    day = {"d": date_format(s.day, "j M")}
    for c in s.changed:
        if abs(c.change + diff) >= NEAR or not c.change:
            continue
        if c.now is None:
            out.append(("trash", _("%(a)s (%(b)s) was here when it matched on %(d)s, and was removed after that. It's exactly the difference.")
                        % {**day, "a": _named(c.was), "b": money(abs(c.was.amount))}, None))
        else:
            out.append(("edit", _("%(a)s was %(b)s when it matched on %(d)s. Now it's %(c)s, and that is exactly the difference.")
                        % {**day, "a": _named(c.was), "b": money(abs(c.was.amount)), "c": money(abs(c.now.amount))}, c.now.thing))
    if abs(s.older) >= NEAR and abs(s.older + diff) < NEAR:
        out.append(("clock", _("Something older, or the balance you started with, was changed by %(a)s after it matched on %(d)s. It's exactly the difference.")
                    % {**day, "a": signed_money(s.older)}, None))
    return out
