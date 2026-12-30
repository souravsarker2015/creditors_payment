"""Paid a merchant by card, and nothing written after it: "Did Rahim give you the ৳1,40,000?"

The pay plan pays bills with money merchants still hold (it's yours). But when the cash came back the next day and went to the
house, and nobody wrote it down, the plan counts on money that isn't there — and the bill comes up short on its last day. So the
app asks, from the admin's day after the payment (ServerSettings.merchant_ask_days; later for a merchant who usually takes longer, turnaround.py; at the time they said themselves, promise.py), on the cards' dashboard, the today page and
the plan, and once in the bell and the email (alerts.back_steps):
  · yes: into a wallet, or already used (MerchantReturn without a wallet: no balance goes up)
  · not yet: asked again in some days, with a WhatsApp word for the merchant
  · they keep it for the bill: quiet until HOLD_DAYS before it's needed

Quiet answers are kept in card_plan["back_quiet"] = {merchant's name: [asked again from, the last payment it was about]} —
names, not ids: a restored backup has new ids. A payment made after the answer is asked about on its own.
"""
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from decimal import Decimal

from django.utils import timezone

from . import ready
from . import services as sv
from . import turnaround as tr

ZERO = Decimal(0)
ONE = Decimal(1)
HOLD_DAYS = 3            # "they keep it for the bill": asked this many days before the money is needed
KEEP_DAYS = 120          # answers remembered


@dataclass
class Effect:
    """What the plan does without that money."""
    bill: object = None              # the first PlanBill that counted on it
    more: Decimal = ZERO             # goes through other cards (or your own money) instead
    cards: list = field(default_factory=list)      # …these cards, for that bill
    short: Decimal = ZERO            # …and what no card has room for
    cost: Decimal = ZERO             # more in cuts


@dataclass
class Back:
    merchant: object
    amount: Decimal                  # still with them, of the payments asked about
    first: date                      # the first of those payments…
    last: date                       # …and the last
    card: object                     # the bill it's needed for
    needed_by: date
    count: int
    today: date
    again: str = ""                  # an earlier "not yet": the day it was to be asked again (a new word in the bell)
    effect: Effect = None
    turn: object = None              # turnaround.Turn: how long they usually take
    promised: object = None          # the time they said (promise.py), when that's over
    told: bool = False               # …and you were told so already: no second alert for it

    @property
    def guess(self):
        """The day the money most likely came: the day after they were paid."""
        return min(self.last + timedelta(days=1), self.today)

    @property
    def days(self):
        return (self.today - self.last).days

    @property
    def slow(self):
        """Longer than they usually take."""
        return self.turn is not None and self.days > self.turn.safe

    @property
    def can_hold(self):
        """There's time to let them keep it until the bill."""
        return self.needed_by - timedelta(days=HOLD_DAYS) > self.today

    @property
    def key(self):
        """For the bell and the email: once for these payments, and once more when an answer's days are over."""
        return f"back:{self.merchant.pk}:{self.last.isoformat()}" + (f":{self.again}" if self.again else "")


def _quiet(data):
    """{merchant's name: (asked again from, the last payment it was about)}"""
    out = {}
    for name, v in ((data or {}).get("back_quiet") or {}).items():
        try:
            out[name] = date.fromisoformat(v[0]), date.fromisoformat(v[1])
        except (TypeError, ValueError, IndexError, KeyError):
            continue
    return out


def waiting(rows, today, data, now=None):
    """[Back] for each merchant with money of yours from a payment old enough to ask about, needed soonest first.
    `rows`: services.merchant_rows. A payment they gave a time for (promise.py) is asked about from that time, not before."""
    from apps.accounts.models import ServerSettings

    now = now or timezone.now()

    after = ServerSettings.current().merchant_ask_days
    if not after:
        return []
    quiet, out, turned = _quiet(data), [], tr.turns(rows, today, data)
    for r in rows:
        if r.owed < ONE:
            continue
        until, upto = quiet.get(r.merchant.name, (None, None))
        turn = turned.get(r.merchant.pk)
        # a merchant who usually takes 4 days isn't asked about on the 2nd — unless the bill it's for is close
        wait = max(after, turn.safe) if turn else after

        def old(o):
            near = o.needed_by - timedelta(days=HOLD_DAYS) <= today
            if o.entry.back_at:                      # the time they said — sooner only when it's no use for the bill
                return o.entry.back_at <= now or near and tr.said(o.entry) >= o.needed_by and (today - o.entry.date).days >= after
            return (today - o.entry.date).days >= (after if near else wait)

        open_ = [o for o in sv.merchant_open(r) if o.left > 0 and old(o) and not (until and today < until and o.entry.date <= upto)]
        amount = min(sum((o.left for o in open_), ZERO), r.owed)
        if amount < ONE:
            continue
        need = min(open_, key=lambda o: o.needed_by)
        days = [o.entry.date for o in open_]
        missed = [o.entry for o in open_ if o.entry.back_at and o.entry.back_at <= now]
        out.append(Back(r.merchant, amount, min(days), max(days), need.card, need.needed_by, len(open_), today,
                        until.isoformat() if until and until <= today and min(days) <= upto else "", turn=turn,
                        promised=min((e.back_at for e in missed), default=None), told=len(missed) == len(open_) and any(e.back_told for e in missed)))
    return sorted(out, key=lambda b: (b.needed_by, b.merchant.name.lower()))


def with_effect(backs, plan):
    """The same, each with what the plan does if that money is used already (nothing when the plan doesn't count on it)."""
    if plan is None or plan.setup is None:
        return backs
    for b in backs:
        bill = next((x for x in plan.bills if any(p.kind == "merchant" and p.merchant == b.merchant for p in x.parts)), None)
        if bill is None:
            continue
        said = ready.keep(plan.setup, "without", (b.merchant.pk, b.amount, plan.monthly, plan.overrides), lambda: _without(b, bill, plan))
        if said:
            b.effect = Effect(bill, *said)
    return backs


def _without(b, bill, plan):
    """Effect's figures: (more, cards, short, cost), the plan worked out again without that money. None: the bill isn't in it."""
    from . import plan as pl

    gone = pl.simulate(replace(plan.setup, merchants=[(m, max(a - b.amount, ZERO) if m.pk == b.merchant.pk else a, c)
                                                      for m, a, c in plan.setup.merchants]), plan.monthly, plan.overrides)
    now = next((x for x in gone.bills if x.card.pk == bill.card.pk and x.date == bill.date), None)
    if now is None:
        return None
    return (now.own + now.rolled - bill.own - bill.rolled, list({p.card.pk: p.card for p in now.parts if p.kind == "roll"}.values()),
            max(gone.unpaid - plan.unpaid, ZERO), max(gone.cost - plan.cost, ZERO))


def asked_again(data, merchant):
    """card_plan once a merchant gave a new time: an earlier "not yet" doesn't hold the question back past it."""
    kept = {k: v for k, v in ((data or {}).get("back_quiet") or {}).items() if k != merchant.name}
    return {**(data or {}), "back_quiet": kept}


def keep_quiet(data, back, until):
    """card_plan with this merchant's payments (up to the last one asked about) not asked about before `until`."""
    since = (back.today - timedelta(days=KEEP_DAYS)).isoformat()
    kept = {k: [a.isoformat(), b.isoformat()] for k, (a, b) in _quiet(data).items() if b.isoformat() >= since}
    kept[back.merchant.name] = [until.isoformat(), back.last.isoformat()]
    return {**(data or {}), "back_quiet": kept}
