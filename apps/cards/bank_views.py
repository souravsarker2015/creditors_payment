"""Dealing with the bank: moving a balance (balance_move.py), the CIB report (cib.py), card papers (papers.py), a new card's first month
(first_month.py), and the figures for a tax return (tax_year.py)."""
from types import SimpleNamespace
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.dates import parse_date
from apps.core.exports import respond, wanted
from apps.core.nav import back_to
from apps.trash.undo import delete_with_undo

from . import balance_move as bm
from . import cib as cb
from . import first_month as fm
from . import letter as lt
from . import papers as pp
from . import pay_less, rules, tax_year
from . import services as sv
from .care_views import _amount, _card, _lang
from .forms import CardPaperForm
from .models import Card, CardPaper, PaperKind


def _pdf(request, filename):
    """The letter as it stands on the page, or None when this isn't asking for it."""
    if request.POST.get("action") == "pdf" and request.POST.get("text", "").strip():
        return lt.as_pdf(request.POST["text"][:6000], request.POST.get("subject", "")[:200], _posted_lang(request), filename)
    return None


def _posted_lang(request):
    return request.POST.get("lang") if request.POST.get("lang") in dict(lt.LANGS) else "en"


# ── Move a balance to another bank ──

@login_required
def move_view(request):
    """?card=&to=&amount=&fee=&least=&rate=&flat=&months=: what the move costs, beside the other ways. Posted (the same names): it was moved."""
    today = timezone.localdate()
    states = [st for st in sv.states(request.user, today) if st.card.is_active]
    by = {st.card.pk: st for st in states}
    cards = [st.card for st in states]
    m = bm.read(request.POST if request.method == "POST" else request.GET, request.user, cards)
    if m.card is None and states:                          # the one with the most to pay
        m.card = max(states, key=lambda st: (bm.owing(st), -st.card.pk)).card
    if m.card is not None and m.to == m.card:
        m.to = None
    if m.amount is None and "amount" not in m.wrong and m.card is not None:
        m.amount = bm.owing(by[m.card.pk]) or None
    bm.work_out(m, by.get(m.to.pk) if m.to else None, by.get(m.card.pk) if m.card else None)
    if request.method == "POST":
        if m.can_record:
            try:
                plan = bm.record(m, request.user, today)
            except bm.CantRecord as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, _("Written down: %(a)s moved from %(x)s to %(y)s, paid back in %(n)s months.") % {
                    "a": _money(m.amount), "x": m.card, "y": m.to, "n": m.months})
                return redirect("card_emi_detail", emi=plan.pk)
        else:
            messages.error(request, _("Something's missing. Check the numbers and try again."))
        keep = {k: request.POST[k] for k in ("card", "to", "amount", "fee", "least", "rate", "flat", "months") if request.POST.get(k)}
        return redirect(reverse("card_move_balance") + "?" + urlencode(keep))
    owing = {c.pk: bm.owing(by[c.pk]) for c in cards}
    return render(request, "cards/balance_move.html", {
        "m": m, "cards": [(c, owing[c.pk]) for c in cards], "to_cards": [(c, by[c.pk].available) for c in cards if c.usable], "months": bm.MONTHS,
        "says": bm.says(m) if m.ways else "", "js_owing": {str(k): f"{v:f}" for k, v in owing.items()}, "nothing": m.card is None or not any(owing.values()),
        "rate_cap": rules.pct(rules.caps().rate) if rules.caps().rate else "", "asked": bool(request.GET), "still": pay_less.about(m.amount) if m.amount else None})


def _money(x):
    from apps.core.templatetags.ui import money

    return money(x)


# ── Your CIB report ──

@login_required
def cib_view(request):
    """What your CIB report should say about your cards, how to see it, and the letters. ?card=&why=: the letter about a wrong line; else the one
    asking a bank to look it up (?from= the card whose bank is asked)."""
    got = _pdf(request, "cib-letter") if request.method == "POST" else None
    if got is not None:
        return got
    today, lang, user = timezone.localdate(), _lang(request), request.user
    lines = cb.lines(user, today)
    by = {str(x.card.pk): x for x in lines}
    pick, other = by.get(request.GET.get("card", "")), " ".join(request.GET.get("bank", "").split())[:80]
    wrong = pick is not None or "why" in request.GET or bool(other)
    ctx = {"lines": lines, "today": today, "langs": lt.LANGS, "lang": lang, "reasons": cb.REASONS, "wrong": wrong, "pick": pick, "other": other, "source": cb.SOURCE,
           "tel": rules.CENTRAL_TEL, "mail": rules.CENTRAL_MAIL, "late": sum(1 for x in lines if x.late_since), "right": None, "why": ""}
    if wrong:
        why = request.GET.get("why") if request.GET.get("why") in dict(cb.REASONS) else cb.guess(pick)
        if pick is None:
            why = "notmine"                                # a bank where you have no card: nothing else can be said
        right = _amount(request.GET.get("right")) if why == "amount" else None
        about = pick.card if pick else _stranger(user, other)
        subject, text = lt.cib_wrong(about, why, lang, today, owed=pick.owed if pick else None, right=right, proof=bool(pick and pick.proof))
        card = pick.card if pick else None
        ctx.update(why=why, right=right)
    else:
        asks = [x.card for x in lines if x.card.is_active]
        card = next((c for c in asks if str(c.pk) == request.GET.get("from")), asks[0] if asks else None)
        subject, text = lt.cib_ask(card or _stranger(user), lang, today)
        ctx["asks"] = asks
    query = request.GET.copy()
    query.pop("lang", None)
    ctx.update(subject=subject, text=text, card=card, mail_to=card.bank.email if card is not None and card.bank_id else "", keep=query.urlencode())
    return render(request, "cards/cib.html", ctx)


