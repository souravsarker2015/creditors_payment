"""Gift book (/contributors/gifts/): what you gave and what you got at weddings, birthdays, Eid… so you know what to give back.

  * People first: each person or family with what went each way; the ones who gave you more stand out.
  * Writing one down shows what that person gave you last time, beside the amount.
  * An occasion of your own (a wedding with 200 envelopes): "Save, and another" keeps everything but the name and the amount, and the
    occasion has its own page with the list and the total, as Excel or PDF too.

A gift is a note to remember by. Ticking "in my books too" also makes the ordinary record of the same money: one you gave is a spend, money you
got is from a contributor (who gives without a loan). The two are tied: changing the gift changes the record, deleting it takes the record along.
Only what has a price is in the sums; things without one are counted beside them.
"""
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.templatetags.ui import money
from apps.trash.undo import delete_with_undo
from apps.wallets.forms import WalletFieldMixin
from apps.wallets.services import warn_if_short

from .models import Contribution, Contributor, Gift, GiftPerson

ZERO = Decimal(0)


# ── The sums ────────────────────────────────────────────────────────────────

@dataclass
class Sums:
    gifts: list = field(default_factory=list)            # the newest first

    def _of(self, way):
        return [g for g in self.gifts if g.way == way]

    @cached_property
    def gave(self):
        return sum((g.amount or ZERO for g in self._of(Gift.GAVE)), ZERO)

    @cached_property
    def got(self):
        return sum((g.amount or ZERO for g in self._of(Gift.GOT)), ZERO)

    @cached_property
    def gave_things(self):
        return [g.thing for g in self._of(Gift.GAVE) if not g.amount]

    @cached_property
    def got_things(self):
        return [g.thing for g in self._of(Gift.GOT) if not g.amount]

    @property
    def net(self):
        """Above zero: they gave you more."""
        return self.got - self.gave

    @property
    def off(self):
        return abs(self.net)

    @property
    def last_got(self):
        return next(iter(self._of(Gift.GOT)), None)

    @property
    def last(self):
        return self.gifts[0] if self.gifts else None


@dataclass
class PersonRow(Sums):
    person: GiftPerson = None


def rows_of(user):
    """[PersonRow] of everyone in the book, the newest gift first."""
    found = {p.pk: PersonRow(person=p) for p in GiftPerson.objects.filter(user=user)}
    for g in Gift.objects.filter(person__user=user).select_related("person"):
        found[g.person_id].gifts.append(g)
    return sorted(found.values(), key=lambda r: (r.last is None, -(r.last.date.toordinal() if r.last else 0), r.person.name.lower()))


@dataclass
class Event(Sums):
    """One named occasion, e.g. "Our wedding"."""
    name: str = ""

    @property
    def date(self):
        return self.gifts[0].date

    @property
    def people_n(self):
        return len({g.person_id for g in self.gifts})


def events_of(gifts):
    """[Event] of the occasions that have a name, by name whatever the capitals."""
    out = {}
    for g in gifts:
        if g.event:
            out.setdefault(g.event.lower(), Event(name=g.event)).gifts.append(g)
    return sorted(out.values(), key=lambda e: e.date, reverse=True)


# ── The form ────────────────────────────────────────────────────────────────

