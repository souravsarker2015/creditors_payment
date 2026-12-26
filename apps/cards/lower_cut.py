"""Asking a merchant for a lower cut: what they got from you that year, and what a little less would save.

  · what it would have saved: on each of the year's payments, `step` % of it — never more than the cut taken on that one
  · what it will save: the pay plan from today with their cut that much lower, against the plan as it is. The whole plan is made
    again (with_rate), so when a lower cut makes them the one to use, that's counted too
`step` is the admin's (ServerSettings.lower_cut, 0.25 to begin with). A message is ready to send; once they agree, the new cut is
saved with the moment it was agreed (Merchant.cut_from), and the plan counts it from then on (services.merchant_rate).
"""
import dataclasses
from dataclasses import dataclass
from decimal import Decimal

from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import choice as ch
from . import plan as pl
from . import ready
from . import services as sv
from .models import Merchant

ZERO = Decimal(0)
ONE = Decimal(1)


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


def saves(pays, step):
    """What `step` % less would have saved on these payments: [(amount, cut)]."""
    return sum((min(fee, sv.q(amount * step / 100)) for amount, fee in pays), ZERO)


def with_rate(setup, merchant_pk, rate):
    """The same setup with one merchant's cut changed. (`setup` itself isn't.)"""
    board = ch.order([dataclasses.replace(o, rate=rate) if o.merchant.pk == merchant_pk else o for o in setup.board])
    ways = [pl._way(o) for o in ch.useful(board)]
    new = lambda w: dataclasses.replace(w, rate=rate) if w.merchant is not None and w.merchant.pk == merchant_pk else w
    best = ways[0] if ways else None
    return dataclasses.replace(
        setup, board=board, way=best, lead=best.lead if best else setup.lead, picks={k: new(w) for k, w in setup.picks.items()},
        ways={pk: [*(ways if any(w.route == "merchant" for w in ws) else ()), *(w for w in ws if w.route != "merchant")] for pk, ws in setup.ways.items()},
        backup={k: [pl._way(o) for o in ch.useful([o for o in board if o.merchant.pk not in setup.refused.get(k, ())])] for k in setup.backup})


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
    if not m.is_active or not card.count:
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


def agree(m, rate):
    """They said yes: this is their cut from now on."""
    m.fee_rate, m.cut_from = rate, timezone.now()
    Merchant.objects.filter(pk=m.pk).update(fee_rate=m.fee_rate, cut_from=m.cut_from)
