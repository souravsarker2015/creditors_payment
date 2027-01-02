"""Works without internet: the server side.

At a pond or in a village the signal comes and goes. The phone (service
worker in apps/core/pwa.py, page script static/js/offline.js) keeps a copy of
the pages you open, and when a save can't reach the server it keeps the entry
on the phone and sends it later. This module makes that safe:

* Every form the phone sends carries a one-off key (``_ft_key``). The first
  time a key arrives the save goes ahead and the key is remembered; if the
  same key comes again (the connection dropped after saving, or the queue
  sends it again) nothing is saved twice — the answer is the same as before.
* ``_ft_user`` says whose phone session made the entry, so an entry kept on
  a shared phone is never saved into someone else's account.
* A save sent from the queue (header ``X-FT-Replay``) gets a short JSON answer
  instead of a page: saved / needs fixing / needs sign-in. Its "Saved!"
  message is dropped; the phone shows one summary instead.
* Pages that are safe to keep on the phone are marked ``X-FT-Offline`` — and
  so are the lists a search or filter brings in (htmx), so a search done
  before still works with no signal.
* A page fetched in the background — kept for offline use (``X-FT-Warm``) or
  fetched ahead by the browser in case it's clicked (``Sec-Purpose: prefetch``)
  — says nothing to anyone: a message it would leave ("No pond has a running
  cycle…") would otherwise turn up on whatever page is opened next, even in
  another part of the app; and messages already waiting stay for the page
  the person really opens. A page fetched ahead that would say something, or
  redirect, isn't fetched ahead at all: the real click runs it.
"""
import json
import re
from datetime import timedelta

from django.contrib import messages
from django.contrib.messages.storage.base import BaseStorage
from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _

KEY, USER, REPLAY = "_ft_key", "_ft_user", "HTTP_X_FT_REPLAY"
KEEP_DAYS = 45
# Never kept on the phone, never queued: sign-in, admin, backups, downloads.
NOT_OFFLINE = ("/accounts/", "/admin/", "/backup/", "/core/my-data", "/i18n/", "/__debug__/")


def _is_replay(request):
    return request.META.get(REPLAY) == "1"


def _answer(request, ok, why="", location="", rev=None):
    out = {"ok": ok, "why": why, "location": location}
    if rev:
        out["rev"] = rev
    return JsonResponse(out)


def _rev(response):
    """The version a saved note or question is at now, for the page still open on it."""
    try:
        return json.loads(response.content).get("rev")
    except (ValueError, AttributeError):
        return None


