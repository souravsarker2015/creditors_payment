"""For the pay plan's pages."""
from django import template

from apps.cards.choice import compare, via_key
from apps.cards.plan import held_done, wallet_done
from apps.cards.risk import step as risk_step

register = template.Library()


@register.simple_tag
def wallet_done_url(bill, part, back):
    """Where "Mark as done" goes for a step through bKash, Nagad… (plan.wallet_done)."""
    return wallet_done(bill, part, back)


@register.simple_tag
def held_done_url(bill, part, back):
    """…and for card money waiting in a wallet (plan.held_done)."""
    return held_done(bill, part, back)


@register.simple_tag
def who_for(plan, step):
    """The merchants beside each other for this step (choice.Compare), or None."""
    return compare(getattr(plan, "setup", None), step, plan.by_day) if plan else None


@register.simple_tag
def risk_for(plan, step):
    """Would this step put more with that merchant than their limit? (risk.Step), or None."""
    return risk_step(plan, step) if plan else None


@register.simple_tag
def step_keys(step):
    """The bills a step pays, as card_plan keeps them (choice.via_key)."""
    return list(dict.fromkeys(via_key(b.card, b.date) for b, _p in step.items))


@register.filter
def taka_short(value):
    """2.1L · 38k · 950: an amount over a narrow bar (the whole one is beside it for screen readers)."""
    from decimal import Decimal

    from django.utils.translation import gettext as _

    v = Decimal(value or 0)
    n = lambda x: f"{x:.1f}".rstrip("0").rstrip(".")
    if v >= 99_950:
        return _("%(n)sL") % {"n": n(v / 100_000) if v < 995_000 else f"{v / 100_000:.0f}"}
    return _("%(n)sk") % {"n": n(v / 1000) if v < 9950 else f"{v / 1000:.0f}"} if v >= 1000 else f"{v:.0f}"


@register.filter
def nth(day):
    """20 → "20th" in English; other languages have their own words around the number."""
    from django.utils.translation import get_language

    if not (get_language() or "en").startswith("en"):
        return day
    return f"{day}{'th' if day % 100 in (11, 12, 13) else {1: 'st', 2: 'nd', 3: 'rd'}.get(day % 10, 'th')}"


@register.filter
def pct(rate):
    """1.50 → 1.5 (a merchant's cut, as in the messages to them)."""
    from ..lower_cut import pct as say

    return say(rate) if rate is not None else ""