def _stranger(user, bank=""):
    """For a letter to a bank that has no card of yours in the app."""
    return SimpleNamespace(user=user, name="", last4="", closed_on=None, bank_id=1 if bank else None, bank=SimpleNamespace(name=bank))


# ── Card papers ──

@login_required
def papers_view(request):
    folders = pp.folders(request.user)
    return render(request, "cards/papers.html", {
        "folders": folders, "missing_close": sum(1 for f in folders if f.card.closed_on and f.missing), "kept": sum(f.count for f in folders), "here": reverse("card_papers")})


@login_required
def paper_form_view(request, pk=None):
    """?card=&kind=: for which card, and which paper."""
    obj = get_object_or_404(CardPaper.objects.select_related("card"), pk=pk, card__user=request.user) if pk else None
    if not Card.objects.filter(user=request.user).exists():
        messages.info(request, _("Add your card first."))
        return redirect("card_create")
    initial = {}
    if obj is None:
        if request.GET.get("card", "").isdecimal():
            initial["card"] = int(request.GET["card"])
        if request.GET.get("kind") in PaperKind.values:
            initial["kind"] = request.GET["kind"]
    form = CardPaperForm(request.POST or None, request.FILES or None, instance=obj, user=request.user, initial=initial)
    back = back_to(request, request.POST.get("next") or request.GET.get("next"), reverse("card_papers"))
    if request.method == "POST" and form.is_valid():
        p = form.save()
        messages.success(request, _("Kept: %(what)s of %(card)s.") % {"what": p.name, "card": p.card})
        return redirect(back)
    return render(request, "cards/paper_form.html", {"form": form, "obj": obj, "back": back, "title": _("Change this paper") if obj else _("Keep a paper")})


@login_required
@require_POST
def paper_delete_view(request, pk):
    p = get_object_or_404(CardPaper.objects.select_related("card"), pk=pk, card__user=request.user)
    delete_with_undo(request, p, _("Deleted: %(what)s of %(card)s.") % {"what": p.name, "card": p.card}, back_url=reverse("card_papers"))
    return redirect("card_papers")


# ── The first month ──

@login_required
def first_any_view(request):
    """Which card? The newest first; straight to it when there's only one new card."""
    today = timezone.localdate()
    cards = sorted(Card.objects.filter(user=request.user, is_active=True).select_related("bank"), key=lambda c: (c.opened_on is None, -(c.opened_on or today).toordinal(), -c.pk))
    new = [c for c in cards if fm.is_new(c, today)]
    if len(new) == 1:
        return redirect("card_first", pk=new[0].pk)
    return render(request, "cards/first_any.html", {"new": new, "cards": [c for c in cards if c not in new], "today": today})


@login_required
def first_view(request, pk):
    """The steps of a new card. Posted: `tick`/`untick` one, `opened` (the day you got it), `away`/`again`."""
    c, today = _card(request, pk), timezone.localdate()
    here = reverse("card_first", args=[c.pk])
    if request.method == "POST":
        return _first_post(request, c, today, here)
    if not c.is_active:
        return redirect("card_detail", pk=c.pk)
    x = fm.look(c, today) if c.opened_on else None
    return render(request, "cards/first_month.html", {"c": c, "x": x, "today": today, "away": fm.AWAY in c.start_done, "here": here})


def _first_post(request, c, today, here):
    g, done = request.POST, list(c.start_done)
    back = back_to(request, g.get("next"), here)
    if "opened" in g:
        day = parse_date(g["opened"].strip())
        if day is None or day > today:
            messages.error(request, _("Pick the day you got the card. It can't be later than today."))
        else:
            c.opened_on = day
            c.save(update_fields=["opened_on"])
        return redirect(back)
    key = g.get("tick") or g.get("untick") or ""
    if key in fm.TICKS:
        done = [k for k in done if k != key] + ([key] if "tick" in g else [])
    elif "away" in g:
        done = [*(k for k in done if k != fm.AWAY), fm.AWAY]
        messages.success(request, _("Put away. You'll find it under the card's details."))
    elif "again" in g:
        done = [k for k in done if k != fm.AWAY]
    if done != c.start_done:
        c.start_done = done
        c.save(update_fields=["start_done"])
    return redirect(back)


# ── For the tax return ──

@login_required
def tax_view(request):
    """?year=: the year of the 30 June. ?export=pdf|xlsx: the same as a file."""
    from .statements import tax_report

    today = timezone.localdate()
    years = tax_year.years(request.user, today)
    want = request.GET.get("year", "")
    end = int(want) if want.isdecimal() and int(want) in years else years[0] if years else None
    x = tax_year.look(request.user, end) if end else None
    if x and wanted(request):
        return respond(tax_report(request.user, x), wanted(request), request)
    return render(request, "cards/tax_year.html", {"x": x, "years": years, "pairs": [("year", x.end)] if x else [], "next_day": today.replace(month=6, day=30, year=today.year + (today.month > 6))})
