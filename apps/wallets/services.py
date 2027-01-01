from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from .models import Adjustment, Transfer, Wallet

ZERO = Decimal(0)


@dataclass
class Move:
    date: date
    wallet_id: int
    amount: Decimal       # + into the wallet, − out of it
    title: str
    detail: str = ""
    url: str = ""
    kind: str = ""
    balance: Decimal = ZERO
    pk: int = 0           # a correction's own number: it can be removed from the list
    ref: str = ""         # which record it is, the same every time (match.py keeps the ticks by it)


def _sources(user):
    """(queryset, sign or callable, title, detail fn, url fn, kind) for every entry that can name a wallet."""
    from apps.contributors.models import Contribution
    from apps.creditors.models import Transaction as CreditorTx
    from apps.debtors.models import Transaction as DebtorTx
    from apps.expense.models import Expense
    from apps.goals.models import SamityEntry
    from apps.household.models import Purchase, Settlement
    from apps.income.models import IncomeTransaction
    from apps.shops.models import Transaction as ShopTx

    return [
        (Expense.objects.filter(user=user).select_related("category"), lambda o: -1, lambda o: o.category.name if o.category_id else _("General"),
         lambda o: o.note, lambda o: reverse("expense_edit", args=[o.pk]), "expense"),
        (IncomeTransaction.objects.filter(source__user=user).select_related("source"), lambda o: 1, lambda o: str(o.source),
         lambda o: o.note, lambda o: reverse("income_source_detail", args=[o.source_id]), "income"),
        (CreditorTx.objects.filter(creditor__user=user).select_related("creditor"),
         lambda o: 1 if o.transaction_type == CreditorTx.BORROW else -1,
         lambda o: (_("Borrowed from %(name)s") if o.transaction_type == CreditorTx.BORROW else _("Repaid %(name)s")) % {"name": o.creditor.name},
         lambda o: o.note, lambda o: reverse("creditor_detail", args=[o.creditor_id]), "creditor"),
        (DebtorTx.objects.filter(debtor__user=user).select_related("debtor"),
         lambda o: -1 if o.transaction_type == DebtorTx.LEND else 1,
         lambda o: (_("Lent to %(name)s") if o.transaction_type == DebtorTx.LEND else _("Received from %(name)s")) % {"name": o.debtor.name},
         lambda o: o.note, lambda o: reverse("debtor_detail", args=[o.debtor_id]), "debtor"),
        (ShopTx.objects.filter(shop__user=user, transaction_type=ShopTx.PAYMENT).select_related("shop"), lambda o: -1,
         lambda o: _("Paid %(name)s") % {"name": o.shop.name}, lambda o: o.note, lambda o: reverse("shop_detail", args=[o.shop_id]), "shop"),
        (Purchase.objects.filter(user=user, buyer__isnull=True).select_related("category"), lambda o: -1,
         lambda o: _("Bazar: %(what)s") % {"what": o.category.name} if o.category_id else _("Bazar"), lambda o: o.description,
         lambda o: reverse("household_month_detail", kwargs={"year": o.date.year, "month": o.date.month}), "household"),
        (Settlement.objects.filter(member__user=user).select_related("member"), lambda o: -1,
         lambda o: _("Paid back %(name)s") % {"name": o.member.name}, lambda o: o.note,
         lambda o: reverse("household_member_detail", args=[o.member_id]), "household"),
        (Contribution.objects.filter(contributor__user=user).select_related("contributor"), lambda o: 1,
         lambda o: _("From %(name)s") % {"name": o.contributor.name}, lambda o: o.note,
         lambda o: reverse("contributor_detail", args=[o.contributor_id]), "contribution"),
        (SamityEntry.objects.filter(samity__user=user).select_related("samity"), lambda o: 1 if o.transaction_type == SamityEntry.GET else -1,
         lambda o: (_("From %(name)s") if o.transaction_type == SamityEntry.GET else _("Paid into %(name)s")) % {"name": o.samity.name},
         lambda o: o.note, lambda o: reverse("samity_detail", args=[o.samity_id]), "samity"),
    ]


