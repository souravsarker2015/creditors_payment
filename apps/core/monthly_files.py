"""Your files every month: the PDFs and Excel sheets a person picked come with their email about the month (overview/month_mail.py).

What's picked is UserProfile.month_files ({"expenses": "pdf", …, "lang": "bn"}) and, for one wallet or one card, `month_file` on it. Nothing
is picked at first. Each file is asked of its own page, for last month, so it's the very file the Download menu gives, with the person's own
look (core/filelook.py). The admin says how many files one email may carry (ServerSettings.month_files_most; 0: nobody gets any).

Files show amounts, so whoever hides amounts in emails (hide_amounts_out) gets none.
"""
import io
import logging
import re
from dataclasses import dataclass, field

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.handlers.wsgi import WSGIRequest
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import resolve, reverse
from django.utils import timezone, translation
from django.utils.http import urlencode
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from . import filelang

log = logging.getLogger(__name__)
FORMATS = ("pdf", "xlsx")
MOST_BYTES = 12 * 1024 * 1024            # mail servers refuse much more than that


@dataclass
class File:
    key: str                              # "expenses", "wallet:5"
    name: str
    page: str
    query: object = None                  # (first day, last day) → the page's filters
    args: list = field(default_factory=list)
    picked: str = ""                      # "pdf", "xlsx" or ""
    of: object = None                     # the wallet or the card it's about

    @property
    def of_month(self):
        """Only the month that ended is in it; else how things stand that day."""
        return self.query is not None


def _days(first, last):
    return {"date_from": first.isoformat(), "date_to": last.isoformat()}


LISTS = (                                  # (area, key, page, its filters): what isn't about one wallet or card
    ("money", "money_report", gettext_lazy("Money report"), "money_report", lambda a, b: {"month": f"{a:%Y-%m}"}),
    ("money", "expenses", gettext_lazy("Expenses"), "expense_list", _days),
    ("household", "bazar", gettext_lazy("Bazar purchases"), "household_purchase_all", _days),
    ("household", "members", gettext_lazy("Family members"), "household_member_list", None),
    ("people", "creditors", gettext_lazy("Creditors list"), "creditor_list", None),
    ("people", "debtors", gettext_lazy("Debtors list"), "debtor_list", None),
    ("people", "shops", gettext_lazy("Shops list"), "shop_list", None),
    ("cards", "cards", gettext_lazy("My credit cards"), "card_list", None),
)
AREAS = (("money", gettext_lazy("Income and expenses")), ("people", gettext_lazy("Creditors, debtors, shops")), ("household", gettext_lazy("Household")),
         ("cards", gettext_lazy("Credit cards")))


def _profile(user):
    from apps.accounts.models import UserProfile

    return UserProfile.objects.get_or_create(user=user)[0]


def files(user, profile=None):
    """{area: [File]}: everything that can come along, with what was picked."""
    from apps.cards.models import Card
    from apps.wallets.models import Wallet

    kept = (profile or _profile(user)).month_files or {}
    out = {area: [] for area, _name in AREAS}
    for area, key, name, page, query in LISTS:
        out[area].append(File(key, name, page, query, picked=kept.get(key, "")))
    for w in Wallet.objects.filter(user=user, is_active=True):
        out["money"].append(File(f"wallet:{w.pk}", w.name, "wallet_detail", lambda a, b: {"when": "last"}, [w.pk], w.month_file, w))
    for c in Card.objects.filter(user=user, is_active=True):
        out["cards"].append(File(f"card:{c.pk}", _("%(card)s: the last bill") % {"card": c.name}, "card_export", None, [c.pk], c.month_file, c))
    for rows in out.values():
        for f in rows:
            f.picked = f.picked if f.picked in FORMATS else ""
    return out


def most():
    from apps.accounts.models import ServerSettings

    return ServerSettings.load().month_files_most


def language(profile):
    kept = (profile.month_files or {}).get("lang", "")
    return kept if kept in filelang.KNOWN else profile.language if profile.language in filelang.KNOWN else "en"


def _bill(card, day):
    """The filters for the newest bill made by then, or None when the card has none yet."""
    from apps.cards.services import card_state

    bill = card_state(card, day).bill
    return {"bill": bill.date.isoformat()} if bill else None


def _make(user, f, first, last):
    """(file name, bytes, type) of one file, asked of its own page as the person would; None when the page has nothing to give."""
    from django.contrib.sessions.backends.cache import SessionStore

    query = _bill(f.of, timezone.localdate()) if f.key.startswith("card:") else f.query(first, last) if f.query else {}
    if query is None:
        return None
    host = next((h for h in settings.ALLOWED_HOSTS if h and "*" not in h and not h.startswith(".")), "localhost")
    r = WSGIRequest({"REQUEST_METHOD": "GET", "PATH_INFO": reverse(f.page, args=f.args), "QUERY_STRING": urlencode({**query, "export": f.picked}),
                     "SERVER_NAME": host, "SERVER_PORT": "443", "wsgi.url_scheme": "https", "wsgi.input": io.BytesIO()})
    r.user, r.session, r.resolver_match = user, SessionStore(), resolve(r.path)
    got = r.resolver_match.func(r, *r.resolver_match.args, **r.resolver_match.kwargs)
    kind = got.headers.get("Content-Type", "")
    if got.status_code != 200 or not ("pdf" in kind or "sheet" in kind):
        return None
    name = re.search(r'filename="([^"]+)"', got.headers.get("Content-Disposition", ""))
    return name[1] if name else f"{f.key.replace(':', '-')}.{f.picked}", got.content, kind.split(";")[0]


