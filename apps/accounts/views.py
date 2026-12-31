import json
import logging
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode, urlparse

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, logout, update_session_auth_hash
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.forms import PasswordChangeForm, SetPasswordForm
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse, reverse_lazy
from django.utils import timezone, translation
from django.utils.encoding import force_bytes
from django.utils.formats import date_format
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_encode
from django.utils.translation import gettext as _, ngettext
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.core.masking import hides
from apps.core.nav import back_to

from . import alerts, bigstep, history, passkeys, quicklock, safety_mail, sheet, signins, totp, trusted, twofactor
from .forms import (
    AI_FIELDS, BACKUP_FIELDS, HEALTH_FIELDS, CardUseSettingsForm, JOB_FIELDS, MAIL_FIELDS, OFTEN_FIELDS, AiSettingsForm, BackupSettingsForm, NotifySettingsForm, OftenBackupForm, StatusApiForm, CodeForm, PasswordForm, EmailChangeForm, HealthSettingsForm, JobsSettingsForm, LoginForm, MailSettingsForm, PasswordAndCodeForm,
    DOOR_FIELDS, DoorForm, TRIAL_FIELDS, TrialForm, LIMIT_FIELDS, SMS_FIELDS, TEXT_FIELDS, WA_FIELDS, SmsForm, TextLimitForm, WhatsAppForm, BackupLockForm, DriveForm, DriveKeepForm, LimitsForm, ProfileForm, SecuritySettingsForm, SignupForm, ThrottledPasswordResetForm, TwoFactorVerifyForm, UserAdminForm,
    UserCreateForm, email_taken, signup_counted, signup_limited,
)
from .models import (
    AccentTheme, BackgroundTheme, EventKind, Language, Passkey, SecuritySettings, ServerSettings, SignIn, SignInHow, ThemeMode, TwoFactor, TwoFactorMethod, UserProfile, ViewMode,
)

logger = logging.getLogger(__name__)
User = get_user_model()


def _safe_next(request):
    """Where to go after signing in: the page that asked for it, if it's ours."""
    nxt = request.POST.get("next") or request.GET.get("next") or ""
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return ""


def notify_password_changed(request, user):
    twofactor.notify(request, user, _("Your FinTrack password was changed"),
                     _("The password of your FinTrack account was changed on %(when)s.") % {"when": twofactor.when_text()}, kind="password")


def send_set_password_email(request, user, welcome=False):
    """Email a one-day link to choose a password (a new account, or an admin
    sending someone a reset). Returns True when it went out."""
    link = request.build_absolute_uri(reverse("password_reset_confirm", kwargs={
        "uidb64": urlsafe_base64_encode(force_bytes(user.pk)), "token": default_token_generator.make_token(user)}))
    ctx = {"user": user, "link": link, "welcome": welcome, "login_url": request.build_absolute_uri(reverse("login"))}
    subject = _("Your FinTrack account is ready") if welcome else _("Reset your FinTrack password")
    try:
        send_mail(subject, render_to_string("accounts/email/set_password.txt", ctx, request=request), None, [user.email])
        return True
    except Exception:  # noqa: BLE001
        logger.exception("Couldn't send the set-password email to user %s", user.pk)
        return False


def signup_view(request):
    if not SecuritySettings.load().open_signup:
        messages.info(request, _("New accounts are added by the site's admin. Ask them for one."))
        return redirect("login")
    if request.method == "POST":
        form = SignupForm(request.POST)
        if signup_limited(request):
            messages.error(request, _("Too many new accounts from here. Try again in an hour."))
        elif form.is_valid():
            user = form.save()
            signup_counted(request)
            messages.success(request, _("Account created successfully!"))
            return twofactor.finish_login(request, user, True, lambda: redirect("home"), new_account=True)
    else:
        form = SignupForm()
    return render(request, "accounts/signup.html", {"form": form})


def login_view(request):
    """Step one: the password. With two-step sign-in on (and this device not
    trusted), step two asks for the code before anyone is signed in."""
    if request.method == "POST":
        form = LoginForm(request, data=request.POST)
        if form.is_valid():
            user = form.get_user()
            remember, nxt = form.cleaned_data.get("remember_me"), _safe_next(request)
            tf = twofactor.enabled_for(user)
            if tf and not twofactor.is_trusted(request, user, tf):
                twofactor.start_pending(request, user, remember, nxt)
                if tf.method == TwoFactorMethod.EMAIL:      # the code is on its way when the page opens
                    problem = twofactor.send_code(request, user) if twofactor.email_usable(user, tf) else ""
                    if problem:
                        messages.error(request, problem)
                return redirect("two_factor_verify")
            messages.success(request, _("Welcome back, %(username)s!") % {"username": user.first_name or user.username})
            return twofactor.finish_login(request, user, remember, lambda: redirect(nxt or "home"),
                                          how=SignInHow.TRUSTED if tf else SignInHow.PASSWORD)
    else:
        form = LoginForm(request)
    rules = SecuritySettings.load()
    return render(request, "accounts/login.html", {"form": form, "next": _safe_next(request), "open_signup": rules.open_signup,
                                                   "passkey_login": passkeys.possible(request, rules) and Passkey.objects.filter(site=passkeys.site(request)).exists()})


@never_cache
def two_factor_verify_view(request):
    """Step two: the code from the app, one sent by email, or a recovery code. ?use= says which one the page asks for;
    any right one is taken whichever it is."""
    user, pending = twofactor.pending_user(request)
    if user is None:
        messages.info(request, _("Please sign in again."))
        return redirect("login")
    tf = twofactor.enabled_for(user)
    if tf is None:   # turned off in the meantime
        return twofactor.finish_login(request, user, pending["remember"], lambda: redirect(pending["next"] or "home"))
    if twofactor.code_rounds_over(user):
        request.session.pop(twofactor.PENDING, None)
        messages.error(request, _("Too many wrong codes for this account. Signing in is paused for %(minutes)s minutes.")
                       % {"minutes": twofactor.conf_minutes()})
        return redirect("login")
    rules = twofactor.policy()
    lost = tf.method == TwoFactorMethod.APP and not twofactor.secret_of(tf)      # the server was moved: the app's codes can't be checked
    by_app, by_email = tf.method == TwoFactorMethod.APP and not lost, twofactor.email_usable(user, tf, rules)
    use = request.GET.get("use")
    if use not in ("app", "email", "recovery") or (use == "app" and not by_app) or (use == "email" and not by_email):
        use = "app" if by_app else "email" if by_email else "recovery"
    if request.method == "POST" and request.POST.get("action") == "send":
        problem = twofactor.send_code(request, user) if by_email else _("Codes by email aren't on for this account.")
        if problem:
            messages.error(request, problem)
        return redirect(reverse("two_factor_verify") + "?use=email")
    form = TwoFactorVerifyForm(request.POST or None, trust_days=rules.trust_days, recovery=use == "recovery", auto=use != "recovery")
    if request.method == "POST" and form.is_valid():
        how = twofactor.check_code(tf, form.cleaned_data["code"], request=request)
        if how:
            nxt = pending["next"] or "home"
            response = twofactor.finish_login(request, user, pending["remember"], lambda: redirect(nxt), how=how)
            if form.cleaned_data.get("trust"):
                twofactor.trust_device(response, request, user, tf, rules)
            if how == "recovery":
                left = tf.recovery_left
                messages.warning(request, _("You signed in with a recovery code. %(left)s left — make new ones from Account & security if you're running low.") % {"left": left})
                twofactor.notify(request, user, _("A recovery code was used on your FinTrack account"),
                                 _("Someone signed in to your FinTrack account with a recovery code on %(when)s. %(left)s codes are left.") % {"when": twofactor.when_text(), "left": left})
            else:
                messages.success(request, _("Welcome back, %(username)s!") % {"username": user.first_name or user.username})
            return response
        history.add(request, user, EventKind.WRONG_CODE)
        pending["tries"] = pending.get("tries", 0) + 1
        request.session[twofactor.PENDING] = pending
        if pending["tries"] >= twofactor.max_tries():
            request.session.pop(twofactor.PENDING, None)
            if twofactor.codes_ran_out(request, user):
                messages.error(request, _("Too many wrong codes for this account. Signing in is paused for %(minutes)s minutes.")
                               % {"minutes": twofactor.conf_minutes()})
            else:
                messages.error(request, _("Too many wrong codes. Sign in again."))
            return redirect("login")
        form.add_error("code", {
            "app": _("That code isn't right. Check the time on your phone, and use the newest code."),
            "email": _("That code isn't right, or it's too old. Use the newest email."),
            "recovery": _("That code isn't right, or it was used before."),
        }[use])
    sent, wait = twofactor.last_mailed(request, user)
    return render(request, "accounts/two_factor_verify.html", {
        "form": form, "pending_user": user, "use": use, "by_app": by_app, "by_email": by_email,
        "to": twofactor.masked_email(user.email), "sent": sent or bool(form.errors), "wait": wait, "minutes": rules.email_code_minutes,
        "lost": lost,
    })


