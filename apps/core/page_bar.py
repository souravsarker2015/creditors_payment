"""The bar at the top of a part of the app (credit cards, creditors, debtors, shops), its "All" box with every page of that
part, and the page where each person chooses what sits in their own bar.

A part is an Area: its pages in groups, which of them are in the bar until the person chooses, and where there's no bar.
Credit cards are listed in cards/nav.py, the three ledgers in core/ledger_nav.py.

A page is named by its url name, with ":arg" for one argument and "?a=b" for a filter: "card_entry_new:pay", "pick:lend",
"creditor_list?due=late". The person's choice is kept as those names (UserProfile.page_bars), so an address may change.
"""
import re
from dataclasses import dataclass, field

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext, gettext as _

ON_PHONE = 4        # how many of the bar's pages a phone has room for, beside "All"
MOST = 7            # and a bigger screen


@dataclass
class Page:
    key: str
    url: str
    name: str
    text: str
    icon: str
    words: str = ""
    short: str = ""
    here: bool = False
    exact: bool = False
    phone: bool = True


@dataclass
class Area:
    key: str
    title: str                     # over the "All" box
    label: str                     # read out for the bar
    groups: list                   # [(title, [(page, name, what it's for, icon, other words)])]
    usual: tuple                   # the bar until the person chooses: the first ON_PHONE show on a phone too
    short: dict                    # page: its name in the bar, where there's room for a word or two
    covers: dict                   # page: the url names it lights up for, besides its own
    pages: str                     # the url names that get this bar…
    forms: str                     # …but not these: one job at a time, with their own way back
    hint: str = ""                 # what to try when nothing is found
    home: str = ""                 # where "back" leads from the page that changes the bar
    _by_key: dict = field(default_factory=dict, repr=False)

    @property
    def by_key(self):
        if not self._by_key:
            self._by_key = {row[0]: row for _title, rows in self.groups for row in rows}
        return self._by_key

    def page(self, key):
        """A page of this part in the language that's on, or None when there's no such page (any more)."""
        row = self.by_key.get(key)
        url = page_url(key) if row else ""
        if not url:
            return None
        _key, name, text, icon, words = row
        short = self.short.get(key, name)
        return Page(key, url, gettext(name), gettext(text), icon, f"{name} {text} {words}".lower(), gettext(short))

    def grouped(self, path=""):
        """[(title, [Page])]: what the "All" box shows."""
        out = []
        for title, rows in self.groups:
            pages = [p for p in (self.page(row[0]) for row in rows) if p]
            for p in pages:
                p.here = p.url == path
            out.append((str(title), pages))
        return out

    def chosen(self, user=None):
        """The pages in the bar, in order: the person's own, else the usual ones."""
        mine = getattr(getattr(user, "profile", None), "page_bars", None) or {}
        keys = mine.get(self.key) if isinstance(mine, dict) else None
        pages = [p for p in (self.page(k) for k in clean(self, keys)) if p]
        return pages or [p for p in (self.page(k) for k in self.usual) if p]

    def bar(self, name, user=None):
        """The bar on the page called `name`: exactly one page is lit, the page itself before one that covers it."""
        out = self.chosen(user)
        lit = next((p for p in out if p.key == name), None)
        if lit:
            lit.exact = True
        else:
            lit = next((p for p in out if p.key in self.covers and re.search(self.covers[p.key], name)), None)
        for i, p in enumerate(out):
            p.here, p.phone = p is lit, i < ON_PHONE
        return out


def clean(area, keys):
    """What was sent or kept, made safe: pages of this part only, once each, no more than fit."""
    if not isinstance(keys, (list, tuple)):
        return []
    return list(dict.fromkeys(k for k in keys if isinstance(k, str) and k in area.by_key))[:MOST]


def page_url(key):
    whole, _sep, query = key.partition("?")
    name, _sep, arg = whole.partition(":")
    for name, args in ((whole, []), (name, [arg])):          # the whole of it first: "business:feed_plan" has a ":" of its own
        try:
            return reverse(name, args=args) + (f"?{query}" if query else "")
        except NoReverseMatch:
            pass
    return ""


def areas():
    from apps.cards.nav import AREA as cards

    from .ledger_nav import AREAS as ledgers

    return {a.key: a for a in (cards, *ledgers)}


def name_of(match):
    """The page a request is on, as pages are named here ("pick:lend")."""
    name = getattr(match, "url_name", None) or ""
    if not name or match.namespaces:
        return ""
    return f"{name}:{match.kwargs['kind']}" if name == "pick" and match.kwargs.get("kind") else name


def area_of(name):
    """The part of the app whose bar this page has, or None."""
    if not name:
        return None
    return next((a for a in areas().values() if re.search(a.pages, name) and not re.search(a.forms, name)), None)


@login_required
def page_bar_view(request, area):
    """Choose what's in the bar: up to MOST pages, in the person's own order."""
    area = areas().get(area)
    if area is None:
        raise Http404
    back = reverse(area.home)
    if request.method == "POST":
        profile = request.user.profile
        bars = dict(profile.page_bars) if isinstance(profile.page_bars, dict) else {}
        keys = [] if "usual" in request.POST else clean(area, request.POST.getlist("page"))
        if not keys and "usual" not in request.POST:
            messages.error(request, _("Pick at least one page for the bar."))
            return redirect("page_bar", area=area.key)
        if keys and keys != list(area.usual):
            bars[area.key] = keys
        else:
            bars.pop(area.key, None)            # the usual ones: a page added to them later shows up by itself
        profile.page_bars = bars
        profile.save(update_fields=["page_bars"])
        messages.success(request, _("Saved. This is your bar now.") if keys else _("The usual bar is back."))
        return redirect(back)
    groups = area.grouped()
    return render(request, "core/page_bar.html", {
        "area": area, "back": back, "groups": groups, "on_phone": ON_PHONE, "most": MOST,
        "own": bool(clean(area, (request.user.profile.page_bars or {}).get(area.key))),
        "js": {"mine": [p.key for p in area.chosen(request.user)], "phone": ON_PHONE, "most": MOST,
               "pages": {p.key: {"name": p.name, "short": p.short} for _title, pages in groups for p in pages}},
    })
