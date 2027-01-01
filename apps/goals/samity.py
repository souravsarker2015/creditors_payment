"""Samity (/goals/samity/): a savings group, what you put in each time, whose turn it is, and when yours comes.

Two kinds, as people run them here:
  * `turns` ("lottery samity"): N shares, N times. Each time everybody pays one share and one of them takes the whole pot. Until your turn
    the money you put in is yours, with them; from your turn on you owe the rest of the payments.
  * `end`: somebody keeps it all, and at the end everyone gets theirs back, often with a profit.

What stands between you and a samity (State.held: above zero they hold your money, below zero you owe them) isn't income or spending. It's
counted in what others owe you and you owe on Home, in zakat, and the payments and your turn are in Upcoming money, This week and the bell.
A turn counts as the whole pot once you got it, so what the organiser kept, or a bid took, isn't left standing at the end.
"""
import calendar
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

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

from apps.core.flow import record_initial
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.templatetags.ui import money
from apps.trash.undo import delete_with_undo
from apps.wallets.forms import WalletFieldMixin
from apps.wallets.services import warn_if_short

from .models import Samity, SamityEntry, SamityTurn

ZERO = Decimal(0)
SOON = 7
WEEKS = {"WEEKLY": 7, "BIWEEKLY": 14}


def nth(s, k):
    """The day of payment number k + 1."""
    if s.frequency in WEEKS:
        return s.start_date + timedelta(days=k * WEEKS[s.frequency])
    y, m = divmod(s.start_date.year * 12 + s.start_date.month - 1 + k, 12)
    return s.start_date.replace(year=y, month=m + 1, day=min(s.start_date.day, calendar.monthrange(y, m + 1)[1]))


def times_by(s, day):
    """How many payment days there have been up to `day`, however many there are in all."""
    if day < s.start_date:
        return 0
    if s.frequency in WEEKS:
        return (day - s.start_date).days // WEEKS[s.frequency] + 1
    k = (day.year - s.start_date.year) * 12 + day.month - s.start_date.month
    return k + 1 if nth(s, k) <= day else k


@dataclass
class Turn:
    number: int
    day: object
    name: str = ""
    mine: bool = False
    got: Decimal = ZERO        # what you got for it
    done: bool = False         # …and nothing more comes
    state: str = ""            # "past" | "next" | ""


