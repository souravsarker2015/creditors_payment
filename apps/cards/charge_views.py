"""The page of charges: what each bank takes to send money to each wallet, and what each wallet takes to send it on."""
from collections import OrderedDict
from datetime import date, timedelta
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

from apps.core import serials
from apps.core.nav import back_to
from apps.core.templatetags.ui import money
from apps.trash.undo import delete_with_undo
from apps.wallets.models import Wallet, WalletKind

from . import charge_check as cc
from . import charges as ch
from . import fee_sms, guard
from . import review as rv
from . import services as sv
from . import ways
from .forms import MoveFeeForm
from .models import Card, CardBank, CardNetwork, ChargeCheck, EntryKind, MfsLink, MoveFee, MoveWay

OUT_WAYS = (MoveWay.BILL, MoveWay.DEBIT, MoveWay.BANK)
OUT_ICONS = {MoveWay.BILL: "cards", MoveWay.DEBIT: "wallet", MoveWay.BANK: "bank"}


def _wallets(user):
    return sorted(Wallet.objects.filter(user=user, kind=WalletKind.MOBILE, is_active=True), key=lambda w: (*serials.order_key(w), w.name.lower()))     # bKash isn't after Upay


def _banks(user):
    """The banks of the cards in use: [(bank or None, [card…])], cards with no bank last."""
    out = OrderedDict()
    for c in Card.objects.filter(user=user, is_active=True, close_asked__isnull=True).select_related("bank").order_by("bank__name", "name"):
        out.setdefault(c.bank_id, (c.bank, []))[1].append(c)
    return sorted(out.values(), key=lambda b: (b[0] is None, b[0].name.lower() if b[0] else ""))


def _types(cards):
    """The kinds of card among these (Visa, Amex…), by name."""
    return sorted({c.network for c in cards if c.network_id}, key=lambda n: n.name.lower())


def _soon():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().offer_end_days


def _apart(book, r, day, soon):
    """A charge set apart — for one bank, one type of card, or both — as a chip, with its figures for the page's sums."""
    return {"bank": r.bank_id or 0, "type": r.network_id or 0, "wallet": r.wallet, "key": f"{r.way}-{r.bank_id or 0}-{r.wallet_id}-{r.network_id or 0}",
            "name": " ".join(str(x) for x in (r.bank, r.network) if x is not None), "kind": str(r.network or ""),
            "words": ch.Charge(r.rate, "rule", r, r.allowed).text(day), "note": ch.Charge(r.rate, "rule", r, r.allowed).offer_note(day, soon),
            "url": ch.edit_url(r.wallet, r.way, r.bank_id, r.network_id),
            "js": book.js(r.wallet, r.way, bank_id=r.bank_id, network_id=r.network_id, day=day)}


def _square(book, wallet, way, bank_id, day, icon="", soon=1):
    charge = book.charge(wallet, way, bank_id=bank_id)
    return {"wallet": wallet, "way": way, "bank": bank_id or 0, "charge": charge, "text": "" if charge.text(day) == _("Free") else charge.text(day), "note": charge.offer_note(day, soon), "icon": icon,
            "key": f"{way}-{bank_id or 0}-{wallet.pk}", "url": ch.edit_url(wallet, way, bank_id), "label": MoveWay(way).label,
            "js": book.js(wallet, way, bank_id=bank_id, day=day)}


