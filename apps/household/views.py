import calendar
from datetime import date, timedelta
from decimal import Decimal

from django.shortcuts import render, redirect, get_object_or_404
from apps.core.templatetags.ui import plain_amount
from django.urls import reverse
from django.http import Http404, HttpResponse
from django.utils import timezone
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Sum, Count, DecimalField, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.utils import dateformat
from apps.core import nudges, serials
from apps.core.contact import history as contact_history
from apps.core.contact import What, account_sent
from apps.core.exports import query_pairs, respond, wanted
from apps.core.dates import parse_date
from django.utils.translation import gettext as _, gettext_lazy, ngettext, pgettext

from apps.core.templatetags.ui import bd_number, money
from apps.trash.undo import delete_with_undo
from .models import HouseholdCategory, HouseholdMember, Purchase, Settlement, next_member_color
from apps.budgets.models import Budget, BudgetScope
from apps.budgets.services import status as budget_status
from apps.core.flow import warn_if_overpaid
from apps.core.stats import month_compare, month_start, ranked, total, trend_summary, whole
from apps.core.status import apply_status_filter, delete_record, toggle_active
from . import month_end as me, report
from .forms import HouseholdCategoryForm, HouseholdMemberForm, PurchaseForm, SettlementForm
from apps.core.ledger_views import party_search, _build_pagination_window, _csv_response, _last_12_month_starts, _parse_year_month, _period_label, _render_statement, _row_value  # shared by every ledger app
from apps.wallets.services import warn_if_short


MONTH_CHOICES = [(i, date(2000, i, 1)) for i in range(1, 13)]


def _shown_period(year, month):
    """The year and month picked, in words, for a file's "Showing:" line."""
    return [_period_label(year, month)] if year else [dateformat.format(date(2000, month, 1), "F")] if month else []


PURCHASE_LIST_SORT_OPTIONS = [
    ("-month", gettext_lazy("Month (Newest First)")),
    ("month", gettext_lazy("Month (Oldest First)")),
    ("-total", gettext_lazy("Total Spent (High to Low)")),
    ("total", gettext_lazy("Total Spent (Low to High)")),
]
PURCHASE_LIST_SORT_FIELDS = {
    "-month": ["-month"],
    "month": ["month"],
    "-total": ["-total"],
    "total": ["total"],
}

MEMBER_SORT_OPTIONS = [
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
    ("-balance", gettext_lazy("You owe most first")),
    ("balance", gettext_lazy("You owe least first")),
]

CATEGORY_SORT_OPTIONS = [
    ("-total", gettext_lazy("Total Spent (High to Low)")),
    ("total", gettext_lazy("Total Spent (Low to High)")),
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
]
CATEGORY_SORT_FIELDS = {
    "-total": ["-total"],
    "total": ["total"],
    "name": ["category__name"],
    "-name": ["-category__name"],
}


def _budget_alert(request, purchase):
    """Warn right away when this purchase pushed the bazar budget near or past its limit."""
    from apps.budgets.services import alert_message

    if purchase.date.replace(day=1) != timezone.localdate().replace(day=1):
        return
    note = alert_message(request.user, bazar=True)
    if note:
        messages.warning(request, note)


@login_required
def dashboard_view(request):
    purchases = request.user.household_purchases.all()

    total_spent = purchases.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    total_settled = Settlement.objects.filter(member__user=request.user).aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    outstanding_to_members = sum(
        (m.balance_due for m in request.user.household_members.filter(is_active=True).with_balances() if m.balance_due > 0),   # (inactive: set aside)
        0,
    )

    today = timezone.localdate()
    this_month_spent = purchases.filter(date__year=today.year, date__month=today.month).aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    category_totals = (
        purchases.values("category__name")
        .annotate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())))
        .order_by("-total")
    )
    category_labels = [row["category__name"] or _("Uncategorized") for row in category_totals if row["total"] > 0]
    category_data = [float(row["total"]) for row in category_totals if row["total"] > 0]

    recent_purchases = purchases.select_related("buyer", "category", "card_entry__card").order_by("-date", "-created_at")[:10]

    # Rolling 12-month spending trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        purchases.filter(date__gte=month_starts[0])
        .annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(total=Sum("amount"))
    )
    total_by_month = {row["month"]: row["total"] for row in monthly_totals}
    trend_labels = month_starts
    trend_spent = [float(total_by_month.get(d, 0) or 0) for d in month_starts]

    members_owed = sorted(
        (m for m in request.user.household_members.filter(is_active=True).with_balances() if m.balance_due > 0),
        key=lambda m: -m.balance_due,
    )
    this_start = month_start(today)
    this_month_qs = purchases.filter(date__gte=this_start, date__lte=today)

    bazar_budget = Budget.objects.filter(user=request.user, scope=BudgetScope.BAZAR).first()

    context = {
        "bazar_budget": budget_status(bazar_budget) if bazar_budget else None,
        "month": month_compare(purchases),
        "fronted_this_month": total(this_month_qs.filter(buyer__isnull=False)),
        "purchases_this_month": this_month_qs.count(),
        "members_owed": members_owed[:6],
        "members_owed_count": len(members_owed),
        "category_rank": ranked([
            (row["category__name"] or _("Uncategorized"), row["total"], None)
            for row in purchases.values("category__name").annotate(total=Sum("amount"))
        ]),
        "trend_summary": trend_summary(trend_spent, month_starts),
        "total_spent": total_spent,
        "total_settled": total_settled,
        "outstanding_to_members": outstanding_to_members,
        "this_month_spent": this_month_spent,
        "category_labels": category_labels,
        "category_data": category_data,
        "trend_labels": trend_labels,
        "trend_spent": trend_spent,
        "recent_purchases": recent_purchases,
        "today": today,
        "current_year": today.year,
        "current_month": today.month,
    }
    return render(request, "household/dashboard.html", context)


