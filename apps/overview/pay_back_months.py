"""Did you keep to the plan? Each month of "When will you be clear?" (pay_back.py) as it began, beside what was really paid back.

Kept in UserProfile.pay_back["months"], one line a month: {"2026-12": {"meant", "owed", "clear", "with"}}
  meant   what the plan asked for that month (the amount a month, or less when less was left to pay)
  owed    what you owed as the month began (what was paid before the line was made is put back)
  clear   the month it said you'd be clear ("": never at that amount; DONE: you owed nobody)
  with    what was counted: "s" the shops, "c" the cards. Two months are compared only when it's the same
The line is made once, by the first look that month: the hourly check of the bell, or the page. What was paid is never kept: it's asked of
the ledgers each time, so a payment written down later still counts in its month.

How the clear day moved = this month's line beside the next one's. What was added to the debt meanwhile (borrowed, bought, interest) is
what's owed then, less what should have been left. In the bell for ServerSettings.pay_month_days days at the start of a month.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

ZERO = Decimal(0)
KEEP = 36                      # months remembered
SHOWN = 12
DONE = "done"


def key_of(day):
    return f"{day:%Y-%m}"


def note(user, today, again=False):
    """Make this month's line, once. `again`: the plan was just changed. The amount asked for follows it, but the clear day stays as the month
    began, unless something else is counted now."""
    from .pay_back import change, now_plan, saved

    s, key = saved(user), key_of(today)
    was = s.months.get(key)
    if not s.monthly or (was and not again):
        return
    s, rows, paid, plan = now_plan(user, today)
    last = s.months.get(max(s.months)) if s.months else None
    if not rows and (last is None or (last.get("clear") == DONE and not was)):      # nobody owed, and that was said
        return
    line = {"meant": f"{paid + (plan.months[0].paid if plan else ZERO):.2f}", "owed": f"{sum((o.total for o in rows), ZERO) + paid:.2f}",
            "clear": DONE if not rows else plan.clear.isoformat() if plan.clear else "", "with": "s" * s.shops + "c" * s.cards}
    if was and was.get("with") == line["with"] and was.get("clear") != DONE:
        line = was | {"meant": line["meant"]}

    def edit(data):
        months = data.get("months") if isinstance(data.get("months"), dict) else {}
        months = months | {key: line}
        data["months"] = {k: months[k] for k in sorted(months)[-KEEP:]}

    if line != was:
        change(user, edit)


@dataclass
class Kept:
    first: date
    meant: Decimal
    paid: Decimal
    before: str                    # the month it said you'd be clear, as the month began: ISO, "" or DONE
    after: str = None              # …and as the next one began; None: not known
    added: Decimal = ZERO          # to what you owe, meanwhile

    @property
    def ok(self):
        return self.paid >= self.meant

    @property
    def pct(self):
        return min(int(self.paid * 100 / self.meant), 100) if self.meant else 100

    @property
    def moved(self):
        """Months later (+) or sooner (−); None: not to be said that way."""
        a, b = _month(self.before), _month(self.after)
        return (b.year - a.year) * 12 + b.month - a.month if a and b else None

    @property
    def tone(self):
        return "good" if self.after == DONE or (self.moved or 0) < 0 else "warn" if (self.moved or 0) > 0 or (self.after == "" and self.before) else "muted"

    @property
    def words(self):
        """What became of the clear day."""
        if self.after is None:
            return ""
        if self.after == DONE:
            return _("You owe nobody now!")
        if self.after == "":
            return _("At this amount it no longer ends.") if self.before else _("The amount still isn't enough to end it.")
        m = date_format(_month(self.after), "F Y")
        if self.moved is None or self.moved == 0:
            return (_("Still clear in %(m)s.") if self.moved == 0 else _("Now you'll be clear in %(m)s.")) % {"m": m}
        n = abs(self.moved)
        return (ngettext("Clear in %(m)s, %(n)s month sooner than before.", "Clear in %(m)s, %(n)s months sooner than before.", n) if self.moved < 0 else
                ngettext("Clear in %(m)s, %(n)s month later than before.", "Clear in %(m)s, %(n)s months later than before.", n)) % {"m": m, "n": n}


def _month(raw):
    try:
        return date.fromisoformat(raw or "")
    except ValueError:
        return None


def _amount(line, name):
    try:
        return Decimal(str(line.get(name) or 0))
    except InvalidOperation:
        return ZERO


def paid_by_month(user, first, last, shops=True, cards=False):
    """{first of the month: given back in it}, `first` to `last`."""
    from apps.creditors.models import Transaction as CT
    from apps.shops.models import Transaction as ST

    from .pay_back import month_end, step

    asks = [CT.objects.filter(creditor__user=user, creditor__is_active=True, transaction_type=CT.REPAY, let_go=False)]
    if shops:
        asks.append(ST.objects.filter(shop__user=user, shop__is_active=True, transaction_type=ST.PAYMENT, let_go=False))
    out = {}
    for ask in asks:
        for m, a in ask.filter(date__gte=first, date__lte=last).order_by().annotate(m=TruncMonth("date")).values_list("m").annotate(a=Sum("amount")):
            out[m] = out.get(m, ZERO) + a
    if cards:
        from apps.cards.plan import card_money

        money, m = card_money(user, last), first
        while m <= last:
            out[m] = out.get(m, ZERO) + money.own(m, min(month_end(m), last))
            m = step(m, 1)
    return out


def reviews(user, s, today, most=SHOWN):
    """[Kept] of the months gone by, the last one first."""
    from .pay_back import month_end, step

    now = key_of(today)
    keys = [k for k in sorted(s.months) if k < now and _month(f"{k}-01") and s.months[k].get("clear") != DONE][-most:]
    if not keys:
        return []
    first, last, paid = _month(f"{keys[0]}-01"), month_end(_month(f"{keys[-1]}-01")), {}
    out = []
    for k in keys:
        line, m = s.months[k], _month(f"{k}-01")
        counted = line.get("with", "")
        if counted not in paid:
            paid[counted] = paid_by_month(user, first, last, "s" in counted, "c" in counted)
        x = Kept(m, _amount(line, "meant"), paid[counted].get(m, ZERO), line.get("clear", ""))
        following = s.months.get(key_of(step(m, 1)))
        if following and following.get("with", "") == counted:
            x.after = following.get("clear", "")
            x.added = max(_amount(following, "owed") - max(_amount(line, "owed") - x.paid, ZERO), ZERO)
        if x.meant > 0:
            out.append(x)
    return out[::-1]


def bell(user, today, s):
    """For notifications/sources.py. Makes the month's line too, so it's there though nobody opens the page."""
    from apps.core.templatetags.ui import money
    from apps.notifications.models import Kind, Level

    from .pay_back import saved, step

    note(user, today)
    if today.day > s.pay_month_days:
        return []
    mine = saved(user)
    x = next(iter(reviews(user, mine, today, 1)), None) if mine.review else None
    if x is None or x.first != step(today.replace(day=1), -1):
        return []
    words = {"m": date_format(x.first, "F"), "p": money(x.paid), "a": money(x.meant)}
    title = _("%(m)s: you kept to your plan and paid back %(p)s") if x.ok else _("%(m)s: you paid back %(p)s of the %(a)s you meant to")
    more = _("%(a)s was added to what you owe (borrowed, bought or interest).") % {"a": money(x.added)} if x.added >= 1 else ""
    return [(Kind.DUE, Level.GOOD if x.ok else Level.INFO, title % words, f"{x.words} {more}".strip() or _("See how the month went."), reverse("pay_back") + "#kept", f"pay-month:{key_of(x.first)}")]
