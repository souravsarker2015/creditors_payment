import csv
import io
from decimal import Decimal, InvalidOperation
from django.shortcuts import render, redirect, get_object_or_404
from apps.core.templatetags.ui import plain_amount
from django.urls import reverse
from django.http import HttpResponse
import django.utils.timezone
from datetime import date as date_cls
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages

from apps.core.csvsafe import safe_writer
from apps.core.flow import fresh_start, record_initial, record_next, said_saved, warn_if_not_yet, warn_if_overpaid
from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import dateformat
from django.utils.translation import gettext as _, gettext_lazy


from apps.core.templatetags.ui import bd_number, money
from apps.core.ledger_views import ImportRows, attach_running_balance
from apps.wallets.services import warn_if_short
from apps.trash.undo import delete_with_undo
from .models import Shop, ShopCategory, Transaction
from apps.core import people_categories as pc
from apps.core import pay_to, promises, serials
from apps.core.stats import ledger_extras
from apps.core.status import counted, delete_record, open_balance, toggle_active
from apps.core.ledger_views import _csv_response, _last_12_month_starts, _parse_iso_date, _parse_year_month, _period_label, _render_statement, _row_value  # shared by every ledger app

MONTH_CHOICES = [(i, date_cls(2000, i, 1)) for i in range(1, 13)]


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

    over_sum = 0                                   # paid too much, all together (core/overpaid.py)
    for s in shops_qs:
        rem = s.s_due - s.s_paid
        over_sum += min(rem, 0)
        if s.s_due > 0 or s.s_paid > 0:
            shop_labels.append(s.name)
            shop_remaining.append(float(rem) if rem > 0 else 0)
            shop_paid.append(float(s.s_paid))

    # Shops needing attention: an unpaid balance with a due date that has
    # passed or is coming up within a week.
    today = django.utils.timezone.localdate()
    overdue_shops, due_soon_shops = promises.mark_due(request.user, "shop", shops_qs, "s_due", "s_paid", today)

    # Recent activity
    recent_transactions = Transaction.objects.filter(shop__in=shops_base_qs)       # (the categories and inactive choice above)
    recent_transactions = recent_transactions.select_related("shop").order_by(
        "-date", "-created_at"
    )[:10]

    # Rolling 12-month Purchased vs Paid trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        Transaction.objects.filter(shop__in=shops_base_qs, date__gte=month_starts[0], let_go=False)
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
        "over_sum": over_sum,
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
    from apps.overview.pay_back import mini

    context["pb"] = mini(request.user)
    return render(request, "shops/dashboard.html", context)


@login_required
def shop_create_view(request):
    if request.method == "POST":
        form = ShopForm(request.POST)
        if form.is_valid():
            shop = form.save(commit=False)
            shop.user = request.user
            form.make_room(request.user)
            shop.save()
            first = form.save_first(shop)
            form.say(request, "shops")
            if first is None:
                messages.success(request, _("Shop '%(name)s' added successfully.") % {"name": shop.name})
            else:
                said_saved(request, shop, first.transaction_type, first.amount)
                if (request.GET.get("record") or first.transaction_type) == first.transaction_type:       # that was the entry they came to write
                    return redirect("shop_detail", pk=shop.pk)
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
            form.make_room(request.user)
            form.save()
            form.say(request, "shops")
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
            said_saved(request, shop, transaction.transaction_type, transaction.amount)
            if transaction.transaction_type == Transaction.PURCHASE:
                fresh_start(request, shop, transaction.amount, transaction.date)
            warn_if_overpaid(request, shop.name, shop.remaining)
            warn_if_not_yet(request, transaction.date)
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
        "bs_filter": balance_summary_filter,
        **promises.on_page(request, "shop", shop, remaining, all_transactions),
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
                                 period_label=_period_label(selected_year, selected_month), look="shop_statement")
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
        request, person=shop,
        entity_label=_("Shop"),
        entity_name=shop.name,
        entity_meta=[(_("Name in Bangla"), shop.name_bn), (_("Phone"), shop.phone), (_("Category"), shop.get_category_display())],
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
        look="shop_statement",
        words={"person": shop.name + (f" ({shop.name_bn})" if shop.name_bn else ""), "phone": shop.phone or "", "left": money(remaining),
               "out": money(stats["due"]), "back": money(stats["paid"]), "period": _period_label(selected_year, selected_month) or _("All time")},
    )


@login_required
def shop_list_view(request):
    """The list: filters, Active/Inactive tabs, cards or a table, and downloads (apps/core/party_list.py)."""
    from apps.core.exports import FORMATS, respond
    from apps.core.party_list import PartyList, shops

    pl = PartyList(request, shops())
    fmt = request.GET.get("export", "")
    if fmt in FORMATS:
        return respond(pl.report(), fmt, request)
    context = pl.context()
    t = pl.totals
    context.update({
        "total_due": t.out, "total_paid": t.back, "remaining": t.left,        # the names the page used before
        "dashboard_url": "shop_dashboard", "dashboard_label": _("Shop Dues (বাকি)"), "page_title": _("Manage Shops"),
        "import_url": "shop_import", "import_template_url": "shop_import_template", "categories_url": "shop_categories",
        "new_label": _("New Shop"), "first_label": _("Add Your First Shop"), "empty_title": _("No shops yet"),
        "empty_text": _("Add a shop you buy from on credit to keep track of what you owe."),
        "nomatch_title": _("No shops match your filters"), "search_placeholder": _("Name, phone or note"),
    })
    return render(request, "core/party_list.html", context)


@login_required
def shop_import_template_view(request):
    rows = [(_("Rahim Store"), "রহিম স্টোর", "01711000000", _("Grocery"), _("Monthly groceries on credit"), "3000", "2025-01-15", "", "")]
    return _csv_response(
        "shop_import_template.csv",
        [_("Name"), _("Name in Bangla"), _("Phone"), _("Category"), _("Note"), _("Opening Balance"), _("Date"), _("Due date"), _("Serial number")],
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
            user=request.user, name=name, name_bn=" ".join(rows.value(row, "name in bangla", "name_bn", "bangla name").split())[:200],
            phone=rows.value(row, "phone"), pay_to=pay_to.tidy(rows.value(row, "where to send the money", "pay_to"))[:300], note=rows.value(row, "note"), category=category,
            due_date=rows.date(row, line, "due date", "due_date"),
        )
        serials.imported(shop, rows.value(row, "serial number", "serial", "serial no"))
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
            warn_if_not_yet(request, transaction.date)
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
