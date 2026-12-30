from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.core.masking import hides, mask

from . import groups as gr
from .models import Kind, Level, Notification
from .services import mark_read, muted

PANEL_SIZE = 8                # lines in the drop-down: one alone, or several alike (groups.py)
PANEL_ROWS = 80               # …made from the newest this many
PAGE_SIZE = 30
ICONS = {Kind.DUE: "banknotes", Kind.CARD: "cards", Kind.BUDGET: "pie", Kind.SHORT: "wallet",
         Kind.ENTERED: "repeat", Kind.GOAL: "trophy", Kind.FARM: "sun", Kind.WORK: "check", Kind.SAFETY: "shield", Kind.APP: "server"}


def _decorate(rows):
    for n in rows:
        n.icon = ICONS.get(n.kind, "bell")
    return rows


def _day_groups(rows, today):
    """[(label, [Group])]: Today, Yesterday, then the date."""
    from django.utils.formats import date_format

    groups = []
    for n in rows:
        d = timezone.localtime(n.created_at).date()
        label = _("Today") if d == today else _("Yesterday") if d == today - timedelta(days=1) else date_format(d, "l, j F")
        if not groups or groups[-1][0] != label:
            groups.append((label, []))
        groups[-1][1].append(n)
    return [(label, gr.group(rows)) for label, rows in groups]


@login_required
def notification_list_view(request):
    show = request.GET.get("show", "all")
    if show not in ("all", "unread"):
        show = "all"
    kind = request.GET.get("kind", "")
    if kind not in Kind.values:
        kind = ""
    mine = Notification.objects.filter(user=request.user)
    qs = mine
    if show == "unread":
        qs = qs.filter(read_at__isnull=True)
    if kind:
        qs = qs.filter(kind=kind)
    urgent = {"read_at__isnull": True, "level": Level.CRITICAL}          # these stand on top, whatever day they came
    first = _decorate(list(qs.filter(**urgent)))
    page = Paginator(qs.exclude(**urgent), PAGE_SIZE).get_page(request.GET.get("page"))
    _decorate(page.object_list)
    unread_by_kind = _unread_by_kind(mine)
    from apps.accounts.models import ServerSettings

    s = ServerSettings.current()
    from apps.core import jobs
    from apps.core.ledger_views import _build_pagination_window

    query = request.GET.copy()
    query.pop("page", None)
    return render(request, "notifications/list.html", {
        "page_obj": page,
        "first": gr.group(first) if page.number == 1 else [],
        "pagination_window": _build_pagination_window(page),
        "base_query_string": query.urlencode(),
        "worker": jobs.background(),
        "groups": _day_groups(page.object_list, timezone.localdate()),
        "show": show,
        "kind": kind,
        "kinds": [(k, label, ICONS[k], unread_by_kind.get(k, 0)) for k, label in Kind.choices
                  if k != Kind.APP or request.user.is_superuser],
        "unread_total": sum(unread_by_kind.values()),
        "read_total": mine.filter(read_at__isnull=False).count(),
        "off": muted(request.user),
        "settings": s,
        "digest": _digest_state(request.user, s),
        "month_mail": _month_state(request.user, s),
        "safety_mail": _safety_state(request.user, s),
        "hide_out": hides(request.user),
        "push": _push_state(request.user, s),
    })


def _push_state(user, s):
    """Notifications with the app closed: the person's devices and choices — None when the admin has it off, or
    there's no worker to send them. The site's keys are made here the first time, so the page can offer it."""
    from apps.accounts.models import UserProfile

    from . import push

    if not push.offered(s):
        return None
    p = UserProfile.objects.filter(user=user).values("push_everything", "push_details").first() or {}
    return {"key": push.keys(s)[1], "devices": list(user.push_devices.all()),
            "everything": p.get("push_everything", False), "details": p.get("push_details", True)}


def _digest_state(user, s):
    """The morning email's switch for this person — None when the admin has it off, or there's no worker to send it."""
    from apps.accounts.models import UserProfile
    from apps.core import jobs

    if not (s.notify_on and s.digest_on and jobs.background()):
        return None
    on = UserProfile.objects.filter(user=user).values_list("notify_email", flat=True).first()
    return {"on": True if on is None else on, "hour": f"{s.digest_hour:02d}:00", "email": user.email}


