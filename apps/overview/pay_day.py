"""Money came in: who to pay back this month, and how much ("When will you be clear?" said on the day it's useful).

In the bell (and on the phone, and in the morning email, like everything there that needs you) for ServerSettings.pay_day_days days after an
income worth it, and on that income's own page. It says this month's part of the plan (pay_back.py), so it's quiet once that is paid.
Without a plan: once, that there is one to make. Each person can turn it off on the plan's page (UserProfile.pay_back["payday"]).
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, ngettext

ZERO = Decimal(0)
LEAST = Decimal(1000)          # smaller incomes aren't a pay day
PART = 3                       # …nor those under a third of what you pay back a month


@dataclass
class PayDay:
    came: Decimal              # what came in
    key: str                   # says this one once
    pays: list                 # [pay_back.Pay] still to pay this month; empty: no plan yet
    to_pay: Decimal = ZERO
    people: int = 0            # how many you owe
    owed: Decimal = ZERO

    @property
    def enough(self):
        return self.came >= self.to_pay


def find(user, today=None, days=None):
    """PayDay, or None: nothing came in, nobody to pay, or this month's part is paid."""
    from apps.accounts.models import ServerSettings
    from apps.income.models import IncomeTransaction

    from .pay_back import now_plan

    today = today or timezone.localdate()
    days = ServerSettings.current().pay_day_days if days is None else days
    if not days:
        return None
    rows = IncomeTransaction.objects.filter(source__user=user, date__gt=today - timedelta(days=days), date__lte=today, amount__gt=0)
    came = rows.aggregate(t=Sum("amount"))["t"] or ZERO
    if came < LEAST:                              # the usual day: nothing more is asked
        return None
    s, owed, _paid, plan = now_plan(user, today)
    if not s.payday or not owed or came < (s.monthly or ZERO) / PART:
        return None
    total = sum((o.total for o in owed), ZERO)
    if plan is None:
        return PayDay(came, "pay-day:ask", [], people=len(owed), owed=total)
    pays = plan.months[0].pays
    if not pays:
        return None
    big = rows.order_by("-amount", "-date", "-pk").first()
    return PayDay(came, f"pay-day:{big.date.isoformat()}:{big.pk}", pays, sum((p.amount for p in pays), ZERO), len(owed), total)


def bell(user, today, s):
    """For notifications/sources.py."""
    from apps.core.templatetags.ui import money
    from apps.notifications.models import Kind, Level

    p = find(user, today, s.pay_day_days)
    if p is None:
        return []
    if not p.pays:
        return [(Kind.DUE, Level.INFO, _("%(a)s came in. Pay some of it back?") % {"a": money(p.came)},
                 ngettext("You owe %(t)s to %(n)s person. Say what you can pay back a month, and the app says how much, and when you'll be clear.",
                          "You owe %(t)s to %(n)s people. Say what you can pay back a month, and the app says who first, how much, and when you'll be clear.", p.people)
                 % {"t": money(p.owed), "n": p.people}, reverse("pay_back"), p.key)]
    names = ", ".join(f"{x.who.name} {money(x.amount)}" for x in p.pays[:4]) + (f" +{len(p.pays) - 4}" if len(p.pays) > 4 else "")
    return [(Kind.DUE, Level.WARN, _("%(a)s came in. %(b)s of it is to pay back this month") % {"a": money(p.came), "b": money(p.to_pay)} if p.enough else
             _("%(a)s came in. This month there's %(b)s to pay back") % {"a": money(p.came), "b": money(p.to_pay)},
             _("%(who)s. Tap to see them, and write down each one as you pay.") % {"who": names}, reverse("pay_back") + "#now", p.key)]
