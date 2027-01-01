"""Split a bill (/debtors/split/): one restaurant or trip bill, shared between you and others.

  * You paid it: your own part becomes a spend, and each of the others' is lent to them, all from the same wallet. A name you don't have yet
    becomes a debtor; one you have (whatever the capitals) is the same person.
  * A friend paid it: your part becomes a spend without a wallet, and borrowed from them (a creditor), without a wallet too.

The records are ordinary ones, so every page counts them. SplitBill only ties them together: changing the bill changes them, deleting it
deletes them (and Undo brings all of it back). One you delete by itself stays deleted. Your part is always what the others' leaves.
"""
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import F, Max
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core import mywords, nudges, pay_to, theirs
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.templatetags.ui import money
from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.expense.models import Expense
from apps.trash.undo import delete_with_undo
from apps.wallets.forms import WalletFieldMixin
from apps.wallets.services import warn_if_short

from .models import Debtor, SplitBill, SplitShare, Transaction

ZERO, PAISA = Decimal(0), Decimal("0.01")
MOST = 40                       # people on one bill
CHIPS = 12                      # names offered to tap, the ones you had to do with last


# ── The form ────────────────────────────────────────────────────────────────

class SplitForm(WalletFieldMixin, forms.Form):
    """What isn't about the people. Theirs come as three lists of the same length: `who` (a debtor's id or ""), `name`, `part`."""
    instance = None

    title = forms.CharField(label=_l("What was it for?"), max_length=120, widget=forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Dinner at Star, Cox's Bazar trip")}))
    amount = forms.DecimalField(label=_l("The whole bill"), max_digits=12, decimal_places=2, min_value=PAISA, required=False,
                                widget=forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00", "x-model": "total", "inputmode": "decimal"}))
    date = forms.DateField(label=_l("Date"), widget=forms.DateInput(attrs={"class": "form-input datepicker"}))
    payer = forms.ChoiceField(label=_l("Who paid the bill?"), choices=[("me", _l("I did")), ("friend", _l("A friend did"))], initial="me")
    wallet = forms.ModelChoiceField(label=_l("Wallet"), queryset=None, required=False)
    category = forms.ModelChoiceField(label=_l("Category of your part"), queryset=None, required=False, widget=forms.Select(attrs={"class": "form-input"}))
    receipt = forms.FileField(label=_l("Photo of the bill"), required=False, widget=ReceiptInput(), validators=SplitBill._meta.get_field("receipt").validators)
    note = forms.CharField(label=_l("Note"), required=False, widget=forms.Textarea(attrs={"class": "form-input", "rows": 2}))

    def __init__(self, *args, user, bill, **kwargs):
        from apps.core.status import active_or_current
        from apps.expense.forms import show_category_icons
        from apps.expense.models import ExpenseCategory
        from apps.wallets.models import Wallet

        self.instance, self.user = bill, user
        self.base_fields["wallet"].queryset = Wallet.objects.none()
        e = bill.expense
        first = next((s.entry for s in bill.shares.all() if s.entry_id), None) if bill.pk else None
        bill.wallet_id = (e or first).wallet_id if e or first else None                     # (WalletFieldMixin keeps an old one in the list)
        start = {"date": timezone.localdate()}
        if bill.pk:
            start = {"title": bill.title, "amount": bill.total, "date": bill.date, "note": bill.note, "wallet": bill.wallet_id, "category": e.category_id if e else None,
                     "receipt": bill.receipt or None}
        super().__init__(*args, initial={**start, **(kwargs.pop("initial", None) or {})}, **kwargs)
        f = self.fields
        f["payer"].seg = "payer"
        f["amount"].hide_optional = True
        f["category"].queryset = active_or_current(ExpenseCategory.objects.filter(user=user), e.category_id if e else None)
        show_category_icons(f["category"])
        f["category"].empty_label, f["category"].quick_add, f["category"].hide_optional = _("General (no category)"), "expense_category", True
        f["category"].help_text = _("Your own part is written down as a spend.")
        if "wallet" in f:
            f["wallet"].show_when, f["wallet"].hide_optional = "payer === 'me'", True
            f["wallet"].help_text = _("The whole bill comes out of it: your part as a spend, the rest as lent.")
        if bill.pk:                                     # who paid stays: the records on both sides hang on it
            del f["payer"]
        attach_viewer(self, "bill")

    @property
    def by_friend(self):
        return bool(self.instance.payer) if self.instance.pk else self.cleaned_data.get("payer") == "friend"


def _people(request):
    """([{"id", "name", "part"}] as posted, an error or "")."""
    ids, names, parts = (request.POST.getlist(k) for k in ("who", "name", "part"))
    out, seen = [], set()
    for raw, name, part in zip(ids[:MOST], names, parts):
        name = " ".join(name.split())[:200]
        if not name:
            continue
        if name.lower() in seen:
            return out, _("%(n)s is on the list twice.") % {"n": name}
        seen.add(name.lower())
        try:
            amount = Decimal(part or "0").quantize(PAISA)
        except (ArithmeticError, ValueError):
            amount = ZERO
        out.append({"id": raw if raw.isdecimal() else "", "name": name, "part": amount if amount.is_finite() else ZERO})
    return out, ""


def _part(raw):
    try:
        value = Decimal(raw or "").quantize(PAISA)
    except (ArithmeticError, ValueError):
        return None
    return value if value.is_finite() and 0 < value < Decimal("1e10") else None


def _find(model, user, name, pk=""):
    """Someone you have already, by id, or by name."""
    mine = model.objects.filter(user=user)
    return (mine.filter(pk=pk).first() if pk else None) or mine.filter(name__iexact=name).order_by("-is_active", "pk").first()


def _someone(model, user, name, pk=""):
    person = _find(model, user, name, pk) or model.objects.create(user=user, name=name)
    if not person.is_active:
        person.is_active = True
        person.save(update_fields=["is_active", "updated_at"])
    return person


# ── Writing it down ─────────────────────────────────────────────────────────

def _spend(bill, amount, wallet, category):
    """Your own part, as a spend; none when it's nothing. One you deleted yourself isn't made again."""
    e, new = bill.expense, not bill.had
    if amount <= 0:
        if e:
            bill.expense = None
            bill.save(update_fields=["expense"])
            e.delete()
        return
    if e is None and not new and bill.was_mine > 0:
        return
    e = e or Expense(user=bill.user)
    e.amount, e.date, e.wallet, e.category, e.note = amount, bill.date, wallet, category, bill.title
    e.save()
    bill.expense = e


def _write(bill, form, people, mine, friend):
    """All the records of a bill, new or changed."""
    data, user = form.cleaned_data, bill.user
    wallet = data.get("wallet") if not friend else None
    bill.had, bill.was_mine = bool(bill.pk), bill.mine
    bill.title, bill.date, bill.total, bill.note, bill.mine, bill.people = data["title"], data["date"], data["amount"], data["note"], mine, len(people) + (mine > 0)
    if data.get("receipt") is False:
        bill.receipt = ""
    elif data.get("receipt"):
        bill.receipt = data["receipt"]
    if friend:
        bill.payer, bill.people = friend, max(form.sharers, 1)
    bill.save()
    _spend(bill, mine, wallet, data.get("category"))
    if friend:
        t = bill.borrowed
        if t is not None or not bill.had:
            person = bill.paid_by or _someone(Creditor, user, friend)
            t = t or CreditorTx(creditor=person, transaction_type=CreditorTx.BORROW)
            t.amount, t.date, t.note = mine, bill.date, bill.title
            t.save()
            bill.paid_by, bill.borrowed = person, t
    bill.save()
    old = {s.name.lower(): s for s in bill.shares.select_related("entry", "debtor")}
    for p in people:
        s = old.pop(p["name"].lower(), None)
        if s is None:
            d = _someone(Debtor, user, p["name"], p["id"])
            entry = Transaction.objects.create(debtor=d, transaction_type=Transaction.LEND, amount=p["part"], date=bill.date, note=bill.title, wallet=wallet)
            SplitShare.objects.create(bill=bill, debtor=d, name=d.name, amount=p["part"], entry=entry)
            continue
        s.amount = p["part"]
        if s.entry_id:
            s.entry.amount, s.entry.date, s.entry.note, s.entry.wallet = p["part"], bill.date, bill.title, wallet
            s.entry.save()
        s.save()
    for s in old.values():                              # taken off the bill
        entry = s.entry
        s.delete()
        if entry:
            entry.delete()


def _check(form, people, request, bill):
    """(what your part is, who paid it: "" for you) or None, with the errors on the form."""
    total = form.cleaned_data["amount"]
    if form.by_friend and total is None and "amount" not in form.errors:     # you may only know your own part
        total = form.cleaned_data["amount"] = _part(request.POST.get("mine")) or None
    if total is None:
        if "amount" not in form.errors:
            form.add_error("amount", _("Your part is needed, or the whole bill.") if form.by_friend else _("How much was the whole bill?"))
        return None
    if form.by_friend:
        friend = bill.payer or " ".join(request.POST.get("friend", "").split())[:200]
        mine = _part(request.POST.get("mine"))
        form.sharers = int(request.POST["sharers"][:3]) if request.POST.get("sharers", "").isdecimal() else 1
        if not friend:
            form.add_error(None, _("Write the name of who paid."))
        if mine is None or mine > total:
            form.add_error(None, _("Your part must be between 1 paisa and the whole bill."))
        return None if form.errors else (mine, friend)
    if not people:
        form.add_error(None, _("Pick at least one person to share it with."))
    elif any(p["part"] <= 0 for p in people):
        form.add_error(None, _("Everyone on the list needs a part. Take off who doesn't pay."))
    mine = total - sum((p["part"] for p in people), ZERO)
    if mine < 0:
        form.add_error(None, _("The parts together are %(a)s more than the bill.") % {"a": money(-mine)})
    elif mine > 0 and request.POST.get("without_me") == "1" and not form.errors:
        form.add_error(None, _("%(a)s of the bill isn't anyone's yet.") % {"a": money(mine)})
    return None if form.errors else (mine, "")


# ── The pages ───────────────────────────────────────────────────────────────

def _known(user):
    """[{"id", "name"}] of your debtors, the ones you had to do with last first."""
    rows = Debtor.objects.filter(user=user, is_active=True).annotate(last=Max("transactions__date")).order_by(F("last").desc(nulls_last=True), "name")
    return [{"id": str(pk), "name": name} for pk, name in rows.values_list("pk", "name")]


def _form(request, bill):
    user = request.user
    form = SplitForm(request.POST or None, request.FILES or None, user=user, bill=bill, initial=_like(request) if not bill.pk else None)
    people, wrong = _people(request) if request.method == "POST" else (_start(request, bill), "")
    if request.method == "POST":
        if wrong:
            form.add_error(None, wrong)
        if form.is_valid() and (found := _check(form, people, request, bill)):
            mine, friend = found
            new = not bill.pk
            with transaction.atomic():
                bill.user = user
                _write(bill, form, [] if friend else people, mine, friend)
            messages.success(request, (_("Shared. Now tell them: a message is ready for each.") if not friend else _("Written down: you owe %(n)s %(a)s.") % {"n": friend, "a": money(mine)})
                             if new else _("Saved. The records on their pages changed with it."))
            if not friend and bill.wallet_id:
                warn_if_short(request, bill.wallet_id)
            return redirect("split_detail", pk=bill.pk)
    known = _known(user)
    even = not bill.pk if request.method == "GET" else request.POST.get("how") != "own"
    state = {"payer": ("friend" if bill.payer else "me") if bill.pk else form["payer"].value() or "me", "total": str(form["amount"].value() or ""),
             "people": [{"id": p["id"], "name": p["name"], "part": f"{p['part']:.2f}" if p["part"] else ""} for p in people], "known": known, "even": even,
             "withMe": request.POST.get("without_me") != "1" if request.method == "POST" else not bill.pk or bill.mine > 0,
             "friend": request.POST.get("friend", bill.payer), "sharers": request.POST.get("sharers", bill.people), "mine": request.POST.get("mine", f"{bill.mine:.2f}" if bill.payer else ""),
             "mineTouched": bool(bill.payer) or bool(request.POST.get("mine"))}
    return render(request, "debtors/split_form.html", {
        "form": form, "bill": bill if bill.pk else None, "state": state, "chips": CHIPS, "friends": Creditor.objects.filter(user=user, is_active=True).values_list("name", flat=True),
        "title": _("Change the bill") if bill.pk else _("Split a bill"), "back": reverse("split_detail", args=[bill.pk]) if bill.pk else reverse("split_list")})


def _start(request, bill):
    """Who is on the list to begin with: the bill's own people, those of `?like=` another bill, or `?with=` one debtor."""
    if bill.pk:
        return [{"id": str(s.debtor_id or ""), "name": s.name, "part": s.amount} for s in bill.shares.all()]
    if (raw := request.GET.get("like", "")).isdecimal():
        shares = SplitShare.objects.filter(bill=raw, bill__user=request.user).select_related("debtor")
        return [{"id": str(s.debtor_id or ""), "name": s.debtor.name if s.debtor_id else s.name, "part": ZERO} for s in shares]
    if (raw := request.GET.get("with", "")).isdecimal() and (d := Debtor.objects.filter(pk=raw, user=request.user).first()):
        return [{"id": str(d.pk), "name": d.name, "part": ZERO}]
    return []


def _like(request):
    raw = request.GET.get("like", "")
    b = SplitBill.objects.filter(pk=raw, user=request.user).select_related("expense").first() if raw.isdecimal() else None
    return {"category": b.expense.category_id} if b and b.expense_id else None


@login_required
def list_view(request):
    bills = list(SplitBill.objects.filter(user=request.user).prefetch_related("shares")[:200])
    for b in bills:
        b.names = ", ".join(s.name for s in b.shares.all())
        b.lent = sum((s.amount for s in b.shares.all()), ZERO)
    return render(request, "debtors/split_list.html", {"bills": bills})


@login_required
def create_view(request):
    return _form(request, SplitBill())


@login_required
def edit_view(request, pk):
    return _form(request, get_object_or_404(SplitBill.objects.select_related("expense", "borrowed", "paid_by"), pk=pk, user=request.user))


def message(person, bill, amount, lang):
    """What to send one of them."""
    with theirs.on(person, lang):
        values = {"name": nudges.name_for(person), "amount": money(amount), "total": money(bill.total), "title": bill.title, "date": date_format(bill.date, "j F")}
        own = mywords.text_for(person, "split", **values)
        return nudges.Message(pay_to.asked(person, own or _("Hello %(name)s, your part of “%(title)s” (%(date)s) is %(amount)s. The whole bill was %(total)s. Please send it when you can. Thank you!") % values), person.phone)


@login_required
def detail_view(request, pk):
    bill = get_object_or_404(SplitBill.objects.select_related("expense", "expense__wallet", "borrowed", "paid_by"), pk=pk, user=request.user)
    lang = nudges.language(request)
    rows = []
    for s in bill.shares.select_related("debtor", "entry"):
        s.now = s.entry.amount if s.entry_id else s.amount
        s.left = s.debtor.remaining if s.debtor_id else ZERO
        s.ask = min(s.now, s.left) if s.left > 0 and s.entry_id else ZERO
        if s.ask:
            s.message = message(s.debtor, bill, s.ask, theirs.of(s.debtor) or lang)
        rows.append(s)
    return render(request, "debtors/split_detail.html", {
        "bill": bill, "rows": rows, "lent": sum((s.now for s in rows if s.entry_id), ZERO), "ask": sum((s.ask for s in rows), ZERO), "paid_n": sum(1 for s in rows if s.entry_id and not s.ask),
        "today": timezone.localdate(), "owe": bill.paid_by.remaining if bill.paid_by_id else ZERO})


@login_required
@require_POST
def delete_view(request, pk):
    """The bill and every record it made; one Undo brings all of it back."""
    bill = get_object_or_404(SplitBill.objects.select_related("expense", "borrowed"), pk=pk, user=request.user)
    also = [x for x in (bill.expense, bill.borrowed, *(s.entry for s in bill.shares.select_related("entry"))) if x]
    delete_with_undo(request, bill, _("%(name)s is deleted, with its records on everyone's page.") % {"name": bill.title}, label=f"{bill.title} · {money(bill.total)}",
                     back_url=reverse("split_list"), also=also)
    return redirect("split_list")
