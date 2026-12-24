"""A month on your cards, in short: what each card spent by category, how your caps did, what the family spent and
who still owes, and what repeats next month. A page (cards/summary/) and — once, early the next month — an email.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.templatetags.ui import money

from . import repeats as rp
from . import watch as wt
from .models import AddonCard, Card, CardCap, CardEntry, CardRepeat, EntryKind

ZERO = Decimal(0)
EMAIL_BY_DAY = 10          # the summary email goes out in the first days of the next month, no later


@dataclass
class CardMonth:
    card: Card
    by_cat: list                   # (category or None, amount), most first
    total: Decimal = ZERO          # spent (less refunds), with its bank charges
    paid: Decimal = ZERO           # paid to it in the month
    taken: Decimal = ZERO          # cash from it: to bKash / Nagad and through merchants — it comes back, so it isn't in `total`

    @property
    def top(self):
        return max((a for _c, a in self.by_cat), default=ZERO)


@dataclass
class MonthSummary:
    month: object                      # the 1st
    end: object                        # its last day — or today, for the month so far
    so_far: bool
    cards: list = field(default_factory=list)       # CardMonth, most spent first
    by_cat: list = field(default_factory=list)      # all cards together
    total: Decimal = ZERO
    before: Decimal = ZERO          # the month before (the same days, for a month so far)
    caps: list = field(default_factory=list)        # CapRow
    family: list = field(default_factory=list)      # watch.Statement, for this month
    owing: list = field(default_factory=list)       # watch.Owing — as of today
    repeats: list = field(default_factory=list)     # CardRepeat in use (with .taka)
    paid: Decimal = ZERO
    taken: Decimal = ZERO                           # cash from the cards (CardMonth.taken)
    price_ups: list = field(default_factory=list)   # repeats.PriceHistory: charged more this month than before

    @property
    def price_up_year(self):
        """What this month's price rises come to over a year, in taka."""
        return sum((h.rep_year_more for h in self.price_ups), ZERO)

    @property
    def family_plans(self):
        """The family's parts of family plans this month, together."""
        return sum((st.share_total for st in self.family), ZERO)

    @property
    def repeats_total(self):
        return sum((rp.per_month(r) for r in self.repeats), ZERO)       # yearly ones spread over the months

    @property
    def change(self):
        return int(round((self.total - self.before) * 100 / self.before)) if self.before > 0 else None

    @property
    def size(self):
        return abs(self.change or 0)

    @property
    def top(self):
        """The category most was spent on (one given), or None."""
        return next(((c, a) for c, a in self.by_cat if c is not None and a > 0), None)

    @property
    def caps_kept(self):
        return sum(1 for c in self.caps if c.spent <= c.limit)

    @property
    def caps_over(self):
        return [c for c in self.caps if c.spent > c.limit]

    @property
    def owed_total(self):
        return sum((o.total for o in self.owing), ZERO)

    @property
    def empty(self):
        return not self.cards and not self.family

    @property
    def headline(self):
        """One line: “৳42,000 on your cards in November — 12% less than October. Most on Groceries (৳15,000).”"""
        text = _("%(a)s on your cards in %(m)s") % {"a": money(self.total), "m": date_format(self.month, "F")}
        if self.change is not None and self.change != 0:
            prev = date_format(wt.prev_month(self.month), "F")
            text += " — " + (_("%(n)s%% more than %(m)s") if self.change > 0 else _("%(n)s%% less than %(m)s")) % {"n": self.size, "m": prev}
        text += "."
        if self.top:
            text += " " + _("Most on %(cat)s (%(a)s).") % {"cat": self.top[0].name, "a": money(self.top[1])}
        return text


def default_month(today):
    """The summary to show first: last month early in a month (it's just ended), else this month so far."""
    return wt.prev_month(today) if today.day <= EMAIL_BY_DAY else today.replace(day=1)


def month_summary(user, month, today):
    month = month.replace(day=1)
    last = wt.next_month(month) - timedelta(days=1)
    so_far = last >= today
    end = min(last, today)
    s = MonthSummary(month, end, so_far)
    entries = CardEntry.objects.filter(card__user=user, date__gte=month, date__lte=end)
    s.by_cat = wt.with_categories(wt.cat_sums(entries))
    s.total = sum((a for _c, a in s.by_cat), ZERO)
    prev = wt.prev_month(month)
    prev_end = (prev + (end - month)) if so_far else month - timedelta(days=1)
    prev_end = min(prev_end, month - timedelta(days=1))
    s.before = sum(wt.cat_sums(CardEntry.objects.filter(card__user=user, date__gte=prev, date__lte=prev_end)).values(), ZERO)
    paid = dict(entries.filter(kind=EntryKind.PAY).order_by().values("card").annotate(t=Sum("amount")).values_list("card", "t"))
    taken = dict(entries.filter(Q(kind=EntryKind.CASH) | Q(kind=EntryKind.MERCHANT, holder__isnull=True)).order_by()
                 .values("card").annotate(t=Sum("amount")).values_list("card", "t"))
    for card in Card.objects.filter(user=user, pk__in=entries.values("card")):
        rows = wt.with_categories(wt.cat_sums(entries.filter(card=card)))
        cm = CardMonth(card, rows, sum((a for _c, a in rows), ZERO), paid.get(card.pk) or ZERO, taken.get(card.pk) or ZERO)
        if cm.total or cm.paid or cm.taken:
            s.cards.append(cm)
    s.cards.sort(key=lambda c: -c.total)
    s.paid = sum((c.paid for c in s.cards), ZERO)
    s.taken = sum((c.taken for c in s.cards), ZERO)
    if so_far:
        s.caps = wt.card_cap_rows(user, today)
    else:
        s.caps = [wt.CapRow(c, wt._card_cat_spent(user, c.category_id, month.year, month.month))
                  for c in CardCap.objects.filter(user=user).select_related("category")]
    s.caps.sort(key=lambda c: (-c.pct, c.cap.category.name))
    for a in (AddonCard.objects.filter(card__user=user).filter(       # their own purchases — or only a part of a family plan
            Q(entries__date__gte=month, entries__date__lte=end) | Q(shares__entry__date__gte=month, shares__entry__date__lte=end))
              .distinct().select_related("card")):
        st = wt.statement(a, month, today)
        if st.net:
            s.family.append(st)
    s.family.sort(key=lambda st: -st.net)
    s.owing = wt.owing(user, today)
    s.repeats = list(CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card", "category"))
    for r in s.repeats:
        r.taka = rp.taka(r)
    for h in rp.price_histories(s.repeats, end).values():          # the price went up this month
        if h.up and month <= h.steps[-1].on <= end and h.steps[-1].price > h.steps[-2].price:
            h.before = h.steps[-2].price
            h.rep_year_more = rp.to_taka(h.rep, h.steps[-1].price - h.before) * 12 / (h.rep.every or 1)
            h.month_pct = int(((h.steps[-1].price - h.before) / h.before * 100).quantize(Decimal(1))) if h.before else 0
            s.price_ups.append(h)
    s.price_ups.sort(key=lambda h: -h.rep_year_more)
    return s


def months_with_entries(user):
    """The first month with anything on a card (for the month picker), or None."""
    first = CardEntry.objects.filter(card__user=user).order_by("date").values_list("date", flat=True).first()
    return first.replace(day=1) if first else None
