from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext_lazy as _, pgettext_lazy

from apps.core.receipts import RECEIPT_VALIDATORS, personal_receipt_path


class ThemeMode(models.TextChoices):
    LIGHT = "light", "Light"
    DARK = "dark", "Dark"


class AccentTheme(models.TextChoices):
    TEAL = "teal", "Ledger Teal"
    INDIGO = "indigo", "Indigo Classic"
    SLATE = "slate", "Slate Mono"


class BackgroundTheme(models.TextChoices):
    """Page and card tint. Each has a matching tinted dark variant in app.css."""

    PAPER = "paper", _("Warm Paper")
    WHITE = "white", _("Clean White")
    NOTEPAD = "notepad", _("Notepad Yellow")
    HONEYDEW = "honeydew", _("Honeydew Green")
    SKY = "sky", _("Sky Mist")
    BLUSH = "blush", _("Rose Blush")
    LAVENDER = "lavender", _("Lavender")


class ViewMode(models.TextChoices):
    """How the app is laid out on a phone. "auto" gives the app layout when
    FinTrack is opened from its home-screen icon, and the website layout in a
    browser tab."""

    AUTO = "auto", _("Automatic")
    APP = "app", _("App view")
    WEB = "web", _("Website view")


class Language(models.TextChoices):
    ENGLISH = "en", "English"
    BENGALI = "bn", "বাংলা"


