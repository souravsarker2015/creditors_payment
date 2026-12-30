from decimal import Decimal
from datetime import date as date_cls
from django.shortcuts import render, get_object_or_404, redirect
from apps.core.templatetags.ui import plain_amount
from django.http import HttpResponse
import django.utils.timezone
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Count, DecimalField, Max, Q, Sum, Value
from django.views.decorators.http import require_POST
from django.db.models.functions import Coalesce, TruncMonth
from django.core.paginator import Paginator
from django.utils import dateformat
from django.utils.translation import gettext as _, gettext_lazy
from apps.core.csvsafe import safe_writer
from apps.core.templatetags.ui import bd_number, money
from apps.trash.undo import delete_with_undo
from .models import Contributor, ContributorCategory, Contribution
from apps.core import people_categories as pc, serials
from django.urls import reverse
from apps.core.stats import month_compare, ranked, trend_summary
from apps.core.status import ZERO, apply_status_filter, counted, toggle_active
from .forms import ContributorForm, ContributionForm
from apps.core.ledger_views import ImportRows, party_search, _build_pagination_window, _csv_response, _last_12_month_starts, _parse_year_month, _period_label, _render_statement  # shared by every ledger app


MONTH_CHOICES = [(i, date_cls(2000, i, 1)) for i in range(1, 13)]

SORT_OPTIONS = [
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
    ("-amount", gettext_lazy("Total Given (High to Low)")),
    ("amount", gettext_lazy("Total Given (Low to High)")),
]
SORT_FIELDS = {
    "name": ["name"],
    "-name": ["-name"],
    "amount": ["total_amount", "name"],
    "-amount": ["-total_amount", "name"],
}


@login_required
def contributor_dashboard(request):
    valid_filter_types = {"include", "exclude"}
    filter_type = request.GET.get("filter_type", "include").strip().lower()
    if filter_type not in valid_filter_types:
        filter_type = "include"

    pc.ensure_starters(ContributorCategory, request.user, request.user.contributors.all())
    selected_categories = pc.selected(request, ContributorCategory, request.user)   # ids; an old ?category=FAMILY link still works

    contributors = Contributor.objects.filter(user=request.user)
    if selected_categories:
        if filter_type == "exclude":
            contributors = contributors.exclude(category_id__in=selected_categories)
        else:
            contributors = contributors.filter(category_id__in=selected_categories)
    # inactive contributors are left out of every number here, unless "Count inactive too" is ticked
    contributors, inactive_note = counted(request, contributors, lambda qs: qs.aggregate(
        t=Coalesce(Sum("contributions__amount"), Value(0, output_field=DecimalField())))["t"], label=_("given"))

    total_contributors = contributors.count()
    
    # Total contributions across all contributors
    total_contribution_amount = contributors.aggregate(
        total=Coalesce(Sum("contributions__amount"), Value(0, output_field=DecimalField()))
    )["total"]
    
    # Data for the chart: Top contributors
    top_contributors = contributors.annotate(
        total_amount=Coalesce(
            Sum("contributions__amount"),
            Value(0, output_field=DecimalField()),
        )
    ).order_by('-total_amount')[:10]
    
    chart_labels = [c.name for c in top_contributors if c.total_amount]
    chart_data = [float(c.total_amount) for c in top_contributors if c.total_amount]

    avg_contribution = total_contribution_amount / total_contributors if total_contributors > 0 else 0

    # Rolling 12-month contributions trend.
    month_starts = _last_12_month_starts()
    monthly_totals = (
        Contribution.objects.filter(contributor__in=contributors, date__gte=month_starts[0])
        .annotate(month=TruncMonth("date"))
        .values("month")
        .annotate(total=Sum("amount"))
    )
    total_by_month = {row["month"]: row["total"] for row in monthly_totals}
    trend_labels = month_starts
    trend_amount = [float(total_by_month.get(d, 0) or 0) for d in month_starts]

    contributions = Contribution.objects.filter(contributor__in=contributors)
    contribution_count = contributions.count()
    rank = ranked([
        (c.name, c.total_amount, reverse("contributor_detail", args=[c.pk]))
        for c in contributors.annotate(total_amount=Coalesce(Sum("contributions__amount"), Value(0, output_field=DecimalField())))
    ])

    context = {
        'month': month_compare(contributions),
        'contribution_count': contribution_count,
        'avg_per_gift': total_contribution_amount / contribution_count if contribution_count else 0,
        'giving_count': contributors.filter(contributions__isnull=False).distinct().count(),
        'rank': rank,
        'trend_summary': trend_summary(trend_amount, month_starts),
        'total_contributors': total_contributors,
        'total_contribution_amount': total_contribution_amount,
        'avg_contribution': avg_contribution,
        'chart_labels': chart_labels,
        'chart_data': chart_data,
        'trend_labels': trend_labels,
        'trend_amount': trend_amount,
        'recent_contributions': contributions.select_related('contributor').order_by('-date', '-created_at')[:10],
        "selected_categories": selected_categories,
        "category_choices": pc.choices(ContributorCategory, request.user),
        "filter_type": filter_type,
        "inactive_note": inactive_note,
    }
    return render(request, 'contributors/dashboard.html', context)