@login_required
def purchase_list_view(request):
    sort = request.GET.get("sort", "-month")
    if sort not in PURCHASE_LIST_SORT_FIELDS:
        sort = "-month"

    monthly = (
        request.user.household_purchases.annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(
            total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())),
            count=Count("id"),
        )
        .order_by(*PURCHASE_LIST_SORT_FIELDS[sort])
    )

    if wanted(request):
        return respond(report.months(request.user, list(monthly)), wanted(request), request)

    paginator = Paginator(monthly, 9)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    total_spent = request.user.household_purchases.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]
    total_settled = Settlement.objects.filter(member__user=request.user).aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]
    outstanding_to_members = sum(
        (m.balance_due for m in request.user.household_members.filter(is_active=True).with_balances() if m.balance_due > 0),   # (inactive: set aside)
        0,
    )

    today = timezone.localdate()

    base_query = request.GET.copy()
    base_query.pop("page", None)
    base_query_string = base_query.urlencode()

    context = {
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "total_spent": total_spent,
        "total_settled": total_settled,
        "outstanding_to_members": outstanding_to_members,
        "current_year": today.year,
        "current_month": today.month,
        "sort": sort,
        "sort_options": PURCHASE_LIST_SORT_OPTIONS,
        "base_query_string": base_query_string,
    }
    return render(request, "household/purchase_list.html", {**context, "dl_pairs": query_pairs(request)})


ALL_PURCHASES_PAGE_SIZE = 20
ALL_PURCHASES_SORT_OPTIONS = [
    ("-date", gettext_lazy("Newest first")),
    ("date", gettext_lazy("Oldest first")),
    ("-amount", gettext_lazy("Amount (High to Low)")),
    ("amount", gettext_lazy("Amount (Low to High)")),
]
ALL_PURCHASES_SORT_FIELDS = {
    "-date": ["-date", "-created_at"],
    "date": ["date", "created_at"],
    "-amount": ["-amount", "-date"],
    "amount": ["amount", "-date"],
}


def _back_to(request):
    """A `next` page on this site to return to after editing or deleting, if given."""
    from django.utils.http import url_has_allowed_host_and_scheme

    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return ""


def _iso_date(raw):
    return parse_date((raw or "").strip())