def logout_view(request):
    signins.ended(request)
    logout(request)
    messages.info(request, _("You have been logged out."))
    response = redirect("login")
    # Pages kept on the phone for working offline hold this person's figures.
    response["Clear-Site-Data"] = '"cache"'
    return response


@login_required
@require_POST
def update_preferences_view(request):
    """Persist theme/accent/background/language to the user's profile.

    Any of the fields may be posted; only the ones present are
    updated. A language change also activates the new language for this
    response and sets the language cookie Django's LocaleMiddleware reads,
    so the redirect below re-renders fully translated.
    """
    profile, _created = UserProfile.objects.get_or_create(user=request.user)

    theme_mode = request.POST.get("theme_mode")
    accent = request.POST.get("accent")
    background = request.POST.get("background")
    language = request.POST.get("language")
    view_mode = request.POST.get("view_mode")
    if request.POST.get("hide_amounts") in ("0", "1"):
        profile.hide_amounts = request.POST["hide_amounts"] == "1"
    if request.POST.get("hide_amounts_out") in ("0", "1"):
        profile.hide_amounts_out = request.POST["hide_amounts_out"] == "1"

    if view_mode in ViewMode.values:
        profile.view_mode = view_mode
    if theme_mode in ThemeMode.values:
        profile.theme_mode = theme_mode
    if accent in AccentTheme.values:
        profile.accent = accent
    if background in BackgroundTheme.values:
        profile.background = background
    if language in Language.values:
        profile.language = language
        translation.activate(language)

    profile.save()

    # Theme/accent/background/view-only changes are fired from JS as a background request —
    # the toggle already applied itself instantly client-side, so there's
    # nothing to re-render. A language change needs a real navigation
    # because translated strings are resolved server-side.
    if request.headers.get("X-Preferences-Fetch") == "1" and language not in Language.values:
        return HttpResponse(status=204)

    response = HttpResponseRedirect(back_to(request, request.POST.get("next") or request.META.get("HTTP_REFERER"), reverse("home")))
    if language in Language.values:
        response.set_cookie(settings.LANGUAGE_COOKIE_NAME, language)
    return response


# ── Account & security ────────────────────────────────────────────────────
def _change_email(request, user, new):
    """Saves the address; the old inbox hears about it, in case it wasn't them."""
    old, user.email = user.email, new
    user.save(update_fields=["email"])
    if old.lower() != new.lower():
        history.add(request, user, EventKind.EMAIL, to=twofactor.masked_email(new))
    if old and old.lower() != new.lower():
        twofactor.notify(request, user, _("The email of your FinTrack account was changed"),
                         _("The email address of your FinTrack account was changed to %(email)s on %(when)s. Messages, and any codes for signing in, go there from now on.")
                         % {"email": twofactor.masked_email(new), "when": twofactor.when_text()}, to=old, kind="email", old_email=old)


def _named_site(request):
    """The site's own domain name (SITE_URL), when this page was opened by its IP address: passkeys work there."""
    url = getattr(settings, "SITE_URL", "")
    host = urlparse(url).hostname or ""
    return url if host and not passkeys.is_ip(host) and host != passkeys.site(request) else ""


@login_required
def account_view(request):
    user = request.user
    profile_form = ProfileForm(instance=user, prefix="profile")
    email_form = EmailChangeForm(user, prefix="email")
    password_form = PasswordChangeForm(user, prefix="pw")
    policy = SecuritySettings.load()
    policy_form = SecuritySettingsForm(instance=policy, prefix="policy") if user.is_superuser else None
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile":
            profile_form, was = ProfileForm(request.POST, instance=user, prefix="profile"), user.get_username()
            if profile_form.is_valid():
                profile_form.save()
                if user.get_username() != was:
                    history.add(request, user, EventKind.USERNAME, name=f"{was} → {user.get_username()}")
                messages.success(request, _("Profile saved."))
                return redirect("account_settings")
        elif action == "email":
            email_form = EmailChangeForm(user, request.POST, prefix="email")
            if email_form.is_valid():
                new = email_form.cleaned_data["email"]
                if twofactor.enabled_for(user) and new.lower() != user.email.lower():
                    request.session[twofactor.NEW_EMAIL] = new          # codes may go there: it's confirmed first
                    return redirect("two_factor_new_email")
                _change_email(request, user, new)
                messages.success(request, _("Email saved. If you forget your password, a reset link will go to %(email)s.") % {"email": user.email})
                return redirect(reverse("account_settings") + "#email")
        elif action == "password":
            password_form = PasswordChangeForm(user, request.POST, prefix="pw")
            if password_form.is_valid():
                password_form.save()
                update_session_auth_hash(request, password_form.user)   # stay signed in here
                signins.touch(request)
                history.add(request, user, EventKind.PASSWORD)
                notify_password_changed(request, password_form.user)
                messages.success(request, _("Password changed."))
                response = redirect(reverse("account_settings") + "#password")
                twofactor.password_changed(password_form.user, request, response)
                return response
        elif action == "policy" and user.is_superuser:
            policy_form = SecuritySettingsForm(request.POST, instance=policy, prefix="policy")
            if policy_form.is_valid():
                policy = policy_form.save(commit=False)
                policy.updated_by = user
                policy.save()
                messages.success(request, _("Security settings saved."))
                return redirect(reverse("account_settings") + "#policy")
    tf = twofactor.enabled_for(user)
    checks = twofactor.checkup(user, tf)
    lock, row = quicklock.of(user), quicklock.row_of(request)
    paper = sheet.of(user)
    return render(request, "accounts/account.html", {
        "profile_form": profile_form, "email_form": email_form, "password_form": password_form,
        "policy_form": policy_form, "policy": policy, "tf": tf,
        "checks": checks, "checks_ok": sum(c["ok"] for c in checks), "low_codes": tf is not None and tf.recovery_left < twofactor.LOW_CODES,
        "by_app": tf is not None and tf.method == TwoFactorMethod.APP, "masked": twofactor.masked_email(user.email),
        "email_offered": twofactor.email_offered(user, policy), "mail_works": twofactor.mail_works() if user.is_superuser else True,
        "two_factor_required": policy.requires_two_factor(user),
        "ask_device": alerts.to_ask(request), "quick_lock_set": lock if lock is not None and quicklock.readable(lock) else None,
        "lock_works_here": row is not None and lock is not None and quicklock.applies(lock, row),
        "passkeys": user.passkeys.all(), "passkey_ids": json.dumps(list(user.passkeys.filter(site=passkeys.site(request)).values_list("key_id", flat=True))),
        "passkey_user": passkeys.handle(user), "passkeys_on": policy.passkeys, "passkeys_here": passkeys.possible(request, policy), "here": passkeys.site(request),
        "named_site": _named_site(request),
        "sign_ins": signins.active(user, request), "wrong_lately": history.wrong_lately(user),
        "trusted_on": policy.trusted_people, "helpers": trusted.of(user), "ask_helper": trusted.to_answer(user, policy),
        "hide_out": hides(user), "sheet_printed": paper.printed_at, "sheet_changed": sheet.changed(user, paper), "sheet_check": sheet.check_due(user, paper),
    })


@login_required
@require_POST
def sign_out_device_view(request, pk):
    if pk == request.session.get(signins.SESSION_KEY):
        return logout_view(request)
    row = SignIn.objects.filter(pk=pk, user=request.user).first()
    if signins.sign_out(request.user, pk):
        history.add(request, request.user, EventKind.OUT_DEVICE, name=row.name or signins.describe(row.user_agent))
        messages.success(request, _("That device is signed out."))
    return redirect(reverse("account_settings") + "#sign-ins")


@login_required
@require_POST
def name_device_view(request, pk):
    if signins.rename(request.user, pk, request.POST.get("name", "")):
        messages.success(request, _("Saved."))
    return redirect(reverse("account_settings") + "#sign-ins")


@login_required
@require_POST
def sign_out_others_view(request):
    n = signins.sign_out_others(request.user, request)
    if n:
        history.add(request, request.user, EventKind.OUT_ALL, n=n)
        messages.success(request, _("Signed out everywhere else (%(count)s).") % {"count": n})
    else:
        messages.info(request, _("You weren't signed in anywhere else."))
    return redirect(reverse("account_settings") + "#sign-ins")


# ── Two-step sign-in: turn on, codes by email, recovery codes, turn off ───
SETUP_SECRET = "2fa_setup_secret"


