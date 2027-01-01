import logging
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from datetime import time, timedelta

from apps.contributors.models import Contribution
from apps.creditors.models import Transaction as CreditorTransaction
from apps.debtors.models import Transaction as DebtorTransaction
from apps.expense.models import Expense
from apps.household.models import Purchase
from apps.income.models import IncomeTransaction
from apps.shops.models import Transaction as ShopTransaction
from apps.goals.services import goal_rows, totals as goal_totals
from apps.core.stats import change, last_n_month_starts, month_start, trend_summary

from .insights import jumps
from .reminders import remind_hour
from .report import Ledger

logger = logging.getLogger(__name__)

DUE_SOON_DAYS = 7

ZERO = Decimal("0.00")


@login_required
def networth_view(request):
    user = request.user
    from apps.goals.views import catch_up_autosaves
    catch_up_autosaves(request, page=True)
    _catch_up_reminders(request)

    # ── Balances: what would be settled if everyone paid up today ──
    #
    # Receivables: money owed TO you.
    # (inactive people and shops are set aside: left out of every balance here — inactive_open() says what that leaves out)
    from apps.core.ledgers import everyone

    creditors_payable, shops_payable, debtors_receivable = (sum((r.left for r in ledger.active), ZERO) for ledger in everyone(user))
    from apps.cards.services import merchants_owed
    merchants_receivable = merchants_owed(user, timezone.localdate())   # paid a merchant's QR by card: they owe the cash back
    from apps.goals.samity import balances as samity_balances

    samity_held, samity_owed = samity_balances(user, timezone.localdate())      # yours, still with them; had your turn: still to be paid in
    receivables = debtors_receivable + merchants_receivable + samity_held

    # Payables: money you owe. Creditors and Shops are structurally
    # identical (an amount owed to a third party); Household Members are
    # people who fronted bazar money and haven't been fully paid back.
    # Household Members' balance is clipped to >0 per member (matching the
    # Household dashboard's own convention) since an overpaid member isn't
    # a "negative debt" that offsets what you owe elsewhere.
    household_members = [m for m in _members(user) if m.is_active]
    household_payable = sum(
        (m.balance_due for m in household_members if m.balance_due > 0), ZERO
    )

    from apps.cards.services import total_owed as cards_owed

    cards_payable = cards_owed(user, timezone.localdate())       # credit cards: everything owed on them, EMIs included
    payables = creditors_payable + shops_payable + household_payable + cards_payable + samity_owed
    net_balance = receivables - payables

    # ── Lifetime cash flow: everything ever earned vs ever spent ──
    #
    # Income covers salary/business-style income sources; Contributors
    # covers voluntary support (sponsors, donors) — both are money that
    # came in, so both count as income here.
    today = timezone.localdate()
    flow = Ledger(user).months(user, today)         # each part by month, asked once: lifetime, this month and the last 12 come from it

    def ever(part):
        return sum((whole for whole, _so_far in flow.get(part, {}).values()), ZERO)

    income_earned, contributions_received = ever("income"), ever("contrib")
    family_back = ever("family_back")        # family paying you back for their add-on credit card
    total_income = income_earned + contributions_received + family_back

    # Spending is what left your hands. Household purchases are only counted
    # here when nobody fronted them (buyer is unset) — a purchase a member
    # fronted, or one on credit at a shop, is a payable above until you pay
    # it, and only then is it spent. Counting both would double-subtract
    # the same taka from your net position.
    expense_spent, household_spent_by_you, shops_paid = ever("expense"), ever("bazar"), ever("shops")
    paid_back, transfer_fees, card_costs = ever("paid_back"), ever("fees"), ever("cards") + ever("card_fees")
    total_expense = expense_spent + household_spent_by_you + shops_paid + paid_back + transfer_fees + card_costs

    net_cash_flow = total_income - total_expense

    # ── This month: money in vs money out, and the savings rate ──
    last_start = month_start(today, -1)
    INS, OUTS = ("income", "contrib", "family_back"), ("expense", "bazar", "shops", "paid_back", "cards", "fees", "card_fees")

    def of(parts, first, so_far=False):
        """What moved in the month that starts on `first`: all of it, or up to today's day of the month."""
        return sum((flow.get(p, {}).get(first.year * 12 + first.month, (ZERO, ZERO))[so_far] for p in parts), ZERO)

    in_month, out_month = of(INS, today, True), of(OUTS, today, True)
    saved_month = in_month - out_month

    months = last_n_month_starts(12, today)
    in_series, out_series = [of(INS, m) for m in months], [of(OUTS, m) for m in months]
    net_series = [a - b for a, b in zip(in_series, out_series)]

    from apps.wallets.services import holding

    wallets = holding(user)
    wallets_total = sum((w.balance for w in wallets), ZERO)
    hour = timezone.localtime().hour
    context = {
        "greeting": _greeting(hour),
        "starter": _starter_steps(user, flow),
        "recent": _recent_entries(user),
        # Plain answer to "how much do I really have?": the money in your
        # wallets, plus what others owe you, minus what you owe.
        "settled": wallets_total + receivables - payables,
        "wallets": wallets,
        "wallets_total": wallets_total,
        "today": today,
        "in_month": in_month,
        "out_month": out_month,
        "saved_month": saved_month,
        "savings_rate": int(saved_month / in_month * 100) if in_month > 0 else None,
        "in_change": change(in_month, of(INS, last_start, True)),
        "out_change": change(out_month, of(OUTS, last_start, True)),
        "last_label": last_start,
        "months": months,
        "in_series": [float(v) for v in in_series],
        "out_series": [float(v) for v in out_series],
        "in_12": sum(in_series, ZERO),
        "out_12": sum(out_series, ZERO),
        "net_12": sum(net_series, ZERO),
        "positive_months": sum(1 for v in net_series if v > 0),
        "attention": (attention := _attention(user, today)),
        "to_remind": any(a["kind"] == "collect" and not a.get("apart") for a in attention),
        "jumps": jumps(user, today),
        "upcoming": _upcoming(user, today),
        "goals": goal_rows(user, "active", today)[:3],
        "goal_totals": goal_totals(user),
        "receivables": receivables,
        "debtors_receivable": debtors_receivable,
        "merchants_receivable": merchants_receivable,
        "creditors_payable": creditors_payable,
        "shops_payable": shops_payable,
        "household_payable": household_payable,
        "cards_payable": cards_payable,
        "samity_held": samity_held,
        "samity_owed": samity_owed,
        "payables": payables,
        "net_balance": net_balance,
        "income_earned": income_earned,
        "contributions_received": contributions_received,
        "family_back": family_back,
        "contributors_received": ever("contrib_on"),   # (the tile)
        "inactive_open": inactive_open(user),
        "total_income": total_income,
        "expense_spent": expense_spent,
        "household_spent_by_you": household_spent_by_you,
        "shops_paid": shops_paid,
        "paid_back": paid_back,
        "transfer_fees": transfer_fees,
        "card_costs": card_costs,
        "total_expense": total_expense,
        "net_cash_flow": net_cash_flow,
        # Pre-clamped 0-100 bar widths, computed here (not via {% widthratio %}
        # in the template) so a negative balance — e.g. someone repaid more
        # than they borrowed — can never produce an invalid negative width.
        "receivables_pct": _bar_percent(receivables, receivables, payables),
        "payables_pct": _bar_percent(payables, receivables, payables),
        "income_pct": _bar_percent(total_income, total_income, total_expense),
        "expense_pct": _bar_percent(total_expense, total_income, total_expense),
    }
    from apps.accounts.alerts import to_ask
    from apps.accounts.trusted import to_answer
    from apps.accounts.twofactor import suggest

    context["suggest_two_step"] = suggest(user)
    context["ask_device"] = to_ask(request)
    context["ask_helper"] = to_answer(user)
    return render(request, "overview/networth.html", context)