class UserProfile(models.Model):
    """Per-user display preferences: theme mode, accent, background, language and phone layout.

    Created automatically for every user via the post_save signal below, so
    callers can always assume ``request.user.profile`` exists once the user
    is authenticated.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="profile"
    )
    theme_mode = models.CharField(
        max_length=10, choices=ThemeMode.choices, default=ThemeMode.LIGHT
    )
    accent = models.CharField(
        max_length=10, choices=AccentTheme.choices, default=AccentTheme.TEAL
    )
    background = models.CharField(
        max_length=10, choices=BackgroundTheme.choices, default=BackgroundTheme.PAPER
    )
    language = models.CharField(
        max_length=5, choices=Language.choices, default=Language.ENGLISH
    )
    view_mode = models.CharField(
        max_length=5, choices=ViewMode.choices, default=ViewMode.AUTO
    )
    # The language of downloaded files, as last picked in a Download menu (core/filelang.py); "": the app's own.
    file_lang = models.CharField(max_length=2, choices=Language.choices, blank=True, default="", editable=False)
    phone = models.CharField(_("Phone"), max_length=20, blank=True, default="")
    # Morning email of money that's late or due soon (apps/overview/reminders.py).
    money_reminders = models.BooleanField(_("Morning money reminders"), default=False)
    reminders_sent_on = models.DateField(null=True, blank=True, editable=False)
    # Credit card warnings by email (apps/cards/alerts.py): on the first page opened each day, only when something new.
    card_alerts = models.BooleanField(_("Credit card warnings by email"), default=True)
    card_alerts_checked_on = models.DateField(null=True, blank=True, editable=False)
    card_alerts_sent = models.JSONField(default=dict, blank=True, editable=False)   # {warning key: day emailed}
    card_plan = models.JSONField(default=dict, blank=True, editable=False)          # pay plan: {"monthly": own money a month, "months": {"2027-01": amount}}
    # Paying everyone back (apps/overview/pay_back.py): {"monthly": "5000.00", "order": "date" | "interest" | "small", "shops": true,
    # "cards": true, "payday": true, "review": true, "told": {"creditor:5": [the day before, the day told, "yes" | "wants"]},
    # "months": {"2026-12": {"meant", "owed", "clear", "with"}} (pay_back_months.py),
    # "extra": the split of extra money you decided on: {"amount", "in", "keep", "save", "mine", "sooner", "saves", "since", "parts": [[kind, id, amount]]}
    # (extra_money.py), "no_income": {"living": "12000", "pick": {"bill:3": "must" | "wait"}} (no_income.py)}
    pay_back = models.JSONField(default=dict, blank=True, editable=False)
    # The month in short by email (apps/cards/summary.py), early each month — its own switch, apart from the warnings.
    card_summary_email = models.BooleanField(_("Monthly card summary by email"), default=True)
    # Purchases the app thought were monthly subscriptions, and you said aren't: ["<card id>:<note words>"]
    card_not_repeats = models.JSONField(default=list, blank=True, editable=False)
    # What a long press on the installed app's icon offers, in order (apps/core/launcher.py); empty = the usual ones.
    app_shortcuts = models.JSONField(_("App icon shortcuts"), default=list, blank=True)
    # The pages in the bar on top of a part of the app, where they chose their own (core/page_bar.py): {"cards": ["card_list", …]}
    page_bars = models.JSONField(_("Your bars"), default=dict, blank=True)
    notify_off = models.JSONField(_("Notifications turned off"), default=list, blank=True)   # [Kind] this person doesn't want
    # A short email in the morning when something in the bell needs this person and they haven't seen it
    # (apps/notifications/digest.py, from the worker). digest_sent_at: the last one, so the same news isn't sent twice.
    notify_email = models.BooleanField(_("Email me in the morning when something needs me"), default=True)
    digest_sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    # On the phone with the app closed (notifications/push.py): only what needs me, or everything; the text on the lock screen or not.
    push_everything = models.BooleanField(_("Push everything, not only what needs me"), default=False)
    push_details = models.BooleanField(_("Show what it's about on the lock screen"), default=True)
    # Your money last month, by email in the first days of the next one (overview/month_mail.py), from the worker.
    month_email = models.BooleanField(_("Email me how each month went"), default=True)
    # Home suggests two-step sign-in until it's on; "Not now" hides that for a month (accounts/twofactor.py).
    two_step_later = models.DateField(null=True, blank=True, editable=False)
    # ••• instead of amounts (static/js/amounts.js): the eye button hides and shows them; ticked, they're hidden each time the app opens.
    hide_amounts = models.BooleanField(_("Hide amounts each time I open the app"), default=False)
    hide_amounts_out = models.BooleanField(_("Hide amounts in emails and notifications too"), default=False)        # core/masking.py
    # The last page they opened by hand, kept to the hour (signins.mark_used): a trusted person may only look when this is old (trusted.py).
    used_at = models.DateTimeField(null=True, blank=True, editable=False)
    month_email_sent = models.CharField(max_length=7, blank=True, default="", editable=False)     # the last month emailed: "2026-12"
    # The files that come with that email (core/monthly_files.py): {"expenses": "pdf", "lang": "bn"}; a wallet's or a card's is on it.
    month_files = models.JSONField(default=dict, blank=True, editable=False)
    # The account's month: new devices, wrong tries, copies of the data (accounts/safety_mail.py), from the worker.
    safety_email = models.BooleanField(_("Email me a short security summary each month"), default=True)
    safety_email_sent = models.CharField(max_length=7, blank=True, default="", editable=False)

    def __str__(self):
        return f"Preferences for {self.user.username}"


class TwoFactorPolicy(models.TextChoices):
    OPTIONAL = "optional", _("Optional — each person decides")
    ADMINS = "admins", _("Required for admins")
    EVERYONE = "everyone", _("Required for everyone")


class TwoFactorMethod(models.TextChoices):
    APP = "app", _("Authenticator app")
    EMAIL = "email", _("Code by email")


TRUST_CHOICES = [(0, _("Never — ask every time")), (7, _("7 days")), (14, _("14 days")), (30, _("30 days")), (60, _("60 days")), (90, _("90 days"))]
ALERT_DAYS = [(1, _("1 day")), (3, _("3 days")), (7, _("7 days")), (14, _("14 days")), (30, _("30 days"))]
PIN_MINUTES = [(0, _("Every time")), (1, _("1 minute")), (5, _("5 minutes")), (15, _("15 minutes"))]
HISTORY_DAYS = [(90, _("3 months")), (180, _("6 months")), (365, _("1 year")), (730, _("2 years"))]
LOOK_DAYS = [(7, _("7 days")), (14, _("14 days")), (30, _("30 days")), (60, _("60 days")), (90, _("90 days"))]
CODE_MINUTES = [(5, _("5 minutes")), (10, _("10 minutes")), (15, _("15 minutes"))]


class SecuritySettings(models.Model):
    """Site-wide security choices, set by an admin. There is only one row."""

    two_factor = models.CharField(_("Two-step sign-in"), max_length=10, choices=TwoFactorPolicy.choices, default=TwoFactorPolicy.OPTIONAL)
    trust_days = models.PositiveSmallIntegerField(_("“Don't ask again on this device” lasts"), choices=TRUST_CHOICES, default=30)
    email_codes = models.BooleanField(_("Codes by email are allowed"), default=True,
                                      help_text=_("As the second step, or as a backup when the phone isn't there. Turned off, people who already chose email keep it until they switch to an app."))
    email_code_minutes = models.PositiveSmallIntegerField(_("A code by email works for"), choices=CODE_MINUTES, default=10)
    passkeys = models.BooleanField(_("Fingerprint or face sign-in is allowed"), default=True,
                                   help_text=_("Works only when the app is opened by a domain name, not an IP address. Turned off, passkeys people already made stop working until it's on again."))
    alert_days = models.PositiveSmallIntegerField(_("“This wasn't me” in an email works for"), choices=ALERT_DAYS, default=7)
    pin_minutes = models.PositiveSmallIntegerField(_("Before big actions, ask for the PIN again after"), choices=PIN_MINUTES, default=5,
                                                   help_text=_("Deleting a card, restoring a backup, downloading all the data… For people with a quick lock."))
    history_days = models.PositiveSmallIntegerField(_("Keep each person's security history for"), choices=HISTORY_DAYS, default=365)
    trusted_people = models.BooleanField(_("People may choose a trusted person"), default=True,
                                         help_text=_("Someone who can ask to look at their money if they can't use the app for a long time. Turned off, no such link opens until it's on again."))
    trusted_look_days = models.PositiveSmallIntegerField(_("Once it opens, a trusted person can look for"), choices=LOOK_DAYS, default=30)
    open_signup = models.BooleanField(_("Anyone can create an account"), default=True,
                                      help_text=_("Turn this off to add people yourself, from People & access."))
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        verbose_name = _("Security settings")
        verbose_name_plural = _("Security settings")

    def __str__(self):
        return "Security settings"

    @classmethod
    def saved(cls):
        """The row, asked once per page, or None while nothing was ever set."""
        from apps.core.once import once

        return once("security settings", lambda: cls.objects.filter(pk=1).first())

    @classmethod
    def load(cls):
        return cls.saved() or cls.objects.get_or_create(pk=1)[0]

    def requires_two_factor(self, user):
        if self.two_factor == TwoFactorPolicy.EVERYONE:
            return True
        return self.two_factor == TwoFactorPolicy.ADMINS and user.is_superuser


class MailSecurity(models.TextChoices):
    TLS = "tls", _("STARTTLS (usually port 587)")
    SSL = "ssl", _("SSL/TLS (usually port 465)")
    NONE = "none", _("None")


HOURS = [(h, f"{h:02d}:00") for h in range(24)]
PING_EVERY = [(1, _("1 minute")), (2, _("2 minutes")), (5, _("5 minutes")), (10, _("10 minutes")), (15, _("15 minutes")), (30, _("30 minutes"))]
AI_PROVIDERS = [
    ("groq", "Groq"),
    ("anthropic", "Claude (Anthropic)"),
    ("openai", "OpenAI"),
    ("openrouter", "OpenRouter"),
    ("custom", _("Another OpenAI-compatible service")),
]
AI_EFFORTS = [("low", _("Quick — fewest tokens")), ("medium", _("Normal")), ("high", _("Careful — more tokens"))]
STALE_CHOICES = [(3, _("3 minutes")), (5, _("5 minutes")), (10, _("10 minutes")), (15, _("15 minutes")), (30, _("30 minutes"))]
NOTIFY_DAYS = [(1, _("1 day")), (2, _("2 days")), (3, _("3 days")), (5, _("5 days")), (7, _("7 days"))]
NOTIFY_KEEP = [(14, _("2 weeks")), (30, _("1 month")), (60, _("2 months")), (90, _("3 months")), (180, _("6 months")), (365, _("1 year"))]
NOTIFY_POLL = [(0, _("Never — only when a page opens")), (30, _("Every 30 seconds")), (60, _("Every minute")),
               (120, _("Every 2 minutes")), (300, _("Every 5 minutes"))]
STATUS_RATES = [(10, _("10 a minute")), (30, _("30 a minute")), (60, _("60 a minute")), (120, _("120 a minute"))]
STATUS_WARN_PCT = [(70, "70%"), (80, "80%"), (85, "85%"), (90, "90%"), (95, "95%")]
STATUS_CERT_PCT = [(0, _("Never")), (10, "10%"), (25, "25%"), (33, "33%"), (45, "45%")]


def day_list(value):
    """"60, 30, 14" → [60, 30, 14]: the days, largest first, without repeats (1–365 each)."""
    out = set()
    for part in str(value or "").replace(";", ",").replace(" ", ",").split(","):
        if part.strip():
            n = int(part)                     # ValueError for anything else
            if not 1 <= n <= 365:
                raise ValueError(n)
            out.add(n)
    return sorted(out, reverse=True)


def validate_days(value):
    try:
        days = day_list(value)
    except ValueError:
        raise ValidationError(_("Type whole days from 1 to 365, separated by commas — e.g. 60, 30, 14, 7, 3."))
    if len(days) > 10:
        raise ValidationError(_("At most 10 reminders."))


MERCHANT_LATE = [(0, _("Never")), (1, _("Day")), (2, _("2 days")), (3, _("3 days")), (7, _("Week"))]
# Limits against misuse (apps/core/ratelimit.py) — the admin's, on the Email & background jobs page (#limits).
LOGIN_PAIR = [(3, "3"), (5, "5"), (10, "10"), (20, "20")]
LOGIN_ACCOUNT = [(10, "10"), (20, "20"), (50, "50"), (100, "100")]
LOGIN_PLACE = [(20, "20"), (50, "50"), (100, "100"), (200, "200")]
PAUSE_MINUTES = [(5, _("5 minutes")), (15, _("15 minutes")), (30, _("30 minutes")), (60, _("1 hour"))]
TWO_STEP_TRIES = [(3, "3"), (5, "5"), (10, "10")]
CODE_EMAILS_HOUR = [(3, "3"), (5, "5"), (10, "10"), (20, "20")]
SIGNUP_HOUR = [(1, "1"), (3, "3"), (5, "5"), (10, "10"), (20, "20")]
RESET_HOUR = [(1, "1"), (3, "3"), (5, "5"), (10, "10")]
RESET_PLACE_HOUR = [(5, "5"), (10, "10"), (20, "20"), (50, "50")]
VISITOR_PAGES = [(0, _("No limit")), (30, _("30 a minute")), (60, _("60 a minute")), (120, _("120 a minute")), (300, _("300 a minute"))]
PERSON_PAGES = [(0, _("No limit")), (120, _("120 a minute")), (300, _("300 a minute")), (600, _("600 a minute"))]
MISSING_PAGES = [(0, _("Never")), (10, _("10 in 10 minutes")), (20, _("20 in 10 minutes")), (50, _("50 in 10 minutes"))]
SHUT_OUT = [(10, _("10 minutes")), (30, _("30 minutes")), (60, _("1 hour")), (240, _("4 hours")), (1440, _("1 day"))]
MAIL_BY_HAND = [(5, _("5 an hour")), (10, _("10 an hour")), (20, _("20 an hour")), (50, _("50 an hour"))]
BLOCK_AFTER = [(0, _("Never offer")), (2, _("2 times in a week")), (3, _("3 times in a week")), (5, _("5 times in a week")),
               (10, _("10 times in a week"))]
STATEMENT_DAYS = [(0, pgettext_lazy("switch", "Off")), *[(d, str(d)) for d in range(1, 29)], (31, _("The last day of the month"))]
DISPUTE_DAYS = [(0, _("Never")), (7, _("7 days")), (14, _("14 days")), (15, _("15 days")), (30, _("30 days")), (45, _("45 days"))]
DORMANT_MONTHS = [(0, _("Never")), (6, _("6 months")), (12, _("12 months")), (24, _("24 months"))]
SMS_GATEWAYS = [("alpha", "Alpha SMS (sms.net.bd)"), ("custom", _("Another gateway"))]
SMS_WAYS = [("post", _("POST, as a form")), ("json", _("POST, as JSON")), ("get", _("GET, in the address"))]
# Bangladesh Bank's holidays for the banks in 2027 that move each year (SDAD Circular Letter 25, 29 November 2026). The fixed ones are
# in cards/bankdays.FIXED; the admin adds the next years.
BANK_HOLIDAYS = """2027-01-24 Shab-e-Barat
2027-03-07 Shab-e-Qadr
2027-03-08 to 2027-03-12 Eid-ul-Fitr
2027-05-15 to 2027-05-20 Eid-ul-Azha
2027-06-16 Ashura
2027-08-05 July Mass Uprising Day
2027-08-15 Eid-e-Milad-un-Nabi
2027-08-25 Janmashtami
2027-10-09 to 2027-10-10 Durga Puja
2027-11-07 National Revolution and Solidarity Day"""
CARD_USE_DAYS = [(1, _("1 day")), (2, _("2 days")), (3, _("3 days")), (5, _("5 days")), (7, _("7 days")), (10, _("10 days")), (14, _("14 days"))]


SHEET_CHECK = [(0, _("Never")), (6, _("After 6 months")), (12, _("After a year")), (24, _("After 2 years"))]
PRACTICE_WAIT = [(0, _("Never")), (3, _("After 3 days")), (7, _("After a week")), (14, _("After 2 weeks")), (30, _("After a month"))]


class ServerSettings(models.Model):
    """Site-wide email and background-job choices, set by an admin (Account → Email & background jobs). One row.
    SMTP left empty: the server's .env is used, as before (core/mailer.py). Background jobs start off: emails go
    out when pages open; on, Celery beat and a worker do it all (core/jobs.py)."""

    smtp_host = models.CharField(_("SMTP server"), max_length=200, blank=True)
    smtp_port = models.PositiveIntegerField(_("Port"), null=True, blank=True)
    smtp_security = models.CharField(_("Security"), max_length=4, choices=MailSecurity.choices, default=MailSecurity.TLS)
    smtp_user = models.CharField(_("Username"), max_length=254, blank=True)
    smtp_password = models.TextField(_("Password"), blank=True)          # encrypted: core.mailer.lock / unlock
    from_email = models.CharField(_("Send as"), max_length=254, blank=True)
    use_celery = models.BooleanField(_("Run emails and timed jobs in the background (Celery)"), default=False)
    card_alert_hour = models.PositiveSmallIntegerField(_("Credit card warnings"), choices=HOURS, default=8)
    remind_hour = models.PositiveSmallIntegerField(_("Morning money reminder"), choices=HOURS, default=7)
    summary_hour = models.PositiveSmallIntegerField(_("Farm's evening summary"), choices=HOURS, default=20)
    # Quiet hours: the worker holds timed emails until they end (core/jobs.py). From == until: never quiet.
    quiet_hours = models.BooleanField(_("Quiet hours"), default=True)
    quiet_from = models.PositiveSmallIntegerField(_("From"), choices=HOURS, default=23)
    quiet_to = models.PositiveSmallIntegerField(_("Until"), choices=HOURS, default=7)
    quiet_urgent = models.BooleanField(_("Let the last hour's dollar reminders through (1 h, 30 min, 15 min)"), default=True)
    quiet_tasks = models.BooleanField(_("Let task reminders through at the time they're set for"), default=True)
    quiet_promise = models.BooleanField(_("Let the word about a merchant's give-back time through, at the time they said"), default=True)
    # The weekly backup by email (core/backup_mail.py). No day: off.
    backup_day = models.PositiveSmallIntegerField(_("Day"), choices=sorted(WEEKDAYS.items()), null=True, blank=True)
    backup_hour = models.PositiveSmallIntegerField(_("Time"), choices=HOURS, default=9)
    backup_to = models.CharField(_("Also send to"), max_length=500, blank=True)       # addresses, besides the admins
    backup_keep = models.PositiveSmallIntegerField(_("Copies kept on the server"), default=4)
    backup_max_mb = models.PositiveSmallIntegerField(_("Largest file to attach (MB)"), default=18)
    backup_sent_at = models.DateTimeField(null=True, blank=True, editable=False)   # the last one emailed
    # The regular backup by email (core/backup_mail.py), besides the weekly one: every few hours — any number from 1 to
    # 720 — to the address(es) the admin gives. No hours: off. Each period counts from midnight, so 6 hours means
    # 00:00, 06:00, 12:00 and 18:00.
    backup_often_hours = models.PositiveSmallIntegerField(_("Every how many hours"), null=True, blank=True,
                                                          validators=[MinValueValidator(1), MaxValueValidator(720)])
    backup_often_to = models.CharField(_("Send to"), max_length=500, blank=True)
    backup_often_keep = models.PositiveSmallIntegerField(_("Copies kept on the server"), default=8,
                                                         validators=[MinValueValidator(1), MaxValueValidator(100)])
    backup_often_changes_only = models.BooleanField(_("Only when something has changed"), default=True)
    backup_often_quiet = models.BooleanField(_("Also during quiet hours"), default=False)
    backup_often_sent_at = models.DateTimeField(null=True, blank=True, editable=False)     # the last one emailed
    backup_often_checked_at = models.DateTimeField(null=True, blank=True, editable=False)  # the last look that went fine: sent, or nothing had changed
    backup_often_hash = models.CharField(max_length=64, blank=True, editable=False)        # what the records looked like then (backup_mail.fingerprint)
    backup_often_error = models.CharField(max_length=300, blank=True, editable=False)      # why the last one didn't go ("" when it did)
    # Once a week the newest backup is restored in an empty test place (core/backup_trial.py). No day: off.
    trial_day = models.PositiveSmallIntegerField(_("Try the newest backup every"), choices=sorted(WEEKDAYS.items()), null=True, blank=True, default=4)
    trial_hour = models.PositiveSmallIntegerField(_("Time"), choices=HOURS, default=5)
    trial_tell = models.BooleanField(_("Tell me when it went well too"), default=True)
    trial_result = models.JSONField(default=dict, blank=True, editable=False)
    # A second copy of each backup in Google Drive (core/drive.py). The secret and the key are encrypted like the SMTP password.
    drive_on = models.BooleanField(_("Copy each backup to Google Drive"), default=False)
    drive_client_id = models.CharField(_("Client ID"), max_length=200, blank=True)
    drive_client_secret = models.TextField(blank=True, editable=False)
    drive_token = models.TextField(blank=True, editable=False)
    drive_token_at = models.DateTimeField(null=True, blank=True, editable=False)
    drive_folder = models.CharField(max_length=200, blank=True, editable=False)            # the app's own folder there
    drive_keep = models.PositiveSmallIntegerField(_("Copies kept in Google Drive"), default=10,
                                                  validators=[MinValueValidator(1), MaxValueValidator(100)])
    drive_sent_at = models.DateTimeField(null=True, blank=True, editable=False)
    drive_size = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    drive_error = models.CharField(max_length=300, blank=True, editable=False)             # why the last copy didn't go ("" when it did)
    # The outside health check: the worker visits this address every few minutes (core/jobs.py).
    ping_url = models.URLField(_("Ping address"), max_length=500, blank=True)
    ping_every = models.PositiveSmallIntegerField(_("Ping every"), choices=PING_EVERY, default=1)
    stale_minutes = models.PositiveSmallIntegerField(_("Count the worker as stopped after"), choices=STALE_CHOICES, default=5)
    worker_seen_at = models.DateTimeField(null=True, blank=True, editable=False)   # the worker's last tick
    # The AI helper (core/ai.py): off until an admin turns it on. Any service: Groq, Claude, OpenAI, OpenRouter or another
    # that speaks OpenAI's API. The key is encrypted like the SMTP password, and kept for the service it was pasted for
    # (`ai_key_for`); without one, the server's .env (GROQ_API_KEY, ANTHROPIC_API_KEY…). The AI only explains — every
    # number comes from the app's own sums.
    ai_on = models.BooleanField(_("Turn on the AI helper"), default=False)
    ai_provider = models.CharField(_("AI service"), max_length=20, choices=AI_PROVIDERS, default="groq")
    ai_base_url = models.URLField(_("Service address"), max_length=300, blank=True)
    ai_key = models.TextField(_("API key"), blank=True)                  # encrypted: core.mailer.lock / unlock
    ai_key_for = models.CharField(max_length=20, blank=True, editable=False)  # the service the saved key belongs to
    ai_model = models.CharField(_("Model"), max_length=100, default="openai/gpt-oss-120b")
    ai_fallback_model = models.CharField(_("Backup model"), max_length=100, blank=True, default="openai/gpt-oss-20b")
    ai_models = models.JSONField(default=list, blank=True, editable=False)    # what the key can use, from the last test
    ai_effort = models.CharField(_("How hard it thinks"), max_length=8, choices=AI_EFFORTS, default="low")
    ai_max_tokens = models.PositiveIntegerField(_("Longest answer (tokens)"), default=1500)
    ai_month_tokens = models.PositiveIntegerField(_("Tokens a month, for everyone"), default=300000)
    ai_day_asks = models.PositiveSmallIntegerField(_("Questions a day, per person"), default=20)
    # ── Notifications (the bell): apps/notifications ──
    notify_on = models.BooleanField(_("Turn on notifications"), default=True)
    notify_due_days = models.PositiveSmallIntegerField(_("Warn about money due this many days ahead"), choices=NOTIFY_DAYS, default=3)
    promise_eve_days = models.PositiveSmallIntegerField(_("Remind you of a day you gave someone, this many days before"), default=1, validators=[MaxValueValidator(14)])
    on_time_days = models.PositiveSmallIntegerField(_("Days after a month's end a family member still pays on time"), default=10, validators=[MaxValueValidator(60)])
    balance_check_days = models.PositiveSmallIntegerField(_("Ask to check the balances after"), default=30, validators=[MaxValueValidator(365)])
    room_days = models.PositiveSmallIntegerField(_("When you lend or pay back, look this many days ahead"), default=14, validators=[MinValueValidator(1), MaxValueValidator(60)])
    household_send_days = models.PositiveSmallIntegerField(_("Say last month's household accounts are ready for"), default=7, validators=[MaxValueValidator(28)])
    pay_day_days = models.PositiveSmallIntegerField(_("When money comes in, say who to pay back for"), default=5, validators=[MaxValueValidator(28)])
    pay_month_days = models.PositiveSmallIntegerField(_("Say how last month went against someone's pay-back plan for"), default=7, validators=[MaxValueValidator(28)])
    agree_days = models.PositiveSmallIntegerField(_("Ask if someone agreed to a new day, this many days after"), default=3, validators=[MaxValueValidator(60)])
    warranty_days = models.PositiveSmallIntegerField(_("Say that a warranty ends, this many days before"), default=30, validators=[MaxValueValidator(180)])
    big_cost_days = models.PositiveSmallIntegerField(_("Say that a big cost is near, this many days before"), default=14, validators=[MaxValueValidator(90)])
    samity_run_days = models.PositiveSmallIntegerField(_("Say who hasn't paid into a samity you run, this many days after the payment day"), default=1, validators=[MaxValueValidator(30)])
    lent_days = models.PositiveSmallIntegerField(_("Ask about a thing you lent with no day given, after this many days"), default=30, validators=[MaxValueValidator(365)])
    year_page_days = models.PositiveSmallIntegerField(_("Say the year that ended is ready for"), default=10, validators=[MaxValueValidator(31)])
    notify_keep_days = models.PositiveSmallIntegerField(_("Keep notifications for"), choices=NOTIFY_KEEP, default=60)
    notify_poll = models.PositiveSmallIntegerField(_("Check for new ones while a page is open"), choices=NOTIFY_POLL, default=60)
    # On phones and computers with the app closed (notifications/push.py) — worker only. The keys are made by the app.
    push_on = models.BooleanField(_("Let people get notifications with FinTrack closed"), default=True)
    push_quiet_critical = models.BooleanField(_("Let “Needs you” ones through in quiet hours"), default=False)
    push_key = models.TextField(blank=True, editable=False)                                # encrypted: core.mailer.lock / unlock
    push_public = models.CharField(max_length=120, blank=True, editable=False)
    # ── Server status API (apps/core/server_status.py): off until an admin turns it on ──
    status_api_on = models.BooleanField(_("Turn on the server status API"), default=False)
    status_token_hash = models.CharField(max_length=64, blank=True, editable=False)    # sha256 of the token: the token itself is shown once
    status_token_hint = models.CharField(max_length=8, blank=True, editable=False)     # its last characters, to tell tokens apart
    status_token_at = models.DateTimeField(null=True, blank=True, editable=False)
    status_ips = models.CharField(_("Only from these addresses"), max_length=500, blank=True,
                                  help_text=_("IP addresses, separated by commas or spaces. Leave empty to allow any address with the token."))
    status_health_open = models.BooleanField(_("Let anyone check /api/health/ (no token, only ok or not)"), default=True)
    status_rate = models.PositiveSmallIntegerField(_("Questions allowed from one address"), choices=STATUS_RATES, default=30)
    status_disk_warn = models.PositiveSmallIntegerField(_("Warn when the disk is this full"), choices=STATUS_WARN_PCT, default=90)
    status_memory_warn = models.PositiveSmallIntegerField(_("Warn when this much memory is used"), choices=STATUS_WARN_PCT, default=90)
    # the HTTPS certificate renews by itself (core/cert.py): told when less than this much of its life is left
    status_cert_warn = models.PositiveSmallIntegerField(_("Warn when the HTTPS certificate has less than this left"), choices=STATUS_CERT_PCT, default=25)
    # ── Credit card use (apps/cards): how much of a limit is healthy to owe on the bill day ──
    card_use_target = models.PositiveSmallIntegerField(_("Healthy use for a card, unless it sets its own"), default=30,
                                                       validators=[MinValueValidator(1), MaxValueValidator(100)])
    card_use_days = models.PositiveSmallIntegerField(_("Remind this many days before the bill day"), choices=CARD_USE_DAYS, default=5)
    # ── The bank's target for skipping a card's annual fee (cards/alerts.waive_alerts): when to remind ──
    card_waive_days = models.CharField(_("Remind this many days before the fee bill"), max_length=60, default="60, 30, 14, 7, 3", blank=True,
                                       validators=[validate_days])
    card_waive_pace = models.BooleanField(_("Also once a month when a card falls behind"), default=True)
    # ── Merchants who still hold your money (cards/merchant_mail.py): when they (and you) are reminded by email ──
    merchant_mail_days = models.CharField(_("Email the merchant this many days before the money is needed"), max_length=60,
                                          default="2, 1", blank=True, validators=[validate_days])
    merchant_mail_today = models.BooleanField(_("And on the day itself"), default=True)
    merchant_mail_late = models.PositiveSmallIntegerField(_("Once it's late, again every"), choices=MERCHANT_LATE, default=3)
    merchant_statement_day = models.PositiveSmallIntegerField(_("Email each merchant their statement every month on day"),
                                                              choices=STATEMENT_DAYS, default=0)
    # ── A charge the bank was told is wrong (cards/care.py), not settled: ask them again every so many days ──
    card_dispute_days = models.PositiveSmallIntegerField(_("Remind about an open complaint to the bank every"), choices=DISPUTE_DAYS, default=15)
    # ── A refund or cashback someone said is coming to a card (cards/refunds.py): the day filled in for it ──
    refund_days = models.PositiveSmallIntegerField(_("A refund to a card usually takes (days)"), default=10, validators=[MinValueValidator(1), MaxValueValidator(90)])
    # ── Bangladesh Bank's rules for cards (cards/rules.py): a card or a charge over them is pointed out ──
    card_rate_cap = models.DecimalField(_("Most interest a year"), max_digits=5, decimal_places=2, default=25,
                                        validators=[MinValueValidator(0), MaxValueValidator(100)])
    card_cash_cap = models.PositiveSmallIntegerField(_("Most of a limit that can be taken as cash"), default=50, validators=[MaxValueValidator(100)])
    card_credit_cap = models.PositiveSmallIntegerField(_("Most that can be paid ahead, of the limit"), default=10, validators=[MaxValueValidator(100)])
    card_answer_days = models.PositiveSmallIntegerField(_("Days the bank has to answer a complaint"), default=30, validators=[MaxValueValidator(180)])
    card_dormant_months = models.PositiveSmallIntegerField(_("A card unused this long counts as dormant"), choices=DORMANT_MONTHS, default=12)
    # ── bKash, Nagad, Rocket…: the most they take in, and send out (cards/charges.py); a wallet can have its own. 0: no limit ──
    mfs_day_limit = models.PositiveIntegerField(_("Mobile banking: most in a day"), default=50000, validators=[MaxValueValidator(100000000)])
    mfs_month_limit = models.PositiveIntegerField(_("Mobile banking: most in a month"), default=300000, validators=[MaxValueValidator(100000000)])
    mfs_link_limit = models.PositiveIntegerField(_("Newly linked card: most at first"), default=500, validators=[MaxValueValidator(100000000)])
    mfs_link_hours = models.PositiveSmallIntegerField(_("Newly linked card: hours until the rest"), default=24, validators=[MaxValueValidator(720)])
    offer_end_days = models.PositiveSmallIntegerField(_("Charge offers: say so this many days before the end"), default=1, validators=[MaxValueValidator(14)])
    # Pay plan: a big amount through bKash, Nagad… can go a day at a time (each person can change it on their plan). 1: never split.
    split_days = models.PositiveSmallIntegerField(_("Pay plan: send a big amount over at most this many days"), default=3,
                                                  validators=[MinValueValidator(1), MaxValueValidator(7)])
    charge_check_day = models.PositiveSmallIntegerField(_("Charge check: ask on this day of the month"), default=3, validators=[MaxValueValidator(28)])
    # Money paid to a merchant by card: "did they give it to you?" (cards/open_money.py)
    merchant_ask_days = models.PositiveSmallIntegerField(_("Ask if the merchant gave the money, this many days after"), default=1, validators=[MaxValueValidator(60)])
    merchant_ask_again = models.PositiveSmallIntegerField(_("“Not yet”: ask again after this many days"), default=3, validators=[MinValueValidator(1), MaxValueValidator(60)])
    # The day and time a merchant said they'd give the money back (cards/promise.py): what goes out when it isn't there
    promise_hour = models.PositiveSmallIntegerField(_("Give-back time when only the day is given"), choices=HOURS, default=18)
    promise_wait = models.PositiveSmallIntegerField(_("Wait this long after the time they said"), default=0, validators=[MaxValueValidator(1440)])
    promise_again = models.PositiveSmallIntegerField(_("Still not back: again after"), default=24, validators=[MaxValueValidator(336)])
    promise_most = models.PositiveSmallIntegerField(_("At most this many times"), default=3, validators=[MaxValueValidator(20)])
    promise_before = models.PositiveSmallIntegerField(_("A polite word this long before that time"), default=3, validators=[MaxValueValidator(72)])
    # A merchant's own page behind a secret link: "I've given it" (cards/claims.py)
    claim_link = models.BooleanField(_("Give each merchant a page of their own"), default=True)
    claim_photo = models.BooleanField(_("They can add a photo as proof"), default=True)
    claim_photo_mb = models.PositiveSmallIntegerField(_("The biggest photo they can send"), default=10, validators=[MinValueValidator(1), MaxValueValidator(25)])
    # The pay plan's pick between merchants (cards/choice.py)
    late_extra = models.DecimalField(_("Pay plan: count an often late merchant this much dearer"), max_digits=4, decimal_places=2, default=Decimal("0.50"),
                                     validators=[MinValueValidator(0), MaxValueValidator(10)])
    # Asking a merchant for a lower cut (cards/lower_cut.py)
    lower_cut = models.DecimalField(_("Asking a merchant for a lower cut: how much lower"), max_digits=4, decimal_places=2, default=Decimal("0.25"),
                                    validators=[MinValueValidator(Decimal("0.05")), MaxValueValidator(5)])
    # The most of your money one merchant should hold at a time (cards/risk.py)
    hold_most = models.DecimalField(_("The most a merchant should hold at one time"), max_digits=12, decimal_places=0, default=0, validators=[MinValueValidator(0)])
    hold_near = models.PositiveSmallIntegerField(_("Say so when this much of it is reached"), default=80, validators=[MaxValueValidator(100)])
    # Everyday card shopping in the pay plan (cards/usual.py)
    usual_days = models.PositiveSmallIntegerField(_("Everyday card shopping: look at the last"), default=90, validators=[MinValueValidator(30), MaxValueValidator(365)])
    # This month's card shopping against the usual (cards/shop_limit.py)
    shop_near = models.PositiveSmallIntegerField(_("Card shopping: say so when this much of the month's amount is used"), default=80,
                                                 validators=[MaxValueValidator(100)])
    # Merchant or EMI? (cards/emi_compare.tip): a word before a bill's pay-by date when EMI would clearly cost less
    emi_tell_days = models.PositiveSmallIntegerField(_("EMI: say so this many days before the pay-by date"), default=7, validators=[MaxValueValidator(30)])
    emi_tell_least = models.PositiveIntegerField(_("EMI: only when it saves at least"), default=500, validators=[MaxValueValidator(1000000)])
    emi_usual_rate = models.DecimalField(_("EMI: a bank's usual rate a year"), max_digits=5, decimal_places=2, default=22, validators=[MinValueValidator(0), MaxValueValidator(60)])
    emi_usual_fee = models.DecimalField(_("EMI: a bank's usual fee"), max_digits=5, decimal_places=2, default=2, validators=[MinValueValidator(0), MaxValueValidator(20)])
    bank_holidays = models.TextField(_("Days the banks are closed"), blank=True, default=BANK_HOLIDAYS)      # cards/bankdays.read
    # ── Messages to merchants on their phone (core/texting.py): each way off until an admin turns it on ──
    sms_on = models.BooleanField(_("Send SMS"), default=False)
    sms_gateway = models.CharField(_("SMS company"), max_length=10, choices=SMS_GATEWAYS, default="alpha")
    sms_key = models.TextField(blank=True, editable=False)                                   # encrypted: core.mailer.lock / unlock
    sms_sender = models.CharField(_("Sender ID"), max_length=30, blank=True, default="")
    sms_url = models.URLField(_("Its address for sending"), max_length=300, blank=True, default="")
    sms_way = models.CharField(_("How it's sent"), max_length=4, choices=SMS_WAYS, default="post")
    sms_fields = models.TextField(_("What it's sent with"), blank=True, default="api_key={key}\nsenderid={sender}\nnumber={to}\nmessage={text}")
    sms_good = models.CharField(_("Its answer when it worked has"), max_length=100, blank=True, default="")
    wa_on = models.BooleanField(_("Send WhatsApp messages"), default=False)
    wa_token = models.TextField(blank=True, editable=False)                                  # encrypted
    wa_phone_id = models.CharField(_("Phone number ID"), max_length=40, blank=True, default="")
    wa_version = models.CharField(_("API version"), max_length=8, default="v26.0")
    wa_template = models.CharField(_("Name of the approved template"), max_length=120, blank=True, default="")
    wa_lang = models.CharField(_("Language of the template"), max_length=10, default="bn")
    text_lang = models.CharField(_("Language of the SMS"), max_length=2, choices=[("bn", "বাংলা"), ("en", "English")], default="bn")
    text_month_max = models.PositiveIntegerField(_("Most messages in a month"), default=100)
    text_month = models.CharField(max_length=7, blank=True, default="", editable=False)      # the month text_count is of: "2026-12"
    text_count = models.PositiveIntegerField(default=0, editable=False)
    text_log = models.JSONField(default=list, blank=True, editable=False)                    # the last ones, newest first (texting.LOG)
    text_balance = models.CharField(max_length=40, blank=True, default="", editable=False)   # what the SMS company said is left
    text_balance_at = models.DateTimeField(null=True, blank=True, editable=False)
    # ── How last month went, by email on the 1st (overview/month_mail.py) — worker only ──
    month_email_on = models.BooleanField(_("Email everyone how their month went, on the 1st"), default=True)
    month_files_most = models.PositiveSmallIntegerField(_("Most files one monthly email may carry"), default=8, validators=[MaxValueValidator(20)])
    # ── New devices, wrong tries and downloads of the month, by email on the 2nd (accounts/safety_mail.py) — worker only ──
    safety_email_on = models.BooleanField(_("Email everyone a short security summary of the month, on the 2nd"), default=True)
    # ── "Is your sheet still right?" (accounts/sheet.check_due) and an unfinished practice run (accounts/trusted.unfinished) ──
    sheet_check_months = models.PositiveSmallIntegerField(_("Ask if someone's “If something happens” sheet is still right"), choices=SHEET_CHECK, default=12)
    practice_remind_days = models.PositiveSmallIntegerField(_("Say that a practice run isn't finished"), choices=PRACTICE_WAIT, default=7)
    # ── A person's zakat day (zakat/services.reminder) ──
    zakat_days = models.CharField(_("Remind this many days before someone's zakat day"), max_length=60, default="30, 7, 1", blank=True,
                                  validators=[validate_days])
    # The morning summary by email of what's waiting in the bell (apps/notifications/digest.py) — worker only.
    digest_on = models.BooleanField(_("Morning email when something needs a person"), default=True)
    digest_hour = models.PositiveSmallIntegerField(_("At"), choices=HOURS, default=8)
    # Emailed backups locked with a password (core/backup_lock.py). Encrypted like the SMTP password; empty = not locked.
    backup_lock = models.TextField(blank=True, editable=False)
    # The server's own door, SSH (core/door.py): handed to the server, which does the shutting out. 0 tries: SSH's own mild way
    door_tries = models.PositiveSmallIntegerField(_("Shut an address out after this many wrong tries"), default=3, validators=[MaxValueValidator(20)])
    door_minutes = models.PositiveSmallIntegerField(_("For about"), default=60, validators=[MinValueValidator(1), MaxValueValidator(1440)])
    # Limits against misuse (core/ratelimit.py)
    limit_login_pair = models.PositiveSmallIntegerField(_("Wrong passwords for one account, from one place"), choices=LOGIN_PAIR, default=5)
    limit_login_account = models.PositiveSmallIntegerField(_("Wrong passwords for one account, from anywhere"), choices=LOGIN_ACCOUNT, default=20)
    limit_login_place = models.PositiveSmallIntegerField(_("Wrong passwords from one place, any account"), choices=LOGIN_PLACE, default=50)
    limit_login_minutes = models.PositiveSmallIntegerField(_("Then signing in pauses for"), choices=PAUSE_MINUTES, default=15)
    limit_two_step = models.PositiveSmallIntegerField(_("Wrong two-step codes before starting again"), choices=TWO_STEP_TRIES, default=5)
    limit_pin = models.PositiveSmallIntegerField(_("Wrong PINs before a device is signed out"), choices=TWO_STEP_TRIES, default=5)
    limit_code_mail = models.PositiveSmallIntegerField(_("Sign-in codes emailed to one account, an hour"), choices=CODE_EMAILS_HOUR, default=5)
    limit_signup = models.PositiveSmallIntegerField(_("New accounts from one place, an hour"), choices=SIGNUP_HOUR, default=5)
    limit_reset = models.PositiveSmallIntegerField(_("Password-reset emails to one address, an hour"), choices=RESET_HOUR, default=3)
    limit_reset_place = models.PositiveSmallIntegerField(_("Password-reset emails asked from one place, an hour"), choices=RESET_PLACE_HOUR, default=10)
    limit_visitor = models.PositiveSmallIntegerField(_("Pages from one place, for visitors not signed in"), choices=VISITOR_PAGES, default=120)
    limit_person = models.PositiveSmallIntegerField(_("Pages for one signed-in person"), choices=PERSON_PAGES, default=0)
    limit_missing = models.PositiveSmallIntegerField(_("Shut out a place that asks for many missing pages"), choices=MISSING_PAGES, default=20)
    limit_shut_minutes = models.PositiveSmallIntegerField(_("Shut out for"), choices=SHUT_OUT, default=60)
    limit_mail = models.PositiveSmallIntegerField(_("Emails a person sends with a button"), choices=MAIL_BY_HAND, default=20)
    limit_skip_ips = models.CharField(_("Never limit these addresses"), max_length=500, blank=True)
    limit_block_after = models.PositiveSmallIntegerField(_("Offer to block for good a place shut out"), choices=BLOCK_AFTER, default=3)
    limit_block_ips = models.TextField(_("Blocked for good"), blank=True)
    limit_block_until = models.JSONField(default=dict, blank=True, editable=False)     # {a line of the list above: the last day it's blocked}
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    class Meta:
        verbose_name = _("Email & background jobs")
        verbose_name_plural = _("Email & background jobs")

    def __str__(self):
        return "Email & background jobs"

    @classmethod
    def load(cls):
        obj, _created = cls.objects.get_or_create(pk=1)
        return obj

    @classmethod
    def current(cls):
        """For reading: the saved row, or the defaults — never writes (the live site runs SQLite)."""
        from apps.core.once import once

        return once("server settings", lambda: cls.objects.filter(pk=1).first() or cls(pk=1))

    # ── Quiet hours ──
    def is_quiet(self, now=None):
        """Whether `now` (local time) is inside the quiet hours. 23 → 7 runs past midnight."""
        return self.in_quiet(timezone.localtime(now).hour)

    def quiet_end(self, now=None):
        """When the quiet hours that `now` is in are over (local time)."""
        from datetime import datetime, time, timedelta

        now = timezone.localtime(now)
        end = timezone.make_aware(datetime.combine(now.date(), time(self.quiet_to)))
        return end if end > now else end + timedelta(days=1)

    def in_quiet(self, hour):
        """Whether an email set for this hour (a daily one) would fall inside the quiet hours."""
        if not self.quiet_hours or self.quiet_from == self.quiet_to:
            return False
        if self.quiet_from < self.quiet_to:
            return self.quiet_from <= hour < self.quiet_to
        return hour >= self.quiet_from or hour < self.quiet_to

    # ── The weekly backup ──
    @property
    def backup_on(self):
        return self.backup_day is not None

    # ── The regular backup ──
    OFTEN_FROM = datetime(2026, 1, 1)          # periods count from this midnight (local time)

    @property
    def often_on(self):
        return bool(self.backup_often_hours)

    def often_period(self, now=None):
        """When the current period began: every N hours from midnight."""
        now = timezone.localtime(now)
        start = timezone.make_aware(self.OFTEN_FROM, now.tzinfo)
        step = timedelta(hours=self.backup_often_hours or 24)
        return start + ((now - start) // step) * step

    def often_next(self, now=None):
        return self.often_period(now) + timedelta(hours=self.backup_often_hours or 24)

    def often_due(self, now=None):
        """This period's look hasn't happened yet (sent, or found nothing changed)."""
        if not self.often_on:
            return False
        return self.backup_often_checked_at is None or self.backup_often_checked_at < self.often_period(now)

    def trial_due(self, now=None):
        from apps.core import backup_trial

        return backup_trial.due(self, timezone.localtime(now))

    def backup_due(self, now=None):
        """This week's backup should have gone by now and hasn't: its day, from its hour on."""
        if self.backup_day is None:
            return False
        now = timezone.localtime(now)
        if now.weekday() != self.backup_day or now.hour < self.backup_hour:
            return False
        return self.backup_sent_at is None or timezone.localtime(self.backup_sent_at).date() < now.date()


class TwoFactor(models.Model):
    """Two-step sign-in (twofactor.py): the second step is a code from an authenticator app (totp.py) or one sent by
    email. With the app, a code by email can be kept as a backup for when the phone isn't there."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="two_factor")
    method = models.CharField(max_length=5, choices=TwoFactorMethod.choices, default=TwoFactorMethod.APP)
    secret = models.TextField(blank=True, default="", help_text="The app's key, encrypted (twofactor.keep_secret / secret_of). Empty with codes by email.")
    email_backup = models.BooleanField(default=False, help_text="App users: a code by email works too.")
    enabled = models.BooleanField(default=False)
    enabled_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0, help_text="The last code's time step; a code can't be used twice.")
    recovery_codes = models.JSONField(default=list, blank=True, help_text="Hashes of the unused recovery codes.")
    generation = models.PositiveIntegerField(default=1, help_text="Raised to forget every trusted device.")
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Two-step sign-in for {self.user}"

    @property
    def recovery_left(self):
        return len(self.recovery_codes)


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def create_user_profile(sender, instance, created, raw=False, **kwargs):
    # raw: a user loaded from a backup brings its own profile along.
    if created and not raw:
        UserProfile.objects.get_or_create(user=instance)


