"""Who pays on time (/people/on-time/): everyone who has held your money, side by side, to look at before you lend again.

One simple number for each: on time 4 of 5 times. What counts as a time, in the last YEARS years:
  * a debtor: each day they said they'd pay (kept or not); each installment of their plan whose day has passed; and with neither of
    those, their due date — cleared by it, or still open after it;
  * a card merchant: each payment they gave a time for, and each earlier time they gave and missed (cards/report_card.py);
  * a family member with an add-on card: each month they spent something, paid back within ServerSettings.on_time_days of its end.
A day still to come counts neither way. Fewer than LEAST times: too early to say. With it, how long your money usually stays with them:
the middle one of the last LAST times it came back whole, the oldest money settled first.

How you pay (/people/on-time/me/) is the same the other way round: creditors and shops as debtors are above, and each card bill, on time
when it was paid in full by its date (cards/services.PAID).
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from django.contrib.auth.decorators import login_required
from django.db.models import Sum
from django.db.models.functions import TruncMonth
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, ngettext

ZERO = Decimal(0)
YEARS = 2
LEAST = 2                 # times before a word is said about them
LAST = 10
DOTS = 10                 # the newest times, drawn as dots
ORDER = ("good", "fair", "poor", "early")
NAMES = {"good": gettext_lazy("Pays on time"), "fair": gettext_lazy("Sometimes late"), "poor": gettext_lazy("Often late"), "early": gettext_lazy("Too early to say")}
MINE = {**NAMES, "good": gettext_lazy("On time")}        # said of you
TONES = {"good": "good", "fair": "warn", "poor": "critical", "early": "muted"}


@dataclass
class Mark:
    day: date                 # the day it was to be back
    ok: bool
    what: str                 # which money
    late: int = 0             # days late, when it came late
    open: bool = False        # it still hasn't come
    note: str = ""            # said instead of the usual words

    @property
    def words(self):
        if self.note:
            return self.note
        if self.ok:
            return _("on time")
        if self.open:
            return _("not yet")
        return ngettext("%(n)s day late", "%(n)s days late", self.late) % {"n": self.late} if self.late > 0 else _("missed")


@dataclass
class Score:
    kind: str                 # "debtor" | "merchant" | "family"; how you pay: "card" | "creditor" | "shop"
    person: object
    url: str
    left: Decimal = ZERO      # your money with them now
    marks: list = field(default_factory=list)      # newest first
    days: list = field(default_factory=list)       # how long money stayed, each time it came back whole
    active: bool = True

    @property
    def mine(self):
        """It's about how you pay them."""
        return self.kind in ("card", "creditor", "shop")

    @property
    def times(self):
        return len(self.marks)

    @property
    def kept(self):
        return sum(m.ok for m in self.marks)

    @property
    def pct(self):
        return self.kept * 100 // self.times if self.times else None

    @property
    def level(self):
        from apps.cards.report_card import FAIR, GOOD

        if self.times < LEAST:
            return "early"
        return "good" if self.pct >= GOOD else "fair" if self.pct >= FAIR else "poor"

    @property
    def name(self):
        return (MINE if self.mine else NAMES)[self.level]

    @property
    def tone(self):
        return TONES[self.level]

    @property
    def usual(self):
        """Days your money usually stays with them, or None."""
        return round(median(self.days[-LAST:])) if len(self.days) >= LEAST else None

    @property
    def usual_words(self):
        n = self.usual
        if n is None:
            return ""
        if self.kind == "family":
            return _("Usually pays you back by the end of the month") if n <= 0 else \
                ngettext("Usually pays you back %(n)s day after the month ends", "Usually pays you back %(n)s days after the month ends", n) % {"n": n}
        if self.mine:
            return _("You usually pay it the same day") if n <= 0 else ngettext("You usually pay it in %(n)s day", "You usually pay it in %(n)s days", n) % {"n": n}
        return _("Usually gives it back the same day") if n <= 0 else ngettext("Usually gives it back in %(n)s day", "Usually gives it back in %(n)s days", n) % {"n": n}

    @property
    def times_words(self):
        return ngettext("On time %(k)s of %(n)s time", "On time %(k)s of %(n)s times", self.times) % {"k": self.kept, "n": self.times} if self.times else ""

    @property
    def known(self):
        """There's enough to say a word about them: "Often late · On time 1 of 3 times"."""
        return f"{self.name} · {self.times_words}" if self.level != "early" else ""

    @property
    def dots(self):
        """The newest times, the oldest of them first."""
        return self.marks[:DOTS][::-1]


