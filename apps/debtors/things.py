"""Things lent (/debtors/things/): a book, a drill, a charger, and who has it. Not money, so nothing here is in any total.

Both ways: LENT, they have mine; BORROWED, I have theirs. Each has the day it went, perhaps a day it should come back, and a friendly message.
The bell asks on that day and again when it's late; with no day given, every ServerSettings.lent_days days.
Somebody's things are on their debtor or creditor page too, by name (`with_person`).
"""
from datetime import timedelta
from types import SimpleNamespace

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from apps.core import mywords, nudges, theirs
from apps.core.ledger_views import safe_next
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.trash.undo import delete_with_undo

from .models import Debtor, LentThing


class ThingForm(forms.ModelForm):
    class Meta:
        model = LentThing
        fields = ["way", "thing", "name", "since", "due", "phone", "worth", "photo", "note"]
        widgets = {
            "thing": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Drill, a book, phone charger")}),
            "name": forms.TextInput(attrs={"class": "form-input", "list": "thing-people", "autocomplete": "off"}),
            "since": forms.DateInput(attrs={"class": "form-input datepicker"}),
            "due": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _l("Select Date")}),
            "phone": forms.TextInput(attrs={"class": "form-input", "type": "tel", "inputmode": "tel"}),
            "worth": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "photo": ReceiptInput(),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": _l("e.g. with the small bits, in a red box")}),
        }
        help_texts = {"due": _l("You're told on that day. Leave empty if nobody said."), "phone": _l("Leave empty for somebody whose number is kept here already.")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["way"].seg_plain, self.fields["worth"].taka = True, True
        attach_viewer(self, "thing", _("See the photo"), "photo")

    @property
    def front(self):
        return [self[n] for n in ("way", "thing", "name", "since", "due")]

    @property
    def folds(self):
        fields = [self[n] for n in ("photo", "phone", "worth", "note")]
        yield _("Photo, phone, what it's worth, a note"), fields, any(f.errors or f.value() for f in fields)

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean(self):
        data = super().clean()
        if data.get("since") and data.get("due") and data["due"] < data["since"]:
            self.add_error("due", _("That's before it went."))
        return data


def _people(user):
    """{name in small letters: (phone, language, name in Bangla)} of everyone you have: debtors first."""
    from apps.contributors.models import Contributor
    from apps.creditors.models import Creditor

    out = {}
    for model in (Debtor, Creditor, Contributor):
        for name, phone, lang, bn in model.objects.filter(user=user).values_list("name", "phone", "language", "name_bn"):
            had = out.get(name.lower())
            if had is None or not had[0] and phone:
                out[name.lower()] = (phone or "", lang, bn, name)
    return out


def message(t, known=None, lang=""):
    """Asking for it back, or (yours to give back) saying you haven't forgotten."""
    phone, own_lang, bn, _name = (known or {}).get(t.name.lower(), ("", "", "", ""))
    person = SimpleNamespace(name=t.name, name_bn=bn, phone=t.phone or phone, language=own_lang, user_id=t.user_id)
    with theirs.on(person, lang):
        values = {"name": nudges.name_for(person), "title": t.thing, "date": date_format(t.since, "j F")}
        if t.way == LentThing.BORROWED:
            text = _("Hello %(name)s, I still have your “%(title)s”. I haven't forgotten, I'll bring it back soon. Thank you!")
        else:
            text = mywords.text_for(person, "thing", **values) or _("Hello %(name)s, do you still have my “%(title)s”? You took it on %(date)s. I'd like it back when it's easy for you. Thank you!")
            if "%(" not in text:
                return nudges.Message(text, person.phone)
        return nudges.Message(text % values, person.phone)


def _ready(things, user, today, lang):
    known = _people(user) if things else {}
    for t in things:
        t.days = (today - t.since).days
        t.late = bool(t.due and t.due < today)
        t.late_days = (today - t.due).days if t.late else 0
        t.message = message(t, known, lang)
    return things


@login_required
def list_view(request):
    today, lang = timezone.localdate(), nudges.language(request)
    rows = list(LentThing.objects.filter(user=request.user))
    out = _ready([t for t in rows if not t.back_on], request.user, today, lang)
    out.sort(key=lambda t: (not t.late, t.due or t.since + timedelta(days=36500), t.since))
    back = sorted((t for t in rows if t.back_on), key=lambda t: (t.back_on, t.pk), reverse=True)
    groups = [(LentThing.LENT, _("They have mine"), [t for t in out if t.way == LentThing.LENT]), (LentThing.BORROWED, _("I have theirs"), [t for t in out if t.way == LentThing.BORROWED])]
    return render(request, "debtors/thing_list.html", {"groups": [g for g in groups if g[2]], "back": back[:60], "back_n": len(back), "any": bool(rows), "today": today, "lang": lang,
                                                       "languages": nudges.LANGUAGES, "out": out})


def _form(request, t):
    new = not t.pk
    start = {"since": timezone.localdate(), "name": request.GET.get("name", "")[:200], "way": LentThing.BORROWED if request.GET.get("way") == LentThing.BORROWED else LentThing.LENT}
    form = ThingForm(request.POST or None, request.FILES or None, instance=t, initial=start if new else None)
    back = safe_next(request, reverse("thing_list"))
    if request.method == "POST" and form.is_valid():
        t = form.save(commit=False)
        t.user = request.user
        t.save()
        messages.success(request, (_("Kept. %(thing)s is with %(name)s.") if t.way == LentThing.LENT else _("Kept. You have %(thing)s from %(name)s.")) % {"thing": t.thing, "name": t.name} if new else _("Saved."))
        return redirect(back)
    return render(request, "debtors/thing_form.html", {"form": form, "title": _("A thing that changes hands") if new else _("Edit"), "back": back, "t": None if new else t,
                                                       "names": sorted(v[3] for v in _people(request.user).values())})


@login_required
def create_view(request):
    return _form(request, LentThing())


@login_required
def edit_view(request, pk):
    return _form(request, get_object_or_404(LentThing, pk=pk, user=request.user))


@login_required
@require_POST
def back_view(request, pk):
    """It came back (or went back); the same button undoes it."""
    t = get_object_or_404(LentThing, pk=pk, user=request.user)
    t.back_on = None if t.back_on else timezone.localdate()
    t.save(update_fields=["back_on"])
    messages.success(request, (_("%(thing)s is out again.") if not t.back_on else _("Good, %(thing)s is back with you.") if t.way == LentThing.LENT else _("Good, %(thing)s is back with %(name)s.")) % {"thing": t.thing, "name": t.name})
    return redirect(safe_next(request, reverse("thing_list")))


@login_required
@require_POST
def delete_view(request, pk):
    t = get_object_or_404(LentThing, pk=pk, user=request.user)
    delete_with_undo(request, t, _("%(name)s deleted.") % {"name": t.thing}, label=str(t), back_url=reverse("thing_list"))
    return redirect("thing_list")


def with_person(person):
    """What's still out between you and a debtor or a creditor."""
    return list(LentThing.objects.filter(user=person.user_id, name__iexact=person.name, back_on=None))


def due_now(user, today, days=0):
    """Those whose day has come, or comes within `days`."""
    return LentThing.objects.filter(user=user, back_on=None, due__lte=today + timedelta(days=days)).order_by("due", "pk")


def bell(user, today, s):
    """For notifications/sources.py."""
    from apps.notifications.models import Kind, Level

    out, url = [], reverse("thing_list")
    for t in LentThing.objects.filter(user=user, back_on=None):
        values, lent = {"thing": t.thing, "name": t.name}, t.way == LentThing.LENT
        if t.due:
            if t.due > today + timedelta(days=0 if lent else 1):
                continue
            late = t.due < today
            title = (_("%(thing)s should be back from %(name)s by now") if late else _("%(thing)s should come back from %(name)s today")) if lent else \
                (_("%(thing)s should be back with %(name)s by now") if late else _("Give %(thing)s back to %(name)s"))
            body = _("The day was %(d)s.") % {"d": date_format(t.due, "j F")} if late else date_format(t.due, "j F")
            key = f"thing:{t.pk}:{t.due.isoformat()}:{'late' if late else 'day'}"
        else:
            times = (today - t.since).days // s.lent_days if s.lent_days else 0
            if not times:
                continue
            title = (_("%(name)s still has %(thing)s") if lent else _("You still have %(thing)s from %(name)s"))
            body, key = _("Since %(d)s.") % {"d": date_format(t.since, "j F Y")}, f"thing:{t.pk}:since:{times}"
        out.append((Kind.DUE, Level.INFO, title % values, body + (" " + _("A friendly message is ready.") if lent else ""), url, key))
    return out
