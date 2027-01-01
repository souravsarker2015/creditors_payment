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
from django.db.models import Case, DecimalField, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.utils import dateformat
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.templatetags.ui import bd_number, money
from apps.core.ledger_views import ImportRows, attach_running_balance, party_search, safe_next
from apps.overview.on_time import score_of
from apps.overview.people import pairs
from apps.wallets.services import warn_if_short
from apps.trash.undo import delete_with_undo
from .models import Debtor, DebtorCategory, Transaction
from apps.core import promises, serials
from apps.core import people_categories as pc
from apps.core.stats import ledger_extras
from apps.core.status import apply_status_filter, counted, delete_record, open_balance, toggle_active


SORT_OPTIONS = [
    ("open", gettext_lazy("Still to collect first")),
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


from .forms import DebtorForm, TransactionForm
from apps.core.ledger_views import _build_pagination_window, _csv_response, _last_12_month_starts, _parse_year_month, _period_label, _render_statement, _row_value  # shared by every ledger app

MONTH_CHOICES = [(i, date_cls(2000, i, 1)) for i in range(1, 13)]


@login_required
def dashboard_view(request):
    valid_filter_types = {"include", "exclude"}
    filter_type = request.GET.get("filter_type", "include").strip().lower()
    if filter_type not in valid_filter_types:
        filter_type = "include"

    pc.ensure_starters(DebtorCategory, request.user, request.user.debtors.all())
    selected_categories = pc.selected(request, DebtorCategory, request.user)   # ids; an old ?category=FAMILY link still works

    debtors_base_qs = request.user.debtors.select_related("category")
    if selected_categories:
        if filter_type == "exclude":
            debtors_base_qs = debtors_base_qs.exclude(category_id__in=selected_categories)
        else:
            debtors_base_qs = debtors_base_qs.filter(category_id__in=selected_categories)
    # inactive ones are left out of every number here, unless "Count inactive too" is ticked
    debtors_base_qs, inactive_note = counted(request, debtors_base_qs, lambda qs: open_balance(qs, Transaction.LEND, Transaction.RECEIVE))

    # Global summary stats for the current user
    stats = debtors_base_qs.aggregate(
        total_lent=Coalesce(
            Sum(
                "transactions__amount",
                filter=Q(transactions__transaction_type=Transaction.LEND),
            ),
            Value(0, output_field=DecimalField()),
        ),
        total_received=Coalesce(
            Sum(
                "transactions__amount",
                filter=Q(transactions__transaction_type=Transaction.RECEIVE),
            ),
            Value(0, output_field=DecimalField()),
        ),
    )
    
    total_lent = stats["total_lent"]
    total_received = stats["total_received"]
    remaining = total_lent - total_received
    
    # Debtor-wise breakdown for charts
    debtors_qs = debtors_base_qs.annotate(
        d_lent=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.LEND)), Value(0, output_field=DecimalField())),
        d_received=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=Transaction.RECEIVE)), Value(0, output_field=DecimalField())),
    )
    
    debtor_labels = []
    debtor_remaining = []
    debtor_received = []
    
    over_sum = 0                                   # paid too much, all together (core/overpaid.py)
    for d in debtors_qs:
        rem = d.d_lent - d.d_received
        over_sum += min(rem, 0)
        if d.d_lent > 0 or d.d_received > 0:
            debtor_labels.append(d.name)
            debtor_remaining.append(float(rem) if rem > 0 else 0)
            debtor_received.append(float(d.d_received))

    # Debtors needing attention: an outstanding balance with a due date that
    # has passed or is coming up within a week.
    today = django.utils.timezone.localdate()
    overdue_debtors, due_soon_debtors = promises.mark_due(request.user, "debtor", debtors_qs, "d_lent", "d_received", today)

    # Recent activity
    recent_transactions = Transaction.objects.filter(debtor__in=debtors_base_qs)       # (the categories and inactive choice above)
    recent_transactions = recent_transactions.select_related("debtor").order_by(
        "-date", "-created_at"
    )[:10]

    # Rolling 12-month Lent vs Received trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        Transaction.objects.filter(debtor__in=debtors_base_qs, date__gte=month_starts[0], let_go=False)
        .annotate(month=TruncMonth("date"))
        .values("month", "transaction_type")
        .annotate(total=Sum("amount"))
    )
    lent_by_month = {row["month"]: row["total"] for row in monthly_totals if row["transaction_type"] == Transaction.LEND}
    received_by_month = {row["month"]: row["total"] for row in monthly_totals if row["transaction_type"] == Transaction.RECEIVE}
    trend_labels = month_starts
    trend_lent = [float(lent_by_month.get(d, 0) or 0) for d in month_starts]
    trend_received = [float(received_by_month.get(d, 0) or 0) for d in month_starts]

    context = {
        "total_lent": total_lent,
        "total_received": total_received,
        "remaining": remaining,
        "over_sum": over_sum,
        "debtor_labels": debtor_labels,
        "debtor_remaining": debtor_remaining,
        "debtor_received": debtor_received,
        "trend_labels": trend_labels,
        "trend_lent": trend_lent,
        "trend_received": trend_received,
        "recent_transactions": recent_transactions,
        "overdue_debtors": overdue_debtors,
        "due_soon_debtors": due_soon_debtors,
        "selected_categories": selected_categories,
        "category_choices": pc.choices(DebtorCategory, request.user),
        "filter_type": filter_type,
        "inactive_note": inactive_note,
    }
    context.update(ledger_extras(
        entities=debtors_qs,
        transactions=Transaction.objects.filter(debtor__in=debtors_base_qs),
        out_type=Transaction.LEND, in_type=Transaction.RECEIVE, out_attr="d_lent", in_attr="d_received",
        detail_urlname="debtor_detail", overdue=overdue_debtors,
        trend_out=trend_lent, trend_in=trend_received,
    ))
    from apps.overview.pay_me_back import mini

    context["pmb"] = mini(request.user)
    return render(request, "debtors/dashboard.html", context)


