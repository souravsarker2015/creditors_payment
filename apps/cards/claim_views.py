"""A merchant's own page (no sign-in) and what you do with what they say there (claims.py); the merchants' report card."""
from datetime import date, time, timedelta
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST

from apps.core import theirs
from apps.core.templatetags.ui import money
from apps.wallets.models import Wallet

from . import claims as cl
from . import lower_cut as lc
from . import merchant_mail as mm
from . import open_money as om
from . import plan as pl
from . import promise as pr
from . import proof
from . import report_card as rc
from . import review as rv
from . import risk as rk
from . import services as sv
from .models import CardEntry, ClaimHow, Merchant, MerchantClaim


def _time_from(day, clock):
    """The day and time typed in, as one moment; None when there's no such day. Raises ValueError for nonsense."""
    if not day:
        return None
    at = time.fromisoformat(clock) if clock else None
    return pr.moment(date.fromisoformat(day), at.replace(tzinfo=None) if at else None)


@never_cache
@csrf_protect
def page_view(request, key):
    """The merchant's page. In Bangla, or the language set for them (core/theirs.py); ?lang=en|bn: the other one. Whoever has the link sees it, so it shows no more than their email does."""
    m = cl.by_key(key)
    said = request.GET.get("lang")
    lang = said if said in ("bn", "en") else theirs.of(m) or "bn"
    with translation.override(lang):
        if m is None:
            r = render(request, "cards/merchant_page.html", {"gone": True, "lang": lang}, status=410)
        else:
            r = _say(request, m, lang) if request.method == "POST" else None
            r = r or _page(request, m, lang)
        r["X-Robots-Tag"] = "noindex, nofollow"
        r["Referrer-Policy"] = "same-origin"                 # the address is the key: it isn't passed on to another site
        return r


def _page(request, m, lang, error="", typed=None):
    now = timezone.now()
    today = timezone.localtime(now).date()
    row = sv.merchant_rows(m.user, today, only=m)[0]
    open_ = sv.merchant_open(row) if row.owed >= 1 else []
    times = [o.entry.back_at for o in open_ if o.entry.back_at]
    last = m.claims.first()
    waits = next(iter(cl.waiting([row])), None)
    return render(request, "cards/merchant_page.html", {
        "m": m, "who": mm._who(m.user), "owed": max(row.owed, 0) if open_ else 0, "open": open_, "at": min(times, default=None),
        "over": bool(times) and min(times) <= now, "waits": waits, "error": error, "typed": typed or {}, "lang": lang,
        "refused": last if last and last.status == MerchantClaim.NO and not waits and open_ else None,
        "done": last if last and last.status == MerchantClaim.YES and last.answered_at and now - last.answered_at < timedelta(days=3) else None,
        "hows": ClaimHow.choices, "today": today, "photo_mb": cl.takes_photo(), "usual_time": f"{pr._settings().promise_hour:02d}:00"}, status=400 if error else 200)