class SignInHow(models.TextChoices):
    PASSWORD = "password", _("Password only")
    APP = "app", _("Password + app code")
    EMAIL = "email", _("Password + email code")
    RECOVERY = "recovery", _("Password + recovery code")
    TRUSTED = "trusted", _("Password, trusted device")
    NEW = "new", _("New account")
    PASSKEY = "passkey", _("Fingerprint, face or screen lock")


class SignIn(models.Model):
    """One sign-in on one device, for "Where you're signed in" and the
    new-device email. Lives as long as its session does; kept a while after
    as history (see signins.py)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sign_ins")
    session_key = models.CharField(max_length=40, db_index=True)
    device = models.CharField(max_length=32, blank=True, default="", help_text="A random id kept in a cookie on the device.")
    name = models.CharField(_("Name"), max_length=40, blank=True, default="", help_text="What the person calls this device; the next sign-in on it keeps the name.")
    ip = models.CharField(max_length=64, blank=True, default="")
    user_agent = models.CharField(max_length=300, blank=True, default="")
    how = models.CharField(max_length=10, blank=True, default="", choices=SignInHow.choices)
    created_at = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    # The quick lock (quicklock.py): last used by hand (not a page asking by itself), locked since, wrong PINs in a row.
    hand_at = models.DateTimeField(null=True, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    pin_tries = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["-last_seen"]

    def __str__(self):
        return f"{self.user} on {self.user_agent[:40]}"


LOCK_AFTER = [(1, _("1 minute")), (2, _("2 minutes")), (5, _("5 minutes")), (10, _("10 minutes")), (15, _("15 minutes")), (30, _("30 minutes")), (60, _("1 hour"))]


class LockWhere(models.TextChoices):
    PHONES = "phones", _("Phones and tablets")
    ALL = "all", _("Every device, computers too")


class QuickLock(models.Model):
    """A short PIN after some minutes away (quicklock.py). A row = it's on."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="quick_lock")
    pin = models.CharField(max_length=160, help_text="A keyed hash of the PIN (quicklock.keep_pin).")
    digits = models.PositiveSmallIntegerField(default=4)
    after = models.PositiveSmallIntegerField(_("Lock after"), choices=LOCK_AFTER, default=5)
    where = models.CharField(_("On"), max_length=6, choices=LockWhere.choices, default=LockWhere.PHONES)
    big = models.BooleanField(_("Ask for the PIN before big actions"), default=True)        # bigstep.py
    changed_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Quick lock for {self.user}"


