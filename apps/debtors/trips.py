"""One trip, many bills (/debtors/trips/): several people pay for different things, and at the end the fewest payments settle everything.

A trip has its people (you are one of them), and bills: who paid, and each one's part (equal, by heads, or their own). From those:
  * `Board.rows`: what each paid and what their part comes to; the difference is what they get back or still have to give;
  * `settle`: who gives how much to whom, in as few payments as there can be.

Until you finish it nothing of it is in your books, because half of it isn't yours. Finishing (`write`) makes ordinary records:
  * you paid more than your part: your part is a spend and the rest is lent to those who have to give it to you, all from one wallet;
  * you paid less: what you paid is a spend from the wallet, the rest of your part a spend without one, borrowed from those you have to give.
So the wallet goes down by exactly what you paid, and your spending up by exactly your part. Opening the trip again takes them back.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from urllib.parse import quote

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core import mywords, nudges, pay_to
from apps.core.people_rows import posted
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.templatetags.ui import money
from apps.creditors.models import Creditor, Transaction as CreditorTx
from apps.expense.models import Expense
from apps.trash.undo import delete_with_undo
from apps.wallets.forms import WalletFieldMixin
from apps.wallets.services import warn_if_short

from .models import Debtor, Transaction, Trip, TripBill, TripPerson, TripRecord, TripShare
from .split import ZERO, _find, _known, _part, _someone

MOST = 60                       # people on one trip
EXACT = 14                      # up to so many with something to give or get, the fewest payments are found for sure


# ── The sums ────────────────────────────────────────────────────────────────

def even_parts(amount, heads, first=0):
    """`amount` split by heads, whole taka when it's whole; what's over goes one by one, `first` (who paid) before the others. They always add up."""
    paisa, all_heads = int((amount * 100).to_integral_value()), sum(heads)
    unit = 1 if paisa % 100 else 100
    parts = [paisa * h // all_heads // unit * unit for h in heads]
    over, order = paisa - sum(parts), [first, *(i for i in range(len(heads)) if i != first)]
    at = 0
    while over > 0:
        parts[order[at % len(order)]] += min(unit, over)
        over, at = over - unit, at + 1
    return [Decimal(p) / 100 for p in parts]


def _groups(nets):
    """Indexes of `nets` (none of them 0, adding up to 0) in as many groups as possible that each add up to 0: a group of k needs k − 1
    payments, so the most groups means the fewest payments."""
    n = len(nets)
    total, best, came = [0] * (1 << n), [0] * (1 << n), [0] * (1 << n)
    for mask in range(1, 1 << n):
        low = (mask & -mask).bit_length() - 1
        total[mask] = total[mask & (mask - 1)] + nets[low]
        most, by = -1, 0
        for i in range(n):
            if mask >> i & 1 and best[mask ^ (1 << i)] > most:
                most, by = best[mask ^ (1 << i)], i
        best[mask], came[mask] = most + (total[mask] == 0), by
    groups, mask = [[]], (1 << n) - 1
    while mask:
        if total[mask] == 0 and groups[-1]:
            groups.append([])
        groups[-1].append(came[mask])
        mask ^= 1 << came[mask]
    return groups


def settle(nets):
    """{who: what they get back (+) or have to give (−)} → [(who gives, who gets, how much)], the fewest there can be."""
    left = {k: int((v * 100).to_integral_value()) for k, v in nets.items() if v}
    out = []

    def pay(giver, getter, paisa):
        out.append((giver, getter, Decimal(paisa) / 100))
        left[giver] += paisa
        left[getter] -= paisa

    for a in list(left):                               # two that match exactly settle it between them (never more payments than any other way)
        b = next((k for k in left if left[a] < 0 and left[k] == -left[a]), None)
        if b is not None:
            pay(a, b, left[b])
    keys = [k for k, v in left.items() if v]
    groups = [[keys[i] for i in g] for g in _groups([left[k] for k in keys])] if 0 < len(keys) <= EXACT else [keys]
    for group in groups:
        while True:
            giver = min(group, key=lambda k: left[k], default=None)
            getter = max(group, key=lambda k: left[k], default=None)
            if giver is None or left[giver] >= 0 or left[getter] <= 0:
                break
            pay(giver, getter, min(-left[giver], left[getter]))
    return out


@dataclass
class Row:
    p: TripPerson
    paid: Decimal = ZERO
    part: Decimal = ZERO

    @property
    def net(self):
        return self.paid - self.part

    @property
    def off(self):
        return abs(self.net)


@dataclass
class Pay:
    giver: TripPerson
    getter: TripPerson
    amount: Decimal
    message: object = None


@dataclass
class Board:
    trip: Trip
    people: list = field(default_factory=list)
    bills: list = field(default_factory=list)

    @cached_property
    def rows(self):
        rows = {p.pk: Row(p) for p in self.people}
        for b in self.bills:
            rows[b.payer_id].paid += b.amount
            for s in b.shares.all():
                rows[s.person_id].part += s.amount
        return list(rows.values())

    @cached_property
    def total(self):
        return sum((b.amount for b in self.bills), ZERO)

    @cached_property
    def me(self):
        return next(r for r in self.rows if r.p.me)

    @cached_property
    def pays(self):
        people = {p.pk: p for p in self.people}
        return [Pay(people[a], people[b], amount) for a, b, amount in settle({r.p.pk: r.net for r in self.rows})]

    @property
    def exact(self):
        return sum(1 for r in self.rows if r.net) <= EXACT

    @property
    def mine(self):
        """The payments you're part of."""
        return [x for x in self.pays if x.giver.me or x.getter.me]