def _say(request, m, lang):
    """What they said. A redirect once it's kept (a reload doesn't say it again); None or the page with an error otherwise."""
    p, here = request.POST, request.path + (f"?lang={lang}" if request.GET.get("lang") else "")
    today = timezone.localdate()
    row = sv.merchant_rows(m.user, today, only=m)[0]
    if p.get("do") == "undo":
        MerchantClaim.objects.filter(merchant=m, status=MerchantClaim.OPEN).update(status=MerchantClaim.GONE, answered_at=timezone.now())
        return redirect(here)
    if row.owed < 1:
        return redirect(here)
    from .views import _amount

    given = p.get("do") == "given"
    amount = sv.q(_amount(p.get("amount")) or 0) if given else 0
    error, until = "", None
    try:
        until = _time_from(p.get("day", ""), p.get("time", ""))
    except (ValueError, OverflowError):
        error = _("Pick a day and time.")
    if given and not amount:
        error = _("Write how much you gave.")
    elif given and amount > row.owed:
        error = _("That's more than the %(a)s you have.") % {"a": money(row.owed)}
    elif given and p.get("how") not in ClaimHow.values:
        error = _("Say how you gave it.")
    elif not given and until is None and not error:
        error = _("Pick the day you'll give it.")
    if given and amount and row.owed - amount < 1:
        until = None                                         # all of it: there's no rest
    if until and not error:
        error = pr.problem(until, today)
        if until > timezone.now() + timedelta(days=120):
            error = _("That's too far away. Pick an earlier day.")
    if not error and cl.too_many(m):
        error = _("You've written a lot today. Please call %(who)s instead.") % {"who": mm._who(m.user)}
    photo, sent = None, request.FILES.get("photo") if given and cl.takes_photo() else None
    if sent and not error:
        try:
            photo = proof.clean(sent, cl.takes_photo())
        except proof.BadPhoto as e:
            error = str(e)
    elif sent:
        error += " " + _("Add the photo again too.")         # a browser doesn't keep it
    if error:
        return _page(request, m, lang, error, {k: p.get(k, "") for k in ("do", "amount", "how", "day", "time", "note")})
    cl.say(m, amount, p.get("how", ""), until, " ".join(p.get("note", "").split()), request.build_absolute_uri("/"), photo)
    return redirect(here)


# ── Your side ───────────────────────────────────────────────────────────────

@login_required
def photo_view(request, pk):
    """The photo a merchant sent with "I've given it": only for the person the money belongs to."""
    c = get_object_or_404(MerchantClaim, pk=pk, merchant__user=request.user)
    try:
        r = FileResponse(c.photo.open("rb"), content_type="image/jpeg")
    except (ValueError, OSError):                            # none, or its file is gone
        raise Http404
    r["Content-Disposition"] = f'inline; filename="{c.said_at:%Y-%m-%d}-{c.pk}.jpg"'
    r["Cache-Control"] = "private, max-age=3600"
    r["X-Content-Type-Options"] = "nosniff"
    r["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return r


@login_required
@require_POST
def answer_view(request, pk):
    """Yes (the money is written down, the new time set) or no, to what a merchant said."""
    from .views import _next, _take_back

    c = get_object_or_404(MerchantClaim, pk=pk, merchant__user=request.user)
    m, today = c.merchant, timezone.localdate()
    back = _next(request, cl.url_for(c))
    row = sv.merchant_rows(request.user, today, only=m)[0]
    w = next((x for x in cl.waiting([row]) if x.claim.pk == c.pk), None)
    if w is None:
        messages.info(request, _("%(m)s: nothing to answer now.") % {"m": m.name})
        return redirect(back)
    if request.POST.get("answer") == "no":
        if not cl.answer(c, MerchantClaim.NO):
            return redirect(back)
        if c.amount:
            told = cl.tell_no(request.user, w, request.build_absolute_uri("/"))
            hours = pr._settings().promise_again or 24                   # they've just heard it: not the reminder as well
            CardEntry.objects.filter(merchant=m, back_look__isnull=False, back_at__lte=timezone.now()).update(back_look=timezone.now() + timedelta(hours=hours))
            messages.success(request, (_("OK: %(a)s is still with %(m)s. They've been emailed that it hasn't come.") if told else
                                       _("OK: %(a)s is still with %(m)s.")) % {"m": m.name, "a": money(w.amount)})
        else:
            messages.success(request, _("OK: %(m)s's time stays as it was.") % {"m": m.name})
        if not (c.amount and told):
            request.session["card_remind"] = {"m": m.pk, "a": f"{row.owed:f}", "card": "", "due": w.first.needed_by.isoformat()}
        return redirect(back)
    if request.POST.get("answer") != "yes":
        return redirect(back)
    if c.amount and w.is_bill:                                           # that's a bill payment: written down on its own form
        messages.info(request, _("Write the bill payment down, and this is done."))
        return redirect(back)
    where = request.POST.get("where", "")
    wallet = Wallet.objects.filter(user=request.user, is_active=True, pk=where).first() if where.isdecimal() else None
    if c.amount and wallet is None and where != "used":
        messages.error(request, _("Say where the money is now."))
        return redirect(back)
    with transaction.atomic():
        if not cl.answer(c, MerchantClaim.YES):
            return redirect(back)
        if c.amount:
            _take_back(request, m, w.amount, w.day, wallet, wallet is not None and request.POST.get("keep") == "1", ask_rest=c.until is None)
        if c.until and c.until > timezone.now():
            rest = sv.merchant_rows(request.user, today, only=m)[0]
            pr.set_time([o.entry for o in sv.merchant_open(rest)] if rest.owed >= 1 else [], c.until)
            _forget_quiet(request.user, m)
            messages.success(request, (_("%(m)s gives the money back on %(t)s.") % {"m": m.name, "t": pr.when_text(c.until)} + " " + pr.told_text(request.user, m)).strip())
    return redirect(back)


def _forget_quiet(user, m):
    """A new time: an earlier "not yet" doesn't hold the question back past it."""
    from apps.accounts.models import UserProfile

    profile, _created = UserProfile.objects.get_or_create(user=user)
    if m.name in ((profile.card_plan or {}).get("back_quiet") or {}):
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=om.asked_again(profile.card_plan, m))