class Passkey(models.Model):
    """A fingerprint, face or screen lock that signs this person in (passkeys.py). Only the public half is here."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="passkeys")
    name = models.CharField(_("Name"), max_length=40, blank=True, default="")
    site = models.CharField(max_length=253, help_text="The domain it was made for; it works nowhere else.")
    key_id = models.CharField(max_length=1400, unique=True, help_text="The credential's id, base64url.")
    data = models.TextField(help_text="The credential's public key data, base64url.")
    count = models.BigIntegerField(default=0, help_text="The device's own counter, when it keeps one.")
    device = models.CharField(max_length=32, blank=True, default="", help_text="The device it was made on (SignIn.device).")
    created_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.name or self.site


class AlertKind(models.TextChoices):
    DEVICE = "device", _("New device")
    PASSWORD = "password", _("Password changed")
    EMAIL = "email", _("Email changed")
    TWO_STEP = "two_step", _("Two-step sign-in changed")
    PASSKEY = "passkey", _("Fingerprint or face sign-in added")
    KNOWS = "knows", _("Someone knows the password")
    OTHER = "other", _("Security change")


class SecurityAlert(models.Model):
    """One security email with its "This wasn't me" button (alerts.py). Only the link's hash is kept."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="security_alerts")
    kind = models.CharField(max_length=10, choices=AlertKind.choices, default=AlertKind.OTHER)
    text = models.TextField(blank=True, default="")
    sign_in = models.ForeignKey(SignIn, on_delete=models.SET_NULL, null=True, blank=True, related_name="alerts", help_text="Where it was done from.")
    device = models.CharField(max_length=32, blank=True, default="")
    old_email = models.EmailField(blank=True, default="", help_text="Email changes: the address before.")
    token = models.CharField(max_length=64, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    answer = models.CharField(max_length=3, blank=True, default="", choices=[("me", _("It was me")), ("not", _("It wasn't me"))])
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.user}"