def board(trip):
    bills = list(trip.bills.select_related("payer").prefetch_related("shares__person"))
    return Board(trip, list(trip.people.all()), bills)


# ── What to send ────────────────────────────────────────────────────────────

def message(person, trip, pays, total, lang=""):
    """To one who has something to give: to whom, and how much. `pays`: [(name or "", amount)], "" being you."""
    with translation.override(lang or translation.get_language()):
        amount = sum((a for _name, a in pays), ZERO)
        to = _("me") if len(pays) == 1 and not pays[0][0] else pays[0][0] if len(pays) == 1 else ", ".join(f"{n or _('me')} ({money(a)})" for n, a in pays)
        values = {"name": person.name, "title": trip.title, "amount": money(amount), "to": to, "total": money(total)}
        text = mywords.text_for(person, "trip", **values) or (
            _("Hello %(name)s, the sums of “%(title)s” are done (%(total)s in all). You have %(amount)s left to give, to %(to)s. Please send it when you can. Thank you!") if len(pays) > 1 or pays[0][0] else
            _("Hello %(name)s, the sums of “%(title)s” are done (%(total)s in all). You have %(amount)s left to give me. Please send it when you can. Thank you!")) % values
        return nudges.Message(pay_to.asked(person, text) if all(not n for n, _a in pays) else text, person.phone)       # your numbers only when it all comes to you


def _messages(b, lang):
    """One message for each giver, put on the first of their payments."""
    for pay in b.pays:
        theirs = [x for x in b.pays if x.giver.pk == pay.giver.pk]
        if not pay.giver.me and theirs[0] is pay:
            pay.message = message(pay.giver, b.trip, [("" if x.getter.me else x.getter.name, x.amount) for x in theirs], b.total, lang)


def group_text(b, user, lang=""):
    """Everything for the trip's own group: what each paid, their part, and who gives whom."""
    me = user.get_full_name() or user.username

    def name(p):
        return me if p.me else p.name

    with translation.override(lang or translation.get_language()):
        lines = [_("“%(title)s”: %(total)s in all") % {"title": b.trip.title, "total": money(b.total)}, ""]
        lines += [_("%(name)s: paid %(paid)s, part %(part)s") % {"name": name(r.p), "paid": money(r.paid), "part": money(r.part)} for r in b.rows]
        if b.pays:
            lines += ["", _("To settle it all:")]
            lines += [_("%(a)s gives %(b)s %(amount)s") % {"a": name(x.giver), "b": name(x.getter), "amount": money(x.amount)} for x in b.pays]
        else:
            lines += ["", _("Nobody owes anybody anything.")]
        return "\n".join(lines)


