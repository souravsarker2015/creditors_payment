"""Which merchant for which bill: their cut, the days they need, and how well they keep their time.

The plan (plan.simulate) asks this for every bill, and the page shows it ("Why Rahim?"):
  · their cut: the last one they took, else the one saved with them
  · the days they need before a pay-by date (Option.lead) — the longest of
      2 (plan.LEAD) · the days they usually take to give the money back (turnaround) · 2 + the days they were late with a bill
      (plan.merchant_record) · 2 + the days they were late after a time they gave themselves (Word.safe)
    so an often late one is paid earlier, and the bill isn't at risk
  · often late (Word.often): counted a little dearer than they are (ServerSettings.late_extra, % — only for choosing, never in an
    amount), so someone who keeps their word is picked when the difference is small
A bill goes to the cheapest one who still makes it in time. A quicker one, though dearer, is for a bill the cheapest can't make —
or for every bill, when that makes the whole plan cheaper (plan.simulate, Plan.by_day).
You can pick another for one bill (card_plan["via"]): they come first there, still only within the cards' limits.
"""
import math
from dataclasses import dataclass, field, replace
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from . import report_card as rc
from . import turnaround as tr

ZERO = Decimal(0)
ONE = Decimal(1)
SINCE = 180              # days looked back: what a merchant did a year ago says little about now
LEAST = 2                # times on record before someone is called often late
MOST_LEAD = tr.MOST_LEAD
TONES = {"good": 0, "muted": 1, "warn": 2, "critical": 3}


@dataclass
class Word:
    """How a merchant has kept their time lately: the times they gave themselves, and the card bills they paid."""
    kept: int = 0
    missed: int = 0
    days: list = field(default_factory=list)       # each time they gave: days late (0: kept)
    overdue: int = 0             # money that should be here now: this many days late

    @property
    def times(self):
        return self.kept + self.missed

    @property
    def pct(self):
        return self.kept * 100 // self.times if self.times else None

    @property
    def tone(self):
        return rc.tone_of(self.pct)

    @property
    def text(self):
        return rc.word_of(self.tone)

    @property
    def often(self):
        return self.times >= LEAST and self.pct < rc.FAIR

    @property
    def safe(self):
        """Days to add for them: at least 8 of 10 times they were no later than this (one slip among five or more doesn't
        count) — and never less than they're late right now."""
        usual = sorted(self.days)[math.ceil(len(self.days) * 0.8) - 1] if self.days else 0
        return max(usual, self.overdue)


def words(rows, now, records=None, data=None):
    """{merchant pk: Word}. `rows`: services.merchant_rows; `records`: plan.merchant_record; `data`: card_plan (payments you let
    them keep for a bill don't count against them)."""
    today = timezone.localtime(now).date()
    since, held, out = today - timedelta(days=SINCE), tr.held(data), {}
    for r in rows:
        w, spans = Word(), held.get(r.merchant.name, ())
        for e, done in rc.settled(r):
            if e.date < since or any(a <= e.date <= b for a, b in spans):
                continue
            w.missed += e.back_missed
            w.days += [1] * e.back_missed                        # (how late isn't known: a new time took its place)
            if e.back_at is None:
                continue
            day = tr.said(e)
            if done is not None and done <= day:
                w.kept += 1
                w.days.append(0)
            elif done is not None:
                w.missed += 1
                w.days.append((done - day).days)
            elif e.back_at <= now:
                w.missed += 1
                w.days.append(max((today - day).days, 1))
                w.overdue = max(w.overdue, w.days[-1])
        rec = (records or {}).get(r.merchant.pk)
        if rec is not None:
            w.kept += sum(1 for d in rec.ok if d >= since)
            w.missed += sum(1 for _c, d, _n in rec.late if d >= since)
        if w.times:
            out[r.merchant.pk] = w
    return out


