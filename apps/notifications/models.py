"""The bell in the top bar: what needs you (money due, a card bill, a budget running over) and what the app did
without you (regular income entered, an auto-save, a goal reached). See services.py for where each comes from."""
from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


class Kind(models.TextChoices):
    DUE = "due", _("Money due")                 # loans to pay back, money to collect, shop dues, installments
    CARD = "card", _("Credit cards")            # card bills, a repeating purchase that couldn't be entered
    BUDGET = "budget", _("Budgets")             # a budget near or over its limit
    SHORT = "short", _("Money running short")   # the wallets won't cover what's due this week
    ENTERED = "entered", _("Entered for you")   # regular income and spending, card repeats, auto-saves
    GOAL = "goal", _("Savings goals")           # a goal reached
    FARM = "farm", _("Your farm")               # what needs doing on the farm: ponds, loans, papers, low feed, a risky night
    WORK = "work", _("Tasks and study")         # late tasks, interviews, exams
    SAFETY = "safety", _("Account safety")      # your account was opened on a new device
    APP = "app", _("From the app")              # for site admins: the worker stopped, a backup is late


class Level(models.TextChoices):
    INFO = "info", _("Info")
    GOOD = "good", _("Good news")
    WARN = "warn", _("Heads-up")
    CRITICAL = "critical", _("Needs you")


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(_("Kind"), max_length=10, choices=Kind.choices)
    level = models.CharField(_("Level"), max_length=10, choices=Level.choices, default=Level.INFO)
    title = models.CharField(_("Title"), max_length=200)
    body = models.CharField(_("Details"), max_length=400, blank=True, default="")
    url = models.CharField(_("Link"), max_length=300, blank=True, default="")
    # The same thing is never said twice: "due:creditor:12:2026-12-20" once, however often the check runs.
    key = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(default=timezone.now)
    read_at = models.DateTimeField(null=True, blank=True)
    pushed_at = models.DateTimeField(null=True, blank=True, editable=False)      # looked at for the phone push (push.py), sent or not

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["user", "key"], condition=~Q(key=""), name="one_notification_per_key")]
        indexes = [models.Index(fields=["user", "read_at"]), models.Index(fields=["user", "-created_at"])]

    def __str__(self):
        return self.title

    @property
    def is_unread(self):
        return self.read_at is None


class PushDevice(models.Model):
    """A phone or computer that gets notifications with FinTrack closed (push.py). The address and keys are the
    browser's own; they work only with this site's key, so they're left out of one person's "My data" file."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="push_devices")
    endpoint = models.TextField()
    p256dh = models.CharField(max_length=120)
    auth = models.CharField(max_length=60)
    name = models.CharField(_("Device"), max_length=60, blank=True, default="")          # "Chrome on Android"
    sign_in_device = models.CharField(max_length=32, blank=True, default="", editable=False)   # accounts.SignIn.device: signing that device out ends its notifications too
    created_at = models.DateTimeField(default=timezone.now)
    last_ok_at = models.DateTimeField(null=True, blank=True)
    failing_since = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-pk"]
        constraints = [models.UniqueConstraint(fields=["user", "endpoint"], name="one_push_device_each")]

    def __str__(self):
        return self.name