class GiftForm(WalletFieldMixin, forms.ModelForm):
    who = forms.CharField(label=_l("Who?"), max_length=200, widget=forms.TextInput(attrs={"class": "form-input", "list": "gift-people", "autocomplete": "off", "x-model": "who",
                                                                                         "placeholder": _l("A name, or a family")}))
    books = forms.BooleanField(label=_l("Write it in my books too"), required=False, widget=forms.CheckboxInput(attrs={"x-model": "books"}))
    wallet = forms.ModelChoiceField(label=_l("Wallet"), queryset=None, required=False)
    category = forms.ModelChoiceField(label=_l("Category"), queryset=None, required=False, widget=forms.Select(attrs={"class": "form-input"}))

    class Meta:
        model = Gift
        fields = ["way", "occasion", "event", "date", "kind", "amount", "thing", "photo", "note"]
        widgets = {
            "occasion": forms.Select(attrs={"class": "form-input"}),
            "event": forms.TextInput(attrs={"class": "form-input", "list": "gift-events", "autocomplete": "off", "placeholder": _l("e.g. Our wedding, Karim's daughter")}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker"}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00", "x-model": "amount"}),
            "thing": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. A sari, a dinner set")}),
            "photo": ReceiptInput(),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
        }
        help_texts = {"event": _l("The same name on each gift puts them on one list, with a total.")}

    def __init__(self, *args, user, **kwargs):
        from apps.core.status import active_or_current
        from apps.expense.forms import show_category_icons
        from apps.expense.models import ExpenseCategory
        from apps.wallets.models import Wallet

        self.user, g = user, kwargs["instance"]
        made = g.expense or g.contribution if g.pk else None
        g.wallet_id = made.wallet_id if made else None
        self.base_fields["wallet"].queryset = Wallet.objects.none()
        initial = {**(kwargs.pop("initial", None) or {})}
        if g.pk:
            initial.update(who=g.person.name, books=bool(made), wallet=g.wallet_id, category=g.expense.category_id if g.expense_id else None)
        super().__init__(*args, initial=initial, **kwargs)
        f = self.fields
        f["way"].seg, f["kind"].seg = "way", "kind"
        f["amount"].hide_optional = True
        f["thing"].show_when, f["thing"].hide_optional = "kind === 'THING'", True
        f["category"].queryset = active_or_current(ExpenseCategory.objects.filter(user=user), g.expense.category_id if g.pk and g.expense_id else None)
        show_category_icons(f["category"])
        f["category"].empty_label, f["category"].hide_optional = _("General (no category)"), True
        f["books"].show_when = "way === 'GAVE' || kind === 'MONEY'"
        f["books"].help_text = _("What you gave becomes a spend; money you got goes to your contributors. Tick it only if it isn't written there already.")
        f["category"].show_when = "books && way === 'GAVE'"
        if "wallet" in f:
            f["wallet"].show_when, f["wallet"].hide_optional = "books && (way === 'GAVE' || kind === 'MONEY')", True
            f["wallet"].help_text = _("Where the money came from, or went to.")
        attach_viewer(self, "gift", _("See the photo"), "photo")

    FRONT = ("way", "who", "kind", "thing", "amount", "occasion", "event", "date", "books", "wallet", "category")

    @property
    def front(self):
        return [self[n] for n in self.FRONT if n in self.fields]

    @property
    def folds(self):
        fields = [self["photo"], self["note"]]
        yield _("Photo, a note"), fields, any(f.errors or f.value() for f in fields)

    def clean_who(self):
        return " ".join(self.cleaned_data["who"].split())

    def clean_event(self):
        return " ".join(self.cleaned_data["event"].split())

    def clean(self):
        data = super().clean()
        if data.get("kind") == Gift.MONEY:
            data["thing"] = ""
            if not data.get("amount") and "amount" not in self.errors:
                self.add_error("amount", _("How much was it?"))
        elif not data.get("thing") and "thing" not in self.errors:
            self.add_error("thing", _("What was it?"))
        if data.get("way") == Gift.GOT and data.get("kind") == Gift.THING:
            data["books"] = False                         # a thing you got is no money
        if data.get("books") and not data.get("amount") and "amount" not in self.errors:
            self.add_error("amount", _("A price is needed to write it in your books."))
        return data


def _person(user, name):
    """Somebody in the book (whatever the capitals), or new; the phone you have of them comes along."""
    found = GiftPerson.objects.filter(user=user, name__iexact=name).order_by("pk").first()
    if found:
        return found
    phone = Contributor.objects.filter(user=user, name__iexact=name).values_list("phone", flat=True).first()
    return GiftPerson.objects.create(user=user, name=name, phone=phone or "")


def _books(g, form):
    """The record of the same money: made, changed, or taken away."""
    from apps.expense.models import Expense

    data, user = form.cleaned_data, form.user
    want = bool(data.get("books"))
    note = _("Gift for %(what)s (%(name)s)") if g.way == Gift.GAVE else _("Gift at %(what)s (%(name)s)")
    note %= {"what": g.title, "name": g.person.name}
    e = g.expense if want and g.way == Gift.GAVE else None
    c = g.contribution if want and g.way == Gift.GOT else None
    gone = [x for x in (None if e else g.expense, None if c else g.contribution) if x]
    if want and g.way == Gift.GAVE:
        new = e is None
        e = e or Expense(user=user, note=note)
        e.amount, e.date, e.category = g.amount, g.date, data.get("category")
        if new or "wallet" in form.fields:
            e.wallet = data.get("wallet")
        e.save()
    elif want:
        new = c is None
        who = Contributor.objects.filter(user=user, name__iexact=g.person.name).order_by("-is_active", "pk").first() or Contributor.objects.create(user=user, name=g.person.name, phone=g.person.phone or None)
        c = c or Contribution(note=note)
        c.contributor, c.amount, c.date = who, g.amount, g.date
        if new or "wallet" in form.fields:
            c.wallet = data.get("wallet")
        c.save()
    g.expense, g.contribution = e, c
    g.save()
    for x in gone:
        x.delete()


