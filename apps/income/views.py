from decimal import Decimal, InvalidOperation
from django.shortcuts import render, redirect, get_object_or_404
from apps.core.templatetags.ui import plain_amount
from django.http import HttpResponse
import django.utils.timezone
from django.contrib.auth.decorators import login_required
from apps.core import jobs
from apps.core.exports import query_pairs, respond, wanted
from django.views.decorators.http import require_POST
from django.contrib import messages

from apps.core.csvsafe import safe_writer
from apps.core.flow import record_next
from django.db.models import Count, F, Max, Q, DecimalField, Sum, Value
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.utils import dateformat
from django.utils.translation import gettext as _, gettext_lazy, ngettext
from datetime import date as date_cls

from apps.core.templatetags.ui import bd_number, money
from apps.trash.undo import delete_with_undo
from . import report
from .models import IncomeSource, IncomeTransaction, RecurringIncome, generate_due_recurring_income
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta
from apps.core.stats import month_compare, ranked, trend_summary
from apps.core.status import apply_status_filter, delete_record, toggle_active
from .forms import IncomeSourceForm, IncomeTransactionForm, RecurringIncomeForm
from apps.core.ledger_views import _build_pagination_window, _csv_response, _last_12_month_starts, _parse_iso_date, _period_label, _render_statement, _row_value  # shared by every ledger app


SORT_OPTIONS = [
    ("-amount", gettext_lazy("Total Earned (High to Low)")),
    ("amount", gettext_lazy("Total Earned (Low to High)")),
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
]
SORT_FIELDS = {
    "-amount": ["-total_amt", "name"],
    "amount": ["total_amt", "name"],
    "name": ["name"],
    "-name": ["-name"],
}


def _get_income_filters(request, user):
    filter_mode = request.GET.get("filter_mode", "include").strip().lower()
    if filter_mode not in {"include", "exclude"}:
        filter_mode = "include"

    selected_source_ids = []
    for raw in request.GET.getlist("source"):
        try:
            selected_source_ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    selected_source_ids = list(dict.fromkeys(selected_source_ids))

    selected_year = request.GET.get("year", "").strip()
    if selected_year.isdigit():
        selected_year = int(selected_year)
    else:
        selected_year = None

    date_from = _parse_iso_date(request.GET.get("date_from", "").strip())
    date_to = _parse_iso_date(request.GET.get("date_to", "").strip())
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    search_query = request.GET.get("q", "").strip()

    all_sources = user.income_sources.all().order_by("name")
    valid_source_ids = set(all_sources.values_list("id", flat=True))
    selected_source_ids = [sid for sid in selected_source_ids if sid in valid_source_ids]

    sources_qs = all_sources
    if selected_source_ids:
        if filter_mode == "exclude":
            sources_qs = sources_qs.exclude(id__in=selected_source_ids)
        else:
            sources_qs = sources_qs.filter(id__in=selected_source_ids)
    if search_query:
        sources_qs = sources_qs.filter(Q(name__icontains=search_query) | Q(description__icontains=search_query))

    return {
        "filter_mode": filter_mode,
        "selected_source_ids": selected_source_ids,
        "selected_year": selected_year,
        "date_from": date_from,
        "date_to": date_to,
        "search_query": search_query,
        "all_sources": all_sources,
        "filtered_sources": sources_qs,
    }


def _apply_transaction_filters(qs, selected_year=None, selected_month=None, date_from=None, date_to=None):
    if selected_year:
        qs = qs.filter(date__year=selected_year)
    if selected_month:
        qs = qs.filter(date__month=selected_month)
    if date_from:
        qs = qs.filter(date__gte=date_from)
    if date_to:
        qs = qs.filter(date__lte=date_to)
    return qs


MONTH_CHOICES = [(i, date_cls(2000, i, 1)) for i in range(1, 13)]