def _greeting(hour):
    from django.utils.translation import gettext as _
    if 5 <= hour < 12:
        return _("Good morning")
    if 12 <= hour < 17:
        return _("Good afternoon")
    return _("Good evening")


def _starter_steps(user, flow):
    """First steps for someone new. None once every step is done, so the
    card disappears by itself. `flow`: report.Ledger.months."""
    from django.utils.translation import gettext as _
    from apps.budgets.models import Budget
    from apps.core.ledgers import everyone
    from apps.goals.models import SavingsGoal
    from apps.wallets.services import balances

    steps = [
        (bool(balances(user)), _("Add where you keep money"), _("Cash in hand, bank account, bKash or Nagad."), reverse("wallet_create")),
        ("income" in flow, _("Record money you got"), _("Salary, business income, rent or a gift."), reverse("pick", args=["income"])),
        ("expense" in flow, _("Record something you spent"), _("Rent, bills, food, transport…"), reverse("expense_create")),
        (any(ledger.rows for ledger in everyone(user)),
         _("Add a loan or a due"), _("Money you borrowed, lent, or owe a shop."), reverse("pick", args=["borrow"])),
        (Budget.objects.filter(user=user).exists() or SavingsGoal.objects.filter(user=user).exists(),
         _("Plan ahead"), _("A monthly spending limit or a savings goal."), reverse("budget_list")),
    ]
    done = sum(1 for d, *_rest in steps if d)
    if done == len(steps):
        return None
    return {"done": done, "total": len(steps), "steps": [
        {"no": i, "done": d, "title": t, "text": x, "url": u} for i, (d, t, x, u) in enumerate(steps, 1)
    ]}