class EventKind(models.TextChoices):
    """What the security history can say (history.py has each one's group, icon and words)."""

    SIGN_IN = "sign_in", _("Signed in")
    SIGN_OUT = "sign_out", _("Signed out")
    OUT_DEVICE = "out_device", _("A device was signed out")
    OUT_ALL = "out_all", _("Signed out everywhere else")
    WRONG_PASSWORD = "wrong_password", _("Wrong password")
    WRONG_CODE = "wrong_code", _("Wrong code")
    WRONG_PIN = "wrong_pin", _("Wrong PIN")
    PIN_OUT = "pin_out", _("Signed out after too many wrong PINs")
    PASSWORD = "password", _("Password changed")
    EMAIL = "email", _("Email changed")
    USERNAME = "username", _("Username changed")
    TWO_STEP_ON = "two_step_on", _("Two-step sign-in turned on")
    TWO_STEP_OFF = "two_step_off", _("Two-step sign-in turned off")
    TWO_STEP_APP = "two_step_app", _("Codes moved to an authenticator app")
    MAIL_CODES_ON = "mail_codes_on", _("Backup codes by email turned on")
    MAIL_CODES_OFF = "mail_codes_off", _("Backup codes by email turned off")
    NEW_CODES = "new_codes", _("New recovery codes made")
    TRUST_FORGOT = "trust_forgot", _("Trusted devices forgotten")
    PASSKEY_ON = "passkey_on", _("Fingerprint or face added")
    PASSKEY_OFF = "passkey_off", _("Fingerprint or face removed")
    LOCK_ON = "lock_on", _("Quick lock turned on")
    LOCK_SET = "lock_set", _("Quick lock changed")
    LOCK_OFF = "lock_off", _("Quick lock turned off")
    NOT_ME = "not_me", _("“This wasn't me” was pressed")
    DATA_OUT = "data_out", _("A copy of the data was downloaded")
    DATA_IN = "data_in", _("A backup was restored")
    DELETED = "deleted", _("Deleted")
    HELPER_ON = "helper_on", _("Trusted person added")
    HELPER_SET = "helper_set", _("Trusted person changed")
    HELPER_OFF = "helper_off", _("Trusted person removed")
    HELPER_ASKED = "helper_asked", _("Trusted person asked to look")
    HELPER_YES = "helper_yes", _("Trusted person may look")
    HELPER_NO = "helper_no", _("You said no")
    HELPER_SAW = "helper_saw", _("Trusted person looked at your money")
    HELPER_TRIED = "helper_tried", _("Trusted person finished the practice run")


