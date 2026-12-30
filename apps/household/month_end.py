"""The month's household account of each member, ready to send (/household/messages/): what they bought from their own money, what you
gave back, and what's left — with what was open before the month, so the sums can be followed.

The message is only typed in for you: WhatsApp or SMS opens with it and you press send. Opening it is kept (MemberContact, `day` = the
1st of the month), so the page says who has theirs. In the first days of a month the bell says last month's are ready
(`waiting`; how many days: ServerSettings.household_send_days, 0 = never).
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext, pgettext

from apps.core.contact import What
from apps.core.nudges import Message, name_for

ZERO = Decimal(0)
TOP = 4                    # categories named in the message
MOST = 40                  # purchases listed one by one: a longer message doesn't fit in a WhatsApp link


def first_of(day):
    return day.replace(day=1)


def next_month(start):
    return first_of(start + timedelta(days=32))


def usual_month(today):
    """Early in a month it's last month's account that's wanted."""
    return first_of(first_of(today) - timedelta(days=1)) if today.day <= 7 else first_of(today)


@dataclass
class Account:
    member: object
    month: date
    today: date
    before: Decimal = ZERO        # open when the month began (−: you had given too much)
    bought: list = field(default_factory=list)       # the month's purchases, oldest first
    given: Decimal = ZERO         # given back in the month
    since: Decimal = ZERO         # given back after it, till today
    bought_since: Decimal = ZERO
    sent: object = None           # MemberContact
    message: Message = None

    @property
    def spent(self):
        return sum((p.amount for p in self.bought), ZERO)

    @property
    def left(self):
        """Still to give at the end of the month."""
        return self.before + self.spent - self.given

    @property
    def now(self):
        return self.left + self.bought_since - self.since

    @property
    def over(self):
        return max(-self.left, ZERO)

    @property
    def current(self):
        return self.month == first_of(self.today)

    @property
    def cats(self):
        """[(name, amount)]: the most first."""
        sums = {}
        for p in self.bought:
            name = p.category.name if p.category else pgettext("bazar category", "Other")
            sums[name] = sums.get(name, ZERO) + p.amount
        return sorted(sums.items(), key=lambda x: -x[1])

    def text(self, every=False):
        """The message, in the language that's on: your own words for it (core/mywords.py), or the app's."""
        from apps.core import mywords
        from apps.core.templatetags.ui import money

        name, month, sums = name_for(self.member), date_format(self.month, "F Y"), self.sums(every)
        # (with money extra there is no "what's left" to name: then the app's words go, which say it)
        mine = mywords.text_for(self.member, "account", name=name, month=month, account=sums, bought=money(self.spent), given=money(self.given),
                                left=money(self.left) if self.left >= 0 else "")
        if mine:
            return mine
        hello = _("Hello %(name)s, your bazar account for %(month)s so far:") if self.current else _("Hello %(name)s, your bazar account for %(month)s:")
        return "\n\n".join([hello % {"name": name, "month": month}, sums, _("Tell me if something isn't right. Thank you!")])

    def sums(self, every=False):
        """The account itself, a line for each part. `every`: each purchase on its own line."""
        from apps.core.templatetags.ui import money

        out = []
        if self.before > 0:
            out.append(_("From before: %(a)s") % {"a": money(self.before)})
        elif self.before < 0:
            out.append(_("You already had %(a)s extra") % {"a": money(-self.before)})
        if self.bought:
            out.append(ngettext("You bought: %(a)s (%(n)s time)", "You bought: %(a)s (%(n)s times)", len(self.bought)) % {"a": money(self.spent), "n": len(self.bought)})
            if every and len(self.bought) <= MOST:
                for p in self.bought:
                    what = " · ".join(x for x in (p.category.name if p.category else "", " ".join((p.description or "").split())[:40]) if x)
                    out.append(f"• {date_format(p.date, 'j M')}{' · ' + what if what else ''}: {money(p.amount)}")
            elif len(self.cats) > 1:
                cats = self.cats
                out += [f"• {name}: {money(a)}" for name, a in cats[:TOP]]
                if len(cats) > TOP:
                    out.append("• " + _("Everything else: %(a)s") % {"a": money(sum((a for _n, a in cats[TOP:]), ZERO))})
        else:
            out.append(_("You bought nothing this month"))
        if self.given:
            out.append(_("I gave back: %(a)s") % {"a": money(self.given)})
        out.append("")
        if self.left > 0:
            out.append(_("Still to give you: %(a)s") % {"a": money(self.left)})
        elif self.left < 0:
            out.append(_("You have %(a)s extra. It comes off the next bazar.") % {"a": money(self.over)})
        else:
            out.append(_("All settled, nothing is left."))
        if self.since:
            out.append(_("After that I gave %(a)s more.") % {"a": money(self.since)})
        return "\n".join(out)


def accounts(user, month, today=None, lang=None, every=False):
    """[Account] of everyone in use who bought or got something back that month, or had money open at its end: not sent first, the most
    left first. Whoever isn't in use any more: only with something in that month."""
    from .models import HouseholdMember, MemberContact, Purchase, Settlement

    today = today or timezone.localdate()
    end = next_month(month)
    out = {m.pk: Account(m, month, today) for m in HouseholdMember.objects.filter(user=user)}
    if not out:
        return []

    def sums(model, who, **when):
        return model.objects.filter(**{f"{who}__in": list(out)}, **when).order_by().values_list(who).annotate(t=Sum("amount"))

    for pk, t in sums(Purchase, "buyer", date__lt=month):
        out[pk].before += t
    for pk, t in sums(Settlement, "member", date__lt=month):
        out[pk].before -= t
    for pk, t in sums(Settlement, "member", date__gte=month, date__lt=end):
        out[pk].given = t
    for pk, t in sums(Settlement, "member", date__gte=end):
        out[pk].since = t
    for pk, t in sums(Purchase, "buyer", date__gte=end):
        out[pk].bought_since = t
    for p in Purchase.objects.filter(buyer__in=list(out), date__gte=month, date__lt=end).select_related("category").order_by("date", "created_at", "pk"):
        out[p.buyer_id].bought.append(p)
    for c in MemberContact.objects.filter(person__in=list(out), what=What.ACCOUNT, day=month).order_by("created_at"):
        out[c.person_id].sent = c
    rows = [a for a in out.values() if a.bought or a.given or a.left and a.member.is_active]
    with translation.override(lang or translation.get_language()):
        for a in rows:
            a.message = Message(a.text(every), a.member.phone)
    return sorted(rows, key=lambda a: (a.sent is not None, -a.left, a.member.name.lower()))


def waiting(user, today, days):
    """(month, [Account]) of last month's accounts with bazar in them that nobody was sent yet, in the first `days` of a month; or None."""
    from .models import Purchase

    if not days or today.day > days:
        return None
    month = first_of(first_of(today) - timedelta(days=1))
    if not Purchase.objects.filter(user=user, buyer__isnull=False, date__gte=month, date__lt=first_of(today)).exists():
        return None
    left = [a for a in accounts(user, month, today) if a.bought and a.sent is None and a.member.is_active]
    return (month, left) if left else None