def _recent_entries(user, limit=6):
    """The last few things recorded anywhere, newest first, so Home answers
    "did I already write that down?" — whichever page it was written on."""
    from django.utils.translation import gettext as _

    from apps.goals.models import SamityEntry
    from apps.household.models import Settlement

    rows = []

    def add(qs, make):
        for o in qs.order_by("-date", "-created_at")[:limit]:
            rows.append((o.date, o.created_at, *make(o)))

    def on_card(r):          # paid with a credit card (CardEntry.expense / .bazar): its name, else None
        ce = getattr(r, "card_entry", None)
        return ce.card.name if ce else None

    add(Expense.objects.filter(user=user).select_related("category", "card_entry__card"),
        lambda e: (e.category.name if e.category_id else _("General"),
                   _("Spent, on %(card)s") % {"card": on_card(e)} if on_card(e) else _("Spent"), -e.amount, "critical", reverse("expense_list")))
    add(IncomeTransaction.objects.filter(source__user=user).select_related("source"),
        lambda t: (t.source.name, _("Money in"), t.amount, "good", reverse("income_source_detail", args=[t.source_id])))

    def creditor_row(t):
        borrowed = t.transaction_type == CreditorTransaction.BORROW
        if t.let_go:                # no money moved (core/let_go.py)
            return t.creditor.name, t.get_transaction_type_display(), -t.amount, "muted", reverse("creditor_detail", args=[t.creditor_id])
        return (t.creditor.name, _("Borrowed") if borrowed else _("Paid back"), t.amount if borrowed else -t.amount,
                "good" if borrowed else "critical", reverse("creditor_detail", args=[t.creditor_id]))
    add(CreditorTransaction.objects.filter(creditor__user=user).select_related("creditor"), creditor_row)

    def debtor_row(t):
        lent = t.transaction_type == DebtorTransaction.LEND
        if t.let_go:
            return t.debtor.name, t.get_transaction_type_display(), -t.amount, "muted", reverse("debtor_detail", args=[t.debtor_id])
        return (t.debtor.name, _("Lent") if lent else _("Got back"), -t.amount if lent else t.amount,
                "critical" if lent else "good", reverse("debtor_detail", args=[t.debtor_id]))
    add(DebtorTransaction.objects.filter(debtor__user=user).select_related("debtor"), debtor_row)

    def shop_row(t):
        # Bought on credit moves no money yet: still a minus (it's owed), in the warning colour, not as spent.
        bought = t.transaction_type == ShopTransaction.PURCHASE
        if t.let_go:
            return t.shop.name, t.get_transaction_type_display(), -t.amount, "muted", reverse("shop_detail", args=[t.shop_id])
        return (t.shop.name, _("Bought on baki") if bought else _("Paid the shop"), -t.amount,
                "warn" if bought else "critical", reverse("shop_detail", args=[t.shop_id]))
    add(ShopTransaction.objects.filter(shop__user=user).select_related("shop"), shop_row)

    def bazar_row(p):
        kind = (_("Bazar, paid by %(name)s") % {"name": p.buyer.name} if p.buyer_id else
                _("Bazar, on %(card)s") % {"card": on_card(p)} if on_card(p) else _("Bazar"))
        return (p.category.name if p.category_id else _("Bazar"), kind, -p.amount, "warn" if p.buyer_id else "critical",
                reverse("household_month_detail", kwargs={"year": p.date.year, "month": p.date.month}))
    add(Purchase.objects.filter(user=user).select_related("category", "buyer", "card_entry__card"), bazar_row)
    add(Settlement.objects.filter(member__user=user).select_related("member"),
        lambda s: (s.member.name, _("Paid back"), -s.amount, "critical", reverse("household_member_detail", args=[s.member_id])))
    add(Contribution.objects.filter(contributor__user=user).select_related("contributor"),
        lambda c: (c.contributor.name, _("Received"), c.amount, "good", reverse("contributor_detail", args=[c.contributor_id])))

    def samity_row(e):
        got = e.transaction_type == SamityEntry.GET
        return e.samity.name, _("From the samity") if got else _("Paid into the samity"), e.amount if got else -e.amount, "good" if got else "critical", reverse("samity_detail", args=[e.samity_id])
    add(SamityEntry.objects.filter(samity__user=user).select_related("samity"), samity_row)

    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [{"date": d, "title": title, "kind": kind, "amount": amount, "tone": tone, "url": url}
            for d, _created, title, kind, amount, tone, url in rows[:limit]]


