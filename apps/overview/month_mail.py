"""How the month went, by email: once, early in the next month (from the 1st, at the admin's morning hour) — what came
in, what went out and where it went, what was left, beside the month before; and what has to be paid this month.

From the background worker only (core/jobs.py). On for everyone unless the admin turns it off
(ServerSettings.month_email_on) or the person does (Notifications → Choose what you get). A month with nothing written
down sends nothing, unless the person picked files to come with it (core/monthly_files.py). The figures are the Money report's own (report.build), so the two always agree.
"""
import calendar
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.accounts.models import UserProfile

log = logging.getLogger(__name__)
ZERO = Decimal(0)
UNTIL = 7           # a worker that was down on the 1st still sends it, up to this day
TOP = 5             # categories shown


def last_month(today):
    """(first day, last day) of the month before this one."""
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end


@dataclass
class Farm:
    """A farm's month: the figures of its own Income & expenses page."""
    name: str
    sales: Decimal                  # fish sold
    other: Decimal                  # what else came in
    costs: Decimal
    top: list                       # its biggest costs: [(label, amount)]
    before: Decimal = None          # the month before's profit; None: nothing was written down then

    @property
    def profit(self):
        return self.sales + self.other - self.costs

    @property
    def loss(self):
        return max(-self.profit, ZERO)

    @property
    def more(self):
        """Better (+) or worse (−) than the month before. None: nothing to compare with."""
        return self.profit - self.before if self.before is not None else None

    @property
    def less(self):
        return -self.more if self.more is not None else None


def farms(user, start, end):
    """Last month at each farm whose money this person may see, those with anything written down."""
    from apps.business.core.access import BUSINESS, can, has_dashboard, memberships
    from apps.business.finance.services import statement

    if not has_dashboard(user, BUSINESS):
        return []
    out = []
    for m in memberships(user):
        if not can(m, "view_finance"):
            continue
        s = statement(m.business, start, end)
        if not s.income and not s.expense:
            continue
        sales = sum((l.amount for l in s.income if l.key == "sales"), ZERO)
        prev = statement(m.business, *last_month(start))
        out.append(Farm(m.business.name, sales, s.total_income - sales, s.total_expense,
                        [(l.label, l.amount) for l in sorted(s.expense, key=lambda l: -l.amount)[:3] if l.amount > 0],
                        prev.profit if prev.income or prev.expense else None))
    return out


@dataclass
class MonthMail:
    user: object
    start: date
    end: date
    data: dict
    top: list = field(default_factory=list)          # [(label, amount, % of the biggest, % of all)]
    others: Decimal = ZERO
    to_pay: Decimal = ZERO                           # this month, from the forecast
    to_collect: Decimal = ZERO
    late: int = 0
    behind: list = field(default_factory=list)       # goals behind their plan
    farms: list = field(default_factory=list)        # [Farm]
    files: object = None                             # what comes with it (core/monthly_files.Made)

    @property
    def net(self):
        return self.data["net"]

    @property
    def out_more(self):
        """Spent this much more (+) or less (−) than the month before. None: nothing to compare with."""
        prev = self.data["prev_out"]
        return self.data["out_total"] - prev if prev else None

    @property
    def out_less(self):
        return -self.out_more if self.out_more is not None else None

    def headline(self):
        from apps.core.templatetags.ui import money

        if self.farms and not self.data["entries"]:          # only the farm has anything written down
            f = self.farms[0]
            return (_("%(farm)s lost %(a)s") if f.loss else _("%(farm)s made %(a)s")) % {"farm": f.name, "a": money(f.loss or f.profit)}
        if self.files and self.files.files and not self.data["entries"]:
            return _("your files")
        if self.net > 0:
            return _("%(a)s left over") % {"a": money(self.net)}
        if self.net < 0:
            return _("%(a)s more went out than came in") % {"a": money(-self.net)}
        return _("as much went out as came in")


def build(user, today):
    from apps.goals.services import goal_rows

    from .report import build as report
    from .upcoming import forecast

    start, end = last_month(today)
    m = MonthMail(user, start, end, report(user, "month", start, end, today))
    rows, total = m.data["out_rows"], m.data["out_total"]
    peak = max((r[1] for r in rows), default=ZERO)
    m.top = [(label, amount, int(amount * 100 / peak) if peak else 0, int(amount * 100 / total) if total else 0)
             for label, amount, _url in rows[:TOP]]
    m.others = sum((r[1] for r in rows[TOP:]), ZERO)
    m.farms = farms(user, start, end)
    left = calendar.monthrange(today.year, today.month)[1] - today.day
    for i in forecast(user, today, left).items:
        if i.kind not in ("due", "plan", "bill", "said", "mine", "samity", "big"):
            continue
        m.late += bool(i.late)
        if i.amount < 0:
            m.to_pay -= i.amount
        else:
            m.to_collect += i.amount
    m.behind = [p for p in goal_rows(user, today=today) if p["state"] in ("behind", "overdue")][:3]
    return m


def send(user, today=None, force=False):
    """Email one person last month. Returns "sent", "nothing" (no records that month: not asked again) or "failed"."""
    from apps.business.core.summary import site_url
    from apps.core import monthly_files

    today = today or timezone.localdate()
    if not user.email:
        return "failed"
    lang = UserProfile.objects.filter(user=user).values_list("language", flat=True).first() or "en"
    with translation.override(lang):
        m = build(user, today)
        mark = f"{m.start:%Y-%m}"
        m.files = monthly_files.make(user, m.start, m.end)
        if not m.data["entries"] and not m.farms and not m.files.files and not force:
            UserProfile.objects.filter(user=user).update(month_email_sent=mark)
            return "nothing"
        ctx = {"m": m, "d": m.data, "user": user, "base": site_url(), "page": reverse("money_report") + f"?month={mark}",
               "farm_page": reverse("business:statement"), "upcoming": reverse("upcoming"), "settings_url": reverse("notifications") + "#choose",
               "files_page": reverse("monthly_files")}
        subject = _("Your %(month)s: %(headline)s") % {"month": date_format(m.start, "F"), "headline": m.headline()}
        msg = EmailMultiAlternatives(subject, render_to_string("overview/email/month.txt", ctx), None, [user.email])
        msg.attach_alternative(render_to_string("overview/email/month.html", ctx), "text/html")
        for name, body, kind in m.files.files:
            msg.attach(name, body, kind)
    try:
        msg.send()
    except Exception:  # noqa: BLE001 — a mail outage never stops the others: tried again in an hour
        log.exception("month email to user %s", user.pk)
        return "failed"
    UserProfile.objects.filter(user=user).update(month_email_sent=mark)
    return "sent"


def pending(today):
    start, _end = last_month(today)
    return (get_user_model().objects.filter(is_active=True, profile__month_email=True).exclude(email="")
            .exclude(profile__month_email_sent__gte=f"{start:%Y-%m}").select_related("profile"))


def run_due(now=None):
    """Everyone's month email that hasn't gone, in the month's first days (the background worker). Returns how many went."""
    today = timezone.localtime(now).date()
    if today.day > UNTIL:
        return 0
    return sum(send(user, today) == "sent" for user in pending(today))
