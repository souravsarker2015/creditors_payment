import re

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, PasswordResetForm, UserCreationForm
from django.core.cache import cache
from django.utils.translation import gettext_lazy as _, ngettext

from .models import LOCK_AFTER, LockWhere

User = get_user_model()


def email_taken(email, exclude=None):
    qs = User.objects.filter(email__iexact=email)
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return qs.exists()


# Guessing passwords: after so many wrong ones, signing in pauses — for one account from one place, for one account
# from anywhere (a spread-out attack), and for one place trying many accounts. Every number is the admin's
# (ServerSettings.limit_login_*, core/ratelimit.py); each wrong one starts the pause's clock again.


def lock_minutes():
    from apps.core.ratelimit import conf

    return conf()["limit_login_minutes"] or 15


def _limits():
    from apps.core.ratelimit import conf

    c = conf()
    return {"pair": c["limit_login_pair"] or 5, "account": c["limit_login_account"] or 20, "place": c["limit_login_place"] or 50}


def client_ip(request):
    meta = getattr(request, "META", {}) or {}
    return (meta.get("HTTP_X_REAL_IP") or meta.get("REMOTE_ADDR") or "").strip()[:64]


def _login_keys(request, username):
    name = (username or "").strip().lower()[:150]
    place = client_ip(request)
    return {"pair": f"login-fail:{name}:{place}", "account": f"login-fail:{name}", "place": f"login-fail-ip:{place}"}


def login_locked(request, username):
    keys, limits = _login_keys(request, username), _limits()
    return any(cache.get(keys[k], 0) >= limits[k] for k in keys)


def login_failed(request, username):
    """Count a wrong password. Returns True when this one locked the account."""
    from apps.core.ratelimit import note

    keys, limits, window = _login_keys(request, username), _limits(), lock_minutes() * 60
    locked_now = False
    for kind, key in keys.items():
        n = cache.get(key, 0) + 1
        cache.set(key, n, window)      # set, not incr: every wrong one starts the pause again (a file cache's incr cuts it to 5 minutes)
        if n == limits[kind]:
            note("login", client_ip(request), (username or "").strip()[:60])
            if kind == "account":
                locked_now = True
    return locked_now


def login_succeeded(request, username):
    keys = _login_keys(request, username)
    cache.delete(keys["pair"])


class LoginForm(AuthenticationForm):
    remember_me = forms.BooleanField(
        label=_("Remember me"), required=False, initial=True,
        help_text=_("Stay signed in on this device for 30 days. Untick on a shared phone or computer."),
    )

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(request, *args, **kwargs)
        self.fields["username"].label = _("Username or email")
        self.fields["username"].widget.attrs.update({"autocomplete": "username", "autocapitalize": "none"})
        self.fields["password"].widget.attrs.update({"autocomplete": "current-password"})

    def clean(self):
        username = self.cleaned_data.get("username")
        if username and login_locked(self.request, username):
            raise forms.ValidationError(
                _("Too many wrong passwords. Signing in to this account is paused for %(minutes)s minutes — or reset your password now."),
                code="locked", params={"minutes": lock_minutes()})
        try:
            cleaned = super().clean()
        except forms.ValidationError:
            if username and self.cleaned_data.get("password"):
                self._note(username)
                if login_failed(self.request, username):
                    self._warn_owner(username)
            raise
        login_succeeded(self.request, username)
        return cleaned

    @staticmethod
    def _owner(username):
        from django.db.models import Q

        name = username.strip()
        return User.objects.filter(Q(username=name) | Q(email__iexact=name) if "@" in name else Q(username=name)).first()

    def _note(self, username):
        """A line in the owner's security history (history.py)."""
        from . import history
        from .models import EventKind

        user = self._owner(username)
        if user is not None and self.request is not None:
            history.add(self.request, user, EventKind.WRONG_PASSWORD)

    def _warn_owner(self, username):
        """Tell the account's owner someone is guessing their password."""
        from .twofactor import notify, when_text

        user = self._owner(username)
        if user is not None and self.request is not None:
            notify(self.request, user, _("Someone is trying to sign in to your FinTrack account"),
                   _("There were %(count)s wrong passwords for your account by %(when)s, so signing in is paused for %(minutes)s minutes. "
                     "If this wasn't you, nothing is needed — but a stronger password (and two-step sign-in) keeps guessers out.")
                   % {"count": _limits()["account"], "when": when_text(), "minutes": lock_minutes()})


SIGNUP_WINDOW = 60 * 60    # new accounts from one place an hour: the admin's number (limit_signup)


def signup_limited(request):
    from apps.core.ratelimit import conf, note

    if cache.get("signup:" + client_ip(request), 0) >= (conf()["limit_signup"] or 5):
        note("signup", client_ip(request))
        return True
    return False


def signup_counted(request):
    key = "signup:" + client_ip(request)
    cache.set(key, cache.get(key, 0) + 1, SIGNUP_WINDOW)


