"""Asking a merchant for a lower cut: what they got from you that year, and what a little less would save.

  · what it would have saved: on each of the year's payments, `step` % of it — never more than the cut taken on that one
  · what it will save: the pay plan from today with their cut that much lower, against the plan as it is. The whole plan is made
    again (with_rate), so when a lower cut makes them the one to use, that's counted too
`step` is the admin's (ServerSettings.lower_cut, 0.25 to begin with). A message is ready to send; once they agree, the new cut is
saved with the moment it was agreed (Merchant.cut_from), and the plan counts it from then on (services.merchant_rate).

"From next month" is a promise (Merchant.cut_next, cut_next_from): it's their cut from that day by itself (Merchant.agreed), and the plan
counts it for the payments from that day on (plan.Way.then). When they take more than was agreed after that (`over`), you're asked:
they'll give it back (`put_right`), it's the new cut after all (`agree`), or let it go this once (agree on the same one again).
"""
import dataclasses
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import plan as pl
from . import ready
from . import services as sv
from .models import CardEntry, EntryKind, Merchant

ZERO = Decimal(0)
ONE = Decimal(1)
ROUNDED = Decimal("0.05")     # %: less than this off the agreed cut is a rounded amount


def pct(x):
    """1.5 · 1.25 · 2, for a % in a sentence."""
    s = f"{Decimal(x):f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


@dataclass
class Lower:
    merchant: object
    rate: Decimal                # their cut now
    to: Decimal                  # …and the one to ask for
    step: Decimal
    given: Decimal               # paid to them by card that year,
    count: int                   # …in so many payments,
    cut: Decimal                 # …and what they kept
    saved: Decimal               # of it, with the lower cut
    ahead: Decimal = ZERO        # what the plan would save from here on
    other: object = None         # choice.Option: someone who asks less already
    text: str = ""
    link: str = ""

    @property
    def today(self):
        return timezone.localdate()

    @property
    def next_month(self):
        return (self.today.replace(day=1) + timedelta(days=32)).replace(day=1)


def saves(pays, step):
    """What `step` % less would have saved on these payments: [(amount, cut)]."""
    return sum((min(fee, sv.q(amount * step / 100)) for amount, fee in pays), ZERO)


def with_rate(setup, merchant_pk, rate):
    """The same setup with one merchant's cut changed. (`setup` itself isn't.)"""
    return pl.with_board(setup, [dataclasses.replace(o, rate=rate, then=None) if o.merchant.pk == merchant_pk else o for o in setup.board])


def ahead(setup, merchant_pk, rate, monthly, overrides):
    """What the plan from today costs less with this merchant at `rate`."""
    if setup is None or not setup.bills or not any(o.merchant.pk == merchant_pk for o in setup.board):
        return ZERO

    def work():
        now, then = pl.simulate(setup, monthly, overrides), pl.simulate(with_rate(setup, merchant_pk, rate), monthly, overrides)
        # (never "a saving" that comes from leaving more unpaid)
        return max(now.cost - then.cost, ZERO).quantize(ONE) if then.short < now.short + ONE else ZERO

    return ready.keep(setup, "lower cut", (merchant_pk, rate, monthly, overrides), work)


def words(m, year, given, count, rate, to):
    v = {"m": m.name, "a": money(given), "n": count, "y": year, "r": pct(rate), "to": pct(to)}
    ask = _("Could you take %(to)s%% instead of %(r)s%% from now on? I'd like to keep coming to you. Thanks!") % v if to > 0 else \
        _("Could you do it without a cut from now on? I'd like to keep coming to you. Thanks!")
    return ngettext("Hi %(m)s, in %(y)s I paid you %(a)s by card, in %(n)s payment.", "Hi %(m)s, in %(y)s I paid you %(a)s by card, in %(n)s payments.", count) % v + " " + ask


def lower(card, step, setup=None, monthly=ZERO, overrides=None):
    """Lower for one report card (report_card.ReportCard) — None when there's nothing to ask: no longer used, no cut, or one that's
    as small as the step already."""
    from .watch import wa_link

    m = card.merchant
    if not m.is_active or not card.count or m.promised:      # (one is on its way already)
        return None
    rate = sv.merchant_rate(m)
    if rate <= step:
        return None
    to, saved = rate - step, saves(card.pays, step)
    cheaper = min((o for o in (setup.board if setup else ()) if o.merchant.pk != m.pk and o.rate < rate), key=lambda o: (o.rate, o.lead), default=None)
    text = words(m, card.year, card.given, card.count, rate, to)
    return Lower(m, rate, to, step, card.given, card.count, card.cut, saved, ahead(setup, m.pk, to, monthly, overrides), cheaper, text, wa_link(text, m.phone))