@dataclass
class State:
    """Where one samity stands today."""
    s: Samity
    today: object
    entries: list = field(default_factory=list)
    known: dict = field(default_factory=dict)          # {number: SamityTurn}

    @cached_property
    def by_turns(self):
        return self.s.kind == Samity.TURNS

    @cached_property
    def each(self):
        return self.s.amount * self.s.shares

    @cached_property
    def pot(self):
        """What one turn brings (without what the organiser may keep)."""
        return self.s.amount * (self.s.members or 0) if self.by_turns else ZERO

    @cached_property
    def paid(self):
        return sum((e.amount for e in self.entries if e.transaction_type == SamityEntry.PAY), ZERO)

    @cached_property
    def got(self):
        return sum((e.amount for e in self.entries if e.transaction_type == SamityEntry.GET), ZERO)

    @cached_property
    def total(self):
        """All your payments together; None: nobody said how many times."""
        return self.each * self.s.members if self.s.members else None

    @cached_property
    def paid_n(self):
        n = int(self.paid // self.each)
        return min(n, self.s.members) if self.s.members else n

    @cached_property
    def due_n(self):
        n = times_by(self.s, self.today)
        return min(n, self.s.members) if self.s.members else n

    @cached_property
    def paid_up(self):
        return self.total is not None and self.paid >= self.total

    @cached_property
    def behind(self):
        return ZERO if self.over else max(self.each * self.due_n - self.paid, ZERO)

    @cached_property
    def missed(self):
        return self.due_n - self.paid_n if self.behind else 0

    @cached_property
    def next_day(self):
        """The first day that isn't paid for (it may have passed)."""
        return None if self.over or self.paid_up else nth(self.s, self.paid_n)

    @cached_property
    def next_amount(self):
        if self.next_day is None:
            return ZERO
        return self.behind or self.each - (self.paid - self.each * self.paid_n)

    @cached_property
    def late(self):
        return bool(self.next_day and self.next_day < self.today)

    @property
    def days(self):
        return (self.next_day - self.today).days

    # ── the turns ──

    @cached_property
    def turns(self):
        """[Turn] of a samity by turns, every one of them."""
        if not self.by_turns:
            return []
        out = []
        nxt = next((n for n in range(1, self.s.members + 1) if nth(self.s, n - 1) >= self.today), None)
        for n in range(1, self.s.members + 1):
            t, parts = self.known.get(n), [e for e in self.entries if e.transaction_type == SamityEntry.GET and e.turn == n]      # (newest first)
            out.append(Turn(n, nth(self.s, n - 1), t.name if t else "", bool(parts) or bool(t and t.mine), sum((e.amount for e in parts), ZERO),
                            bool(parts) and not parts[0].more, "next" if n == nxt else "past" if nxt is None or n < nxt else ""))
        return out

    @cached_property
    def next_turn(self):
        return next((t for t in self.turns if t.state == "next"), None)

    @cached_property
    def waiting(self):
        """Your turns that haven't brought everything yet, the first one first."""
        return [t for t in self.turns if t.mine and not t.done]

    @property
    def my_turn(self):
        return self.waiting[0] if self.waiting else None

    @cached_property
    def unknown(self):
        """How many of your turns nobody knows the day of yet."""
        return max(self.s.shares - sum(1 for t in self.turns if t.mine), 0) if self.by_turns else 0

    @cached_property
    def over(self):
        """Everything was paid, and everything was got."""
        gets = [e for e in self.entries if e.transaction_type == SamityEntry.GET]
        if not self.by_turns:
            return bool(gets) and not gets[0].more
        return self.paid_up and sum(1 for t in self.turns if t.done) >= self.s.shares

    @cached_property
    def held(self):
        """Above zero: your money is with them. Below: you've had your turn, and this much of it is still to be paid in."""
        if self.over:
            return ZERO
        if not self.by_turns:
            return max(self.paid - self.got, ZERO)
        return self.paid - sum((max(self.pot, t.got) if t.done else t.got for t in self.turns), ZERO)

    @property
    def owe(self):
        return max(-self.held, ZERO)

    @property
    def result(self):
        """At the end: what it brought more than you put in (below zero: what it cost)."""
        return self.got - self.paid

    @property
    def last_day(self):
        return nth(self.s, self.s.members - 1) if self.s.members else None

    @property
    def pct(self):
        return min(int(self.paid * 100 / self.total), 100) if self.total else 0


def state(s, today=None):
    return State(s, today or timezone.localdate(), list(s.entries.select_related("wallet")), {t.number: t for t in s.turns.all()})


def all_states(user, today=None):
    """[State] of every samity in use, read once per page."""
    from apps.core.once import once

    today = today or timezone.localdate()
    return once(("samities", user.pk, today), lambda: [
        State(s, today, list(s.entries.all()), {t.number: t for t in s.turns.all()})
        for s in Samity.objects.filter(user=user, is_active=True).prefetch_related("entries", "turns")])


def balances(user, today=None):
    """(what samities hold of yours, what you still owe to those whose turn you've had)."""
    found = all_states(user, today)
    return sum((max(st.held, ZERO) for st in found), ZERO), sum((st.owe for st in found), ZERO)


def balances_on(user, day):
    """The same two as they stood at the end of a day, for the year page."""
    found = [State(st.s, day, [e for e in st.entries if e.date <= day], st.known) for st in all_states(user)]
    return sum((max(st.held, ZERO) for st in found), ZERO), sum((st.owe for st in found), ZERO)


def items(user, today, until):
    """For "Upcoming money": the payments, and what your turns bring. What's late is one line, on the first day that was missed."""
    from apps.core.forecast import Item

    out = []
    for st in all_states(user, today):
        s, url = st.s, reverse("samity_detail", args=[st.s.pk])
        if st.next_day:
            k = st.paid_n
            if st.behind:
                out.append((st.next_day, -st.behind))
                k = st.due_n
            while (s.members is None or k < s.members) and (day := nth(s, k)) <= until:
                out.append((day, -(st.next_amount if k == st.paid_n else st.each)))
                k += 1
            out = [x if isinstance(x, Item) else Item(x[0], x[1], s.name, _("Samity payment"), url, "samity", act=_("I paid in"),
                                                      act_url=f"{url}?record=PAY&amount={-x[1]:.2f}#record") for x in out]
        for t in st.waiting:
            if t.day <= until and st.pot > t.got:
                out.append(Item(t.day, st.pot - t.got, s.name, _("Your turn in the samity"), url + "#turns", "samity", act=_("I got the money"),
                                act_url=f"{url}?record=GET&amount={st.pot - t.got:.2f}&turn={t.number}#record"))
    return out


def moved(user, start, end):
    """(paid in, got) between two days, for the money report."""
    from django.db.models import Sum

    rows = dict(SamityEntry.objects.filter(samity__user=user, date__gte=start, date__lte=end).order_by().values_list("transaction_type").annotate(t=Sum("amount")))
    return rows.get(SamityEntry.PAY) or ZERO, rows.get(SamityEntry.GET) or ZERO


# ── The forms ───────────────────────────────────────────────────────────────

class SamityForm(forms.ModelForm):
    my_turn = forms.IntegerField(label=_l("Your turn number"), required=False, min_value=1, widget=forms.NumberInput(attrs={"class": "form-input", "inputmode": "numeric"}),
                                 help_text=_l("Leave empty if it's by lottery, or nobody has said yet."))
    had = forms.BooleanField(label=_l("I've had my turn already"), required=False)
    before = forms.DecimalField(label=_l("Paid in already, before today"), required=False, min_value=Decimal("0.01"), max_digits=12, decimal_places=2,
                                widget=forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
                                help_text=_l("If you joined earlier: all of it together. Your wallets don't change."))

    class Meta:
        model = Samity
        fields = ["name", "kind", "amount", "frequency", "start_date", "members", "shares", "my_turn", "runs", "had", "before", "holder", "phone", "note"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("e.g. Office samity, Bazar lottery")}),
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "frequency": forms.Select(attrs={"class": "form-input"}),
            "start_date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _l("Select Date")}),
            "members": forms.NumberInput(attrs={"class": "form-input", "inputmode": "numeric", "placeholder": _l("e.g. 12")}),
            "shares": forms.NumberInput(attrs={"class": "form-input", "inputmode": "numeric"}),
            "holder": forms.TextInput(attrs={"class": "form-input"}),
            "phone": forms.TextInput(attrs={"class": "form-input", "type": "tel", "inputmode": "tel"}),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2, "placeholder": _l("e.g. the organiser keeps 500 each time")}),
        }
        help_texts = {
            "members": _l("With turns: as many times as there are shares. 12 shares, 12 months."),
            "shares": _l("Two names of yours in it? Then 2: you pay twice and get two turns."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        f = self.fields
        f["kind"].choices = [(Samity.TURNS, _("By turns")), (Samity.END, _("Back at the end"))]
        f["kind"].seg = "kind"
        f["kind"].help_text = _("By turns: each time one of you takes the whole pot. Back at the end: somebody keeps it, and it all comes back together.")
        f["before"].taka, f["shares"].required, f["members"].hide_optional = True, False, True
        for name in ("my_turn", "had"):
            f[name].show_when = "kind === 'turns'"
        if self.instance.pk:
            for name in ("my_turn", "had", "before"):
                del f[name]
        else:
            self.initial.setdefault("start_date", timezone.localdate())
        kind = self["kind"].value()
        if self.instance.pk and self.instance.entries.filter(transaction_type=SamityEntry.GET).exists():       # money came by its rules: they stay
            kind = self.instance.kind
            del f["kind"]
        self.alpine = "{ kind: '%s' }" % (kind if kind in dict(Samity.KINDS) else Samity.TURNS)

    FRONT = ("name", "kind", "amount", "frequency", "start_date", "members", "my_turn", "runs")

    @property
    def front(self):
        return [self[n] for n in self.FRONT if n in self.fields]

    @property
    def folds(self):
        for words, names in ((_("It started earlier"), ("had", "before")), (_("Two shares, who keeps the money, a note"), ("shares", "holder", "phone", "note"))):
            fields = [self[n] for n in names if n in self.fields]
            if fields:
                yield words, fields, any(f.errors or (f.value() not in (None, "", False) and not (f.name == "shares" and str(f.value()) == "1")) for f in fields)

    def clean_shares(self):
        return self.cleaned_data.get("shares") or 1

    def clean(self):
        data = super().clean()
        turns, n = data.get("kind", self.instance.kind) == Samity.TURNS, data.get("members")
        if turns and not n and "members" not in self.errors:
            self.add_error("members", _("How many turns are there in all?"))
        if turns and n and (data.get("shares") or 1) > n:
            self.add_error("shares", _("That's more than there are turns."))
        mine = data.get("my_turn")
        if turns and n and mine and mine > n:
            self.add_error("my_turn", _("There are only %(n)s turns.") % {"n": n})
        if turns and data.get("had") and not mine and "my_turn" not in self.errors:
            self.add_error("my_turn", _("Which turn was yours?"))
        if turns and data.get("had") and mine and n and data.get("start_date") and not self.errors:
            probe = Samity(start_date=data["start_date"], frequency=data["frequency"])
            if nth(probe, mine - 1) > timezone.localdate():
                self.add_error("had", _("Turn %(n)s is on %(d)s, which is still to come.") % {"n": mine, "d": date_format(nth(probe, mine - 1), "j M Y")})
        return data


class SamityEntryForm(WalletFieldMixin, forms.ModelForm):
    class Meta:
        model = SamityEntry
        fields = ["transaction_type", "amount", "turn", "more", "wallet", "date", "note", "receipt"]
        widgets = {
            "amount": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}),
            "date": forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _l("Select Date")}),
            "note": forms.TextInput(attrs={"class": "form-input", "placeholder": _l("Optional note")}),
            "receipt": ReceiptInput(),
        }

    def __init__(self, *args, state, **kwargs):
        super().__init__(*args, **kwargs)
        self.state, f = state, self.fields
        f["transaction_type"].choices = SamityEntry.TYPES
        f["transaction_type"].seg = "way"
        f["more"].show_when = "way === 'GET'"
        if state.by_turns:
            f["turn"] = forms.TypedChoiceField(label=_("For which turn"), coerce=int, empty_value=None, required=False, widget=forms.Select(attrs={"class": "form-input"}),
                                               choices=[(t.number, _("Turn %(n)s, %(d)s") % {"n": t.number, "d": date_format(t.day, "j M Y")}) for t in state.turns])
            f["turn"].show_when, f["turn"].hide_optional = "way === 'GET'", True
            guess = state.my_turn or next((t for t in reversed(state.turns) if t.day <= state.today and not t.done), None)
            if not self.instance.pk and guess:
                self.initial.setdefault("turn", guess.number)
        else:
            del f["turn"]
            f["more"].label, f["more"].help_text = _("There's more to come"), _("Leave it off when this was all of it: the samity is over then.")
        way = self["transaction_type"].value()
        self.alpine = "{ way: '%s' }" % (way if way in dict(SamityEntry.TYPES) else SamityEntry.PAY)
        attach_viewer(self, "samity")

    def clean(self):
        data = super().clean()
        if data.get("transaction_type") == SamityEntry.PAY:
            data["more"] = False
            if "turn" in self.fields:
                data["turn"] = None
        elif self.state.by_turns and not data.get("turn") and "turn" not in self.errors:
            self.add_error("turn", _("Which turn was it?"))
        elif self.state.by_turns and data.get("turn"):
            mine = {t.number for t in self.state.turns if t.mine}
            if data["turn"] not in mine and len(mine) >= self.state.s.shares and not self.instance.pk:
                self.add_error("turn", _("Your turn is number %(n)s. If that changed, change it in the list of turns first.") % {"n": ", ".join(str(n) for n in sorted(mine))})
        return data


