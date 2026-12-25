import csv
import io
from decimal import Decimal, InvalidOperation
from django.shortcuts import render, redirect, get_object_or_404
from apps.core.templatetags.ui import plain_amount
from django.urls import reverse
from django.http import HttpResponse
import django.utils.timezone
from datetime import date as date_cls, timedelta
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages

from apps.core.csvsafe import safe_writer
from apps.core.flow import record_initial, record_next, warn_if_overpaid
from django.db.models import Case, DecimalField, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.utils import dateformat
from django.utils.translation import gettext as _, gettext_lazy


from apps.core.templatetags.ui import bd_number, money
from apps.core.ledger_views import ImportRows, attach_running_balance, party_search
from apps.wallets.services import warn_if_short
from apps.trash.undo import delete_with_undo
from .models import Shop, ShopCategory, Transaction, DUE_SOON_DAYS
from apps.core import people_categories as pc
from apps.core.stats import ledger_extras
from apps.core.status import apply_status_filter, counted, delete_record, open_balance, toggle_active
from apps.core.ledger_views import _build_pagination_window, _csv_response, _last_12_month_starts, _parse_iso_date, _parse_year_month, _period_label, _render_statement, _row_value  # shared by every ledger app

MONTH_CHOICES = [(i, date_cls(2000, i, 1)) for i in range(1, 13)]

SORT_OPTIONS = [
    ("open", gettext_lazy("Still owed first")),
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
    ("-remaining", gettext_lazy("Remaining (High to Low)")),
    ("remaining", gettext_lazy("Remaining (Low to High)")),
]
# "open" (the default): whoever still has a balance comes first, A–Z; the settled ones after them.
OPEN_FIRST = Case(When(remaining_amt__gt=0, then=Value(0)), default=Value(1), output_field=IntegerField())
SORT_FIELDS = {
    "open": [OPEN_FIRST, "name"],
    "name": ["name"],
    "-name": ["-name"],
    "remaining": ["remaining_amt", "name"],
    "-remaining": ["-remaining_amt", "name"],
}


def _parse_balance_summary_filter(request):
    """The Balance Summary panel's own Year / Month(s) / Date-range filter — independent
    of Transaction History's Year/Month controls. When any part of it is set, it takes
    over what Transaction History (and the Total Due/Total Paid breakdown) shows."""
    raw_year = request.GET.get("due_year", "").strip()
    due_year = int(raw_year) if raw_year.isdigit() else None

    due_months = sorted({
        int(m) for m in request.GET.getlist("due_month")
        if m.isdigit() and 1 <= int(m) <= 12
    })

    due_date_from = _parse_iso_date(request.GET.get("due_date_from", "").strip())
    due_date_to = _parse_iso_date(request.GET.get("due_date_to", "").strip())
    if due_date_from and due_date_to and due_date_from > due_date_to:
        due_date_from, due_date_to = due_date_to, due_date_from

    is_active = bool(due_year or due_months or due_date_from or due_date_to)

    description = ""
    if is_active:
        parts = []
        if due_date_from or due_date_to:
            start = due_date_from.strftime("%d %b %Y") if due_date_from else "…"
            end = due_date_to.strftime("%d %b %Y") if due_date_to else "…"
            parts.append(f"{start} – {end}")
        if due_months:
            parts.append(", ".join(date_cls(2000, m, 1).strftime("%b") for m in due_months))
        if due_year:
            parts.append(str(due_year))
        description = " · ".join(parts)

    return {
        "due_year": due_year,
        "due_months": due_months,
        "due_date_from": due_date_from,
        "due_date_to": due_date_to,
        "is_active": is_active,
        "description": description,
    }


from .forms import ShopForm, TransactionForm


