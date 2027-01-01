"""This week (/week/): everything there is to do with your money in the next seven days, on one page, by day, each with the button
that finishes it. What's late stands first.

Nothing is kept for this page. It's put together from what the other pages already know:
  * loans, shop dues, installments, samity payments, big costs, card bills, regular income and spending, days people gave (overview/upcoming.forecast);
  * card merchants who should give back, or said they would, by then (overview/remind);
  * things to look at, without an amount: steps of the card plan, a bill the bank's statement has come for, balances nobody has
    checked for a while (as the bell asks), members who haven't paid into a samity you run, things that should go back.
A merchant's money is card money that goes back to the cards: it's shown, but not in "To come in".
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib.auth.decorators import login_required
from django.db.models import Count, Sum
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

ZERO = Decimal(0)
DAYS = 6                      # today and the six after it
ICONS = {"bill": "cards", "recurring": "repeat", "said": "calendar", "mine": "calendar", "plan": "list", "due": "clock", "samity": "users", "big": "calendar"}


@dataclass
class Do:
    day: object
    title: str
    detail: str
    url: str
    icon: str = "clock"
    amount: Decimal = None       # + comes in, − goes out; None: something to look at
    late: bool = False
    act: str = ""                # the button; none for what comes by itself
    act_url: str = ""
    ask_url: str = ""            # late money of yours: where a reminder is one tap away
    apart: bool = False          # card money with a merchant: not in the sums

    @property
    def is_in(self):
        return self.amount is not None and self.amount > 0


def _money(f):
    for d in f.days:
        for i in d.items:
            itself = i.kind == "recurring"
            detail = i.detail + (" · " + _("was due %(d)s") % {"d": date_format(i.date, "j M")} if i.late else "")
            yield Do(d.date, i.title, detail, i.url, ICONS.get(i.kind, "clock"), i.amount, i.late, "" if itself else i.act, i.act_url,
                     reverse("people_remind") if i.late and i.amount > 0 else "")


def _merchants(request, today, end):
    from .remind import _merchants

    for r in _merchants(request, today):
        if r.done or r.day is None:
            continue
        at = timezone.localtime(r.said.at).date() if r.waiting else r.day
        if at > end:
            continue
        detail = _("They said they'd give it back") if r.waiting else _("Card money with a merchant")
        if r.late:
            detail += " · " + _("needed by %(d)s") % {"d": date_format(r.day, "j M")}
        yield Do(max(at, today), r.person.name, detail, r.open_url, "banknotes", r.amount, r.late, _("Got it back"), r.back_url,
                 "" if r.waiting else reverse("people_remind"), apart=True)


def _looks(user, today):
    from apps.accounts.models import ServerSettings
    from apps.cards import plan as pl
    from apps.cards import services as sv
    from apps.cards.held import saved_plan
    from apps.cards.views import _today_steps
    from apps.debtors.things import due_now
    from apps.goals.samity_run import running as samity_running
    from apps.wallets.check import overdue, sooner

    states, data = sv.states(user, today), saved_plan(user)
    if states and "monthly" in data:
        monthly, overrides = pl.saved(SimpleNamespace(card_plan=data), today)
        steps = _today_steps(pl.simulate_kept(pl.prepare(user, today, states, sv.merchant_rows(user, today)), monthly, overrides), today)[0]
        if steps:
            yield Do(today, ngettext("%(n)s step of your card plan", "%(n)s steps of your card plan", len(steps)) % {"n": len(steps)},
                     _("Which bill, from where, through whom"), reverse("card_today"), "target", act=_("See the step"), act_url=reverse("card_today"))
    for st in states:
        b = sv.bill_to_check(st, today, wait=sv.STATEMENT_WAIT_DAYS) if st.card.is_active else None
        if b:
            url = reverse("card_bill_check", args=[st.card.pk, b.date.isoformat()])
            yield Do(today, _("%(card)s: does the bill match the bank's?") % {"card": st.card.name}, _("The statement of %(d)s has come by now") % {"d": date_format(b.date, "j M")},
                     url, "doc-check", act=_("Check the bill"), act_url=url)
    for b in samity_running(user, today):
        if b.unpaid:
            url = reverse("samity_members", args=[b.s.pk])
            yield Do(today, ngettext("%(title)s: %(n)s member hasn't paid yet", "%(title)s: %(n)s members haven't paid yet", len(b.unpaid)) % {"title": b.s.name, "n": len(b.unpaid)},
                     _("A samity you run"), url, "users", act=_("Remind them"), act_url=url)
    for t in due_now(user, today, DAYS):
        lent = t.way == t.LENT
        yield Do(max(t.due, today), t.thing, (_("%(name)s should give it back") if lent else _("To give back to %(name)s")) % {"name": t.name}, reverse("thing_list"), "wrench", late=t.due < today,
                 act=_("Ask for it") if lent else _("See it"), act_url=reverse("thing_list"))
    found = overdue(user, today, ServerSettings.current().balance_check_days)
    if found:
        yield Do(today, _("Check your balances"), _("Last checked on %(d)s") % {"d": date_format(found[0], "j M")} if found[1] else _("Never checked yet"),
                 reverse("wallet_check"), "wallet", act=_("Check now"), act_url=reverse("wallet_check"))
    else:
        again = sooner(user, today, ServerSettings.current().balance_check_days)
        if again:
            yield Do(today, _("%(names)s: check it a bit sooner") % {"names": ", ".join(x.name for x in again)}, _("Corrected in most of its last checks"),
                     reverse("wallet_check"), "wallet", act=_("Check now"), act_url=reverse("wallet_check"))


def _settled(user, today):
    """What was finished in the last seven days: {"out": (how many, how much), "in": (…)}, or None."""
    from apps.cards.models import CardEntry, EntryKind, MerchantReturn
    from apps.creditors.models import Transaction
    from apps.debtors.models import Transaction as Lent
    from apps.shops.models import Transaction as Baki

    since = {"date__gt": today - timedelta(days=7), "date__lte": today}
    out = [Transaction.objects.filter(creditor__user=user, transaction_type=Transaction.REPAY, let_go=False, **since),
           Baki.objects.filter(shop__user=user, transaction_type=Baki.PAYMENT, let_go=False, **since),
           CardEntry.objects.filter(card__user=user, kind=EntryKind.PAY, **since)]
    back = [Lent.objects.filter(debtor__user=user, transaction_type=Lent.RECEIVE, let_go=False, **since),
            MerchantReturn.objects.filter(merchant__user=user, **since)]

    def add(asked):
        got = [q.order_by().aggregate(n=Count("pk"), t=Sum("amount")) for q in asked]
        return sum(g["n"] for g in got), sum((g["t"] or ZERO for g in got), ZERO)

    done = {"out": add(out), "in": add(back)}
    return done if done["out"][0] or done["in"][0] else None


def rows_for(request, today):
    """(Forecast of the week, [Do] in the order to do them)."""
    from .upcoming import forecast

    f = forecast(request.user, today, DAYS)
    rows = [*_money(f), *_merchants(request, today, f.end), *_looks(request.user, today)]
    # late first; then by day: what goes out, what comes in, what to look at, what comes by itself
    rows.sort(key=lambda r: (not r.late, r.day, r.amount is None, not r.act, r.is_in, -abs(r.amount or ZERO)))
    return f, rows


@login_required
def week_view(request):
    today = timezone.localdate()
    f, rows = rows_for(request, today)
    late = [r for r in rows if r.late]
    days = []
    for n in range(DAYS + 1):
        day = today + timedelta(days=n)
        days.append({"date": day, "n": n, "rows": [r for r in rows if not r.late and r.day == day]})
    counted = [r for r in rows if r.amount is not None and not r.apart]
    return render(request, "overview/week.html", {
        "today": today, "end": f.end, "f": f, "late": late, "days": [d for d in days if d["rows"] or d["n"] == 0],
        "quiet": [d["date"] for d in days if not d["rows"] and d["n"]], "todo": sum(1 for r in rows if r.act),
        "pay": -sum((r.amount for r in counted if r.amount < 0), ZERO), "get": sum((r.amount for r in counted if r.amount > 0), ZERO),
        "held": sum((r.amount for r in rows if r.apart), ZERO), "settled": _settled(request.user, today),
    })
