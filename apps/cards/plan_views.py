"""The pay plan's own small pages and answers: the salary that came in (salary.py), and a bill into EMI against going on
through merchants (emi_compare.py)."""
import dataclasses

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.nav import back_to
from apps.core.templatetags.ui import money

from . import emi_compare as ec
from . import month_review as mr
from . import pay_less as lessen
from . import plan as pl
from . import salary as sl
from . import services as sv


@login_required
@require_POST
def income_answer_view(request):
    """"How much of it is for your cards this month?" — `amount`: still to put in this month, as on the plan's page. `skip`:
    nothing changes; `never`: don't ask about that source again; `again`: do ask again."""
    from apps.accounts.models import UserProfile

    from .views import _amount, _impact

    today, p = timezone.localdate(), request.POST
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    data = dict(profile.card_plan or {})
    here = back_to(request, p.get("next"), reverse("card_plan"))
    action = p.get("action", "save")
    if action == "again":
        done, stop = sl._kept(data)
        data["income"] = {"done": done, "never": [n for n in stop if n != p.get("source")]}
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=data)
        messages.success(request, _("Done: the app asks about that income again."))
        return redirect(here)
    rows = sl.waiting(request.user, today, data)
    keys = [sl.key_of(t) for t in rows if sl.key_of(t) in p.getlist("key")]      # only what was on the page: a new one is asked about by itself
    if action in ("skip", "never"):
        source = next((t.source.name for t in rows if t.source.name == p.get("source")), "") if action == "never" else ""
        UserProfile.objects.filter(pk=profile.pk).update(card_plan=sl.answered(data, today, keys, source))
        messages.success(request, _("Done: money from %(s)s isn't asked about any more. You can turn it back on at the bottom of the pay plan.") % {"s": source} if source else
                         _("Fine. The plan stays as it is."))
        return redirect(here)
    amount = _amount(p.get("amount")) if p.get("amount", "").strip() else None
    if amount is None:
        messages.error(request, _("Enter an amount in taka, like 30000."))
        return redirect(here + ("" if "#" in here else "#income"))
    setup = pl.prepare(request.user, today)
    before = pl.saved(profile, today)
    was, key = pl.simulate(setup, *before), pl.month_key(today)
    pot = pl.pot_now(setup, *before)                         # like the plan's own form (plan_view, "month")
    whole = amount + setup.paid_now
    months = {k: v for k, v in (data.get("months") or {}).items() if k >= key}
    if p.get("usual"):
        if "monthly" not in data:
            data.setdefault("since", today.isoformat())       # the first amount: progress is counted from today
        data["monthly"] = str(whole)
        months.pop(key, None)
    elif "monthly" in data and whole == before[0]:
        months.pop(key, None)                                # the usual amount: no month of its own
    else:
        months[key] = str(whole)
    data["months"] = months
    if p.get("payday", "").isdigit() and 1 <= int(p["payday"]) <= 31:
        data["payday"] = int(p["payday"])
    pl.set_kept(data, today, pot)
    profile.card_plan = sl.answered(data, today, keys)
    UserProfile.objects.filter(pk=profile.pk).update(card_plan=profile.card_plan)
    messages.success(request, _("Saved: %(a)s for your cards in %(m)s. Below is what to pay with it.") % {"a": money(amount), "m": date_format(today, "F")})
    after = dataclasses.replace(setup, pot=pot, payday=pl.payday_from(data))
    now = pl.simulate(after, *pl.saved(profile, today))
    change = _impact(was, now)
    if change:
        messages.info(request, change)
    mr.remember(request.user, today, now, was)
    return redirect(reverse("card_plan") + "#glance")


@login_required
def pay_less_view(request, pk):
    """Can't pay it all? — ?amount=: what paying only that much of the card's bill costs, and what would cost less. Nothing is saved."""
    from .views import _amount, _card

    card, today = _card(request, pk), timezone.localdate()
    back = back_to(request, request.GET.get("next"), reverse("card_detail", args=[card.pk]))
    bill = sv.card_state(card, today).to_pay
    if bill is None:
        messages.info(request, _("%(name)s has no bill to pay right now.") % {"name": card.name})
        return redirect("card_detail", pk=card.pk)
    asked = _amount(request.GET["amount"]) if "amount" in request.GET else None
    picks = lessen.suggestions(bill)
    x = lessen.look(card, bill, picks[0][1] if asked is None else asked)
    return render(request, "cards/pay_less.html", {"c": card, "b": bill, "x": x, "picks": picks, "back": back, "today": today})


