"""The bar at the top of a part of the app (credit cards, creditors, household, the farm, productivity…), its "All" box
with every page of that part, and the page where each person chooses what sits in their own bar.

A part is an Area: its pages in groups, which of them are in the bar until the person chooses, and where there's no bar.
Credit cards are listed in cards/nav.py, the three ledgers in core/ledger_nav.py, household, spending,
income, wallets, savings and contributors in core/money_nav.py, the farm in business/core/nav.py and
productivity in productivity/nav.py. On the farm a page may need a capability (its role's: business/core/access.py): whoever
hasn't got it never sees the page here.

A page is named by its url name, with ":arg" for one argument and "?a=b" for a filter: "card_entry_new:pay", "pick:lend",
"creditor_list?due=late". The person's choice is kept as those names (UserProfile.page_bars), so an address may change.
"""
import re
from dataclasses import dataclass, field
from functools import lru_cache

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
    groups: list                   # [(title, [(page, name, what it's for, icon, other words[, the capability it needs])])]
    usual: tuple                   # the bar until the person chooses: the first ON_PHONE show on a phone too (what's past MOST steps in for pages they can't open)
    short: dict                    # page: its name in the bar, where there's room for a word or two
    covers: dict                   # page: the url names it lights up for, besides its own
    pages: str                     # the url names that get this bar…
    forms: str                     # …but not these: one job at a time, with their own way back
    hint: str = ""                 # what to try when nothing is found
    home: str = ""                 # where "back" leads from the page that changes the bar
    choose: str = "page_bar"       # that page: each part's is under its own address, so its own menu and rules go with it
    ways_in: object = None         # request → the test a page's capability must pass, or None when this part isn't theirs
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
        _key, name, text, icon, words, *_needs = row
        short = self.short.get(key, name)
        return Page(key, url, gettext(name), gettext(text), icon, f"{name} {text} {words}".lower(), gettext(short))

    def may(self, key, can=None):
        needs = self.by_key[key][5:]
        return can is None or not needs or can(needs[0])

    def grouped(self, path="", can=None):
        """[(title, [Page])]: what the "All" box shows."""
        out = []
        for title, rows in self.groups:
            pages = [p for p in (self.page(row[0]) for row in rows if self.may(row[0], can)) if p]
            for p in pages:
                p.here = p.url == path
            if pages:
                out.append((str(title), pages))
        return out

    def usually(self, can=None):
        return [k for k in self.usual if self.may(k, can) and self.page(k)][:MOST]

    def chosen(self, user=None, can=None):
        """The pages in the bar, in order: the person's own, else the usual ones."""
        mine = getattr(getattr(user, "profile", None), "page_bars", None) or {}
        keys = mine.get(self.key) if isinstance(mine, dict) else None
        pages = [p for p in (self.page(k) for k in clean(self, keys) if self.may(k, can)) if p]
        return pages or [self.page(k) for k in self.usually(can)]

    def bar(self, name, user=None, can=None):
        """The bar on the page called `name`: exactly one page is lit, the page itself before one that covers it."""
        out = self.chosen(user, can)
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


@lru_cache(maxsize=1000)                                  # the bar and its "All" box ask for some 40 on every page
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
    from apps.business.core.nav import AREA as farm
    from apps.cards.nav import AREA as cards
    from apps.productivity.nav import AREA as work

    from .ledger_nav import AREAS as ledgers
    from .money_nav import AREAS as money

    return {a.key: a for a in (cards, *ledgers, *money, farm, work)}


def name_of(match):
    """The page a request is on, as pages are named here ("pick:lend", "business:ponds")."""
    if match is None:                          # stopped before it got to a page (no dashboard for them at all)
        return ""
    name = match.view_name or ""
    arg = match.kwargs.get({"pick": "kind", "people_order": "kind", "file_look": "key"}.get(name, ""))
    if arg:
        return f"{name}:{arg}"
    return f"{name}:one" if name == "work:exam" and match.kwargs else name       # (sitting one exam has the same name as the list)


def ways_in(area, request):
    """(whether this part is this person's, the test for a page's capability or None)."""
    if area.ways_in is None:
        return True, None
    can = area.ways_in(request)
    return can is not None, can


def area_of(name):
    """The part of the app whose bar this page has, or None."""
    if not name:
        return None
    return next((a for a in areas().values() if re.search(a.pages, name) and not re.search(a.forms, name)), None)


def choose_url(area):
    return reverse(area.choose, args=[] if ":" in area.choose else [area.key])


@login_required
def page_bar_view(request, area):
    """Choose what's in the bar: up to MOST pages, in the person's own order."""
    here = "business:" if request.path.startswith("/business/") else "work:" if request.path.startswith("/work/") else ""
    area = areas().get(area)
    if area is None or area.choose != f"{here}page_bar":        # (each under its own address: who may be there is checked by it)
        raise Http404
    yes, can = ways_in(area, request)
    if not yes:
        raise Http404
    back, page = reverse(area.home), choose_url(area)
    if request.method == "POST":
        profile = request.user.profile
        bars = dict(profile.page_bars) if isinstance(profile.page_bars, dict) else {}
        keys = [] if "usual" in request.POST else clean(area, request.POST.getlist("page"))
        if not keys and "usual" not in request.POST:
            messages.error(request, _("Pick at least one page for the bar."))
            return redirect(page)
        if keys and keys != area.usually(can):
            bars[area.key] = keys
        else:
            bars.pop(area.key, None)            # the usual ones: a page added to them later shows up by itself
        profile.page_bars = bars
        profile.save(update_fields=["page_bars"])
        messages.success(request, _("Saved. This is your bar now.") if keys else _("The usual bar is back."))
        return redirect(back)
    groups = area.grouped(can=can)
    return render(request, "core/page_bar.html", {
        "area": area, "back": back, "groups": groups, "on_phone": ON_PHONE, "most": MOST,
        "own": bool(clean(area, (request.user.profile.page_bars or {}).get(area.key))),
        "js": {"mine": [p.key for p in area.chosen(request.user, can)], "phone": ON_PHONE, "most": MOST,
               "pages": {p.key: {"name": p.name, "short": p.short} for _title, pages in groups for p in pages}},
    })