def _list_report(request, contributors, status, query, categories, filter_type, numbered=False):
    """The list as a file: everyone the filters show, what each has given, and the total (apps/core/exports.py)."""
    from apps.core.exports import Col, Report

    people = list(contributors.annotate(times=Count("contributions"), last_date=Max("contributions__date")))
    with_bn = any(p.name_bn for p in people)
    with_note = any((p.note or "").strip() for p in people)
    cols = [Col("#", "int", 0.45, key="no"), Col(_("Contributor"), "text", 2.4, only="xlsx" if with_bn else "", key="name"),
            *([Col(_("Contributor"), "text", 2.4, only="pdf", key="name"), Col(_("Name in Bangla"), "text", 2.2, only="xlsx", key="name_bn")] if with_bn else []),
            Col(_("Category"), "text", 1.4, key="category"), Col(_("Phone"), "text", 1.3, key="phone"), Col(_("Times"), "int", 0.7, key="times"),
            Col(_("Last given"), "date", 1.3, key="last"), Col(_("Total Given"), "money", 1.4, key="total"),
            *([Col(_("Note"), "note", 3.2, key="note")] if with_note else [])]
    rows, tones = [], []
    for i, p in zip(serials.numbers(people) if numbered else range(1, len(people) + 1), people):
        names = [p.name, *([f"{p.name}\n{p.name_bn}" if p.name_bn else p.name, p.name_bn] if with_bn else [])]
        rows.append([i, *names, p.get_category_display(), p.phone or "", p.times, p.last_date, p.total_amount,
                     *([(p.note or "").strip()] if with_note else [])])
        tones.append(None if p.is_active else "muted")
    total = sum((p.total_amount for p in people), Decimal(0))
    times = sum(p.times for p in people)
    filters = [{"active": _("Active"), "inactive": _("Inactive"), "all": _("Active and inactive")}[status]]
    if query:
        filters.append(f"{_('Search')}: “{query}”")
    if categories:
        names = dict(pc.choices(ContributorCategory, request.user))
        label = _("Excluding") if filter_type == "exclude" else _("Categories")
        filters.append(f"{label}: " + ", ".join(str(names.get(c, c)) for c in categories))
    return Report(
        title=_("Contributors"), filename="contributors", columns=cols, rows=rows, tones=tones,
        totals=[_("Total (%(n)s)") % {"n": len(people)}, *([""] * (3 if with_bn else 1)), "", "", times, None, total, *([""] if with_note else [])],
        subtitle=_("People and organisations who support you, and how much each has given."), filters=filters,
        summary=[(_("Total Funding"), money(total), "good"), (_("People"), str(len(people)), None),
                 (_("Avg. Contribution"), money(total / len(people) if people else 0), None)],
        prepared_for=request.user.get_full_name() or request.user.username, look="contributors", words={"count": len(people), "total": money(total)},
        typed=[query, *(str(name) for _key, name in pc.choices(ContributorCategory, request.user))])