@login_required
def emi_compare_view(request):
    """Merchant or EMI? — ?bill=<card>-<day>&amount=&rate=&flat=1&fee=&least=&months=: nothing is saved. Without a rate it
    says up to which rate EMI is the cheaper one, to know before calling the bank. The bank's terms, once kept
    (emi_terms_view), fill themselves in — again when another bank's bill is picked (`from`: the bill they were typed for)."""
    from apps.accounts.models import UserProfile

    from .models import EmiPlan
    from .views import _amount

    today, g = timezone.localdate(), request.GET
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    setup, saved = pl.prepare(request.user, today), pl.saved(profile, today)
    before = pl.simulate(setup, *saved)
    bills = [{"key": f"{b.card.pk}-{b.date:%Y%m%d}", "bill": b, "need": n} for b, n in ec.choices(setup, before)]
    ctx = {"bills": bills, "today": today, "set": "monthly" in (profile.card_plan or {}), "before": before,
           "back": back_to(request, g.get("next"), reverse("card_plan"))}
    if not bills:
        return render(request, "cards/emi_compare.html", ctx)
    at = next((b for b in bills if b["key"] == g.get("bill")), bills[0])
    bill, errors = at["bill"], {}
    usual = at["need"] if at["need"] >= 1 else bill.amount
    amount = _amount(g.get("amount")) or usual
    if amount > bill.amount:
        errors["amount"] = _("The bill is %(a)s: no more than that can go into EMI.") % {"a": money(bill.amount)}
        amount = bill.amount
    terms = ec.terms_of(bill.card)
    if terms and ("rate" not in g or g.get("from", at["key"]) != at["key"]):
        g = g.copy()
        g.update({"rate": f"{terms.rate.normalize():f}", "fee": _plain(terms.fee), "least": _plain(terms.least)})
        g["flat"] = "1" if terms.flat else ""
    elif "rate" not in g:
        last = EmiPlan.objects.filter(card__user=request.user, card=bill.card).order_by("-start", "-pk").first()
        if last:
            g = g.copy()
            g["rate"], g["flat"] = f"{last.rate.normalize():f}", "1" if last.flat else ""
    typed, flat = g.get("rate", "").replace("%", "").strip(), g.get("flat") == "1"
    rate = _amount(typed) if typed else None
    if typed and (rate is None or rate > ec.RATE_MOST):
        errors["rate"], rate = _("Enter a yearly rate from 0 to 60, like 12."), None
    pct = _amount(g.get("fee"))
    if pct is None or pct > 20:
        errors["fee"], pct = _("Enter a %% from 0 to 20, like 1.") % {}, 0
    least = _amount(g.get("least"))
    if least is None or least > amount:
        errors["least"], least = _("Enter an amount in taka, like 30000."), 0
    months = int(g["months"]) if g.get("months", "").isdecimal() and int(g["months"]) in ec.MONTHS else 12
    fee = ec.fee_of(amount, pct, least)
    c = ec.compare(setup, saved, before, bill, amount, rate, flat, fee, months)
    ctx.update(c=c, at=at, amount=amount, months=months, lengths=ec.MONTHS, errors=errors, typed=typed, flat=flat,
               pct=g.get("fee", ""), least=g.get("least", ""), fee=fee, terms=terms,
               keep=not errors and rate is not None and bill.card.bank is not None
               and (terms is None or (terms.rate, terms.flat, terms.fee, terms.least) != (rate, flat, pct, least)))
    return render(request, "cards/emi_compare.html", ctx)


def _plain(v):
    """1.00 → "1"; nothing for 0: an empty box."""
    return f"{v.normalize():f}" if v else ""