def _bar_percent(value, *comparison_values):
    """Width (0-100) for `value` relative to the largest of comparison_values.
    Never negative, never divides by zero."""
    scale = max((v for v in comparison_values), default=ZERO)
    if scale <= 0 or value <= 0:
        return 0
    return min(100, int((value / scale) * 100))


def _members(user):
    """The household's members with what's still to give each, read once per page."""
    from apps.core.once import once

    return once(("members with balances", user.pk), lambda: list(user.household_members.with_balances()))


def inactive_open(user):
    """What inactive people and shops still have open — left out of Home's balances, said under them so nothing is
    lost from sight. [{"label", "amount", "count", "url"}], only the kinds with something open."""
    from django.utils.translation import gettext as _

    from apps.core.ledgers import everyone

    creditors, shops, debtors = everyone(user)
    rows = []
    for ledger, label, url in ((debtors, _("owed to you"), "debtor_list"), (creditors, _("you owe"), "creditor_list"), (shops, _("shop dues"), "shop_list")):
        idle = [r for r in ledger.rows if not r.is_active]
        amount = sum((r.left for r in idle), ZERO)
        if amount:
            rows.append({"label": label, "amount": amount, "count": len(idle), "url": reverse(url) + "?status=inactive"})
    members = [m for m in _members(user) if not m.is_active and m.balance_due > 0]
    if members:
        rows.append({"label": _("owed to family"), "amount": sum((m.balance_due for m in members), ZERO), "count": len(members),
                     "url": reverse("household_member_list") + "?status=inactive"})
    return rows


def _upcoming(user, today):
    from .upcoming import forecast

    return forecast(user, today, 30)


