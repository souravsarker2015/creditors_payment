"""A reminder round (/people/remind/): everyone who owes you, the latest first, each with the message ready.

Three kinds of people hold your money, each kept in its own part of the app: debtors, card merchants, and family members with an
add-on card who pay you back by the month. Here they're one list. One tap opens WhatsApp or SMS with the words typed in — you press
send yourself, from your own number, so it costs what your messages cost — and the day is kept on their record (`reminded_on`), so
the list says "Reminded today", what's left to do goes down, and nobody gets two in a day. Opened but not sent? One tap takes it back.
Those who buy from the farm on baki have their own round there (business/credit).
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core import contact, ledgers, nudges, promises
from apps.core.contact import What

ZERO = Decimal(0)
SOON = 7


@dataclass
class Row:
    kind: str                    # "debtor" | "merchant" | "family"
    person: object               # the record that keeps `reminded_on`
    amount: Decimal              # what to ask for now
    whole: Decimal               # everything they owe
    day: object = None           # when it's needed
    late: bool = False
    soon: bool = False
    message: object = None       # nudges.Message
    open_url: str = ""
    back_url: str = ""           # where "they gave it back" is written down
    phone_url: str = ""          # where a phone number is added
    notes: list = field(default_factory=list)      # [(tone, words, url)]
    said: object = None          # contact.Promise: the day they gave themselves
    waiting: bool = False        # that day is still to come: nothing to ask now
    promise_url: str = ""        # where the day they say is written down (debtors and family: the box on this page)
    time_url: str = ""           # …a merchant: on their page, with a time
    today: object = None

    @property
    def days(self):
        return (self.day - self.today).days if self.day else None

    @property
    def days_late(self):
        return -self.days if self.days is not None and self.days < 0 else 0

    @property
    def ago(self):
        """Days since they were last reminded, or None."""
        on = self.person.reminded_on
        return max((self.today - on).days, 0) if on else None

    @property
    def done(self):
        return self.ago == 0

    @property
    def part(self):
        return self.amount < self.whole


def _debtors(user, today):
    said = promises.open_for(user, "debtor", today)
    for d in ledgers.everyone(user)[2].active:
        if d.left <= 0:
            continue
        url, p = reverse("debtor_detail", args=[d.pk]), said.get(d.pk)
        ask, day = promises.ask_for(d, d.left, p), promises.expected(d, p)
        yield Row("debtor", d, ask, d.left, day, late=bool(day and day < today), soon=bool(day and today <= day <= today + timedelta(days=SOON)),
                  message=nudges.owes_you(d, ask, d.due_date, promise=p), said=p, waiting=bool(p and p.days > 0), promise_url=reverse("people_promise", args=["debtor", d.pk]),
                  open_url=url, back_url=f"{url}?record=RECEIVE#record", phone_url=reverse("debtor_edit", args=[d.pk]), today=today)


def _merchants(request, today):
    from apps.cards import claims, merchant_mail, merchant_text, promise, services
    from apps.cards.views import _nudge

    rows = [r for r in services.merchant_rows(request.user, today) if r.owed >= 1]
    said = {}
    for p in promise.promises(rows):
        said.setdefault(p.merchant.pk, p)                    # the soonest
    given = {w.claim.merchant_id for w in claims.waiting(rows)}
    for r in rows:
        m, notes, p = r.merchant, [], said.get(r.merchant.pk)
        url = reverse("card_merchant_detail", args=[m.pk])
        if m.pk in given:
            notes.append(("good", _("They say they've given it. Check and answer first."), f"{url}#claims"))
        if p and p.over:
            notes.append(("critical", _("They said they'd give it back by %(t)s") % {"t": _when(p.at)}, ""))
        elif p:
            notes.append(("info", _("They said they'll give it back %(t)s") % {"t": _when(p.at)}, ""))
        sent = max(filter(None, (merchant_mail.last_sent(m), merchant_text.last_sent(m))), default=None)
        if sent and sent >= (today - timedelta(days=3)).isoformat():
            notes.append(("muted", _("The app sent them a reminder on %(d)s") % {"d": _day(sent)}, ""))
        n = _nudge(request, r)
        yield Row("merchant", m, r.owed, r.owed, r.needed_by, late=(r.days is not None and r.days < 0) or bool(p and p.over),
                  soon=r.days is not None and 0 <= r.days <= SOON, waiting=bool(p and not p.over), time_url=f"{url}#reminders", said=p, message=nudges.Message(n["text"], m.phone), open_url=url,
                  back_url=f"{reverse('card_return_new')}?merchant={m.pk}", phone_url=reverse("card_merchant_edit", args=[m.pk]), notes=notes, today=today)


def _family(user, today):
    from apps.cards import watch

    for o in watch.owing(user, today):
        a, p = o.addon, o.said
        url = f"{reverse('card_addon_statement', args=[a.pk])}?month={o.oldest:%Y-%m}"
        end = (o.oldest.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)          # the last day of the oldest month
        yield Row("family", a, o.ask, o.total, p.day if p else end, late=p.over if p else True, soon=bool(p and 0 <= p.days <= SOON), said=p, waiting=bool(p and p.days > 0),
                  promise_url=reverse("people_promise", args=["family", a.pk]), message=nudges.Message(o.text, a.phone), open_url=url,
                  back_url=url + ("#settle-many" if len(o.rows) > 1 else "#settle"), phone_url=reverse("card_addon_edit", args=[a.pk]), today=today)


def _when(at):
    return date_format(timezone.localtime(at), "j M, g:i A")


def _day(iso):
    from datetime import date

    return date_format(date.fromisoformat(iso), "j M")


def everyone(request, lang=None):
    """[Row]: everyone who owes you. Not reminded today first; then the latest, the soonest, those with no day; the most money first.
    The messages are written in `lang`, everything else in the app's language."""
    today, user = timezone.localdate(), request.user
    own = translation.get_language()
    rows = [*_debtors(user, today), *_merchants(request, today), *_family(user, today)]
    if lang and lang != own:
        with translation.override(lang):
            words = {(r.kind, r.person.pk): r.message for r in (*_debtors(user, today), *_merchants(request, today), *_family(user, today))}
        for r in rows:
            r.message = words.get((r.kind, r.person.pk), r.message)
    return sorted(rows, key=lambda r: (r.done, r.waiting and not r.late, not r.late, r.day is None, r.day or today, -r.amount, r.person.name.lower()))


