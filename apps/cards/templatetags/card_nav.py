"""The bar on every credit card page, and its "All" box (cards/nav.py)."""
from django import template

from apps.cards import nav

register = template.Library()


@register.inclusion_tag("cards/_nav.html", takes_context=True)
def card_nav(context):
    request = context.get("request")
    pages = nav.bar(getattr(request, "resolver_match", None)) if request is not None and request.user.is_authenticated else None
    return {"bar": pages, "groups": nav.groups(request.path) if pages else [], "request": request}