# ── The forms ───────────────────────────────────────────────────────────────

class TripForm(forms.ModelForm):
    class Meta:
        model = Trip
        fields = ["title", "date", "note"]
        widgets = {"title": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Cox's Bazar, flat share in March")}),
                   "date": forms.DateInput(attrs={"class": "form-input datepicker"}),
                   "note": forms.Textarea(attrs={"class": "form-input", "rows": 2})}


class BillForm(forms.ModelForm):
    """Without the parts: those come as `in` (who shares it) and `part-<person>` (when each has their own)."""

    class Meta:
        model = TripBill
        fields = ["title", "amount", "payer", "date", "receipt"]
        widgets = {"title": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Hotel, bus, lunch")}),
                   "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00", "x-model": "total", "inputmode": "decimal"}),
                   "payer": forms.Select(attrs={"class": "form-input", "x-model": "payer"}),
                   "date": forms.DateInput(attrs={"class": "form-input datepicker"}), "receipt": ReceiptInput()}

    def __init__(self, *args, people, **kwargs):
        super().__init__(*args, **kwargs)
        self.people = people
        self.fields["payer"].queryset = TripPerson.objects.filter(pk__in=[p.pk for p in people])
        self.fields["payer"].choices = [(p.pk, _("You") if p.me else p.name) for p in people]
        attach_viewer(self, "trip")


class FinishForm(WalletFieldMixin, forms.Form):
    """Where your money came from, and what it was."""
    date = forms.DateField(label=_l("Date"), widget=forms.DateInput(attrs={"class": "form-input datepicker"}))
    wallet = forms.ModelChoiceField(label=_l("Wallet"), queryset=None, required=False)
    category = forms.ModelChoiceField(label=_l("Category of your part"), queryset=None, required=False, widget=forms.Select(attrs={"class": "form-input"}))

    def __init__(self, *args, board, **kwargs):
        from apps.core.status import active_or_current
        from apps.expense.forms import show_category_icons
        from apps.expense.models import ExpenseCategory
        from apps.wallets.models import Wallet

        self.instance, self.user = SimpleNamespace(pk=None, wallet_id=None), board.trip.user        # (WalletFieldMixin: a new record)
        self.base_fields["wallet"].queryset = Wallet.objects.none()
        last = max((b.date for b in board.bills), default=board.trip.date)
        super().__init__(*args, initial={"date": min(last, timezone.localdate())}, **kwargs)
        f = self.fields
        f["category"].queryset = active_or_current(ExpenseCategory.objects.filter(user=self.user), None)
        show_category_icons(f["category"])
        f["category"].empty_label, f["category"].quick_add, f["category"].hide_optional = _("General (no category)"), "expense_category", True
        if "wallet" in f:
            f["wallet"].hide_optional = True
            if board.me.paid:
                f["wallet"].help_text = _("The %(a)s you paid on the trip comes out of it.") % {"a": money(board.me.paid)}
            else:
                del f["wallet"]


# ── The pages ───────────────────────────────────────────────────────────────

def _mine(request, pk):
    return get_object_or_404(Trip, pk=pk, user=request.user)


def _shut(request, trip):
    """A finished trip doesn't change under the records it wrote."""
    if trip.done_on:
        messages.info(request, _("This trip is finished. Open it again first to change it."))
        return redirect("trip_detail", pk=trip.pk)
    return None


@login_required
def list_view(request):
    boards = [board(t) for t in Trip.objects.filter(user=request.user)[:100]]
    return render(request, "debtors/trip_list.html", {"open": [b for b in boards if not b.trip.done_on], "done": [b for b in boards if b.trip.done_on], "any": bool(boards)})