class _Unsaid(BaseStorage):
    """The messages of a page fetched in the background: none shown on it, none kept for later."""

    def __init__(self, request, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.said = False

    def add(self, level, message, extra_tags=""):
        self.said = self.said or bool(message)

    def _get(self, *args, **kwargs):
        return [], True

    def _store(self, messages, response, *args, **kwargs):
        return []


def _fetched_ahead(request):
    """The browser fetching a page in case it's clicked (speculation rules: prefetch or prerender)."""
    return "prefetch" in (request.META.get("HTTP_SEC_PURPOSE", "") + request.META.get("HTTP_PURPOSE", "")).lower()


def _not_ahead():
    """Not a page to fetch ahead: the browser drops it, and the click asks again for real."""
    response = HttpResponse(status=503)
    response["Cache-Control"] = "no-store"
    return response


class OfflineMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if request.method == "POST" and user is not None and user.is_authenticated and KEY in request.POST:
            return self.keyed_save(request)
        real = getattr(request, "_messages", None)
        ahead = request.method == "GET" and _fetched_ahead(request)
        quiet = real is not None and request.method == "GET" and (ahead or request.META.get("HTTP_X_FT_WARM") == "1")
        if quiet:
            if ahead and len(real):        # something is waiting to be said: the page really opened says it
                return _not_ahead()
            request._messages = _Unsaid(request)
            try:
                response = self.get_response(request)
            finally:
                unsaid, request._messages = request._messages, real
            if ahead and (unsaid.said or 300 <= response.status_code < 400):
                return _not_ahead()
        else:
            response = self.get_response(request)
        if request.method == "GET" and user is not None and user.is_authenticated:
            self.mark_page(request, response)
        return response

    def keyed_save(self, request):
        from .models import OfflineReceipt

        key = request.POST.get(KEY, "")[:64]
        owner = request.POST.get(USER, "")
        replay = _is_replay(request)
        if owner and owner != str(request.user.pk):
            # Kept on this phone by someone else's session: never save it into this account.
            if replay:
                return _answer(request, False, "other-user")
            messages.error(request, _("That entry was made by another account on this phone, so it wasn't saved here."))
            return redirect(request.get_full_path())
        try:
            with transaction.atomic():   # a repeat key must not break an outer transaction
                receipt = OfflineReceipt.objects.create(user=request.user, key=key)
            if receipt.pk % 50 == 0:
                OfflineReceipt.objects.filter(created_at__lt=timezone.now() - timedelta(days=KEEP_DAYS)).delete()
        except IntegrityError:
            receipt = OfflineReceipt.objects.filter(user=request.user, key=key).first()
            if receipt and receipt.location:
                return _answer(request, True, "already", receipt.location) if replay else redirect(receipt.location)
            # The first copy is still being saved: try again in a moment.
            return _answer(request, False, "busy") if replay else redirect(request.get_full_path())

        response = self.get_response(request)
        if getattr(response, "ft_not_done", False):       # the PIN first (accounts/bigstep.py): the same entry can be sent again
            receipt.delete()
            return response
        status = response.status_code
        # Saved: a redirect after a form, or a non-page answer to a background save (a tick, a toggle…).
        background = 200 <= status < 300 and "text/html" not in (response.get("Content-Type") or "")
        if (300 <= status < 400 and not _to_login(response)) or background:
            receipt.location = response.get("Location", "")[:500] or request.POST.get("_ft_page", "")[:500] or "/"
            receipt.save(update_fields=["location"])
            if replay:
                _drop_messages(request)
                return _answer(request, True, "saved", receipt.location, _rev(response))
            return response
        # Not saved (errors on the form, signed out, refused…): forget the key so it can be sent again.
        receipt.delete()
        if not replay:
            return _already_gone(request) if status == 404 else response
        _drop_messages(request)
        if _to_login(response):
            return _answer(request, False, "signin")
        if status == 403:
            return _answer(request, False, "refused")
        if status == 404:                    # deleted meanwhile: sending it again can't help, and what's behind it in the queue must go on
            return _answer(request, False, "gone")
        if 200 <= status < 300 or 400 <= status < 500:
            return _answer(request, False, "fix")
        return _answer(request, False, "error")

    def mark_page(self, request, response):
        if (response.status_code == 200 and "text/html" in (response.get("Content-Type") or "")
                and not request.path.startswith(NOT_OFFLINE) and "export" not in request.GET):
            response["X-FT-Offline"] = "1"
            response["X-FT-Rev"] = getattr(request, "data_version", "")          # which changes it knows of: a kept copy from before one isn't fresh


def _already_gone(request):
    """Sent again from an old page or a second window, for something that's no longer there: that's what was
    wanted (or there's nothing left to save), so back to the page it came from rather than "page not found"."""
    page = request.POST.get("_ft_page", "")
    if not url_has_allowed_host_and_scheme(page, {request.get_host()}):
        page = "/"
    messages.info(request, _("That's already gone: it was deleted earlier, maybe in another window."))
    return redirect(page)


def _to_login(response):
    try:
        login = reverse("login")
    except NoReverseMatch:
        login = "/accounts/login/"
    return 300 <= response.status_code < 400 and response.get("Location", "").split("?")[0].endswith(login)


def _drop_messages(request):
    storage = messages.get_messages(request)
    for _m in storage:
        pass
    storage.used = True


# Pages that are never fetched ahead: sign-in, downloads, imports, background
# endpoints, and buttons that do something (empty, copy, cancel…).
SKIP_NAMES = re.compile(
    r"(^admin:|^djdt:|import|template|login|logout|signup|password|account_settings|server_settings|preferences|my_data|offline|backup|"
    r"^search$|^delete_check$|^work:cli$|manifest|service_worker|switch_business|default_dashboard|export|_ics$|^business:setup$|"
    r"page_bar$|preview|quick|empty|copy|cancel|access_admin|budget_edit|two_factor|quick_lock|passkey|^pin_|^security_|^trusted_|^safety_|^user_|:api_|^work:share$|^share_in$|^work:note_go$|^work:note_today$|_weather$|^sign_out|^money_reminders$|^card_alerts$|^people_set_off$|^people_room$|^wallet_check(_read)?$|^year_budgets$|^pay_back_save$|^extra_money_save$|^no_income_save$|^big_cost_put$|^gift_event$|^wallet_match_start$|^message_words$|^card_match_start$|^household_now$|^work:diagram_new$|^work:deck_new$|^work:exam_new$|^work:path_example$|^work:roadmap_example$|^work:roadmap_json$|^card_emi_new$|^card_offer_add$|^card_refund_add$|^card_paper_add$|^card_first_any$|^card_charge_sms$|^card_sms(_save)?$|^card_colours$|^card_calendar$|^card_merchant_page$|^card_cap_save$|^card_summary_email$|^card_repeat_not$|^card_repeat_group$|^card_repeat_check$|^card_plan_goal$|^card_plan_ai$|^card_plan_income$|^card_emi_terms$|^notifications_(panel|count|read_all|clear|settings|push|push_test)$|^api_(status|health)$|^favicon$|^robots$)"
)
MORE_LIMIT = 400


def offline_pages_view(request):
    """The pages to keep on this phone for when there's no signal.

    ``pages``: the everyday forms, with names (kept fresh on any connection,
    and listed on the offline screen). ``more``: every other page of the app
    the person can open, and the pages of their people, ponds, loans… (kept on
    Wi-Fi, or when they tap "Save everything now")."""
    if not request.user.is_authenticated:
        return JsonResponse({"pages": [], "more": []}, status=401)
    from apps.business.core.access import BUSINESS, PERSONAL, active_membership, can, has_dashboard

    user = request.user
    personal = has_dashboard(user, PERSONAL)
    m = active_membership(request) if has_dashboard(user, BUSINESS) else None
    pages, seen = [], set()

    def add(label, name, *args):
        try:
            url = reverse(name, args=args)
        except NoReverseMatch:
            return
        if url not in seen:
            seen.add(url)
            pages.append({"url": url, "label": str(label)})

    if personal:
        today = timezone.localdate()
        add(_("Home"), "home")
        add(_("New Expense"), "expense_create")
        add(_("Move money"), "wallet_transfer")
        add(_("Household (Bazar)"), "household_month_detail", today.year, today.month)
        for kind, label in (("income", _("I got money")), ("borrow", _("I borrowed")), ("repay", _("I paid back")),
                            ("lend", _("I lent")), ("collect", _("I got it back")), ("shop", _("Shop Dues"))):
            add(label, "pick", kind)
        from apps.cards.models import Card

        if Card.objects.filter(user=user, is_active=True).exists():
            add(_("Lost a card?"), "card_lost_any")           # the bank's number, where there may be no internet
        for p in _people(user):
            if p["url"] not in seen:
                seen.add(p["url"])
                pages.append(p)
    if m is not None and can(m, "enter_data"):
        add(m.business.name, "business:home")
        add(_("Ponds"), "business:ponds")
        add(_("Feeding"), "business:feed_usage_bulk")
        add(_("Water"), "business:water_check")
        add(_("New sale"), "business:sale_add")
        add(_("Feed bought"), "business:feed_purchases_add")
        add(_("Work sheet"), "business:staff_work")
        add(_("Task or reminder"), "business:calendar_add")
        if can(m, "view_finance"):
            add(_("Money in or out"), "business:transaction_add")
            add(_("Baki payment"), "business:payment_add")
            add(_("Family income"), "business:family_income_add")
        from apps.business.ponds.models import CultureCycle, CycleStatus

        for c in (CultureCycle.objects.filter(business=m.business, status=CycleStatus.RUNNING)
                  .select_related("pond").order_by("pond__name")[:12]):
            add(c.pond.name, "business:cycle_detail", c.pk)

    add(_("Use without internet"), "offline_settings")
    from apps.productivity.access import can_use as can_use_work

    work = can_use_work(user)
    more = [u for u in _every_page(personal, m is not None, work) + _detail_pages(user, personal, m, work) if u not in seen]
    more = list(dict.fromkeys(more))[:MORE_LIMIT]
    # "start": where the installed app opens (for someone with only the farm it leads to the farm).
    # "fallback": the "You're offline" screen, in this person's language.
    return JsonResponse({"pages": pages, "more": more, "start": reverse("home"), "fallback": reverse("offline")})


def _every_page(personal, business, work=False):
    """Every page of the app that needs nothing but its address."""
    from django.urls import URLPattern, URLResolver, get_resolver

    names = []

    def walk(patterns, ns=""):
        for p in patterns:
            if isinstance(p, URLResolver):
                walk(p.url_patterns, (f"{ns}:" if ns and p.namespace else ns) + (p.namespace or "") if p.namespace else ns)
            elif isinstance(p, URLPattern) and p.name and not p.pattern.converters:
                names.append(f"{ns}:{p.name}" if ns else p.name)

    walk(get_resolver().url_patterns)
    urls = []
    for name in names:
        if SKIP_NAMES.search(name):
            continue
        if name.startswith("business:") and not business:
            continue
        if name.startswith("work:"):   # Productivity: only for people who can open it
            if not work:
                continue
        elif not name.startswith("business:") and not personal:
            continue
        try:
            urls.append(reverse(name))
        except NoReverseMatch:
            pass
    return urls


def _detail_pages(user, personal, membership, work=False):
    """The pages of each person, pond, loan… — newest and most used first."""
    urls = []

    def each(name, rows, *, cap=60):
        for pk in list(rows)[:cap]:
            try:
                urls.append(reverse(name, args=[pk]))
            except NoReverseMatch:
                return

    if personal:
        from apps.contributors.models import Contributor, GiftPerson
        from apps.creditors.models import Creditor
        from apps.debtors.models import Debtor, Trip
        from apps.goals.models import Samity, SavingsGoal
        from apps.household.models import HouseholdMember
        from apps.income.models import IncomeSource
        from apps.shops.models import Shop
        from apps.wallets.models import Wallet

        for model, name in ((Creditor, "creditor_detail"), (Debtor, "debtor_detail"), (Shop, "shop_detail"),
                            (IncomeSource, "income_source_detail"), (Contributor, "contributor_detail"),
                            (HouseholdMember, "household_member_detail"), (SavingsGoal, "goal_detail"), (Samity, "samity_detail"), (Trip, "trip_detail"), (GiftPerson, "gift_person"), (Wallet, "wallet_detail")):
            on = {"done_on": None} if model is Trip else {} if model is GiftPerson else {"is_active": True}
            each(name, model.objects.filter(user=user, **on).order_by("-pk").values_list("pk", flat=True))
        today = timezone.localdate()
        for back in (1, 2):
            y, mth = today.year, today.month - back
            while mth < 1:
                y, mth = y - 1, mth + 12
            urls.append(reverse("household_month_detail", args=[y, mth]))

    if membership is not None:
        from apps.business.reports.views import REPORTS

        b = membership.business
        for kind, *_rest in REPORTS:
            urls.append(reverse("business:report", args=[kind]))
        specs = [
            ("business:pond_detail", "apps.business.ponds.models", "Pond", {}),
            ("business:cycle_detail", "apps.business.ponds.models", "CultureCycle", {}),
            ("business:loan_detail", "apps.business.loans.models", "Loan", {"closed_on__isnull": True}),
            ("business:account_detail", "apps.business.finance.models", "Account", {}),
            ("business:staff_worker", "apps.business.staff.models", "Worker", {"left_on__isnull": True}),
            ("business:equipment_detail", "apps.business.assets.models", "Equipment", {}),
            ("business:supply_detail", "apps.business.supplies.models", "SupplyItem", {}),
            ("business:partner_detail", "apps.business.partners.models", "Partner", {}),
            ("business:sale_detail", "apps.business.sales.models", "FishSale", {}),
        ]
        from importlib import import_module

        for name, module, model_name, filters in specs:
            try:
                model = getattr(import_module(module), model_name)
            except (ImportError, AttributeError):
                continue
            each(name, model.objects.filter(business=b, **filters).order_by("-pk").values_list("pk", flat=True), cap=30)

    if work:      # the job search's open applications: the questions and notes to read just before an interview
        from apps.productivity.models import OPEN_STAGES, JobApplication

        each("work:job", JobApplication.objects.filter(owner=user, stage__in=OPEN_STAGES).order_by("-updated_at").values_list("pk", flat=True), cap=30)
        # exam notes to revise anywhere: the review page holds the questions for the subject's board and overview too
        from apps.productivity.models import ExamSubject, Note

        subjects = list(ExamSubject.objects.filter(owner=user).order_by("-updated_at").values_list("pk", flat=True)[:20])
        for name in ("work:exam_review", "work:exam_subject", "work:exam_overview"):
            each(name, subjects)
        each("work:note", Note.objects.filter(owner=user, is_archived=False, is_template=False).order_by("-is_pinned", "-updated_at").values_list("pk", flat=True), cap=40)
    return urls


def _people(user, limit=12):
    """The people and sources written to most recently: their pages hold the entry form."""
    from django.db.models import Max

    from apps.creditors.models import Creditor
    from apps.debtors.models import Debtor
    from apps.income.models import IncomeSource
    from apps.shops.models import Shop

    rows = []
    for model, name in ((Creditor, "creditor_detail"), (Debtor, "debtor_detail"), (Shop, "shop_detail"), (IncomeSource, "income_source_detail")):
        for o in model.objects.filter(user=user, is_active=True).annotate(last=Max("transactions__date")).order_by("-last")[:limit]:
            rows.append((o.last, o.name, reverse(name, args=[o.pk])))
    rows.sort(key=lambda r: (r[0] is not None, r[0]), reverse=True)
    return [{"url": url, "label": label} for _last, label, url in rows[:limit]]


def offline_settings_view(request):
    """"Use without internet": what's kept on this phone, what's waiting,
    and a button to keep everything ready now."""
    from django.contrib.auth.views import redirect_to_login
    from django.shortcuts import render

    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path())
    return render(request, "core/offline_settings.html")