@login_required
def remind_view(request):
    lang = nudges.language(request)
    rows = everyone(request, lang)
    sets = {"late": [r for r in rows if r.late], "soon": [r for r in rows if r.soon and not r.late and not r.waiting],
            "said": [r for r in rows if r.waiting and not r.late], "all": rows}
    show = request.GET.get("show", "")
    if show not in sets:
        show = next((k for k in ("late", "soon", "said", "all") if sets[k]), "late")         # the first one with someone in it
    shown = sets[show]
    names = {"late": _("Late"), "soon": _("Due soon"), "said": _("They gave a day"), "all": _("Everyone who owes you")}
    return render(request, "overview/remind.html", {
        "rows": shown, "show": show, "anyone": bool(rows), "total": sum((r.amount for r in shown), ZERO), "done": sum(1 for r in shown if r.done),
        "tabs": [{"key": k, "name": names[k], "n": len(v), "on": k == show} for k, v in sets.items() if v or k == show],
        "lang": lang, "languages": nudges.LANGUAGES, "farm": _farm(request),
    })


def _farm(request):
    """Whether this person can do the farm's own round."""
    from apps.business.core.access import BUSINESS, active_membership, can, has_dashboard

    return has_dashboard(request.user, BUSINESS) and can(active_membership(request), "view_finance")


def _model(kind):
    from apps.cards.models import AddonCard, Merchant
    from apps.debtors.models import Debtor

    return {"debtor": (Debtor, "user"), "merchant": (Merchant, "user"), "family": (AddonCard, "card__user")}.get(kind)


def _person(request, kind, pk):
    model = _model(kind)
    if model is None:
        raise Http404
    model, owner = model
    return get_object_or_404(model, pk=pk, **{owner: request.user})