def lowers(user, cards, today, states=None, setup=None):
    """{merchant pk: Lower} for a year's report cards — this year's and last year's only: an older year is no reason to give today."""
    from apps.accounts.models import ServerSettings, UserProfile

    cards = [c for c in cards if c.year >= today.year - 1]
    if not cards:
        return {}
    setup = pl.prepare(user, today, states) if setup is None else setup
    monthly, overrides = pl.saved(UserProfile.objects.filter(user=user).first(), today)
    step = ServerSettings.current().lower_cut
    return {c.merchant.pk: x for c in cards if (x := lower(c, step, setup, monthly, overrides)) is not None}


def _set(m, **what):
    for k, v in what.items():
        setattr(m, k, v)
    Merchant.objects.filter(pk=m.pk).update(**what)
    ready.later(m.user_id)                                   # (an update tells nobody: the plan is made again)


def agree(m, rate):
    """They said yes: this is their cut from now on."""
    _set(m, fee_rate=rate, cut_from=timezone.now(), cut_next=None, cut_next_from=None)


# ── "From next month" ────────────────────────────────────────────────────────

def promise(m, rate, day):
    """They said yes, but from `day`, still to come. Until then it's the cut they have now: with a promise begun before, that one."""
    now, since = m.agreed()
    _set(m, fee_rate=now, cut_from=since, cut_next=rate, cut_next_from=day)


def forget(m):
    """It isn't happening after all: their cut stays as it is."""
    if m.promised:
        _set(m, cut_next=None, cut_next_from=None)


# ── They still take the old one ──────────────────────────────────────────────

@dataclass
class Over:
    """Payments they took more on than the cut agreed with them."""
    merchant: object
    rate: Decimal                # the cut agreed,
    since: object                # …from this moment on
    rows: list                   # [(CardEntry, the % they took, how much too much)], the newest first

    @property
    def total(self):
        return sum((much for _e, _r, much in self.rows), ZERO)

    @property
    def taken(self):
        """The % they took the last time."""
        return self.rows[0][1]

    @property
    def last(self):
        return self.rows[0][0]

    @property
    def text(self):
        e = self.last
        v = {"m": self.merchant.name, "to": pct(self.rate), "r": pct(self.taken), "a": money(e.amount), "x": money(self.total), "d": date_format(timezone.localdate(self.since), "j M"),
             "on": date_format(e.date, "j M"), "n": len(self.rows)}
        if len(self.rows) == 1:
            return _("Hi %(m)s, we agreed on %(to)s%% from %(d)s, but on %(on)s you took %(r)s%% of %(a)s. That's %(x)s too much. Could you give it back with the rest? Thanks!") % v
        return _("Hi %(m)s, we agreed on %(to)s%% from %(d)s, but you took more on my last %(n)s payments. That's %(x)s too much. Could you give it back with the rest? Thanks!") % v

    @property
    def link(self):
        from .watch import wa_link

        return wa_link(self.text, self.merchant.phone)


def over(m):
    """Over for one merchant — None without a cut agreed on a day (Merchant.agreed), or when they've kept to it. What's only the
    amount rounded doesn't count: under ৳2, or under 0.05% of the payment."""
    rate, since = m.agreed()
    if since is None or not m.is_active:
        return None
    rows = []
    for e in CardEntry.objects.filter(merchant=m, kind=EntryKind.MERCHANT, holder__isnull=True, amount__gt=0, created_at__gte=since, date__gte=timezone.localdate(since)) \
            .select_related("card").order_by("-date", "-pk"):
        much = e.fee - sv.q(e.amount * rate / 100)
        if much >= max(Decimal(2), e.amount * ROUNDED / 100):
            rows.append((e, e.fee_rate if e.fee_rate is not None else sv.q(e.fee * 100 / e.amount), much))
    return Over(m, rate, since, rows) if rows else None


def put_right(x):
    """They'll give it back: on those payments their cut is what was agreed, so they owe you the difference with the rest."""
    for e, _taken, _much in x.rows:
        e.fee, e.fee_rate = sv.q(e.amount * x.rate / 100), x.rate
        e.save(update_fields=["fee", "fee_rate"])
