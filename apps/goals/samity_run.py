"""A samity you run (/goals/samity/<pk>/members/): who has paid this time, and a reminder ready for those who haven't.

Samity.runs turns it on. The others are SamityMember (name, phone, shares); a tick is one SamityPaid (member, payment number). Your own
part isn't among them: it's ticked by itself once you've written your payment down.

What the others give isn't yours, so no wallet, total or report counts it: it's a list to collect by, nothing more. Times before
`Samity.run_from` were before you kept it here, and aren't asked about.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import quote

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.functional import cached_property
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.http import require_POST

from apps.core import mywords, nudges, pay_to
from apps.core.people_rows import posted
from apps.core.templatetags.ui import money
from apps.trash.undo import delete_with_undo

from .models import Samity, SamityMember, SamityPaid
from .samity import ZERO, nth, state


@dataclass
class Row:
    m: SamityMember
    amount: Decimal           # one time's
    paid: bool = False        # …the time that is looked at
    missing: list = field(default_factory=list)        # the numbers that were due and aren't ticked, the oldest first
    message: object = None

    @property
    def owes(self):
        return self.amount * len(self.missing)

    @property
    def before(self):
        """How many earlier ones are missing too."""
        return len(self.missing)


@dataclass
class Board:
    """One payment day of a samity you run."""
    st: object
    number: int
    rows: list

    @property
    def s(self):
        return self.st.s

    @cached_property
    def day(self):
        return nth(self.s, self.number - 1)

    @property
    def came(self):
        return self.day <= self.st.today

    @property
    def last(self):
        """The last number there is to look at: one payment ahead, so who pays early can be ticked."""
        return last_of(self.st)

    @property
    def mine_paid(self):
        return self.st.paid_n >= self.number

    @cached_property
    def paid(self):
        return [r for r in self.rows if r.paid]

    @cached_property
    def unpaid(self):
        return [r for r in self.rows if not r.paid]

    @property
    def paid_n(self):
        return len(self.paid) + self.mine_paid

    @property
    def people_n(self):
        return len(self.rows) + 1

    @property
    def got(self):
        return sum((r.amount for r in self.paid), ZERO) + (self.st.each if self.mine_paid else ZERO)

    @property
    def whole(self):
        return sum((r.amount for r in self.rows), ZERO) + self.st.each

    @property
    def left(self):
        return self.whole - self.got

    @property
    def pct(self):
        return int(self.got * 100 / self.whole) if self.whole else 0

    @property
    def done(self):
        return bool(self.rows) and not self.left

    @property
    def shares(self):
        return sum(r.m.shares for r in self.rows) + self.s.shares

    @property
    def shares_off(self):
        """With turns there are as many shares as turns: how many are still to be written down (below zero: too many)."""
        return self.s.members - self.shares if self.st.by_turns else 0

    @property
    def taker(self):
        """Whose turn it is that day."""
        return next((t for t in self.st.turns if t.number == self.number), None)


def last_of(st):
    n = max(st.due_n + 1, st.s.run_from)
    return min(n, st.s.members) if st.s.members else n


def board(st, number=None, people=None):
    """The list of one time. Without a `number`: the newest that has come and isn't complete, else the newest."""
    people = list(st.s.people.prefetch_related("paid")) if people is None else people
    ticked = {m.pk: {p.number for p in m.paid.all()} for m in people}
    due = range(st.s.run_from, st.due_n + 1)
    newest = min(max(st.due_n, st.s.run_from), last_of(st))
    number = min(max(number, 1), last_of(st)) if number else newest
    rows = [Row(m, st.s.amount * m.shares, number in ticked[m.pk], [n for n in due if n not in ticked[m.pk]]) for m in people]
    return Board(st, number, rows)


# ── What to send ────────────────────────────────────────────────────────────

def message(member, samity, amount, day, late=True, times=1, lang=""):
    """To one who hasn't paid: `day` is the first payment day that's missing."""
    with translation.override(lang or translation.get_language()):
        values = {"name": member.name, "title": samity.name, "amount": money(amount), "date": date_format(day, "j F")}
        if not late:
            text = _("Hello %(name)s, just to note: your %(amount)s for “%(title)s” is due on %(date)s. Thank you!") % values
        elif own := mywords.text_for(member, "samity", **values):
            text = own
        elif times > 1:
            text = _("Hello %(name)s, %(n)s payments for “%(title)s” haven't reached me yet, since %(date)s: %(amount)s in all. Please send it when you can. Thank you!") % {**values, "n": times}
        else:
            text = _("Hello %(name)s, your %(amount)s for “%(title)s” (%(date)s) hasn't reached me yet. Please send it when you can. Thank you!") % values
        return nudges.Message(pay_to.asked(member, text), member.phone)