@dataclass
class Option:
    """One merchant the plan can pick."""
    merchant: object
    rate: Decimal
    lead: int                    # days before a pay-by date to pay them
    extra: Decimal = ZERO        # % they count dearer for being often late
    word: Word = None
    turn: object = None          # turnaround.Turn
    record: object = None        # plan.MerchantRecord
    base: int = 2                # plan.LEAD
    then: tuple = None           # (day, rate): the cut they promised from a day to come

    def rate_on(self, day):
        return self.then[1] if self.then and self.then[0] <= day else self.rate

    @property
    def counts(self):
        return self.rate + self.extra

    @property
    def why(self):
        """What makes `lead` longer than usual: "bill" (paid one late), "slow" (takes days), "word" (late after the time they gave), ""."""
        if self.lead <= self.base:
            return ""
        if self.record is not None and self.record.worst and self.record.lead >= self.lead:
            return "bill"
        return "slow" if self.turn is not None and self.turn.lead >= self.lead else "word"

    @property
    def tone(self):
        return self.word.tone if self.word else "muted"

    @property
    def often(self):
        return self.word is not None and self.word.often


def order(options):
    """The one to try first, first: cheapest (often late counted dearer), then quickest, then who keeps their word."""
    return sorted(options, key=lambda o: (o.counts, o.lead, TONES[o.tone], o.merchant.name.lower()))


def useful(options):
    """Those worth trying for a bill, in order: a dearer one only if they're quicker than everyone cheaper — now, or once the cuts
    they promised have begun."""
    options, out = list(options), []
    for o in order(options):
        if not out or o.lead < out[-1].lead:
            out.append(o)
    if any(o.then for o in options):
        have = {o.merchant.pk for o in out}
        later = useful([replace(o, rate=o.then[1], then=None) if o.then else o for o in options])
        out += [o for o in options if o.merchant.pk in {x.merchant.pk for x in later} - have]
    return out


# ── Your own pick for one bill ───────────────────────────────────────────────

def via_key(card, day):
    """Not ids: a backup restored elsewhere gets new ones."""
    return f"{card.name}|{day.isoformat()}"