def _attention(user, today):
    """Overdue and due-soon balances across every ledger with due dates,
    most urgent first — so one list answers "what needs doing?"."""
    from apps.core import promises
    from apps.core.ledgers import everyone
    from apps.plans.services import status as plan_status

    cutoff = today + timedelta(days=DUE_SOON_DAYS)
    items = []

    def said_row(name, promise, remaining, kind, url):
        """The day they gave themselves, or you gave them, counts instead of the due date."""
        if promise.day <= cutoff:
            items.append({"name": name, "amount": min(promise.left, remaining) if promise.left else remaining, "due_date": promise.day,
                          "kind": kind, "installment": False, "said": True, "overdue": promise.over, "days": promise.days, "late": -promise.days, "url": url})

    for ledger in everyone(user):
        said, kind = promises.open_for(user, ledger.key, today), "collect" if ledger.sign > 0 else "pay"
        for r in ledger.active:
            if r.left <= 0:
                continue
            url = reverse(ledger.page, args=[r.pk])
            if r.pk in said:
                said_row(r.name, said[r.pk], r.left, kind, url)
            elif r.due_date and r.due_date <= cutoff:
                plan = getattr(r, "plan", None)
                items.append({
                    # On an installment plan, what's due is the installment (and anything late), not the whole balance.
                    "name": r.name, "amount": plan_status(plan).next_amount if plan else r.left, "due_date": r.due_date, "kind": kind,
                    "installment": plan is not None,
                    "overdue": r.due_date < today, "days": (r.due_date - today).days, "late": (today - r.due_date).days, "url": url,
                })
    family = promises.open_for(user, "family", today)
    if family:
        from .upcoming import family_items

        for i in family_items(user, today):
            if i.date <= cutoff:
                items.append({"name": i.title, "amount": i.amount, "due_date": i.date, "kind": "collect", "installment": False, "said": True,
                              "overdue": i.date < today, "days": (i.date - today).days, "late": (today - i.date).days, "url": i.url})
    from apps.cards.services import due_items

    for row in due_items(user, today):                 # credit card bills
        b, card = row["bill"], row["state"].card
        if b.due <= cutoff:
            items.append({"name": card.name, "amount": b.left, "due_date": b.due, "kind": "pay", "installment": False,
                          "overdue": b.due < today, "days": (b.due - today).days, "late": (today - b.due).days,
                          "url": reverse("card_detail", args=[card.pk])})
    from apps.goals import big_costs, samity

    for i in samity.items(user, today, cutoff) + big_costs.items(user, today, cutoff):
        items.append({"name": i.title, "amount": abs(i.amount), "due_date": i.date, "kind": "collect" if i.amount > 0 else "pay", "installment": False, "apart": True,
                      "overdue": i.date < today, "days": (i.date - today).days, "late": (today - i.date).days, "url": i.url})
    items.sort(key=lambda i: i["due_date"])
    return items


# ── "Record money": who was it with? ──
#
# One tap from Home for the everyday entries that belong to a person or a
# source. The list opens that person's page with the entry form ready.

def _pick_kinds():
    from django.utils.translation import gettext_lazy as _
    from apps.creditors.models import Creditor
    from apps.debtors.models import Debtor
    from apps.income.models import IncomeSource
    from apps.shops.models import Shop

    lender = (Creditor, "transactions", CreditorTransaction.BORROW, CreditorTransaction.REPAY, "creditor_detail", "creditor_create")
    borrower = (Debtor, "transactions", DebtorTransaction.LEND, DebtorTransaction.RECEIVE, "debtor_detail", "debtor_create")
    shop = (Shop, "transactions", ShopTransaction.PURCHASE, ShopTransaction.PAYMENT, "shop_detail", "shop_create")
    return {
        "borrow": (_("Who did you borrow from?"), _("Pick the person. If they're new, add them first."), _("Add a new person"), lender, CreditorTransaction.BORROW, "owe"),
        "repay": (_("Who are you paying back?"), _("People you still owe come first."), _("Add a new person"), lender, CreditorTransaction.REPAY, "owe"),
        "lend": (_("Who did you lend money to?"), _("Pick the person. If they're new, add them first."), _("Add a new person"), borrower, DebtorTransaction.LEND, "owed"),
        "collect": (_("Who paid you back?"), _("People who still owe you come first."), _("Add a new person"), borrower, DebtorTransaction.RECEIVE, "owed"),
        "shop": (_("Which shop?"), _("Buying on credit (baki) or paying the shop back."), _("Add a new shop"), shop, "", "owe"),
        "income": (_("Where did the money come from?"), _("Salary, business, rent, a gift… pick where it came from."), _("Add a new source"), None, "", "income"),
    }