@login_required
def charges_view(request):
    user, today = request.user, timezone.localdate()
    wallets, banks = _wallets(user), _banks(user)
    if request.method == "POST":
        return _save_all(request, wallets, banks)
    book, soon = ch.Book(user), _soon()
    apart = [_apart(book, r, today, soon) | {"way": r.way} for r in book.rules.values() if r.bank_id or r.network_id]
    takes, sources = [], []
    for b, cards in banks:
        bid, types = b.pk if b else 0, _types(cards)
        mine = [a for a in apart if a["way"] == MoveWay.IN and a["type"] and a["bank"] == bid]
        have = {(a["type"], a["wallet"].pk) for a in mine}
        takes.append({"bank": b, "id": bid, "name": b.name if b else _("Cards with no bank"), "cards": cards, "face": cards[0].color,
                      "squares": [_square(book, w, MoveWay.IN, bid or None, today, soon=soon) for w in wallets], "apart": mine,
                      "more": [{"name": f"{t.name} → {w.name}", "url": ch.edit_url(w, MoveWay.IN, bid, t.pk)}
                               for t in types for w in wallets if (t.pk, w.pk) not in have] if len(types) > 1 or mine else [],
                      "types": ", ".join(t.name for t in types)})
        sources.append({"bank": bid, "name": takes[-1]["name"], "keys": {str(w.pk): f"in-{bid}-{w.pk}" for w in wallets}})
        for t in {a["type"] for a in mine}:                 # a type with its own charge: its own line in the whole round
            own = [a for a in mine if a["type"] == t]
            sources.append({"bank": bid, "name": own[0]["name"], "keys": {str(a["wallet"].pk): a["key"] for a in own}})
    lims, types = ch.limits(user, today), _types([c for _b, cards in banks for c in cards])
    sends = []
    for w in wallets:
        mine = [a for a in apart if a["way"] == MoveWay.BILL and a["wallet"].pk == w.pk]
        done = {(a["bank"], a["type"]) for a in mine}
        sends.append({"wallet": w, "squares": [_square(book, w, way, None, today, OUT_ICONS[way], soon) for way in OUT_WAYS], "apart": mine,
                      "more": [{"name": b.name, "url": ch.edit_url(w, MoveWay.BILL, b.pk)} for b, _cards in banks if b and (b.pk, 0) not in done]
                      + ([{"name": t.name, "url": ch.edit_url(w, MoveWay.BILL, None, t.pk)} for t in types if (0, t.pk) not in done] if len(types) > 1 else []),
                      "limits": lims.get(w.pk)})
    every = [s for t in takes for s in t["squares"]] + [s for x in sends for s in x["squares"]]
    unknown = sum(1 for s in every if not s["charge"].known and s["charge"].allowed)
    merchants = [{"name": r.merchant.name, "rate": float(sv.merchant_rate(r.merchant))}
                 for r in sv.merchant_rows(user, today) if r.merchant.is_active]
    year = ch.paid(user, today.replace(month=1, day=1), today, book)
    amount = _amount(request.GET.get("amount"))
    return render(request, "cards/charges.html", {
        "check_left": last.left if (last := cc.waiting(user, today)) else 0,
        "takes": takes, "sends": sends, "wallets": wallets, "unknown": unknown, "total": len(every), "today": today, "year": year,
        "filling": request.GET.get("fill") == "1" or (bool(every) and unknown == len(every) and not apart),
        "guide": {"amount": amount or "10000", "today": today.isoformat(), "charges": {s["key"]: s["js"] for s in every + apart},
                  "sources": sources, "wallets": [{"id": w.pk, "name": w.name} for w in wallets],
                  "apart": {str(x["wallet"].pk): [{"key": a["key"], "bank": a["bank"], "name": a["name"]} for a in x["apart"]] for x in sends},
                  "merchants": [m for m in merchants if m["rate"] > 0]},
    })


@login_required
def charge_check_view(request):
    """A month's check: what each bank and wallet really took, against the records and the saved charges (charge_check.py)."""
    user, today = request.user, timezone.localdate()
    start = cc.month_of(request.POST.get("month") or request.GET.get("month"), today)
    m = cc.month(user, start)
    if request.method == "POST":
        return _check_post(request, m)
    this, prev = today.replace(day=1), (start - timedelta(days=1)).replace(day=1)
    return render(request, "cards/charge_check.html", {
        "m": m, "today": today, "running": start == this, "prev": prev if cc.month_of(f"{prev:%Y-%m}", today) == prev else None,
        "next": cc.after(start) if start < this else None})


