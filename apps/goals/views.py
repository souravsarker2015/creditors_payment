from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.core.flow import record_initial
from apps.core.templatetags.ui import bd_number, money
from apps.trash.undo import delete_with_undo
from .forms import AutoSaveForm, EntryForm, GoalForm
from .models import AutoSave, GoalEntry, SavingsGoal
from .services import TONES, goal_rows, last_12, monthly_net, progress, run_due_autosaves, sync_reached, totals

STATUSES = ("active", "reached", "archived")


def _next(request, fallback):
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return nxt
    return fallback


@login_required
def goal_list_view(request):
    catch_up_autosaves(request, page=True)
    status = request.GET.get("status", "active")
    if status not in STATUSES:
        status = "active"
    counts = {s: len(goal_rows(request.user, s)) for s in STATUSES}
    return render(request, "goals/goal_list.html", {
        "rows": goal_rows(request.user, status),
        "status": status,
        "counts": counts,
        "totals": totals(request.user),
        "entry_form": EntryForm(),
    })


def catch_up_autosaves(request, page=False):
    """Post any auto-save deposits that fell due since the last visit.
    `page`: only opening a page — with Celery on the worker posts them each hour, so the page doesn't."""
    from apps.core import jobs

    if page and not jobs.pages_do_it():
        return
    created, reached = run_due_autosaves(request.user)
    if created:
        from django.utils.translation import ngettext
        messages.info(request, ngettext("%(count)s auto-save deposit was added.", "%(count)s auto-save deposits were added.", created) % {"count": created})
    for name in reached:
        messages.success(request, _("🎉 Goal reached: %(name)s! Its auto-save has stopped.") % {"name": name})


def _goal_form(request, goal=None):
    form = GoalForm(request.POST or None, instance=goal)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.user = request.user
        obj.save()
        messages.success(request, _("Goal saved: %(name)s.") % {"name": obj.name})
        return redirect("goal_detail", pk=obj.pk)
    return render(request, "goals/goal_form.html", {
        "form": form,
        "title": _("Edit Goal") if goal else _("New Savings Goal"),
        "back": reverse("goal_detail", args=[goal.pk]) if goal else reverse("goal_list"),
    })


@login_required
def goal_create_view(request):
    return _goal_form(request)


@login_required
def goal_edit_view(request, pk):
    return _goal_form(request, get_object_or_404(SavingsGoal, pk=pk, user=request.user))


@login_required
def goal_detail_view(request, pk):
    catch_up_autosaves(request, page=True)
    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
    form = EntryForm(goal=goal, initial=record_initial(request, ()))         # (?amount=: from "Extra money came")
    if request.method == "POST":
        form = EntryForm(request.POST, goal=goal)
        if form.is_valid():
            _save_entry(request, goal, form)
            return redirect(_next(request, reverse("goal_detail", args=[goal.pk])))
    info = progress(goal)
    info["tone"] = TONES[info["state"]]
    schedule = info["autosave"]
    autosave_form = AutoSaveForm(instance=schedule, plan=info["needed_per_month"])
    months = last_12()
    return render(request, "goals/goal_detail.html", {
        "goal": goal, "p": info, "form": form, "autosave_form": autosave_form,
        "entries": goal.entries.all(),
        "months": months, "monthly": monthly_net(goal, months),
    })


def _save_entry(request, goal, form):
    was_reached = goal.reached_at is not None
    entry = form.save(commit=False)
    entry.goal = goal
    entry.save()
    sync_reached(goal)
    if goal.reached_at and not was_reached:
        messages.success(request, _("🎉 Goal reached: %(name)s! You saved the full %(amount)s.") % {
            "name": goal.name, "amount": "৳" + bd_number(goal.target_amount, 0)})
    elif entry.kind == GoalEntry.DEPOSIT:
        messages.success(request, _("৳%(amount)s added to %(name)s.") % {"amount": bd_number(entry.amount, 0), "name": goal.name})
    else:
        messages.success(request, _("৳%(amount)s taken out of %(name)s.") % {"amount": bd_number(entry.amount, 0), "name": goal.name})


