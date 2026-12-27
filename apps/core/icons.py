"""The app's icons, looked up by name. The drawings are written in templates/partials/icon_set.html (the farm's own in
business/partials/icon_set.html) as one long "if this name … else if that one"; a page has a hundred or more icons, and going
through that list for each was a good part of drawing it. So the files are read once, into a dictionary.

A new icon: a line in icon_set.html, like the others."""
import re
from functools import lru_cache

from django.template.loader import get_template
from django.utils.html import strip_spaces_between_tags
from django.utils.safestring import mark_safe

LINE = re.compile(r'name == "([\w-]+)" %\}(.*?)(?=\{% (?:elif|else|endif))', re.S)


@lru_cache(maxsize=None)
def table(farm=False):
    """{name: its <svg>}."""
    with open(get_template("business/partials/icon_set.html" if farm else "partials/icon_set.html").origin.name, encoding="utf-8") as f:
        source = f.read()
    out = {}
    for name, svg in LINE.findall(source):
        out.setdefault(name, mark_safe(strip_spaces_between_tags(svg.strip())))       # drawn twice: the first counts
    return out


def svg(name, farm=False):
    """The icon, or nothing for a name there isn't."""
    name = str(name or "")
    return (table(True).get(name) if farm else None) or table().get(name, "")
