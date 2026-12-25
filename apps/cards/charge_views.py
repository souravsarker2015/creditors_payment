"""The page of charges: what each bank takes to send money to each wallet, and what each wallet takes to send it on."""
from collections import OrderedDict
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.decorators.http import require_POST

from apps.core.nav import back_to
from apps.trash.undo import delete_with_undo
from apps.wallets.models import Wallet, WalletKind

from . import charges as ch
from . import services as sv
from .forms import MoveFeeForm
from .models import Card, CardBank, MoveFee, MoveWay

OUT_WAYS = (MoveWay.BILL, MoveWay.DEBIT, MoveWay.BANK)
OUT_ICONS = {MoveWay.BILL: "cards", MoveWay.DEBIT: "wallet", MoveWay.BANK: "bank"}


def _wallets(user):
    return sorted(Wallet.objects.filter(user=user, kind=WalletKind.MOBILE, is_active=True), key=lambda w: w.name.lower())     # bKash isn't after Upay


def _banks(user):
    """The banks of the cards in use: [(bank or None, [card…])], cards with no bank last."""
    out = OrderedDict()
    for c in Card.objects.filter(user=user, is_active=True, close_asked__isnull=True).select_related("bank").order_by("bank__name", "name"):
        out.setdefault(c.bank_id, (c.bank, []))[1].append(c)
    return sorted(out.values(), key=lambda b: (b[0] is None, b[0].name.lower() if b[0] else ""))


def _square(book, wallet, way, bank_id, day, icon=""):
    charge = book.charge(wallet, way, bank_id=bank_id)
    return {"wallet": wallet, "way": way, "bank": bank_id or 0, "charge": charge, "text": "" if charge.text(day) == _("Free") else charge.text(day), "note": charge.offer_note(day), "icon": icon,
            "key": f"{way}-{bank_id or 0}-{wallet.pk}", "url": ch.edit_url(wallet, way, bank_id), "label": MoveWay(way).label,
            "js": book.js(wallet, way, bank_id=bank_id, day=day)}


@login_required
def charges_view(request):
    user, today = request.user, timezone.localdate()
    wallets, banks = _wallets(user), _banks(user)
    if request.method == "POST":
        return _save_all(request, wallets, banks)
    book = ch.Book(user)
    takes = [{"bank": b, "id": b.pk if b else 0, "name": b.name if b else _("Cards with no bank"), "cards": cards, "face": cards[0].color,
              "squares": [_square(book, w, MoveWay.IN, b.pk if b else None, today) for w in wallets]} for b, cards in banks]
    lims = ch.limits(user, today)
    sends = []
    for w in wallets:
        apart = [_square(book, w, MoveWay.BILL, r.bank_id, today) | {"name": r.bank.name, "words": ch.Charge(r.rate, "rule", r, r.allowed).text(today)}
                 for (wid, way, bank), r in book.rules.items() if wid == w.pk and way == MoveWay.BILL and bank]
        done = {a["bank"] for a in apart}
        sends.append({"wallet": w, "squares": [_square(book, w, way, None, today, OUT_ICONS[way]) for way in OUT_WAYS], "apart": apart,
                      "more": [{"name": b.name, "url": ch.edit_url(w, MoveWay.BILL, b.pk)} for b, _cards in banks if b and b.pk not in done],
                      "limits": lims.get(w.pk)})
    every = [s for t in takes for s in t["squares"]] + [s for x in sends for s in x["squares"]]
    unknown = sum(1 for s in every if not s["charge"].known and s["charge"].allowed)
    merchants = [{"name": r.merchant.name, "rate": float(sv.last_merchant_rate(r.merchant) or r.merchant.fee_rate or 0)}
                 for r in sv.merchant_rows(user, today) if r.merchant.is_active]
    year = ch.paid(user, today.replace(month=1, day=1), today, book)
    amount = _amount(request.GET.get("amount"))
    return render(request, "cards/charges.html", {
        "takes": takes, "sends": sends, "wallets": wallets, "unknown": unknown, "total": len(every), "today": today, "year": year,
        "filling": request.GET.get("fill") == "1" or (bool(every) and unknown == len(every)),
        "guide": {"amount": amount or "10000", "today": today.isoformat(), "charges": {s["key"]: s["js"] for s in every + [a for x in sends for a in x["apart"]]},
                  "banks": [{"id": t["id"], "name": t["name"]} for t in takes], "wallets": [{"id": w.pk, "name": w.name} for w in wallets],
                  "apart": {str(x["wallet"].pk): [{"key": a["key"], "bank": a["bank"], "name": a["name"]} for a in x["apart"]] for x in sends},
                  "merchants": [m for m in merchants if m["rate"] > 0]},
    })


def _amount(raw):
    try:
        v = Decimal((raw or "").replace(",", ""))
    except InvalidOperation:
        return ""
    return format(v.normalize(), "f") if v.is_finite() and 0 < v < 10 ** 9 else ""


def _save_all(request, wallets, banks):
    """"Fill them all in": a % in each box. An empty box is left as it was; one with more to it is changed on its own page."""
    book, done, bad = ch.Book(request.user), 0, 0
    todo = [(w, MoveWay.IN, b) for b, _cards in banks for w in wallets] + [(w, way, None) for w in wallets for way in OUT_WAYS]
    for w, way, bank in todo:
        raw = (request.POST.get(f"{way}-{bank.pk if bank else 0}-{w.pk}") or "").strip().rstrip("%").strip()
        if not raw:
            continue
        try:
            rate = Decimal(raw)
            ok = rate.is_finite() and 0 <= rate <= 100
        except InvalidOperation:
            ok = False
        if not ok:
            bad += 1
            continue
        rate, now = ch.q(rate), book.charge(w, way, bank_id=bank.pk if bank else None)
        own = now.source == "rule" and now.rule.bank_id == (bank.pk if bank else None)
        if own and now.rate == rate and now.allowed:
            continue
        if ch.save_rate(request.user, w, way, bank, rate):
            done += 1
    if done:
        messages.success(request, ngettext("%(n)s charge saved.", "%(n)s charges saved.", done) % {"n": done})
    if bad:
        messages.error(request, ngettext("%(n)s box wasn't a number from 0 to 100, and was left as it was.",
                                         "%(n)s boxes weren't a number from 0 to 100, and were left as they were.", bad) % {"n": bad})
    return redirect("card_charges")