@dataclass
class Made:
    files: list                            # [(name, bytes, type)]
    names: list                            # what they are, for the email's text
    left: list                             # what couldn't come along (too big, or it couldn't be made)


def make(user, first, last, profile=None):
    """The picked files for the month from `first` to `last`, in the language picked for them."""
    profile = profile or _profile(user)
    limit = most()
    if not limit or profile.hide_amounts_out:
        return Made([], [], [])
    made, size = Made([], [], []), 0
    with translation.override(language(profile)):
        wanted = [f for rows in files(user, profile).values() for f in rows if f.picked][:limit]
        for f in wanted:
            try:
                got = _make(user, f, first, last)
            except Exception:  # noqa: BLE001 — one file that can't be made never stops the email
                log.exception("monthly file %s of user %s", f.key, user.pk)
                made.left.append(str(f.name))
                continue
            if got is None:
                continue                      # nothing of that kind yet
            if size + len(got[1]) > MOST_BYTES:
                made.left.append(str(f.name))
                continue
            size += len(got[1])
            made.files.append(got)
            made.names.append(str(f.name))
    return made


# ── the page ──

def _ready(user, profile, s):
    """Why the files wouldn't come, or ""."""
    from . import jobs

    if not user.email:
        return "email"
    if profile.hide_amounts_out:
        return "hidden"
    return "" if s.month_email_on and jobs.background() else "off"


@login_required
def monthly_view(request):
    """Pick the files, their format and their language. One button sends them now, to see how they come."""
    from apps.accounts.models import ServerSettings, UserProfile

    s, profile = ServerSettings.load(), _profile(request.user)
    if not s.month_files_most:
        raise Http404
    every = files(request.user, profile)
    if request.method == "POST":
        picked = {f.key: request.POST[f"f_{f.key}"] for rows in every.values() for f in rows if request.POST.get(f"f_{f.key}") in FORMATS}
        if len(picked) > s.month_files_most:
            messages.error(request, ngettext("One email carries %(n)s file at most. Untick a few.", "One email carries %(n)s files at most. Untick a few.",
                                             s.month_files_most) % {"n": s.month_files_most})
            for rows in every.values():
                for f in rows:
                    f.picked = picked.get(f.key, "")
        else:
            lang = request.POST.get("lang", "")
            profile.month_files = {**{k: v for k, v in picked.items() if ":" not in k}, "lang": lang if lang in filelang.KNOWN else language(profile)}
            changes = {"month_files": profile.month_files}
            if picked and not profile.month_email:
                changes["month_email"] = True             # they come with that email
            UserProfile.objects.filter(pk=profile.pk).update(**changes)
            for rows in every.values():
                for f in rows:
                    if f.of is not None and f.of.month_file != picked.get(f.key, ""):
                        type(f.of).objects.filter(pk=f.of.pk).update(month_file=picked.get(f.key, ""))
            if "now" in request.POST:
                _send_now(request, bool(picked))
            else:
                messages.success(request, ngettext("Saved. %(n)s file comes with the email about each month.", "Saved. %(n)s files come with the email about each month.",
                                                   len(picked)) % {"n": len(picked)} if picked else _("Saved. No files come with the email."))
            return redirect("monthly_files")
    return render(request, "core/monthly_files.html", {
        "areas": [(name, every[area]) for area, name in AREAS if every[area]], "lang": language(profile), "most": s.month_files_most,
        "why": _ready(request.user, profile, s), "picked": sum(1 for rows in every.values() for f in rows if f.picked)})


def _send_now(request, any_picked):
    from django.core.cache import cache

    from apps.overview import month_mail

    if not any_picked:
        messages.info(request, _("Tick a file first."))
    elif _profile(request.user).hide_amounts_out:
        messages.error(request, _("You hide amounts in emails, so no files are sent."))
    elif not request.user.email:
        messages.error(request, _("Add your email under Account & security first."))
    elif not cache.add(f"monthly-files:{request.user.pk}", 1, 60):
        messages.info(request, _("One was sent a moment ago. Try again in a minute."))
    else:
        from apps.accounts.models import UserProfile

        kept = UserProfile.objects.filter(user=request.user).values_list("month_email_sent", flat=True).first() or ""
        done = month_mail.send(get_user_model().objects.get(pk=request.user.pk), force=True)
        UserProfile.objects.filter(user=request.user).update(month_email_sent=kept)          # the real one still comes on the 1st
        if done == "sent":
            messages.success(request, _("Sent to %(email)s. Look in your inbox.") % {"email": request.user.email})
        else:
            messages.error(request, _("The email couldn't be sent. Try again later."))