@login_required
def dashboard_view(request):
    valid_filter_types = {"include", "exclude"}
    filter_type = request.GET.get("filter_type", "include").strip().lower()
    if filter_type not in valid_filter_types:
        filter_type = "include"

    pc.ensure_starters(ShopCategory, request.user, request.user.shops.all())
    selected_categories = pc.selected(request, ShopCategory, request.user)   # ids; an old ?category=GROCERY link still works

    shops_base_qs = request.user.shops.select_related("category")
    if selected_categories:
        if filter_type == "exclude":
            shops_base_qs = shops_base_qs.exclude(category_id__in=selected_categories)
        else:
            shops_base_qs = shops_base_qs.filter(category_id__in=selected_categories)
    # inactive ones are left out of every number here, unless "Count inactive too" is ticked
    shops_base_qs, inactive_note = counted(request, shops_base_qs, lambda qs: open_balance(qs, Transaction.PURCHASE, Transaction.PAYMENT))

    # Global summary stats for the current user
    stats = shops_base_qs.aggregate(
        total_due=Coalesce(
            Sum(
                "transactions__amount",
                filter=Q(transactions__transaction_type=Transaction.PURCHASE),
            ),
            Value(0, output_field=DecimalField()),
        ),
        total_paid=Coalesce(
            Sum(
                "transactions__amount",
                filter=Q(transactions__transaction_type=Transaction.PAYMENT),
            ),
            Value(0, output_field=DecimalField()),
        ),
    )

    total_due = stats["total_due"]
    total_paid = stats["total_paid"]
    remaining = total_due - total_paid

    # Shop-wise breakdown for charts
    shops_qs = shops_base_qs.annotate(
        s_due=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.PURCHASE)), Value(0, output_field=DecimalField())),
        s_paid=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.PAYMENT)), Value(0, output_field=DecimalField())),
    )

    shop_labels = []
    shop_remaining = []
    shop_paid = []

    for s in shops_qs:
        rem = s.s_due - s.s_paid
        if s.s_due > 0 or s.s_paid > 0:
            shop_labels.append(s.name)
            shop_remaining.append(float(rem) if rem > 0 else 0)
            shop_paid.append(float(s.s_paid))

    # Shops needing attention: an unpaid balance with a due date that has
    # passed or is coming up within DUE_SOON_DAYS.
    today = django.utils.timezone.localdate()
    due_soon_cutoff = today + timedelta(days=DUE_SOON_DAYS)
    overdue_shops = []
    due_soon_shops = []
    for s in shops_qs:
        rem = s.s_due - s.s_paid
        if s.due_date and rem > 0:
            s.remaining_amt = rem
            if s.due_date < today:
                overdue_shops.append(s)
            elif s.due_date <= due_soon_cutoff:
                due_soon_shops.append(s)
    overdue_shops.sort(key=lambda s: s.due_date)
    due_soon_shops.sort(key=lambda s: s.due_date)

    # Recent activity
    recent_transactions = Transaction.objects.filter(shop__in=shops_base_qs)       # (the categories and inactive choice above)
    recent_transactions = recent_transactions.select_related("shop").order_by(
        "-date", "-created_at"
    )[:10]

    # Rolling 12-month Purchased vs Paid trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        Transaction.objects.filter(shop__in=shops_base_qs, date__gte=month_starts[0])
        .annotate(month=TruncMonth("date"))
        .values("month", "transaction_type")
        .annotate(total=Sum("amount"))
    )
    due_by_month = {row["month"]: row["total"] for row in monthly_totals if row["transaction_type"] == Transaction.PURCHASE}
    paid_by_month = {row["month"]: row["total"] for row in monthly_totals if row["transaction_type"] == Transaction.PAYMENT}
    trend_labels = month_starts
    trend_due = [float(due_by_month.get(d, 0) or 0) for d in month_starts]
    trend_paid = [float(paid_by_month.get(d, 0) or 0) for d in month_starts]

    context = {
        "total_due": total_due,
        "total_paid": total_paid,
        "remaining": remaining,
        "shop_labels": shop_labels,
        "shop_remaining": shop_remaining,
        "shop_paid": shop_paid,
        "trend_labels": trend_labels,
        "trend_due": trend_due,
        "trend_paid": trend_paid,
        "recent_transactions": recent_transactions,
        "overdue_shops": overdue_shops,
        "due_soon_shops": due_soon_shops,
        "selected_categories": selected_categories,
        "category_choices": pc.choices(ShopCategory, request.user),
        "filter_type": filter_type,
        "inactive_note": inactive_note,
    }
    context.update(ledger_extras(
        entities=shops_qs,
        transactions=Transaction.objects.filter(shop__in=shops_base_qs),
        out_type=Transaction.PURCHASE, in_type=Transaction.PAYMENT, out_attr="s_due", in_attr="s_paid",
        detail_urlname="shop_detail", overdue=overdue_shops,
        trend_out=trend_due, trend_in=trend_paid,
    ))
    return render(request, "shops/dashboard.html", context)