@login_required
@require_POST
def link_view(request, merchant):
    """Their own page: a new link (the old one stops), off, or on again."""
    m = get_object_or_404(Merchant, pk=merchant, user=request.user)
    do = request.POST.get("do")
    if do == "new":
        cl.key_of(m, new=True)
        messages.success(request, _("New link made. The old one opens nothing now, so send %(m)s this one.") % {"m": m.name})
    elif do in ("on", "off"):
        Merchant.objects.filter(pk=m.pk).update(link_on=do == "on")
        messages.success(request, (_("%(m)s's page is on.") if do == "on" else _("%(m)s's page is off: their link opens nothing.")) % {"m": m.name})
    return redirect(reverse("card_merchant_detail", args=[m.pk]) + "#their-page")


def _cut_from(p, today):
    """The day a lower cut begins, from the form: `from` "now", "month" (the next one's first day) or "day" with `day`.
    None: from now on. Raises ValueError for a day that isn't one, or is too far away."""
    when = p.get("from", "now")
    if when == "month":
        return (today.replace(day=1) + timedelta(days=32)).replace(day=1)
    if when != "day":
        return None
    day = date.fromisoformat(p.get("day", ""))
    if day < today or day > today + timedelta(days=366):
        raise ValueError(day)
    return day if day > today else None


@login_required
@require_POST
def lower_cut_view(request, merchant):
    """They agreed to a lower cut: from now on (lower_cut.agree), or from a day to come (lower_cut.promise) — and what the plan makes of it."""
    from .views import _amount, _impact, _next

    m = get_object_or_404(Merchant, pk=merchant, user=request.user)
    back = _next(request, reverse("card_merchant_detail", args=[m.pk]) + "#report")
    raw = request.POST.get("rate", "").replace("%", "").strip()
    rate = _amount(raw) if raw else None
    if rate is None or rate >= 100:
        messages.error(request, _("Their cut should be a percent below 100, like 1.5."))
        return redirect(back)
    today, was = timezone.localdate(), sv.merchant_rate(m)
    try:
        day = _cut_from(request.POST, today)
    except ValueError:
        messages.error(request, _("Pick the day it begins: today or later, within a year."))
        return redirect(back)
    saved = pl.saved(getattr(request.user, "profile", None), today)
    old = pl.simulate_kept(pl.prepare(request.user, today), *saved)
    rate = rate.quantize(Decimal("0.01"))
    if day is None:
        lc.agree(m, rate)
        messages.success(request, _("Saved: %(m)s takes %(r)s%% from now on, not %(o)s%%.") % {"m": m.name, "r": lc.pct(m.fee_rate), "o": lc.pct(was)})
    else:
        lc.promise(m, rate, day)
        messages.success(request, _("Saved: %(m)s takes %(r)s%% from %(d)s. The plan counts it from that day, and you're told if they still take more.") % {
            "m": m.name, "r": lc.pct(rate), "d": date_format(day, "j F Y")})
    change = _impact(old, pl.simulate_kept(pl.prepare(request.user, today), *saved))
    if change:
        messages.info(request, change)
    return redirect(back)