def _trip_form(request, trip):
    new, user = not trip.pk, request.user
    have = [] if new else list(trip.people.filter(me=False))
    me = None if new else trip.people.filter(me=True).first()
    form = TripForm(request.POST or None, instance=trip, initial={"date": timezone.localdate()} if new else None)
    wrong, heads = "", request.POST.get("my_heads", "")
    my_heads = min(max(int(heads), 1), 20) if heads.isdecimal() and len(heads) < 4 else me.heads if me else 1
    if request.method == "POST":
        people, wrong = posted(request, MOST)
        keep = {p["id"] for p in people}
        used = [p.name for p in have if str(p.pk) not in keep and (p.paid_bills.exists() or p.shares.exists())]
        if used and not wrong:
            wrong = _("%(names)s is on a bill of this trip. Take them off the bill first.") % {"names": ", ".join(used)}
        if form.is_valid() and not wrong:
            with transaction.atomic():
                trip = form.save(commit=False)
                trip.user = user
                trip.save()
                if me is None:
                    trip.people.create(name=(user.get_full_name() or user.username)[:200], me=True, heads=my_heads)
                elif me.heads != my_heads:
                    me.heads = my_heads
                    me.save(update_fields=["heads"])
                old = {str(p.pk): p for p in have}
                for p in people:
                    row = old.pop(p["id"], None) or TripPerson(trip=trip)
                    row.name, row.heads, row.phone = p["name"], p["unit"], p["phone"] or _phone(user, p["name"])
                    row.save()
                for row in old.values():
                    row.delete()
                _even_again(trip)
            messages.success(request, _("Ready. Write each bill when somebody pays it.") if new else _("Saved."))
            return redirect("trip_detail", pk=trip.pk)
    elif new and (raw := request.GET.get("like", "")).isdecimal() and len(raw) < 12:
        people = [{"id": "", "name": p.name, "phone": p.phone, "unit": p.heads} for p in TripPerson.objects.filter(trip=raw, trip__user=user, me=False)]
    else:
        people = [{"id": str(p.pk), "name": p.name, "phone": p.phone, "unit": p.heads} for p in have]
    phones = dict(Debtor.objects.filter(user=user).values_list("name", "phone"))
    return render(request, "debtors/trip_form.html", {
        "form": form, "wrong": wrong, "trip": None if new else trip, "my_heads": my_heads, "title": _("A new trip") if new else _("Change the trip"),
        "back": reverse("trip_list") if new else reverse("trip_detail", args=[trip.pk]),
        "state": {"people": people, "known": [{"name": d["name"], "phone": phones.get(d["name"]) or ""} for d in _known(user)[:60]]}})


def _phone(user, name):
    """The phone of somebody you have already."""
    for model in (Debtor, Creditor):
        if (p := _find(model, user, name)) and p.phone:
            return p.phone[:20]
    return ""


def _even_again(trip):
    """Somebody counts for more or fewer now: the bills that are split equally are split again."""
    for b in trip.bills.filter(even=True).prefetch_related("shares__person"):
        shares = list(b.shares.all())
        people = [s.person for s in shares]
        for s, part in zip(shares, _even(b, people)):
            if s.amount != part:
                s.amount = part
                s.save(update_fields=["amount"])


def _even(bill, people):
    return even_parts(bill.amount, [p.heads for p in people], next((i for i, p in enumerate(people) if p.pk == bill.payer_id), 0))


@login_required
def create_view(request):
    return _trip_form(request, Trip())


@login_required
def edit_view(request, pk):
    trip = _mine(request, pk)
    return _shut(request, trip) or _trip_form(request, trip)


@login_required
def detail_view(request, pk):
    trip = _mine(request, pk)
    b = board(trip)
    lang = nudges.language(request)
    _messages(b, lang)
    for x in b.bills:
        x.names = ", ".join(_("me") if s.person.me else s.person.name for s in x.shares.all())
    records = _records(trip) if trip.done_on else None
    most = max((max(r.paid, r.part) for r in b.rows), default=ZERO) or 1
    for r in b.rows:
        r.paid_pct, r.part_pct = int(r.paid * 100 / most), int(r.part * 100 / most)
    return render(request, "debtors/trip_detail.html", {"trip": trip, "b": b, "lang": lang, "languages": nudges.LANGUAGES, "records": records,
                                                        "group": "https://wa.me/?text=" + quote(group_text(b, request.user, lang)) if b.bills else ""})