@login_required
def shop_create_view(request):
    if request.method == "POST":
        form = ShopForm(request.POST)
        if form.is_valid():
            shop = form.save(commit=False)
            shop.user = request.user
            shop.save()
            messages.success(request, _("Shop '%(name)s' added successfully.") % {"name": shop.name})
            return record_next(request, "shop_detail", shop.pk) or redirect("shop_list")
    else:
        form = ShopForm()
    return render(request, "shops/shop_form.html", {"form": form, "title": _("Add New Shop")})


@login_required
def shop_edit_view(request, pk):
    shop = get_object_or_404(Shop, pk=pk, user=request.user)
    if request.method == "POST":
        form = ShopForm(request.POST, instance=shop)
        if form.is_valid():
            form.save()
            messages.success(request, _("Shop '%(name)s' updated successfully.") % {"name": shop.name})
            return redirect("shop_detail", pk=shop.pk)
    else:
        form = ShopForm(instance=shop)
    return render(request, "shops/shop_form.html", {
        "form": form, "title": _("Edit %(name)s") % {"name": shop.name}, "back_url": reverse("shop_detail", args=[shop.pk])})


@login_required
def shop_detail_view(request, pk):
    shop = get_object_or_404(Shop, pk=pk, user=request.user)
    all_transactions = shop.transactions.all()

    if request.method == "POST":
        form = TransactionForm(request.POST, request.FILES, instance=Transaction(shop=shop))
        if form.is_valid():
            transaction = form.save()
            messages.success(request, _("Transaction of ৳%(amount)s added.") % {"amount": plain_amount(transaction.amount)})
            warn_if_overpaid(request, shop.name, shop.remaining)
            if transaction.transaction_type == Transaction.PAYMENT:
                warn_if_short(request, transaction.wallet_id)
            return redirect("shop_detail", pk=pk)
    else:
        form = TransactionForm(initial=record_initial(request, Transaction.TYPE_CHOICES, {"date": django.utils.timezone.localdate()}))

    # Calculate all-time totals for this specific shop (never period-filtered —
    # Current Due / Outstanding Balance are a running snapshot and stay this way
    # regardless of the Balance Summary filter below).
    stats = all_transactions.aggregate(
        due=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PURCHASE)), Value(0, output_field=DecimalField())),
        paid=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PAYMENT)), Value(0, output_field=DecimalField())),
    )
    remaining = stats["due"] - stats["paid"]

    selected_year, selected_month = _parse_year_month(request)
    balance_summary_filter = _parse_balance_summary_filter(request)

    transactions = all_transactions
    if balance_summary_filter["is_active"]:
        # The Balance Summary filter takes over: Transaction History (and the Total
        # Due/Total Paid breakdown) follow it instead of their own Year/Month controls.
        if balance_summary_filter["due_year"]:
            transactions = transactions.filter(date__year=balance_summary_filter["due_year"])
        if balance_summary_filter["due_months"]:
            transactions = transactions.filter(date__month__in=balance_summary_filter["due_months"])
        if balance_summary_filter["due_date_from"]:
            transactions = transactions.filter(date__gte=balance_summary_filter["due_date_from"])
        if balance_summary_filter["due_date_to"]:
            transactions = transactions.filter(date__lte=balance_summary_filter["due_date_to"])
    else:
        # Otherwise Transaction History stays fully independent, as before.
        if selected_year:
            transactions = transactions.filter(date__year=selected_year)
        if selected_month:
            transactions = transactions.filter(date__month=selected_month)
    transactions = transactions.order_by("-date", "-created_at")

    period_stats = transactions.aggregate(
        due=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PURCHASE)), Value(0, output_field=DecimalField())),
        paid=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PAYMENT)), Value(0, output_field=DecimalField())),
    )
    # The breakdown cards show the Balance Summary filter's totals when it's active,
    # otherwise the true all-time totals (same numbers as period_stats would give
    # anyway when nothing is filtered, but named separately for template clarity).
    breakdown_due = period_stats["due"] if balance_summary_filter["is_active"] else stats["due"]
    breakdown_paid = period_stats["paid"] if balance_summary_filter["is_active"] else stats["paid"]

    year_options = list(all_transactions.values_list("date__year", flat=True).distinct().order_by("-date__year"))

    transactions = attach_running_balance(transactions.select_related("wallet"), all_transactions, Transaction.PURCHASE)

    if request.GET.get("export") in ("xlsx", "csv"):
        rows = [
            (tx.date.isoformat(), tx.get_transaction_type_display(), tx.amount, tx.note, tx.wallet.name if tx.wallet else "", tx.balance_after)
            for tx in transactions
        ]
        return _csv_response(
            f"{shop.name}_transactions.csv",
            [_("Date"), _("Type"), _("Amount"), _("Note"), _("Wallet"), _("Balance after")],
            rows,
        )

    due_status = None
    if shop.due_date and remaining > 0:
        today = django.utils.timezone.localdate()
        if shop.due_date < today:
            due_status = "overdue"
        elif shop.due_date <= today + timedelta(days=DUE_SOON_DAYS):
            due_status = "due_soon"

    context = {
        "shop": shop,
        "transactions": transactions,
        "form": form,
        "due": stats["due"],
        "paid": stats["paid"],
        "remaining": remaining,
        "breakdown_due": breakdown_due,
        "breakdown_paid": breakdown_paid,
        "period_due": period_stats["due"],
        "period_paid": period_stats["paid"],
        "year_options": year_options,
        "month_choices": MONTH_CHOICES,
        "selected_year": selected_year,
        "selected_month": selected_month,
        "selected_month_date": date_cls(2000, selected_month, 1) if selected_month else None,
        "chart_paid": float(stats["paid"]),
        "chart_remaining": float(remaining) if remaining > 0 else 0,
        "due_status": due_status,
        "bs_filter": balance_summary_filter,
    }
    return render(request, "shops/shop_detail.html", context)