def movements(user, wallet=None):
    """Every movement of money through the user's wallets, oldest first."""
    rows = []
    only = wallet.pk if wallet is not None else None
    for qs, sign, title, detail, url, kind in _sources(user):
        qs = qs.filter(wallet__isnull=False) if only is None else qs.filter(wallet_id=only)
        for o in qs:
            rows.append(Move(o.date, o.wallet_id, o.amount * sign(o), title(o), (detail(o) or "")[:80], url(o), kind, ref=f"{o._meta.label_lower}:{o.pk}"))
    transfers = Transfer.objects.filter(user=user).select_related("from_wallet", "to_wallet")
    for t in transfers:
        link = reverse("wallet_transfer_edit", args=[t.pk])
        if only is None or t.from_wallet_id == only:
            rows.append(Move(t.date, t.from_wallet_id, -(t.amount + t.fee), _("Sent to %(name)s") % {"name": t.to_wallet},
                             _("incl. %(fee)s fee") % {"fee": money(t.fee)} if t.fee else (t.note or ""), link, "transfer", ref=f"transfer:{t.pk}:out"))
        if only is None or t.to_wallet_id == only:
            rows.append(Move(t.date, t.to_wallet_id, t.amount, _("From %(name)s") % {"name": t.from_wallet}, t.note or "", link, "transfer", ref=f"transfer:{t.pk}:in"))
    from apps.cards.services import wallet_moves

    for when, wallet_id, amount, title, detail, link in wallet_moves(user, only):      # credit cards ↔ bKash, Nagad…
        rows.append(Move(when, wallet_id, amount, title, (detail or "")[:80], link, "card", ref=f"card:{link}:{when}:{amount}"))
    adjustments = Adjustment.objects.filter(wallet__user=user)
    if only is not None:
        adjustments = adjustments.filter(wallet_id=only)
    for a in adjustments:
        rows.append(Move(a.date, a.wallet_id, a.amount, _("Balance corrected"), a.note or "", "", "adjust", pk=a.pk, ref=f"adjust:{a.pk}"))
    # The opening balance already holds everything before its date.
    starts = dict(Wallet.objects.filter(user=user).values_list("pk", "opening_date"))
    rows = [m for m in rows if m.wallet_id in starts and m.date >= starts[m.wallet_id]]
    rows.sort(key=lambda m: (m.date, m.amount < 0))   # within a day, money in before money out
    return rows


def _signed_totals(user):
    """(queryset, sign) for every kind of entry that can name a wallet — the same
    entries as _sources(), split so each one is a plain sum the database can add up."""
    from apps.contributors.models import Contribution
    from apps.creditors.models import Transaction as CreditorTx
    from apps.debtors.models import Transaction as DebtorTx
    from apps.expense.models import Expense
    from apps.goals.models import SamityEntry
    from apps.household.models import Purchase, Settlement
    from apps.income.models import IncomeTransaction
    from apps.shops.models import Transaction as ShopTx

    return [
        (Expense.objects.filter(user=user), -1),
        (IncomeTransaction.objects.filter(source__user=user), 1),
        (CreditorTx.objects.filter(creditor__user=user, transaction_type=CreditorTx.BORROW), 1),
        (CreditorTx.objects.filter(creditor__user=user).exclude(transaction_type=CreditorTx.BORROW), -1),
        (DebtorTx.objects.filter(debtor__user=user, transaction_type=DebtorTx.LEND), -1),
        (DebtorTx.objects.filter(debtor__user=user).exclude(transaction_type=DebtorTx.LEND), 1),
        (ShopTx.objects.filter(shop__user=user, transaction_type=ShopTx.PAYMENT), -1),
        (Purchase.objects.filter(user=user, buyer__isnull=True), -1),
        (Settlement.objects.filter(member__user=user), -1),
        (Contribution.objects.filter(contributor__user=user), 1),
        (SamityEntry.objects.filter(samity__user=user, transaction_type=SamityEntry.GET), 1),
        (SamityEntry.objects.filter(samity__user=user).exclude(transaction_type=SamityEntry.GET), -1),
        (Adjustment.objects.filter(wallet__user=user), 1),
    ]


