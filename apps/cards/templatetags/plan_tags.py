"""For the pay plan's pages."""
from django import template

from apps.cards.choice import compare
from apps.cards.plan import held_done, wallet_done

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