def _title(wallet, way, bank):
    names = {"bank": bank.name if bank else "", "wallet": wallet.name}
    if way == MoveWay.IN:
        return (_("%(bank)s card → %(wallet)s") if bank else _("Any other card → %(wallet)s")) % names
    if way == MoveWay.BILL:
        return (_("%(wallet)s → %(bank)s card bill") if bank else _("%(wallet)s → credit card bill")) % names
    return (_("%(wallet)s → debit card") if way == MoveWay.DEBIT else _("%(wallet)s → bank account")) % names


@login_required
def charge_edit_view(request, wallet, way):
    user, today = request.user, timezone.localdate()
    w = get_object_or_404(Wallet, pk=wallet, user=user, kind=WalletKind.MOBILE)
    if way not in MoveWay.values:
        raise Http404
    raw = request.GET.get("bank", "")
    bank = get_object_or_404(CardBank, pk=raw, user=user) if raw.isdigit() and way in ch.BY_BANK else None
    rule = MoveFee.objects.filter(user=user, wallet=w, way=way, bank=bank).first()
    book = ch.Book(user)
    now = book.charge(w, way, bank_id=bank.pk if bank else None)
    others = _also(user, w, way, bank)
    initial = {} if rule else {"rate": now.rate if now.known else None, "allowed": now.allowed}
    form = MoveFeeForm(request.POST or None, instance=rule or MoveFee(user=user, wallet=w, way=way, bank=bank), way=way, initial=initial,
                       also=[(o["key"], o["name"]) for o in others])
    back = back_to(request, request.POST.get("next") or request.GET.get("next"), reverse("card_charges"))
    if request.method == "POST" and form.is_valid():
        rule = form.save()
        ch.mirror(rule)
        same = [o for o in others if o["key"] in form.cleaned_data["also"]]
        for o in same:
            _copy(rule, o)
        messages.success(request, _("Saved: %(name)s · %(charge)s.") % {
            "name": _title(w, way, bank), "charge": ch.Charge(rule.rate, "rule", rule, rule.allowed).text(today)}
            + (" " + ngettext("The same for %(n)s more.", "The same for %(n)s more.", len(same)) % {"n": len(same)} if same else ""))
        return redirect(back)
    data = {n: str(form[n].value() if form[n].value() is not None else "") for n in MoveFeeForm.BOX}
    from_until = [form[n].value() for n in ("offer_from", "offer_until")]
    return render(request, "cards/charge_form.html", {
        "form": form, "w": w, "way": way, "bank": bank, "rule": rule, "now": now, "title": _title(w, way, bank), "back": back,
        "others": others, "picked": request.POST.getlist("also"),
        "more_open": any(data[n] for n in ("fixed", "minimum", "maximum", "cap_upto", "free_upto", "vat")) or any(form.errors.get(n) for n in MoveFeeForm.BOX[1:7]),
        "offer_open": bool(data["offer_rate"] or any(from_until)) or any(form.errors.get(n) for n in ("offer_rate", "offer_from", "offer_until")),
        "guide": {"c": data, "allowed": bool(form["allowed"].value()), "today": today.isoformat(),
                  "used": float(book.moved(w, way, now, bank.pk if bank else None).get(today.strftime("%Y-%m"), 0))},
    })


def _also(user, wallet, way, bank):
    """Where else the same charge may hold: the bank's other wallets and other banks' cards, or the wallet's other ways."""
    out = []
    if way == MoveWay.IN:
        out += [{"key": f"w{w.pk}", "name": _title(w, way, bank), "wallet": w, "way": way, "bank": bank} for w in _wallets(user) if w.pk != wallet.pk]
        out += [{"key": f"b{b.pk if b else 0}", "name": _title(wallet, way, b), "wallet": wallet, "way": way, "bank": b}
                for b, _cards in _banks(user) if (b.pk if b else None) != (bank.pk if bank else None)]
    elif bank is None:
        out += [{"key": f"o{v}", "name": _title(wallet, v, None), "wallet": wallet, "way": v, "bank": None} for v in OUT_WAYS if v != way]
    return out


def _copy(rule, to):
    twin = MoveFee.objects.filter(user=rule.user, wallet=to["wallet"], way=to["way"], bank=to["bank"]).first() \
        or MoveFee(user=rule.user, wallet=to["wallet"], way=to["way"], bank=to["bank"])
    for name in MoveFeeForm.Meta.fields:
        if name != "interest_now" or to["way"] == MoveWay.IN:
            setattr(twin, name, getattr(rule, name))
    twin.save()
    ch.mirror(twin)


@login_required
@require_POST
def charge_clear_view(request, pk):
    """Forget a saved charge: this bank goes back to the charge for every other card, or to "not set"."""
    rule = get_object_or_404(MoveFee.objects.select_related("wallet", "bank"), pk=pk, user=request.user)
    title = _title(rule.wallet, rule.way, rule.bank)
    delete_with_undo(request, rule, _("Charge removed: %(name)s.") % {"name": title}, label=title, back_url=reverse("card_charges"))
    return redirect("card_charges")