@login_required
def purchase_all_view(request):
    """Every bazar purchase in one list, filtered and paged on the server."""
    user = request.user
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    paid = request.GET.get("paid", "").strip()
    date_from, date_to = _iso_date(request.GET.get("date_from")), _iso_date(request.GET.get("date_to"))
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from
    sort = request.GET.get("sort", "-date")
    if sort not in ALL_PURCHASES_SORT_FIELDS:
        sort = "-date"

    categories = user.household_categories.order_by("name")
    members = user.household_members.order_by(*serials.first("name"))
    purchases = user.household_purchases.select_related("buyer", "category", "wallet", "card_entry__card")
    if q:
        purchases = purchases.filter(Q(description__icontains=q) | Q(category__name__icontains=q) | Q(buyer__name__icontains=q))
    if category == "none":
        purchases = purchases.filter(category__isnull=True)
    elif category.isdigit() and categories.filter(pk=category).exists():
        purchases = purchases.filter(category_id=int(category))
    else:
        category = ""
    if paid == "me":
        purchases = purchases.filter(buyer__isnull=True)
    elif paid.isdigit() and members.filter(pk=paid).exists():
        purchases = purchases.filter(buyer_id=int(paid))
    else:
        paid = ""
    if date_from:
        purchases = purchases.filter(date__gte=date_from)
    if date_to:
        purchases = purchases.filter(date__lte=date_to)
    purchases = purchases.order_by(*ALL_PURCHASES_SORT_FIELDS[sort])

    if wanted(request):
        shown = [report.period(date_from, date_to),
                 category and f"{_('Category')}: " + (_("No category") if category == "none" else categories.get(pk=category).name),
                 paid and f"{pgettext('a person', 'Paid by')}: " + (_("Me") if paid == "me" else members.get(pk=paid).name), q and f"{_('Search')}: “{q}”"]
        return respond(report.purchases(user, purchases, [x for x in shown if x], asked=[q, *(c.name for c in categories), *(m.name for m in members)]), wanted(request), request)

    summary = purchases.aggregate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())), count=Count("id"))
    page_obj = Paginator(purchases, ALL_PURCHASES_PAGE_SIZE).get_page(request.GET.get("page"))
    base_query = request.GET.copy()
    base_query.pop("page", None)
    today = timezone.localdate()
    filtered = bool(q or category or paid or date_from or date_to)
    first = month_start(today)
    before = first - timezone.timedelta(days=1)
    periods = []
    for name, a, b in ((_("All"), None, None), (_("This month"), first, today), (_("Last month"), before.replace(day=1), before),
                       (_("This year"), today.replace(month=1, day=1), today)):
        params = request.GET.copy()
        for k in ("page", "export", "date_from", "date_to"):
            params.pop(k, None)
        if a:
            params["date_from"], params["date_to"] = a.isoformat(), b.isoformat()
        periods.append({"name": name, "on": (date_from, date_to) == (a, b), "query": params.urlencode()})
    # who paid, as coloured chips above the list (one tap filters): the members who paid for anything, most first
    member_chips = list(members.annotate(n=Count("purchases")).filter(n__gt=0).order_by("-n", "name"))
    return render(request, "household/purchase_all.html", {
        "dl_pairs": query_pairs(request),
        "member_chips": member_chips, "periods": periods,
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "base_query_string": base_query.urlencode(),
        "total": summary["total"],
        "count": summary["count"],
        "average": whole(summary["total"] / summary["count"]) if summary["count"] else 0,
        "q": q, "category": category, "paid": paid,
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
        "sort": sort, "sort_options": ALL_PURCHASES_SORT_OPTIONS,
        "categories": categories, "members": members,
        "selected_category": next((c for c in categories if str(c.pk) == category), None),
        "selected_member": next((m for m in members if str(m.pk) == paid), None),
        "filtered": filtered,
        "has_filters": bool(category or paid or date_from or date_to),
        "current_year": today.year, "current_month": today.month,
    })


@login_required
def now_view(request):
    """This month's page with the form open: "Add bazar" from anywhere (?paid=<member> when they paid for it)."""
    today = timezone.localdate()
    query = f"?{request.GET.urlencode()}" if request.GET else ""
    return redirect(reverse("household_month_detail", args=[today.year, today.month]) + query + "#record")