def _month_state(user, s):
    """The monthly email's switch — None when the admin has it off, or there's no worker to send it."""
    from apps.accounts.models import UserProfile
    from apps.core import jobs

    if not (s.month_email_on and jobs.background()):
        return None
    on = UserProfile.objects.filter(user=user).values_list("month_email", flat=True).first()
    return {"on": True if on is None else on, "email": user.email, "files": s.month_files_most}


def _safety_state(user, s):
    """The monthly security summary's switch — None when the admin has it off, or there's no worker to send it."""
    from apps.accounts.models import UserProfile
    from apps.core import jobs

    if not (s.safety_email_on and jobs.background()):
        return None
    on = UserProfile.objects.filter(user=user).values_list("safety_email", flat=True).first()
    return {"on": True if on is None else on, "email": user.email}


def _unread_by_kind(qs):
    from django.db.models import Count

    return {r["kind"]: r["n"] for r in qs.filter(read_at__isnull=True).values("kind").annotate(n=Count("pk")).order_by()}


@login_required
@never_cache
def panel_view(request):
    """The drop-down under the bell, filled in when it opens: what needs you, what's new, what you've seen; what's alike on one line."""
    mine = Notification.objects.filter(user=request.user)
    unread = _decorate(list(mine.filter(read_at__isnull=True)[:PANEL_ROWS]))
    rows = unread + (_decorate(list(mine.filter(read_at__isnull=False)[:PANEL_SIZE])) if len(unread) < PANEL_ROWS else [])
    sections, shown, room = [], 0, PANEL_SIZE
    for name, found in gr.sections(rows):
        found = found[:room]
        if not found:
            break
        sections.append((name, found))
        room -= len(found)
        shown += sum(len(g.rows) for g in found)
    return render(request, "notifications/_panel.html", {
        "sections": sections,
        "unread": mine.filter(read_at__isnull=True).count(),
        "urgent": gr.urgent(request.user),
        "more": max(mine.count() - shown, 0),
    })


@login_required
@never_cache
def count_view(request):
    """How many are unread, for the bell's number (asked every minute or so while a page is open). With ?after=<id>:
    also the unread ones that came in since, for "Show them on this device too"."""
    from django.urls import reverse

    unread = Notification.objects.filter(user=request.user, read_at__isnull=True)
    data = {"unread": unread.count(), "urgent": gr.urgent(request.user),
            "latest": Notification.objects.filter(user=request.user).order_by("-pk").values_list("pk", flat=True).first() or 0}
    after = request.GET.get("after", "")
    if after.isdigit():
        words = mask if hides(request.user) else str
        data["new"] = [{"id": n.pk, "title": words(n.title), "body": words(n.body), "open": reverse("notification_open", args=[n.pk])}
                       for n in unread.filter(pk__gt=int(after)).order_by("-pk")[:5]]
    return JsonResponse(data)


def _safe(request, url, fallback):
    return url if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()) else fallback


@login_required
def open_view(request, pk):
    """A notification tapped: marked read, and on to where it points."""
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    mark_read(Notification.objects.filter(pk=n.pk))
    return redirect(_safe(request, n.url, "notifications"))


def _back(request):
    return redirect(_safe(request, request.POST.get("next"), "notifications"))


@login_required
@require_POST
def read_view(request, pk):
    """Mark one read, or unread again."""
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    Notification.objects.filter(pk=n.pk).update(read_at=None if n.read_at else timezone.now())
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"unread": Notification.objects.filter(user=request.user, read_at__isnull=True).count()})
    return _back(request)


@login_required
@require_POST
def read_all_view(request):
    qs = Notification.objects.filter(user=request.user)
    kind = request.POST.get("kind", "")
    if kind in Kind.values:
        qs = qs.filter(kind=kind)
    if "ids" in request.POST:                                # a group's own button: only those
        qs = qs.filter(pk__in=[int(x) for x in request.POST["ids"].split(",")[:500] if x.isdigit() and len(x) < 12])
    n = mark_read(qs)
    if request.headers.get("X-Requested-With") == "XMLHttpRequest":
        return JsonResponse({"unread": Notification.objects.filter(user=request.user, read_at__isnull=True).count()})
    if n:
        messages.success(request, ngettext("%(n)s notification marked as read.", "%(n)s notifications marked as read.", n) % {"n": n})
    return _back(request)