@login_required
def shop_statement_view(request, pk):
    shop = get_object_or_404(Shop, pk=pk, user=request.user)
    all_transactions = shop.transactions.all()

    selected_year, selected_month = _parse_year_month(request)
    if request.GET.get("export") in ("pdf", "xlsx"):              # the statement as a file (apps/core/statements.py)
        from apps.core.statements import respond_statement

        words = {"one": _("Shop"), "out": _("Bought on credit"), "back": _("Paid"), "left": _("Remaining Due"), "total_out": _("Total Due"),
                 "total_back": _("Total Paid")}
        return respond_statement(request, request.GET["export"], person=shop, side=words, transactions=all_transactions,
                                 out_type=Transaction.PURCHASE, year=selected_year, month=selected_month,
                                 period_label=_period_label(selected_year, selected_month))
    transactions = all_transactions
    if selected_year:
        transactions = transactions.filter(date__year=selected_year)
    if selected_month:
        transactions = transactions.filter(date__month=selected_month)
    transactions = transactions.order_by("date", "created_at")

    stats = all_transactions.aggregate(
        due=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PURCHASE)), Value(0, output_field=DecimalField())),
        paid=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.PAYMENT)), Value(0, output_field=DecimalField())),
    )
    remaining = stats["due"] - stats["paid"]

    rows = [
        (tx.date.strftime("%d %b %Y"), tx.get_transaction_type_display(), tx.note or "-", bd_number(tx.amount))
        for tx in transactions
    ]

    return _render_statement(
        request,
        entity_label=_("Shop"),
        entity_name=shop.name,
        entity_meta=[(_("Phone"), shop.phone), (_("Category"), shop.get_category_display())],
        period_label=_period_label(selected_year, selected_month),
        summary_rows=[
            (_("Total Due"), bd_number(stats['due']), ""),
            (_("Total Paid"), bd_number(stats['paid']), "positive"),
            (_("Remaining Due"), bd_number(remaining), "negative" if remaining > 0 else "positive"),
        ],
        columns=[_("Date"), _("Type"), _("Note"), _("Amount (৳)")],
        rows=rows,
        back_url=request.META.get("HTTP_REFERER") or f"/shops/{shop.pk}/",
        downloads=True,
    )