@login_required
def month_detail_view(request, year, month):
    if not 1 <= month <= 12 or not 1900 <= year <= 2200:
        raise Http404("Invalid month.")

    today = timezone.localdate()

    if request.method == "POST":
        form = PurchaseForm(request.POST, request.FILES, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                purchase = form.save(commit=False)
                purchase.user = request.user
                purchase.save()
                form.save_m2m()
                form.save_card(purchase)
            messages.success(request, _("Purchase of ৳%(amount)s recorded.") % {"amount": plain_amount(purchase.amount)})
            form.card_messages(request)
            _budget_alert(request, purchase)
            if not purchase.buyer_id:
                warn_if_short(request, purchase.wallet_id)
            return redirect("household_month_detail", year=purchase.date.year, month=purchase.date.month)
    else:
        if year == today.year and month == today.month:
            initial_date = today
        else:
            initial_date = date(year, month, 1)
        paid = request.GET.get("paid", "")
        buyer = request.user.household_members.filter(pk=paid, is_active=True).first() if paid.isdigit() else None
        form = PurchaseForm(user=request.user, initial={"date": initial_date, **({"buyer": buyer.pk} if buyer else {})})

    purchases = (
        request.user.household_purchases.filter(date__year=year, date__month=month)
        .select_related("buyer", "category", "card_entry__card")
        .order_by("-date", "-created_at")
    )
    total_spent = purchases.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    month_label = date(year, month, 1)
    _first_weekday, last_day = calendar.monthrange(year, month)
    prev_month = date(year, month, 1) - timezone.timedelta(days=1)
    next_month_first = date(year, month, last_day) + timezone.timedelta(days=1)

    context = {
        "year": year,
        "month": month,
        "month_label": month_label,
        "purchases": purchases,
        "total_spent": total_spent,
        "form": form,
        "prev_year": prev_month.year,
        "prev_month": prev_month.month,
        "next_year": next_month_first.year,
        "next_month": next_month_first.month,
    }
    return render(request, "household/month_detail.html", context)


@login_required
def purchase_edit_view(request, pk):
    purchase = get_object_or_404(Purchase, pk=pk, user=request.user)
    if request.method == "POST":
        form = PurchaseForm(request.POST, request.FILES, instance=purchase, user=request.user)
        if form.is_valid():
            with transaction.atomic():
                form.save()
                form.save_card(form.instance)
            messages.success(request, _("Purchase updated."))
            form.card_messages(request)
            _budget_alert(request, form.instance)
            if not form.instance.buyer_id:
                warn_if_short(request, form.instance.wallet_id)
            return redirect(_back_to(request) or reverse("household_month_detail", kwargs={"year": purchase.date.year, "month": purchase.date.month}))
    else:
        form = PurchaseForm(instance=purchase, user=request.user)
    return render(
        request,
        "household/household_form.html",
        {
            "form": form,
            "title": _("Edit Purchase"),
            "back_url": _back_to(request) or f"/household/purchases/{purchase.date.year}/{purchase.date.month}/",
        },
    )


@login_required
@require_POST
def purchase_delete_view(request, pk):
    purchase = get_object_or_404(Purchase, pk=pk, user=request.user)
    year, month, amount = purchase.date.year, purchase.date.month, purchase.amount
    delete_with_undo(request, purchase, _("Purchase of ৳%(amount)s deleted.") % {"amount": plain_amount(amount)},
                     label=f"{purchase.category or _('No category')} · {money(amount)} · {purchase.date:%d %b %Y}",
                     back_url=reverse("household_month_detail", kwargs={"year": year, "month": month}))
    return redirect(_back_to(request) or reverse("household_month_detail", kwargs={"year": year, "month": month}))


def _member_tabs(request, everyone):
    """(status, tab, [{key, name, n, on, query}], the members of the tab that's open). An empty tab isn't shown."""
    used = [m for m in everyone if m.is_active]
    sets = {"": used, "owe": [m for m in used if m.balance_due > 0], "paid": [m for m in used if m.total_spent > 0 and m.balance_due <= 0],
            "inactive": [m for m in everyone if not m.is_active], "all": everyone}
    status = request.GET.get("status", "")
    tab = status if status in ("inactive", "all") else request.GET.get("show", "") if request.GET.get("show") in ("owe", "paid") else ""
    names = (("", pgettext("list tab", "In use")), ("owe", pgettext("tab", "You owe")), ("paid", _("Paid up")), ("inactive", _("Inactive")), ("all", _("All")))
    tabs = []
    for key, name in names:
        if key and key != tab and (not sets[key] or (key == "all" and len(everyone) == len(used))):
            continue
        q = request.GET.copy()
        for k in ("page", "export", "status", "show"):
            q.pop(k, None)
        if key:
            q["status" if key in ("inactive", "all") else "show"] = key
        tabs.append({"key": key, "name": name, "n": len(sets[key]), "on": key == tab, "query": q.urlencode()})
    return (tab if tab in ("inactive", "all") else "active"), tab, tabs, list(sets[tab])


@login_required
def member_list_view(request):
    search_query = request.GET.get("q", "").strip()
    members_qs = request.user.household_members.with_balances()
    if search_query:
        members_qs = party_search(members_qs, search_query)
    everyone = list(members_qs)
    status, tab, tabs, members = _member_tabs(request, everyone)
    for m in members:
        spent = m.total_spent
        m.overpaid = max(-m.balance_due, 0)
        m.settle_percent = min(100, int((m.total_settled / spent) * 100)) if spent > 0 else 0

    total_owed = sum((m.balance_due for m in members if m.balance_due > 0), 0)

    sorts = [serials.BY_NUMBER, *MEMBER_SORT_OPTIONS] if any(m.serial for m in everyone) else MEMBER_SORT_OPTIONS
    usual = "serial" if sorts[0] is serials.BY_NUMBER else "-balance"
    sort = request.GET.get("sort") or request.session.get("member_sort")
    sort = sort if sort in dict(sorts) else usual
    if request.session.get("member_sort", usual) != sort:
        request.session["member_sort"] = sort                    # the order you like is kept
    if sort == "serial":
        members.sort(key=lambda m: (*serials.order_key(m), m.name.lower()))
    elif sort == "name":
        members.sort(key=lambda m: m.name.lower())
    elif sort == "-name":
        members.sort(key=lambda m: m.name.lower(), reverse=True)
    elif sort == "-balance":
        members.sort(key=lambda m: (-m.balance_due, m.name.lower()))
    elif sort == "balance":
        members.sort(key=lambda m: m.balance_due)
    if wanted(request):                                          # what the page shows, in its order
        shown = [next((str(t["name"]) for t in tabs if t["on"] and t["key"]), ""), search_query and f"{_('Search')}: “{search_query}”"]
        return respond(report.members(request.user, members, [x for x in shown if x], numbered=sort == "serial", asked=[search_query]), wanted(request), request)

    paginator = Paginator(members, 12)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)
    lang = nudges.language(request)
    for m in page_obj:
        if m.is_active and m.balance_due > 0:
            m.message = nudges.you_owe(m, m.balance_due, lang=lang)

    base_query = request.GET.copy()
    base_query.pop("page", None)
    base_query_string = base_query.urlencode()

    context = {
        "tab": tab, "tabs": tabs,
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "total_owed": total_owed,
        "search_query": search_query,
        "status": status,
        "sort": sort,
        "sort_options": sorts, "members_count": len(everyone),
        "base_query_string": base_query_string,
    }
    return render(request, "household/member_list.html", {**context, "dl_pairs": query_pairs(request)})