@login_required
@require_POST
def cut_answer_view(request, merchant):
    """About a cut they promised, or one they took more than (lower_cut.Over) — `do`: "forget" the promise · "back": they'll give the
    difference back · "new": what they took last is their cut now · "once": let it go this time, the agreed cut stays."""
    from .views import _next

    m = get_object_or_404(Merchant, pk=merchant, user=request.user)
    back, do = _next(request, reverse("card_merchant_detail", args=[m.pk]) + "#cut"), request.POST.get("do")
    if do == "forget":
        if m.promised:
            lc.forget(m)
            messages.success(request, _("OK: %(m)s's cut stays at %(r)s%%.") % {"m": m.name, "r": lc.pct(m.cut_now)})
        return redirect(back)
    x = lc.over(m)
    if x is None or str(x.last.pk) != request.POST.get("last"):       # answered already, or another payment came since the page was opened
        messages.info(request, _("%(m)s: nothing to answer now.") % {"m": m.name} if x is None else _("There's a newer payment. Please look again."))
        return redirect(back)
    if do == "back":
        total = x.total
        with transaction.atomic():
            lc.put_right(x)
        messages.success(request, _("Done: %(m)s owes you %(a)s more now, and their cut on that is %(r)s%% as agreed.") % {"m": m.name, "a": money(total), "r": lc.pct(x.rate)})
    elif do == "new":
        lc.agree(m, x.taken)
        messages.success(request, _("OK: the plan counts %(r)s%% for %(m)s from now on.") % {"m": m.name, "r": lc.pct(x.taken)})
    elif do == "once":
        lc.agree(m, x.rate)
        messages.success(request, _("OK, just this once. %(m)s's cut is still %(r)s%%.") % {"m": m.name, "r": lc.pct(x.rate)})
    return redirect(back)


@login_required
@require_POST
def limit_view(request, merchant):
    """The most they should hold at one time (risk.py) — `amount`: taka; 0 or `none`: no limit; `usual`: the admin's."""
    from .views import _amount, _next

    m = get_object_or_404(Merchant, pk=merchant, user=request.user)
    back, p = _next(request, reverse("card_merchant_detail", args=[m.pk]) + "#limit"), request.POST
    if p.get("usual"):
        most = None
    elif p.get("none"):
        most = Decimal(0)
    else:
        most = _amount(p.get("amount")) if p.get("amount", "").strip() else None
        if most is None or most >= 10 ** 10:
            messages.error(request, _("Enter an amount in taka, like 30000."))
            return redirect(back)
    m.hold_most = most
    m.save(update_fields=["hold_most"])
    x = rk.level(sv.merchant_rows(request.user, timezone.localdate(), only=m)[0])
    messages.success(request, _("Saved: %(m)s should hold %(a)s at most.") % {"m": m.name, "a": money(x.limit)} if x else _("Saved: no limit for %(m)s.") % {"m": m.name})
    if x and x.over >= 1:
        messages.warning(request, x.words)
    return redirect(back)


@login_required
def report_view(request):
    """Every merchant's report card for a year, side by side."""
    now = timezone.now()
    today = timezone.localtime(now).date()
    years = rc.years(request.user, today)
    raw = request.GET.get("year", "")
    if raw and not (raw.isdecimal() and int(raw) in years):
        raise Http404
    y = int(raw) if raw else rv.first_shown(years, today)
    data = getattr(getattr(request.user, "profile", None), "card_plan", None)
    states = sv.states(request.user, today)
    cards = rc.year(request.user, y, now, records=pl.merchant_record(states, today), data=data)
    asks = lc.lowers(request.user, cards, today, states)
    return render(request, "cards/merchant_report.html", {
        "cards": cards, "asks": asks, "here": request.get_full_path(), "year": y, "years": years, "cut": sum((c.cut for c in cards), 0), "given": sum((c.given for c in cards), 0),
        "kept": sum(c.kept for c in cards), "times": sum(c.times for c in cards)})