# ── The pages ───────────────────────────────────────────────────────────────

@login_required
def list_view(request):
    today = timezone.localdate()
    found = [State(s, today, list(s.entries.all()), {t.number: t for t in s.turns.all()})
             for s in Samity.objects.filter(user=request.user).prefetch_related("entries", "turns")]
    running = [st for st in found if st.s.is_active and not st.over]
    running.sort(key=lambda st: (st.next_day is None, st.next_day or today))
    held, owe = balances(request.user, today)
    month = [i for i in items(request.user, today, today + timedelta(days=30)) if i.amount < 0]
    from .samity_run import running as run_by_you

    boards = {b.s.pk: b for b in run_by_you(request.user, today)}
    for st in running:
        st.board = boards.get(st.s.pk)
    return render(request, "goals/samity_list.html", {
        "running": running, "done": [st for st in found if st.over or not st.s.is_active], "held": held, "owe": owe, "today": today,
        "month": -sum((i.amount for i in month), ZERO), "any": bool(found)})


@login_required
def create_view(request):
    form = SamityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            s = form.save(commit=False)
            s.user = request.user
            s.save()
            turn = data.get("my_turn") if s.kind == Samity.TURNS else None
            if turn:
                s.turns.create(number=turn, mine=True)
            said = _("Written down before it was kept here")
            if data.get("before"):
                s.entries.create(transaction_type=SamityEntry.PAY, amount=data["before"], date=min(s.start_date, timezone.localdate()), note=said)
            if turn and data.get("had"):
                s.entries.create(transaction_type=SamityEntry.GET, amount=s.amount * s.members, turn=turn, date=nth(s, turn - 1), note=said)
        messages.success(request, _("%(name)s is kept. You're reminded before each payment.") % {"name": s.name})
        return redirect("samity_members_edit" if s.runs else "samity_detail", pk=s.pk)
    return render(request, "goals/samity_form.html", {"form": form, "title": _("Add a samity"), "back": reverse("samity_list")})