@login_required
def pick_view(request, kind):
    from django.http import Http404
    from apps.income.models import IncomeSource

    kinds = _pick_kinds()
    if kind not in kinds:
        raise Http404
    title, help_text, add_label, ledger, record, side = kinds[kind]
    if ledger is None:
        rows = (IncomeSource.objects.filter(user=request.user)
                .annotate(total=Coalesce(Sum("transactions__amount"), Value(0, output_field=DecimalField())))
                .order_by("-is_active", "-total", "name"))
        items = [{"name": s.name, "amount": s.total, "active": s.is_active, "url": reverse("income_source_detail", args=[s.pk]) + "#record"} for s in rows]
        create = reverse("income_source_create") + "?record="
    else:
        model, rel, out_type, in_type, detail, create_name = ledger
        rows = model.objects.filter(user=request.user).annotate(
            out=Coalesce(Sum(f"{rel}__amount", filter=Q(**{f"{rel}__transaction_type": out_type})), Value(0, output_field=DecimalField())),
            back=Coalesce(Sum(f"{rel}__amount", filter=Q(**{f"{rel}__transaction_type": in_type})), Value(0, output_field=DecimalField())),
        )
        known = {}
        if kind == "lend":                          # how they've paid until now, before you lend again
            from .on_time import scores

            known = {s.person.pk: s for s in scores(request.user, kinds=("debtor",)) if s.level != "early"}
        items = [{"name": r.name, "amount": r.out - r.back, "active": r.is_active, "score": known.get(r.pk),
                  "url": f"{reverse(detail, args=[r.pk])}?record={record}#record"} for r in rows]
        # Paying back / collecting: people with a balance first, biggest first — the inactive ones after them all.
        items.sort(key=lambda i: (not i["active"], -(i["amount"] > 0), -i["amount"], i["name"].lower()))
        create = f"{reverse(create_name)}?record={record}"
    return render(request, "overview/pick.html", {
        "kind": kind, "title": title, "help_text": help_text, "add_label": add_label,
        "items": items, "create_url": create, "side": side,
        "idle_count": sum(1 for i in items if not i["active"]), "active_count": sum(1 for i in items if i["active"]),
    })


# ── How this app works: plain words, no accounting terms ──

