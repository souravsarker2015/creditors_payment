"""
Django base settings for creditors_payment project.

Shared across all environments (dev, prod, etc.).
"""

import os
from pathlib import Path

# ──────────────────────────────────────────────
# Path helpers
# ──────────────────────────────────────────────
# BASE_DIR  = <repo_root>/
# APPS_DIR  = <repo_root>/apps/
BASE_DIR = Path(__file__).resolve().parent.parent.parent
APPS_DIR = BASE_DIR / "apps"


def _load_env_file(path):
    """Secrets (email password, keys) live in a git-ignored .env file:
    KEY=value lines. Real environment variables win over the file."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(BASE_DIR / ".env")

# ──────────────────────────────────────────────
# Security
# ──────────────────────────────────────────────
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-change-me-before-production",
)
ALLOWED_HOSTS = []

# ──────────────────────────────────────────────
# Application definition
# ──────────────────────────────────────────────
DJANGO_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

THIRD_PARTY_APPS = []

LOCAL_APPS = [
    "django.forms",  # lets form widgets use templates from templates/ (the receipt picker)
    "apps.core",
    "apps.creditors",
    "apps.accounts",
    "apps.debtors",
    "apps.income",
    "apps.expense",
    "apps.contributors",
    "apps.household",
    "apps.shops",
    "apps.overview",
    "apps.budgets",
    "apps.goals",
    "apps.trash",
    "apps.wallets",
    "apps.plans",
    "apps.zakat",
    "apps.cards",
    "apps.notifications",  # the bell in the top bar
    # ── Productivity (time tracker, tasks, notes…; admins and people they allow) ──
    "apps.productivity",
    # ── Business module (fully separate; see apps/business/) ──
    "apps.business.core",
    "apps.business.loans",
    "apps.business.species",
    "apps.business.ponds",
    "apps.business.markets",
    "apps.business.parties",
    "apps.business.feed",
    "apps.business.finance",
    "apps.business.sales",
    "apps.business.credit",
    "apps.business.reports",
    "apps.business.calendar",
    "apps.business.staff",
    "apps.business.assets",
    "apps.business.supplies",
    "apps.business.partners",
    "apps.business.papers",
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# ──────────────────────────────────────────────
# Middleware
# ──────────────────────────────────────────────
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Pages sent compressed: a long note or a book for the Reader is a tenth of the size over a phone's signal.
    # (Django adds random bytes to each compressed page, against the BREACH attack on HTTPS.)
    "django.middleware.gzip.GZipMiddleware",
    "apps.core.freshness.DataVersionMiddleware",  # lists never show a copy from before your last save
    "apps.core.once.OnceMiddleware",  # a page asks the database the same thing once, not in ten places
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.ratelimit.RateLimitMiddleware",  # pages a minute, and a place asking for many missing pages is shut out (admin's limits)
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.middleware.TwoFactorPolicyMiddleware",  # two-step sign-in, when an admin requires it
    "apps.accounts.middleware.SignInMiddleware",  # Account & security → Where you're signed in
    "apps.accounts.middleware.QuickLockMiddleware",  # away too long: the PIN first (Account & security → Quick lock)
    "apps.core.offline.OfflineMiddleware",  # entries saved with no signal are sent later, never twice
    "apps.business.core.middleware.DashboardMiddleware",  # business module: dashboard access
    "apps.cards.email.CardAlertMiddleware",  # first page of the day: credit card warnings by email (sent after the page)
    "apps.cards.usdfix.EmailMiddleware",  # a dollar bill paid in taka: reminders to call the bank, on any page (sent after it)
    "apps.cards.promise.PromiseMiddleware",  # a merchant's give-back time has passed: they and you are told (Celery off; sent after the page)
    "apps.cards.ready.PlanReadyMiddleware",  # you saved something: the pay plan is made ready again in the background
    "apps.notifications.middleware.NotificationMiddleware",  # the bell: what needs you, checked after the first page each hour (Celery off)
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.core.filelang.FileLanguageMiddleware",  # a download is made in the language picked for files
    "apps.core.bad_input.BadInputMiddleware",  # ?year=99999 is a page not found, not a crash
]

# ──────────────────────────────────────────────
# URL & WSGI / ASGI
# ──────────────────────────────────────────────
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ──────────────────────────────────────────────
# Templates
# ──────────────────────────────────────────────
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.template.context_processors.i18n",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.accounts.context_processors.user_preferences",
                "apps.accounts.context_processors.quick_lock",
                "apps.core.site_health.site_warnings",  # debug mode left on a public site
                "apps.notifications.context_processors.bell",  # the bell's unread number
                "apps.business.core.context_processors.dashboards",  # business module
            ],
            "builtins": ["apps.core.templatetags.ui"],
            "libraries": {"i18n": "apps.core.fast_i18n"},          # fixed words are looked up once per language
        },
    },
]

# ──────────────────────────────────────────────
# Password validation
# ──────────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# ──────────────────────────────────────────────
# Internationalization
# ──────────────────────────────────────────────
LANGUAGE_CODE = "en"
TIME_ZONE = "Asia/Dhaka"
USE_I18N = True
FORMAT_MODULE_PATH = ["config.formats"]  # Bangla form dates stay 2026-10-07 for the date picker
USE_TZ = True

LANGUAGES = [
    ("en", "English"),
    ("bn", "বাংলা"),
]
LOCALE_PATHS = [BASE_DIR / "locale"]

# ──────────────────────────────────────────────
# Static & Media files
# ──────────────────────────────────────────────
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Whole-system backups kept on the server (Backup & restore, and the copy
# made automatically before every restore). Keep this folder out of git.
BACKUP_DIR = BASE_DIR / "backups"

# ──────────────────────────────────────────────
# Default primary key field type
# ──────────────────────────────────────────────
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"

# Sign in with a username or an email address.
AUTHENTICATION_BACKENDS = ["apps.accounts.backends.UsernameOrEmailBackend"]

# "Remember me": stay signed in for 30 days. Unticked, the sign-in ends
# when the browser is closed (see accounts.views.login_view).
SESSION_COOKIE_AGE = 60 * 60 * 24 * 30

# A password-reset link works for one day.
PASSWORD_RESET_TIMEOUT = 60 * 60 * 24

# ──────────────────────────────────────────────
# Email — for password reset and account notices.
# Set EMAIL_HOST_USER / EMAIL_HOST_PASSWORD in .env (see .env.example);
# without them, emails are printed to the console instead of sent.
# ──────────────────────────────────────────────
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True") == "True"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_TIMEOUT = 15
# A message with a file (the backup, ~2 MB): Gmail scans it before it answers, which can take longer than 15 s —
# then the mail often arrives but the app had already given up and showed "not sent" (apps/core/mailer.py).
EMAIL_ATTACHMENT_TIMEOUT = int(os.environ.get("EMAIL_ATTACHMENT_TIMEOUT", "120"))
# Picks the SMTP server per message: what an admin saved in the app (Account → Email & background jobs), else
# the EMAIL_* values here (.env), else none — printed to the console. Hands messages to the Celery worker when
# background jobs are on (apps/core/mailer.py).
EMAIL_BACKEND = "apps.core.mailer.Backend"
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", f"FinTrack <{EMAIL_HOST_USER}>" if EMAIL_HOST_USER else "FinTrack <noreply@localhost>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
# The site's own address, for links in emails sent by scheduled tasks (no request to read it from).
SITE_URL = os.environ.get("SITE_URL", "")
# The AI helper's keys, when an admin hasn't saved one in the app (Email & background jobs → AI helper): one per service.
AI_ENV_KEYS = {name: os.environ.get(name, "") for name in
               ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "AI_API_KEY")}

# ──────────────────────────────────────────────
# Background jobs — Celery beat + worker (optional; apps/core/jobs.py, config/celery.py).
# Off until an admin turns them on in the app, and only offered where Celery is installed and a broker is set.
# ──────────────────────────────────────────────
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "")        # e.g. redis://127.0.0.1:6379/0
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_IGNORE_RESULT = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
# The worker runs one job at a time (1 GB server): a job that hangs (a mail server that never answers…) must not hold up
# every job after it. After 4 minutes it's asked to stop (the tick logs it and goes on to the next job); at 5 it's ended.
CELERY_TASK_SOFT_TIME_LIMIT = 240
CELERY_TASK_TIME_LIMIT = 300

# Every test starts in English, whatever the test before it switched to.
TEST_RUNNER = "config.test_runner.Runner"
# A page handing an email over never waits long for a broker that's down: it sends the email itself instead.
CELERY_BROKER_TRANSPORT_OPTIONS = {"max_retries": 1, "interval_start": 0, "interval_step": 0.2, "interval_max": 0.5,
                                   "socket_connect_timeout": 2, "socket_timeout": 5}

# Widgets render with the project's own template settings, so a custom
# widget template (templates/partials/receipt_input.html) is found.
FORM_RENDERER = "django.forms.renderers.TemplatesSetting"

# "i18n" is ours on purpose (TEMPLATES → libraries: apps/core/fast_i18n.py, Django's own tags and one made faster).
SILENCED_SYSTEM_CHECKS = ["templates.W003"]