class SecurityEvent(models.Model):
    """One line of a person's security history (history.py). The same wrong try again within the hour raises `count`."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="security_events")
    kind = models.CharField(max_length=16, choices=EventKind.choices)
    data = models.JSONField(default=dict, blank=True, help_text="The rest of the line: what was deleted, whose device…")
    by = models.CharField(max_length=150, blank=True, default="", help_text="Who did it, when it was an admin.")
    device = models.CharField(max_length=32, blank=True, default="")
    user_agent = models.CharField(max_length=300, blank=True, default="")
    ip = models.CharField(max_length=64, blank=True, default="")
    count = models.PositiveIntegerField(default=1)
    first_at = models.DateTimeField(default=timezone.now)
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-at", "-pk"]
        indexes = [models.Index(fields=["user", "-at"])]

    def __str__(self):
        return f"{self.get_kind_display()} — {self.user}"


HELPER_WAIT = [(3, _("3 days")), (7, _("7 days")), (14, _("14 days")), (30, _("30 days"))]
HELPER_QUIET = [(7, _("7 days")), (14, _("14 days")), (30, _("30 days")), (60, _("60 days")), (90, _("90 days"))]


class TrustedPerson(models.Model):
    """Someone who can ask to look at this person's money when they can't use the app for a long time (trusted.py)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="trusted_people")
    name = models.CharField(_("Their name"), max_length=80)
    email = models.EmailField(_("Their email"))
    language = models.CharField(_("Their language"), max_length=5, choices=Language.choices, default=Language.BENGALI)
    quiet_days = models.PositiveSmallIntegerField(_("They can ask when I haven't opened FinTrack for"), choices=HELPER_QUIET, default=30)
    wait_days = models.PositiveSmallIntegerField(_("Then I have this long to say no"), choices=HELPER_WAIT, default=7)
    shows = models.JSONField(_("What they can see"), default=list, blank=True)      # [trusted.PARTS keys]
    note = models.TextField(_("A note for them"), max_length=2000, blank=True, default="")
    key = models.CharField(max_length=64, unique=True, help_text="Their link. A new one: the old link opens nothing.")
    stop_key = models.CharField(max_length=64, unique=True, help_text="The owner's “Don't allow” link in the emails.")
    created_at = models.DateTimeField(default=timezone.now)
    told_at = models.DateTimeField(null=True, blank=True, help_text="When their link was emailed to them.")
    asked_at = models.DateTimeField(null=True, blank=True)
    opens_at = models.DateTimeField(null=True, blank=True, help_text="Opens by itself then, unless the owner has used the app since.")
    answer = models.CharField(max_length=3, blank=True, default="", choices=[("yes", _("Allowed")), ("no", _("Not allowed"))])
    answered_at = models.DateTimeField(null=True, blank=True)
    reminded = models.JSONField(default=list, blank=True, help_text="Which reminders went out for this asking.")
    seen_at = models.DateTimeField(null=True, blank=True)
    practice_sent_at = models.DateTimeField(null=True, blank=True, help_text="When a practice run was last emailed to them.")
    practiced_at = models.DateTimeField(null=True, blank=True, help_text="When they went through it to the end.")

    class Meta:
        ordering = ["created_at", "pk"]

    def __str__(self):
        return self.name