def _help_content():
    from django.utils.translation import gettext_lazy as _
    steps = [
        (_("Add your wallets"), _("A wallet is anywhere you keep money: cash in hand, a bank account, bKash, Nagad. Add each one with how much is in it today."), "wallet_create"),
        (_("Write down money when it moves"), _("Spent something? Tap “I spent”. Got paid? Tap “I got money”. It takes a few seconds, and the app does all the adding up."), "home"),
        (_("Write down loans and dues"), _("Borrowed from a friend, lent to a cousin, bought on baki at a shop — write it down once, then add each payment as it happens."), "pick"),
        (_("Look at Home"), _("Home shows how much money you have, who owes you, who you owe, and what is due soon. Red means it needs attention."), "home"),
    ]
    words = [
        (_("Wallet"), _("A place you keep money — cash, bank, bKash. Every entry can say which wallet the money came from or went to, so each balance stays right.")),
        (_("Expense"), _("Money you spent and won't get back: food, rent, bills, travel.")),
        (_("Income"), _("Money you earned or received: salary, business profit, rent, a gift.")),
        (_("Creditor"), _("Someone you borrowed money from. You owe them.")),
        (_("Debtor"), _("Someone who borrowed money from you. They owe you.")),
        (_("Shop dues (baki)"), _("A shop where you take things now and pay later. The app keeps the running total.")),
        (_("Household (Bazar)"), _("Daily family shopping. If a family member paid, the app remembers that you owe them.")),
        (_("Contributor"), _("A relative or friend who supports you with money — not a loan, you don't pay it back.")),
        (_("Budget"), _("A limit you set for a month, like “food: ৳8,000”. The app warns you before you cross it.")),
        (_("Savings goal"), _("Something you are saving for, like Eid or a motorbike. Put money aside step by step and see how close you are.")),
        (_("Recurring"), _("An entry that repeats by itself, like monthly rent or salary, so you don't have to type it every time.")),
        (_("If everyone settled up today"), _("Your money now, plus what others owe you, minus what you owe. What you would really have if every loan and due were cleared.")),
    ]
    faqs = [
        (_("I made a mistake. How do I fix it?"), _("Tap the entry, then the ⋮ button, and choose Edit or Delete. Deleted things stay in “Recently deleted” for 30 days, so you can bring them back.")),
        (_("I moved money from bKash to cash. What do I write?"), _("Tap “Move money” on Home. It is not spending, so it won't show as an expense — it only changes the two wallet balances.")),
        (_("Someone paid back only part of a loan."), _("Open that person and add a payment for the amount they gave. The app shows what is still left.")),
        (_("How do I remind people who owe me?"), _("Open Debtors, tap All, then “Remind them”. Everyone who owes you is there, late ones first, with a message ready for WhatsApp or SMS. You look at it and press send yourself. It keeps who was reminded today.")),
        (_("They don't know where to send the money. Can the message say it?"), _("Yes. Open “Your own words” from Debtors and write your bKash or bank number at the top. Every message that asks for money then ends with it. For someone you pay, write theirs on their page: one tap copies it.")),
        (_("Someone said they'd pay on the 5th. Where do I write that?"), _("Open them in Debtors and tap “They gave a day”, then the day. They don't count as late until then, and you're told on that day. Their page also shows when you reminded them, when they paid and how often they kept their word.")),
        (_("I told someone I'd pay on the 10th. Can I be reminded?"), _("Yes. Open the creditor or the shop and tap “I gave a day”, then the day. You're reminded the day before and on the day, and it doesn't count as late until then.")),
        (_("Should I lend to them again?"), _("Look at “Who pays on time” (All → Who pays on time). Debtors, card merchants and family are side by side, with how often each paid on time and how long your money usually stays with them.")),
        (_("How do I tell the family what I owe them for the month's bazar?"), _("Open Household and tap “Send everyone their month's account”. Each member has a message ready: what they bought, what you gave back and what's left. You press send yourself.")),
        (_("We ate out together and I paid. How do I share the bill?"), _("Open Debtors, tap All, then “Split a bill”. Write the bill once and tap who was there: your part is a spend, theirs goes to what they owe you, and a message is ready for each.")),
        (_("On a trip several people pay for things. Who owes whom at the end?"), _("Open Debtors, tap All, then “Trips”. Write each bill with who paid and for whom. At the end it shows the fewest payments that settle everything, with a message for each, and your side goes to your books.")),
        (_("I'm in a samity. Is what I pay in an expense?"), _("No, it's still your money. Keep it under “Samity”: what you've paid in counts as yours until your turn, and after your turn the payments that are left count as what you owe.")),
        (_("I collect the samity's money. How do I keep track of who has paid?"), _("Open the samity, edit it and tick that you run it, then write the members. Each time you tick who has paid, and a reminder is ready for those who haven't.")),
        (_("Eid and the school fees always catch me short."), _("Write them in “Big costs of the year”. It says how much to put aside each month so the money is ready on the day.")),
        (_("I'm lending a big amount. Can I have it in writing?"), _("Yes. Open that person and tap “Make a loan paper to sign”. It's one page to print and sign, and you can keep a photo of the signed paper.")),
        (_("Somebody has my book or my drill. Can I write that down?"), _("Yes. Open Debtors, tap All, then “Things lent”. Write what it is and who has it. After a while the app reminds you, with a friendly message to ask for it back.")),
        (_("There's a wedding. How much did they give at ours?"), _("Look in the “Gift book” under Contributors. Write what you gave and got at each occasion, and when you write a new gift it says what that person gave you last time.")),
        (_("Can I get a reminder before something is due?"), _("Yes. Give a loan or a shop due a “due date”. It shows on Home in “Needs attention” a week before, and in red once it is late. To get it by email each morning, turn on the reminder email on the Upcoming money page.")),
        (_("I owe a friend money, and they owe me too."), _("Keep them in both lists — Creditors and Debtors — with the same phone number or name. “Both ways” in the menu shows what you owe each other overall, and “Set off” cancels the smaller amount on both sides so only the difference is left.")),
        (_("Can I keep a photo of the paper or the shop's memo?"), _("Yes. When you add an expense, a bazar, a loan entry or a shop due, tap “Take or choose a photo”. Only you can open it later, from the “receipt” or “memo” link on that entry.")),
        (_("How do I find an old entry?"),_("Use the search button at the top (the magnifying glass). Type a name, an amount or a note.")),
        (_("Is my data safe? Can I keep a copy?"), _("Only you can see your personal records. Use “Download my data” in the menu any time to save everything as Excel-ready files.")),
        (_("Someone is beside me. Can I hide my money?"), _("Tap the eye beside your total, and every amount says ৳••• until you tap it again. Under Account & security you can hide them in emails and notifications too.")),
        (_("What would my family do if something happened to me?"), _("Fill in “If something happens” under Account & security and print it: who to call, your banks and where the papers are. You can also name a trusted person, who can ask to see your accounts if you're away for long.")),
        (_("Can I use the app in Bangla?"), _("Yes. Open the menu and pick বাংলা under Language. You can switch back any time.")),
        (_("Can I put it on my phone like an app?"), _("Yes. In Chrome, open the menu and tap “Add to Home screen” (or “Install app”). It then opens full-screen like any other app.")),
    ]
    return steps, words, faqs