@login_required
@require_POST
def entry_create_view(request, pk):
    """Quick "Add money" from the goals list."""
    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
    form = EntryForm(request.POST, goal=goal)
    if form.is_valid():
        _save_entry(request, goal, form)
    else:
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
    return redirect(_next(request, reverse("goal_list")))


@login_required
def entry_edit_view(request, pk):
    entry = get_object_or_404(GoalEntry, pk=pk, goal__user=request.user)
    goal = entry.goal
    form = EntryForm(request.POST or None, instance=entry, goal=goal)
    if request.method == "POST" and form.is_valid():
        form.save()
        sync_reached(goal)
        messages.success(request, _("Entry updated."))
        return redirect("goal_detail", pk=goal.pk)
    return render(request, "goals/entry_form.html", {
        "form": form, "title": _("Edit Entry"), "back": reverse("goal_detail", args=[goal.pk]),
    })


@login_required
@require_POST
def entry_delete_view(request, pk):
    entry = get_object_or_404(GoalEntry, pk=pk, goal__user=request.user)
    goal = entry.goal
    delete_with_undo(request, entry, _("Entry deleted."), label=f"{goal.name} · {money(entry.amount)}", back_url=reverse("goal_detail", args=[goal.pk]))
    sync_reached(goal)
    return redirect("goal_detail", pk=goal.pk)


@login_required
@require_POST
def goal_toggle_active_view(request, pk):
    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
    goal.is_active = not goal.is_active
    goal.save(update_fields=["is_active", "updated_at"])
    messages.success(request, (_("'%(name)s' is active again.") if goal.is_active else _("'%(name)s' archived. Its history is kept.")) % {"name": goal.name})
    return redirect(_next(request, reverse("goal_list")))


@login_required
@require_POST
def goal_delete_view(request, pk):
    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
    name = goal.name
    delete_with_undo(request, goal, _("Goal deleted: %(name)s.") % {"name": name}, label=name, back_url=reverse("goal_detail", args=[goal.pk]))
    return redirect("goal_list")


@login_required
@require_POST
def autosave_save_view(request, pk):
    """Create or update the goal's auto-save schedule."""
    goal = get_object_or_404(SavingsGoal, pk=pk, user=request.user)
    schedule = AutoSave.objects.filter(goal=goal).first()
    form = AutoSaveForm(request.POST, instance=schedule)
    if form.is_valid():
        obj = form.save(commit=False)
        obj.goal = goal
        obj.is_active = True
        obj.save()
        messages.success(request, _("Auto-save set: ৳%(amount)s %(freq)s, next on %(date)s.") % {
            "amount": bd_number(obj.amount, 0), "freq": obj.get_frequency_display().lower(),
            "date": obj.next_effective_date.strftime("%d %b %Y")})
        catch_up_autosaves(request)  # a schedule starting today posts right away
    else:
        for errors in form.errors.values():
            for e in errors:
                messages.error(request, e)
    return redirect("goal_detail", pk=goal.pk)


@login_required
@require_POST
def autosave_toggle_view(request, pk):
    schedule = get_object_or_404(AutoSave, goal__pk=pk, goal__user=request.user)
    if schedule.is_active:
        schedule.is_active = False
        messages.success(request, _("Auto-save paused."))
    else:
        # Resume from the next upcoming date — never back-fill the paused weeks.
        today = timezone.localdate()
        while schedule.effective_date(schedule.next_run_date) < today:
            schedule.next_run_date = schedule.advance(schedule.next_run_date)
        schedule.is_active = True
        messages.success(request, _("Auto-save resumed. Next deposit on %(date)s.") % {
            "date": schedule.next_effective_date.strftime("%d %b %Y")})
    schedule.save(update_fields=["is_active", "next_run_date", "updated_at"])
    return redirect("goal_detail", pk=pk)


@login_required
@require_POST
def autosave_delete_view(request, pk):
    schedule = get_object_or_404(AutoSave, goal__pk=pk, goal__user=request.user)
    delete_with_undo(request, schedule, _("Auto-save removed. Deposits it already made are kept."),
                     label=f"{schedule.goal.name} · {money(schedule.amount)}", back_url=reverse("goal_detail", args=[pk]))
    return redirect("goal_detail", pk=pk)