@login_required
def shop_list_view(request):
    valid_filter_types = {"include", "exclude"}
    filter_type = request.GET.get("filter_type", "include").strip().lower()
    if filter_type not in valid_filter_types:
        filter_type = "include"

    pc.ensure_starters(ShopCategory, request.user, request.user.shops.all())
    selected_categories = pc.selected(request, ShopCategory, request.user)   # ids; an old ?category=GROCERY link still works

    valid_payment_statuses = {"ALL", "PAID", "UNPAID"}
    payment_status = request.GET.get("payment_status", "ALL").strip().upper()
    if payment_status not in valid_payment_statuses:
        payment_status = "ALL"

    search_query = request.GET.get("q", "").strip()

    shops_base_qs = request.user.shops.select_related("category")
    if selected_categories:
        if filter_type == "exclude":
            shops_base_qs = shops_base_qs.exclude(category_id__in=selected_categories)
        else:
            shops_base_qs = shops_base_qs.filter(category_id__in=selected_categories)

    shops_base_qs = party_search(shops_base_qs, search_query)

    status, shops_base_qs, status_counts = apply_status_filter(request, shops_base_qs)

    shops_qs = shops_base_qs.annotate(
        total_due_amt=Coalesce(
            Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.PURCHASE)),
            Value(0, output_field=DecimalField()),
        ),
        total_paid_amt=Coalesce(
            Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.PAYMENT)),
            Value(0, output_field=DecimalField()),
        ),
    )

    if payment_status == "PAID":
        shops_qs = shops_qs.filter(total_due_amt__lte=F("total_paid_amt"))
    elif payment_status == "UNPAID":
        shops_qs = shops_qs.filter(total_due_amt__gt=F("total_paid_amt"))

    sort = request.GET.get("sort", "open")
    if sort not in SORT_FIELDS:
        sort = "open"
    shops_qs = shops_qs.annotate(
        remaining_amt=F("total_due_amt") - F("total_paid_amt")
    ).order_by(*SORT_FIELDS[sort])

    stats = shops_qs.aggregate(
        total_due=Coalesce(Sum("total_due_amt"), Value(0, output_field=DecimalField())),
        total_paid=Coalesce(Sum("total_paid_amt"), Value(0, output_field=DecimalField())),
    )
    remaining = stats["total_due"] - stats["total_paid"]

    if request.GET.get("export") in ("xlsx", "csv"):
        rows = [
            (
                sh.name,
                sh.get_category_display(),
                sh.phone,
                sh.due_date.isoformat() if sh.due_date else "",
                sh.total_due_amt,
                sh.total_paid_amt,
                sh.total_due_amt - sh.total_paid_amt,
                _("Paid Completely") if sh.total_due_amt <= sh.total_paid_amt else _("Unpaid"),
            )
            for sh in shops_qs
        ]
        return _csv_response(
            "shops.csv",
            [_("Shop"), _("Category"), _("Phone"), _("Due date"), _("Total Due"), _("Total Paid"), _("Remaining Due"), _("Status")],
            rows,
        )

    paginator = Paginator(shops_qs, 9)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Calculate progress percentage manually to avoid complex template logic
    today = django.utils.timezone.localdate()
    due_soon_cutoff = today + timedelta(days=DUE_SOON_DAYS)
    for sh in page_obj:
        if sh.total_due_amt > 0:
            sh.payment_percent = min(100, int((sh.total_paid_amt / sh.total_due_amt) * 100))
        else:
            sh.payment_percent = 0

        sh.due_status = None
        if sh.due_date and sh.remaining_amt > 0:
            if sh.due_date < today:
                sh.due_status = "overdue"
            elif sh.due_date <= due_soon_cutoff:
                sh.due_status = "due_soon"

    base_query = request.GET.copy()
    base_query.pop("page", None)
    base_query_string = base_query.urlencode()

    context = {
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "total_due": stats["total_due"],
        "total_paid": stats["total_paid"],
        "remaining": remaining,
        "selected_categories": selected_categories,
        "category_choices": pc.choices(ShopCategory, request.user),
        "filter_type": filter_type,
        "payment_status": payment_status,
        "search_query": search_query,
        "status": status,
        "status_counts": status_counts,
        "sort": sort,
        "sort_options": SORT_OPTIONS,
        "base_query_string": base_query_string,
    }
    return render(request, "shops/shop_list.html", context)