def _records(trip):
    """What finishing wrote, and how each stands now."""
    spent, lent, borrowed = [], [], []
    for r in trip.records.select_related("expense", "lent__debtor", "borrowed__creditor"):
        if r.expense_id:
            spent.append(r.expense)
        elif r.lent_id:
            r.lent.left = min(r.lent.amount, max(r.lent.debtor.remaining, ZERO))
            lent.append(r.lent)
        elif r.borrowed_id:
            r.borrowed.left = min(r.borrowed.amount, max(r.borrowed.creditor.remaining, ZERO))
            borrowed.append(r.borrowed)
    return {"spent": spent, "lent": lent, "borrowed": borrowed, "any": bool(spent or lent or borrowed)}


def _bill_form(request, trip, bill):
    people = list(trip.people.all())
    new = not bill.pk
    start = None
    if new:
        last = trip.bills.first()
        today = timezone.localdate()
        start = {"payer": next(p.pk for p in people if p.me), "date": today if today <= trip.date + timedelta(days=60) else last.date if last else trip.date}
    form = BillForm(request.POST or None, request.FILES or None, people=people, instance=bill, initial=start)
    had = {s.person_id: s.amount for s in bill.shares.all()} if not new else {}
    if request.method == "POST":
        picked = [p for p in people if str(p.pk) in request.POST.getlist("in")]
        even = request.POST.get("how") != "own"
        typed = {p.pk: request.POST.get(f"part-{p.pk}", "") for p in people}
        if form.is_valid():
            parts = _parts(form, picked, even, typed)
            if parts is not None:
                with transaction.atomic():
                    b = form.save(commit=False)
                    b.trip, b.even = trip, even
                    b.save()
                    b.shares.all().delete()
                    TripShare.objects.bulk_create([TripShare(bill=b, person=p, amount=a) for p, a in parts if a > 0])
                if "again" in request.POST:
                    messages.success(request, _("%(what)s is written down. The next one?") % {"what": b.title})
                    return redirect("trip_bill_new", pk=trip.pk)
                messages.success(request, _("%(what)s is written down.") % {"what": b.title} if new else _("Saved."))
                return redirect("trip_detail", pk=trip.pk)
        state = {"in": [p.pk for p in picked], "even": even, "parts": typed}
    else:
        state = {"in": list(had) or [p.pk for p in people], "even": bill.even, "parts": {pk: f"{a:.2f}" for pk, a in had.items()}}
    state.update(total=str(form["amount"].value() or ""), payer=str(form["payer"].value() or ""),
                 people=[{"id": p.pk, "name": _("You") if p.me else p.name, "heads": p.heads} for p in people])
    return render(request, "debtors/trip_bill.html", {"form": form, "trip": trip, "bill": None if new else bill, "state": state, "title": _("A bill of the trip") if new else _("Change the bill"),
                                                      "back": reverse("trip_detail", args=[trip.pk])})


def _parts(form, picked, even, typed):
    """[(person, their part)], or None with the error on the form."""
    amount = form.cleaned_data["amount"]
    if not picked:
        form.add_error(None, _("Tick at least one who shares it."))
        return None
    if even:
        probe = TripBill(amount=amount, payer=form.cleaned_data["payer"])
        return list(zip(picked, _even(probe, picked)))
    parts = [(p, _part(typed[p.pk]) or ZERO) for p in picked]
    off = amount - sum((a for _p, a in parts), ZERO)
    if off:
        form.add_error(None, _("%(a)s of the bill isn't anyone's yet.") % {"a": money(off)} if off > 0 else _("The parts together are %(a)s more than the bill.") % {"a": money(-off)})
        return None
    return parts


@login_required
def bill_create_view(request, pk):
    trip = _mine(request, pk)
    return _shut(request, trip) or _bill_form(request, trip, TripBill())


@login_required
def bill_edit_view(request, pk):
    bill = get_object_or_404(TripBill.objects.select_related("trip"), pk=pk, trip__user=request.user)
    return _shut(request, bill.trip) or _bill_form(request, bill.trip, bill)