@login_required
def dashboard_view(request):
    """Summary of all income for the user."""
    generated = generate_due_recurring_income(request.user) if jobs.pages_do_it() else 0   # Celery on: the worker enters them
    if generated:
        messages.info(request, ngettext(
            "%(count)s recurring income entry was generated automatically.",
            "%(count)s recurring income entries were generated automatically.",
            generated,
        ) % {"count": generated})

    filters = _get_income_filters(request, request.user)

    filtered_transactions = IncomeTransaction.objects.filter(
        source__in=filters["filtered_sources"]
    )
    filtered_transactions = _apply_transaction_filters(
        filtered_transactions,
        selected_year=filters["selected_year"],
        date_from=filters["date_from"],
        date_to=filters["date_to"],
    )

    total_income = filtered_transactions.aggregate(
        total_income=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total_income"]

    source_totals = (
        filtered_transactions.values("source__name")
        .annotate(total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField())))
        .order_by("-total", "source__name")
    )
    source_labels = [row["source__name"] for row in source_totals if row["total"] > 0]
    source_data = [float(row["total"]) for row in source_totals if row["total"] > 0]

    recent_transactions = filtered_transactions.select_related("source").order_by(
        "-date", "-created_at"
    )[:10]

    year_options = (
        IncomeTransaction.objects.filter(source__in=filters["filtered_sources"])
        .values_list("date__year", flat=True)
        .distinct()
        .order_by("-date__year")
    )

    # Rolling 12-month income trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        IncomeTransaction.objects.filter(source__in=filters["filtered_sources"], date__gte=month_starts[0])
        .annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(total=Sum("amount"))
    )
    total_by_month = {row["month"]: row["total"] for row in monthly_totals}
    trend_labels = month_starts
    trend_income = [float(total_by_month.get(d, 0) or 0) for d in month_starts]

    # Source-filtered (not date-filtered) base, so "this month" is the calendar month.
    source_base = IncomeTransaction.objects.filter(source__in=filters["filtered_sources"])
    source_rank = ranked([
        (row["source__name"], row["total"], reverse("income_source_detail", args=[row["source__id"]]))
        for row in filtered_transactions.values("source__id", "source__name").annotate(total=Sum("amount"))
    ])
    payout_count = filtered_transactions.count()
    today = timezone.localdate()

    context = {
        "total_income": total_income,
        "payout_count": payout_count,
        "month": month_compare(source_base),
        "top_source": source_rank[0] if source_rank else None,
        "source_rank": source_rank,
        "trend_summary": trend_summary(trend_income, month_starts),
        "today": today,
        "upcoming": RecurringIncome.objects.filter(
            source__user=request.user, is_active=True, next_run_date__lte=today + timedelta(days=30)
        ).filter(Q(end_date__isnull=True) | Q(end_date__gte=F("next_run_date"))).select_related("source").order_by("next_run_date")[:5],
        "is_filtered": bool(filters["selected_source_ids"] or filters["selected_year"] or filters["date_from"] or filters["date_to"]),
        "source_labels": source_labels,
        "source_data": source_data,
        "trend_labels": trend_labels,
        "trend_income": trend_income,
        "recent_transactions": recent_transactions,
        "available_sources": filters["all_sources"],
        "selected_source_ids": filters["selected_source_ids"],
        "filter_mode": filters["filter_mode"],
        "year_options": year_options,
        "selected_year": filters["selected_year"],
        "date_from": filters["date_from"].isoformat() if filters["date_from"] else "",
        "date_to": filters["date_to"].isoformat() if filters["date_to"] else "",
    }
    return render(request, "income/dashboard.html", context)