def _check_post(request, m):
    p, back = request.POST, reverse("card_charge_check") + f"?month={m.start:%Y-%m}"
    action = p.get("action")
    if action == "all":
        todo = [x for x in m.lines if not x.check]
        for x in todo:
            cc.answer(request.user, m.start, x, x.recorded)
        if todo:
            messages.success(request, ngettext("%(n)s marked as right.", "%(n)s marked as right.", len(todo)) % {"n": len(todo)})
        return redirect(back)
    line = next((x for x in m.lines if x.key == p.get("line")), None)
    if line is None:
        messages.error(request, _("That line isn't there any more. Look at the list again."))
        return redirect(back)
    back += f"#l-{line.key}"
    if action == "clear":
        ChargeCheck.objects.filter(pk=line.check.pk if line.check else None).delete()
    elif action == "match":
        cc.answer(request.user, m.start, line, line.recorded)
    elif action == "took":
        took = _taka(p.get("took"))
        if took is None:
            messages.error(request, _("Enter an amount in taka, like 450. 0 if they took nothing."))
        elif took > line.moved:
            messages.error(request, _("That's more than the %(a)s that moved. Put in only the charge.") % {"a": money(line.moved)})
        else:
            cc.answer(request.user, m.start, line, took)
            if line.state == "ok":
                messages.success(request, _("It matches."))
    elif action == "fix" and line.took is not None:
        cards = {x.obj.card for x in line.moves if getattr(x.obj, "kind", "") == EntryKind.CASH}      # its charge is on the card
        try:
            with guard.within(cards, min(x.obj.date for x in line.moves)):
                n = cc.correct(line)
        except guard.OverLimit as err:
            messages.error(request, _("The records weren't changed.") + " " + str(err))
        else:
            messages.success(request, ngettext("Done: %(n)s record now says what they really took.", "Done: %(n)s records now say what they really took.", n) % {"n": n})
    elif action == "rate":
        rule = cc.new_rate(request.user, line)
        if rule is None:
            return redirect(line.edit_url)
        messages.success(request, _("Saved: %(name)s · %(charge)s.") % {"name": line.title, "charge": ch.pct(rule.rate)} + " " + _("Every payment counts with it from now on."))
    return redirect(back)


@login_required
def charge_sms_view(request):
    """The check filled in from a month of wallet and bank SMS (fee_sms.py): paste, look it over, save. The text isn't kept."""
    user, today, p = request.user, timezone.localdate(), request.POST
    start, found = cc.month_of(p.get("month") or request.GET.get("month"), today), None
    here = reverse("card_charge_sms") + f"?month={start:%Y-%m}"
    if request.method == "POST" and p.get("action") == "save":
        try:
            fees = fee_sms.posted(p)
            done = fee_sms.save(user, fees, {cc.month_of(m, today) for m in p.getlist("months")}, today)
        except ValueError:
            messages.error(request, _("One of the charges wasn't an amount. Nothing was saved: paste the messages again."))
            return redirect(here)
        except guard.OverLimit as err:
            messages.error(request, _("The records weren't changed.") + " " + str(err))
            return redirect(here)
        if done.bad:
            messages.error(request, _("A charge of more than the %(a)s that moved can't be right. Nothing was saved.") % {"a": money(done.bad.amount)})
            return redirect(here)
        if not done.checked:
            messages.info(request, _("Nothing was ticked, so nothing was saved."))
            return redirect(here)
        text = ngettext("%(n)s record looked at", "%(n)s records looked at", done.checked) % {"n": done.checked}
        text += ", " + (ngettext("%(n)s charge put right.", "%(n)s charges put right.", done.changed) % {"n": done.changed} if done.changed else _("and every charge was right."))
        if done.lines:
            text += " " + ngettext("%(n)s line of the check is filled in.", "%(n)s lines of the check are filled in.", len(done.lines)) % {"n": len(done.lines)}
        messages.success(request, text)
        return redirect(reverse("card_charge_check") + f"?month={done.month:%Y-%m}")
    if request.method == "POST":
        found = fee_sms.find(user, p.get("sms", ""), start, today)
    return render(request, "cards/charge_sms.html", {
        "start": start, "today": today, "found": found, "months": sorted({r.month for r in found.rows}) if found else [],
        "back": reverse("card_charge_check") + f"?month={start:%Y-%m}"})


@login_required
def ways_view(request):
    """What each way of moving money cost in a year, side by side (ways.py)."""
    today = timezone.localdate()
    years = rv.years(request.user, today)
    raw = request.GET.get("year", "")
    v = ways.year(request.user, int(raw) if raw.isdecimal() and int(raw) in years else rv.first_shown(years, today), today)
    months = v.months
    for m in months:
        m.day = date(v.year, m.n, 1)
    return render(request, "cards/ways.html", {
        "v": v, "months": months, "years": years, "back": back_to(request, request.GET.get("next"), reverse("card_charges")),
        "at": max((m.n for m in months if m.total), default=today.month if v.year == today.year else 12)})


def _taka(raw):
    """An amount typed in, 0 too; None if it isn't one."""
    try:
        v = Decimal((raw or "").replace(",", "").replace("৳", "").strip())
    except InvalidOperation:
        return None
    return ch.q(v) if v.is_finite() and 0 <= v < 10 ** 9 else None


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