@login_required
def upcoming_view(request):
    """Upcoming money: dues, installments and regular income/spending over the
    next days, against what's in the wallets — and the day it would run short."""
    from apps.core.forecast import PERIODS, window

    from .upcoming import forecast

    days = window(request)
    return render(request, "overview/upcoming.html", {
        "f": forecast(request.user, timezone.localdate(), days), "days": days, "periods": PERIODS,
        "remind": request.user.profile, "remind_hour": time(remind_hour()),
    })


def _catch_up_reminders(request):
    """This person's morning reminder, if a scheduled task hasn't sent it."""
    from .reminders import catch_up

    try:
        catch_up(request)
    except Exception:  # noqa: BLE001 — never stop Home over an email
        logger.exception("money reminder catch-up")


@login_required
@require_POST
def reminders_view(request):
    """Turn the morning email on or off, or send one now to see it."""
    from django.utils.translation import gettext as _

    from apps.accounts.models import UserProfile

    from .reminders import send

    action = request.POST.get("action")
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    if not request.user.email:
        messages.error(request, _("Add your email first, under Account & security."))
    elif action == "on":
        profile.money_reminders = True
        profile.save(update_fields=["money_reminders"])
        messages.success(request, _("Morning reminders are on. They go to %(email)s on days something is late or due soon.") % {"email": request.user.email})
    elif action == "off":
        profile.money_reminders = False
        profile.save(update_fields=["money_reminders"])
        messages.success(request, _("Morning reminders are off."))
    elif action == "send":
        from apps.core.ratelimit import mail_blocked

        if mail_blocked(request):
            pass
        elif send(request.user, request=request, force=True) == "sent":
            messages.success(request, _("Sent to %(email)s.") % {"email": request.user.email})
        else:
            messages.error(request, _("The email couldn't be sent just now. Try again later."))
    return redirect(reverse("upcoming") + "#reminders")


@login_required
def help_view(request):
    steps, words, faqs = _help_content()
    links = {"wallet_create": reverse("wallet_create"), "home": reverse("home"), "pick": reverse("pick", args=["borrow"])}
    return render(request, "overview/help.html", {
        "steps": [(t, x, links[u]) for t, x, u in steps], "words": words, "faqs": faqs,
    })