@login_required
def income_source_list_view(request):
    if jobs.pages_do_it():                                # Celery on: the worker enters them
        generate_due_recurring_income(request.user)

    filters = _get_income_filters(request, request.user)
    status, filtered_sources, status_counts = apply_status_filter(request, filters["filtered_sources"])
    filters["filtered_sources"] = filtered_sources

    tx_filter_q = Q()
    if filters["selected_year"]:
        tx_filter_q &= Q(transactions__date__year=filters["selected_year"])
    if filters["date_from"]:
        tx_filter_q &= Q(transactions__date__gte=filters["date_from"])
    if filters["date_to"]:
        tx_filter_q &= Q(transactions__date__lte=filters["date_to"])

    sort = request.GET.get("sort", "-amount")
    if sort not in SORT_FIELDS:
        sort = "-amount"

    sources = filters["filtered_sources"].annotate(
        total_amt=Coalesce(
            Sum("transactions__amount", filter=tx_filter_q),
            Value(0, output_field=DecimalField()),
        )
    ).order_by(*SORT_FIELDS[sort])

    filtered_transactions = IncomeTransaction.objects.filter(source__in=filters["filtered_sources"])
    filtered_transactions = _apply_transaction_filters(
        filtered_transactions,
        selected_year=filters["selected_year"],
        date_from=filters["date_from"],
        date_to=filters["date_to"],
    )

    total_sources = filters["filtered_sources"].count()
    total_income = filtered_transactions.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]
    avg_income = total_income / total_sources if total_sources > 0 else 0

    year_options = (
        IncomeTransaction.objects.filter(source__in=filters["filtered_sources"])
        .values_list("date__year", flat=True)
        .distinct()
        .order_by("-date__year")
    )

    if wanted(request):
        listed = sources.annotate(times=Count("transactions", filter=tx_filter_q), last_date=Max("transactions__date", filter=tx_filter_q))
        return respond(report.sources(request.user, listed, filters, status), wanted(request), request)

    paginator = Paginator(sources, 9)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    base_query = request.GET.copy()
    base_query.pop("page", None)
    base_query_string = base_query.urlencode()

    context = {
        "dl_pairs": query_pairs(request),
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "total_sources": total_sources,
        "total_income": total_income,
        "avg_income": avg_income,
        "available_sources": filters["all_sources"],
        "selected_source_ids": filters["selected_source_ids"],
        "filter_mode": filters["filter_mode"],
        "year_options": year_options,
        "selected_year": filters["selected_year"],
        "date_from": filters["date_from"].isoformat() if filters["date_from"] else "",
        "date_to": filters["date_to"].isoformat() if filters["date_to"] else "",
        "search_query": filters["search_query"],
        "status": status,
        "status_counts": status_counts,
        "sort": sort,
        "sort_options": SORT_OPTIONS,
        "base_query_string": base_query_string,
    }
    return render(request, "income/source_list.html", context)


@login_required
def income_source_import_template_view(request):
    rows = [(_("Acme Corp Salary"), _("Monthly salary from Acme Corp"), "50000")]
    return _csv_response(
        "income_source_import_template.csv",
        [_("Name"), _("Description"), _("Opening Income")],
        rows,
    )


@login_required
def income_source_import_view(request):
    if request.method != "POST":
        return redirect("income_source_list")

    csv_file = request.FILES.get("csv_file")
    if not csv_file:
        messages.error(request, _("Please choose an Excel file to import."))
        return redirect("income_source_list")

    from apps.core import sheets

    try:
        reader = sheets.dict_reader(csv_file)
    except sheets.Unreadable:
        messages.error(request, _("Could not read that file. Please upload the Excel sheet (.xlsx) — start from the sample."))
        return redirect("income_source_list")
    if not reader.fieldnames:
        messages.error(request, _("The file appears to be empty."))
        return redirect("income_source_list")

    fieldnames = sheets.header_map(reader.fieldnames)
    if "name" not in fieldnames:
        messages.error(request, _("The sheet must have a 'Name' column."))
        return redirect("income_source_list")

    existing_names = {n.lower() for n in request.user.income_sources.values_list("name", flat=True)}
    today = django.utils.timezone.localdate()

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

        description = _row_value(row, fieldnames, "description")

        raw_amount = _row_value(row, fieldnames, "opening income") or _row_value(row, fieldnames, "opening_income")
        try:
            opening_amount = Decimal(raw_amount) if raw_amount else Decimal("0")
        except InvalidOperation:
            opening_amount = Decimal("0")

        source = IncomeSource.objects.create(user=request.user, name=name, description=description)
        if opening_amount > 0:
            IncomeTransaction.objects.create(
                source=source,
                amount=opening_amount,
                date=today,
                note=_("Opening balance (imported)"),
            )

        existing_names.add(name.lower())
        created += 1

    if created:
        messages.success(request, _("Imported %(count)s income source(s).") % {"count": created})
    skipped_total = skipped_duplicate + skipped_blank
    if skipped_total:
        messages.warning(
            request,
            _("Skipped %(count)s row(s): %(dup)s duplicate name(s), %(blank)s blank name(s).")
            % {"count": skipped_total, "dup": skipped_duplicate, "blank": skipped_blank},
        )
    if not created and not skipped_total:
        messages.error(request, _("No rows found to import."))

    return redirect("income_source_list")