@login_required
def contributor_list(request):
    valid_filter_types = {"include", "exclude"}
    filter_type = request.GET.get("filter_type", "include").strip().lower()
    if filter_type not in valid_filter_types:
        filter_type = "include"

    pc.ensure_starters(ContributorCategory, request.user, request.user.contributors.all())
    selected_categories = pc.selected(request, ContributorCategory, request.user)   # ids; an old ?category=FAMILY link still works

    search_query = request.GET.get("q", "").strip()

    contributors_base_qs = Contributor.objects.filter(user=request.user).select_related("category")
    if selected_categories:
        if filter_type == "exclude":
            contributors_base_qs = contributors_base_qs.exclude(category_id__in=selected_categories)
        else:
            contributors_base_qs = contributors_base_qs.filter(category_id__in=selected_categories)

    contributors_base_qs = party_search(contributors_base_qs, search_query)

    status, contributors_base_qs, status_counts = apply_status_filter(request, contributors_base_qs)

    sorts, fields = SORT_OPTIONS, SORT_FIELDS
    if serials.any_numbered(Contributor, request.user):         # your own order (core/serials.py) comes first once there is one
        sorts, fields = [serials.BY_NUMBER, *SORT_OPTIONS], {"serial": serials.first("name"), **SORT_FIELDS}
    sort = request.GET.get("sort", "")
    if sort not in fields:
        sort = sorts[0][0]
    contributors = contributors_base_qs.annotate(
        total_amount=Coalesce(
            Sum("contributions__amount"),
            Value(0, output_field=DecimalField()),
        )
    ).order_by(*fields[sort])

    total_contributors = contributors_base_qs.count()
    total_contribution_amount = contributors_base_qs.aggregate(
        total=Coalesce(Sum("contributions__amount"), Value(0, output_field=DecimalField()))
    )["total"]
    avg_contribution = (
        total_contribution_amount / total_contributors if total_contributors > 0 else 0
    )

    from apps.core.exports import FORMATS, query_pairs, respond

    fmt = request.GET.get("export", "")
    if fmt in FORMATS:
        return respond(_list_report(request, contributors, status, search_query, selected_categories, filter_type, numbered=sort == "serial"), fmt, request)

    paginator = Paginator(contributors, 9)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    base_query = request.GET.copy()
    base_query.pop("page", None)
    base_query_string = base_query.urlencode()

    context = {
        "page_obj": page_obj,
        "pagination_window": _build_pagination_window(page_obj),
        "total_contributors": total_contributors,
        "total_contribution_amount": total_contribution_amount,
        "avg_contribution": avg_contribution,
        "selected_categories": selected_categories,
        "category_choices": pc.choices(ContributorCategory, request.user),
        "filter_type": filter_type,
        "search_query": search_query,
        "status": status,
        "status_counts": status_counts,
        "sort": sort,
        "sort_options": sorts,
        "base_query_string": base_query_string,
        "dl_pairs": query_pairs(request),
    }
    return render(request, 'contributors/contributor_list.html', context)


@login_required
def contributor_import_template_view(request):
    rows = [(_("Sajal Saha"), "সজল সাহা", "01711000000", _("Sponsor"), _("Monthly sponsor"), "1000", "2025-01-15")]
    return _csv_response(
        "contributor_import_template.csv",
        [_("Name"), _("Name in Bangla"), _("Phone"), _("Category"), _("Note"), _("Opening Contribution"), _("Date")],
        rows,
    )


