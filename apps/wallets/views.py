from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core import matched
from apps.core.exports import respond, wanted
from apps.core.ledger_views import safe_next
from apps.core.templatetags.ui import money, signed_money
from apps.trash.undo import delete_with_undo

from . import match, report, services
from .check import last_checked
from .forms import CorrectBalanceForm, TransferForm, WalletForm
from .models import Adjustment, Transfer, Wallet, WalletKind

ZERO = Decimal(0)


def _wallet(request, pk):
    return get_object_or_404(Wallet, pk=pk, user=request.user)


@login_required
def wallet_list_view(request):
    wallets = list(Wallet.objects.filter(user=request.user))
    balances = services.balances(request.user)
    for w in wallets:
        w.balance = balances.get(w.pk, w.opening_balance)
    active = [w for w in wallets if w.is_active]
    return render(request, "wallets/list.html", {
        "wallets": active, "stopped": [w for w in wallets if not w.is_active],
        "total": sum((w.balance for w in wallets if w.is_active or w.balance), ZERO),
        "checked": last_checked(request.user),
        "by_kind": [(label, sum((w.balance for w in active if w.kind == kind), ZERO))
                    for kind, label in WalletKind.choices if any(w.kind == kind for w in active)],
        "transfers": Transfer.objects.filter(user=request.user).select_related("from_wallet", "to_wallet")[:8],
    })


@transaction.atomic
def _save_wallet(form, user):
    w = form.save(commit=False)
    w.user = user
    w.save()
    if w.is_default:
        Wallet.objects.filter(user=user, is_default=True).exclude(pk=w.pk).update(is_default=False)
    return w


@login_required
def wallet_form_view(request, pk=None):
    obj = _wallet(request, pk) if pk else None
    first = not Wallet.objects.filter(user=request.user).exists()
    form = WalletForm(request.POST or None, instance=obj, user=request.user, initial={"is_default": True} if first else None)
    if request.method == "POST" and form.is_valid():
        w = _save_wallet(form, request.user)
        messages.success(request, _("Saved: %(name)s.") % {"name": w.name})
        return redirect("wallet_detail", pk=w.pk)
    return render(request, "wallets/form.html", {
        "form": form, "title": _("Edit wallet") if obj else _("Add a wallet"),
        "subtitle": None if obj else _("Cash in hand, a bank account or bKash — wherever you keep money."),
        "back": reverse("wallet_detail", args=[obj.pk]) if obj else reverse("wallet_list"),
    })


@login_required
def wallet_detail_view(request, pk):
    w = _wallet(request, pk)
    rows, balance = services.history(w)
    every = report.periods(timezone.localdate())
    period = next((p for p in every if p.key == request.GET.get("when", "")), every[0])
    fmt = wanted(request)
    if fmt:
        return respond(report.statement(request.user, w, rows, balance, period), fmt, request)
    seen = report.shown(rows, balance, period)
    return render(request, "wallets/detail.html", {
        "w": w, "rows": seen.rows[:300], "more": len(seen.rows) > 300, "balance": balance, "periods": every, "period": period, "seen": seen, "any": bool(rows), "dl_pairs": [("when", period.key)] if period.key else [],
        "past": matched.past(w), "money_in": sum((m.amount for m in rows if m.amount > 0), ZERO),
        "money_out": -sum((m.amount for m in rows if m.amount < 0), ZERO),
        "correct_form": CorrectBalanceForm(initial={"actual": format(balance, "f")}),
    })


@login_required
@require_POST
def correct_balance_view(request, pk):
    w = _wallet(request, pk)
    form = CorrectBalanceForm(request.POST)
    if form.is_valid():
        Wallet.objects.filter(pk=w.pk).update(checked_on=timezone.localdate())       # writing first (SQLite)
        _rows, balance = services.history(w)
        diff = form.cleaned_data["actual"] - balance
        if diff:
            Adjustment.objects.create(wallet=w, amount=diff, note=form.cleaned_data["note"])
            messages.success(request, _("Balance corrected by %(amount)s. %(name)s now shows %(balance)s.") % {
                "amount": signed_money(diff), "name": w.name, "balance": money(form.cleaned_data["actual"])})
        else:
            messages.info(request, _("That's what the app shows already — nothing to correct."))
        match.keep(w, timezone.localdate(), diff)
    else:
        messages.error(request, _("Enter the amount the wallet really holds."))
    return redirect(safe_next(request, reverse("wallet_detail", args=[w.pk])))