@login_required
def member_import_template_view(request):
    rows = [(_("Rahim"), "01711000000", _("Occasionally fronts bazar money"))]
    return _csv_response(
        "household_member_import_template.csv",
        [_("Name"), _("Phone"), _("Note")],
        rows,
    )


@login_required
def member_import_view(request):
    if request.method != "POST":
        return redirect("household_member_list")

    csv_file = request.FILES.get("csv_file")
    if not csv_file:
        messages.error(request, _("Please choose an Excel file to import."))
        return redirect("household_member_list")

    from apps.core import sheets

    try:
        reader = sheets.dict_reader(csv_file)
    except sheets.Unreadable:
        messages.error(request, _("Could not read that file. Please upload the Excel sheet (.xlsx) — start from the sample."))
        return redirect("household_member_list")
    if not reader.fieldnames:
        messages.error(request, _("The file appears to be empty."))
        return redirect("household_member_list")

    fieldnames = sheets.header_map(reader.fieldnames)
    if "name" not in fieldnames:
        messages.error(request, _("The sheet must have a 'Name' column."))
        return redirect("household_member_list")

    existing_names = {n.lower() for n in request.user.household_members.values_list("name", flat=True)}

    created = 0
    skipped_duplicate = 0
    skipped_blank = 0

    for row in reader:
        name = _row_value(row, fieldnames, "name")
        if not name:
            skipped_blank += 1
            continue
        if name.lower() in existing_names:
            skipped_duplicate += 1
            continue

        phone = _row_value(row, fieldnames, "phone")
        note = _row_value(row, fieldnames, "note")

        HouseholdMember.objects.create(user=request.user, name=name, phone=phone, note=note)

        existing_names.add(name.lower())
        created += 1

    if created:
        messages.success(request, _("Imported %(count)s member(s).") % {"count": created})
    skipped_total = skipped_duplicate + skipped_blank
    if skipped_total:
        messages.warning(
            request,
            _("Skipped %(count)s row(s): %(dup)s duplicate name(s), %(blank)s blank name(s).")
            % {"count": skipped_total, "dup": skipped_duplicate, "blank": skipped_blank},
        )
    if not created and not skipped_total:
        messages.error(request, _("No rows found to import."))

    return redirect("household_member_list")


@login_required
def member_create_view(request):
    if request.method == "POST":
        form = HouseholdMemberForm(request.POST)
        if form.is_valid():
            member = form.save(commit=False)
            member.user = request.user
            member.save()
            messages.success(request, _("'%(name)s' added.") % {"name": member.name})
            return redirect("household_member_list")
    else:
        form = HouseholdMemberForm(initial={"color": next_member_color(request.user)})      # the one they'd get anyway, shown
    return render(
        request,
        "household/household_form.html",
        {"form": form, "title": _("Add Household Member"), "back_url": "/household/members/"},
    )


@login_required
def member_edit_view(request, pk):
    member = get_object_or_404(HouseholdMember, pk=pk, user=request.user)
    if request.method == "POST":
        form = HouseholdMemberForm(request.POST, instance=member)
        if form.is_valid():
            form.save()
            messages.success(request, _("'%(name)s' updated.") % {"name": member.name})
            return redirect("household_member_detail", pk=member.pk)
    else:
        form = HouseholdMemberForm(instance=member)
    return render(
        request,
        "household/household_form.html",
        {"form": form, "title": _("Edit %(name)s") % {"name": member.name}, "back_url": reverse("household_member_detail", args=[member.pk])},
    )