@never_cache
@login_required
def security_history_view(request):
    """Every sign-in, sign-out, wrong try and change (history.py), by day; ?show= one kind, ?month=2026-12 one month. At the top, the
    month in four numbers (the same as in the monthly email, safety_mail.py)."""
    from apps.core.ledger_views import _build_pagination_window

    group = request.GET.get("show", "")
    group = group if group in {key for key, _name, _kinds in history.GROUPS} else ""
    today, rows = timezone.localdate(), history.lines(request.user)
    asked = history.month_of(request.GET.get("month", ""), today)
    start = asked or today.replace(day=1)
    month = history.month(request.user, start, rows)
    shown = history.only(rows if asked is None else month.rows, group)
    page = Paginator(shown, 40).get_page(request.GET.get("page"))
    oldest = min((e.day for e in rows), default=today).replace(day=1)
    after = (start + timedelta(days=32)).replace(day=1)
    before = (start - timedelta(days=1)).replace(day=1)
    picked = f"month={start:%Y-%m}" if asked else ""
    return render(request, "accounts/history.html", {
        "page_obj": page, "pagination_window": _build_pagination_window(page), "base_query_string": "&".join(q for q in (f"show={group}" if group else "", picked) if q),
        "groups": history.GROUPS, "group": group, "today": today, "yesterday": today - timedelta(days=1),
        "kept": dict(SecuritySettings._meta.get_field("history_days").choices).get(history.keep_days(), ""),
        "wrong_lately": history.wrong_lately(request.user),
        "m": month, "asked": asked, "picked": picked, "before": before if before >= oldest else None, "after": after if after <= today else None,
        "mail_on": safety_mail.offered() and request.user.profile.safety_email and bool(request.user.email),
    })


def _is_it_you(view):
    """Changing how the account is protected: a code first (or the password, before two-step sign-in is on), unless they
    gave it just now — so someone who finds the phone unlocked can't put their own app or email on the account."""
    @never_cache
    @login_required
    @wraps(view)
    def inner(request, *args, **kwargs):
        if not twofactor.fresh(request):
            return redirect(reverse("two_factor_confirm") + "?" + urlencode({"next": request.get_full_path()}))
        return view(request, *args, **kwargs)
    return inner


@never_cache
@login_required
def two_factor_confirm_view(request):
    user = request.user
    nxt = _safe_next(request) or reverse("account_settings")
    tf = twofactor.enabled_for(user)
    if twofactor.paused(user):
        messages.error(request, _pause_text())
        return redirect(reverse("account_settings") + "#two-factor")
    form = CodeForm(request.POST or None, auto=True) if tf else PasswordForm(user, request.POST or None)
    if request.method == "POST":
        if form.is_valid() and (tf is None or twofactor.check_code(tf, form.cleaned_data["code"], request=request)):
            twofactor.make_fresh(request)
            twofactor.right_code(user)
            return redirect(nxt)
        twofactor.wrong_code(user, request)
        if tf and "code" not in form.errors:
            form.add_error("code", _("That code isn't right."))
    has_pass = passkeys.possible(request) and user.passkeys.filter(site=passkeys.site(request)).exists()
    return render(request, "accounts/two_factor_confirm.html", {"form": form, "next": nxt, "tf": tf, "has_pass": has_pass, **(_by_email(request, user, tf) if tf else {})})


def _pause_text():
    return _("Too many wrong tries. Wait %(minutes)s minutes, then try again.") % {"minutes": twofactor.conf_minutes()}


@_is_it_you
def two_factor_setup_view(request):
    """The authenticator app: scan, type a code, on. Someone with codes by email moves to the app here."""
    user = request.user
    tf = twofactor.enabled_for(user)
    if tf is not None and tf.method == TwoFactorMethod.APP:
        return redirect(reverse("account_settings") + "#two-factor")
    secret = request.session.get(SETUP_SECRET)
    if not secret or request.GET.get("new"):
        secret = request.session[SETUP_SECRET] = totp.new_secret()
    form = CodeForm(request.POST or None, auto=True)
    if request.method != "POST":       # the page starts at step 1, not down at the box
        form.fields["code"].widget.attrs.pop("autofocus", None)
    if request.method == "POST" and form.is_valid():
        step = totp.verify(secret, form.cleaned_data["code"])
        if step is None:
            form.add_error("code", _wrong_setup_code(secret, form.cleaned_data["code"]))
        else:
            moved = tf is not None
            tf, _created = TwoFactor.objects.get_or_create(user=user)
            tf.method, tf.secret, tf.last_step = TwoFactorMethod.APP, twofactor.keep_secret(secret), step
            codes = None if moved else twofactor.new_recovery_codes(tf)
            if not moved:
                tf.enabled, tf.enabled_at, tf.email_backup = True, timezone.now(), False
            tf.generation += 1
            tf.save()
            request.session.pop(SETUP_SECRET, None)
            history.add(request, user, EventKind.TWO_STEP_APP if moved else EventKind.TWO_STEP_ON, **({} if moved else {"by": "app"}))
            twofactor.notify(request, user, _("Two-step sign-in is on for your FinTrack account"),
                             _("Two-step sign-in was turned on for your FinTrack account on %(when)s. From now on, signing in also needs a code from your authenticator app.") % {"when": twofactor.when_text()}, kind="two_step")
            if moved:
                messages.success(request, _("Done. From now on the code comes from your app. Your recovery codes still work."))
                return redirect(reverse("account_settings") + "#two-factor")
            messages.success(request, _("Two-step sign-in is on."))
            return _show_codes(request, codes, True)
    rules = twofactor.policy()
    uri = totp.provisioning_uri(secret, user.email or user.get_username())
    agent = request.META.get("HTTP_USER_AGENT", "")
    return render(request, "accounts/two_factor_setup.html", {
        "form": form, "secret": secret, "secret_groups": [secret[i:i + 4] for i in range(0, len(secret), 4)],
        "uri": uri, "qr": totp.qr_svg(uri), "moving": tf is not None,
        "phone": "android" if "Android" in agent else "iphone" if "iPhone" in agent else "",
        "required": tf is None and rules.requires_two_factor(user), "email_offered": tf is None and twofactor.email_offered(user, rules),
    })


def _wrong_setup_code(secret, code):
    """A right code from another time means the phone's clock is off: say so, and by how much."""
    off = totp.drift_minutes(secret, code)
    if off is None:
        return _("That code isn't right. Scan the QR code again, and type the newest code from the app.")
    text = (ngettext("Your phone's clock looks about %(n)s minute fast.", "Your phone's clock looks about %(n)s minutes fast.", off) if off > 0
            else ngettext("Your phone's clock looks about %(n)s minute slow.", "Your phone's clock looks about %(n)s minutes slow.", -off))
    return text % {"n": abs(off)} + " " + _("Turn on automatic date and time in the phone's settings, then type the newest code.")


def _show_codes(request, codes, first_time):
    response = render(request, "accounts/two_factor_codes.html", {"codes": codes, "first_time": first_time})
    response["Cache-Control"] = "no-store"
    return response


@_is_it_you
def two_factor_email_view(request):
    """Codes by email: as the second step, or (with the app on) as its backup. A code goes out and is typed back first,
    so it's sure to arrive on the day it's needed."""
    user = request.user
    tf = twofactor.enabled_for(user)
    done = redirect(reverse("account_settings") + "#two-factor")
    if tf is not None and (tf.method == TwoFactorMethod.EMAIL or tf.email_backup):
        return done
    if not twofactor.email_offered(user):
        messages.error(request, _("Codes by email aren't available here."))
        return done
    if request.method == "POST" and request.POST.get("action") == "send":
        problem = twofactor.send_code(request, user) if user.email else _("Add your email first.")
        if problem:
            messages.error(request, problem)
        return redirect("two_factor_email")
    sent, wait = twofactor.last_mailed(request, user)
    form = CodeForm(request.POST or None, auto=True)
    if request.method == "POST" and form.is_valid():
        if twofactor.paused(user):
            form.add_error("code", _pause_text())
        elif twofactor.check_mailed(request, user, form.cleaned_data["code"]):
            twofactor.right_code(user)
            if tf is not None:
                tf.email_backup = True
                tf.save(update_fields=["email_backup"])
                history.add(request, user, EventKind.MAIL_CODES_ON)
                twofactor.notify(request, user, _("Codes by email are on for your FinTrack account"),
                                 _("On %(when)s codes by email were turned on for your FinTrack account, as a backup for your authenticator app.") % {"when": twofactor.when_text()}, kind="two_step")
                messages.success(request, _("Saved. When your phone isn't there, we can email you a code."))
                return done
            tf, _created = TwoFactor.objects.get_or_create(user=user)
            tf.method, tf.secret, tf.email_backup = TwoFactorMethod.EMAIL, "", False
            tf.enabled, tf.enabled_at = True, timezone.now()
            codes = twofactor.new_recovery_codes(tf)
            tf.generation += 1
            tf.save()
            history.add(request, user, EventKind.TWO_STEP_ON, by="email")
            twofactor.notify(request, user, _("Two-step sign-in is on for your FinTrack account"),
                             _("Two-step sign-in was turned on for your FinTrack account on %(when)s. From now on, signing in also needs a code we email you.") % {"when": twofactor.when_text()}, kind="two_step")
            messages.success(request, _("Two-step sign-in is on."))
            return _show_codes(request, codes, True)
        else:
            twofactor.wrong_code(user, request)
            form.add_error("code", _("That code isn't right, or it's too old. Use the newest email."))
    return render(request, "accounts/two_factor_email.html", {
        "form": form, "sent": sent or bool(form.errors), "wait": wait, "backup": tf is not None, "to": user.email, "minutes": twofactor.policy().email_code_minutes,
        "required": tf is None and twofactor.policy().requires_two_factor(user),
    })