@login_required
@require_POST
def adjustment_delete_view(request, pk):
    """A correction typed wrong: taken back (and into Recently deleted)."""
    a = get_object_or_404(Adjustment.objects.select_related("wallet"), pk=pk, wallet__user=request.user)
    delete_with_undo(request, a, _("Correction removed: %(name)s %(amount)s.") % {"name": a.wallet.name, "amount": signed_money(a.amount)},
                     back_url=reverse("wallet_detail", args=[a.wallet_id]))
    return redirect("wallet_detail", pk=a.wallet_id)


@login_required
@require_POST
def wallet_toggle_view(request, pk):
    w = _wallet(request, pk)
    w.is_active = not w.is_active
    if not w.is_active:
        w.is_default = False
    w.save(update_fields=["is_active", "is_default"])
    messages.success(request, (_("%(name)s is in use again.") if w.is_active else _("%(name)s is no longer offered for new entries.")) % {"name": w.name})
    held = services.balances(request.user).get(w.pk)
    if held and not w.is_active:
        messages.warning(request, _("It still holds %(amount)s, which keeps counting in your money until you move it out.") % {"amount": money(held)})
    return redirect("wallet_detail", pk=w.pk)


@login_required
@require_POST
def wallet_delete_view(request, pk):
    w = _wallet(request, pk)
    delete_with_undo(request, w, _("Wallet deleted: %(name)s. Its entries are kept, without a wallet.") % {"name": w.name},
                     label=w.name, back_url=reverse("wallet_detail", args=[w.pk]))
    return redirect("wallet_list")


def _transfer_guide(user):
    """Mobile banking → a bank account or debit card: the charges saved on the cards' charges page, for the fee box."""
    from apps.cards.charges import Book

    book, wallets = Book(user), list(Wallet.objects.filter(user=user))
    out = {str(w.pk): {way: book.js(w, way) for way in ("bank", "debit")} for w in wallets if w.kind == WalletKind.MOBILE}
    known = any(c["src"] for w in out.values() for c in w.values())
    return {"wallets": out, "banks": [str(w.pk) for w in wallets if w.kind == WalletKind.BANK]} if known else None


@login_required
def transfer_form_view(request, pk=None):
    obj = get_object_or_404(Transfer, pk=pk, user=request.user) if pk else None
    back = safe_next(request, reverse("wallet_list"))            # "Match the records" sends you here and wants you back
    initial = {}
    if not obj and request.GET.get("from", "").isdigit():
        initial["from_wallet"] = request.GET["from"]
    if not obj and request.GET.get("to", "").isdigit():          # "Move money to …" from a card's auto-debit reminder
        initial["to_wallet"] = request.GET["to"]
    if not obj and request.GET.get("amount"):
        try:
            initial["amount"] = Decimal(request.GET["amount"]).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            pass
    form = TransferForm(request.POST or None, instance=obj, user=request.user, initial=initial)
    if request.method == "POST" and form.is_valid():
        t = form.save(commit=False)
        t.user = request.user
        t.save()
        messages.success(request, _("Moved %(amount)s from %(a)s to %(b)s.") % {"amount": money(t.amount), "a": t.from_wallet, "b": t.to_wallet})
        services.warn_if_short(request, t.from_wallet_id)
        return redirect(back)
    return render(request, "wallets/form.html", {
        "form": form, "title": _("Edit transfer") if obj else _("Move money between wallets"),
        "subtitle": _("e.g. cash out from bKash, or put cash in the bank."), "back": back,
        "transfer": obj, "guide": _transfer_guide(request.user),
    })


@login_required
@require_POST
def transfer_delete_view(request, pk):
    t = get_object_or_404(Transfer, pk=pk, user=request.user)
    delete_with_undo(request, t, _("Transfer of %(amount)s deleted.") % {"amount": money(t.amount)},
                     label=f"{t.from_wallet} → {t.to_wallet} · {money(t.amount)}", back_url=reverse("wallet_list"))
    return redirect("wallet_list")
