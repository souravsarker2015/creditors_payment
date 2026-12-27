"""The trusted person's pages (trusted.py): the owner's list and form, the "Don't allow" link in the emails, and the page the
trusted person sees."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.core import exports

from . import history, trusted, twofactor
from .forms import CodeForm, TrustedPersonForm
from .models import EventKind, SecuritySettings, TrustedPerson
from .views import _is_it_you


def _mine(request, pk):
    return get_object_or_404(TrustedPerson.objects.select_related("user"), pk=pk, user=request.user)


def _on():
    if not trusted.on():
        raise Http404


# ── The owner ───────────────────────────────────────────────────────────────

@never_cache
@login_required
def trusted_list_view(request):
    _on()
    policy = SecuritySettings.load()
    people = trusted.of(request.user, policy)
    return render(request, "accounts/trusted/list.html", {"people": people, "room": len(people) < trusted.MOST, "most": trusted.MOST,
                                                          "look_days": policy.trusted_look_days, "mail_works": twofactor.mail_works()})


@_is_it_you
def trusted_form_view(request, pk=None):
    """Add someone, or change what they see. Another address: a new link goes there, and the old one opens nothing."""
    _on()
    user = request.user
    person = _mine(request, pk) if pk else None
    back = redirect("trusted_people")
    if person is None and user.trusted_people.count() >= trusted.MOST:
        messages.error(request, _("You can choose up to %(n)s people. Remove one first.") % {"n": trusted.MOST})
        return back
    if not user.email:
        messages.error(request, _("Add your own email first: that's where we ask you before anyone can look."))
        return redirect(reverse("account_settings") + "#email")
    if not twofactor.mail_works():
        messages.error(request, _("This needs emails, and there's no mail server yet."))
        return back
    was = person.email if person else ""
    form = TrustedPersonForm(request.POST or None, instance=person, user=user)
    if request.method == "POST" and form.is_valid():
        t = form.save(commit=False)
        moved = was.lower() != t.email.lower()
        if moved:
            t.user, t.key, t.stop_key, t.told_at = user, trusted.new_key(), trusted.new_key(), None
            t.asked_at = t.opens_at = t.answered_at = t.seen_at = None
            t.answer, t.reminded = "", []
        t.save()
        history.add(request, user, EventKind.HELPER_SET if person else EventKind.HELPER_ON, name=t.name)
        if not person:
            twofactor.notify(request, user, _("A trusted person was added to your FinTrack account"),
                             _("%(name)s (%(email)s) can now ask to look at your money when you haven't used FinTrack for a long time. You can always say no.")
                             % {"name": t.name, "email": t.email})
        if not moved:
            messages.success(request, _("Saved."))
        elif trusted.invite(t):
            messages.success(request, _("Done. We emailed %(name)s their link.") % {"name": t.name})
        else:
            messages.warning(request, _("%(name)s is saved, but the email couldn't be sent. Tap “Send the link again” in a while.") % {"name": t.name})
        return back
    return render(request, "accounts/trusted/form.html", {"form": form, "person": person, "parts": trusted.PARTS, "picked": form["shows"].value() or []})


@login_required
@require_POST
def trusted_remove_view(request, pk):
    t = _mine(request, pk)
    t.delete()
    history.add(request, request.user, EventKind.HELPER_OFF, name=t.name)
    messages.success(request, _("%(name)s can't ask or look any more.") % {"name": t.name})
    return redirect("trusted_people")


@login_required
@require_POST
def trusted_send_view(request, pk):
    """The link again. The old one stops, in case that email got into other hands."""
    from apps.core.ratelimit import mail_blocked

    _on()
    t = _mine(request, pk)
    if mail_blocked(request):
        return redirect("trusted_people")
    old, t.key = t.key, trusted.new_key()
    TrustedPerson.objects.filter(pk=t.pk).update(key=t.key)
    if trusted.invite(t):
        messages.success(request, _("We emailed %(name)s a new link. The old one doesn't work any more.") % {"name": t.name})
    else:
        TrustedPerson.objects.filter(pk=t.pk).update(key=old)
        messages.error(request, _("The email couldn't be sent. Try again in a minute."))
    return redirect("trusted_people")


@login_required
@require_POST
def trusted_practice_send_view(request, pk):
    """A practice run by email: they try it all, with nothing real opened."""
    from apps.core.ratelimit import mail_blocked

    _on()
    t = _mine(request, pk)
    if mail_blocked(request):
        return redirect("trusted_people")
    if trusted.practice(t):
        messages.success(request, _("We emailed %(name)s a practice run. You'll see here when they finish it.") % {"name": t.name})
    else:
        messages.error(request, _("The email couldn't be sent. Try again in a minute."))
    return redirect("trusted_people")


@login_required
@require_POST
def trusted_answer_view(request, pk):
    """Allow now, not now, or close it, from Home or the list."""
    _on()
    t = _mine(request, pk)
    if request.POST.get("answer") == "yes":
        trusted.allow(t, request)
        messages.success(request, _("%(name)s can look now. We emailed them.") % {"name": t.name})
    elif request.POST.get("answer") == "no":
        trusted.refuse(t, request)
        messages.success(request, _("Closed. %(name)s can't look, and can't ask again for %(n)s days.") % {"name": t.name, "n": trusted.REST_DAYS})
    return redirect("home" if request.POST.get("next") == "/" else "trusted_people")


@never_cache
@login_required
def trusted_preview_view(request, pk):
    """What they would see, in their language."""
    _on()
    t = _mine(request, pk)
    trusted.state(t)
    with translation.override(t.language):
        return render(request, "accounts/trusted/page.html", {"t": t, "who": trusted.owner_name(t.user), "step": "open", "parts": trusted.page(t), "preview": True})


# ── The links in the emails (nobody is signed in) ───────────────────────────

def _private(response):
    # The address is the way in, so it's never told to another site. Not "no-referrer": with that a browser hides where a form
    # comes from from us too (Origin: null), and Django refuses it.
    response["Referrer-Policy"] = "same-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@never_cache
def trusted_stop_view(request, key):
    """"Don't allow" in the owner's email. Opening it only asks; the button says no."""
    t = trusted.by_stop_key(key)
    if t is None:
        return _private(render(request, "accounts/trusted/stop.html", {"over": True}, status=410))
    trusted.state(t)
    with translation.override(t.user.profile.language):
        done = False
        if request.method == "POST" and t.state in ("asked", "held", "open"):
            trusted.refuse(t, request)
            done = True
        return _private(render(request, "accounts/trusted/stop.html", {"t": t, "done": done, "nothing": not done and t.state not in ("asked", "held", "open"), "rest": trusted.REST_DAYS}))