def _sign_in_device(request):
    from apps.accounts.models import SignIn
    from apps.accounts.signins import SESSION_KEY

    return SignIn.objects.filter(pk=request.session.get(SESSION_KEY), user=request.user).values_list("device", flat=True).first() or ""


@login_required
@require_POST
def push_view(request):
    """This device signs up for notifications with the app closed, or stops (static/js/bell.js)."""
    from . import push
    from .models import PushDevice

    endpoint = request.POST.get("endpoint", "")
    if request.POST.get("off"):
        PushDevice.objects.filter(user=request.user, endpoint=endpoint).delete()
        return JsonResponse({"ok": True})
    if not push.offered():
        return JsonResponse({"ok": False}, status=409)
    d = push.add_device(request.user, endpoint, request.POST.get("p256dh", ""), request.POST.get("auth", ""),
                        push.device_name(request.META.get("HTTP_USER_AGENT", "")), sign_in_device=_sign_in_device(request))
    return JsonResponse({"ok": d is not None}, status=200 if d else 400)


@login_required
@require_POST
def push_test_view(request):
    """A test to this person's devices — from the worker, the way the real ones go."""
    from apps.core import tasks

    if not request.user.push_devices.exists():
        messages.info(request, _("Turn it on for a device first."))
    else:
        try:
            tasks.push_test.apply_async(args=[request.user.pk], retry=False)
        except Exception:  # noqa: BLE001 — the queue is down
            messages.error(request, _("The background worker can't be reached right now. Try again in a minute."))
        else:
            messages.success(request, _("A test is on its way. It should show on your devices in a few seconds."))
    return _back(request)


@login_required
@require_POST
def push_remove_view(request, pk):
    from .models import PushDevice

    if PushDevice.objects.filter(pk=pk, user=request.user).delete()[0]:
        messages.success(request, _("That device won't get notifications any more."))
    return _back(request)


@login_required
@require_POST
def clear_view(request):
    """Remove the ones already read (the unread ones stay)."""
    n = Notification.objects.filter(user=request.user, read_at__isnull=False).delete()[0]
    messages.success(request, ngettext("%(n)s read notification removed.", "%(n)s read notifications removed.", n) % {"n": n}
                     if n else _("There were no read notifications to remove."))
    return _back(request)


@login_required
@require_POST
def settings_view(request):
    """Which kinds this person wants: the ticked ones. Turning a kind off also clears its unread ones."""
    from apps.accounts.models import UserProfile

    wanted = set(request.POST.getlist("kind"))
    off = sorted(k for k in Kind.values if k not in wanted and (k != Kind.APP or request.user.is_superuser))
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    profile.notify_off = off
    fields = ["notify_off"]
    if request.POST.get("digest_shown"):          # the switch was on the page (the admin's on, a worker runs)
        profile.notify_email = bool(request.POST.get("notify_email"))
        fields.append("notify_email")
    if request.POST.get("month_shown"):
        profile.month_email = bool(request.POST.get("month_email"))
        fields.append("month_email")
    if request.POST.get("push_shown"):
        profile.push_everything = request.POST.get("push_what") == "all"
        profile.push_details = bool(request.POST.get("push_details"))
        fields += ["push_everything", "push_details"]
    if request.POST.get("safety_shown"):
        profile.safety_email = bool(request.POST.get("safety_email"))
        fields.append("safety_email")
    if request.POST.get("hide_shown"):
        profile.hide_amounts_out = bool(request.POST.get("hide_amounts_out"))
        fields.append("hide_amounts_out")
    profile.save(update_fields=fields)
    if off:
        mark_read(Notification.objects.filter(user=request.user, kind__in=off))
    messages.success(request, _("Saved. You'll get the kinds you ticked."))
    return _back(request)