@login_required
def edit_view(request, pk):
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    form = SamityForm(request.POST or None, instance=s)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, _("Saved."))
        return redirect("samity_members_edit" if s.runs and not s.people.exists() else "samity_detail", pk=pk)
    return render(request, "goals/samity_form.html", {"form": form, "title": _("Edit %(name)s") % {"name": Samity.objects.get(pk=pk).name}, "back": reverse("samity_detail", args=[pk]), "samity": s})


@login_required
def detail_view(request, pk):
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    st = state(s)
    form = SamityEntryForm(request.POST or None, request.FILES or None, state=st, instance=SamityEntry(samity=s),
                           initial=None if request.method == "POST" else _start(request, st))
    if request.method == "POST" and form.is_valid():
        e = form.save()
        _own_turn(e)
        now = state(s)
        _say(request, now, e)
        if e.transaction_type == SamityEntry.PAY:
            warn_if_short(request, e.wallet_id)
        return redirect("samity_detail", pk=pk)
    return render(request, "goals/samity_detail.html", {"st": st, "s": s, "form": form, "today": st.today, "asked": request.GET.get("record", ""), "run": _run(st)})


def _run(st):
    """The newest payment day of a samity you run (samity_run.Board), or None."""
    from .samity_run import board

    return board(st) if st.s.runs else None