def _write_messages(b, lang):
    for r in b.unpaid:
        late = bool(r.missing)
        r.message = message(r.m, b.s, r.owes if late else r.amount, nth(b.s, r.missing[0] - 1) if late else b.day, late, len(r.missing), lang)


def group_text(b, lang=""):
    """For the samity's own group: who has paid and who is still to come, this time."""
    with translation.override(lang or translation.get_language()):
        lines = [_("“%(title)s”, %(date)s") % {"title": b.s.name, "date": date_format(b.day, "j F Y")},
                 _("%(a)s of %(b)s have paid (%(sum)s).") % {"a": b.paid_n, "b": b.people_n, "sum": money(b.got)}]
        names = [*([] if b.mine_paid else [_("me")]), *(r.m.name for r in b.unpaid)]
        lines.append(_("Still to come: %(names)s.") % {"names": ", ".join(names)} if names else _("Everyone has paid. Thank you!"))
        t = b.taker
        if t and (t.mine or t.name):
            lines.append(_("This time it goes to me.") if t.mine else _("This time it goes to %(n)s.") % {"n": t.name})
        return "\n".join(lines)


# ── The pages ───────────────────────────────────────────────────────────────

def _number(request):
    raw = request.POST.get("time") or request.GET.get("time") or ""
    return int(raw) if raw.isdecimal() and len(raw) < 5 else None


@login_required
def members_view(request, pk):
    """Who has paid. A tick posts itself; everything is worked out again from what's saved."""
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    if request.method == "POST":
        number = _number(request)
        st = state(s)
        if number and 1 <= number <= last_of(st):
            picked = {int(x) for x in request.POST.getlist("member") if x.isdecimal() and len(x) < 12}
            with transaction.atomic():
                Samity.objects.filter(pk=pk).update(updated_at=timezone.now())                       # (a write first: SQLite waits its turn)
                if "all" in request.POST:
                    SamityPaid.objects.bulk_create([SamityPaid(member=m, number=number, date=st.today) for m in s.people.exclude(paid__number=number)], ignore_conflicts=True)
                elif (raw := request.POST.get("only", "")).isdecimal() and len(raw) < 12 and (m := s.people.filter(pk=raw).first()):       # one tick, on or off
                    if m.pk in picked:
                        SamityPaid.objects.get_or_create(member=m, number=number, defaults={"date": st.today})
                    else:
                        m.paid.filter(number=number).delete()
        if not request.headers.get("HX-Request"):
            return redirect(f"{reverse('samity_members', args=[pk])}?time={number or ''}")
        s.refresh_from_db()
    elif not s.people.exists():
        return redirect("samity_members_edit", pk=pk)
    st = state(s)
    lang = nudges.language(request)
    b = board(st, _number(request))
    _write_messages(b, lang)
    look = {"s": s, "st": st, "b": b, "lang": lang, "languages": nudges.LANGUAGES, "today": st.today, "group": "https://wa.me/?text=" + quote(group_text(b, lang)),
            "grid": _grid(st, b)}
    return render(request, "goals/_samity_board.html" if request.headers.get("HX-Request") else "goals/samity_members.html", look)


def _grid(st, b, show=6):
    """The last few times as small marks beside each name: [(number, ticked)], and nothing when there is only one."""
    numbers = [n for n in range(max(st.s.run_from, st.due_n - show + 1), st.due_n + 1)]
    if len(numbers) < 2:
        return []
    for r in b.rows:
        r.marks = [(n, nth(st.s, n - 1), n not in r.missing) for n in numbers]
    return numbers