@login_required
@require_POST
def emi_terms_view(request):
    """Keep a bank's EMI terms (`bank`, `rate`, `flat`, `fee`, `least`), or forget them (`forget`)."""
    from .models import CardBank
    from .views import _amount

    p = request.POST
    bank = get_object_or_404(CardBank, pk=p["bank"] if p.get("bank", "").isdecimal() else 0, user=request.user)
    here = back_to(request, p.get("next"), reverse("card_emi_compare"))
    if p.get("forget"):
        bank.emi_rate, bank.emi_flat, bank.emi_fee, bank.emi_fee_least = None, False, 0, 0
        messages.success(request, _("Forgotten: %(b)s's EMI terms.") % {"b": bank.name})
    else:
        rate, fee, least = (_amount(p.get(n)) for n in ("rate", "fee", "least"))
        if not p.get("rate", "").strip() or rate is None or rate > ec.RATE_MOST or fee is None or fee > 20 or least is None:
            messages.error(request, _("Enter a yearly rate from 0 to 60, like 12."))
            return redirect(here)
        bank.emi_rate, bank.emi_flat, bank.emi_fee, bank.emi_fee_least = rate, p.get("flat") == "1", fee, least
        messages.success(request, _("Saved: %(b)s's EMI terms. They fill in by themselves, and the app tells you when EMI would cost less.") % {"b": bank.name})
    bank.save(update_fields=["emi_rate", "emi_flat", "emi_fee", "emi_fee_least"])
    return redirect(here)


@login_required
def practice_view(request):
    """Practice (practice.py): what if a merchant stops, keeps the money, or wants another cut? — ?m=<merchant>&what=stop|lost|rate&rate=.
    Without `m`: each of them stopping, side by side. Nothing is saved."""
    from . import choice as ch
    from . import practice as pc
    from .views import _amount

    today, g = timezone.localdate(), request.GET
    profile = getattr(request.user, "profile", None)
    setup, saved = pl.prepare(request.user, today), pl.saved(profile, today)
    now = pl.simulate_kept(setup, *saved)
    ctx = {"today": today, "now": now, "set": "monthly" in ((profile.card_plan if profile else None) or {}), "board": setup.board}
    if not now.bills or not setup.board:
        return render(request, "cards/practice.html", ctx)
    option = next((o for o in setup.board if str(o.merchant.pk) == g.get("m")), None)
    if option is None:
        rows = pc.every(setup, now, *saved)
        return render(request, "cards/practice.html", {**ctx, "rows": rows, "verdict": pc.verdict(rows)})
    what = g.get("what") if g.get("what") in (pc.STOP, pc.LOST, pc.RATE) else pc.STOP
    held = sum((a for m, a, _c in setup.merchants if m.pk == option.merchant.pk), 0)
    if what == pc.LOST and held < 1:
        what = pc.STOP
    typed, rate, error = g.get("rate", "").replace("%", "").strip(), None, ""
    if what == pc.RATE:
        rate = _amount(typed) if typed else min(option.rate + 1, 99)
        if rate is None or rate >= 100:
            error, rate = _("Their cut should be a percent below 100, like 1.5."), None
        else:
            rate = rate.quantize(ch.ONE / 100)
    x = None if error else pc.practise(setup, now, *saved, option, what, rate)
    return render(request, "cards/practice.html", {**ctx, "x": x, "m": option.merchant, "option": option, "what": what, "held": held, "rate": typed or rate, "error": error,
                                                   "alone": len(setup.board) == 1})


@login_required
def year_view(request):
    """Your year with the cards on one page (year_end.py): ?year=2026."""
    from . import alerts as al
    from . import review as rv
    from . import services as sv
    from . import year_end as ye

    now = timezone.now()
    today = timezone.localtime(now).date()
    years = ye.years(request.user, today)
    raw = request.GET.get("year", "")
    # January looks back on the year just ended
    year = int(raw) if raw.isdecimal() and int(raw) in years else rv.first_shown(years, today) if not raw else today.year
    states = sv.states(request.user, today)
    y = ye.year_end(request.user, year, now, today, states)
    goal, first = "", today.replace(day=1)
    if states and (year == today.year and today.month == 12 or year == today.year - 1 and today.month == 1):
        plan = pl.simulate_kept(pl.prepare(request.user, today, states), *pl.saved(getattr(request.user, "profile", None), today))
        goal = al.next_year_goal(request.user, plan, first.replace(year=year))
    return render(request, "cards/year_end.html", {"y": y, "today": today, "years": years, "next": year + 1, "goal": goal, "recent": year >= today.year - 1})