@login_required
def contributor_import_view(request):
    if request.method != "POST":
        return redirect("contributor_list")
    rows = ImportRows.open(request)
    if rows is None:
        return redirect("contributor_list")

    pc.ensure_starters(ContributorCategory, request.user, request.user.contributors.all())

    existing_names = {" ".join(n.split()).lower() for n in request.user.contributors.values_list("name", flat=True)}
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

        category = pc.find(ContributorCategory, request.user, rows.value(row, "category"))   # by name or old code; a new name becomes a new category
        opening = rows.amount(row, line, "opening contribution", "opening_contribution")
        since = rows.date(row, line, "date", "opening date")
        contributor = Contributor.objects.create(
            user=request.user, name=name, name_bn=" ".join(rows.value(row, "name in bangla", "name_bn", "bangla name").split())[:200],
            phone=rows.value(row, "phone"), note=rows.value(row, "note"), category=category,
        )
        if opening:
            Contribution.objects.create(contributor=contributor, amount=opening, date=min(since or today, today), note=_("Opening balance (imported)"))

        existing_names.add(name.lower())
        created += 1

    rows.report(request, created, _("Imported %(count)s contributor(s)."))
    return redirect("contributor_list")


@login_required
def contributor_create(request):
    if request.method == 'POST':
        form = ContributorForm(request.POST)
        if form.is_valid():
            contributor = form.save(commit=False)
            contributor.user = request.user
            contributor.save()
            messages.success(request, _("Contributor '%(name)s' added.") % {"name": contributor.name})
            return redirect('contributor_list')
    else:
        form = ContributorForm()
    return render(request, 'contributors/contributor_form.html', {'form': form, 'title': _('Add Contributor')})

@login_required
def contributor_update(request, pk):
    contributor = get_object_or_404(Contributor, pk=pk, user=request.user)
    if request.method == 'POST':
        form = ContributorForm(request.POST, instance=contributor)
        if form.is_valid():
            form.save()
            messages.success(request, _("Contributor '%(name)s' updated.") % {"name": contributor.name})
            return redirect('contributor_detail', pk=contributor.pk)
    else:
        form = ContributorForm(instance=contributor)
    return render(request, 'contributors/contributor_form.html', {
        'form': form, 'title': _('Edit Contributor'), 'back_url': reverse('contributor_detail', args=[contributor.pk])})

@login_required
def contributor_delete(request, pk):
    contributor = get_object_or_404(Contributor, pk=pk, user=request.user)
    if request.method == 'POST':
        delete_with_undo(request, contributor, _("Contributor deleted: %(name)s.") % {"name": contributor.name},
                         label=contributor.name, back_url=reverse("contributor_detail", args=[contributor.pk]))
        return redirect('contributor_list')
    return render(request, 'contributors/contributor_confirm_delete.html', {'contributor': contributor})

@login_required
def contributor_detail(request, pk):
    contributor = get_object_or_404(Contributor, pk=pk, user=request.user)
    all_contributions = contributor.contributions.all()

    # All-time totals (never period-filtered).
    total_amount = all_contributions.aggregate(Sum('amount'))['amount__sum'] or 0
    total_count = all_contributions.count()
    avg_amount = total_amount / total_count if total_count > 0 else 0

    if request.method == 'POST':
        form = ContributionForm(request.POST)
        if form.is_valid():
            contribution = form.save(commit=False)
            contribution.contributor = contributor
            contribution.save()
            return redirect('contributor_detail', pk=pk)
    else:
        form = ContributionForm()

    selected_year, selected_month = _parse_year_month(request)
    contributions = all_contributions
    if selected_year:
        contributions = contributions.filter(date__year=selected_year)
    if selected_month:
        contributions = contributions.filter(date__month=selected_month)
    contributions = contributions.order_by('-date')

    period_amount = contributions.aggregate(Sum('amount'))['amount__sum'] or 0
    year_options = list(all_contributions.values_list('date__year', flat=True).distinct().order_by('-date__year'))

    if request.GET.get('export') == 'csv':
        rows = [(c.date.isoformat(), c.note or '', c.amount) for c in contributions]
        return _csv_response(
            f"{contributor.name}_contributions.csv",
            [_("Date"), _("Note"), _("Amount")],
            rows,
        )

    context = {
        'contributor': contributor,
        'contributions': contributions,
        'total_amount': total_amount,
        'total_count': total_count,
        'avg_amount': avg_amount,
        'period_amount': period_amount,
        'year_options': year_options,
        'month_choices': MONTH_CHOICES,
        'selected_year': selected_year,
        'selected_month': selected_month,
        'selected_month_date': date_cls(2000, selected_month, 1) if selected_month else None,
        'form': form,
    }
    return render(request, 'contributors/contributor_detail.html', context)

