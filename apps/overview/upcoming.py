"""Upcoming money on the personal side: dues and installments either way, samity
payments and turns, big costs of the year, regular income and regular spending,
against the money in your wallets."""
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.forecast import Item, build, repeat

ZERO = Decimal(0)


def ledger_items(user, today, until):
    """Dues with a date, and installment plans, on every ledger. Also returns
    what's owed with no date set (it can't be placed on a day)."""
    from apps.core import promises
    from apps.core.ledgers import everyone
    from apps.plans.services import status as plan_status

    items, undated = [], {"count": 0, "in": ZERO, "out": ZERO}
    acts = {"creditor": (_("I paid back"), "REPAY"), "shop": (_("I paid"), "PAYMENT"), "debtor": (_("Got it back"), "RECEIVE")}
    labels = {"creditor": _("Pay back"), "shop": _("Shop due"), "debtor": _("To collect")}
    for ledger in everyone(user):
        said, sign, label = promises.open_for(user, ledger.key, today), ledger.sign, labels[ledger.key]      # the days they gave, or you gave them
        act, record = acts[ledger.key]
        first = len(items)
        for r in ledger.active:                      # (inactive ones are set aside: not in the forecast)
            remaining = r.left
            if remaining <= 0:
                continue
            url = reverse(ledger.page, args=[r.pk])
            plan, promise = getattr(r, "plan", None), said.get(r.pk)
            if promise:
                part = min(promise.left, remaining) if promise.left else remaining
                items.append(Item(promise.day, sign * part, r.name, _("They said they'd pay") if sign > 0 else _("You said you'd pay"), url, "said" if sign > 0 else "mine"))
                rest = remaining - part
                if rest > 0 and plan is None and r.due_date and r.due_date > promise.day:
                    items.append(Item(r.due_date, sign * rest, r.name, label, url, "due"))
                elif rest > 0 and plan is None:
                    undated["count"] += 1
                    undated["in" if sign > 0 else "out"] += rest
                elif rest > 0:                   # an installment plan: the ones after the one the day was given for
                    left, st = rest, plan_status(plan, today)
                    for when in st.dates[st.paid_count + max(int(part // plan.amount), 1):]:
                        if when > until or left <= 0:
                            break
                        items.append(Item(max(when, promise.day), sign * min(plan.amount, left), r.name, _("Installment") + " · " + label, url, "plan"))
                        left -= plan.amount
            elif plan is not None:
                st = plan_status(plan, today)
                left = remaining
                ahead = st.dates[st.paid_count:]
                if st.missed > 1:                # everything that's late is one line, on the first day that was missed
                    ahead = [ahead[0], *(d for d in ahead[1:] if d > today)]
                for n, when in enumerate(ahead):
                    if when > until or left <= 0:
                        break
                    amount = min(st.next_amount if n == 0 else plan.amount, left)
                    left -= amount
                    items.append(Item(when, sign * amount, r.name, _("Installment") + " · " + label, url, "plan"))
            elif r.due_date:
                items.append(Item(r.due_date, sign * remaining, r.name, label, url, "due"))
            else:
                undated["count"] += 1
                undated["in" if sign > 0 else "out"] += remaining
        for i in items[first:]:
            i.act, i.act_url = act, f"{i.url}?record={record}&amount={abs(i.amount):.2f}#record"
    items += family_items(user, today)
    items += card_items(user, today, until)
    return items, undated


def family_items(user, today):
    """Family members with an add-on card who said which day they'll pay you back."""
    from apps.core import promises

    said = promises.open_for(user, "family", today)
    if not said:
        return []
    from apps.cards.models import AddonCard
    from apps.cards.watch import owed_by

    items = []
    for a in AddonCard.objects.filter(pk__in=said, is_active=True, pays_back=True, card__is_active=True):
        left, p = owed_by(a, today), said[a.pk]
        if left > 0:
            items.append(Item(p.day, min(p.left, left) if p.left else left, a.name, _("They said they'd pay"), reverse("card_addon_statement", args=[a.pk]), "said",
                              act=_("Got it back"), act_url=reverse("card_addon_statement", args=[a.pk]) + "#settle"))
    return items


def card_items(user, today, until):
    """Credit card bills: the one to pay now, and the next one as it stands (EMI installments included)."""
    from apps.cards.services import states

    items = []
    for st in states(user, today):
        url = reverse("card_detail", args=[st.card.pk])
        b = st.to_pay
        if b:
            items.append(Item(b.due, -b.left, st.card.name, _("Card bill"), url, "bill", act=_("Pay the bill"), act_url=reverse("card_entry_add", args=[st.card.pk, "pay"])))
        if st.next_new > 0 and st.next_due <= until:
            items.append(Item(st.next_due, -st.next_new, st.card.name, _("Next card bill, so far"), url, "bill"))
    return items


def recurring_rules(user):
    """(regular income, regular spending) in use."""
    from apps.expense.models import RecurringExpense
    from apps.income.models import RecurringIncome

    return (list(RecurringIncome.objects.filter(source__user=user, is_active=True).select_related("source")),
            list(RecurringExpense.objects.filter(user=user, is_active=True).select_related("category")))


def recurring_items(user, today, until, rules=None):
    incomes, spendings = rules or recurring_rules(user)
    items = []
    for r in incomes:
        for d in repeat(r.next_run_date, r._advance, until, r.end_date):
            items.append(Item(r._effective_date(d), r.amount, r.source.name, _("Regular income"), reverse("recurring_income_list"), "recurring"))
    for r in spendings:
        name = r.category.name if r.category_id else _("Regular spending")
        for d in repeat(r.next_run_date, r._advance, until, r.end_date):
            items.append(Item(r._effective_date(d), -r.amount, name, _("Regular spending"), reverse("recurring_expense_list"), "recurring"))
    return items


def forecast(user, today, days):
    from datetime import timedelta

    from apps.expense.models import generate_due_recurring_expense
    from apps.goals import big_costs, samity
    from apps.income.models import generate_due_recurring_income
    from apps.wallets.services import holding

    # Regular income and spending that's due is written down first (as their
    # own pages do), so it's in the wallets rather than counted as late.
    # (Celery on: the worker has written them down already, each hour.)
    from apps.core import jobs

    rules = recurring_rules(user)
    if jobs.pages_do_it() and any(r.next_run_date <= today for kind in rules for r in kind):
        generate_due_recurring_income(user)
        generate_due_recurring_expense(user)
        rules = recurring_rules(user)                    # their next days have moved
    wallets = holding(user)
    now = sum((w.balance for w in wallets), ZERO)
    until = today + timedelta(days=days)
    dues, undated = ledger_items(user, today, until)
    dues += samity.items(user, today, until) + big_costs.items(user, today, until)
    # Wallets are optional: without one there's no "money now", so only the
    # coming and going is shown, not a warning that it will run out.
    f = build(now, dues + recurring_items(user, today, until, rules), today, days, tracked=bool(wallets))
    f.undated = undated
    return f
