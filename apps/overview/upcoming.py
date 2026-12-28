"""Upcoming money on the personal side: dues and installments either way,
regular income and regular spending, against the money in your wallets."""
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.forecast import Item, build, repeat

ZERO = Decimal(0)


def _ledgers(user):
    from apps.creditors.models import Creditor, Transaction as CT
    from apps.debtors.models import Debtor, Transaction as DT
    from apps.shops.models import Shop, Transaction as ST

    # (people, money-out type, money-back type, page, + when it comes to you / − when you pay, label)
    return [
        # (inactive ones are set aside: not in the forecast)
        (Creditor.objects.filter(user=user, is_active=True), CT.BORROW, CT.REPAY, "creditor_detail", -1, _("Pay back")),
        (Shop.objects.filter(user=user, is_active=True), ST.PURCHASE, ST.PAYMENT, "shop_detail", -1, _("Shop due")),
        (Debtor.objects.filter(user=user, is_active=True), DT.LEND, DT.RECEIVE, "debtor_detail", 1, _("To collect")),
    ]


def ledger_items(user, today, until):
    """Dues with a date, and installment plans, on every ledger. Also returns
    what's owed with no date set (it can't be placed on a day)."""
    from apps.plans.services import status as plan_status

    from apps.debtors.promises import open_for

    items, undated = [], {"count": 0, "in": ZERO, "out": ZERO}
    said = open_for(user, today)                 # the days debtors gave themselves: the money is expected then
    for qs, out_type, back_type, page, sign, label in _ledgers(user):
        rows = qs.annotate(
            out=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=out_type)), Value(0, output_field=DecimalField())),
            back=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=back_type)), Value(0, output_field=DecimalField())),
        ).select_related("plan")
        for r in rows:
            remaining = r.out - r.back
            if remaining <= 0:
                continue
            url = reverse(page, args=[r.pk])
            plan, promise = getattr(r, "plan", None), said.get(r.pk) if sign > 0 else None
            if promise:
                part = min(promise.left, remaining) if promise.left else remaining
                items.append(Item(promise.day, part, r.name, _("They said they'd pay"), url, "said"))
                rest = remaining - part
                if rest > 0 and plan is None and r.due_date and r.due_date > promise.day:
                    items.append(Item(r.due_date, rest, r.name, label, url, "due"))
                elif rest > 0 and plan is None:
                    undated["count"] += 1
                    undated["in"] += rest
                elif rest > 0:                   # an installment plan: the ones after the one they gave a day for
                    left, st = rest, plan_status(plan, today)
                    for when in st.dates[st.paid_count + 1:]:
                        if when > until or left <= 0:
                            break
                        items.append(Item(max(when, promise.day), min(plan.amount, left), r.name, _("Installment") + " · " + label, url, "plan"))
                        left -= plan.amount
            elif plan is not None:
                st = plan_status(plan, today)
                left = remaining
                for n, when in enumerate(st.dates[st.paid_count:]):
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
    items += card_items(user, today, until)
    return items, undated


def card_items(user, today, until):
    """Credit card bills: the one to pay now, and the next one as it stands (EMI installments included)."""
    from apps.cards.services import states

    items = []
    for st in states(user, today):
        url = reverse("card_detail", args=[st.card.pk])
        b = st.to_pay
        if b:
            items.append(Item(b.due, -b.left, st.card.name, _("Card bill"), url, "bill"))
        if st.next_new > 0 and st.next_due <= until:
            items.append(Item(st.next_due, -st.next_new, st.card.name, _("Next card bill, so far"), url, "bill"))
    return items


def recurring_items(user, today, until):
    from apps.expense.models import RecurringExpense
    from apps.income.models import RecurringIncome

    items = []
    for r in RecurringIncome.objects.filter(source__user=user, is_active=True).select_related("source"):
        for d in repeat(r.next_run_date, r._advance, until, r.end_date):
            items.append(Item(r._effective_date(d), r.amount, r.source.name, _("Regular income"), reverse("recurring_income_list"), "recurring"))
    for r in RecurringExpense.objects.filter(user=user, is_active=True).select_related("category"):
        name = r.category.name if r.category_id else _("Regular spending")
        for d in repeat(r.next_run_date, r._advance, until, r.end_date):
            items.append(Item(r._effective_date(d), -r.amount, name, _("Regular spending"), reverse("recurring_expense_list"), "recurring"))
    return items


def forecast(user, today, days):
    from datetime import timedelta

    from apps.expense.models import generate_due_recurring_expense
    from apps.income.models import generate_due_recurring_income
    from apps.wallets.services import holding

    # Regular income and spending that's due is written down first (as their
    # own pages do), so it's in the wallets rather than counted as late.
    # (Celery on: the worker has written them down already, each hour.)
    from apps.core import jobs

    if jobs.pages_do_it():
        generate_due_recurring_income(user)
        generate_due_recurring_expense(user)
    wallets = holding(user)
    now = sum((w.balance for w in wallets), ZERO)
    until = today + timedelta(days=days)
    dues, undated = ledger_items(user, today, until)
    # Wallets are optional: without one there's no "money now", so only the
    # coming and going is shown, not a warning that it will run out.
    f = build(now, dues + recurring_items(user, today, until), today, days, tracked=bool(wallets))
    f.undated = undated
    return f