@login_required
def contributor_statement_view(request, pk):
    contributor = get_object_or_404(Contributor, pk=pk, user=request.user)
    all_contributions = contributor.contributions.all()

    selected_year, selected_month = _parse_year_month(request)
    if request.GET.get("export") in ("pdf", "xlsx"):              # the statement as a file (apps/core/statements.py)
        from apps.core.statements import respond_given

        return respond_given(request, request.GET["export"], person=contributor, contributions=all_contributions, one=_("Contributor"),
                             year=selected_year, month=selected_month, period_label=_period_label(selected_year, selected_month))
    contributions = all_contributions
    if selected_year:
        contributions = contributions.filter(date__year=selected_year)
    if selected_month:
        contributions = contributions.filter(date__month=selected_month)
    contributions = contributions.order_by('date')

    total_amount = all_contributions.aggregate(Sum('amount'))['amount__sum'] or 0
    period_amount = contributions.aggregate(Sum('amount'))['amount__sum'] or 0

    rows = [(c.date.strftime("%d %b %Y"), c.note or "-", bd_number(c.amount)) for c in contributions]

    return _render_statement(
        request, person=contributor,
        entity_label=_("Contributor"),
        entity_name=contributor.name,
        entity_meta=[(_("Name in Bangla"), contributor.name_bn), (_("Phone"), contributor.phone), (_("Category"), contributor.get_category_display())],
        period_label=_period_label(selected_year, selected_month),
        summary_rows=[
            (_("Total Given"), bd_number(total_amount), "positive"),
            (_("Given This Period"), bd_number(period_amount), ""),
        ],
        columns=[_("Date"), _("Note"), _("Amount (৳)")],
        rows=rows,
        back_url=request.META.get("HTTP_REFERER") or f"/contributors/{contributor.pk}/",
        downloads=True, look="contributor",
        words={"person": contributor.name, "phone": contributor.phone or "", "total": money(period_amount), "count": len(rows),
               "period": _period_label(selected_year, selected_month)},
    )

@login_required
def contribution_update(request, pk):
    contribution = get_object_or_404(Contribution, pk=pk, contributor__user=request.user)
    contributor = contribution.contributor
    if request.method == 'POST':
        form = ContributionForm(request.POST, instance=contribution)
        if form.is_valid():
            form.save()
            return redirect('contributor_detail', pk=contributor.pk)
    else:
        form = ContributionForm(instance=contribution)
    return render(request, 'contributors/contribution_form.html', {
        'form': form,
        'title': _('Edit Record'),
        'contributor': contributor
    })

@login_required
@require_POST
def contribution_delete(request, pk):
    contribution = get_object_or_404(Contribution, pk=pk, contributor__user=request.user)
    contributor_pk = contribution.contributor.pk
    delete_with_undo(request, contribution, _("Contribution of ৳%(amount)s deleted.") % {"amount": plain_amount(contribution.amount)},
                     label=f"{contribution.contributor.name} · {money(contribution.amount)}", back_url=reverse("contributor_detail", args=[contributor_pk]))
    return redirect('contributor_detail', pk=contributor_pk)


@login_required
@require_POST
def contributor_toggle_active_view(request, pk):
    obj = get_object_or_404(Contributor, pk=pk, user=request.user)
    return toggle_active(request, obj, "contributor_list", left_open=ZERO)       # (what they gave: no balance left open)


@login_required
def contributor_categories_view(request):
    """Add, rename, hide or delete contributor categories."""
    return pc.manage(
        request, model=ContributorCategory, people_name="contributors", title=_("Contributor categories"),
        subtitle=_("The list you pick from when adding a contributor — Family, Donor, and any of your own. You can also add one with the + beside the Category box."),
        back_url=reverse("contributor_list"), back_label=_("Contributors"), list_url=reverse("contributor_list"), kind="contributor",
    )
