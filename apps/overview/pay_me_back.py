"""When will they pay me back? (/people/pay-me-back/): for each debtor, the day the money should really be back, from how they've paid so far.

Nothing is kept: it's worked out afresh from their payments, days given and installments. For each one, the first of these that fits:

  1. an installment plan: its days, moved by how late their installments usually come;
  2. a day still to come (one they gave, else the due date), moved by how late they usually are. With PACE_SURE payments or more, and their
     pace slower than that day: the pace;
  3. they've given all of it back before, STAYS times or more: as long as it usually stayed with them, from the day this debt began;
  4. they give back bit by bit: at the pace of the last PACE_DAYS days;
  5. none of it: there's no telling, and the page says to ask for a day.

`why` says which one it was, in words. An estimate, never a record: "late" elsewhere in the app still goes by the day they were given.
"""
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from django.contrib.auth.decorators import login_required
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import get_language, gettext as _, ngettext

from apps.core import nudges, promises
from apps.core.ledgers import everyone
from apps.core.once import once
from apps.core.templatetags.ui import money

ZERO, PAISA = Decimal(0), Decimal("0.01")
PACE_DAYS = 182                # how far back their payments say how fast they pay
PACE_LEAST = 2                 # payments before there's a pace
PACE_SURE = 3                  # …before it's believed over a day they gave
STAYS = 2                      # times it came back whole before that says anything
MONTH = Decimal("30.44")
MOST = 60                      # months ahead: longer is "over 5 years"
SHOWN = 12                     # months written out on the page
BARS = 24


@dataclass(eq=False)
class Row:
    person: object
    left: Decimal
    parts: list = field(default_factory=list)      # [(day, amount)] as it should come; empty: no telling
    why: str = ""
    how: str = "none"              # "plan" | "day" | "usual" | "pace" | "none"
    said: object = None            # contact.Promise
    due: date = None               # the day they gave, else the due date
    late: bool = False
    score: object = None           # on_time.Score
    message: object = None
    ask: Decimal = ZERO
    slow: bool = False             # not all of it within MOST months

    @property
    def done(self):
        return self.parts[-1][0] if self.parts and not self.slow else None

    @property
    def after(self):
        """The money should come later than the day they were given."""
        return bool(self.done and self.due and (self.done.year, self.done.month) > (self.due.year, self.due.month))

    @property
    def tone(self):
        return "muted" if not self.parts else "warn" if self.after or self.late or self.slow else "good"

    def in_month(self, first):
        return sum((a for d, a in self.parts if (d.year, d.month) == (first.year, first.month)), ZERO)


def usually_late(score, today):
    """Days they're usually late, 0 when on time or too early to say."""
    late = [0 if m.ok else max(m.late, (today - m.day).days if m.open else 0, 0) for m in (score.marks if score else ())]
    return round(median(late)) if len(late) >= 2 else 0


def _began(moves):
    """The day the debt open now began: the first money lent since nothing was open. `moves`: [(day, +lent −back)], oldest first."""
    run, day = ZERO, None
    for d, a in moves:
        if run <= 0 and a > 0:
            day = d
        run += a
    return day


def _pace(moves, today):
    """(taka a month they give back, how many times they did) in the last PACE_DAYS days."""
    if not moves:
        return ZERO, 0
    since = max(today - timedelta(days=PACE_DAYS), moves[0][0])
    back = [(d, -a) for d, a in moves if a < 0 and d >= since]
    months = max(Decimal((today - since).days) / MONTH, Decimal(1))
    return (sum((a for _d, a in back), ZERO) / months).quantize(PAISA), len({d for d, _a in back})


def _at_pace(left, pace, start):
    """[(day, amount)] of `pace` a month from a month after `start`, and whether MOST months aren't enough."""
    from apps.plans.services import add_months

    out, k = [], 0
    while left > 0 and k < MOST:
        k += 1
        amount = min(pace, left)
        out.append((add_months(start, k), amount))
        left -= amount
    return out, left > 0


def _installments(plan, left, late, today):
    """The installments still to come, `late` days after their own days; those missed already, on the next one's day."""
    from apps.plans.services import status

    st = status(plan, today)
    days, out = st.dates[st.paid_count:], []
    coming = next((d for d in days if d >= today), today + timedelta(days=7)) + timedelta(days=late)
    part = plan.amount - (st.paid - st.paid_count * plan.amount)            # the first may be partly paid
    for d in days:
        amount = min(part, left)
        if amount <= 0:
            break
        out.append((max(d + timedelta(days=late), coming), amount))
        left, part = left - amount, plan.amount
    if left > 0 and out:
        out[-1] = (out[-1][0], out[-1][1] + left)
    return out


