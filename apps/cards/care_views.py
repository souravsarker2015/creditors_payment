"""The pages for a lost card (care.py), for asking the bank for a higher limit (limit_ask.py) and for a new card on offer (new_card.py)."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.nav import back_to
from apps.wallets.models import WalletKind

from . import care
from . import letter as lt
from . import limit_ask as la
from . import new_card as nc
from . import rules
from . import services as sv
from . import statements, views
from .forms import BlockForm, LimitAskForm, LimitRaisedForm, NewCardForm
from .models import Card, CardEntry, EntryKind
from .repeats import next_day

LOOK_BACK = 6                 # the last records to look through after a card is gone
TAKEN = (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT)


def _card(request, pk):
    return get_object_or_404(Card.objects.select_related("bank"), pk=pk, user=request.user)


def _lang(request):
    """The letter's language: ?lang=, else the page's own."""
    return next((v for v in (request.GET.get("lang"), request.LANGUAGE_CODE) if v in dict(lt.LANGS)), "en")


def _in_use(user):
    return list(Card.objects.filter(user=user, is_active=True).select_related("bank"))


# ── Lost or stolen ──

@login_required
def lost_any_view(request):
    """Which one? Every card with its bank's number. Kept on the phone for when there's no internet (core/offline.py)."""
    return render(request, "cards/lost_any.html", {"cards": _in_use(request.user), "bank_back": reverse("card_lost_any")})


def _say(c):
    """What to say on the phone, in both languages."""
    out = []
    for code, label in lt.LANGS:
        with translation.override(code):
            who = {"n": statements._who(c.user), "c": c.name}
            line = _("My name is %(n)s. I've lost my %(c)s credit card, ending %(d)s. Please block it right now.") % {**who, "d": c.last4} if c.last4 \
                else _("My name is %(n)s. I've lost my %(c)s credit card. Please block it right now.") % who
            out.append((code, label, [line, _("Was anything charged on it today? Please tell me each amount."),
                                      _("Please give me the complaint number, and send me a new card. Is there a fee for it?")]))
    return out


def _mobiles(c, today):
    """The mobile banking wallets this card is in: linked, or used to add money within a year."""
    got = {x.wallet_id: x.wallet for x in c.mfs_links.select_related("wallet")}
    for e in CardEntry.objects.filter(card=c, kind=EntryKind.CASH, wallet__kind=WalletKind.MOBILE, date__gt=today - timedelta(days=365)).select_related("wallet"):
        got.setdefault(e.wallet_id, e.wallet)
    return sorted((w for w in got.values() if w.is_active), key=lambda w: w.name)


@login_required
def card_lost_view(request, pk):
    """The card is lost or stolen: what to do, in order. Posted (`action`): blocked at the bank, found again, or the new one came."""
    c, today = _card(request, pk), views._today()
    if request.method == "POST":
        return _lost_post(request, c, today)
    if not c.is_active:
        return redirect("card_detail", pk=c.pk)
    lang, subs = _lang(request), care.subscriptions(c)
    others = [x for x in _in_use(request.user) if x.pk != c.pk and x.usable] if subs else []
    for r in subs:
        r.coming, r.to = next_day(r, today), [x for x in others if not r.usd or x.has_usd]
    subject, text = lt.lost(c, lang, today, c.lost_on)
    new = care.new_number(c, today)
    return render(request, "cards/lost.html", {
        "c": c, "say": _say(c), "say_now": request.LANGUAGE_CODE if request.LANGUAGE_CODE in dict(lt.LANGS) else "en",
        "block_form": None if c.lost_on else BlockForm(initial={"on": today}, card=c),
        "new_card_form": NewCardForm(initial={"on": today, "expiry": c.expiry}, card=c) if c.lost_on else None, "new": new,
        "recent": CardEntry.objects.filter(card=c, kind__in=TAKEN).select_related("merchant", "category").order_by("-date", "-pk")[:LOOK_BACK],
        "wallets": _mobiles(c, today), "subs": subs,
        "tick_key": f"ft-lost-{c.pk}-{c.lost_on or today:%Y%m%d}", "langs": lt.LANGS, "lang": lang, "subject": subject, "text": text,
        "mail_to": c.bank.email if c.bank_id else "", "here": reverse("card_lost", args=[c.pk])})


def _lost_post(request, c, today):
    back = back_to(request, request.POST.get("next"), reverse("card_detail", args=[c.pk]) + "#lost")
    action = request.POST.get("action")
    if action == "pdf" and request.POST.get("text", "").strip():
        return lt.as_pdf(request.POST["text"][:6000], request.POST.get("subject", "")[:200], request.POST.get("lang", "en"), f"lost-card-{c.pk}")
    if action == "found" and care.found(c):
        messages.success(request, _("Good that it turned up. %(card)s is in use again.") % {"card": c})
        views._make_repeats(request, today)
    elif action == "new" and c.lost_on:
        form = NewCardForm(request.POST, card=c)
        if not form.is_valid():
            messages.error(request, views._first_error(form))
            return redirect(back)
        d = form.cleaned_data
        care.replaced(c, d["last4"], d["expiry"], d["on"])
        subs = care.subscriptions(c)
        messages.success(request, _("The new card is in. Everything recorded, the limit and the bills stay as they were.") + (
            " " + ngettext("%(n)s subscription still has the old number — see below.", "%(n)s subscriptions still have the old number — see below.",
                           len(subs)) % {"n": len(subs)} if subs else ""))
        views._make_repeats(request, today)
    elif action == "block" and c.is_active and not c.lost_on:
        form = BlockForm(request.POST, card=c)
        if not form.is_valid():
            messages.error(request, views._first_error(form))
            return redirect("card_lost", pk=c.pk)
        care.block(c, form.cleaned_data["on"])
        messages.success(request, _("%(card)s is marked as blocked. It isn't suggested for anything until the new one comes — keep paying its bill.") % {"card": c})
    return redirect(back)


# ── A higher limit ──

@login_required
def higher_limit_view(request):
    """Every card with a limit, and whether it's a good time to ask — the best one to ask for first."""
    today = views._today()
    sts = sv.states(request.user, today)
    rows = [x for x in (la.look(st, today, sts) for st in sts) if x]
    order = {la.GOOD: 0, la.WAIT: 1, la.NO: 2}
    rows.sort(key=lambda x: (not x.card.limit_asked, order[x.verdict], x.enough, x.when or today, -x.peak_pct))
    return render(request, "cards/limit_any.html", {"rows": rows})