class SignupForm(UserCreationForm):
    email = forms.EmailField(
        label=_("Email"), max_length=254,
        help_text=_("Used only to reset your password if you forget it."),
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )

    class Meta(UserCreationForm.Meta):
        fields = ("username", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if email_taken(email):
            raise forms.ValidationError(_("An account with this email already exists. Sign in, or reset its password."))
        return email


class EmailChangeForm(forms.Form):
    """Add or change the account's email. Asks for the password, so someone
    who finds the phone unlocked can't point password resets elsewhere."""

    email = forms.EmailField(label=_("Email"), max_length=254, widget=forms.EmailInput(attrs={"autocomplete": "email"}))
    password = forms.CharField(label=_("Your password"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["email"].initial = user.email

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if email_taken(email, exclude=self.user):
            raise forms.ValidationError(_("Another account already uses this email."))
        return email

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError(_("That password isn't right."))
        return password

    def save(self):
        self.user.email = self.cleaned_data["email"]
        self.user.save(update_fields=["email"])
        return self.user


RESET_WINDOW = 60 * 60     # reset emails an hour: to one address (limit_reset) and asked from one place (limit_reset_place)


class ThrottledPasswordResetForm(PasswordResetForm):
    """Django's reset form, sending at most the admin's number of emails an hour to one address, and taking at most
    so many asks an hour from one place — so the form can't flood someone's inbox, or many inboxes. The page looks
    the same either way, so it never tells whether an address exists."""

    def save(self, *args, **kwargs):
        from apps.core.ratelimit import conf, note

        c = conf()
        request = kwargs.get("request")
        if request is not None:
            place = "pw-reset-ip:" + client_ip(request)
            asked = cache.get(place, 0)
            if asked >= (c["limit_reset_place"] or 10):
                if asked == (c["limit_reset_place"] or 10):
                    note("reset", client_ip(request), self.cleaned_data["email"][:60])
                cache.set(place, asked + 1, RESET_WINDOW)
                return
            cache.set(place, asked + 1, RESET_WINDOW)
        key = "pw-reset:" + self.cleaned_data["email"].strip().lower()
        sent = cache.get(key, 0)
        if sent >= (c["limit_reset"] or 3):
            return
        cache.set(key, sent + 1, RESET_WINDOW)
        super().save(*args, **kwargs)


class ProfileForm(forms.ModelForm):
    """Name, username and phone. Email has its own form (it asks for the password)."""

    phone = forms.CharField(label=_("Phone"), max_length=20, required=False,
                            widget=forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"}))

    class Meta:
        model = User
        fields = ("first_name", "last_name", "username")
        widgets = {
            "first_name": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "family-name"}),
            "username": forms.TextInput(attrs={"autocomplete": "username", "autocapitalize": "none"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["username"].help_text = _("Letters, digits and @ . + - _ only. You sign in with it.")
        profile = getattr(self.instance, "profile", None)
        if profile is not None:
            self.fields["phone"].initial = profile.phone

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("That username is taken."))
        return username

    def save(self, commit=True):
        user = super().save(commit)
        from .models import UserProfile

        profile, _created = UserProfile.objects.get_or_create(user=user)
        profile.phone = self.cleaned_data.get("phone", "").strip()
        profile.save(update_fields=["phone"])
        return user


class CodeForm(forms.Form):
    """The 6-digit code from the authenticator app or an email (or a recovery code)."""

    code = forms.CharField(
        label=_("Code"), max_length=20, strip=True,
        widget=forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "one-time-code", "autocapitalize": "none", "spellcheck": "false",
                                      "autofocus": True, "placeholder": "123456", "class": "otp-input"}),
    )

    def __init__(self, *args, auto=False, **kwargs):
        super().__init__(*args, **kwargs)
        if auto:                       # sends itself once 6 digits are in (static/js/twostep.js)
            self.fields["code"].widget.attrs["data-otp-auto"] = ""


class TwoFactorVerifyForm(CodeForm):
    """Signing in: the code, and "don't ask again here" when the admin lets a device be trusted. That box comes first,
    so it can be ticked before the code sends itself."""

    trust = forms.BooleanField(required=False)

    def __init__(self, *args, trust_days=0, recovery=False, **kwargs):
        super().__init__(*args, **kwargs)
        if trust_days:
            self.fields["trust"].label = ngettext("Don't ask again on this device for %(n)s day", "Don't ask again on this device for %(n)s days", trust_days) % {"n": trust_days}
            self.order_fields(["trust", "code"])
        else:
            del self.fields["trust"]
        if recovery:
            self.fields["code"].label = _("Recovery code")
            self.fields["code"].widget.attrs.update({"inputmode": "text", "placeholder": "abcde-fghjk", "autocomplete": "off"})


class PasswordForm(forms.Form):
    """"Is it you?" before a change to how the account is protected."""

    password = forms.CharField(label=_("Your password"), strip=False,
                               widget=forms.PasswordInput(attrs={"autocomplete": "current-password", "autofocus": True}))

    def __init__(self, user, *args, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    def clean_password(self):
        password = self.cleaned_data["password"]
        if not self.user.check_password(password):
            raise forms.ValidationError(_("That password isn't right."))
        return password


class PasswordAndCodeForm(CodeForm):
    """Turning two-step sign-in off: the password and a current code."""

    password = forms.CharField(label=_("Your password"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}))

    def __init__(self, user, *args, by_email=False, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)
        self.fields["code"].widget.attrs.pop("autofocus", None)
        self.fields["code"].help_text = _("From the email we sent, or one of your recovery codes.") if by_email else _("From your authenticator app, or one of your recovery codes.")
        self.order_fields(["password", "code"])

    clean_password = PasswordForm.clean_password


class QuickLockForm(forms.Form):
    """The PIN and when it's asked (quicklock.py). Changing only the time or the devices keeps the PIN."""

    pin = forms.CharField(label=_("PIN"), max_length=12, required=False, widget=forms.PasswordInput(attrs={
        "inputmode": "numeric", "autocomplete": "off", "class": "otp-input lk-pin", "placeholder": "••••", "data-lpignore": "true", "data-1p-ignore": ""}))
    again = forms.CharField(label=_("The same PIN again"), max_length=12, required=False, widget=forms.PasswordInput(attrs={
        "inputmode": "numeric", "autocomplete": "off", "class": "otp-input lk-pin", "placeholder": "••••", "data-lpignore": "true", "data-1p-ignore": ""}))
    after = forms.TypedChoiceField(label=_("Lock after"), coerce=int, choices=LOCK_AFTER, initial=5)
    where = forms.ChoiceField(label=_("Where"), choices=LockWhere.choices, initial=LockWhere.PHONES, widget=forms.RadioSelect)
    big = forms.BooleanField(label=_("Ask for the PIN before big actions"), required=False, initial=True)

    def __init__(self, *args, lock=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.lock = lock
        if lock is not None:
            self.initial |= {"after": lock.after, "where": lock.where, "big": lock.big}
            self.fields["pin"].label = _("New PIN")
            self.fields["pin"].help_text = _("Leave it empty to keep the one you have.")
        else:
            self.fields["pin"].help_text = _("4 to 6 digits. Not your bank card's PIN.")
        for name in ("pin", "again"):
            self.fields[name].hide_optional = True

    def clean(self):
        from . import quicklock
        from .totp import only_digits

        data = super().clean()
        raw = [(data.get(n) or "").strip() for n in ("pin", "again")]
        pin, again = (only_digits(x) for x in raw)
        data["pin"] = pin
        if not raw[0] and not raw[1] and self.lock is not None:
            return data
        if not quicklock.MIN_DIGITS <= len(pin) <= quicklock.MAX_DIGITS or len(pin) != len(raw[0]):
            self.add_error("pin", _("Type 4 to 6 digits."))
        elif quicklock.too_easy(pin):
            self.add_error("pin", _("That one is too easy to guess. Choose another."))
        elif pin != again:
            self.add_error("again", _("The two PINs aren't the same."))
        return data


class TrustedPersonForm(forms.ModelForm):
    """Who may ask to look, when, and at what (trusted.py)."""

    shows = forms.MultipleChoiceField(label=_("What they can see"), choices=[], widget=forms.CheckboxSelectMultiple)

    class Meta:
        from .models import TrustedPerson

        model = TrustedPerson
        fields = ("name", "email", "language", "quiet_days", "wait_days", "shows", "note")
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("e.g. My brother Karim"), "autocomplete": "off"}),
            "email": forms.EmailInput(attrs={"placeholder": "name@example.com", "autocomplete": "off"}),
            "note": forms.Textarea(attrs={"rows": 4, "placeholder": _("Where the papers are, who to call first, what to pay first…")}),
        }

    def __init__(self, *args, user, **kwargs):
        from .trusted import PARTS

        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["shows"].choices = [(key, name) for key, name, _text in PARTS]
        self.fields["shows"].error_messages["required"] = _("Tick at least one, or there's nothing to see.")
        self.fields["note"].help_text = _("They see it at the top. Never write a password or a PIN here.")
        if self.instance.pk is None:
            self.initial.setdefault("shows", [key for key, _name, _text in PARTS])
            self.initial.setdefault("language", getattr(getattr(user, "profile", None), "language", "bn"))

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        if email.lower() == (self.user.email or "").lower():
            raise forms.ValidationError(_("That's your own email. Use theirs."))
        if self.user.trusted_people.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("You've added this person already."))
        return email

    def clean_note(self):
        from .sheet import no_secrets

        no_secrets(self.cleaned_data["note"])
        return self.cleaned_data["note"]


class SheetLineForm(forms.ModelForm):
    """One line of the "If something happens" sheet (sheet.py), asked for in the words of its part."""

    WORDS = {
        "call": ((_("Name"), _("e.g. My brother Karim")), (_("Who they are, what they can help with"), _("e.g. Knows about the land")), _("Phone")),
        "bank": ((_("Bank or company"), _("e.g. Sonali Bank, Mirpur")), (_("What is there"), _("e.g. DPS of 5 years, ends in 2029")), _("Their phone")),
        "paper": ((_("Which paper"), _("e.g. Land papers")), (_("Where it is"), _("e.g. Blue file, top shelf of the cupboard")), None),
        "todo": ((_("What to do"), _("e.g. Tell the banks")), (_("How, or by when"), _("e.g. Call the numbers below")), None),
    }

    class Meta:
        from .models import SheetLine

        model = SheetLine
        fields = ("name", "detail", "phone")

    def __init__(self, *args, kind, **kwargs):
        instance = kwargs.get("instance")
        super().__init__(*args, auto_id=f"line_{instance.pk if instance else kind}_%s", **kwargs)
        self.kind = kind
        name, detail, phone = self.WORDS[kind]
        for key, (label, example) in (("name", name), ("detail", detail)):
            self.fields[key].label = label
            self.fields[key].widget.attrs |= {"placeholder": example, "autocomplete": "off"}
        if phone:
            self.fields["phone"].label = phone
            self.fields["phone"].widget = forms.TextInput(attrs={"type": "tel", "inputmode": "tel", "autocomplete": "off", "maxlength": 30, "class": self.fields["phone"].widget.attrs.get("class", "")})
        else:
            del self.fields["phone"]

    def clean(self):
        from .sheet import no_secrets

        data = super().clean()
        for name in self.fields:
            try:
                no_secrets(data.get(name))
            except forms.ValidationError as e:
                self.add_error(name, e)
        return data


