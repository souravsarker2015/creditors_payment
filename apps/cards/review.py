"""The yearly card review: for each card, what it cost (fees and interest), what it gave back (reward points), how its
bills were paid and how it was used — and, in plain words, whether it's worth keeping and what would save money.

A calendar year at a time (the current one up to today). Everything comes from the same numbers as the card pages:
CardState.events for the costs (services.costs), the bills for how they were paid and how much of the limit each showed
(healthy use, against the card's level today), earns_points for the points.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils.translation import gettext as _, ngettext

from apps.core.templatetags.ui import money

from . import services as sv
from . import watch as wt
from .models import CardEntry, EntryKind

ZERO = Decimal(0)
LATELY = 180         # days: a card used in them isn't "not used this year", however new the year is


@dataclass
class CardYear:
    """One card over one year."""
    card: object
    year: int
    spent: Decimal = ZERO          # purchases, less refunds
    buys: int = 0                  # how many purchases
    cash: Decimal = ZERO           # taken out: to bKash / Nagad, and through merchants
    costs: sv.Costs = field(default_factory=sv.Costs)
    points: int = 0                # earned on what was recorded this year
    lately: bool = False           # bought or taken money with it in the last LATELY days (said before "not used this year")
    points_gone: int = 0           # went unused this year (points_expire_months)
    on_time: int = 0               # bills paid in full by the date
    not_on_time: int = 0           # paid late, only the minimum, or not even that
    waiver: object = None          # the annual fee target (this year, a card in use)
    tips: list = field(default_factory=list)   # (text, link) — the ways it would cost less, most worth it first
    family: dict = field(default_factory=dict)  # of what was spent, each family member's add-on card: name → amount
    flagged: list = field(default_factory=list) # bank charges this year that may be a mistake (watch.fee_flags)
    use: list = field(default_factory=list)     # healthy use: each bill of the year against the limit (services.UseBill)
    target: int = sv.USE_DEFAULT                # …and the card's healthy level

    @property
    def cost(self):
        return self.costs.total

    @property
    def interest(self):
        return self.costs.interest + self.costs.emi_interest

    @property
    def back(self):
        """What the points earned are worth in taka (0 if the card doesn't say what a point is worth)."""
        v = self.card.points_value
        return sv.q(Decimal(self.points) * v) if v and self.points > 0 else ZERO

    @property
    def net(self):
        return self.back - self.cost

    @property
    def used(self):
        return self.spent > 0 or self.cash > 0 or self.buys > 0

    @property
    def bills(self):
        return self.on_time + self.not_on_time

    @property
    def on_time_pct(self):
        return int(self.on_time * 100 / self.bills) if self.bills else None

    # ── Healthy use: what each bill of the year showed against the limit ──
    @property
    def use_avg(self):
        return round(sum(u.pct for u in self.use) / len(self.use)) if self.use else None

    @property
    def use_ok(self):
        return sum(1 for u in self.use if u.ok)

    @property
    def use_tone(self):
        if not self.use:
            return None
        if self.use_ok == len(self.use):
            return "good"
        return "warn" if self.use_ok * 2 >= len(self.use) else "critical"

    @property
    def use_scale(self):
        """The % of the limit the top of its strip stands for: room above the highest bill and the level."""
        top = max([self.target * 2, 20] + [u.pct for u in self.use])
        return min(100, -(-top * 11 // 10))

    @property
    def use_line(self):
        """The level's height on the strip, %."""
        return round(self.target * 100 / self.use_scale)

    @property
    def use_months(self):
        """Jan … Dec: the bill made that month (UseBill), or None — for a strip of 12."""
        by = {u.date.month: u for u in self.use}
        return [(date(self.year, m, 1), by.get(m)) for m in range(1, 13)]

    @property
    def verdict(self):
        """(key, words, tone) — the one-line answer to "is this card worth keeping?"."""
        if not self.used:
            return "idle", _("Not used yet") if self.lately else _("Not used"), "muted"
        if self.not_on_time and self.back >= self.cost:      # interest is only counted once it's recorded: don't call it good
            return "late", _("Bills not paid on time"), "warn"
        if not self.cost:
            return "free", _("Cost you nothing"), "good"
        if self.back >= self.cost:
            return "pays", _("Gave back more than it cost"), "good"
        bad = self.interest > 0 or self.costs.late > 0
        return "costs", _("Cost you %(a)s") % {"a": money(-self.net)}, "critical" if bad else "warn"


@dataclass
class Review:
    year: int
    start: date
    end: date
    cards: list
    years: list                    # the years there's something to review, newest first

    def total(self, name):
        return sum((getattr(c, name) for c in self.cards), ZERO)

    @property
    def spent(self):
        return self.total("spent")

    @property
    def cash(self):
        return self.total("cash")

    @property
    def cost(self):
        return self.total("cost")

    @property
    def interest(self):
        return self.total("interest")

    @property
    def back(self):
        return self.total("back")

    @property
    def net(self):
        return self.back - self.cost

    @property
    def best(self):
        """The card that did best for you (used, and the most back for the least cost)."""
        used = [c for c in self.cards if c.used]
        return max(used, key=lambda c: (c.net, c.spent)) if len(used) > 1 else None

    @property
    def worst(self):
        """The card that cost the most, if any did."""
        out = min(self.cards, key=lambda c: c.net, default=None)
        return out if out and out.net < 0 and len(self.cards) > 1 else None

    @property
    def idle(self):
        return [c for c in self.cards if not c.used and not c.lately]

    @property
    def not_on_time(self):
        return sum(c.not_on_time for c in self.cards)

    # ── Healthy use across the cards ──
    @property
    def use_cards(self):
        """The cards with a limit that had bills this year, the lowest average first."""
        return sorted((c for c in self.cards if c.use), key=lambda c: (c.use_avg, c.card.name.lower()))

    @property
    def use_bills(self):
        return sum(len(c.use) for c in self.cards)

    @property
    def use_ok(self):
        return sum(c.use_ok for c in self.cards)

    @property
    def use_avg(self):
        """The average share of the limit the year's bills showed, every bill of every card counted once."""
        n = self.use_bills
        return round(sum(u.pct for c in self.cards for u in c.use) / n) if n else None

    @property
    def use_tone(self):
        n = self.use_bills
        if not n:
            return None
        return "good" if self.use_ok == n else "warn" if self.use_ok * 2 >= n else "critical"

    @property
    def use_best(self):
        """The card kept lowest (when there's more than one to compare)."""
        cards = self.use_cards
        return cards[0] if len(cards) > 1 else None


def first_shown(years, today):
    """The year a looking-back page opens on: January has nothing to show yet, so the year just ended, when there's something in it."""
    return today.year - 1 if today.month == 1 and today.year - 1 in years else today.year


def years(user, today):
    first = CardEntry.objects.filter(card__user=user, date__lte=today).order_by("date").values_list("date", flat=True).first()
    return list(range(today.year, (first.year if first else today.year) - 1, -1))


def _tips(cy, today):
    c, k, out = cy.card, cy.costs, []
    plan = reverse("card_plan")
    edit = reverse("card_edit", args=[c.pk])
    if cy.flagged:
        out.insert(0, (ngettext("%(n)s bank charge (%(a)s) may be a mistake — ask the bank to take it off.",
                                "%(n)s bank charges (%(a)s) may be a mistake — ask the bank to take them off.", len(cy.flagged)) % {
            "n": len(cy.flagged), "a": money(sum((f.back for f in cy.flagged), ZERO))}, reverse("card_detail", args=[c.pk])))
    if cy.interest > 0:
        out.append((_("%(a)s went on interest. Pay each bill in full by its pay-by date and that's ৳0 — the pay plan "
                      "shows how to get there.") % {"a": money(cy.interest)}, plan))
    if k.late > 0:
        out.append((_("%(a)s in late fees. Paying at least the minimum by the date avoids them — the app emails you before "
                      "each date.") % {"a": money(k.late)}, reverse("card_alerts")))
    if k.annual > 0:
        if cy.waiver and not cy.waiver.done:
            out.append((_("An annual fee of %(a)s was charged. The bank skips it if you reach its target — see how far "
                          "you are below.") % {"a": money(k.annual)}, ""))
        elif not (c.waive_count or c.waive_spend):
            out.append((_("An annual fee of %(a)s was charged. Call the bank and ask for it back — many banks waive it for "
                          "cards used every month. If the bank has a spending target, put it under Edit card and the app "
                          "counts it.") % {"a": money(k.annual)}, edit + "#annual_fee-group"))
    cash_fees = k.card_fee + k.merchant_fee
    if cash_fees > 0:
        out.append((_("%(a)s in fees and merchants' cuts for taking %(c)s out as cash. Cash from a card is the dearest "
                      "money there is — take only what a bill can't wait for.") % {"a": money(cash_fees), "c": money(cy.cash)}, ""))
    if k.foreign > 0:
        out.append((_("%(a)s in fees on dollar purchases. If another card of yours charges less (or none), buy in dollars "
                      "on that one.") % {"a": money(k.foreign)}, ""))
    if cy.points_gone > 0:
        worth = sv.q(Decimal(cy.points_gone) * c.points_value) if c.points_value else None
        out.append(((_("%(n)s reward points went unused (about %(v)s).") % {"n": f"{cy.points_gone:,}", "v": money(worth)} if worth
                     else _("%(n)s reward points went unused.") % {"n": f"{cy.points_gone:,}"})
                    + " " + _("The app warns you a month before any go."), ""))
    if cy.not_on_time:
        out.append((ngettext("%(n)s bill of %(t)s wasn't paid in full by its date.", "%(n)s bills of %(t)s weren't paid in full by their date.",
                             cy.not_on_time) % {"n": cy.not_on_time, "t": cy.bills}, ""))
    if not cy.used and c.is_active and not cy.lately:
        if c.annual_fee:
            out.append((_("Not used this year, but it has an annual fee of %(a)s. Ask the bank to waive it — or close the card "
                          "if you won't need it.") % {"a": money(c.annual_fee)}, reverse("card_close", args=[c.pk])))
        else:
            out.append((_("Not used this year. With no annual fee it costs nothing to keep — its limit is a good backup."), ""))
    if cy.used and c.points_per is None and cy.spent > 0:
        out.append((_("Does this card give reward points? Put the bank's rule under Edit card and the app counts them — "
                      "and what they're worth."), edit + "#points_per-group"))
    if cy.use and cy.use_avg > cy.target:
        out.append((ngettext("Its bill averaged %(p)s%% of the limit — over your %(t)s%%. Paying some before the bill day (not "
                             "just by the pay-by day) brings what the bank reports down; the card page shows how much.",
                             "Its bills averaged %(p)s%% of the limit — over your %(t)s%%. Paying some before each bill day (not "
                             "just by the pay-by day) brings what the bank reports down; the card page shows how much.",
                             len(cy.use)) % {"p": cy.use_avg, "t": cy.target}, reverse("card_detail", args=[c.pk]) + "#use"))
    elif len(cy.use) >= 3 and cy.use_ok == len(cy.use):
        out.append((_("Every bill stayed under your %(t)s%% of the limit — just what lenders like to see.") % {"t": cy.target}, ""))
    if cy.used and cy.bills and not cy.not_on_time and not cy.interest:
        out.append((_("Every bill paid in full on time — no interest at all. Well done!"), ""))
    return out


def review(user, year, today):
    start, end = date(year, 1, 1), min(date(year, 12, 31), today)
    out = []
    for c in sv.user_cards(user):
        st = sv.card_state(c, today)
        cy = CardYear(c, year)
        credits = {m.credit_id for m in c.points_moves.all() if m.credit_id} if c.points_per is not None else set()
        any_event = False
        cy.lately = year == today.year and any(e.entry is not None and e.entry.kind in (EntryKind.SPEND, EntryKind.CASH, EntryKind.MERCHANT)
                                               and today - timedelta(days=LATELY) <= e.date <= today for e in st.events)
        for e in st.events:
            if not (start <= e.date <= end):
                continue
            any_event = True
            x = e.entry
            if x is None or e.kind == "pay_other":
                continue
            if x.kind == EntryKind.SPEND:
                cy.spent += x.amount
                cy.buys += 1
                if x.holder_id:
                    cy.family[x.holder.name] = cy.family.get(x.holder.name, ZERO) + x.amount
            elif x.kind == EntryKind.REFUND and not hasattr(x, "points_credit"):
                cy.spent -= x.amount
                if x.holder_id:
                    cy.family[x.holder.name] = cy.family.get(x.holder.name, ZERO) - x.amount
            elif x.kind in (EntryKind.CASH, EntryKind.MERCHANT):
                cy.cash += x.amount
            if c.points_per is not None:
                cy.points += sv.earns_points(c, x, credits)
        cy.costs = sv.costs(st.events, start, end)
        for b in st.bills:
            if start <= b.due <= end and b.status in (sv.PAID, sv.LATE, sv.PARTIAL, sv.MISSED) and (b.status == sv.PAID or b.due < today):
                if b.status == sv.PAID:
                    cy.on_time += 1
                else:
                    cy.not_on_time += 1
        if c.points_expire_months:
            cy.points_gone = sum(n for last, n in sv.points_state(c, today).gone if start <= last <= end)
        if year == today.year and c.is_active:
            cy.waiver = sv.waiver(c, today)
        if not (any_event or cy.bills or (year == today.year and c.is_active)):
            continue                  # a card not around that year
        if c.limit:
            cy.target, t = st.target, st.target_amount
            cy.use = [sv.UseBill(b.date, b.closing, max(0, min(100, int(max(b.closing, ZERO) * 100 / c.limit))), b.closing <= t)
                      for b in st.bills if start <= b.date <= end]
        cy.spent = max(cy.spent, ZERO)
        cy.family = {k: v for k, v in sorted(cy.family.items(), key=lambda t: -t[1]) if v > 0}
        cy.flagged = [f for f in wt.fee_flags(st, today) if start <= f.entry.date <= end]
        cy.tips = _tips(cy, today)
        out.append(cy)
    order = {"costs": 0, "late": 1, "idle": 2, "pays": 3, "free": 4}
    out.sort(key=lambda cy: (order[cy.verdict[0]], cy.net, -cy.spent))
    return Review(year, start, end, out, years(user, today))