class SafetySheet(models.Model):
    """The "If something happens" sheet (sheet.py): how one person's paper is made. What they wrote on it: SheetLine."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="safety_sheet")
    language = models.CharField(_("Language of the paper"), max_length=5, choices=Language.choices, default=Language.BENGALI)
    shows = models.JSONField(_("From FinTrack"), default=list, blank=True)              # [sheet.OWN keys]
    amounts = models.BooleanField(_("Print the amounts too"), default=False)
    note = models.TextField(_("A few words from you"), max_length=2000, blank=True, default="")
    printed_at = models.DateTimeField(null=True, blank=True, editable=False)
    printed_mark = models.CharField(max_length=64, blank=True, default="", editable=False)          # what was on it then (sheet.mark)
    checked_at = models.DateTimeField(null=True, blank=True, editable=False)                        # "Yes, it's all still right"
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Sheet of {self.user}"


class SheetKind(models.TextChoices):
    CALL = "call", _("Who to call")
    BANK = "bank", _("Banks and accounts")
    PAPER = "paper", _("Where the papers are")
    TODO = "todo", _("What to do")


class SheetLine(models.Model):
    """One line written on the sheet: a person, a bank, a paper or a thing to do."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sheet_lines")
    kind = models.CharField(_("Part"), max_length=5, choices=SheetKind.choices)
    name = models.CharField(_("Name"), max_length=100)
    detail = models.CharField(_("Details"), max_length=300, blank=True, default="")
    phone = models.CharField(_("Phone"), max_length=30, blank=True, default="")
    place = models.PositiveIntegerField(default=0, editable=False)                       # its order in the part
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("line of the sheet")
        ordering = ["place", "pk"]

    def __str__(self):
        return self.name


class SheetPhoto(models.Model):
    """A photo (or PDF) of a paper on the sheet. For its owner only: never printed, and not on a trusted person's page."""

    line = models.ForeignKey(SheetLine, on_delete=models.CASCADE, related_name="photos")
    file = models.FileField(_("Photo or PDF"), upload_to=personal_receipt_path, validators=RECEIPT_VALIDATORS)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = _("photo of a paper")
        ordering = ["pk"]

    def __str__(self):
        return self.line.name

    @property
    def is_pdf(self):
        return self.file.name.lower().endswith(".pdf")