@login_required
def income_source_create_view(request):
    if request.method == "POST":
        form = IncomeSourceForm(request.POST)
        if form.is_valid():
            source = form.save(commit=False)
            source.user = request.user
            source.save()
            messages.success(request, _("Income source '%(name)s' created.") % {"name": source.name})
            return record_next(request, "income_source_detail", source.pk) or redirect("income_source_list")
    else:
        form = IncomeSourceForm()
    return render(request, "income/source_form.html", {"form": form, "title": _("Add Income Source")})


@login_required
def income_source_edit_view(request, pk):
    source = get_object_or_404(IncomeSource, pk=pk, user=request.user)
    if request.method == "POST":
        form = IncomeSourceForm(request.POST, instance=source)
        if form.is_valid():
            form.save()
            messages.success(request, _("Source '%(name)s' updated.") % {"name": source.name})
            return redirect("income_source_detail", pk=source.pk)
    else:
        form = IncomeSourceForm(instance=source)
    return render(request, "income/source_form.html", {
        "form": form, "title": _("Edit %(name)s") % {"name": source.name}, "back_url": reverse("income_source_detail", args=[source.pk])})


def _for_cards(user):
    """Money just came in: how much of it is for the cards? (cards/salary.py). None without cards or once answered."""
    from apps.cards import salary

    return salary.ask(user, django.utils.timezone.localdate(), getattr(user, "profile", None))


@login_required
def income_source_detail_view(request, pk):
    from apps.overview import pay_day

    source = get_object_or_404(IncomeSource, pk=pk, user=request.user)
    all_transactions = source.transactions.all()

    selected_year = request.GET.get("year", "").strip()
    selected_year = int(selected_year) if selected_year.isdigit() else None
    raw_month = request.GET.get("month", "").strip()
    selected_month = int(raw_month) if raw_month.isdigit() and 1 <= int(raw_month) <= 12 else None
    date_from = _parse_iso_date(request.GET.get("date_from", "").strip())
    date_to = _parse_iso_date(request.GET.get("date_to", "").strip())
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    transactions = _apply_transaction_filters(
        all_transactions,
        selected_year=selected_year,
        selected_month=selected_month,
        date_from=date_from,
        date_to=date_to,
    ).order_by("-date", "-created_at")

    if request.method == "POST":
        form = IncomeTransactionForm(request.POST)
        if form.is_valid():
            tx = form.save(commit=False)
            tx.source = source
            tx.save()
            messages.success(request, _("Income of ৳%(amount)s recorded.") % {"amount": plain_amount(tx.amount)})
            return redirect("income_source_detail", pk=pk)
    else:
        form = IncomeTransactionForm(initial={"date": django.utils.timezone.localdate()})

    # All-time cumulative revenue (never period-filtered, a true running total).
    total_source_income = all_transactions.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    period_income = transactions.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    year_options = list(
        all_transactions.values_list("date__year", flat=True)
        .distinct()
        .order_by("-date__year")
    )

    if wanted(request):
        period = report._period(None, date_from, date_to) or (_period_label(selected_year, selected_month) if selected_year or selected_month else "")
        return respond(report.one_source(request.user, source, transactions.select_related("wallet"), period, total_source_income), wanted(request), request)

    context = {
        "source": source,
        "dl_pairs": query_pairs(request),
        "transactions": transactions,
        "form": form,
        "total_source_income": total_source_income,
        "period_income": period_income,
        "year_options": year_options,
        "month_choices": MONTH_CHOICES,
        "selected_month": selected_month,
        "selected_month_date": date_cls(2000, selected_month, 1) if selected_month else None,
        "selected_year": selected_year,
        "date_from": date_from.isoformat() if date_from else "",
        "date_to": date_to.isoformat() if date_to else "",
        "came": _for_cards(request.user), "payday": pay_day.find(request.user),
    }
    return render(request, "income/source_detail.html", context)