@login_required
def members_edit_view(request, pk):
    """The names, their phones and shares; and from which payment on it's kept here."""
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    st = state(s)
    have = list(s.people.all())
    wrong, back = "", reverse("samity_members", args=[pk]) if have else reverse("samity_detail", args=[pk])
    start = s.run_from if have else max(st.due_n, 1)
    if request.method == "POST":
        people, wrong = posted(request)
        raw = request.POST.get("run_from", "")
        start = min(max(int(raw), 1), last_of(st)) if raw.isdecimal() and len(raw) < 5 else start
        if not wrong:
            _save(request, s, people, start)
            return redirect("samity_members", pk=pk)
    else:
        people = [{"id": str(m.pk), "name": m.name, "phone": m.phone, "unit": m.shares} for m in have]
        if not have:                                  # the names of the turns are a start
            names = {}
            for t in st.turns:
                if t.name and not t.mine:
                    names.setdefault(t.name.lower(), {"id": "", "name": t.name, "phone": "", "unit": 0})["unit"] += 1
            people = list(names.values())
    times = [(n, nth(s, n - 1)) for n in range(1, last_of(st) + 1)]
    return render(request, "goals/samity_members_edit.html", {
        "s": s, "st": st, "people": people, "wrong": wrong, "back": back, "start": start, "times": times[-60:], "new": not have, "from_turns": not have and bool(people) and request.method == "GET",
        "state": {"people": people, "mine": s.shares, "all": s.members if st.by_turns else 0,
                  "say": {"all": _("{a} shares with yours."), "left": _("{a} shares with yours, of {b}: {c} to go."), "over": _("{a} shares with yours, but there are only {b}.")}}})


def _save(request, s, people, start):
    with transaction.atomic():
        s.runs, s.run_from = True, start
        s.save(update_fields=["runs", "run_from", "updated_at"])
        old = {str(m.pk): m for m in s.people.all()}
        for p in people:
            m = old.pop(p["id"], None)
            if m is None:
                s.people.create(name=p["name"], phone=p["phone"], shares=p["unit"])
            elif (m.name, m.phone, m.shares) != (p["name"], p["phone"], p["unit"]):
                m.name, m.phone, m.shares = p["name"], p["phone"], p["unit"]
                m.save()
        gone = list(old.values())
        if gone:                                      # their ticks can be brought back
            names = ", ".join(m.name for m in gone)
            delete_with_undo(request, gone[0], _("Saved. %(names)s is off the list.") % {"names": names}, label=f"{s.name} · {names}", back_url=reverse("samity_members", args=[s.pk]), also=gone[1:])
    if not gone:
        messages.success(request, _("The members are saved."))


@login_required
@require_POST
def stop_view(request, pk):
    """Not the one who runs it any more: the list stays, nothing asks about it."""
    s = get_object_or_404(Samity, pk=pk, user=request.user)
    s.runs = not s.runs
    s.save(update_fields=["runs", "updated_at"])
    messages.success(request, _("You run this samity again.") if s.runs else _("You don't run this samity now. The list of members is kept, in case you do again."))
    return redirect("samity_detail", pk=pk)


def running(user, today):
    """[Board] of the newest payment day of each samity you run that has come."""
    from .samity import all_states

    mine = [st for st in all_states(user, today) if st.s.runs and st.due_n >= st.s.run_from]
    if not mine:
        return []
    people = {}
    for m in SamityMember.objects.filter(samity__in=[st.s.pk for st in mine]).prefetch_related("paid"):
        people.setdefault(m.samity_id, []).append(m)
    return [board(st, None, people[st.s.pk]) for st in mine if st.s.pk in people]


def bell(user, today, s):
    """For notifications/sources.py: who hasn't paid, some days after the payment day (ServerSettings.samity_run_days)."""
    from apps.notifications.models import Kind, Level

    if not s.samity_run_days:
        return []
    out = []
    for b in running(user, today):
        n = len(b.unpaid)
        if not n or (today - b.day).days < s.samity_run_days:
            continue
        names = ", ".join(r.m.name for r in b.unpaid[:3]) + ("…" if n > 3 else "")
        out.append((Kind.DUE, Level.INFO, ngettext("%(title)s: %(n)s member hasn't paid yet", "%(title)s: %(n)s members haven't paid yet", n) % {"title": b.s.name, "n": n},
                    _("%(names)s. A reminder is ready for each.") % {"names": names}, reverse("samity_members", args=[b.s.pk]) + f"?time={b.number}", f"samity-run:{b.s.pk}:{b.number}"))
    return out