def via_from(data):
    x = (data or {}).get("via")
    return {k: v for k, v in x.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(x, dict) else {}


def set_via(data, keys, name, today):
    """card_plan with this merchant picked for these bills ("" : the plan picks again). Bills long gone are dropped."""
    old = (today - timedelta(days=90)).isoformat()
    rows = {k: v for k, v in via_from(data).items() if k not in keys and k.rsplit("|", 1)[-1] >= old}
    if name:
        rows.update({k: name for k in keys})
    return {**(data or {}), "via": rows}


# ── "Rahim can't do it" ──────────────────────────────────────────────────────

NO, LATE = "no", "late"      # they said no to that bill · they're late with your money, so don't count on it for that bill


def no_from(data):
    """{via_key: {merchant name: "no" or "late"}}"""
    x = (data or {}).get("no")
    if not isinstance(x, dict):
        return {}
    out = {k: {n: why for n, why in v.items() if isinstance(n, str) and why in (NO, LATE)} for k, v in x.items() if isinstance(k, str) and isinstance(v, dict)}
    return {k: v for k, v in out.items() if v}


def set_no(data, keys, name, why, today):
    """card_plan with this merchant out for these bills (`why`: NO, LATE; "" : back in). Your own pick of them for one goes too."""
    old = (today - timedelta(days=90)).isoformat()
    rows = {k: dict(v) for k, v in no_from(data).items() if k.rsplit("|", 1)[-1] >= old}
    for k in keys:
        if why:
            rows.setdefault(k, {})[name] = why
        elif k in rows:
            rows[k].pop(name, None)
    out = {**(data or {}), "no": {k: v for k, v in rows.items() if v}}
    if why:
        out["via"] = {k: v for k, v in via_from(data).items() if not (k in keys and v == name)}
    return out


# ── "Why Rahim?" ─────────────────────────────────────────────────────────────

@dataclass
class Row:
    """One merchant beside the others, for one step of the plan."""
    option: Option
    cut: Decimal                 # what they'd keep, for the same money to reach the bill
    by: object                   # the last day to pay them
    too_late: bool               # …and it has passed
    on: bool = False             # the one the plan uses
    more: Decimal = ZERO         # against the one used (below 0: less)
    no: str = ""                 # you said they can't do this bill: NO or LATE (Setup.refused)

    @property
    def less(self):
        return -self.more


@dataclass
class Compare:
    rows: list                   # [Row], the one used first, then the cheapest
    picked: bool = False         # your own pick, not the plan's
    whole: bool = False          # picked for what the whole plan costs, not this bill (Plan.by_day)
    keys: list = field(default_factory=list)       # via_key of each bill it pays

    @property
    def used(self):
        return self.rows[0]

    @property
    def why(self):
        """In a sentence: why this one."""
        from django.utils.translation import gettext as _
        from django.utils.translation import ngettext

        from apps.core.templatetags.ui import money

        if self.picked:
            return _("You picked them for this bill.")
        x = min((r for r in self.rows[1:] if r.more <= -1), key=lambda r: r.more, default=None)
        if x is None:
            same = [r for r in self.rows[1:] if abs(r.more) < 1 and not r.no]
            if not same:
                return _("The cheapest for this bill, and in time.") if not self.used.too_late else _("The cheapest for this bill.")
            return _("As cheap as %(m)s, and the safer of the two.") % {"m": same[0].option.merchant.name} if len(same) == 1 else _("As cheap as the others, and the safest of them.")
        v = {"m": x.option.merchant.name, "a": money(x.less), "n": x.option.lead}
        if x.no:
            return _("%(m)s would take %(a)s less, but can't do it this time.") % v
        if x.too_late:
            return ngettext("%(m)s would take %(a)s less, but needs %(n)s day: too late for this bill.",
                            "%(m)s would take %(a)s less, but needs %(n)s days: too late for this bill.", x.option.lead) % v
        if x.option.often:
            return _("%(m)s would take %(a)s less, but is often late.") % v
        if self.whole and x.option.lead > self.used.option.lead:
            return ngettext("%(m)s would take %(a)s less now, but has to be paid %(n)s day before: your money is due back sooner, so the whole plan would cost more.",
                            "%(m)s would take %(a)s less now, but has to be paid %(n)s days before: your money is due back sooner, so the whole plan would cost more.", x.option.lead) % v
        return _("%(m)s would take %(a)s less, but has to be paid so early that no card can take it then.") % v


def compare(setup, g, whole=False):
    """Compare for a step through a merchant (plan.Glance) — None when there's nobody to compare with."""
    from .plan import merchant_gross

    if setup is None or g.kind != "roll" or g.route != "merchant" or g.merchant is None or len(setup.board) < 2 or not g.items:
        return None
    rows, keys = [], list(dict.fromkeys(via_key(b.card, b.date) for b, _p in g.items))
    out = {pk: why for k in keys for pk, why in setup.refused.get(k, {}).items()}
    for o in setup.board:
        by = g.due - timedelta(days=o.lead)
        cut = merchant_gross(g.amount, o.rate_on(max(by, setup.today))) - g.amount if o.merchant.pk != g.merchant.pk else g.cut
        rows.append(Row(o, cut, max(by, setup.today), by < setup.today, o.merchant.pk == g.merchant.pk, no=out.get(o.merchant.pk, "")))
    used = next((r for r in rows if r.on), None)
    if used is None:
        return None
    for r in rows:
        r.more = r.cut - used.cut
    rows.sort(key=lambda r: (not r.on, bool(r.no), r.cut, r.option.lead, r.option.merchant.name.lower()))
    return Compare(rows, all(k in setup.picks and setup.picks[k].merchant.pk == g.merchant.pk for k in keys), whole, keys)