@login_required
def income_source_statement_view(request, pk):
    source = get_object_or_404(IncomeSource, pk=pk, user=request.user)
    all_transactions = source.transactions.all()

    selected_year = request.GET.get("year", "").strip()
    selected_year = int(selected_year) if selected_year.isdigit() else None
    raw_month = request.GET.get("month", "").strip()
    selected_month = int(raw_month) if raw_month.isdigit() and 1 <= int(raw_month) <= 12 else None
    date_from = _parse_iso_date(request.GET.get("date_from", "").strip())
    date_to = _parse_iso_date(request.GET.get("date_to", "").strip())
    if date_from and date_to and date_from > date_to:
        date_from, date_to = date_to, date_from

    transactions = _apply_transaction_filters(
        all_transactions,
        selected_year=selected_year,
        selected_month=selected_month,
        date_from=date_from,
        date_to=date_to,
    ).order_by("date", "created_at")

    total_source_income = all_transactions.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]
    period_income = transactions.aggregate(
        total=Coalesce(Sum("amount"), Value(0, output_field=DecimalField()))
    )["total"]

    if date_from or date_to:
        period_label = f"{date_from.isoformat() if date_from else '…'} – {date_to.isoformat() if date_to else '…'}"
    else:
        period_label = _period_label(selected_year, selected_month)

    if wanted(request):
        return respond(report.one_source(request.user, source, transactions.select_related("wallet").order_by("-date", "-created_at"),
                                         period_label if (date_from or date_to or selected_year or selected_month) else "", total_source_income), wanted(request), request)

    rows = [(tx.date.strftime("%d %b %Y"), tx.note or "-", bd_number(tx.amount)) for tx in transactions]

    return _render_statement(
        request,
        entity_label=_("Income Source"),
        entity_name=source.name,
        entity_meta=[(_("Description"), source.description)],
        period_label=period_label,
        summary_rows=[
            (_("Total Earned"), bd_number(total_source_income), "positive"),
            (_("Earned This Period"), bd_number(period_income), ""),
        ],
        columns=[_("Date"), _("Note"), _("Amount (৳)")],
        rows=rows,
        back_url=request.META.get("HTTP_REFERER") or f"/income/sources/{source.pk}/", downloads=True, look="income_source",
        words={"person": source.name, "count": len(rows), "total": money(period_income), "period": period_label},
    )


@login_required
def transaction_edit_view(request, pk):
    tx = get_object_or_404(IncomeTransaction, pk=pk, source__user=request.user)
    source = tx.source
    if request.method == "POST":
        form = IncomeTransactionForm(request.POST, instance=tx)
        if form.is_valid():
            form.save()
            messages.success(request, _("Income entry updated."))
            return redirect("income_source_detail", pk=source.pk)
    else:
        form = IncomeTransactionForm(instance=tx)
    return render(request, "income/source_form.html", {"form": form, "title": _("Edit Income Entry"), "back_url": f"/income/sources/{source.pk}/"})