def _amount(raw):
    try:
        x = Decimal((raw or "").replace(",", "").strip() or "0")
    except InvalidOperation:
        return None
    return x if x.is_finite() and 0 < x < Decimal(10) ** 10 else None


@login_required
def limit_ask_view(request, pk):
    """Is it a good time to ask for a higher limit, how much, and the letter. Posted (`did`): asked, not now, they raised it, they said no."""
    c, today = _card(request, pk), views._today()
    here = reverse("card_limit_nudge", args=[c.pk])
    if request.method == "POST":
        return _limit_post(request, c, today, here)
    sts = sv.states(request.user, today)
    st = next((s for s in sts if s.card.pk == c.pk), None)
    x = la.look(st, today, sts) if st else None
    if x is None:
        messages.info(request, _("Put in the card's limit first.") if c.usable else _("This card isn't in use now."))
        return redirect("card_edit" if c.usable else "card_detail", pk=c.pk)
    want = _amount(request.GET.get("to"))
    want = want if want and want > c.limit else c.limit_asked_for if c.limit_asked_for and c.limit_asked_for > c.limit else x.best.limit
    la.add_try(x, want)
    pick, lang = next(t for t in x.tries if t.limit == want), _lang(request)
    subject, text = lt.higher_limit(c, lang, today, want, x.streak)
    return render(request, "cards/limit_ask.html", {
        "c": c, "x": x, "want": want, "pick": pick, "total_now": x.total(c.limit), "total_then": x.total(want), "has_others": bool(x.others), "here": here,
        "ask_form": LimitAskForm(initial={"on": c.limit_asked or today, "amount": want.quantize(Decimal(1))}, card=c),
        "raised_form": LimitRaisedForm(initial={"limit": (c.limit_asked_for or want).quantize(Decimal(1))}, card=c) if c.limit_asked else None,
        "langs": lt.LANGS, "lang": lang, "subject": subject, "text": text, "mail_to": c.bank.email if c.bank_id else ""})


def _limit_post(request, c, today, here):
    did, back = request.POST.get("did"), back_to(request, request.POST.get("next"), here)
    if request.POST.get("action") == "pdf" and request.POST.get("text", "").strip():
        return lt.as_pdf(request.POST["text"][:6000], request.POST.get("subject", "")[:200], request.POST.get("lang", "en"), f"higher-limit-{c.pk}")
    if did == "asked":
        form = LimitAskForm({"on": request.POST.get("on") or today.isoformat(), "amount": request.POST.get("amount", "")}, card=c)
        if not form.is_valid():
            messages.error(request, views._first_error(form))
            return redirect(here)
        la.asked(c, form.cleaned_data["on"], form.cleaned_data["amount"])
        messages.success(request, _("Noted. When the bank answers, say here what they said."))
    elif did == "raised":
        form = LimitRaisedForm(request.POST, card=c)
        if not form.is_valid():
            messages.error(request, views._first_error(form))
            return redirect(here)
        views._limit_note(request, c, la.raised(c, form.cleaned_data["limit"], today))
        return redirect("card_detail", pk=c.pk)
    elif did == "refused" and c.limit_asked:
        la.refused(c, today)
        messages.info(request, _("All right. Keep paying the bills in full on time, and ask again after %(d)s.") % {"d": date_format(today + timedelta(days=la.REST), "j M Y")})
    elif did == "forget" and c.limit_asked:
        la.forget(c)
        messages.success(request, _("Taken back."))
    elif did == "later":
        c.limit_nudged = today
        c.save(update_fields=["limit_nudged"])
        messages.info(request, _("All right — the app will remind you again in six months if the bills are still paid on time."))
        back = back_to(request, request.POST.get("next"), reverse("card_detail", args=[c.pk]))
    return redirect(back)


# ── A new card on offer ──

@login_required
def new_card_view(request):
    """?fee=&back=&…: is the card a bank offers worth taking? Nothing is saved."""
    today = views._today()
    h = nc.habit(request.user, today)
    o, wrong = nc.read(request.GET)
    asked = not wrong and (o["fee"] is not None or o["back"] is not None)
    return render(request, "cards/new_card.html", {
        "o": o, "h": h, "wrong": wrong, "shares": nc.SHARES, "w": nc.weigh(o, h, sv.states(request.user, today)) if asked else None, "most_rate": rules.pct(rules.caps().rate or 25)})