@_is_it_you
def two_factor_new_email_view(request):
    """Two-step sign-in is on and the email is changing: a code goes to the new address and is typed back, so a slip in
    the address can't lock them out later."""
    user, new = request.user, request.session.get(twofactor.NEW_EMAIL)
    if not new:
        return redirect(reverse("account_settings") + "#email")

    def done():
        if email_taken(new, exclude=user):
            messages.error(request, _("Another account already uses this email."))
        else:
            _change_email(request, user, new)
            messages.success(request, _("Email saved. If you forget your password, a reset link will go to %(email)s.") % {"email": new})
        request.session.pop(twofactor.NEW_EMAIL, None)
        return redirect(reverse("account_settings") + "#email")

    if not twofactor.mail_works():
        return done()
    if request.method == "POST" and request.POST.get("action") == "send":
        problem = twofactor.send_code(request, user, to=new)
        if problem:
            messages.error(request, problem)
        return redirect("two_factor_new_email")
    sent, wait = twofactor.last_mailed(request, user, to=new)
    form = CodeForm(request.POST or None, auto=True)
    if request.method == "POST" and form.is_valid():
        if twofactor.paused(user):
            form.add_error("code", _pause_text())
        elif twofactor.check_mailed(request, user, form.cleaned_data["code"], to=new):
            twofactor.right_code(user)
            return done()
        else:
            twofactor.wrong_code(user, request)
            form.add_error("code", _("That code isn't right, or it's too old. Use the newest email."))
    return render(request, "accounts/two_factor_email.html", {"form": form, "sent": sent or bool(form.errors), "wait": wait, "to": new, "new_email": True,
                                                              "minutes": twofactor.policy().email_code_minutes})


@login_required
@require_POST
def two_factor_email_off_view(request):
    """The app's backup by email, off. Only makes the account harder to open, so nothing is asked."""
    tf = twofactor.enabled_for(request.user)
    if tf is not None and tf.email_backup:
        tf.email_backup = False
        tf.save(update_fields=["email_backup"])
        history.add(request, request.user, EventKind.MAIL_CODES_OFF)
        messages.success(request, _("Codes by email are off. Keep your recovery codes safe."))
    return redirect(reverse("account_settings") + "#two-factor")


@login_required
@require_POST
def two_factor_send_view(request):
    """"Email me a code" on a page of someone signed in already (new recovery codes, turning it off)."""
    tf = twofactor.enabled_for(request.user)
    if tf is not None and twofactor.email_usable(request.user, tf):
        problem = twofactor.send_code(request, request.user)
        if problem:
            messages.error(request, problem)
        else:
            messages.success(request, _("We sent a code to %(email)s.") % {"email": twofactor.masked_email(request.user.email)})
    return redirect(_safe_next(request) or reverse("account_settings") + "#two-factor")


def _by_email(request, user, tf):
    """What the "Email me a code" part of a page needs."""
    can = twofactor.email_usable(user, tf)
    sent, wait = twofactor.last_mailed(request, user) if can else (False, 0)
    return {"by_email": can, "sent": sent, "wait": wait, "to": twofactor.masked_email(user.email), "by_app": tf.method == TwoFactorMethod.APP}


@never_cache
@login_required
def two_factor_recovery_view(request):
    """New recovery codes (the old ones stop working). Needs a current code."""
    user = request.user
    tf = twofactor.enabled_for(user)
    if tf is None:
        return redirect("account_settings")
    form = CodeForm(request.POST or None, auto=True)
    if request.method == "POST" and form.is_valid():
        if twofactor.paused(user):
            form.add_error("code", _pause_text())
        elif twofactor.check_code(tf, form.cleaned_data["code"], allow_recovery=False, request=request):
            twofactor.right_code(user)
            codes = twofactor.new_recovery_codes(tf)
            tf.save(update_fields=["recovery_codes"])
            history.add(request, user, EventKind.NEW_CODES)
            twofactor.notify(request, user, _("New recovery codes for your FinTrack account"),
                             _("New recovery codes were made for your FinTrack account on %(when)s. The old ones don't work any more.") % {"when": twofactor.when_text()}, kind="two_step")
            return _show_codes(request, codes, False)
        else:
            twofactor.wrong_code(user, request)
            form.add_error("code", _("That code isn't right, so no new recovery codes were made."))
    return render(request, "accounts/two_factor_recovery.html", {"form": form, "left": tf.recovery_left, **_by_email(request, user, tf)})


@login_required
@require_POST
def two_factor_forget_devices_view(request):
    if twofactor.enabled_for(request.user):
        twofactor.forget_devices(request.user)
        history.add(request, request.user, EventKind.TRUST_FORGOT)
        messages.success(request, _("Done. Every device will ask for a code at the next sign-in."))
    return redirect(reverse("account_settings") + "#two-factor")


@never_cache
@login_required
def two_factor_disable_view(request):
    user = request.user
    tf = twofactor.enabled_for(user)
    if tf is None:
        return redirect("account_settings")
    if twofactor.policy().requires_two_factor(user) and twofactor.secret_of(tf) is not None:
        messages.error(request, _("Two-step sign-in is required for your account, so it can't be turned off."))
        return redirect(reverse("account_settings") + "#two-factor")
    form = PasswordAndCodeForm(user, request.POST or None, by_email=tf.method == TwoFactorMethod.EMAIL)
    if request.method == "POST":
        if twofactor.paused(user):
            form.add_error(None, _pause_text())
        elif not form.is_valid():
            if "password" in form.errors:
                twofactor.wrong_code(user, request, password=True)
        elif twofactor.check_code(tf, form.cleaned_data["code"], request=request):
            twofactor.right_code(user)
            TwoFactor.objects.filter(user=user).delete()
            history.add(request, user, EventKind.TWO_STEP_OFF)
            twofactor.notify(request, user, _("Two-step sign-in is off for your FinTrack account"),
                             _("Two-step sign-in was turned off for your FinTrack account on %(when)s. Signing in now needs only the password.") % {"when": twofactor.when_text()}, kind="two_step")
            messages.success(request, _("Two-step sign-in is off."))
            return redirect(reverse("account_settings") + "#two-factor")
        else:
            twofactor.wrong_code(user, request)
            form.add_error("code", _("That code isn't right."))
    return render(request, "accounts/two_factor_disable.html", {"form": form, **_by_email(request, user, tf)})


@login_required
@require_POST
def two_factor_later_view(request):
    """Home's suggestion: "Not now" — quiet for a month."""
    profile, _created = UserProfile.objects.get_or_create(user=request.user)
    profile.two_step_later = timezone.localdate() + timedelta(days=twofactor.LATER_DAYS)
    profile.save(update_fields=["two_step_later"])
    return redirect("home")


# ── Admin: people who use this app ────────────────────────────────────────
def _admin_only(view):
    return login_required(user_passes_test(lambda u: u.is_superuser, login_url="login")(view))


def _page_window(page, around=2):
    """Page numbers to show: first, last and a few around the current one (None = a gap)."""
    total, current = page.paginator.num_pages, page.number
    pages = sorted({1, total} | {n for n in range(current - around, current + around + 1) if 1 <= n <= total})
    out, prev = [], None
    for n in pages:
        if prev is not None and n - prev > 1:
            out.append(None)
        out.append(n)
        prev = n
    return out


