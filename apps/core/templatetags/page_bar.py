"""The bar at the top of a part of the app, and its "All" box (core/page_bar.py)."""
from django import template

from apps.core import page_bar as pb

register = template.Library()


@register.inclusion_tag("partials/page_bar.html", takes_context=True)
def page_bar(context):
    request = context.get("request")
    if request is None or not getattr(request, "user", None) or not request.user.is_authenticated:
        return {"bar": None}
    name = pb.name_of(getattr(request, "resolver_match", None))
    area = pb.area_of(name)
    yes, can = pb.ways_in(area, request) if area else (False, None)
    if not yes:
        return {"bar": None}
    return {"area": area, "bar": area.bar(name, request.user, can), "groups": area.grouped(request.path, can), "choose": pb.choose_url(area),
            "request": request}