class SafetySheetForm(forms.ModelForm):
    """What FinTrack adds to the sheet by itself, its language, and the owner's own words at the top."""

    shows = forms.MultipleChoiceField(label=_("From FinTrack"), choices=[], required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        from .models import SafetySheet

        model = SafetySheet
        fields = ("note", "language", "shows", "amounts")
        widgets = {"note": forms.Textarea(attrs={"rows": 3, "placeholder": _("e.g. Don't worry about the money. Start with the first name on this paper.")})}

    def __init__(self, *args, **kwargs):
        from .sheet import OWN

        super().__init__(*args, **kwargs)
        self.fields["shows"].choices = [(key, name) for key, name, _text in OWN]

    def clean_note(self):
        from .sheet import no_secrets

        no_secrets(self.cleaned_data["note"])
        return self.cleaned_data["note"]


class SecuritySettingsForm(forms.ModelForm):
    class Meta:
        from .models import SecuritySettings

        model = SecuritySettings
        fields = ("two_factor", "trust_days", "email_codes", "email_code_minutes", "passkeys", "alert_days", "pin_minutes", "history_days", "trusted_people", "trusted_look_days", "open_signup")
        widgets = {"two_factor": forms.RadioSelect}


# ── Admin: email and background jobs ──────────────────────────────────────
MAIL_FIELDS = ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_password", "from_email")
JOB_FIELDS = ("use_celery", "card_alert_hour", "remind_hour", "summary_hour", "quiet_hours", "quiet_from", "quiet_to",
              "quiet_urgent", "quiet_tasks", "quiet_promise", "stale_minutes")
OFTEN_FIELDS = ("backup_often_hours", "backup_often_to", "backup_often_keep", "backup_often_changes_only", "backup_often_quiet")
OFTEN_PRESETS = (3, 6, 12, 24)
BACKUP_FIELDS = ("backup_day", "backup_hour", "backup_to", "backup_keep", "backup_max_mb")
HEALTH_FIELDS = ("ping_url", "ping_every")
AI_FIELDS = ("ai_on", "ai_provider", "ai_base_url", "ai_key", "ai_key_for", "ai_model", "ai_fallback_model", "ai_effort",
             "ai_max_tokens", "ai_month_tokens", "ai_day_asks")


class MailSettingsForm(forms.ModelForm):
    """The SMTP server, saved in the app. The password is never shown again: empty keeps the saved one."""

    new_password = forms.CharField(label=_("Password"), required=False, strip=False,
                                   widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}))

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "from_email")
        widgets = {
            "smtp_host": forms.TextInput(attrs={"placeholder": "smtp.gmail.com", "autocomplete": "off", "spellcheck": "false"}),
            "smtp_port": forms.NumberInput(attrs={"placeholder": "587", "min": 1, "max": 65535}),
            "smtp_security": forms.RadioSelect,
            "smtp_user": forms.TextInput(attrs={"placeholder": "you@gmail.com", "autocomplete": "off", "spellcheck": "false"}),
            "from_email": forms.TextInput(attrs={"placeholder": "FinTrack <you@gmail.com>", "spellcheck": "false"}),
        }
        help_texts = {
            "smtp_port": _("Empty: the usual one for the security below."),
            "smtp_user": _("Usually your full email address."),
            "from_email": _("Empty: FinTrack, from the username’s address. Gmail only sends as your own address."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_password = bool(self.instance.smtp_password)
        self.fields["new_password"].help_text = (
            _("Saved. Leave it empty to keep it.") if self.has_password
            else _("For Gmail: an App Password (16 letters), not your Google password."))

    def clean_smtp_port(self):
        port = self.cleaned_data.get("smtp_port")
        if port is not None and not 1 <= port <= 65535:
            raise forms.ValidationError(_("A port is a number from 1 to 65535."))
        return port

    def clean_from_email(self):
        from email.utils import parseaddr

        value = (self.cleaned_data.get("from_email") or "").strip()
        if value and "@" not in parseaddr(value)[1]:
            raise forms.ValidationError(_("An email address, e.g. “FinTrack <you@gmail.com>” or just you@gmail.com."))
        return value

    def clean(self):
        data = super().clean()
        host = (data.get("smtp_host") or "").strip()
        data["smtp_host"] = host
        if not host:
            if any(data.get(k) for k in ("smtp_user", "new_password", "from_email")):
                self.add_error("smtp_host", _("Fill in the server, e.g. smtp.gmail.com."))
        elif data.get("smtp_user") and not data.get("new_password") and not self.has_password:
            self.add_error("new_password", _("Type the password for this username."))
        return data

    def save(self, commit=True):
        from apps.core import mailer

        obj = super().save(commit=False)
        if self.cleaned_data.get("new_password"):
            obj.smtp_password = mailer.lock(self.cleaned_data["new_password"])
        if not obj.smtp_host:
            obj.smtp_password = ""
        if commit:
            obj.save()
        return obj


class JobsSettingsForm(forms.ModelForm):
    """Who sends the timed emails — the pages or the Celery worker — and at what hours."""

    use_celery = forms.TypedChoiceField(
        label=_("Who sends the timed emails"), widget=forms.RadioSelect, coerce=lambda v: v == "1",
        choices=[("0", _("The app, when a page opens")), ("1", _("Celery beat and worker, in the background"))])

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = JOB_FIELDS
        help_texts = {
            "card_alert_hour": _("With background jobs on. Off, they go when you open the first page of the day."),
            "remind_hour": _("What's late or due soon, on Home."),
            "summary_hour": _("Before this hour, yesterday's summary is the one owed."),
            "stale_minutes": _("Then the pages send the emails again, and admins see a warning, until it's back."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.initial["use_celery"] = "1" if self.instance.use_celery else "0"

    def clean_use_celery(self):
        from apps.core import jobs

        on = self.cleaned_data.get("use_celery")
        if on and not jobs.installed():
            raise forms.ValidationError(_("Celery isn't installed on this server, so this can't be turned on here."))
        if on and not jobs.configured():
            raise forms.ValidationError(_("Set CELERY_BROKER_URL on the server first (e.g. redis://127.0.0.1:6379/0), then restart it."))
        return on

    def clean(self):
        from copy import copy

        data = super().clean()
        if not data.get("quiet_hours"):
            return data
        if data.get("quiet_from") == data.get("quiet_to"):
            self.add_error("quiet_to", _("Pick an end that's different from the start."))
            return data
        probe = copy(self.instance)
        probe.quiet_hours, probe.quiet_from, probe.quiet_to = True, data.get("quiet_from"), data.get("quiet_to")
        for name in ("card_alert_hour", "remind_hour", "summary_hour"):
            hour = data.get(name)
            if hour is not None and probe.in_quiet(hour):
                self.add_error(name, _("%(time)s is inside the quiet hours, so it would be held. Pick a time outside them.")
                               % {"time": f"{hour:02d}:00"})
        if self.instance.backup_on and probe.in_quiet(self.instance.backup_hour):
            self.add_error("quiet_to", _("The weekly backup (%(time)s) would fall inside these quiet hours. Move one of them.")
                           % {"time": f"{self.instance.backup_hour:02d}:00"})
        return data


class OftenBackupForm(forms.ModelForm):
    """The regular backup by email (core/backup_mail.py): how often — a few presets or any number of hours — where to,
    and how many copies the server keeps."""

    every = forms.ChoiceField(label=_("How often to send it"), required=False, widget=forms.RadioSelect, choices=[
        ("off", _("Don't send")), ("3", _("Every 3 hours")), ("6", _("Every 6 hours")), ("12", _("Every 12 hours")),
        ("24", _("Once a day")), ("custom", _("Other…"))])

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = OFTEN_FIELDS
        widgets = {
            "backup_often_hours": forms.NumberInput(attrs={"min": 1, "max": 720, "inputmode": "numeric", "placeholder": "8"}),
            "backup_often_to": forms.TextInput(attrs={"placeholder": "my.backups@gmail.com", "spellcheck": "false", "autocomplete": "off", "inputmode": "email"}),
            "backup_often_keep": forms.NumberInput(attrs={"min": 1, "max": 100, "inputmode": "numeric"}),
        }
        help_texts = {
            "backup_often_hours": _("Any number from 1 to 720 (30 days). Counted from midnight: 8 means 00:00, 08:00 and 16:00."),
            "backup_often_to": _("Only these get it — admins don't, unless their address is here. Pick an inbox only you can open; several are fine, with commas."),
            "backup_often_keep": _("Besides the weekly copies. The oldest are deleted as new ones come."),
            "backup_often_changes_only": _("No email when nothing was added, changed or deleted since the last one — your inbox stays tidy and the newest copy is always the right one."),
            "backup_often_quiet": _("Otherwise it waits for the morning (the quiet hours are under Background jobs)."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        hours = self.instance.backup_often_hours
        self.fields["every"].initial = "off" if not hours else (str(hours) if hours in OFTEN_PRESETS else "custom")
        for name in OFTEN_FIELDS:            # each has a value or says what empty means: no "*" or "(optional)"
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean_backup_often_to(self):
        from django.core.validators import validate_email

        from apps.core.backup_mail import extra_addresses

        found = extra_addresses(self.cleaned_data.get("backup_often_to"))
        for a in found:
            try:
                validate_email(a)
            except forms.ValidationError:
                raise forms.ValidationError(_("“%(address)s” isn't an email address.") % {"address": a})
        return ", ".join(found)

    def clean(self):
        from apps.core.backup_mail import extra_addresses

        data = super().clean()
        every = data.get("every") or "off"
        if every == "off":
            data["backup_often_hours"] = None
        elif every != "custom":
            data["backup_often_hours"] = int(every)
        elif not data.get("backup_often_hours"):
            self.add_error("backup_often_hours", _("How many hours? Any number from 1 to 720."))
        from apps.core import drive

        if (data.get("backup_often_hours") and not extra_addresses(data.get("backup_often_to")) and "backup_often_to" not in self.errors
                and not drive.ready(self.instance)):
            self.add_error("backup_often_to", _("Where should it go? Give an email address."))
        if not data.get("backup_often_keep"):
            data["backup_often_keep"] = self.instance.backup_often_keep or 8
        return data


class BackupSettingsForm(forms.ModelForm):
    """The weekly backup by email (core/backup_mail.py): which day, what time, to whom, and how much to keep."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = BACKUP_FIELDS
        widgets = {
            "backup_to": forms.TextInput(attrs={"placeholder": "backup@example.com", "spellcheck": "false", "autocomplete": "off"}),
            "backup_keep": forms.NumberInput(attrs={"min": 1, "max": 52, "inputmode": "numeric"}),
            "backup_max_mb": forms.NumberInput(attrs={"min": 1, "max": 100, "inputmode": "numeric"}),
        }
        help_texts = {
            "backup_to": _("Optional. Another inbox for a second copy; separate addresses with commas. Admins always get it."),
            "backup_keep": _("The oldest are deleted as new ones come."),
            "backup_max_mb": _("Gmail takes up to 18. Bigger backups stay on the server, and the email links to them."),
        }

    def __init__(self, *args, **kwargs):
        from django.utils.dates import WEEKDAYS

        super().__init__(*args, **kwargs)
        self.fields["backup_day"].choices = [("", _("Off — don't email backups"))] + sorted(WEEKDAYS.items())
        self.fields["backup_day"].label = _("Every week on")
        self.fields["backup_hour"].label = _("At")
        for name in BACKUP_FIELDS:            # each has a value or says what empty means: no "*" or "(optional)"
            self.fields[name].hide_optional = True
            if name != "backup_to":
                self.fields[name].required = False

    def clean_backup_to(self):
        from django.core.validators import validate_email

        from apps.core.backup_mail import extra_addresses

        found = extra_addresses(self.cleaned_data.get("backup_to"))
        for a in found:
            try:
                validate_email(a)
            except forms.ValidationError:
                raise forms.ValidationError(_("“%(address)s” isn't an email address.") % {"address": a})
        return ", ".join(found)

    def clean_backup_hour(self):
        hour = self.cleaned_data.get("backup_hour")
        return 9 if hour in (None, "") else hour

    def clean_backup_keep(self):
        n = self.cleaned_data.get("backup_keep")
        if n is None or not 1 <= n <= 52:
            raise forms.ValidationError(_("From 1 to 52."))
        return n

    def clean_backup_max_mb(self):
        n = self.cleaned_data.get("backup_max_mb")
        if n is None or not 1 <= n <= 100:
            raise forms.ValidationError(_("From 1 to 100."))
        return n

    def clean(self):
        data = super().clean()
        hour = data.get("backup_hour")
        if data.get("backup_day") is not None and hour is not None and self.instance.in_quiet(hour):
            self.add_error("backup_hour", _("%(time)s is inside the quiet hours, so it would be held. Pick a time outside them.")
                           % {"time": f"{hour:02d}:00"})
        return data


class HealthSettingsForm(forms.ModelForm):
    """The outside health check: an address the worker visits every few minutes (core/jobs.py)."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = HEALTH_FIELDS
        widgets = {"ping_url": forms.URLInput(attrs={"placeholder": "https://hc-ping.com/…", "spellcheck": "false", "autocomplete": "off"})}
        help_texts = {
            "ping_url": _("Empty: no health check."),
            "ping_every": _("Set the service to expect a visit this often, and to wait a few minutes more before it warns you."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in HEALTH_FIELDS:
            self.fields[name].hide_optional = True
        self.fields["ping_every"].required = False

    def clean_ping_every(self):
        return self.cleaned_data.get("ping_every") or 1

    def clean_ping_url(self):
        url = (self.cleaned_data.get("ping_url") or "").strip()
        if url and not url.lower().startswith(("https://", "http://")):
            raise forms.ValidationError(_("An address that starts with https://"))
        return url


class AiSettingsForm(forms.ModelForm):
    """The AI helper (core/ai.py): on or off, the service, its key (never shown again: empty keeps the saved one), the
    models, and the limits that keep its tokens down."""

    new_key = forms.CharField(label=_("API key"), required=False, strip=True,
                              widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off", "spellcheck": "false"}))
    clear_key = forms.BooleanField(label=_("Remove the saved key"), required=False)

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = ("ai_on", "ai_provider", "ai_base_url", "ai_model", "ai_fallback_model", "ai_effort", "ai_max_tokens",
                  "ai_month_tokens", "ai_day_asks")
        widgets = {
            "ai_provider": forms.Select(attrs={"x-model": "provider", "@change": "pick()"}),
            "ai_base_url": forms.URLInput(attrs={"placeholder": "http://localhost:11434/v1", "spellcheck": "false", "autocomplete": "off"}),
            "ai_model": forms.TextInput(attrs={"list": "ai-models", "x-model": "model", "spellcheck": "false", "autocomplete": "off"}),
            "ai_fallback_model": forms.TextInput(attrs={"list": "ai-models", "x-model": "backup", "spellcheck": "false", "autocomplete": "off"}),
            "ai_effort": forms.RadioSelect,
            "ai_max_tokens": forms.NumberInput(attrs={"min": 200, "max": 16000, "step": 100}),
            "ai_month_tokens": forms.NumberInput(attrs={"min": 0, "step": 10000}),
            "ai_day_asks": forms.NumberInput(attrs={"min": 0, "max": 1000}),
        }
        help_texts = {
            "ai_on": _("Shows “Ask the AI helper” on the pay plan, for everyone who uses this app."),
            "ai_provider": _("Groq has a free tier. Any service that speaks OpenAI's API works too."),
            "ai_base_url": _("The address its API answers at, ending in /v1 (where /chat/completions is)."),
            "ai_model": _("Pick from the list (the models your key can use, after a test) or type one."),
            "ai_fallback_model": _("Used once when the main model is busy or at its free limit. Empty: none."),
            "ai_effort": _("Quick is enough for questions about a plan the app has already worked out."),
            "ai_max_tokens": _("The thinking and the answer together. 1,500 is plenty; a cut-short answer says so."),
            "ai_month_tokens": _("Questions stop when it's reached, until the 1st. 0: no limit."),
            "ai_day_asks": _("A question answered before (same plan) doesn't count. 0: no limit."),
        }

    def __init__(self, *args, **kwargs):
        from apps.core import ai

        super().__init__(*args, **kwargs)
        self.source = ai.key_source(self.instance)
        self.saved_for = self.instance.ai_key_for if self.instance.ai_key else ""
        self.fields["ai_base_url"].show_when = "provider === 'custom'"
        self.fields["new_key"].help_text = (
            _("Saved. Leave it empty to keep it.") if self.source == "app"
            else _("Using the key in the server's .env. Paste one here to use it instead.") if self.source == "env"
            else _("Saved encrypted; never shown again."))
        for name in ("ai_base_url", "ai_fallback_model", "ai_max_tokens", "ai_month_tokens", "ai_day_asks"):
            self.fields[name].hide_optional = True
        self.fields["ai_model"].required = False
        self.fields["ai_model"].hide_optional = True

    def clean_ai_model(self):
        return (self.cleaned_data.get("ai_model") or "").strip()

    def clean_ai_fallback_model(self):
        return (self.cleaned_data.get("ai_fallback_model") or "").strip()

    def clean_ai_max_tokens(self):
        v = self.cleaned_data.get("ai_max_tokens")
        if v is None or not 200 <= v <= 16000:
            raise forms.ValidationError(_("A number from 200 to 16,000."))
        return v

    def clean_ai_month_tokens(self):
        v = self.cleaned_data.get("ai_month_tokens")
        return 0 if v is None else v

    def clean_ai_day_asks(self):
        v = self.cleaned_data.get("ai_day_asks")
        if v is not None and v > 1000:
            raise forms.ValidationError(_("At most 1,000."))
        return 0 if v is None else v

    def clean_new_key(self):
        return "".join((self.cleaned_data.get("new_key") or "").split())

    def clean(self):
        from apps.core import ai

        data = super().clean()
        name = data.get("ai_provider") or "groq"
        p = ai.PROVIDERS.get(name)
        new = data.get("new_key")
        if p and new and p.prefix and not new.startswith(p.prefix):
            self.add_error("new_key", _("A %(service)s key starts with “%(prefix)s”.") % {"service": p.label, "prefix": p.prefix})
        if name == "custom" and not data.get("ai_base_url"):
            self.add_error("ai_base_url", _("Type the service's address."))
        if data.get("ai_on"):
            if not data.get("ai_model"):
                self.add_error("ai_model", _("Pick a model."))
            env = (getattr(settings, "AI_ENV_KEYS", {}) or {}).get(p.env if p else "", "")
            kept = self.saved_for == name and not data.get("clear_key")
            if not (new or kept or env):
                self.add_error("new_key", _("Paste the %(service)s API key to turn the helper on.") % {"service": p.label if p else name})
        return data

    def save(self, commit=True):
        from apps.core import mailer

        obj = super().save(commit=False)
        if self.cleaned_data.get("new_key"):
            obj.ai_key = mailer.lock(self.cleaned_data["new_key"])
            obj.ai_key_for = obj.ai_provider
        elif self.cleaned_data.get("clear_key"):
            obj.ai_key, obj.ai_key_for = "", ""
        if obj.ai_provider != "custom":
            obj.ai_base_url = ""
        if commit:
            obj.save()
        return obj


def _keep_saved(form, names):
    """A choice left out of the post keeps its saved value (they're never empty in the page)."""
    data = super(type(form), form).clean()
    for name in names:
        if data.get(name) in (None, ""):
            data[name] = getattr(form.instance, name)
    return data


NOTIFY_FIELDS = ("notify_on", "notify_due_days", "notify_keep_days", "notify_poll", "digest_on", "digest_hour", "month_email_on", "month_files_most", "safety_email_on", "sheet_check_months", "practice_remind_days", "zakat_days", "household_send_days", "promise_eve_days", "on_time_days", "room_days", "balance_check_days", "pay_day_days", "pay_month_days", "agree_days", "warranty_days", "big_cost_days", "samity_run_days", "lent_days", "year_page_days",
                 "push_on", "push_quiet_critical")
CARD_USE_FIELDS = ("card_use_target", "card_use_days", "card_dispute_days", "refund_days", "card_waive_days", "card_waive_pace", "merchant_mail_days", "merchant_mail_today", "merchant_mail_late",
                   "merchant_statement_day", "card_rate_cap", "card_cash_cap", "card_credit_cap", "card_answer_days", "card_dormant_months", "mfs_day_limit", "mfs_month_limit",
                   "mfs_link_limit", "mfs_link_hours", "offer_end_days", "split_days", "charge_check_day", "emi_tell_days", "emi_tell_least", "emi_usual_rate", "emi_usual_fee", "merchant_ask_days", "merchant_ask_again", "promise_hour", "promise_wait", "promise_again", "promise_most", "promise_before", "claim_link", "claim_photo", "claim_photo_mb", "late_extra", "lower_cut", "hold_most", "hold_near", "usual_days", "shop_near", "bank_holidays")
TEXT_FIELDS = ("text_lang", "text_month_max")
SMS_FIELDS = ("sms_on", "sms_gateway", "sms_sender", "sms_url", "sms_way", "sms_fields", "sms_good")
WA_FIELDS = ("wa_on", "wa_phone_id", "wa_template", "wa_lang", "wa_version")
LIMIT_FIELDS = ("limit_login_pair", "limit_login_account", "limit_login_place", "limit_login_minutes", "limit_two_step",
                "limit_pin", "limit_code_mail", "limit_signup", "limit_reset", "limit_reset_place", "limit_visitor", "limit_person", "limit_missing",
                "limit_shut_minutes", "limit_mail", "limit_skip_ips", "limit_block_after", "limit_block_ips")
STATUS_FIELDS = ("status_api_on", "status_ips", "status_health_open", "status_rate", "status_disk_warn", "status_memory_warn", "status_cert_warn")


class NotifySettingsForm(forms.ModelForm):
    """The bell (apps/notifications): on or off for everyone, how far ahead money due is shown, how long they're kept,
    and how often an open page asks for new ones."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = NOTIFY_FIELDS
        help_texts = {
            "notify_due_days": _("Loans, collections, shop dues, installments and card bills show up this many days before their date — and again when late."),
            "household_send_days": _("Days at the start of a month, until each member's account is sent. 0: never."),
            "promise_eve_days": _("When you tell a creditor or a shop “I'll pay on the 10th”. You're told on the day too. 0: only on the day."),
            "pay_day_days": _("Days after an income, in the bell of those who owe someone: who to pay this month, and how much. 0: never."),
            "pay_month_days": _("Days at the start of a month, to those with an amount a month on “When will you be clear?”: what they paid back, and whether their clear day moved. 0: never."),
            "agree_days": _("After they asked a creditor or a shop to wait longer. If the answer is no, the plan is made to fit. 0: never."),
            "warranty_days": _("In the bell, so a fault can still be repaired for free. Again 3 days before. 0: never."),
            "big_cost_days": _("Eid, school fees, insurance…: in the bell, with what's put aside for it so far. Again the day before. 0: never."),
            "samity_run_days": _("In the bell of whoever ticks who has paid, with a reminder ready for each. 0: never."),
            "lent_days": _("“Things lent”: again each time as many days go by. One with a day given is asked about on that day. 0: only those."),
            "year_page_days": _("Days at the start of January. 0: never."),
            "balance_check_days": _("Days since anyone matched their wallets and cards to the real thing: then the bell asks. 0: never."),
            "room_days": _("Under the amount, and in the box where you give a day: is the money there, with what's due in these days still covered?"),
            "on_time_days": _("For the “Who pays on time” page: what they spent in March and paid back by 10 April counts as on time."),
            "notify_keep_days": _("Older ones are removed by themselves, read or not."),
            "push_on": _("Each person turns it on for their own phone or computer, on their Notifications page. The text is sealed: only that device can read it."),
            "push_quiet_critical": _("Otherwise they wait until the quiet hours end. The last hour's dollar reminders have their own switch, under Quiet hours."),
            "notify_poll": _("Each check is one tiny question to the server. Less often: a little less work for a small server."),
            "digest_on": _("From the background worker: on a day someone hasn't opened FinTrack, one short email with what's waiting "
                           "in their bell that needs them. Each person can turn it off on their Notifications page."),
            "month_email_on": _("From the background worker, at the morning reminder's hour: money in and out last month, what was "
                                "saved, and where most of it went. Each person can turn it off on their Notifications page."),
            "month_files_most": _("PDFs and Excel sheets a person picks to come with that email, under “How your files look”. 0: nobody gets files."),
            "safety_email_on": _("From the background worker, a day after the money one: new devices, wrong passwords and PINs, downloads and changes "
                                 "to the account. Each person can turn it off on their Notifications page."),
            "sheet_check_months": _("In the bell, when nobody has looked at it for that long, even if nothing changed. For people who have written on it or printed it."),
            "practice_remind_days": _("In the bell of the person who sent it, with a button to send it again. Once for each one sent."),
            "zakat_days": _("In the bell, for people who set their zakat day on the Zakat page — e.g. 30, 7, 1. The day itself always comes."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in NOTIFY_FIELDS:            # each always has a value: no "*" or "(optional)"
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean(self):
        return _keep_saved(self, ("month_files_most", "notify_due_days", "notify_keep_days", "notify_poll", "digest_hour", "sheet_check_months", "practice_remind_days", "household_send_days", "promise_eve_days", "on_time_days", "room_days", "balance_check_days", "pay_day_days", "pay_month_days", "agree_days", "warranty_days", "big_cost_days", "samity_run_days", "lent_days", "year_page_days"))


class CardUseSettingsForm(forms.ModelForm):
    """Healthy credit card use (apps/cards): the level for cards that don't set their own, and how early the reminder
    to pay some before the bill day comes."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = CARD_USE_FIELDS
        help_texts = {
            "card_use_target": _("Of a card's limit, owed on its bill day. 30% is the usual advice; 10% is excellent. A card can set its own when it's edited."),
            "card_use_days": _("By email and in the bell, with how much to pay. The card's dashboard shows it earlier too."),
            "card_dispute_days": _("When someone notes on a charge that they told the bank it's wrong: asked about again this often until it's settled. A refund that's late, too."),
            "refund_days": _("Filled in as the day it should come, when someone writes down a refund or cashback they're waiting for. They can change it."),
            "card_rate_cap": _("25% (paragraph 7c). A card, or interest on a bill, over it is pointed out. 0: don't check."),
            "card_cash_cap": _("50% (paragraph 6g). A card set to more is pointed out. 0: don't check."),
            "card_credit_cap": _("10% (paragraph 6h). A card with more of your own money on it than this is pointed out. 0: don't check."),
            "card_answer_days": _("30 (paragraph 10g). After them, the letter to Bangladesh Bank is offered. 0: not counted."),
            "card_dormant_months": _("12 months (paragraph 16e). People are told two months before."),
            "mfs_day_limit": _("From cards and banks into a wallet, and the same out of it. People are only warned. A wallet can have its own. 0: no limit."),
            "mfs_month_limit": _("In a calendar month, each way. 0: no limit."),
            "mfs_link_limit": _("Bangladesh Bank, May 2026: a card just added to a wallet sends up to ৳500 until 24 hours have passed. People are only warned."),
            "mfs_link_hours": _("Then the usual limits. 0: nothing is said about newly linked cards."),
            "offer_end_days": _("A free or cheaper charge someone has saved with its dates: a word on the day it starts, and this many days before its last. Card offers at shops are told of as long before they end. 0: on the last day itself."),
            "split_days": _("Wallets take only so much a day. The pay plan can send ৳50,000 today and the rest tomorrow when that's cheaper than a merchant. Each person can change it on their plan. 1: never split."),
            "charge_check_day": _("A word when last month's charges wait to be checked against what the banks and wallets really took. 0: never."),
            "merchant_ask_days": _("Paid a merchant by card and nothing written after it? The app asks if the money came back, so the pay plan doesn't count on money that's already used. 0: never ask."),
            "merchant_ask_again": _("Days."),
            "promise_hour": _("“Back on 5 January”, with no time: this one is used."),
            "promise_wait": _("Minutes. 0: at that very time."),
            "promise_again": _("Hours. The merchant and the person are told again until the money is written down. 0: only once."),
            "promise_most": _("The merchant gets an email (and an SMS or WhatsApp message, if that's on for them), the person an alert and an email. 0: nothing is sent."),
            "promise_before": _("Hours. Only the merchant gets it, and not when the time was set shortly before. 0: no word before."),
            "claim_link": _("A secret link in their emails and WhatsApp messages. There they say “I've given it” or ask for more time, without signing in. The person confirms it."),
            "claim_photo": _("Of the bank slip or the bKash screenshot, with “I've given it”. It's made smaller, and the place and phone in it are taken out."),
            "claim_photo_mb": _("MB."),
            "lower_cut": _("Percent. Each merchant's report card shows what a cut this much lower would have saved, with a message ready to send them."),
            "hold_most": _("Taka. For merchants without a limit of their own; each person sets those on the merchant's page. The app says so when a merchant holds more than this. 0: no limit."),
            "hold_near": _("Percent of the limit. 0: only when it's over."),
            "late_extra": _("Percent. Only for choosing who to use: the plan takes someone who keeps their word when they cost at most this much more. 0: always the cheapest."),
            "usual_days": _("Days. The pay plan can count what people usually buy on their cards: worked out from this many days."),
            "shop_near": _("Percent, of an amount the person set themselves. Going over it is always said. 0: only when it's over."),
            "emi_tell_days": _("When turning a card bill into EMI would cost less than moving it through merchants: one word, while there's time to call the bank. 0: never."),
            "emi_tell_least": _("A smaller saving isn't worth a call."),
            "emi_usual_rate": _("Used while someone hasn't saved their own bank's terms. A little on the high side, so the word is only given when it's safe. Not a flat rate."),
            "emi_usual_fee": _("% of the amount, VAT counted in. Used together with the usual rate."),
            "bank_holidays": _("Besides Fridays, Saturdays and the national days, which the app knows. One a line: 2027-03-08 to 2027-03-12 Eid-ul-Fitr. "
                               "Bangladesh Bank publishes the next year's list each November; the Eids can move by a day with the moon."),
            "card_waive_days": _("For a card whose bank skips the annual fee after enough use: a reminder on each of these days before "
                                 "the fee bill while it's short — e.g. 60, 30, 14, 7, 3. Empty: no reminders. The good news when "
                                 "the target is reached always comes."),
            "card_waive_pace": _("Before those days: one word a month when a card is well behind an even pace."),
            "merchant_mail_days": _("A merchant with an email gets a polite reminder on each of these days before the money they hold is "
                                    "needed (the pay-by date of the card bill it's on) — e.g. 2, 1. You get a copy, and your own "
                                    "warning on the same days. Empty: none before the day."),
            "merchant_mail_today": _("One more on the day the money is needed."),
            "merchant_mail_late": _("While it's late, until it's back."),
            "merchant_statement_day": _("Their statement as a PDF — every payment, what came back, what they still hold — "
                                        "to each merchant with an email who holds money or had something move that month. You get a copy."),
        }
        widgets = {"card_rate_cap": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100, "step": "0.01", "inputmode": "decimal"}),
                   "card_cash_cap": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100, "step": 1, "inputmode": "numeric"}),
                   "card_credit_cap": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100, "step": 1, "inputmode": "numeric"}),
                   "refund_days": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 90, "step": 1, "inputmode": "numeric"}),
                   "card_answer_days": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 180, "step": 1, "inputmode": "numeric"}),
                   "mfs_day_limit": forms.NumberInput(attrs={"class": "form-input", "min": 0, "step": 1000, "inputmode": "numeric"}),
                   "mfs_month_limit": forms.NumberInput(attrs={"class": "form-input", "min": 0, "step": 1000, "inputmode": "numeric"}),
                   "mfs_link_limit": forms.NumberInput(attrs={"class": "form-input", "min": 0, "step": 100, "inputmode": "numeric"}),
                   "mfs_link_hours": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 720, "step": 1, "inputmode": "numeric"}),
                   "offer_end_days": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 14, "step": 1, "inputmode": "numeric"}),
                   "split_days": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 7, "step": 1, "inputmode": "numeric"}),
                   "charge_check_day": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 28, "step": 1, "inputmode": "numeric"}),
                   "merchant_ask_days": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 60, "step": 1, "inputmode": "numeric"}),
                   "merchant_ask_again": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 60, "step": 1, "inputmode": "numeric"}),
                   "promise_wait": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 1440, "step": 5, "inputmode": "numeric"}),
                   "promise_again": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 336, "step": 1, "inputmode": "numeric"}),
                   "promise_most": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 20, "step": 1, "inputmode": "numeric"}),
                   "promise_before": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 72, "step": 1, "inputmode": "numeric"}),
                   "claim_photo_mb": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 25, "step": 1, "inputmode": "numeric"}),
                   "lower_cut": forms.NumberInput(attrs={"class": "form-input", "min": "0.05", "max": 5, "step": "0.05", "inputmode": "decimal"}),
                   "hold_most": forms.NumberInput(attrs={"class": "form-input", "min": 0, "step": 1000, "inputmode": "numeric"}),
                   "hold_near": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100, "step": 1, "inputmode": "numeric"}),
                   "late_extra": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 10, "step": "0.05", "inputmode": "decimal"}),
                   "usual_days": forms.NumberInput(attrs={"class": "form-input", "min": 30, "max": 365, "step": 1, "inputmode": "numeric"}),
                   "shop_near": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100, "step": 1, "inputmode": "numeric"}),
                   "emi_tell_days": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 30, "step": 1, "inputmode": "numeric"}),
                   "emi_tell_least": forms.NumberInput(attrs={"class": "form-input", "min": 0, "step": 100, "inputmode": "numeric"}),
                   "emi_usual_rate": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 60, "step": "0.01", "inputmode": "decimal"}),
                   "emi_usual_fee": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 20, "step": "0.01", "inputmode": "decimal"}),
                   "bank_holidays": forms.Textarea(attrs={"class": "form-input sv-days", "rows": 11, "spellcheck": "false"}),
                   "card_use_target": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 100, "step": 1, "inputmode": "numeric"}),
                   "card_waive_days": forms.TextInput(attrs={"class": "form-input", "inputmode": "numeric", "placeholder": "60, 30, 14, 7, 3"}),
                   "merchant_mail_days": forms.TextInput(attrs={"class": "form-input", "inputmode": "numeric", "placeholder": "2, 1"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in CARD_USE_FIELDS:
            self.fields[name].hide_optional = True
            self.fields[name].required = False
        for name in ("card_use_target", "card_rate_cap", "card_cash_cap", "card_credit_cap", "emi_usual_rate", "emi_usual_fee"):
            self.fields[name].percent = True
        for name in ("mfs_day_limit", "mfs_month_limit", "mfs_link_limit", "emi_tell_least"):
            self.fields[name].taka = True

    def clean_bank_holidays(self):
        """In order, one line each. A page from before it was added sends none: the saved list stays."""
        from apps.cards.bankdays import tidy

        if self.add_prefix("bank_holidays") not in self.data:
            return self.instance.bank_holidays
        return tidy(self.cleaned_data.get("bank_holidays") or "")

    def clean_card_waive_days(self):
        """Tidied: "60,30, 14" → "60, 30, 14" (largest first)."""
        from .models import day_list, validate_days

        value = self.cleaned_data.get("card_waive_days") or ""
        validate_days(value)                      # a clear message for "60, abc" or 400
        return ", ".join(str(d) for d in day_list(value))

    def clean_merchant_mail_days(self):
        from .models import day_list, validate_days

        value = self.cleaned_data.get("merchant_mail_days") or ""
        validate_days(value)
        return ", ".join(str(d) for d in day_list(value))

    def clean(self):
        return _keep_saved(self, ("card_use_target", "card_use_days", "card_dispute_days", "refund_days", "merchant_mail_late", "merchant_statement_day",
                                  "card_rate_cap", "card_cash_cap", "card_credit_cap", "card_answer_days", "card_dormant_months", "mfs_day_limit", "mfs_month_limit",
                                  "mfs_link_limit", "mfs_link_hours", "offer_end_days", "split_days", "charge_check_day", "emi_tell_days", "emi_tell_least", "emi_usual_rate", "emi_usual_fee", "merchant_ask_days", "merchant_ask_again", "promise_hour", "promise_wait", "promise_again", "promise_most", "promise_before", "claim_photo_mb", "late_extra", "lower_cut", "hold_most", "hold_near", "usual_days", "shop_near"))


class StatusApiForm(forms.ModelForm):
    """The server status API (apps/core/server_status.py): on or off, which addresses may ask, and whether /api/health/
    is open to an uptime monitor."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = STATUS_FIELDS
        widgets = {"status_ips": forms.TextInput(attrs={"placeholder": "203.0.113.7, 198.51.100.0/24", "spellcheck": "false", "autocomplete": "off"})}
        help_texts = {
            "status_rate": _("Per minute. More than this and the caller is asked to wait (429)."),
            "status_disk_warn": _("Shown on this page, in the API's warnings and to admins in the bell."),
            "status_memory_warn": _("A small server often runs close to full. Lower this to be told sooner."),
            "status_cert_warn": _("Of its whole life. It renews by itself at about half, so less than this means the renewing has stopped."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in STATUS_FIELDS:
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean(self):
        return _keep_saved(self, ("status_rate", "status_disk_warn", "status_memory_warn", "status_cert_warn"))

    def clean_status_ips(self):
        from apps.core.server_status import parse_ips

        text = (self.cleaned_data.get("status_ips") or "").strip()
        try:
            nets = parse_ips(text)
        except ValueError:
            raise forms.ValidationError(_("That isn't a list of IP addresses. Write them like 203.0.113.7, or 198.51.100.0/24 for a range."))
        return ", ".join(str(n) if n.num_addresses > 1 else str(n.network_address) for n in nets)


TRIAL_FIELDS = ("trial_day", "trial_hour", "trial_tell")


class TrialForm(forms.ModelForm):
    """The weekly trial of the newest backup (apps/core/backup_trial.py): which day, what time."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = TRIAL_FIELDS
        help_texts = {"trial_hour": _("Best when nobody uses the app: it keeps the server busy for a minute or two."),
                      "trial_tell": _("If something is wrong, you're always told, in the bell.")}

    def __init__(self, *args, **kwargs):
        from django.utils.dates import WEEKDAYS

        super().__init__(*args, **kwargs)
        self.fields["trial_day"].choices = [("", _("Off: don't try backups"))] + sorted(WEEKDAYS.items())
        for name in TRIAL_FIELDS:
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean(self):
        return _keep_saved(self, ("trial_hour",))


DOOR_FIELDS = ("door_tries", "door_minutes")


class DoorForm(forms.ModelForm):
    """The server's own door, SSH (apps/core/door.py): how many wrong tries, and how long an address stays out."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = DOOR_FIELDS
        widgets = {"door_tries": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 20, "step": 1, "inputmode": "numeric"}),
                   "door_minutes": forms.NumberInput(attrs={"class": "form-input", "min": 1, "max": 1440, "step": 1, "inputmode": "numeric"})}
        help_texts = {"door_tries": _("Tries in a short time, from one address. 0: only the server's own mild way."),
                      "door_minutes": _("Minutes. Then it may try again, and is shut out again.")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in DOOR_FIELDS:
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean(self):
        return _keep_saved(self, DOOR_FIELDS)


# ── Admin: people who use this app ────────────────────────────────────────
def dashboard_choices():
    from apps.business.core.models import Dashboard

    return [(d.code, d.display_name) for d in Dashboard.objects.filter(is_active=True).order_by("order", "name")]


class UserAdminForm(forms.ModelForm):
    """An admin adding or editing a person: who they are, whether they're an
    admin, and which parts of the app (dashboards) they can open."""

    email = forms.EmailField(label=_("Email"), required=False, max_length=254)
    is_admin = forms.BooleanField(label=_("Admin"), required=False,
                                  help_text=_("Admins can open every part of the app, manage people and change security settings."))
    dashboards = forms.MultipleChoiceField(label=_("Can open"), required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = User
        fields = ("username", "first_name", "last_name", "email", "is_active")

    def __init__(self, *args, editor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.editor = editor
        self.fields["dashboards"].choices = dashboard_choices()
        self.fields["is_active"].help_text = _("Untick to stop this person signing in. Nothing they recorded is deleted.")
        if self.instance.pk:
            self.fields["is_admin"].initial = self.instance.is_superuser
            self.fields["dashboards"].initial = list(self.instance.dashboard_access.values_list("dashboard__code", flat=True))
            if editor is not None and editor.pk == self.instance.pk:   # you can't lock yourself out
                for name in ("is_admin", "is_active"):
                    self.fields[name].disabled = True
                    self.fields[name].help_text = _("You can't change this for your own account.")
        else:
            self.fields["dashboards"].initial = [c for c, _label in self.fields["dashboards"].choices if c == "personal"]

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("That username is taken."))
        return username

    def clean_email(self):
        email = self.cleaned_data.get("email", "").strip()
        if email and email_taken(email, exclude=self.instance if self.instance.pk else None):
            raise forms.ValidationError(_("Another account already uses this email."))
        return email

    def save_access(self, user, granted_by):
        from apps.business.core.models import Dashboard, UserDashboardAccess

        chosen = set(self.cleaned_data.get("dashboards") or [])
        for dash in Dashboard.objects.filter(is_active=True):
            if dash.code in chosen:
                UserDashboardAccess.objects.get_or_create(user=user, dashboard=dash, defaults={"granted_by": granted_by})
            else:
                UserDashboardAccess.objects.filter(user=user, dashboard=dash).delete()
        if not UserDashboardAccess.objects.filter(user=user, is_default=True).exists():
            first = UserDashboardAccess.objects.filter(user=user).order_by("dashboard__order").first()
            if first:
                first.is_default = True
                first.save(update_fields=["is_default"])

    def save(self, commit=True):
        user = super().save(commit=False)
        if "is_admin" in self.changed_data or not user.pk:
            user.is_superuser = user.is_staff = bool(self.cleaned_data.get("is_admin"))
        if commit:
            user.save()
        return user


class UserCreateForm(UserAdminForm):
    PASSWORD_SET = "set"
    PASSWORD_EMAIL = "email"
    password_mode = forms.ChoiceField(
        label=_("Password"), widget=forms.RadioSelect, initial=PASSWORD_SET,
        choices=[(PASSWORD_SET, _("I'll set it now")), (PASSWORD_EMAIL, _("Email them a link to choose their own"))],
    )
    password1 = forms.CharField(label=_("New password"), required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))
    password2 = forms.CharField(label=_("New password again"), required=False, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}))

    def clean(self):
        data = super().clean()
        if data.get("password_mode") == self.PASSWORD_EMAIL:
            if not data.get("email"):
                self.add_error("email", _("Needed to email the link."))
        else:
            p1, p2 = data.get("password1"), data.get("password2")
            if not p1:
                self.add_error("password1", _("Type a password, or choose to email a link."))
            elif p1 != p2:
                self.add_error("password2", _("The two passwords don't match."))
            else:
                from django.contrib.auth import password_validation

                try:
                    password_validation.validate_password(p1, User(username=data.get("username", ""), email=data.get("email", "")))
                except forms.ValidationError as e:
                    self.add_error("password1", e)
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        if self.cleaned_data.get("password_mode") == self.PASSWORD_EMAIL:
            user.set_unusable_password()
        else:
            user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
        return user


class LimitsForm(forms.ModelForm):
    """Limits against misuse (core/ratelimit.py): signing in, new accounts, password resets, pages, emails by button."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = LIMIT_FIELDS
        widgets = {"limit_skip_ips": forms.TextInput(attrs={"placeholder": "203.0.113.7, 198.51.100.0/24", "spellcheck": "false", "autocomplete": "off"}),
                   "limit_block_ips": forms.Textarea(attrs={"rows": 3, "placeholder": "203.0.113.7\n198.51.100.0/24",
                                                            "spellcheck": "false", "autocomplete": "off"})}
        help_texts = {
            "limit_login_minutes": _("Each wrong password starts the pause again. The account's owner gets an email when it happens."),
            "limit_two_step": _("Then the sign-in starts again from the password. After three such rounds the account pauses too."),
            "limit_pin": _("The quick lock on a phone. After that many, that device signs in with the password again."),
            "limit_code_mail": _("Two-step codes sent by email. After that many, the newest one or a recovery code still works."),
            "limit_reset_place": _("However many addresses are typed — so the form can't fill many inboxes."),
            "limit_visitor": _("Only for pages opened without signing in: the sign-in page, a shared link. More than this and they're asked to wait a minute."),
            "limit_person": _("A runaway script or a stuck page. Admins are never limited. Usually no limit."),
            "limit_missing": _("Robots try hundreds of addresses that don't exist here (/wp-admin, /.env…). Signed-in people never count."),
            "limit_mail": _("Buttons like “Email a reminder now” or “Email the statement”, for one person. The timed emails don't count."),
            "limit_skip_ips": _("Pages and shut-outs only — wrong passwords always count. Your home or office address, if it never changes."),
            "limit_block_after": _("A robot that comes back again and again. The list above then shows it with a “Block for good” button, and you get a note in the bell."),
            "limit_block_ips": _("One address or range a line. They can't open any page here until you take them off. Never blocks the address you're using now."),
        }

    def __init__(self, *args, request=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        from apps.core import ratelimit

        s = self.instance                    # a block whose 30 days are over isn't shown as blocked
        self.initial["limit_block_ips"] = "\n".join(ratelimit.lines_now(s.limit_block_ips, s.limit_block_until))
        for name in LIMIT_FIELDS:
            self.fields[name].hide_optional = True
            self.fields[name].required = False

    def clean_limit_block_ips(self):
        from apps.core import ratelimit

        text = self.cleaned_data.get("limit_block_ips") or ""
        try:
            nets = ratelimit.block_list(text, strict=True)
        except ValueError as e:
            raise forms.ValidationError(_("“%(part)s” isn't an IP address. Write one a line, like 203.0.113.7, or 198.51.100.0/24 for a range.")
                                        % {"part": str(e)})
        mine = ratelimit.client_ip(self.request) if self.request is not None else ""
        if mine and ratelimit.in_list(mine, nets):
            raise forms.ValidationError(_("That would block you too: you're using %(ip)s now. Take it off the list.") % {"ip": mine})
        return "\n".join(nets)

    def clean_limit_skip_ips(self):
        from apps.core.server_status import parse_ips

        text = (self.cleaned_data.get("limit_skip_ips") or "").strip()
        try:
            nets = parse_ips(text)
        except ValueError:
            raise forms.ValidationError(_("That isn't a list of IP addresses. Write them like 203.0.113.7, or 198.51.100.0/24 for a range."))
        return ", ".join(str(n) if n.num_addresses > 1 else str(n.network_address) for n in nets)

    def clean(self):
        return _keep_saved(self, [n for n in LIMIT_FIELDS if n not in ("limit_skip_ips", "limit_block_ips")])


class _KeyedForm(forms.ModelForm):
    """Settings with a key that's never shown again: empty keeps the saved one. `SECRET`: its field on ServerSettings."""
    SECRET = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.has_secret = bool(getattr(self.instance, self.SECRET))
        for f in self.fields.values():
            f.required, f.hide_optional = False, True
        if self.has_secret:
            self.fields["secret"].help_text = _("Saved. Leave it empty to use the saved one.")

    def lock_secret(self, obj):
        from apps.core import mailer

        if self.cleaned_data.get("secret"):
            setattr(obj, self.SECRET, mailer.lock(self.cleaned_data["secret"]))
        return obj


def _secret(label):
    return forms.CharField(label=label, strip=True, max_length=1000, widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off", "data-lpignore": "true"}))


class SmsForm(_KeyedForm):
    """The SMS gateway (core/texting.py). Saved while it's off too, so it can be tried first."""
    SECRET = "sms_key"
    secret = _secret(_("API key"))

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = SMS_FIELDS
        help_texts = {
            "sms_on": _("Merchants set to SMS get their reminders on the same days as the email. Each message costs money at the SMS company."),
            "sms_sender": _("The approved name or number the message comes from. Empty: the company's own."),
            "sms_url": _("From the company's API page. Use the https one if there is one: the key travels with it."),
            "sms_fields": _("One a line, as on the company's API page: their name = what goes there. {key}, {sender}, {to} (8801…), {local} (01…) and {text} are filled in."),
            "sms_good": _("Words in the answer when a message was taken, e.g. \"success\". Empty: any normal answer counts."),
        }
        widgets = {"sms_fields": forms.Textarea(attrs={"class": "form-input sv-days", "rows": 5, "spellcheck": "false"}),
                   "sms_url": forms.URLInput(attrs={"placeholder": "https://…", "autocomplete": "off"}),
                   "sms_sender": forms.TextInput(attrs={"autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["sms_gateway"].widget.attrs["x-model"] = "gw"
        for name in ("sms_url", "sms_way", "sms_fields", "sms_good"):
            self.fields[name].show_when = "gw === 'custom'"

    def clean_sms_fields(self):
        from apps.core.texting import read_fields

        try:
            rows = read_fields(self.cleaned_data.get("sms_fields"))
        except ValueError as exc:
            raise forms.ValidationError(_("This line can't be read: “%(t)s”. Write it like number={to}.") % {"t": str(exc)[:60]}) from None
        return "\n".join(f"{n}={v}" for n, v in rows)

    def clean(self):
        data = _keep_saved(self, ("sms_gateway", "sms_way"))
        if data.get("sms_on"):
            _check_ways(self, "sms", "sms_on")
        return data


class WhatsAppForm(_KeyedForm):
    """Meta's WhatsApp Cloud API (core/texting.py)."""
    SECRET = "wa_token"
    secret = _secret(_("Access token"))

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = WA_FIELDS
        help_texts = {
            "wa_on": _("Merchants set to WhatsApp get their reminders on the same days as the email. Meta charges for each."),
            "wa_phone_id": _("A long number on Meta's API Setup page. Not the phone number itself."),
            "wa_template": _("Exactly as at Meta, e.g. money_needed."),
            "wa_lang": _("The code it was approved in: bn, en or en_US."),
            "wa_version": _("Leave it, unless Meta says this one is ending."),
        }
        widgets = {"wa_phone_id": forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "off"}),
                   "wa_template": forms.TextInput(attrs={"spellcheck": "false", "autocomplete": "off", "placeholder": "money_needed"}),
                   "wa_lang": forms.TextInput(attrs={"spellcheck": "false"}), "wa_version": forms.TextInput(attrs={"spellcheck": "false"})}

    def clean_wa_phone_id(self):
        value = (self.cleaned_data.get("wa_phone_id") or "").strip()
        if value and not value.isdigit():
            raise forms.ValidationError(_("It's only digits. Copy the “Phone number ID”, not the phone number."))
        return value

    def clean_wa_template(self):
        value = (self.cleaned_data.get("wa_template") or "").strip()
        if value and not re.fullmatch(r"[a-z0-9_]+", value):
            raise forms.ValidationError(_("Template names have only small letters, digits and _."))
        return value

    def clean_wa_lang(self):
        value = (self.cleaned_data.get("wa_lang") or "").strip()
        if value and not re.fullmatch(r"[a-z]{2,3}(_[A-Z]{2})?", value):
            raise forms.ValidationError(_("Write it like bn or en_US."))
        return value

    def clean_wa_version(self):
        from apps.core.texting import VERSION

        value = (self.cleaned_data.get("wa_version") or "").strip()
        if value and not VERSION.match(value):
            raise forms.ValidationError(_("Write it like v26.0."))
        return value

    def clean(self):
        data = _keep_saved(self, ("wa_lang", "wa_version"))
        if data.get("wa_on"):
            _check_ways(self, "whatsapp", "wa_on")
        return data


def _check_ways(form, via, switch):
    """It can't be turned on while something it needs is missing."""
    import copy

    from apps.core import mailer, texting

    s = copy.copy(form.instance)
    for k, v in form.cleaned_data.items():
        if k != "secret":
            setattr(s, k, v)
    if form.cleaned_data.get("secret"):
        setattr(s, form.SECRET, mailer.lock(form.cleaned_data["secret"]))
    lacks = texting.missing(via, s)
    if lacks:
        form.add_error(switch, _("Before turning it on, fill in %(what)s.") % {"what": ", ".join(lacks)})


class TextLimitForm(forms.ModelForm):
    """The most messages a month, and the SMS's language."""

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = TEXT_FIELDS
        help_texts = {"text_month_max": _("SMS and WhatsApp together, tries included, so a mistake can't run up a bill. 0: no limit."),
                      "text_lang": _("70 letters of Bangla are paid as one SMS, or 160 of English: English is often half the price.")}
        widgets = {"text_month_max": forms.NumberInput(attrs={"class": "form-input", "min": 0, "max": 100000, "step": 1, "inputmode": "numeric"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for f in self.fields.values():
            f.required, f.hide_optional = False, True

    def clean(self):
        return _keep_saved(self, TEXT_FIELDS)


class DriveForm(forms.ModelForm):
    """The Google client that lets backups go to an admin's Drive (core/drive.py). The secret is never shown again."""

    secret = forms.CharField(label=_("Client secret"), strip=True, max_length=200,
                             widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"}))

    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = ("drive_client_id",)
        widgets = {"drive_client_id": forms.TextInput(attrs={"placeholder": "1234-abc.apps.googleusercontent.com", "spellcheck": "false", "autocomplete": "off"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["drive_client_id"].required = True
        if self.instance.drive_client_secret:
            self.fields["secret"].required = False
            self.fields["secret"].help_text = _("Saved. Leave it empty to use the saved one.")

    def clean_drive_client_id(self):
        value = self.cleaned_data["drive_client_id"].strip()
        if not value.endswith(".apps.googleusercontent.com"):
            raise forms.ValidationError(_("A client ID ends with .apps.googleusercontent.com. Copy it from the client you made."))
        return value


class DriveKeepForm(forms.ModelForm):
    class Meta:
        from .models import ServerSettings

        model = ServerSettings
        fields = ("drive_on", "drive_keep")
        help_texts = {
            "drive_on": _("The weekly and the regular backup each go there when they're made, locked with your backup password if you set one."),
            "drive_keep": _("Of each kind (weekly and regular). The oldest are deleted from Drive as new ones come; nothing else in your Drive is touched."),
        }


class BackupLockForm(forms.Form):
    """A password for the emailed backups (core/backup_lock.py). Never shown again; typed twice."""

    password = forms.CharField(label=_("Backup password"), strip=False, min_length=8,
                               widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
                               help_text=_("At least 8 characters. Write it down somewhere safe: without it, the emailed backups can't be opened."))
    again = forms.CharField(label=_("Type it again"), strip=False,
                            widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}))

    def clean(self):
        data = super().clean()
        if data.get("password") and data.get("again") is not None and data["password"] != data["again"]:
            self.add_error("again", _("The two don't match."))
        return data