@login_required
def shop_import_template_view(request):
    rows = [(_("Rahim Store"), "01711000000", _("Grocery"), _("Monthly groceries on credit"), "3000", "2025-01-15", "")]
    return _csv_response(
        "shop_import_template.csv",
        [_("Name"), _("Phone"), _("Category"), _("Note"), _("Opening Balance"), _("Date"), _("Due date")],
        rows,
    )


@login_required
def shop_import_view(request):
    if request.method != "POST":
        return redirect("shop_list")
    rows = ImportRows.open(request)
    if rows is None:
        return redirect("shop_list")

    pc.ensure_starters(ShopCategory, request.user, request.user.shops.all())

    existing_names = {" ".join(n.split()).lower() for n in request.user.shops.values_list("name", flat=True)}
    today = django.utils.timezone.localdate()
    created = 0

    for line, row in rows:
        name = " ".join(rows.value(row, "name").split())
        if not name:
            rows.blanks += 1
            continue
        if name.lower() in existing_names:
            rows.duplicates += 1
            continue

        category = pc.find(ShopCategory, request.user, rows.value(row, "category"))   # by name or old code; a new name becomes a new category
        opening_balance = rows.amount(row, line, "opening balance", "opening_balance")
        since = rows.date(row, line, "date", "opening date")
        shop = Shop.objects.create(
            user=request.user, name=name, phone=rows.value(row, "phone"), note=rows.value(row, "note"), category=category,
            due_date=rows.date(row, line, "due date", "due_date"),
        )
        if opening_balance:
            Transaction.objects.create(
                shop=shop,
                transaction_type=Transaction.PURCHASE,
                amount=opening_balance,
                date=min(since or today, today),
                note=_("Opening balance (imported)"),
            )

        existing_names.add(name.lower())
        created += 1

    rows.report(request, created, _("Imported %(count)s shop(s)."))
    return redirect("shop_list")


@login_required
def transaction_edit_view(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk, shop__user=request.user)
    shop = transaction.shop
    if request.method == "POST":
        form = TransactionForm(request.POST, request.FILES, instance=transaction)
        if form.is_valid():
            form.save()
            messages.success(request, _("Transaction updated."))
            warn_if_overpaid(request, shop.name, shop.remaining)
            if transaction.transaction_type == Transaction.PAYMENT:
                warn_if_short(request, transaction.wallet_id)
            return redirect("shop_detail", pk=shop.pk)
    else:
        form = TransactionForm(instance=transaction)
    return render(request, "shops/shop_form.html", {"form": form, "title": _("Edit Transaction"), "back_url": reverse("shop_detail", args=[shop.pk])})


@login_required
@require_POST
def transaction_delete_view(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk, shop__user=request.user)
    shop = transaction.shop
    amount = transaction.amount
    delete_with_undo(request, transaction, _("Transaction of ৳%(amount)s deleted.") % {"amount": plain_amount(amount)},
                     label=f"{shop.name} · {money(amount)} · {transaction.get_transaction_type_display()}", back_url=reverse("shop_detail", args=[shop.pk]))
    return redirect("shop_detail", pk=shop.pk)


@login_required
@require_POST
def shop_toggle_active_view(request, pk):
    obj = get_object_or_404(Shop, pk=pk, user=request.user)
    left = open_balance(Shop.objects.filter(pk=obj.pk), Transaction.PURCHASE, Transaction.PAYMENT)
    return toggle_active(request, obj, "shop_list", left_open=left)


@login_required
@require_POST
def shop_delete_view(request, pk):
    obj = get_object_or_404(Shop, pk=pk, user=request.user)
    return delete_record(request, obj, "shop_list", reverse("shop_detail", args=[pk]))


@login_required
def shop_categories_view(request):
    """Add, rename, hide or delete shop categories."""
    return pc.manage(
        request, model=ShopCategory, people_name="shops", title=_("Shop categories"),
        subtitle=_("The list you pick from when adding a shop — Grocery, Pharmacy, and any of your own. You can also add one with the + beside the Category box."),
        back_url=reverse("shop_list"), back_label=_("Shops"), list_url=reverse("shop_list"), kind="shop",
    )