@login_required
def member_detail_view(request, pk):
    member = get_object_or_404(HouseholdMember, pk=pk, user=request.user)

    if request.method == "POST":
        form = SettlementForm(request.POST)
        if form.is_valid():
            settlement = form.save(commit=False)
            settlement.member = member
            settlement.save()
            messages.success(request, _("Gave back ৳%(amount)s to %(name)s.") % {"amount": plain_amount(settlement.amount), "name": member.name})
            warn_if_overpaid(request, member.name, HouseholdMember.objects.get(pk=pk).balance_due)
            warn_if_short(request, settlement.wallet_id)
            return redirect("household_member_detail", pk=pk)
    else:
        due = member.balance_due
        form = SettlementForm(initial={"date": timezone.localdate(), **({"amount": due} if due > 0 and "give" in request.GET else {})})    # "Give back": all of it, change it if it's less

    all_purchases = member.purchases.select_related("category")
    all_settlements = member.settlements.all()

    selected_year, selected_month = _parse_year_month(request)
    purchases_qs = all_purchases
    settlements_qs = all_settlements
    if selected_year:
        purchases_qs = purchases_qs.filter(date__year=selected_year)
        settlements_qs = settlements_qs.filter(date__year=selected_year)
    if selected_month:
        purchases_qs = purchases_qs.filter(date__month=selected_month)
        settlements_qs = settlements_qs.filter(date__month=selected_month)

    purchase_items = list(purchases_qs)
    settlement_items = list(settlements_qs)
    for p in purchase_items:
        p.kind = "purchase"
    for s in settlement_items:
        s.kind = "settlement"

    activity = sorted(
        purchase_items + settlement_items,
        key=lambda item: (item.date, item.created_at),
        reverse=True,
    )

    period_fronted = purchases_qs.aggregate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())))["total"]
    period_given_back = settlements_qs.aggregate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())))["total"]

    year_options = sorted(
        set(all_purchases.values_list("date__year", flat=True)) | set(all_settlements.values_list("date__year", flat=True)),
        reverse=True,
    )

    if wanted(request):
        shown = _shown_period(selected_year, selected_month)
        return respond(report.account(request.user, member, activity, shown), wanted(request), request)

    context = {
        "member": member,
        "activity": activity,
        # All-time totals (never period-filtered — balance due is a running snapshot).
        "spent": member.total_spent,
        "settled": member.total_settled,
        "balance_due": member.balance_due,
        "overpaid": max(-member.balance_due, 0),
        "period_fronted": period_fronted,
        "period_given_back": period_given_back,
        "year_options": year_options,
        "month_choices": MONTH_CHOICES,
        "selected_year": selected_year,
        "selected_month": selected_month,
        "selected_month_date": date(2000, selected_month, 1) if selected_month else None,
        "form": form,
        "chart_settled": float(member.total_settled),
        "chart_due": float(member.balance_due) if member.balance_due > 0 else 0,
        "history": contact_history(member, []),              # which months' accounts you sent
    }
    return render(request, "household/member_detail.html", {**context, "dl_pairs": query_pairs(request)})


@login_required
def messages_view(request):
    """Each member's account of a month, with the message ready (month_end.py)."""
    today = timezone.localdate()
    try:
        month = date.fromisoformat(f"{request.GET.get('month', '')}-01")
    except ValueError:
        month = me.usual_month(today)
    if month > today:
        month = me.first_of(today)
    lang, every = nudges.language(request), request.GET.get("list") == "every"
    rows = me.accounts(request.user, month, today, lang, every)
    return render(request, "household/messages.html", {
        "rows": rows, "month": month, "before": me.first_of(month - timedelta(days=1)), "after": me.next_month(month) if me.next_month(month) <= today else None,
        "now": month == me.first_of(today), "done": sum(1 for a in rows if a.sent), "spent": sum((a.spent for a in rows), Decimal(0)),
        "given": sum((a.given for a in rows), Decimal(0)), "left": sum((max(a.left, Decimal(0)) for a in rows), Decimal(0)),
        "every": every, "lang": lang, "languages": nudges.LANGUAGES, "members": request.user.household_members.exists(),
    })


@login_required
@require_POST
def message_sent_view(request, year, month, pk):
    """Asked in the background when a month's account is opened to be sent. `off`: it wasn't sent after all."""
    member = get_object_or_404(HouseholdMember, pk=pk, user=request.user)
    try:
        day = date(year, month, 1)
    except ValueError:
        raise Http404 from None
    if request.POST.get("off"):
        member.contacts.filter(what=What.ACCOUNT, day=day).delete()
    else:
        account_sent(member, day, request.POST.get("how", ""))
    return HttpResponse(status=204)


