"""A slip for one entry with a creditor, a debtor or a shop: who gave whom how much, in figures and in words, and what's left after it.

The page (/slip/<creditor|debtor|shop>/<entry>/) shows the slip, a ready message with the same facts for WhatsApp or SMS, and the slip as
a PDF: a Report of two columns with `look="slip"`, so the person's own text, colour, paper and signature are on it (core/filelook.py).
Reached from ⋮ beside the entry. Nothing is kept: it's made from the entry each time."""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from . import inwords, mywords, nudges
from .exports import Col, Report, Style, respond, wanted
from .numerals import Said
from .ledger_views import running_balances
from .templatetags.ui import money

KINDS = ("creditor", "debtor", "shop")


def _side(kind):
    from . import party_list

    return {"creditor": party_list.creditors, "debtor": party_list.debtors, "shop": party_list.shops}[kind]()


def _entries(kind):
    """The model of one entry of this kind."""
    return _side(kind).model.transactions.rel.related_model


def newest(user):
    """([kind, entry's pk], {}) of the newest entry of any kind (to show the setup on), or None."""
    found = [(t.date, t.created_at, kind, t.pk) for kind in KINDS
             if (t := _entries(kind).objects.filter(**{f"{kind}__user": user}).order_by("-date", "-created_at").first())]
    return ([max(found)[2], max(found)[3]], {}) if found else None


def _words(kind, out):
    """(the slip's name, what stands before the person's name) for what happened."""
    return {
        ("creditor", True): (_("Money receipt"), _("Received from")),
        ("creditor", False): (_("Payment slip"), _("Paid to")),
        ("debtor", True): (_("Payment slip"), _("Given to")),
        ("debtor", False): (_("Money receipt"), _("Received from")),
        ("shop", True): (_("Bought on credit"), _("Bought from")),
        ("shop", False): (_("Payment slip"), _("Paid to")),
    }[kind, out]


def message(kind, out, person, tx, left, lang):
    """The same facts, in words to send."""
    with translation.override(lang):
        own = mywords.text_for(person, "got" if (kind == "debtor") != out else "gave", name=nudges.name_for(person), amount=money(tx.amount),
                               date=date_format(tx.date, "j F Y"), left=money(left) if left > 0 else "") if kind != "shop" or not out else ""
        if own:
            return nudges.Message(own, person.phone)
        said = {
            ("creditor", True): _("Hello %(name)s, I received %(amount)s from you on %(date)s."),
            ("creditor", False): _("Hello %(name)s, I paid you %(amount)s on %(date)s."),
            ("debtor", True): _("Hello %(name)s, I gave you %(amount)s on %(date)s."),
            ("debtor", False): _("Hello %(name)s, I received %(amount)s from you on %(date)s."),
            ("shop", True): _("Hello %(name)s, I bought %(amount)s on credit on %(date)s."),
            ("shop", False): _("Hello %(name)s, I paid you %(amount)s on %(date)s."),
        }[kind, out] % {"name": nudges.name_for(person), "amount": money(tx.amount), "date": date_format(tx.date, "j F Y")}
        if left > 0:
            said += " " + (_("After this %(left)s is left for you to pay.") if kind == "debtor" else _("After this I still owe you %(left)s.")) % {"left": money(left)}
        elif left == 0:
            said += " " + _("After this nothing is left between us.")
        return nudges.Message(said + " " + _("Thank you!"), person.phone)


@login_required
def slip_view(request, kind, pk):
    if kind not in KINDS:
        raise Http404
    side = _side(kind)
    tx = get_object_or_404(_entries(kind).objects.select_related(kind, "wallet"), pk=pk, let_go=False, **{f"{kind}__user": request.user})      # (a slip is for money handed over)
    person, out = getattr(tx, kind), tx.transaction_type == side.out_type
    left = running_balances(person.transactions.all(), side.out_type).get(tx.pk, 0)
    title, before = _words(kind, out)
    number = f"{kind[0].upper()}-{tx.pk:05d}"
    who = person.name + (f" ({person.name_bn})" if person.name_bn else "")
    after = _("Paid too much") if left < 0 else _("Left after this")
    lines = [(_("Slip number"), number), (_("Date"), Said(date_format(tx.date, "j F Y"))), (before, who), *([(_("Phone"), person.phone)] if person.phone else []),
             (_("Amount"), Said(money(tx.amount))), (_("In words"), inwords.taka(tx.amount)), *([(_("Wallet"), tx.wallet.name)] if tx.wallet_id else []),
             *([(_("Note"), tx.note.strip())] if (tx.note or "").strip() else []), (after, Said(money(abs(left))))]
    me = request.user.get_full_name() or request.user.username
    if wanted(request):
        report = Report(
            title=title, filename=f"slip-{number}-{person.name}", subtitle=f"{before}: {who}", columns=[Col(_("What"), "text", 1.3, key="what"), Col(_("Details"), "note", 3, key="details")],
            rows=[list(line) for line in lines], summary=[(_("Amount"), money(tx.amount), "good"), (after, money(abs(left)), None)], filters=None, prepared_for=me, look="slip", style=Style(upright=True),
            words={"person": who, "phone": person.phone or "", "total": money(tx.amount), "left": money(abs(left)), "left_words": inwords.taka(left)}, typed=[who, person.name])
        return respond(report, wanted(request), request)
    lang = nudges.language(request, person)
    return render(request, "core/slip.html", {
        "kind": kind, "tx": tx, "person": person, "title": title, "lines": lines, "number": number, "me": me, "message": message(kind, out, person, tx, left, lang),
        "lang": lang, "languages": nudges.LANGUAGES, "back": reverse(side.urls["detail"], args=[person.pk]), "edit": reverse(side.urls["edit"], args=[person.pk]),
        "file_url": reverse("slip", args=[kind, tx.pk])})
