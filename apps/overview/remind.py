"""A reminder round (/people/remind/): everyone who owes you, the latest first, each with the message ready.

Three kinds of people hold your money, each kept in its own part of the app: debtors, card merchants, and family members with an
add-on card who pay you back by the month. Here they're one list. One tap opens WhatsApp or SMS with the words typed in — you press
send yourself, from your own number, so it costs what your messages cost — and the day is kept on their record (`reminded_on`), so
the list says "Reminded today", what's left to do goes down, and nobody gets two in a day. Opened but not sent? One tap takes it back.
Those who buy from the farm on baki have their own round there (business/credit).
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core import nudges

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
    from apps.debtors.models import Debtor, Transaction

    zero = Value(0, output_field=DecimalField())
    people = (Debtor.objects.filter(user=user, is_active=True).select_related("plan").annotate(
        out=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.LEND)), zero),
        back=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.RECEIVE)), zero),
    ).annotate(left=F("out") - F("back")).filter(left__gt=0))
    for d in people:
        url, ask = reverse("debtor_detail", args=[d.pk]), nudges.part_due(d, d.left)
        yield Row("debtor", d, ask, d.left, d.due_date, late=bool(d.due_date and d.due_date < today),
                  soon=bool(d.due_date and today <= d.due_date <= today + timedelta(days=SOON)), message=nudges.owes_you(d, ask, d.due_date),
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
                  soon=r.days is not None and 0 <= r.days <= SOON, message=nudges.Message(n["text"], m.phone), open_url=url,
                  back_url=f"{reverse('card_return_new')}?merchant={m.pk}", phone_url=reverse("card_merchant_edit", args=[m.pk]), notes=notes, today=today)


def _family(user, today):
    from apps.cards import watch

    for o in watch.owing(user, today):
        a = o.addon
        url = f"{reverse('card_addon_statement', args=[a.pk])}?month={o.oldest:%Y-%m}"
        end = (o.oldest.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)          # the last day of the oldest month
        yield Row("family", a, o.total, o.total, end, late=True, message=nudges.Message(o.text, a.phone), open_url=url,
                  back_url=url + ("#settle-many" if len(o.rows) > 1 else "#settle"), phone_url=reverse("card_addon_edit", args=[a.pk]), today=today)


def _when(at):
    from django.utils.formats import date_format

    return date_format(timezone.localtime(at), "j M, g:i A")


def _day(iso):
    from datetime import date

    from django.utils.formats import date_format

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
    return sorted(rows, key=lambda r: (r.done, not r.late, r.day is None, r.day or today, -r.amount, r.person.name.lower()))


@login_required
def remind_view(request):
    lang = nudges.language(request)
    rows = everyone(request, lang)
    sets = {"late": [r for r in rows if r.late], "soon": [r for r in rows if r.soon and not r.late], "all": rows}
    show = request.GET.get("show", "")
    if show not in sets:
        show = next((k for k in ("late", "soon", "all") if sets[k]), "late")         # the first one with someone in it
    shown = sets[show]
    names = {"late": _("Late"), "soon": _("Due soon"), "all": _("Everyone who owes you")}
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


@login_required
@require_POST
def reminded_view(request, kind, pk):
    """Asked in the background when a reminder is opened: today is kept on their record. `off`: it wasn't sent after all."""
    model = _model(kind)
    if model is None:
        raise Http404
    model, owner = model
    n = model.objects.filter(pk=pk, **{owner: request.user}).update(reminded_on=None if request.POST.get("off") else timezone.localdate())
    if not n:
        raise Http404
    return HttpResponse(status=204)