@never_cache
def trusted_page_view(request, key):
    """The trusted person's own page: a code from their mailbox first, then where it stands, or the money."""
    t = trusted.by_key(key)
    if t is None:
        return _private(render(request, "accounts/trusted/page.html", {"step": "over"}, status=410))
    with translation.override(t.language):
        return _private(_page(request, t))


def _code_first(request, t, here, **more):
    """The code from their mailbox. None once this browser has typed it."""
    if trusted.known(request, t):
        return None
    action = request.POST.get("action") if request.method == "POST" else ""
    form, masked = CodeForm(request.POST if action == "code" else None, auto=True), twofactor.masked_email(t.email)
    if action == "send":
        problem = trusted.send_code(request, t)
        if problem:
            messages.error(request, problem)
        return here
    if action == "code" and form.is_valid():
        problem = trusted.check_code(request, t, form.cleaned_data["code"])
        if not problem:
            return here
        form.add_error("code", problem)
    return render(request, "accounts/trusted/page.html", {"t": t, "who": trusted.owner_name(t.user), "step": "code", "form": form, "sent": trusted.sent(request, t),
                                                          "wait": trusted.wait_to_send(request, t), "masked": masked, "to": masked, **more})


def _page(request, t):
    here = redirect("trusted_page", t.key)
    ctx = {"t": t, "who": trusted.owner_name(t.user), "rest": trusted.REST_DAYS}
    action = request.POST.get("action") if request.method == "POST" else ""
    code = _code_first(request, t, here)
    if code is not None:
        return code
    ctx["t"] = t = trusted.catch_up(t)
    trusted.state(t)
    if action == "ask":
        if not trusted.ask(request, t):
            messages.error(request, _("That didn't work just now. Try again later."))
        return here
    if t.state != "open":
        return render(request, "accounts/trusted/page.html", ctx | {"step": t.state, "can": trusted.may_ask(t)})
    parts = trusted.page(t)
    fmt = exports.wanted(request)
    if fmt:
        return exports.respond(trusted.report(t, parts), fmt)
    trusted.first_look(request, t)
    return render(request, "accounts/trusted/page.html", ctx | {"step": "open", "parts": parts})


# ── The practice run ────────────────────────────────────────────────────────

@never_cache
def trusted_practice_view(request, key):
    """All of it once with made-up names: the code, asking, the days, the page. It never asks the owner and opens nothing real."""
    t = trusted.by_key(key)
    if t is None:
        return _private(render(request, "accounts/trusted/page.html", {"step": "over"}, status=410))
    here = redirect("trusted_practice", t.key)
    with translation.override(t.language):
        code = _code_first(request, t, here, practice=True, at=1)
        if code is not None:
            return _private(code)
        step = trusted.practice_step(request, t)
        go = {("ask", "ask"): "wait", ("wait", "skip"): "open", ("open", "end"): "done", ("done", "again"): "ask"}.get((step, request.POST.get("action")))
        if request.method == "POST":
            if go:
                trusted.practice_go(request, t, go)
                if go == "done":
                    trusted.practised(request, t)
            return _private(here)
        ctx = {"t": t, "who": trusted.owner_name(t.user), "step": step, "at": {"ask": 2, "wait": 3, "open": 4, "done": 4}[step], "practice": True}
        if step == "open":
            ctx["parts"] = trusted.practice_parts(t)
        return _private(render(request, "accounts/trusted/practice.html", ctx))