@login_required
def member_statement_view(request, pk):
    member = get_object_or_404(HouseholdMember, pk=pk, user=request.user)
    all_purchases = member.purchases.select_related("category")
    all_settlements = member.settlements.all()

    selected_year, selected_month = _parse_year_month(request)
    purchases_qs = all_purchases
    settlements_qs = all_settlements
    if selected_year:
        purchases_qs = purchases_qs.filter(date__year=selected_year)
        settlements_qs = settlements_qs.filter(date__year=selected_year)
    if selected_month:
        purchases_qs = purchases_qs.filter(date__month=selected_month)
        settlements_qs = settlements_qs.filter(date__month=selected_month)

    purchase_items = list(purchases_qs)
    settlement_items = list(settlements_qs)
    for p in purchase_items:
        p.kind = "purchase"
    for s in settlement_items:
        s.kind = "settlement"

    activity = sorted(
        purchase_items + settlement_items,
        key=lambda item: (item.date, item.created_at),
    )
    if wanted(request):
        return respond(report.account(request.user, member, activity, _shown_period(selected_year, selected_month)), wanted(request), request)

    rows = [
        (
            item.date.strftime("%d %b %Y"),
            _("Fronted (Bazar)") if item.kind == "purchase" else _("Given Back"),
            (" · ".join(x for x in (item.category.name if item.category else "", item.description) if x) or "-")
            if item.kind == "purchase" else (item.note or "-"),
            bd_number(item.amount),
        )
        for item in activity
    ]

    return _render_statement(
        request, person=member,
        entity_label=_("Household Member"),
        entity_name=member.name,
        entity_meta=[(_("Phone"), member.phone)],
        period_label=_period_label(selected_year, selected_month),
        summary_rows=[
            (_("Total Fronted"), bd_number(member.total_spent), ""),
            (_("Given Back"), bd_number(member.total_settled), "positive"),
            (_("Balance Due"), bd_number(member.balance_due), "negative" if member.balance_due > 0 else "positive"),
        ],
        columns=[_("Date"), _("Type"), _("Note"), _("Amount (৳)")],
        rows=rows,
        back_url=request.META.get("HTTP_REFERER") or f"/household/members/{member.pk}/", downloads=True, look="member_account",
        words={"person": member.name, "phone": member.phone or "", "out": money(member.total_spent), "back": money(member.total_settled),
               "left": money(max(member.balance_due, 0)), "period": _period_label(selected_year, selected_month)},
    )


@login_required
def settlement_edit_view(request, pk):
    settlement = get_object_or_404(Settlement, pk=pk, member__user=request.user)
    member = settlement.member
    if request.method == "POST":
        form = SettlementForm(request.POST, instance=settlement)
        if form.is_valid():
            form.save()
            messages.success(request, _("Settlement updated."))
            warn_if_short(request, form.instance.wallet_id)
            return redirect("household_member_detail", pk=member.pk)
    else:
        form = SettlementForm(instance=settlement)
    return render(
        request,
        "household/household_form.html",
        {"form": form, "title": _("Edit Settlement"), "back_url": f"/household/members/{member.pk}/"},
    )


@login_required
@require_POST
def settlement_delete_view(request, pk):
    settlement = get_object_or_404(Settlement, pk=pk, member__user=request.user)
    member = settlement.member
    amount = settlement.amount
    delete_with_undo(request, settlement, _("Settlement of ৳%(amount)s deleted.") % {"amount": plain_amount(amount)},
                     label=f"{member.name} · {money(amount)}", back_url=reverse("household_member_detail", args=[member.pk]))
    return redirect("household_member_detail", pk=member.pk)