# ── The pages ───────────────────────────────────────────────────────────────

SHOW = ("back", "gave")


@login_required
def book_view(request):
    rows = rows_of(request.user)
    every = sorted((g for r in rows for g in r.gifts), key=lambda g: (g.date, g.pk), reverse=True)
    from apps.core.exports import query_pairs, respond, wanted

    if fmt := wanted(request):
        return respond(_report(request, every, _("Gift book")), fmt, request)
    show = request.GET.get("show", "")
    counts = {"": len(rows), "back": sum(1 for r in rows if r.net > 0), "gave": sum(1 for r in rows if r.net < 0)}
    shown = [r for r in rows if not (show == "back" and r.net <= 0 or show == "gave" and r.net >= 0)]
    return render(request, "contributors/gift_book.html", {
        "rows": shown, "all": Sums(every), "events": events_of(every)[:30], "show": show if show in SHOW else "", "many": len(shown) > 8, "any": bool(rows), "dl_pairs": query_pairs(request),
        "tabs": [("", _("Everyone"), counts[""]), ("back", _("Gave you more"), counts["back"]), ("gave", _("You gave more"), counts["gave"])]})


@login_required
def person_view(request, pk):
    p = get_object_or_404(GiftPerson, pk=pk, user=request.user)
    row = PersonRow(gifts=list(p.gifts.select_related("person")), person=p)
    return render(request, "contributors/gift_person.html", {"p": p, "r": row})


@login_required
def event_view(request):
    """One named occasion: who gave what, and the total."""
    name = request.GET.get("name", "")[:120]
    gifts = list(Gift.objects.filter(person__user=request.user, event__iexact=name).select_related("person")) if name else []
    if not gifts:
        return redirect("gift_book")
    from apps.core.exports import query_pairs, respond, wanted

    e = Event(gifts=gifts, name=gifts[0].event)
    if fmt := wanted(request):
        return respond(_report(request, gifts, e.name), fmt, request)
    first = gifts[0]
    way = Counter(g.way for g in gifts).most_common(1)[0][0]
    return render(request, "contributors/gift_event.html", {"e": e, "many": len(gifts) > 8, "dl_pairs": query_pairs(request),
                                                            "more": urlencode({"way": way, "occasion": first.occasion, "event": e.name, "date": first.date.isoformat()})})


def _report(request, gifts, title):
    from apps.core.exports import Col, Report

    s = Sums(gifts)
    cols = [Col("#", "int", 0.45), Col(_("Date"), "date", 1.1), Col(_("Name"), "text", 2.2), Col(_("Occasion"), "text", 2), Col(_("What"), "text", 1.8), Col(_("I gave"), "money", 1.2), Col(_("I got"), "money", 1.2)]
    rows = [[i, g.date, g.person.name, g.title, g.thing or _("Money"), g.amount if g.way == Gift.GAVE else None, g.amount if g.way == Gift.GOT else None] for i, g in enumerate(gifts, 1)]
    return Report(title=title, filename="gifts", columns=cols, rows=rows, totals=[_("Total (%(n)s)") % {"n": len(rows)}, None, "", "", "", s.gave, s.got],
                  subtitle=_("What was given and what was got."), summary=[(_("I gave"), money(s.gave), None), (_("I got"), money(s.got), "good")],
                  prepared_for=request.user.get_full_name() or request.user.username, typed=[title, *(g.person.name for g in gifts), *(g.event for g in gifts), *(g.thing for g in gifts)])


def _known(rows):
    """What the form says about somebody while you type: {name in small letters: {…}}."""
    out = {}
    for r in rows:
        g = r.last_got
        out[r.person.name.lower()] = {
            "said": _("Last time they gave you %(what)s: %(title)s, %(date)s.") % {"what": g.what, "title": g.title, "date": date_format(g.date, "j M Y")} if g else "",
            "amount": f"{g.amount:.2f}".rstrip("0").rstrip(".") if g and g.amount else "",
            "sum": _("In all you gave %(a)s and got %(b)s.") % {"a": money(r.gave), "b": money(r.got)} if r.gifts else ""}
    return out