@login_required
def debtor_create_view(request):
    if request.method == "POST":
        form = DebtorForm(request.POST)
        if form.is_valid():
            debtor = form.save(commit=False)
            debtor.user = request.user
            form.make_room(request.user)
            debtor.save()
            first = form.save_first(debtor)
            form.say(request, "debtors")
            if first is None:
                messages.success(request, _("Debtor '%(name)s' added successfully.") % {"name": debtor.name})
            else:
                said_saved(request, debtor, first.transaction_type, first.amount)
                if (request.GET.get("record") or first.transaction_type) == first.transaction_type:       # that was the entry they came to write
                    return redirect("debtor_detail", pk=debtor.pk)
            return record_next(request, "debtor_detail", debtor.pk) or redirect("debtor_list")
    else:
        form = DebtorForm()
    return render(request, "debtors/debtor_form.html", {"form": form, "title": _("Add New Debtor")})


@login_required
def debtor_edit_view(request, pk):
    debtor = get_object_or_404(Debtor, pk=pk, user=request.user)
    if request.method == "POST":
        form = DebtorForm(request.POST, instance=debtor)
        if form.is_valid():
            form.make_room(request.user)
            form.save()
            form.say(request, "debtors")
            messages.success(request, _("Debtor '%(name)s' updated successfully.") % {"name": debtor.name})
            return redirect(safe_next(request, reverse("debtor_detail", args=[debtor.pk])))
    else:
        form = DebtorForm(instance=debtor)
    return render(request, "debtors/debtor_form.html", {
        "form": form, "title": _("Edit %(name)s") % {"name": debtor.name}, "back_url": safe_next(request, reverse("debtor_detail", args=[debtor.pk]))})


@login_required
def debtor_detail_view(request, pk):
    debtor = get_object_or_404(Debtor, pk=pk, user=request.user)
    all_transactions = debtor.transactions.all()

    if request.method == "POST":
        form = TransactionForm(request.POST, request.FILES, instance=Transaction(debtor=debtor))
        if form.is_valid():
            transaction = form.save()
            said_saved(request, debtor, transaction.transaction_type, transaction.amount)
            if transaction.transaction_type == Transaction.LEND:
                fresh_start(request, debtor, transaction.amount, transaction.date)
            warn_if_overpaid(request, debtor.name, debtor.remaining)
            warn_if_not_yet(request, transaction.date)
            if transaction.transaction_type == Transaction.LEND:
                warn_if_short(request, transaction.wallet_id)
            return redirect("debtor_detail", pk=pk)
    else:
        form = TransactionForm(initial=record_initial(request, Transaction.TYPE_CHOICES, {"date": django.utils.timezone.localdate()}))

    # Calculate all-time totals for this specific debtor (never period-filtered —
    # outstanding balance only makes sense as a current, running snapshot).
    stats = all_transactions.aggregate(
        lent=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.LEND)), Value(0, output_field=DecimalField())),
        received=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.RECEIVE)), Value(0, output_field=DecimalField())),
    )
    remaining = stats["lent"] - stats["received"]

    selected_year, selected_month = _parse_year_month(request)
    transactions = all_transactions
    if selected_year:
        transactions = transactions.filter(date__year=selected_year)
    if selected_month:
        transactions = transactions.filter(date__month=selected_month)
    transactions = transactions.order_by("-date", "-created_at")

    period_stats = transactions.aggregate(
        lent=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.LEND)), Value(0, output_field=DecimalField())),
        received=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.RECEIVE)), Value(0, output_field=DecimalField())),
    )

    year_options = list(all_transactions.values_list("date__year", flat=True).distinct().order_by("-date__year"))

    transactions = attach_running_balance(transactions.select_related("wallet"), all_transactions, Transaction.LEND)

    if request.GET.get("export") in ("xlsx", "csv"):
        rows = [
            (tx.date.isoformat(), tx.get_transaction_type_display(), tx.amount, tx.note, tx.wallet.name if tx.wallet else "", tx.balance_after)
            for tx in transactions
        ]
        return _csv_response(
            f"{debtor.name}_transactions.csv",
            [_("Date"), _("Type"), _("Amount"), _("Note"), _("Wallet"), _("Balance after")],
            rows,
        )

    debtor.left = remaining
    context = {
        "debtor": debtor,
        "transactions": transactions,
        "form": form,
        "lent": stats["lent"],
        "received": stats["received"],
        "remaining": remaining,
        "period_lent": period_stats["lent"],
        "period_received": period_stats["received"],
        "year_options": year_options,
        "month_choices": MONTH_CHOICES,
        "selected_year": selected_year,
        "selected_month": selected_month,
        "selected_month_date": date_cls(2000, selected_month, 1) if selected_month else None,
        "chart_received": float(stats["received"]),
        "chart_remaining": float(remaining) if remaining > 0 else 0,
        "both_ways": pairs(request.user, debtor=debtor),
        **promises.on_page(request, "debtor", debtor, remaining, all_transactions),
        "score": score_of(request.user, "debtor", debtor),
    }
    return render(request, "debtors/debtor_detail.html", context)