def stays(outs, backs):
    """Days each sum stayed out, for those that came back whole: the oldest first. `outs`, `backs`: [(day, amount)], oldest first."""
    days, need, got, backs, last = [], ZERO, ZERO, list(backs), None
    for day, amount in outs:
        need += amount
        while backs and got < need:
            last, a = backs.pop(0)
            got += a
        if got < need:
            break
        days.append(max((last - day).days, 0))
    return days


# ── Debtors; creditors and shops the other way round ────────────────────────

def _ledger(user, today, kind="debtor", people=None):
    """`people`: only these, each with `.left` (what is still owed)."""
    from django.apps import apps

    from apps.core.contact import What, outcomes
    from apps.core.ledgers import everyone
    from apps.core.promises import KINDS

    book, k = next(x for x in everyone(user) if x.key == kind) if people is None else None, KINDS[kind]
    people = book.rows if people is None else people
    ids, (model, who, only) = [d.pk for d in people], k.paid
    back_type, who_id, moves, said = only["transaction_type"], f"{who}_id", {}, {}
    for t in apps.get_model(model).objects.filter(**{f"{who}__in": ids}).order_by("date", "created_at").only(who_id, "transaction_type", "date", "created_at", "amount"):
        moves.setdefault(getattr(t, who_id), []).append(t)
    for c in k.contacts.filter(person__in=ids, what=What.PROMISED):
        said.setdefault(c.person_id, []).append(c)
    since = today - timedelta(days=365 * YEARS)
    gave = _("the day you gave") if k.mine else _("the day they gave")
    for d in people:
        mine = moves.get(d.pk, ())
        outs = [(t.date, t.amount) for t in mine if t.transaction_type != back_type]
        backs = [(t.date, t.created_at, t.amount) for t in mine if t.transaction_type == back_type]
        if not outs:
            continue
        s = Score(kind, d, reverse(k.page, args=[d.pk]), max(d.left, ZERO), days=stays(outs, [(p[0], p[2]) for p in backs]), active=d.is_active)
        for r, state in outcomes(said.get(d.pk, ()), backs, today):
            if state in ("kept", "late", "missed"):
                came = next((p[0] for p in backs if p[0] > r.day), None) if state == "late" else None
                s.marks.append(Mark(r.day, state == "kept", gave, (came - r.day).days if came else 0, state == "missed"))
        plan = getattr(d, "plan", None)
        if plan is not None:
            s.marks += _installments(plan, d, backs, today)
        elif not s.marks and d.due_date and not said.get(d.pk):
            last = backs[-1][0] if backs else None
            if d.left > 0 and d.due_date < today:
                s.marks.append(Mark(d.due_date, False, _("the due date"), open=True))
            elif d.left <= 0 and last:
                s.marks.append(Mark(d.due_date, last <= d.due_date, _("the due date"), max((last - d.due_date).days, 0)))
        s.marks = sorted((m for m in s.marks if m.day >= since), key=lambda m: m.day, reverse=True)
        yield s


def _installments(plan, debtor, backs, today):
    """A Mark for each installment whose day has passed: by that day, had they paid that much?"""
    from apps.plans.services import nth_date

    first = nth_date(plan, 0)
    grace = first - (nth_date(plan, 1) - first)                 # an early first payment still counts (plans/services.status)
    paid = [(day, amount) for day, _at, amount in backs if day >= grace]
    total = sum((a for _d, a in paid), ZERO) + max(debtor.left, ZERO)
    out, k, got, i, need = [], 0, ZERO, 0, ZERO
    while need < total and k < 600:
        day = nth_date(plan, k)
        if day >= today:
            break
        need, k = min(need + plan.amount, total), k + 1
        while i < len(paid) and got < need:
            got += paid[i][1]
            i += 1
        done = paid[i - 1][0] if got >= need and i else None
        out.append(Mark(day, bool(done and done <= day), _("installment"), max((done - day).days, 0) if done else 0, done is None))
    return out