@_admin_only
def user_list_view(request):
    q = request.GET.get("q", "").strip()
    users = User.objects.order_by("-is_superuser", "username").select_related("two_factor").prefetch_related("dashboard_access__dashboard")
    if q:
        users = users.filter(Q(username__icontains=q) | Q(email__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
    page = Paginator(users, 25).get_page(request.GET.get("page"))
    base = request.GET.copy()
    base.pop("page", None)
    return render(request, "accounts/users/list.html", {
        "page_obj": page, "q": q, "base_query_string": base.urlencode(),
        "pagination_window": _page_window(page),
        "admin_count": User.objects.filter(is_superuser=True, is_active=True).count(),
    })


@_admin_only
def user_create_view(request):
    form = UserCreateForm(request.POST or None, editor=request.user)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        form.save_access(user, request.user)
        if form.cleaned_data["password_mode"] == UserCreateForm.PASSWORD_EMAIL:
            if send_set_password_email(request, user, welcome=True):
                messages.success(request, _("%(name)s added. A link to choose a password was emailed to %(email)s.") % {"name": user.username, "email": user.email})
            else:
                messages.warning(request, _("%(name)s added, but the email couldn't be sent. Set a password for them below.") % {"name": user.username})
        else:
            messages.success(request, _("%(name)s added. They can sign in now.") % {"name": user.username})
        return redirect("user_edit", pk=user.pk)
    return render(request, "accounts/users/form.html", {"form": form, "creating": True})


@_admin_only
def user_edit_view(request, pk):
    person = get_object_or_404(User, pk=pk)
    form = UserAdminForm(instance=person, editor=request.user, prefix="u")
    password_form = SetPasswordForm(person, prefix="pw")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "details":
            form = UserAdminForm(request.POST, instance=person, editor=request.user, prefix="u")
            if form.is_valid():
                if person.is_superuser and not form.cleaned_data.get("is_admin", True) and User.objects.filter(is_superuser=True, is_active=True).count() <= 1:
                    form.add_error("is_admin", _("This is the last admin. Make someone else an admin first."))
                else:
                    form.save()
                    form.save_access(person, request.user)
                    messages.success(request, _("Saved %(name)s.") % {"name": person.username})
                    return redirect("user_edit", pk=person.pk)
        elif action == "password":
            password_form = SetPasswordForm(person, request.POST, prefix="pw")
            if password_form.is_valid():
                password_form.save()
                twofactor.password_changed(person)
                history.add(request, person, EventKind.PASSWORD)
                notify_password_changed(request, person)
                messages.success(request, _("New password set for %(name)s. Tell them in person or by phone.") % {"name": person.username})
                return redirect("user_edit", pk=person.pk)
        elif action == "send_link":
            if not person.email:
                messages.error(request, _("%(name)s has no email. Add one first.") % {"name": person.username})
            elif send_set_password_email(request, person):
                messages.success(request, _("A link to choose a new password was emailed to %(email)s.") % {"email": person.email})
            else:
                messages.error(request, _("The email couldn't be sent. Try again, or set a password here."))
            return redirect("user_edit", pk=person.pk)
        elif action == "reset_2fa":
            TwoFactor.objects.filter(user=person).delete()
            history.add(request, person, EventKind.TWO_STEP_OFF)
            twofactor.notify(request, person, _("Two-step sign-in is off for your FinTrack account"),
                             _("An admin turned off two-step sign-in for your FinTrack account on %(when)s (for example after a lost phone). Turn it on again from Account & security.") % {"when": twofactor.when_text()}, kind="two_step")
            messages.success(request, _("Two-step sign-in reset for %(name)s. They sign in with only the password now.") % {"name": person.username})
            return redirect("user_edit", pk=person.pk)
    return render(request, "accounts/users/form.html", {
        "form": form, "password_form": password_form, "person": person, "creating": False,
        "tf": twofactor.enabled_for(person), "is_self": person.pk == request.user.pk,
    })


# ── Admin: email server and background jobs ──────────────────────────────
@_admin_only
def server_settings_view(request):
    """The SMTP server (else the .env's) and who sends the timed emails — the pages or Celery (core/jobs.py)."""
    from apps.core import drive
    from apps.notifications.models import PushDevice
    from apps.core import jobs, mailer, site_name

    s, site_check = ServerSettings.load(), None
    mail_form = MailSettingsForm(instance=s, prefix="mail")
    jobs_form = JobsSettingsForm(instance=s, prefix="jobs")
    backup_form = BackupSettingsForm(instance=s, prefix="backup")
    often_form = OftenBackupForm(instance=s, prefix="often")
    health_form = HealthSettingsForm(instance=s, prefix="health")
    ai_form = AiSettingsForm(instance=s, prefix="ai")
    notify_form = NotifySettingsForm(instance=s, prefix="notify")
    card_use_form = CardUseSettingsForm(instance=s, prefix="carduse")
    status_form = StatusApiForm(instance=s, prefix="status")
    door_form = DoorForm(instance=s, prefix="door")
    trial_form = TrialForm(instance=s, prefix="trial")
    limits_form = LimitsForm(instance=s, prefix="limits", request=request)
    lock_form = BackupLockForm(prefix="lock")
    drive_form = DriveForm(instance=s, prefix="drive")
    sms_form, wa_form, text_form = _text_forms(s)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "limits":
            from apps.core import ratelimit

            limits_form = LimitsForm(request.POST, instance=s, prefix="limits", request=request)
            if limits_form.is_valid():
                obj = limits_form.save(commit=False)
                obj.updated_by = request.user
                kept, today = ratelimit.block_list(obj.limit_block_ips), timezone.localdate().isoformat()
                obj.limit_block_until = {k: v for k, v in (obj.limit_block_until or {}).items() if k in kept and v >= today}
                obj.save(update_fields=[*LIMIT_FIELDS, "limit_block_until", "updated_at", "updated_by"])
                ratelimit.forget()
                messages.success(request, _("Saved. The new limits work from the next page."))
                return redirect(reverse("server_settings") + "#limits")
        elif action == "let_in":
            from apps.core import ratelimit

            ip = request.POST.get("ip", "")[:64]
            ratelimit.let_in(ip)
            messages.success(request, _("%(ip)s can open pages again.") % {"ip": ip})
            return redirect(reverse("server_settings") + "#limits")
        elif action in ("block_ip", "unblock_ip", "forgive_ip"):
            from apps.core import ratelimit

            ip = request.POST.get("ip", "").strip()[:64]
            if action == "block_ip":
                if ip == ratelimit.client_ip(request):
                    messages.error(request, _("That's the address you're using now, so it can't be blocked."))
                elif ratelimit.block(ip, request.user, days=ratelimit.BLOCK_DAYS if request.POST.get("days") else 0):
                    messages.success(request, (_("%(ip)s is blocked for 30 days. It can't open any page here until then, unless you take it off the list.")
                                               if request.POST.get("days") else
                                               _("%(ip)s is blocked for good. It can't open any page here until you take it off the list.")) % {"ip": ip})
                else:
                    messages.info(request, _("%(ip)s was blocked already.") % {"ip": ip})
            elif action == "unblock_ip":
                if ratelimit.unblock(ip, request.user):
                    messages.success(request, _("%(ip)s is off the list and can open pages again.") % {"ip": ip})
            else:
                ratelimit.forgive(ip)
                messages.success(request, _("Fine — %(ip)s won't be offered again unless it keeps coming back.") % {"ip": ip})
            return redirect(reverse("server_settings") + "#limits")
        elif action == "backup_lock":
            from apps.core import mailer

            lock_form = BackupLockForm(request.POST, prefix="lock")
            if lock_form.is_valid():
                had = bool(s.backup_lock)
                s.backup_lock = mailer.lock(lock_form.cleaned_data["password"])
                s.updated_by = request.user
                s.save(update_fields=["backup_lock", "updated_at", "updated_by"])
                messages.success(request, _("Saved. Emailed backups are locked with the new password from now on.") if had
                                 else _("Saved. Emailed backups are locked with this password from now on. Keep it somewhere safe."))
                return redirect(reverse("server_settings") + "#lock")
        elif action == "backup_lock_clear":
            s.backup_lock = ""
            s.updated_by = request.user
            s.save(update_fields=["backup_lock", "updated_at", "updated_by"])
            messages.success(request, _("The backup password is removed. Emailed backups go as a plain .zip again."))
            return redirect(reverse("server_settings") + "#lock")
        elif action == "ai":
            was = s.ai_provider
            ai_form = AiSettingsForm(request.POST, instance=s, prefix="ai")
            if ai_form.is_valid():
                obj = ai_form.save(commit=False)
                obj.updated_by = request.user
                if obj.ai_provider != was:
                    obj.ai_models = []                          # that list was another service's
                obj.save(update_fields=[*AI_FIELDS, "ai_models", "updated_at", "updated_by"])
                if request.POST.get("then") == "test" or (obj.ai_on and (ai_form.cleaned_data.get("new_key") or obj.ai_provider != was)):
                    return _test_ai(request, obj, saved=True)
                messages.success(request, _("Saved. “Ask the AI helper” is on the pay plan.") if obj.ai_on
                                 else _("Saved. The AI helper is off."))
                return redirect(reverse("server_settings") + "#ai")
        elif action == "ai_test":
            return _test_ai(request, s)
        elif action == "notify":
            notify_form = NotifySettingsForm(request.POST, instance=s, prefix="notify")
            if notify_form.is_valid():
                obj = notify_form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                messages.success(request, _("Saved: notifications are on.") if obj.notify_on else _("Saved: notifications are off for everyone."))
                return redirect(reverse("server_settings") + "#notify")
        elif action == "carduse":
            card_use_form = CardUseSettingsForm(request.POST, instance=s, prefix="carduse")
            if card_use_form.is_valid():
                obj = card_use_form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                messages.success(request, ngettext(
                    "Saved: cards are healthy up to %(t)s%% of their limit, with a reminder %(n)s day before the bill day.",
                    "Saved: cards are healthy up to %(t)s%% of their limit, with a reminder %(n)s days before the bill day.",
                    obj.card_use_days) % {"t": obj.card_use_target, "n": obj.card_use_days}
                    + " " + (_("Annual fee reminders: %(days)s days before the fee bill.") % {"days": obj.card_waive_days}
                             if obj.card_waive_days else _("No annual fee reminders, only the good news."))
                    + " " + (_("Merchants: %(days)s days before.") % {"days": obj.merchant_mail_days} if obj.merchant_mail_days
                             else _("Merchants: no reminders before the day.")))
                return redirect(reverse("server_settings") + "#carduse")
        elif action == "door":
            from apps.core import door

            door_form = DoorForm(request.POST, instance=s, prefix="door")
            if door_form.is_valid():
                obj = door_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*DOOR_FIELDS, "updated_at", "updated_by"])
                if door.ask(obj):
                    messages.success(request, _("Saved. The server follows it within a few seconds."))
                else:
                    messages.warning(request, _("Saved, but the door isn't set up on this server yet. See how under “The server's door”."))
                return redirect(reverse("server_settings") + "#door")
        elif action == "status":
            status_form = StatusApiForm(request.POST, instance=s, prefix="status")
            if status_form.is_valid():
                obj = status_form.save(commit=False)
                obj.updated_by = request.user
                obj.save()
                if obj.status_api_on and not obj.status_token_hash:
                    return _new_status_token(request, obj)
                messages.success(request, _("Saved: the server status API is on.") if obj.status_api_on else _("Saved: the server status API is off."))
                return redirect(reverse("server_settings") + "#status")
        elif action == "status_token":
            return _new_status_token(request, s)
        elif action == "status_token_forget":
            from apps.core.server_status import forget_token

            forget_token(s, request.user)
            messages.success(request, _("The token is removed: nothing can use it any more. Make a new one when you need it."))
            return redirect(reverse("server_settings") + "#status")
        elif action == "site_check":
            name = site_name.tidy(request.POST.get("name"))
            if not name:
                site_check = {"name": request.POST.get("name", "")[:100], "bad": True}
            else:
                ok, found = site_name.leads_here(name, site_name.state(request)["ip"])
                site_check = {"name": name, "ok": ok, "found": ", ".join(found[:3])}
        if action == "mail":
            mail_form = MailSettingsForm(request.POST, instance=s, prefix="mail")
            if mail_form.is_valid():
                obj = mail_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*MAIL_FIELDS, "updated_at", "updated_by"])     # never the worker's tick
                if request.POST.get("then") == "test":
                    return _send_test_email(request)
                messages.success(request, _("Email server saved. Send yourself a test email to be sure it works.") if obj.smtp_host
                                 else _("Saved: emails use the server's .env settings."))
                return redirect(reverse("server_settings") + "#mail")
        elif action == "mail_clear":
            for name in MAIL_FIELDS:
                setattr(s, name, ServerSettings._meta.get_field(name).get_default())
            s.updated_by = request.user
            s.save(update_fields=[*MAIL_FIELDS, "updated_at", "updated_by"])
            messages.success(request, _("Removed: emails use the server's .env settings again."))
            return redirect(reverse("server_settings") + "#mail")
        elif action == "jobs":
            jobs_form = JobsSettingsForm(request.POST, instance=s, prefix="jobs")
            if jobs_form.is_valid():
                obj = jobs_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*JOB_FIELDS, "updated_at", "updated_by"])
                if not obj.use_celery:
                    messages.success(request, _("Saved. Emails go out when pages open, as before."))
                elif jobs.alive(obj):
                    messages.success(request, _("Saved. The background worker sends the timed emails from now on."))
                else:
                    messages.warning(request, _("Saved, but the worker isn't running yet. Until it is, emails go out when pages open."))
                return redirect(reverse("server_settings") + "#jobs")
        elif action == "backup":
            backup_form = BackupSettingsForm(request.POST, instance=s, prefix="backup")
            if backup_form.is_valid():
                obj = backup_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*BACKUP_FIELDS, "updated_at", "updated_by"])
                if obj.backup_day is None:
                    messages.success(request, _("Saved. Backups won't be emailed."))
                else:
                    messages.success(request, _("Saved. A backup will be emailed every %(day)s at %(time)s.") % {
                        "day": obj.get_backup_day_display(), "time": obj.get_backup_hour_display()})
                return redirect(reverse("server_settings") + "#backup")
        elif action == "trial":
            trial_form = TrialForm(request.POST, instance=s, prefix="trial")
            if trial_form.is_valid():
                obj = trial_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*TRIAL_FIELDS, "updated_at", "updated_by"])
                messages.success(request, _("Saved. Backups aren't tried by themselves.") if obj.trial_day is None else
                                 _("Saved. The newest backup is tried every %(day)s from %(time)s.") % {"day": obj.get_trial_day_display(), "time": obj.get_trial_hour_display()})
                return redirect(reverse("server_settings") + "#trial")
        elif action == "backup_now":
            return _email_backup_now(request)
        elif action == "often":
            often_form = OftenBackupForm(request.POST, instance=s, prefix="often")
            if often_form.is_valid():
                obj = often_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*OFTEN_FIELDS, "updated_at", "updated_by"])
                if not obj.often_on:
                    messages.success(request, _("Saved. The regular backup email is off."))
                else:
                    every = ngettext("every hour", "every %(n)s hours", obj.backup_often_hours) % {"n": obj.backup_often_hours}
                    first = (_("The first one goes within a few minutes.") if jobs.background()
                             else _("The background worker isn't running, so see “How it gets sent” below."))
                    messages.success(request, _("Saved. A backup goes to %(to)s %(every)s.") % {"to": obj.backup_often_to, "every": every} + " " + first)
                return redirect(reverse("server_settings") + "#often")
        elif action in ("sms", "whatsapp", "texts", "text_test", "text_balance", "sms_clear", "whatsapp_clear"):
            done, sms_form, wa_form, text_form = _text_action(request, s, action)
            if done:
                return done
        elif action in ("drive_start", "drive_cancel", "drive_save", "drive_now", "drive_off"):
            done, drive_form = _drive_action(request, s, action)
            if done:
                return done
        elif action == "often_now":
            return _email_backup_now(request, often=True)
        elif action == "health":
            health_form = HealthSettingsForm(request.POST, instance=s, prefix="health")
            if health_form.is_valid():
                obj = health_form.save(commit=False)
                obj.updated_by = request.user
                obj.save(update_fields=[*HEALTH_FIELDS, "updated_at", "updated_by"])
                if obj.ping_url and request.POST.get("then") == "test":
                    return _test_ping(request, obj.ping_url)
                messages.success(request, _("Saved. Send a test visit to see the service answer.") if obj.ping_url
                                 else _("Saved: no health check."))
                return redirect(reverse("server_settings") + "#health")
        elif action == "ping_test":
            if s.ping_url:
                return _test_ping(request, s.ping_url)
            return redirect(reverse("server_settings") + "#health")
        elif action == "test":
            return _send_test_email(request)
        elif action == "check_now":
            if jobs.background() and jobs.check_now():
                messages.success(request, _("Asked the worker to look now. Refresh in a few seconds to see what it did."))
            else:
                messages.error(request, _("The worker isn't running, so it can't be asked. The pages are sending meanwhile."))
            return redirect(reverse("server_settings") + "#jobs")
    from apps.core import backup as bk
    from apps.core import backup_mail, backup_trial

    smtp = mailer.smtp_config(s)
    found = bk.server_backups()
    copies = [b for b in found if b["name"].startswith(backup_mail.PREFIX + "-")]
    often_copies = [b for b in found if b["name"].startswith(backup_mail.OFTEN_PREFIX + "-")][:s.backup_often_keep or 8]
    return render(request, "accounts/server.html", {
        "mail_form": mail_form, "jobs_form": jobs_form, "backup_form": backup_form, "health_form": health_form,
        "often_form": often_form, "often_to": backup_mail.often_recipients(s), "often_copies": often_copies,
        "often_overdue": backup_mail.overdue_often(s), **_often_next(s),
        "often_disk": often_copies[0]["size"] * (s.backup_often_keep or 8) if often_copies else None,
        "today": timezone.localtime(), "push_devices": PushDevice.objects.count(),
        "often_unchanged": bool(s.backup_often_checked_at and s.backup_often_sent_at and s.backup_often_checked_at > s.backup_often_sent_at),
        "s": s, "smtp": smtp,
        "unreadable": bool(s.smtp_host) and mailer.unlock(s.smtp_password) is None,
        "env_user": settings.EMAIL_HOST_USER if settings.EMAIL_HOST_USER and settings.EMAIL_HOST_PASSWORD else "",
        "status": jobs.status(s), "stale_minutes": s.stale_minutes,
        "quiet_now": s.use_celery and s.is_quiet(),
        "last_run": jobs.last_run() if s.use_celery else None, "recent": mailer.recent()[:12],
        "job_names": {"records": _("records entered"), "dollar reminders": _("dollar reminders"),
                      "merchant promises": _("merchants past their give-back time"),
                      "card warnings": _("card emails"), "security summaries": _("security summaries"), "money reminders": _("money reminders"),
                      "farm summaries": _("farm summaries"), "work emails": _("work emails"),
                      "weekly backup": _("backup emailed"), "backup trial": _("backup tried"), "regular backup": _("regular backup emailed"),
                      "notifications": _("notifications"),
                      "trusted people": _("trusted person reminders"), "month emails": _("month emails"),
                      "upkeep": _("old things tidied"), "morning summary": _("morning summaries"), "pay plans": _("pay plans made ready")},
        "backup_to": backup_mail.recipients(s), "backup_copies": copies[:s.backup_keep or 4],
        "backup_limit": backup_mail.size_text(backup_mail.max_bytes(s)),
        "backup_overdue": backup_mail.overdue(s), "last_ping": jobs.last_ping() if s.ping_url else None,
        "fail_ping": bool(jobs.fail_url(s.ping_url)),
        "hour_fields": [jobs_form[n] for n in ("card_alert_hour", "remind_hour", "summary_hour")],
        "ai_form": ai_form, "ai": _ai_status(s),
        "notify_form": notify_form, "card_use_form": card_use_form, "no_holidays": _no_holidays(s), "status_form": status_form, "server": _server_now(), "site_cert": _site_cert(),
        "site_name": site_name.state(request), "site_check": site_check,
        "door_form": door_form, "trial_form": trial_form, "trial": backup_trial.view(s, request.user), "limits_form": limits_form, "limit_events": _limit_events(), "shut_out": _shut_out(),
        **_blocks(s),
        "sms_form": sms_form, "wa_form": wa_form, "text_form": text_form, "texts": _text_state(),
        "drive_form": drive_form, "drive_keep_form": DriveKeepForm(instance=ServerSettings.current(), prefix="drivekeep"),
        "drive_connected": drive.connected(s), "drive_pending": drive.pending(),
        "lock_form": lock_form, "locked": bool(s.backup_lock), "lock_unreadable": _lock_unreadable(s),
        "new_token": request.session.pop("status_token_once", None),
        "api_base": request.build_absolute_uri("/api/"),
    })