@login_required
@require_POST
def reminded_view(request, kind, pk):
    """Asked in the background when a reminder is opened: it's kept on their record, with how it was sent. `off`: it wasn't sent after all."""
    person = _person(request, kind, pk)
    if request.POST.get("off"):
        contact.not_sent(person)
    else:
        contact.remind(person, request.POST.get("how", ""))
    return HttpResponse(status=204)


def _open_amount(kind, person, today):
    """(what's open with them, what the promise is about unless they say another amount)."""
    if kind == "family":
        from apps.cards import watch

        late = sum((left for _m, left in watch.unsettled(person, today)), ZERO)
        left = max(watch.owed_by(person, today), late) if person.pays_back else ZERO
        return left, late or left
    left = person.remaining
    return left, nudges.part_due(person, left)


@login_required
@require_POST
def promise_view(request, kind, pk):
    """Someone said which day they'll pay ("debtor", "family"), or you told someone which day you will ("creditor", "shop").
    `off`: that no longer counts."""
    from datetime import date

    from apps.core.ledger_views import safe_next
    from apps.core.templatetags.ui import money

    k = promises.KINDS.get(kind)
    if k is None:
        raise Http404
    p = get_object_or_404(k.model, pk=pk, **{k.owner: request.user})
    back, today = redirect(safe_next(request, reverse(k.page, args=[p.pk]))), timezone.localdate()

    def now(person, day=None):
        return promises.open_now(kind, person, day)

    if request.POST.get("off"):
        if now(p, today):
            contact.no_day(p, now, today)
            messages.success(request, _("Taken off: you have no day given to %(name)s now.") % {"name": p.name} if k.mine else
                             _("Taken off: %(name)s has no day given now.") % {"name": p.name})
        return back
    left, ask = _open_amount(kind, p, today)
    if left <= 0:
        messages.info(request, _("You don't owe %(name)s anything now.") % {"name": p.name} if k.mine else
                      _("%(name)s doesn't owe you anything now.") % {"name": p.name})
        return back
    try:
        day = date.fromisoformat(request.POST.get("other" if "pick" in request.POST else "day", ""))
    except ValueError:
        messages.error(request, _("Pick the day you'll pay.") if k.mine else _("Pick the day they said."))
        return back
    if day < today or day > today + timedelta(days=366 * 3):
        messages.error(request, _("Pick a day from today on."))
        return back
    try:
        amount = Decimal((request.POST.get("amount") or "").replace(",", "").strip() or ask)
    except InvalidOperation:
        amount = Decimal(0)
    if not amount.is_finite() or amount <= 0:
        messages.error(request, _("The amount has to be more than 0."))
        return back
    amount = min(amount, left).quantize(Decimal("0.01"))
    p.contacts.create(what=What.PROMISED, day=day, amount=amount)
    words = {"name": p.name, "amount": money(amount), "day": date_format(day, "l, j F")}
    if k.mine:
        text = _("Noted: you pay %(name)s %(amount)s today.") if day == today else _("Noted: you pay %(name)s %(amount)s on %(day)s. You'll be reminded before it.")
    else:
        text = _("Noted: %(name)s pays %(amount)s today.") if day == today else _("Noted: %(name)s pays %(amount)s on %(day)s. You'll be told that day.")
    messages.success(request, text % words)
    return back


@login_required
@require_POST
def contact_delete_view(request, kind, pk):
    """Take one line out of "Reminders and payments" (a payment is changed in its own list)."""
    from apps.core.ledger_views import safe_next
    from apps.household.models import HouseholdMember

    if kind == "member":
        model, owner = HouseholdMember, "user"
    elif kind in promises.KINDS:
        model, owner = promises.KINDS[kind].model, promises.KINDS[kind].owner
    elif _model(kind):
        model, owner = _model(kind)
    else:
        raise Http404
    row = get_object_or_404(model._meta.get_field("contacts").related_model, pk=pk, **{f"person__{owner}": request.user})
    person, day = row.person, row.date
    if row.what == What.REMINDED:                      # one line on the page is one day, however many ways it was sent
        person.contacts.filter(what=What.REMINDED, date=day).delete()
        contact.recount(person)
    else:
        row.delete()
    messages.success(request, _("Taken out."))
    return redirect(safe_next(request, "/"))