def _start(request, st):
    get = request.GET.get("record") == SamityEntry.GET
    out = {"date": st.today, "transaction_type": SamityEntry.PAY, "amount": (st.pot if st.by_turns else st.paid) if get else st.next_amount}
    if request.GET.get("turn", "").isdecimal():
        out["turn"] = int(request.GET["turn"][:4])
    out = record_initial(request, SamityEntry.TYPES, out)
    out["amount"] = out["amount"] or None
    return out


def _own_turn(e):
    """Money you got for a turn: that turn is yours."""
    if e.transaction_type == SamityEntry.GET and e.turn:
        SamityTurn.objects.update_or_create(samity_id=e.samity_id, number=e.turn, defaults={"mine": True})


def _say(request, st, e):
    values = {"a": money(e.amount), "n": st.s.name}
    if st.over:
        text = _("%(a)s from %(n)s. It's finished: everything is paid and got.") if e.transaction_type == SamityEntry.GET else _("%(a)s paid into %(n)s. It's finished: everything is paid and got.")
    elif e.transaction_type == SamityEntry.GET:
        text = _("%(a)s from %(n)s. It isn't income: %(left)s of it is still to be paid in.") if st.owe else _("%(a)s from %(n)s.")
        values["left"] = money(st.owe)
    else:
        text = _("%(a)s paid into %(n)s. The next one is on %(d)s.") if st.next_day and not st.behind else _("%(a)s paid into %(n)s.")
        values["d"] = date_format(st.next_day, "j F") if st.next_day else ""
    messages.success(request, text % values)


