"""Receipts and warranties (/expense/warranties/): what you bought that can be repaired for free until a day, with a photo of its receipt.

Added by itself, or from a spend or a card purchase ("It has a warranty" in the ⋮ menu): the date, the price and the receipt photo come along
(a copy, so deleting the spend later doesn't take it away). Some days before the last one (ServerSettings.warranty_days), and again 3 days
before, the bell says so: a small fault is worth having seen while it costs nothing.
"""
import os
from dataclasses import dataclass
from datetime import timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.files.base import ContentFile
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, ngettext
from django.views.decorators.http import require_POST

from apps.core.ledger_views import safe_next
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.trash.undo import delete_with_undo

from .models import Expense, Warranty, _add_months

LAST_WORD = 3                 # days before the last one: said again
LENGTHS = [("3", gettext_lazy("3 months")), ("6", gettext_lazy("6 months")), ("12", gettext_lazy("1 year")), ("18", gettext_lazy("1½ years")),
           ("24", gettext_lazy("2 years")), ("36", gettext_lazy("3 years")), ("60", gettext_lazy("5 years")), ("120", gettext_lazy("10 years")),
           ("", gettext_lazy("I'll pick the last day"))]


class WarrantyForm(forms.ModelForm):
    length = forms.ChoiceField(label=gettext_lazy("How long is the warranty?"), choices=LENGTHS, required=False, widget=forms.Select(attrs={"class": "form-input", "x-model": "long"}))

    class Meta:
        model = Warranty
        fields = ["name", "bought_on", "length", "until", "receipt", "file", "shop_name", "phone", "price", "serial_no", "note"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": gettext_lazy("e.g. Fridge, phone, fan")}),
            "bought_on": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": gettext_lazy("Select Date")}),
            "until": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": gettext_lazy("Select Date")}),
            "receipt": ReceiptInput(), "file": ReceiptInput(),
            "shop_name": forms.TextInput(attrs={"class": "form-input"}),
            "phone": forms.TextInput(attrs={"class": "form-input", "type": "tel", "inputmode": "tel"}),
            "price": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "serial_no": forms.TextInput(attrs={"class": "form-input", "autocomplete": "off"}),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": gettext_lazy("e.g. compressor 10 years, parts 2 years")}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        f = self.fields
        f["length"].hide_optional = f["until"].hide_optional = f["price"].taka = True
        f["until"].required, f["until"].show_when = False, "long === ''"
        long = self["length"].value()
        long = ("" if self.instance.pk else "12") if long is None else str(long)
        self.initial.setdefault("length", long)
        self.alpine = "{ long: '%s' }" % (long if long in dict(LENGTHS) else "")
        attach_viewer(self, "warranty")
        attach_viewer(self, "warranty-card", _("See the warranty card"), "file")

    @property
    def first(self):
        return [self[n] for n in ("name", "bought_on", "length", "until", "receipt")]

    @property
    def more(self):
        return [self[n] for n in ("file", "shop_name", "phone", "price", "serial_no", "note")]

    @property
    def more_open(self):
        return any(self.errors.get(b.name) or b.value() for b in self.more)

    def clean(self):
        data = super().clean()
        bought, long = data.get("bought_on"), data.get("length")
        if bought and long:
            data["until"] = _add_months(bought, int(long)) - timedelta(days=1)
        elif not data.get("until") and "until" not in self.errors:
            self.add_error("until", _("Pick the last day of the warranty."))
        if bought and data.get("until") and data["until"] < bought:
            self.add_error("until", _("That's before you bought it."))
        return data


@dataclass
class Row:
    w: Warranty
    days: int                 # until its last day; below zero: over
    soon: bool
    pct: int                  # how much of it has gone

    @property
    def left(self):
        """"1 year 2 months left", the way people say it."""
        if self.days < 0:
            return _("ended")
        if self.days == 0:
            return _("today is the last day")
        if self.days < 60:
            return ngettext("%(n)s day left", "%(n)s days left", self.days) % {"n": self.days}
        months = (self.days + 1) * 12 // 365          # (its last day counts)
        years, rest = divmod(months, 12)
        said = [ngettext("%(n)s year", "%(n)s years", years) % {"n": years}] if years else []
        if rest:
            said.append(ngettext("%(n)s month", "%(n)s months", rest) % {"n": rest})
        return _("%(time)s left") % {"time": " ".join(said)}


def rows(user, today, soon_days):
    out = []
    for w in Warranty.objects.filter(user=user).select_related("expense", "entry"):
        days, whole = (w.until - today).days, max((w.until - w.bought_on).days, 1)
        out.append(Row(w, days, 0 <= days <= max(soon_days, LAST_WORD), min(max(int((today - w.bought_on).days * 100 / whole), 0), 100)))
    return out


@login_required
def list_view(request):
    from apps.accounts.models import ServerSettings

    today = timezone.localdate()
    found = rows(request.user, today, ServerSettings.current().warranty_days or 30)
    groups = [{"key": "soon", "name": _("Ends soon"), "rows": [r for r in found if r.soon]},
              {"key": "on", "name": _("Still running"), "rows": [r for r in found if r.days >= 0 and not r.soon]},
              {"key": "over", "name": _("Over"), "rows": [r for r in reversed(found) if r.days < 0]}]
    running = [r for r in found if r.days >= 0]
    return render(request, "expense/warranty_list.html", {"groups": [g for g in groups if g["rows"]], "total": len(found), "running": len(running),
                                                          "worth": sum(r.w.price or 0 for r in running), "today": today, "many": len(found) > 6})


def _from(request):
    """The spend or card purchase it's added from: (what the form starts with, {"expense"/"entry": it})."""
    from apps.cards.models import CardEntry

    raw = {k: request.GET.get(k, "") for k in ("expense", "entry")}
    pk = {k: int(v) for k, v in raw.items() if v.isdecimal() and len(v) < 12}
    if "expense" in pk:
        x = Expense.objects.filter(pk=pk["expense"], user=request.user).select_related("category").first()
        if x:
            return {"name": _first_line(x.note), "bought_on": x.date, "price": x.amount}, {"expense": x, "entry": getattr(x, "card_entry", None)}
    if "entry" in pk:
        e = CardEntry.objects.filter(pk=pk["entry"], card__user=request.user).first()
        if e:
            return {"name": _first_line(e.note), "bought_on": e.date, "price": e.amount}, {"entry": e, "expense": e.expense}
    return {}, {}


def _first_line(note):
    return (note or "").strip().splitlines()[0][:120] if (note or "").strip() else ""


@login_required
def create_view(request):
    start, links = _from(request)
    back = safe_next(request, reverse("warranty_list"))
    form = WarrantyForm(request.POST or None, request.FILES or None, initial={"bought_on": timezone.localdate(), **start})
    source = links.get("expense")
    photo = source.receipt if source and source.receipt else None
    if request.method == "POST" and form.is_valid():
        w = form.save(commit=False)
        w.user, w.expense, w.entry = request.user, links.get("expense"), links.get("entry")
        if photo and not w.receipt:
            _copy_photo(photo, w)
        w.save()
        messages.success(request, _("Kept. You'll be told before the warranty ends on %(d)s.") % {"d": date_format(w.until, "j F Y")} if w.until >= timezone.localdate() else
                         _("Kept, though this warranty has ended already."))
        return redirect("warranty_list")
    return render(request, "expense/warranty_form.html", {"form": form, "title": _("Keep a warranty"), "back": back, "source": source or links.get("entry"), "photo": photo})


def _copy_photo(photo, w):
    try:
        with photo.open("rb") as f:
            w.receipt.save(os.path.basename(photo.name), ContentFile(f.read()), save=False)
    except OSError:                              # the file is gone: kept without it
        pass


@login_required
def edit_view(request, pk):
    w = get_object_or_404(Warranty, pk=pk, user=request.user)
    form = WarrantyForm(request.POST or None, request.FILES or None, instance=w)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("warranty_list")
    return render(request, "expense/warranty_form.html", {"form": form, "title": w.name if request.method != "POST" else _("Edit"), "back": reverse("warranty_list"), "w": w})


@login_required
@require_POST
def delete_view(request, pk):
    w = get_object_or_404(Warranty, pk=pk, user=request.user)
    delete_with_undo(request, w, _("%(name)s deleted.") % {"name": w.name}, label=_("Warranty of %(name)s") % {"name": w.name}, back_url=reverse("warranty_list"))
    return redirect("warranty_list")


def bell(user, today, s):
    """For notifications/sources.py."""
    from apps.notifications.models import Kind, Level

    if not s.warranty_days:
        return []
    out = []
    for w in Warranty.objects.filter(user=user, until__gte=today, until__lte=today + timedelta(days=max(s.warranty_days, LAST_WORD))):
        days = (w.until - today).days
        last = days <= LAST_WORD
        out.append((Kind.DUE, Level.WARN if last else Level.INFO,
                    (_("%(name)s: today is the last day of its warranty") if days == 0 else
                     ngettext("%(name)s: its warranty ends in %(n)s day", "%(name)s: its warranty ends in %(n)s days", days)) % {"name": w.name, "n": days},
                    _("If anything is wrong with it, have it seen by %(d)s, while it's free.") % {"d": date_format(w.until, "j F")}
                    + (" " + _("Its receipt is kept here.") if w.receipt or w.file else ""),
                    reverse("warranty_list"), f"warranty:{w.pk}:{w.until.isoformat()}:{'last' if last else 'soon'}"))
    return out