def _limit_events():
    from apps.core import ratelimit

    try:
        return ratelimit.events()[:10]
    except Exception:  # noqa: BLE001 — the page still opens
        return []


def _blocks(s):
    """Blocked for good, offered for blocking, and pages refused today (the #limits card)."""
    from apps.core import ratelimit

    try:
        return {"block_offers": ratelimit.repeat_offenders(), "blocked_lines": ratelimit.block_rows(s),
                "turned_away": ratelimit.turned_away_today()}
    except Exception:  # noqa: BLE001
        return {"block_offers": [], "blocked_lines": [], "turned_away": 0}


def _shut_out():
    from apps.core import ratelimit

    try:
        return ratelimit.shut_out()
    except Exception:  # noqa: BLE001
        return []


def _lock_unreadable(s):
    from apps.core import backup_lock

    return backup_lock.unreadable(s)


def _new_status_token(request, s):
    """A new token for the status API, shown once on the next page (the session keeps it for that one view)."""
    from apps.core.server_status import new_token

    request.session["status_token_once"] = new_token(s, request.user)
    messages.success(request, _("A new token is made. Copy it now: it won't be shown again. Any older token no longer works."))
    return redirect(reverse("server_settings") + "#status")


def _site_cert():
    """The site's own HTTPS certificate (core/cert.py), or None."""
    from apps.core import cert

    try:
        return cert.current()
    except Exception:  # noqa: BLE001 — the page opens without it
        return None