def balances(user, only=None):
    """{wallet id: balance now}, opening balance included — added up by the
    database, so Home and every entry form stay quick however long the history
    gets. Same rule as movements(): only entries on or after a wallet's
    opening date move it. `only` limits it to one wallet id. Added up once per page."""
    from apps.core.once import once

    return dict(once(("balances", user.pk, only), lambda: _balances(user, only)))


def _own(user):
    """All of the user's wallets, read once per page: the list is yours, the wallets are shared."""
    from apps.core.once import once

    return list(once(("wallets", user.pk), lambda: list(Wallet.objects.filter(user=user))))


def _balances(user, only):
    from apps.core import kept_sql

    wallets = _own(user) if only is None else Wallet.objects.filter(user=user, pk=only)
    totals = {w.pk: w.opening_balance for w in wallets}
    if not totals:
        return totals
    ids = sorted(totals)
    for wallet_id, total, way in kept_sql.rows(("balances", user.pk, *ids), lambda: _moves_question(user, ids)):
        totals[wallet_id] += way * kept_sql.num(total)
    return totals


def _moves_question(user, ids):
    """One question to the database for every kind of record, not one for each: (wallet, total, +1 or -1)."""
    from django.db.models import F, IntegerField, Sum, Value

    parts = []

    def add(qs, wallet_field, amount, sign):
        parts.append(qs.filter(**{f"{wallet_field}__in": ids, "date__gte": F(f"{wallet_field}__opening_date")})
                     .order_by().values(wallet_field).annotate(total=Sum(amount), way=Value(sign, output_field=IntegerField()))
                     .values_list(wallet_field, "total", "way"))

    for qs, sign in _signed_totals(user):
        add(qs, "wallet", "amount", sign)
    transfers = Transfer.objects.filter(user=user)
    add(transfers, "from_wallet", F("amount") + F("fee"), -1)
    add(transfers, "to_wallet", "amount", 1)
    from apps.cards.services import wallet_querysets

    for qs, amount, sign in wallet_querysets(user):     # money taken out of a card to it, card bills paid from it (+ fee)
        add(qs, "wallet", amount, sign)
    return parts[0].union(*parts[1:], all=True).order_by()


def warn_if_short(request, wallet_id):
    """After money leaves a wallet: if the app now shows it holding less than
    nothing, say so — usually the wrong wallet was picked, or an earlier entry
    is missing. The entry is saved either way."""
    if not wallet_id:
        return
    from django.contrib import messages

    balance = balances(request.user, only=wallet_id).get(wallet_id)
    if balance is not None and balance < 0:
        name = Wallet.objects.filter(pk=wallet_id).values_list("name", flat=True).first()
        messages.warning(request, _("%(wallet)s now shows %(balance)s — less than nothing. Check the wallet picked, or add the money that came into it.") % {
            "wallet": name, "balance": money(balance)})


def holding(user):
    """The wallets that count as your money, each with its .balance: those in use, and any you've stopped
    using that still hold something (stopping one doesn't spend what's in it)."""
    from apps.core.once import once

    return list(once(("holding", user.pk), lambda: _holding(user)))


def _holding(user):
    totals = balances(user)
    wallets = _own(user)
    for w in wallets:
        w.balance = totals.get(w.pk, w.opening_balance)
    return [w for w in wallets if w.is_active or w.balance]


def history(wallet):
    """(moves newest first with a running balance, balance now)."""
    rows = movements(wallet.user, wallet)
    running = wallet.opening_balance
    for m in rows:
        running += m.amount
        m.balance = running
    return list(reversed(rows)), running