@login_required
def debtor_statement_view(request, pk):
    debtor = get_object_or_404(Debtor, pk=pk, user=request.user)
    all_transactions = debtor.transactions.all()

    selected_year, selected_month = _parse_year_month(request)
    if request.GET.get("export") in ("pdf", "xlsx"):              # the statement as a file (apps/core/statements.py)
        from apps.core.party_list import debtors
        from apps.core.statements import respond_statement

        return respond_statement(request, request.GET["export"], person=debtor, side=debtors().words, transactions=all_transactions,
                                 out_type=Transaction.LEND, year=selected_year, month=selected_month,
                                 period_label=_period_label(selected_year, selected_month), look="debtor_statement")
    transactions = all_transactions
    if selected_year:
        transactions = transactions.filter(date__year=selected_year)
    if selected_month:
        transactions = transactions.filter(date__month=selected_month)
    transactions = transactions.order_by("date", "created_at")

    stats = all_transactions.aggregate(
        lent=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.LEND)), Value(0, output_field=DecimalField())),
        received=Coalesce(Sum("amount", filter=Q(transaction_type=Transaction.RECEIVE)), Value(0, output_field=DecimalField())),
    )
    remaining = stats["lent"] - stats["received"]

    rows = [
        (tx.date.strftime("%d %b %Y"), tx.get_transaction_type_display(), tx.note or "-", bd_number(tx.amount))
        for tx in transactions
    ]

    return _render_statement(
        request, person=debtor,
        entity_label=_("Debtor"),
        entity_name=debtor.name,
        entity_meta=[(_("Name in Bangla"), debtor.name_bn), (_("Phone"), debtor.phone), (_("Category"), debtor.get_category_display())],
        period_label=_period_label(selected_year, selected_month),
        summary_rows=[
            (_("Total Lent"), bd_number(stats['lent']), ""),
            (_("Total Received"), bd_number(stats['received']), "positive"),
            (_("Remaining to Collect"), bd_number(remaining), "negative" if remaining > 0 else "positive"),
        ],
        columns=[_("Date"), _("Type"), _("Note"), _("Amount (৳)")],
        rows=rows,
        back_url=request.META.get("HTTP_REFERER") or f"/debtors/debtors/{debtor.pk}/",
        downloads=True,
        look="debtor_statement",
        words={"person": debtor.name + (f" ({debtor.name_bn})" if debtor.name_bn else ""), "phone": debtor.phone or "", "left": money(remaining),
               "out": money(stats["lent"]), "back": money(stats["received"]), "period": _period_label(selected_year, selected_month) or _("All time")},
    )


@login_required
def debtor_list_view(request):
    """The list: filters, Active/Inactive tabs, cards or a table, and downloads (apps/core/party_list.py)."""
    from apps.core.exports import FORMATS, respond
    from apps.core.party_list import PartyList, debtors

    pl = PartyList(request, debtors())
    fmt = request.GET.get("export", "")
    if fmt in FORMATS:
        return respond(pl.report(), fmt, request)
    context = pl.context()
    t = pl.totals
    context.update({"total_lent": t.out, "total_received": t.back, "remaining": t.left})   # the names the page used before
    context.update({"dashboard_url": "debtor_dashboard", "dashboard_label": _("Debtors Overview"), "page_title": _("Manage Debtors"), "import_url": "debtor_import", "import_template_url": "debtor_import_template", "categories_url": "debtor_categories", "new_label": _("New Debtor"), "first_label": _("Add Your First Debtor"), "empty_title": _("No debtors yet"), "empty_text": _("Add someone you have lent money to and track what they pay back."), "nomatch_title": _("No debtors match your filters"), "search_placeholder": _("Name, phone or note")})
    return render(request, "core/party_list.html", context)

