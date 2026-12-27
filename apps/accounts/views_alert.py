"""The page behind "This wasn't me" in a security email, and the same question on a device they already use (alerts.py)."""
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import translation
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import alerts, history, signins, twofactor
from .models import AlertKind, EventKind, SecurityAlert


@never_cache
def security_alert_view(request, token):
    """Opened from the email, signed in or not. Looking changes nothing; the button does."""
    alert = alerts.by_token(token)
    if alert is None:
        return render(request, "accounts/alert.html", {"over": True}, status=410)
    language = alert.user.profile.language              # the email's language, whatever this browser is set to
    with translation.override(language):
        response = _answer(request, alert)
    if settings.LANGUAGE_COOKIE_NAME not in request.COOKIES:      # the next page (a new password) too
        response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language, samesite="Lax", secure=request.is_secure())
    return response


def _answer(request, alert):
    if request.method == "POST" and request.POST.get("answer") == "me":
        alerts.answer(alert, "me")
        return render(request, "accounts/alert.html", {"fine": True})
    if request.method == "POST" and request.POST.get("answer") == "not":
        stuck = alerts.two_step_since(alert)
        user = alerts.secure(alert, request)
        logout(request)
        messages.success(request, _("Everyone is signed out, and the old password doesn't work any more. Choose a new one now."))
        if stuck:
            messages.warning(request, _("Two-step sign-in was turned on from that device. If its codes aren't yours, ask an admin to reset it."))
        return redirect(reverse("password_reset_confirm", kwargs={"uidb64": urlsafe_base64_encode(force_bytes(user.pk)),
                                                                   "token": default_token_generator.make_token(user)}))
    device = signins.describe(alert.sign_in.user_agent) if alert.sign_in else ""
    return render(request, "accounts/alert.html", {
        "alert": alert, "device": device, "ip": alert.sign_in.ip if alert.sign_in else "",
        "old_email": twofactor.masked_email(alerts.email_since(alert)), "new_device": alert.kind == AlertKind.DEVICE,
    })


@login_required
@require_POST
def security_alert_answer_view(request, pk):
    """"Was this you?" on Home or the account page. No: that device and every other are signed out; then a new password."""
    alert = get_object_or_404(SecurityAlert, pk=pk, user=request.user, kind=AlertKind.DEVICE, answer="")
    mine = alerts.to_ask(request)
    if mine is None or mine.pk != alert.pk:
        return redirect(reverse("account_settings") + "#sign-ins")
    if request.POST.get("answer") == "me":
        alerts.answer(alert, "me")
        messages.success(request, _("Good. We won't ask about that one again."))
        return redirect(request.POST.get("next") if request.POST.get("next") in ("/",) else reverse("account_settings") + "#sign-ins")
    alerts.answer(alert, "not")
    signins.sign_out_others(request.user, request)
    history.add(request, request.user, EventKind.NOT_ME)
    twofactor.forget_devices(request.user)
    messages.warning(request, _("That device is signed out, and so is every other one. Whoever it was knows your password: change it now."))
    return redirect(reverse("account_settings") + "#password")
