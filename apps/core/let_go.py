"""Money that won't be paid: "let it go" (a debtor), "they let me off" (a creditor), a discount (a shop).

Kept as an entry of the paying-back kind with `let_go` on: every balance goes down as with a payment, but no money moved. So it has no wallet,
and what adds up money that was paid or came back leaves it out (reports, this month's paying back, how a debtor usually pays).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from .templatetags.ui import money

LABELS = {"creditor": _l("They let you off"), "debtor": _l("You let it go"), "shop": _l("Discount")}
SAID = {   # (still open, nothing left)
    "creditor": (_l("%(n)s let you off %(a)s. You still owe %(left)s."), _l("%(n)s let you off %(a)s. Nothing is left to pay back. A thank you would be nice!")),
    "debtor": (_l("You let %(a)s go for %(n)s. They still owe you %(left)s."), _l("You let %(a)s go for %(n)s. That's kind. Nothing is left between you.")),
    "shop": (_l("%(n)s gave a discount of %(a)s. You still owe %(left)s."), _l("%(n)s gave a discount of %(a)s. Nothing left to pay there.")),
}


def label(tx, kind):
    """What the entry is called everywhere (get_transaction_type_display of the three Transaction models)."""
    return str(LABELS[kind] if tx.let_go else dict(tx.TYPE_CHOICES).get(tx.transaction_type, tx.transaction_type))


def trim(form):
    """The entry form of one of these: it stays what it is, and has no wallet."""
    if form.instance.pk and form.instance.let_go:
        for name in ("transaction_type", "wallet"):
            form.fields.pop(name, None)



@login_required
@require_POST
def let_go_view(request, kind, pk):
    from .flow import _amount
    from .promises import KINDS

    if kind not in LABELS:
        raise Http404
    k = KINDS[kind]
    person = get_object_or_404(k.model, pk=pk, user=request.user)
    back = redirect(reverse(k.page, args=[pk]))
    left, amount = person.remaining, _amount(request.POST.get("amount"))
    if left <= 0:
        messages.info(request, _("There's nothing left between you."))
        return back
    if amount is None or amount > left:
        messages.error(request, _("Enter an amount up to %(left)s.") % {"left": money(left)})
        return back
    person.transactions.create(transaction_type=k.paid[2]["transaction_type"], let_go=True, amount=amount, date=timezone.localdate(),
                               note=" ".join(request.POST.get("note", "").split())[:300])
    left -= amount
    messages.success(request, SAID[kind][0 if left > 0 else 1] % {"n": person.name, "a": money(amount), "left": money(left)})
    return back