@login_required
def category_list_view(request):
    all_purchases = request.user.household_purchases.all()
    has_categories = request.user.household_categories.exists()

    selected_year, selected_month = _parse_year_month(request)
    purchases = all_purchases
    if selected_year:
        purchases = purchases.filter(date__year=selected_year)
    if selected_month:
        purchases = purchases.filter(date__month=selected_month)

    total_spent = purchases.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    sort = request.GET.get("sort", "-total")
    if sort not in CATEGORY_SORT_FIELDS:
        sort = "-total"

    category_rows = (
        purchases.values("category_id", "category__name")
        .annotate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())))
        .order_by(*CATEGORY_SORT_FIELDS[sort])
    )

    categories = []
    for row in category_rows:
        if row["total"] <= 0:
            continue
        percent = round((row["total"] / total_spent) * 100, 1) if total_spent > 0 else 0
        categories.append({
            "id": row["category_id"],
            "name": row["category__name"] or _("Uncategorized"),
            "total_amt": row["total"],
            "percent": percent,
        })

    category_labels = [c["name"] for c in categories]
    category_data = [float(c["total_amt"]) for c in categories]

    year_options = list(all_purchases.values_list("date__year", flat=True).distinct().order_by("-date__year"))

    if wanted(request):
        shown = _shown_period(selected_year, selected_month)
        return respond(report.categories(request.user, categories, shown), wanted(request), request)

    managed_categories = request.user.household_categories.annotate(
        purchase_count=Count("purchases")
    ).order_by("-is_active", "name")

    context = {
        "categories": categories,
        "managed_categories": managed_categories,
        "has_categories": has_categories,
        "total_spent": total_spent,
        "category_labels": category_labels,
        "category_data": category_data,
        "year_options": year_options,
        "month_choices": MONTH_CHOICES,
        "selected_year": selected_year,
        "selected_month": selected_month,
        "selected_month_date": date(2000, selected_month, 1) if selected_month else None,
        "sort": sort,
        "sort_options": CATEGORY_SORT_OPTIONS,
    }
    return render(request, "household/category_list.html", {**context, "dl_pairs": query_pairs(request)})


@login_required
def category_create_view(request):
    if request.method == "POST":
        form = HouseholdCategoryForm(request.POST)
        if form.is_valid():
            category = form.save(commit=False)
            category.user = request.user
            category.save()
            messages.success(request, _("Category '%(name)s' created.") % {"name": category.name})
            return redirect("household_category_list")
    else:
        form = HouseholdCategoryForm()
    return render(
        request,
        "household/household_form.html",
        {"form": form, "title": _("Add Bazar Category"), "back_url": "/household/categories/"},
    )


@login_required
def category_import_template_view(request):
    rows = [(_("Vegetables"),), (_("Fish"),)]
    return _csv_response(
        "bazar_category_import_template.csv",
        [_("Name")],
        rows,
    )


@login_required
def category_import_view(request):
    if request.method != "POST":
        return redirect("household_category_list")

    csv_file = request.FILES.get("csv_file")
    if not csv_file:
        messages.error(request, _("Please choose an Excel file to import."))
        return redirect("household_category_list")

    from apps.core import sheets

    try:
        reader = sheets.dict_reader(csv_file)
    except sheets.Unreadable:
        messages.error(request, _("Could not read that file. Please upload the Excel sheet (.xlsx) — start from the sample."))
        return redirect("household_category_list")
    if not reader.fieldnames:
        messages.error(request, _("The file appears to be empty."))
        return redirect("household_category_list")

    fieldnames = sheets.header_map(reader.fieldnames)
    if "name" not in fieldnames:
        messages.error(request, _("The sheet must have a 'Name' column."))
        return redirect("household_category_list")

    existing_names = {n.lower() for n in request.user.household_categories.values_list("name", flat=True)}

    created = 0
    skipped_duplicate = 0
    skipped_blank = 0

    for row in reader:
        name = _row_value(row, fieldnames, "name")
        if not name:
            skipped_blank += 1
            continue
        if name.lower() in existing_names:
            skipped_duplicate += 1
            continue

        HouseholdCategory.objects.create(user=request.user, name=name)

        existing_names.add(name.lower())
        created += 1

    if created:
        messages.success(
            request,
            ngettext("Imported %(count)s category.", "Imported %(count)s categories.", created)
            % {"count": created},
        )
    skipped_total = skipped_duplicate + skipped_blank
    if skipped_total:
        messages.warning(
            request,
            _("Skipped %(count)s row(s): %(dup)s duplicate name(s), %(blank)s blank name(s).")
            % {"count": skipped_total, "dup": skipped_duplicate, "blank": skipped_blank},
        )
    if not created and not skipped_total:
        messages.error(request, _("No rows found to import."))

    return redirect("household_category_list")


@login_required
@require_POST
def member_toggle_active_view(request, pk):
    obj = get_object_or_404(HouseholdMember, pk=pk, user=request.user)
    member = HouseholdMember.objects.filter(pk=obj.pk).with_balances().first()
    return toggle_active(request, obj, "household_member_list", left_open=member.balance_due)


@login_required
@require_POST
def category_toggle_active_view(request, pk):
    obj = get_object_or_404(HouseholdCategory, pk=pk, user=request.user)
    return toggle_active(request, obj, "household_category_list")


@login_required
@require_POST
def member_delete_view(request, pk):
    obj = get_object_or_404(HouseholdMember, pk=pk, user=request.user)
    return delete_record(request, obj, "household_member_list", reverse("household_member_detail", args=[pk]))