def _start(request):
    """From the address: what "Save, and another" keeps, or a person to begin with."""
    get, out = request.GET, {"date": timezone.localdate()}
    for name, allowed in (("way", dict(Gift.WAYS)), ("kind", dict(Gift.KINDS)), ("occasion", dict(Gift.OCCASIONS))):
        if get.get(name) in allowed:
            out[name] = get[name]
    out.update({k: get[k][:120] for k in ("event", "who") if get.get(k)})
    try:
        out["date"] = date.fromisoformat(get.get("date", ""))
    except ValueError:
        pass
    if "books" in get:
        out["books"] = get["books"] == "1"
        out.update({k: int(get[k]) for k in ("wallet", "category") if get.get(k, "").isdecimal() and len(get[k]) < 12})
    return out


def _form(request, g):
    user, new = request.user, not g.pk
    form = GiftForm(request.POST or None, request.FILES or None, user=user, instance=g, initial=_start(request) if new else None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            g = form.save(commit=False)
            g.person = _person(user, data["who"])
            g.save()
            _books(g, form)
        messages.success(request, (_("%(what)s for %(name)s is in the book.") if g.way == Gift.GAVE else _("%(what)s from %(name)s is in the book.")) % {"what": g.what, "name": g.person.name} if new else _("Saved."))
        if g.expense_id and g.expense.wallet_id:
            warn_if_short(request, g.expense.wallet_id)
        if "again" in request.POST:
            keep = {"way": g.way, "occasion": g.occasion, "event": g.event, "date": g.date.isoformat(), "kind": g.kind, "books": "1" if data.get("books") else "0"}
            keep.update({k: data[k].pk for k in ("wallet", "category") if data.get(k)})
            return redirect(f"{reverse('gift_new')}?{urlencode(keep)}")
        return redirect("gift_person", pk=g.person_id)
    rows = rows_of(user)
    names = {r.person.name.lower(): r.person.name for r in rows}
    for name in Contributor.objects.filter(user=user, is_active=True).values_list("name", flat=True):
        names.setdefault(name.lower(), name)
    back = reverse("gift_person", args=[g.person_id]) if not new else f"{reverse('gift_event')}?{urlencode({'name': request.GET['event'][:120]})}" if request.GET.get("event") else reverse("gift_book")
    return render(request, "contributors/gift_form.html", {
        "form": form, "title": _("Write a gift down") if new else _("Change the gift"), "back": back, "g": None if new else g, "names": sorted(names.values()),
        "events": [e.name for e in events_of([x for r in rows for x in r.gifts])][:40], "known": _known(rows) if new else {},
        "state": {"way": form["way"].value() or Gift.GAVE, "kind": form["kind"].value() or Gift.MONEY, "who": form["who"].value() or "", "amount": str(form["amount"].value() or ""),
                  "books": bool(form["books"].value())}})


@login_required
def create_view(request):
    return _form(request, Gift())


@login_required
def edit_view(request, pk):
    return _form(request, get_object_or_404(Gift.objects.select_related("person", "expense", "contribution"), pk=pk, person__user=request.user))


@login_required
@require_POST
def delete_view(request, pk):
    g = get_object_or_404(Gift.objects.select_related("person", "expense", "contribution"), pk=pk, person__user=request.user)
    also = [x for x in (g.expense, g.contribution) if x]
    back = reverse("gift_person", args=[g.person_id])
    delete_with_undo(request, g, _("Deleted, and its record in your books too.") if also else _("The gift is deleted."), label=f"{g.person.name} · {g.what}", back_url=back, also=also)
    return redirect(back)


class PersonForm(forms.ModelForm):
    class Meta:
        model = GiftPerson
        fields = ["name", "phone", "note"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-input"}), "phone": forms.TextInput(attrs={"class": "form-input", "type": "tel", "inputmode": "tel"}),
                   "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": _l("e.g. uncle's side, lives in Cumilla")})}

    def clean_name(self):
        name = " ".join(self.cleaned_data["name"].split())
        if GiftPerson.objects.filter(user=self.instance.user_id, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("This name is in the book already."))
        return name


@login_required
def person_edit_view(request, pk):
    p = get_object_or_404(GiftPerson, pk=pk, user=request.user)
    form = PersonForm(request.POST or None, instance=p)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("gift_person", pk=pk)
    return render(request, "goals/plain_form.html", {"form": form, "title": _("Edit"), "back": reverse("gift_person", args=[pk])})


@login_required
@require_POST
def person_delete_view(request, pk):
    p = get_object_or_404(GiftPerson, pk=pk, user=request.user)
    also = [x for g in p.gifts.select_related("expense", "contribution") for x in (g.expense, g.contribution) if x]
    delete_with_undo(request, p, _("%(name)s deleted.") % {"name": p.name}, label=p.name, back_url=reverse("gift_book"), also=also)
    return redirect("gift_book")