@login_required
@require_POST
def bill_delete_view(request, pk):
    bill = get_object_or_404(TripBill.objects.select_related("trip"), pk=pk, trip__user=request.user)
    shut = _shut(request, bill.trip)
    if shut:
        return shut
    back = reverse("trip_detail", args=[bill.trip_id])
    delete_with_undo(request, bill, _("%(name)s deleted.") % {"name": bill.title}, label=f"{bill.trip.title} · {bill.title} · {money(bill.amount)}", back_url=back)
    return redirect(back)


# ── Finishing it ────────────────────────────────────────────────────────────

def write(b, day, wallet, category):
    """Your side of it, as ordinary records."""
    trip, me = b.trip, b.me
    user, note = trip.user, trip.title

    def spend(amount, wallet):
        if amount > 0:
            e = Expense.objects.create(user=user, amount=amount, date=day, wallet=wallet, category=category, note=note)
            TripRecord.objects.create(trip=trip, expense=e)

    if me.net >= 0:
        spend(me.part, wallet)
    else:
        spend(me.paid, wallet)
        spend(-me.net, None)
    for pay in b.mine:
        if pay.getter.me:
            t = Transaction.objects.create(debtor=_person(Debtor, user, pay.giver), transaction_type=Transaction.LEND, amount=pay.amount, date=day, note=note, wallet=wallet)
            TripRecord.objects.create(trip=trip, lent=t)
        else:
            t = CreditorTx.objects.create(creditor=_person(Creditor, user, pay.getter), transaction_type=CreditorTx.BORROW, amount=pay.amount, date=day, note=note)
            TripRecord.objects.create(trip=trip, borrowed=t)


def _person(model, user, p):
    """The debtor or creditor of that name; the phone you wrote comes along when they have none."""
    person = _someone(model, user, p.name)
    if p.phone and not person.phone:
        person.phone = p.phone
        person.save(update_fields=["phone", "updated_at"])
    return person


@login_required
def finish_view(request, pk):
    trip = _mine(request, pk)
    b = board(trip)
    shut = _shut(request, trip)
    if shut:
        return shut
    if not b.bills:
        messages.info(request, _("There are no bills yet."))
        return redirect("trip_detail", pk=pk)
    form = FinishForm(request.POST or None, board=b)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            if not Trip.objects.filter(pk=pk, done_on=None).update(done_on=timezone.localdate()):       # pressed twice: written once
                return redirect("trip_detail", pk=pk)
            write(b, data["date"], data.get("wallet"), data.get("category"))
        messages.success(request, _("Finished. Your part is among your expenses, and what's between you and the others is on their pages."))
        if data.get("wallet"):
            warn_if_short(request, data["wallet"].pk)
        return redirect("trip_detail", pk=pk)
    return render(request, "debtors/trip_finish.html", {"trip": trip, "b": b, "form": form, "back": reverse("trip_detail", args=[pk])})


@login_required
@require_POST
def reopen_view(request, pk):
    """The records are taken back; finishing it writes them again, as the bills are then."""
    trip = _mine(request, pk)
    with transaction.atomic():
        if Trip.objects.filter(pk=pk).exclude(done_on=None).update(done_on=None):
            for r in trip.records.select_related("expense", "lent", "borrowed"):
                made = r.expense or r.lent or r.borrowed
                r.delete()
                if made:
                    made.delete()
            messages.success(request, _("It's open again, and its records are taken back. Finish it when the bills are right."))
    return redirect("trip_detail", pk=pk)


@login_required
@require_POST
def delete_view(request, pk):
    trip = _mine(request, pk)
    also = [x for r in trip.records.select_related("expense", "lent", "borrowed") for x in (r.expense, r.lent, r.borrowed) if x]
    delete_with_undo(request, trip, _("%(name)s is deleted, with its records on everyone's page.") % {"name": trip.title} if also else _("%(name)s deleted.") % {"name": trip.title},
                     label=trip.title, back_url=reverse("trip_list"), also=also)
    return redirect("trip_list")