def _guess(r, moves, today):
    late, plan = usually_late(r.score, today), getattr(r.person, "plan", None)
    pace, times = _pace(moves, today)
    if plan is not None:
        r.parts, r.how = _installments(plan, r.left, late, today), "plan"
        r.why = _("By the installments agreed.") if not late else ngettext(
            "By the installments, and they're usually %(n)s day late.", "By the installments, and they're usually %(n)s days late.", late) % {"n": late}
        return
    if r.due and r.due >= today:
        day = r.due + timedelta(days=late)
        part = min(r.said.left, r.left) if r.said and r.said.left else r.left
        slow, over = _at_pace(r.left, pace, today) if times >= PACE_SURE and pace > 0 else ([], False)
        if slow and (over or slow[-1][0] > day + timedelta(days=31)):
            r.parts, r.slow, r.how = slow, over, "pace"
            r.why = _("They give back about %(a)s a month, so it takes longer than %(d)s.") % {"a": money(pace.quantize(Decimal(1))), "d": date_format(r.due, "j M")}
            return
        r.parts, r.how = [(day, part)], "day"
        words = {"d": date_format(r.due, "j M"), "n": late}
        if late:
            r.why = (ngettext("They said %(d)s, and they're usually %(n)s day late.", "They said %(d)s, and they're usually %(n)s days late.", late) if r.said else
                     ngettext("Due %(d)s, and they're usually %(n)s day late.", "Due %(d)s, and they're usually %(n)s days late.", late)) % words
        else:
            r.why = (_("They said %(d)s.") if r.said else _("Due %(d)s.")) % words
        rest = r.left - part
        if rest > 0:                              # the day was only about a part of it
            more, r.slow = _at_pace(rest, pace, day) if times >= PACE_LEAST and pace > 0 else ([(day + timedelta(days=30), rest)], False)
            r.parts += more
        return
    usual = r.score.usual if r.score and len(r.score.days) >= STAYS else None
    began = _began(moves)
    if usual is not None and began and began + timedelta(days=usual) >= today:
        r.parts, r.how = [(began + timedelta(days=usual), r.left)], "usual"
        r.why = _("They usually give it back the same day.") if usual <= 0 else \
            ngettext("They usually give it back in %(n)s day.", "They usually give it back in %(n)s days.", usual) % {"n": usual}
        return
    if times >= PACE_LEAST and pace > 0:
        r.parts, r.slow = _at_pace(r.left, pace, today)
        r.how, r.why = "pace", _("They give back about %(a)s a month.") % {"a": money(pace.quantize(Decimal(1)))}
        return
    r.why = (_("The day has passed. Ask them for a new one.") if r.due else _("No day, and too little given back to tell. Ask them for a day."))


def rows_for(user, today=None, lang=None):
    """[Row] of every active debtor who owes you, the soonest first, those there's no telling about last. Once per page (without `lang`)."""
    today = today or timezone.localdate()
    rows = once(("pay_me_back", user.pk, today, get_language()), lambda: _rows(user, today))
    if lang:
        for r in rows:
            r.message = nudges.owes_you(r.person, r.ask, r.person.due_date, lang, r.said)
    return rows


def _rows(user, today):
    from apps.debtors.models import Transaction

    from .on_time import _ledger

    people = [d for d in everyone(user)[2].active if d.left > 0]
    if not people:
        return []
    said, moves = promises.open_for(user, "debtor", today), {}
    for who, kind, day, amount in Transaction.objects.filter(debtor__in=[d.pk for d in people], date__lte=today).order_by("date", "created_at") \
            .values_list("debtor_id", "transaction_type", "date", "amount"):
        moves.setdefault(who, []).append((day, amount if kind == Transaction.LEND else -amount))
    scores = {s.person.pk: s for s in _ledger(user, today, "debtor", people)}
    out = []
    for d in people:
        p = said.get(d.pk)
        r = Row(d, d.left, said=p, due=promises.expected(d, p), score=scores.get(d.pk), ask=promises.ask_for(d, d.left, p))
        r.late = bool(r.due and r.due < today)
        _guess(r, moves.get(d.pk, []), today)
        out.append(r)
    return sorted(out, key=lambda r: (not r.parts, r.slow, r.parts[-1][0] if r.parts else today, r.person.name.lower()))


def by_month(user, today=None, without=()):
    """{first of the month: what should come back in it}. `without`: ids of debtors not to count on."""
    out = {}
    for r in rows_for(user, today):
        if r.person.pk in without:
            continue
        for d, a in r.parts:
            out[d.replace(day=1)] = out.get(d.replace(day=1), ZERO) + a
    return dict(sorted(out.items()))


def mini(user, today=None):
    """For the debtors' overview: what the link to the page says, or None when nobody owes you."""
    today = today or timezone.localdate()
    rows = rows_for(user, today)
    if not rows:
        return None
    known, first = [r for r in rows if r.done], today.replace(day=1)
    return {"n": len(rows), "last": max((r.done for r in known), default=None), "all": len(known) == len(rows), "unknown": len(rows) - len(known),
            "month": sum((r.in_month(first) for r in rows), ZERO)}


@login_required
def pay_me_back_view(request):
    from .pay_back import now_plan, step

    today, lang = timezone.localdate(), nudges.language(request)
    rows = rows_for(request.user, today, lang)
    months = by_month(request.user, today)
    total, first = sum((r.left for r in rows), ZERO), today.replace(day=1)
    sure = [r for r in rows if r.done]
    last = max((r.done for r in sure), default=None)
    n = (max(months).year - first.year) * 12 + max(months).month - first.month + 1 if months else 0
    left, walk = total, []
    for k in range(min(n, MOST + 1)):
        m = step(first, k)
        left -= months.get(m, ZERO)
        walk.append({"first": m, "in": months.get(m, ZERO), "left": left, "h": max(math.floor(left * 100 / total), 2) if left > 0 else 0,
                     "who": [(r, a) for r in rows if (a := r.in_month(m))]})
    unknown = [r for r in rows if not r.parts]
    return render(request, "overview/pay_me_back.html", {
        "rows": rows, "total": total, "last": last, "known": [r for r in rows if r.parts], "unknown": unknown, "unknown_sum": sum((r.left for r in unknown), ZERO),
        "coming_sum": sum(months.values(), ZERO), "now": walk[0] if walk and walk[0]["in"] else None, "bars": walk[:BARS], "bars_more": len(walk) > BARS,
        "months": [m for m in walk if m["in"]][:SHOWN], "today": today, "lang": lang, "languages": nudges.LANGUAGES, "after": [r for r in rows if r.after],
        "back": reverse("debtor_dashboard"), "planned": bool(months and (plan := now_plan(request.user, today)[3]) and plan.clear and min(months) <= plan.clear),
    })