@login_required
def debtor_import_template_view(request):
    rows = [(_("Karim Uddin"), "করিম উদ্দিন", "01711000000", _("Friend"), _("Lent for emergency"), "5000", "2025-01-15", "", "")]
    return _csv_response(
        "debtor_import_template.xlsx",
        [_("Name"), _("Name in Bangla"), _("Phone"), _("Category"), _("Note"), _("Opening Balance"), _("Date"), _("Due date"), _("Serial number")],
        rows,
    )


@login_required
def debtor_import_view(request):
    if request.method != "POST":
        return redirect("debtor_list")
    rows = ImportRows.open(request)
    if rows is None:
        return redirect("debtor_list")

    pc.ensure_starters(DebtorCategory, request.user, request.user.debtors.all())

    existing_names = {" ".join(n.split()).lower() for n in request.user.debtors.values_list("name", flat=True)}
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

        category = pc.find(DebtorCategory, request.user, rows.value(row, "category"))   # by name or old code; a new name becomes a new category
        opening_balance = rows.amount(row, line, "opening balance", "opening_balance")
        since = rows.date(row, line, "date", "opening date")
        debtor = Debtor.objects.create(
            user=request.user, name=name, name_bn=" ".join(rows.value(row, "name in bangla", "name_bn", "bangla name").split())[:200],
            phone=rows.value(row, "phone"), note=rows.value(row, "note"), category=category,
            due_date=rows.date(row, line, "due date", "due_date"),
        )
        serials.imported(debtor, rows.value(row, "serial number", "serial", "serial no"))
        if opening_balance:
            Transaction.objects.create(
                debtor=debtor,
                transaction_type=Transaction.LEND,
                amount=opening_balance,
                date=min(since or today, today),
                note=_("Opening balance (imported)"),
            )

        existing_names.add(name.lower())
        created += 1

    rows.report(request, created, _("Imported %(count)s debtor(s)."))
    return redirect("debtor_list")


@login_required
def transaction_edit_view(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk, debtor__user=request.user)
    debtor = transaction.debtor
    if request.method == "POST":
        form = TransactionForm(request.POST, request.FILES, instance=transaction)
        if form.is_valid():
            form.save()
            messages.success(request, _("Transaction updated."))
            warn_if_overpaid(request, debtor.name, debtor.remaining)
            warn_if_not_yet(request, transaction.date)
            if transaction.transaction_type == Transaction.LEND:
                warn_if_short(request, transaction.wallet_id)
            return redirect("debtor_detail", pk=debtor.pk)
    else:
        form = TransactionForm(instance=transaction)
    return render(request, "debtors/debtor_form.html", {"form": form, "title": _("Edit Transaction"), "back_url": reverse("debtor_detail", args=[debtor.pk])})


@login_required
@require_POST
def transaction_delete_view(request, pk):
    transaction = get_object_or_404(Transaction, pk=pk, debtor__user=request.user)
    debtor = transaction.debtor
    amount = transaction.amount
    delete_with_undo(request, transaction, _("Transaction of ৳%(amount)s deleted.") % {"amount": plain_amount(amount)},
                     label=f"{debtor.name} · {money(amount)} · {transaction.get_transaction_type_display()}", back_url=reverse("debtor_detail", args=[debtor.pk]))
    return redirect("debtor_detail", pk=debtor.pk)


@login_required
@require_POST
def debtor_toggle_active_view(request, pk):
    obj = get_object_or_404(Debtor, pk=pk, user=request.user)
    left = open_balance(Debtor.objects.filter(pk=obj.pk), Transaction.LEND, Transaction.RECEIVE)
    return toggle_active(request, obj, "debtor_list", left_open=left)


@login_required
@require_POST
def debtor_delete_view(request, pk):
    obj = get_object_or_404(Debtor, pk=pk, user=request.user)
    return delete_record(request, obj, "debtor_list", reverse("debtor_detail", args=[pk]))


@login_required
def debtor_categories_view(request):
    """Add, rename, hide or delete debtor categories."""
    return pc.manage(
        request, model=DebtorCategory, people_name="debtors", title=_("Debtor categories"), subtitle=_("The list you pick from when adding a debtor — Family, Client, and any of your own. You can also add one with the + beside the Category box."),
        back_url=reverse("debtor_list"), back_label=_("Debtors"), list_url=reverse("debtor_list"), kind="debtor",
    )