def _server_now():
    """The server at a glance for the admin page: the same numbers the status API gives."""
    from apps.core.server_status import snapshot

    from datetime import timedelta

    try:
        data = snapshot()
    except Exception:  # noqa: BLE001 — the settings page still opens
        return None
    up = (data.get("server") or {}).get("uptime_seconds")
    data["booted"] = timezone.now() - timedelta(seconds=up) if up else None
    return data


def _ai_status(s):
    """The AI helper at a glance: on, the service, where the key comes from, this month's tokens against the limit."""
    from apps.core import ai

    used = ai.month_used()
    limit = s.ai_month_tokens or 0
    p = ai.provider(s)
    return {"on": s.ai_on, "ready": ai.ready(s), "source": ai.key_source(s), "used": used, "limit": limit,
            "pct": min(100, used * 100 // limit) if limit else None, "service": p.label, "keys_at": p.keys_at,
            "unreadable": bool(s.ai_key) and s.ai_key_for == s.ai_provider and ai.key_source(s) != "app",
            "models": ai.suggestions(s), "tested": bool(s.ai_models),
            "presets": {k: {"models": list(v.models), "keys_at": v.keys_at, "prefix": v.prefix} for k, v in ai.PROVIDERS.items()}}


def _test_ai(request, s, saved=False):
    """Does the key work? Free: it only asks the service which models the key can use — kept for the model boxes."""
    from apps.core import ai

    why, ids = ai.test(s)
    if ids:
        s.ai_models = ids
        s.save(update_fields=["ai_models"])
    if why:
        messages.error(request, (_("Saved, but: %(why)s") % {"why": why}) if saved else why)
    else:
        messages.success(request, _("The key works with %(service)s — %(model)s is ready.") % {
            "service": ai.provider(s).label, "model": s.ai_model})
    return redirect(reverse("server_settings") + "#ai")


def _often_next(s):
    """When the regular backup looks next, as it will really happen: at once if this period's look is still to
    come, and after the quiet hours if it would fall in them (unless the admin lets it through at night)."""
    if not s.often_on:
        return {"often_next": None}
    now = timezone.now()
    soon = s.often_due(now)
    nxt = now if soon else s.often_next(now)
    waits = s.is_quiet(nxt) and not s.backup_often_quiet
    if waits:
        nxt, soon = s.quiet_end(nxt), False
    return {"often_next": nxt, "often_soon": soon, "often_waits": waits}


def _email_backup_now(request, often=False):
    """"Email me a backup now" (weekly) / "Send one now" (regular): through the worker when it's running (a big file
    takes a while), else right here."""
    from apps.core import backup_mail, jobs

    back = reverse("server_settings") + ("#often" if often else "#backup")
    if often and not backup_mail.often_recipients():
        messages.error(request, _("Give an address under “Send to” and save first."))
        return redirect(back)
    if not often and not backup_mail.recipients():
        messages.error(request, _("No one to send it to. Add your email address (Account & security), or one under “Also send to”."))
        return redirect(back)
    if jobs.background():
        try:
            from apps.core.tasks import email_backup

            email_backup.apply_async(kwargs={"often": often}, retry=False)
        except Exception:  # noqa: BLE001 — the queue is down: do it here instead
            logger.exception("handing the backup email to the worker")
        else:
            messages.success(request, _("The worker is making the backup and will email it within a few minutes. It shows under Recent emails when it's gone."))
            return redirect(back)
    import smtplib

    try:
        r = backup_mail.send_often_now() if often else backup_mail.send()
    except smtplib.SMTPAuthenticationError:
        messages.error(request, _("The mail server didn't accept the username or password. For Gmail, use an App Password."))
    except Exception as exc:  # noqa: BLE001 — shown to the admin as is
        logger.exception("emailing a backup")
        messages.error(request, _("The backup was saved on the server, but the email couldn't go: %(error)s") % {
            "error": str(exc)[:200] or exc.__class__.__name__})
    else:
        what = (_("Backup emailed to %(to)s (%(size)s). Look for it in your inbox.") if r.attached
                else _("This backup is %(size)s — too big to attach, so %(to)s got a link to the copy on the server."))
        messages.success(request, what % {"to": ", ".join(r.to), "size": backup_mail.size_text(r.size)})
    return redirect(back)


def _no_holidays(s):
    """The year whose bank holidays aren't written down yet: this one, or in December the next. None: they're there."""
    from django.core.exceptions import ValidationError

    from apps.cards import bankdays

    today = timezone.localdate()
    year = today.year + (today.month == 12)
    try:
        return None if any(a.year == year for a, _b, _n in bankdays.read(s.bank_holidays)) else year
    except ValidationError:
        return year


def _text_forms(s):
    return SmsForm(instance=s, prefix="sms"), WhatsAppForm(instance=s, prefix="wa"), TextLimitForm(instance=s, prefix="texts")


def _text_state():
    """What the Messages card shows: what's on, how many went this month, and the last ones."""
    from django.utils.dateparse import parse_datetime

    from apps.core import texting

    s = ServerSettings.current()
    left = texting.left_this_month(s)
    return {"ways": texting.ways(s), "sms_lacks": texting.missing("sms", s), "wa_lacks": texting.missing("whatsapp", s),
            "used": s.text_count if s.text_month == f"{timezone.localdate():%Y-%m}" else 0, "left": left, "full": left == 0,
            "log": [{**x, "at": parse_datetime(x.get("at") or "")} for x in (s.text_log or [])[:8]], "templates": texting.TEMPLATE,
            "balance": s.text_balance if s.sms_gateway == "alpha" else "", "balance_at": s.text_balance_at, "alpha": s.sms_gateway == "alpha"}


def _text_action(request, s, action):
    """The Messages card's buttons (core/texting.py): (the answer or None, the three forms)."""
    from apps.core import texting

    back = redirect(reverse("server_settings") + "#texts")
    sms, wa, texts = _text_forms(s)
    if action in ("sms", "whatsapp", "texts"):
        cls, prefix, names = {"sms": (SmsForm, "sms", (*SMS_FIELDS, "sms_key")), "whatsapp": (WhatsAppForm, "wa", (*WA_FIELDS, "wa_token")),
                              "texts": (TextLimitForm, "texts", TEXT_FIELDS)}[action]
        form = cls(request.POST, instance=ServerSettings.current(), prefix=prefix)     # its own copy: the page still shows what's saved
        if not form.is_valid():
            return None, form if action == "sms" else sms, form if action == "whatsapp" else wa, form if action == "texts" else texts
        obj = form.save(commit=False)
        if action != "texts":
            form.lock_secret(obj)
        obj.updated_by = request.user
        obj.save(update_fields=[*names, "updated_at", "updated_by"])
        on = {"sms": obj.sms_on, "whatsapp": obj.wa_on}.get(action)
        messages.success(request, _("Saved.") if on is None else _("Saved, and it's on. Pick it on each merchant who should get it.") if on else
                         _("Saved, and it's off. Send yourself a test, then turn it on."))
    elif action in ("sms_clear", "whatsapp_clear"):
        names = ("sms_on", "sms_key") if action == "sms_clear" else ("wa_on", "wa_token")
        ServerSettings.objects.filter(pk=1).update(**{names[0]: False, names[1]: ""})
        messages.success(request, _("The key is deleted here, and it's off."))
    elif action == "text_balance":
        try:
            left = texting.balance()
            messages.success(request, _("Left at the SMS company: ৳%(b)s.") % {"b": left} if left else _("Save the API key first."))
        except texting.TextError as exc:
            messages.error(request, str(exc))
    else:                                        # a test to a phone the admin types
        via = request.POST.get("via") if request.POST.get("via") in (texting.SMS, texting.WHATSAPP) else texting.SMS
        r = texting.send(via, request.POST.get("phone", "")[:30], _("FinTrack test message. It works."), ("FinTrack", request.user.username, "100",
                         date_format(timezone.localdate(), "j F Y")), test=True)
        if r.unsure:
            messages.warning(request, r.error + " " + _("Look at the phone."))
        elif r.ok:
            messages.success(request, _("The company took the message. It should be on the phone in a minute."))
        else:
            messages.error(request, _("It didn't go: %(why)s") % {"why": r.error})
    return back, sms, wa, texts


def _drive_action(request, s, action):
    """The Google Drive card's buttons (core/drive.py): (the answer, the form) — no answer: the form has something to fix."""
    from apps.core import backup_mail, drive, jobs, mailer

    back = redirect(reverse("server_settings") + "#drive")
    form = DriveForm(instance=s, prefix="drive")
    if action == "drive_start":
        form = DriveForm(request.POST, instance=s, prefix="drive")
        if not form.is_valid():
            return None, form
        secret = form.cleaned_data["secret"] or mailer.unlock(ServerSettings.current().drive_client_secret)
        if not secret:
            form.add_error("secret", _("The saved secret can't be read here. Paste it again."))
            return None, form
        try:
            drive.start(form.cleaned_data["drive_client_id"], secret)
        except drive.DriveError as exc:
            form.add_error(None, str(exc))
            return None, form
    elif action == "drive_cancel":
        drive.cancel()
    elif action == "drive_save":
        keep = DriveKeepForm(request.POST, instance=s, prefix="drivekeep")
        if keep.is_valid():
            keep.save(commit=False).save(update_fields=["drive_on", "drive_keep", "updated_at"])
            messages.success(request, _("Saved. Each backup goes to Google Drive too.") if s.drive_on else _("Saved. Copies to Google Drive are paused."))
        else:
            messages.error(request, _("How many copies to keep: any number from 1 to 100."))
    elif action == "drive_off":
        drive.disconnect()
        messages.success(request, _("Google Drive is disconnected. The copies already there stay."))
    elif not drive.connected(s):
        messages.error(request, _("Connect Google Drive first."))
    else:
        handed = False
        if jobs.background():
            try:
                from apps.core.tasks import drive_copy

                drive_copy.apply_async(retry=False)
                handed = True
            except Exception:  # noqa: BLE001 — the queue is down: do it here instead
                logger.exception("handing the Drive copy to the worker")
        if handed:
            messages.success(request, _("The worker is making a backup and copying it to Google Drive. Open this page again in a minute to see it."))
        elif backup_mail.drive_now():
            messages.success(request, _("A backup is in your Google Drive, in the folder “FinTrack backups”."))
        else:
            messages.error(request, ServerSettings.current().drive_error)
    return back, form


@_admin_only
@require_POST
def drive_poll_view(request):
    """The open page asks: has the admin typed the code at Google yet?"""
    from django.http import JsonResponse

    from apps.core import drive

    try:
        state, error = drive.poll(), ""
    except drive.DriveError as exc:
        state, error = "failed", str(exc)
    if state == "connected":
        messages.success(request, _("Google Drive is connected. From now on each backup goes there too — press “Copy one now” to see the first."))
    return JsonResponse({"state": state, "error": error})


def _test_ping(request, url):
    from apps.core import jobs

    ok, error = jobs.ping(url)
    if ok:
        messages.success(request, _("The health check service answered. From now on the worker visits it by itself."))
    else:
        messages.error(request, _("The address didn't answer (%(error)s). Check it was copied whole.") % {"error": error})
    return redirect(reverse("server_settings") + "#health")


def _send_test_email(request):
    import smtplib

    from django.core.mail import EmailMessage

    from apps.core import jobs

    back = reverse("server_settings") + "#mail"
    to = request.user.email
    if not to:
        messages.error(request, _("Add your own email first (Account & security), so the test has somewhere to go."))
        return redirect(back)
    queued = jobs.background()
    body = _("This is a test from FinTrack. If you're reading it, email works.") + "\n\n" + (
        _("It went through the background worker.") if queued else _("It was sent straight from the app."))
    try:
        EmailMessage(subject=_("FinTrack: test email"), body=body, to=[to]).send()
    except smtplib.SMTPAuthenticationError:
        messages.error(request, _("The mail server didn't accept the username or password. For Gmail, use an App Password."))
    except Exception as exc:  # noqa: BLE001 — shown to the admin as is
        messages.error(request, _("Couldn't send it: %(error)s") % {"error": str(exc)[:200] or exc.__class__.__name__})
    else:
        messages.success(request, (_("Handed to the background worker: it should reach %(email)s within a minute.") if queued
                                   else _("Sent to %(email)s. Not there in a minute? Look in spam.")) % {"email": to})
    return redirect(back)


def admin_login_redirect(request):
    """Django admin signs in through the app's own sign-in (with two-step)."""
    nxt = request.GET.get("next") or "/admin/"
    if not url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        nxt = "/admin/"
    return redirect(reverse("login") + "?" + urlencode({"next": nxt}))


# ── Forgot password (Django's reset flow, in the app's look) ──────────────
class PasswordResetView(auth_views.PasswordResetView):
    form_class = ThrottledPasswordResetForm
    template_name = "accounts/password_reset.html"
    email_template_name = "accounts/email/password_reset.txt"
    html_email_template_name = "accounts/email/password_reset.html"
    subject_template_name = "accounts/email/password_reset_subject.txt"
    success_url = reverse_lazy("password_reset_done")


class PasswordResetDoneView(auth_views.PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("password_reset_complete")

    def form_valid(self, form):
        response = super().form_valid(form)
        twofactor.password_changed(form.user)
        history.add(self.request, form.user, EventKind.PASSWORD, link=True)
        notify_password_changed(self.request, form.user)
        return response


class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"