# ── Card merchants ──────────────────────────────────────────────────────────

def of_merchant(r, today):
    """The Score of one services.MerchantRow, or None when nothing was paid to them yet."""
    from apps.cards import turnaround as tr
    from apps.cards.report_card import settled

    if not r.given:
        return None
    m, now, since = r.merchant, timezone.now(), today - timedelta(days=365 * YEARS)
    s = Score("merchant", m, reverse("card_merchant_detail", args=[m.pk]), max(r.owed, ZERO) if r.owed >= 1 else ZERO,
              days=[n for _day, n in tr.taken(r)], active=m.is_active)
    for e, done in settled(r):
        if e.date < since:
            continue
        day = tr.said(e)
        s.marks += [Mark(day or e.date, False, _("a time they gave before"))] * e.back_missed
        if day is None:
            continue
        if done is not None:
            s.marks.append(Mark(day, done <= day, _("the time they gave"), max((done - day).days, 0)))
        elif e.back_at <= now:
            s.marks.append(Mark(day, False, _("the time they gave"), open=True))
    s.marks.sort(key=lambda x: x.day, reverse=True)
    return s


def _merchants(user, today, only=None):
    from apps.cards import services as sv

    yield from filter(None, (of_merchant(r, today) for r in sv.merchant_rows(user, today, only=only)))


# ── Family with an add-on card ──────────────────────────────────────────────

def _family(user, today, only=None):
    from apps.accounts.models import ServerSettings
    from apps.cards.models import AddonCard, AddonSettle, CardEntry, CardShare, EntryKind
    from apps.cards.watch import ADDON_KINDS, _signed
    from apps.plans.services import add_months

    grace, this = ServerSettings.current().on_time_days, today.replace(day=1)
    people = AddonCard.objects.filter(card__user=user, pays_back=True).select_related("card")
    people = [a for a in people if only is None or a.pk == only]
    ids, spent, paid = [a.pk for a in people], {}, {}
    if not ids:
        return

    def add(who, month, amount):
        month = month.date() if hasattr(month, "date") else month
        spent[who, month] = spent.get((who, month), ZERO) + amount

    for r in (CardEntry.objects.filter(holder__in=ids, kind__in=ADDON_KINDS, date__lte=today).order_by().annotate(m=TruncMonth("date"))
              .values("holder_id", "m", "kind").annotate(t=Sum("amount"))):
        add(r["holder_id"], r["m"], _signed(r["kind"], r["t"]))
    for r in (CardShare.objects.filter(addon__in=ids, entry__kind=EntryKind.SPEND, entry__date__lte=today).order_by().annotate(m=TruncMonth("entry__date"))
              .values("addon_id", "m").annotate(t=Sum("amount"))):
        add(r["addon_id"], r["m"], r["t"])
    for x in AddonSettle.objects.filter(addon__in=ids).order_by("date", "pk").values_list("addon_id", "month", "date", "amount"):
        paid.setdefault((x[0], x[1]), []).append(x[2:])
    since = add_months(this, -12 * YEARS)
    for a in people:
        months = sorted(((m, net) for (who, m), net in spent.items() if who == a.pk and net > 0), reverse=True)
        if not months:
            continue
        s = Score("family", a, reverse("card_addon_statement", args=[a.pk]), active=a.is_active and a.card.is_active)
        for m, net in months:
            got, done = ZERO, None
            for day, amount in paid.get((a.pk, m), ()):
                got += amount
                if got >= net:
                    done = day
                    break
            s.left += max(net - sum((x[1] for x in paid.get((a.pk, m), ())), ZERO), ZERO)
            if m == this or m < since:
                continue
            end = add_months(m, 1) - timedelta(days=1)
            last = end + timedelta(days=grace)
            if done:
                s.days.insert(0, max((done - end).days, 0))
            if done or last < today:
                s.marks.append(Mark(last, bool(done and done <= last), date_format(m, "F Y"), max((done - last).days, 0) if done else 0, done is None))
        yield s