@login_required
@require_POST
def transaction_delete_view(request, pk):
    tx = get_object_or_404(IncomeTransaction, pk=pk, source__user=request.user)
    source = tx.source
    amt = tx.amount
    delete_with_undo(request, tx, _("Income entry of ৳%(amount)s deleted.") % {"amount": plain_amount(amt)},
                     label=f"{source.name} · {money(amt)}", back_url=reverse("income_source_detail", args=[source.pk]))
    return redirect("income_source_detail", pk=source.pk)


def _enter_now(request, schedule):
    """A schedule just saved (or resumed) whose first date is today or past: entered now, not at the next hour."""
    n = schedule.generate_due_transactions()
    if n:
        messages.info(request, ngettext("%(count)s recurring income entry was generated automatically.",
                                        "%(count)s recurring income entries were generated automatically.", n) % {"count": n})


@login_required
def recurring_income_list_view(request):
    generated = generate_due_recurring_income(request.user) if jobs.pages_do_it() else 0   # Celery on: the worker enters them
    if generated:
        messages.info(request, ngettext(
            "%(count)s recurring income entry was generated automatically.",
            "%(count)s recurring income entries were generated automatically.",
            generated,
        ) % {"count": generated})

    schedules = RecurringIncome.objects.filter(source__user=request.user).select_related("source")
    return render(request, "income/recurring_list.html", {"schedules": schedules})


@login_required
def recurring_income_create_view(request):
    if request.method == "POST":
        form = RecurringIncomeForm(request.POST, user=request.user)
        if form.is_valid():
            schedule = form.save()
            messages.success(request, _("Recurring income '%(name)s' scheduled.") % {"name": schedule.source.name})
            _enter_now(request, schedule)
            return redirect("recurring_income_list")
    else:
        form = RecurringIncomeForm(user=request.user, initial={"next_run_date": django.utils.timezone.localdate()})
    return render(request, "income/source_form.html", {
        "form": form,
        "title": _("New Recurring Income"),
        "back_url": "/income/recurring/",
    })


@login_required
def recurring_income_edit_view(request, pk):
    schedule = get_object_or_404(RecurringIncome, pk=pk, source__user=request.user)
    if request.method == "POST":
        form = RecurringIncomeForm(request.POST, instance=schedule, user=request.user)
        if form.is_valid():
            _enter_now(request, form.save())
            messages.success(request, _("Recurring income schedule updated."))
            return redirect("recurring_income_list")
    else:
        form = RecurringIncomeForm(instance=schedule, user=request.user)
    return render(request, "income/source_form.html", {
        "form": form,
        "title": _("Edit Recurring Income"),
        "back_url": "/income/recurring/",
    })


@login_required
@require_POST
def recurring_income_toggle_view(request, pk):
    schedule = get_object_or_404(RecurringIncome, pk=pk, source__user=request.user)
    schedule.is_active = not schedule.is_active
    schedule.save(update_fields=["is_active", "updated_at"])
    if schedule.is_active:
        messages.success(request, _("Recurring income for '%(name)s' resumed.") % {"name": schedule.source.name})
        _enter_now(request, schedule)
    else:
        messages.success(request, _("Recurring income for '%(name)s' paused.") % {"name": schedule.source.name})
    return redirect("recurring_income_list")


@login_required
@require_POST
def recurring_income_delete_view(request, pk):
    schedule = get_object_or_404(RecurringIncome, pk=pk, source__user=request.user)
    name = schedule.source.name
    delete_with_undo(request, schedule, _("Recurring income for '%(name)s' deleted.") % {"name": name},
                     label=f"{name} · {money(schedule.amount)}", back_url=reverse("recurring_income_list"))
    return redirect("recurring_income_list")


@login_required
@require_POST
def income_source_toggle_active_view(request, pk):
    obj = get_object_or_404(IncomeSource, pk=pk, user=request.user)
    return toggle_active(request, obj, "income_source_list")


@login_required
@require_POST
def income_source_delete_view(request, pk):
    obj = get_object_or_404(IncomeSource, pk=pk, user=request.user)
    return delete_record(request, obj, "income_source_list", reverse("income_source_detail", args=[pk]))