@login_required
def entry_edit_view(request, pk):
    e = get_object_or_404(SamityEntry.objects.select_related("samity"), pk=pk, samity__user=request.user)
    st = state(e.samity)
    form = SamityEntryForm(request.POST or None, request.FILES or None, state=st, instance=e)
    if request.method == "POST" and form.is_valid():
        _own_turn(form.save())
        messages.success(request, _("Entry updated."))
        return redirect("samity_detail", pk=e.samity_id)
    return render(request, "goals/plain_form.html", {"form": form, "title": _("Edit Entry"), "back": reverse("samity_detail", args=[e.samity_id])})


@login_required
@require_POST
def entry_delete_view(request, pk):
    e = get_object_or_404(SamityEntry.objects.select_related("samity"), pk=pk, samity__user=request.user)
    back = reverse("samity_detail", args=[e.samity_id])
    delete_with_undo(request, e, _("Entry deleted."), label=f"{e.samity.name} · {money(e.amount)}", back_url=back)
    return redirect(back)


@login_required
@require_POST
def turns_view(request, pk):
    """Who takes which turn: the whole list at once."""
    s = get_object_or_404(Samity, pk=pk, user=request.user, kind=Samity.TURNS)
    back = redirect(reverse("samity_detail", args=[pk]) + "#turns")
    mine = {int(n) for n in request.POST.getlist("mine") if n.isdecimal() and 1 <= int(n) <= s.members}
    if len(mine) > s.shares:
        messages.error(request, _("You have %(n)s of the shares, so no more than %(n)s of the turns are yours.") % {"n": s.shares})
        return back
    with transaction.atomic():
        s.save(update_fields=["updated_at"])                       # (a write first: SQLite waits its turn)
        had = {t.number: t for t in s.turns.all()}
        for n in range(1, s.members + 1):
            name = " ".join(request.POST.get(f"name-{n}", had[n].name if n in had else "").split())[:120]
            row = had.get(n)
            if not name and n not in mine:
                if row:
                    row.delete()
            elif row is None:
                s.turns.create(number=n, name=name, mine=n in mine)
            elif (row.name, row.mine) != (name, n in mine):
                row.name, row.mine = name, n in mine
                row.save()
    messages.success(request, _("The turns are saved."))
    return back


@login_required
@require_POST
def toggle_view(request, pk):
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    s.is_active = not s.is_active
    s.save(update_fields=["is_active", "updated_at"])
    messages.success(request, (_("%(name)s counts again.") if s.is_active else _("%(name)s is set aside: no reminders, and it isn't in your totals.")) % {"name": s.name})
    return redirect("samity_detail", pk=pk)


@login_required
@require_POST
def delete_view(request, pk):
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    delete_with_undo(request, s, _("%(name)s deleted.") % {"name": s.name}, label=s.name, back_url=reverse("samity_detail", args=[pk]))
    return redirect("samity_list")