# ── How you pay ─────────────────────────────────────────────────────────────

def _cards(user, today):
    """Each card's bills: in full by the date, or not (as services.pay_record counts them)."""
    from apps.cards import services as sv

    since = today - timedelta(days=365 * YEARS)
    notes = {sv.LATE: _("paid late"), sv.PARTIAL: _("only a part"), sv.MISSED: _("not paid")}
    for st in sv.states(user, today):
        s = Score("card", st.card, reverse("card_detail", args=[st.card.pk]), max(st.owed, ZERO), active=st.card.is_active)
        for b in st.bills:
            if b.closing > 0 and b.due >= since and (b.status == sv.PAID or b.status in notes and b.due < today):
                s.marks.append(Mark(b.due, b.status == sv.PAID, date_format(b.date, "F Y"), open=b.to_pay, note=notes.get(b.status, "")))
        s.marks.sort(key=lambda m: m.day, reverse=True)
        yield s


def scores(user, today=None, kinds=("debtor", "merchant", "family")):
    """[Score] of everyone who has held your money: the best first, those it's too early to say about last."""
    today = today or timezone.localdate()
    of = {"merchant": _merchants, "family": _family, "card": _cards}
    rows = [s for k in kinds for s in (of[k](user, today) if k in of else _ledger(user, today, k))]
    return sorted(rows, key=lambda s: (ORDER.index(s.level), -(s.pct or 0), -s.times, s.usual is None, s.usual or 0, s.person.name.lower()))


def score_of(user, kind, person, today=None):
    """One person's Score (a debtor with `.left` set), or None when they never held any."""
    today = today or timezone.localdate()
    found = _merchants(user, today, person) if kind == "merchant" else _family(user, today, person.pk) if kind == "family" else _ledger(user, today, "debtor", [person])
    return next(found, None)


def late_cost(user, today):
    """Late fees and card interest of the last YEARS years: what paying late cost."""
    from apps.cards.models import CardEntry, ChargeType, EntryKind

    return CardEntry.objects.filter(card__user=user, kind=EntryKind.CHARGE, charge_type__in=[ChargeType.LATE, ChargeType.INTEREST],
                                    date__gt=today - timedelta(days=365 * YEARS), date__lte=today).aggregate(t=Sum("amount"))["t"] or ZERO


@login_required
def on_time_view(request, me=False):
    """`me`: how you pay, instead of how they do."""
    today = timezone.localdate()
    rows = scores(request.user, today, ("card", "creditor", "shop") if me else ("debtor", "merchant", "family"))
    names, n = MINE if me else NAMES, {k: sum(1 for s in rows if s.level == k) for k in ORDER}
    show = request.GET.get("show", "")
    if show not in ORDER or not n[show]:
        show = ""
    context = {
        "me": me, "page": reverse("people_on_time_me" if me else "people_on_time"),
        "rows": [s for s in rows if not show or s.level == show], "anyone": bool(rows), "show": show,
        "tabs": [{"key": "", "name": _("All of them") if me else _("Everyone"), "n": len(rows), "on": not show}]
                + [{"key": k, "name": names[k], "n": n[k], "on": show == k} for k in ORDER if n[k]],
        "years": YEARS, "least": LEAST,
    }
    if me:
        marks = sorted((m for s in rows for m in s.marks), key=lambda m: m.day, reverse=True)
        run = next((i for i, m in enumerate(marks) if not m.ok), len(marks))
        kept = sum(m.ok for m in marks)
        context |= {"times": len(marks), "kept": kept, "pct": kept * 100 // len(marks) if marks else 0, "run": run, "cost": late_cost(request.user, today),
                    "total": Score("card", None, "", marks=marks)}
    else:
        risky = [s for s in rows if s.level == "poor" and s.left > 0]
        context |= {"risky": risky, "risky_sum": sum((s.left for s in risky), ZERO)}
    return render(request, "overview/on_time.html", context)