def _title(wallet, way, bank, network=None):
    names = {"bank": " ".join(x.name for x in (bank, network) if x), "wallet": wallet.name}
    bank = names["bank"]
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
    raw = request.GET.get("type", "")
    kind = get_object_or_404(CardNetwork, pk=raw, user=user) if raw.isdigit() and way in ch.BY_BANK else None
    rule = MoveFee.objects.filter(user=user, wallet=w, way=way, bank=bank, network=kind).first()
    book = ch.Book(user)
    now = book.charge(w, way, bank_id=bank.pk if bank else None, network_id=kind.pk if kind else None)
    others = _also(user, w, way, bank, kind)
    title = _title(w, way, bank, kind)
    initial = {} if rule else {"rate": now.rate if now.known else None, "allowed": now.allowed}
    form = MoveFeeForm(request.POST or None, instance=rule or MoveFee(user=user, wallet=w, way=way, bank=bank, network=kind), way=way, initial=initial,
                       also=[(o["key"], o["name"]) for o in others])
    back = back_to(request, request.POST.get("next") or request.GET.get("next"), reverse("card_charges"))
    if request.method == "POST" and form.is_valid():
        rule = form.save()
        ch.mirror(rule)
        same = [o for o in others if o["key"] in form.cleaned_data["also"]]
        for o in same:
            _copy(rule, o)
        messages.success(request, _("Saved: %(name)s · %(charge)s.") % {
            "name": title, "charge": ch.Charge(rule.rate, "rule", rule, rule.allowed).text(today)}
            + (" " + ngettext("The same for %(n)s more.", "The same for %(n)s more.", len(same)) % {"n": len(same)} if same else ""))
        return redirect(back)
    data = {n: str(form[n].value() if form[n].value() is not None else "") for n in MoveFeeForm.BOX}
    from_until = [form[n].value() for n in ("offer_from", "offer_until")]
    return render(request, "cards/charge_form.html", {
        "form": form, "w": w, "way": way, "bank": bank, "kind": kind, "rule": rule, "now": now, "title": title, "back": back,
        "others": others, "picked": request.POST.getlist("also"),
        "more_open": any(data[n] for n in ("fixed", "minimum", "maximum", "cap_upto", "free_upto", "vat")) or any(form.errors.get(n) for n in MoveFeeForm.BOX[1:7]),
        "offer_open": bool(data["offer_rate"] or any(from_until)) or any(form.errors.get(n) for n in ("offer_rate", "offer_from", "offer_until")),
        "guide": {"c": data, "allowed": bool(form["allowed"].value()), "today": today.isoformat(),
                  "used": float(book.moved(w, way, now, bank.pk if bank else None).get(today.strftime("%Y-%m"), 0))},
    })


def _also(user, wallet, way, bank, kind=None):
    """Where else the same charge may hold: the bank's other wallets and other banks' cards, or the wallet's other ways."""
    out = []
    if kind is not None:
        out += [{"key": f"w{w.pk}", "name": _title(w, way, bank, kind), "wallet": w, "way": way, "bank": bank, "kind": kind} for w in _wallets(user) if w.pk != wallet.pk]
    elif way == MoveWay.IN:
        out += [{"key": f"w{w.pk}", "name": _title(w, way, bank), "wallet": w, "way": way, "bank": bank} for w in _wallets(user) if w.pk != wallet.pk]
        out += [{"key": f"b{b.pk if b else 0}", "name": _title(wallet, way, b), "wallet": wallet, "way": way, "bank": b}
                for b, _cards in _banks(user) if (b.pk if b else None) != (bank.pk if bank else None)]
    elif bank is None:
        out += [{"key": f"o{v}", "name": _title(wallet, v, None), "wallet": wallet, "way": v, "bank": None} for v in OUT_WAYS if v != way]
    return out


def _copy(rule, to):
    where = {"user": rule.user, "wallet": to["wallet"], "way": to["way"], "bank": to["bank"], "network": to.get("kind")}
    twin = MoveFee.objects.filter(**where).first() or MoveFee(**where)
    for name in MoveFeeForm.Meta.fields:
        if name != "interest_now" or to["way"] == MoveWay.IN:
            setattr(twin, name, getattr(rule, name))
    twin.save()
    ch.mirror(twin)


@login_required
@require_POST
def charge_clear_view(request, pk):
    """Forget a saved charge: this bank goes back to the charge for every other card, or to "not set"."""
    rule = get_object_or_404(MoveFee.objects.select_related("wallet", "bank", "network"), pk=pk, user=request.user)
    title = _title(rule.wallet, rule.way, rule.bank, rule.network)
    delete_with_undo(request, rule, _("Charge removed: %(name)s.") % {"name": title}, label=title, back_url=reverse("card_charges"))
    return redirect("card_charges")
