"""Credit card warnings: what needs doing, in plain words, worked out from the
same numbers the card pages show. The cards dashboard shows them, and they are
emailed (email.py) the first time the app is opened each day — but only the
ones not emailed before, so the same thing never comes twice.

Each warning has a key. A bill gets a new key at each step as its date comes
near (a new bill · a week · 3 days · tomorrow · today · missed), so each step
is said once, and nothing else is repeated.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Q
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from apps.core.once import share_out
from apps.core.templatetags.ui import dollars, money

from .held import saved_plan
from . import closing as cl
from . import rules
from . import services as sv
from . import merchant_mail as mmail
from . import watch as wt
from .models import Card, CardChange, CardEntry, CardRepeat, EntryKind

ZERO = Decimal(0)
SOON = sv.SOON_DAYS
LEVELS = {"critical": 0, "warn": 1, "info": 2, "good": 3}
PRICE_DAYS = 40            # a new price is worth a word this long after the charge


@dataclass
class Alert:
    key: str               # one email per key
    level: str             # critical · warn · info · good (good news: a target reached)
    title: str             # the headline: what's wrong
    text: str              # what it means, and what to do
    url: str
    action: str = ""       # the button: "Pay ৳2,00,000"
    action_url: str = ""
    when: date = None      # for ordering: soonest first
    email: bool = True     # worth an email (some are only for the dashboard)
    dashboard: bool = True
    posts: list = None     # done from the warning itself, on the app's pages: [(button, address, {field: value})]
    new: bool = False      # not emailed before (set by email.py)

    @property
    def external(self):
        """The button opens another site (a WhatsApp message, ready to send), not a page of the app."""
        return self.action_url.startswith("https://")


@dataclass
class Ready:
    """Bills due within a week against the money you have for them."""
    due: Decimal = ZERO          # left to pay on bills due within SOON days (late ones too)
    by: date = None              # the latest of those due dates
    bills: list = field(default_factory=list)   # CardStates with such a bill
    wallets: Decimal = ZERO      # in your wallets now (those in use, above zero)
    merchants: Decimal = ZERO    # merchants owe you
    room: list = field(default_factory=list)    # (card, free) other cards with room, most first
    late: bool = False           # every one of them is past its day: "by 20 Dec" makes no sense any more

    @property
    def have(self):
        return self.wallets + self.merchants

    @property
    def short(self):
        return max(self.due - self.have, ZERO)

    @property
    def spare(self):
        return max(self.have - self.due, ZERO)


def _d(d, fmt="j M"):
    return date_format(d, fmt)


def merchant_step(days, mdays):
    """A merchant's money coming due: emailed a week before, on each of the admin's days for merchants (2, 1…), on the
    day and once late — the same days the merchant hears (merchant_mail)."""
    if days < 0:
        return "late"
    if days == 0:
        return "today"
    near = [d for d in mdays if days <= d]
    if near:
        return str(min(near))
    return "7" if days <= SOON else "new"


def _step(days):
    """Which step of a coming date this is: each one is emailed once."""
    if days < 0:
        return "late"
    if days == 0:
        return "today"
    if days == 1:
        return "1"
    if days <= 3:
        return "3"
    if days <= SOON:
        return "7"
    return "new"


def _in_days(days, d):
    if days == 0:
        return _("today")
    if days == 1:
        return _("tomorrow")
    return ngettext("in %(n)s day (%(d)s)", "in %(n)s days (%(d)s)", days) % {"n": days, "d": _d(d, "D, j M")}


def ready(user, today, states, merchants, plan=None):
    from apps.wallets.models import Wallet
    from apps.wallets.services import balances

    r = Ready()
    for s in states:
        b = s.to_pay
        if b and b.days <= SOON:
            r.due += b.left
            r.bills.append(s)
            r.by = max(r.by or b.due, b.due)
    if not r.bills:
        return r
    r.late = r.by < today
    held = balances(user)
    r.wallets = sum((max(held.get(w.pk, w.opening_balance), ZERO) for w in Wallet.objects.filter(user=user, is_active=True)), ZERO)
    # …not what a merchant usually takes longer to give back than there is time (turnaround.py)
    late = plan.setup.arrivals if plan is not None and plan.setup is not None else {}
    r.merchants = sum((max(m.owed - sum((a for day, a, _c in late.get(m.merchant.pk, ()) if day >= r.by), ZERO), ZERO) for m in merchants if m.owed > 0), ZERO)
    due_cards = {s.card.pk for s in r.bills}
    r.room = sorted(((s.card, s.available) for s in states
                     if s.card.usable and s.card.pk not in due_cards and s.available is not None and s.available > 0),
                    key=lambda t: -t[1])
    return r


def pl_fresh(states, plan, today):
    from . import plan as pl

    return pl.fresh_bills(states, plan, today) if plan is not None else []


def _plan_for(user, today, states, merchants):
    """The pay plan worked out — None without a profile."""
    from apps.accounts.models import UserProfile

    from . import plan as pl

    profile = UserProfile.objects.filter(user=user).first()
    if profile is None:
        return None
    return pl.simulate_kept(pl.prepare(user, today, states, merchants), *pl.saved(profile, today))


def cover_line(f):
    """How the pay plan pays a new bill (plan.FreshBill), in one sentence — "" without a plan."""
    if f.bill is None:
        return ""
    if f.all_own:
        return _("Your pay plan covers it from your own money.")
    bits = []
    if f.own >= 1:
        bits.append(_("%(a)s from your own money") % {"a": money(f.own)})
    for m, a in f.merchants:
        bits.append(_("%(a)s that %(m)s owes you") % {"a": money(a), "m": m.name})
    for p in f.rolls:
        if p.route == "card":
            bits.append(_("%(a)s straight from %(c)s") % {"a": money(p.amount), "c": p.card.name})
        elif p.merchant or p.wallet:
            bits.append(_("%(a)s through %(c)s and %(m)s, from %(d)s") % {"a": money(p.amount), "c": p.card.name, "m": (p.merchant or p.wallet).name,
                                                                            "d": _d(p.start)})
        else:
            bits.append(_("%(a)s through %(c)s and a merchant, from %(d)s") % {"a": money(p.amount), "c": p.card.name, "d": _d(p.start)})
    line = _("Your pay plan covers it: %(list)s.") % {"list": ", ".join(bits)} if bits else ""
    if f.short >= 1:
        line = (line + " " if line else "") + _("%(a)s isn't covered yet — put in more of your own money, or ask the bank about EMI.") % {
            "a": money(f.short)}
    return line


KEPT_DAYS = 3        # money you kept for a bill: a word this many days before its pay-by date


def plan_steps(user, today, states, merchants, plan=None):
    """The pay plan's "through another card" steps whose days have come: one email the day they open, and one more on
    the last day — "UCB: pay Rahim ৳1,85,988 by card, any day until 23 Dec". Only emailed: the dashboard's Pay plan
    shows them already."""
    from urllib.parse import urlencode

    from . import plan as pl

    if not states:
        return []
    if plan is None:
        plan = _plan_for(user, today, states, merchants)
        if plan is None:
            return []
    out = (payday_step(today, plan) or pace_step(today, plan)) + year_end_step(user, today, states, plan) + guard_step(today, states, plan)
    for m in plan.months[:2]:
        for g in m.glance:
            if g.tells and today == g.tell_from:
                # the day before it opens: a ready WhatsApp heads-up, so the merchant expects the money and the bill
                out.append(Alert(f"tell:{g.card.pk}:{'-'.join(str(c.pk) for c, _a in g.bills)}:{g.start:%Y%m%d}", "info",
                                 _("Tomorrow: %(c)s → %(m)s — tell them it's coming") % {"c": g.card.name, "m": g.merchant.name},
                                 _("From tomorrow you pay %(m)s %(t)s by card for %(bills)s. A WhatsApp message now lets them get ready.") % {
                                     "m": g.merchant.name, "t": money(g.charge),
                                     "bills": ", ".join(_("the %(c)s bill %(a)s") % {"c": c.name, "a": money(a)} for c, a in g.bills)},
                                 reverse("card_plan") + "#glance", _("Send on WhatsApp"), g.tell_link, today, dashboard=False))
            if g.kind == "held":
                b, p = g.items[0]
                if g.kept and (b.due - today).days > KEPT_DAYS:
                    continue                               # you kept it for this bill yourself: a word only when it's nearly due
                out.append(Alert(f"plan:held:{g.wallet.pk}:{b.card.pk}:{b.due:%Y%m%d}", "critical" if b.due <= today else "warn",
                                 _("%(a)s is waiting in %(w)s: pay the %(c)s bill") % {"a": money(g.sent), "w": g.wallet.name, "c": b.card.name},
                                 (_("You kept it for this bill. Pay by %(d)s.") if g.kept else
                                  _("It came out of a card and hasn't gone to a bill yet. Pay by %(d)s.")) % {"d": _d(b.due)},
                                 reverse("card_plan") + "#glance", _("Record the payment"), pl.held_done(b, p, reverse("card_plan") + "#glance"), b.due,
                                 dashboard=False))
                continue
            if g.kind != "roll" or not g.start <= today <= g.on:
                continue
            last = today == g.on
            key = f"plan:{g.card.pk}:{'-'.join(str(c.pk) for c, _a in g.bills)}:{g.on:%Y%m%d}" + (":last" if last else "")
            if g.missed:
                # the planned day has passed: the plan has found the way for today — said once, not every day until it's done
                key = f"plan:missed:{'-'.join(str(c.pk) for c, _a in g.bills)}:{g.due:%Y%m%d}"
            when = _("today") if last else _("any day until %(d)s") % {"d": _d(g.on)}
            bills = ", ".join(_("the %(c)s bill %(a)s") % {"c": c.name, "a": money(a)} for c, a in g.bills)
            back = _("Clear it with the %(c)s bill by %(d)s.") % {"c": g.card.name, "d": _d(g.back_by)}
            first = " ".join(_("First pay the %(c)s bill due %(d)s.") % {"c": x.card.name, "d": _d(x.due)} for x in g.after)
            plan_url = reverse("card_plan") + "#glance"
            if g.route == "card":
                title = _("%(c)s: pay %(a)s of your bills from it, %(when)s") % {"c": g.card.name, "a": money(g.amount), "when": when}
                text = _("It pays %(bills)s straight from %(c)s; %(t)s goes on the card, fee %(f)s.") % {
                    "bills": bills, "c": g.card.name, "t": money(g.charge), "f": money(g.cut)}
                if len(g.items) == 1:
                    b, p = g.items[0]
                    act, act_url = _("Paid with %(c)s") % {"c": g.card.name}, reverse("card_entry_add", args=[b.card.pk, "pay"]) + "?" + urlencode(
                        {"source": "card", "from_card": p.card.pk, "amount": f"{p.amount:f}", "next": plan_url})
                else:
                    act, act_url = _("Open the pay plan"), plan_url
            elif g.route == "wallet":
                b, p = g.items[0]                          # never put together: each is its own step
                title = _("%(c)s: send %(t)s to %(w)s, %(when)s") % {"c": g.card.name, "t": money(g.sent), "w": g.wallet.name, "when": when}
                text = _("Then pay %(bills)s from %(w)s. Both charges together: %(f)s. Any day until %(d)s keeps every card within its limit.") % {
                    "bills": bills, "w": g.wallet.name, "f": money(g.cut), "d": _d(g.on)}
                if g.piece:
                    text = g.piece_text + ". " + text
                act, act_url = _("Done — sent to %(w)s") % {"w": g.wallet.name}, pl.wallet_done(b, p, plan_url)
            else:
                who = g.merchant.name if g.merchant else _("a merchant")
                title = _("%(c)s: pay %(m)s %(t)s by card, %(when)s") % {"c": g.card.name, "m": who, "t": money(g.charge), "when": when}
                text = _("They pay %(bills)s — or give you the cash for it. Any day until %(d)s keeps every card within its limit.") % {
                    "bills": bills, "d": _d(g.on)}
                if len(g.items) == 1:
                    b, p = g.items[0]
                    q = {"amount": f"{p.charge:f}", "then": "bill", "then_card": b.card.pk, "then_amount": f"{p.amount:f}", "next": plan_url}
                    if p.merchant:
                        q["merchant"] = p.merchant.pk
                    act, act_url = _("Done — they paid the bill"), reverse("card_entry_add", args=[p.card.pk, "merchant"]) + "?" + urlencode(q)
                else:
                    act, act_url = _("Open the pay plan"), plan_url
            level = "warn"
            if g.missed:
                level = "critical"
                v = {"b": ", ".join(c.name for c, _a in g.bills), "c": g.card.name, "d": _d(g.due),
                     "due": (_("was due %(d)s") if g.late else _("due %(d)s")) % {"d": _d(g.due)}}
                if g.route == "card":
                    title = _("Missed the day — today: pay %(a)s of the %(b)s bill from %(c)s (%(due)s)") % {**v, "a": money(g.amount)}
                elif g.route == "wallet":
                    title = _("Missed the day — today: send %(a)s from %(c)s to %(w)s for the %(b)s bill (%(due)s)") % {
                        **v, "a": money(g.sent), "w": g.wallet.name}
                    text = _("Then pay %(bills)s from %(w)s. Both charges together: %(f)s.") % {"bills": bills, "w": g.wallet.name, "f": money(g.cut)}
                else:
                    title = _("Missed the day — today: %(c)s, pay %(m)s %(t)s by card for the %(b)s bill (%(due)s)") % {
                        **v, "m": g.merchant.name if g.merchant else _("a merchant"), "t": money(g.charge)}
                    text = _("They pay %(bills)s — or give you the cash for it.") % {"bills": bills}
                hurry = (_("It's late already: ask them to pay the bank today.") if g.route == "merchant" and g.late else
                         _("Ask them to pay it today — tell them it has to reach the bank by %(d)s.") % {"d": _d(g.due)}
                         if g.route == "merchant" else "" if g.route == "wallet" else _("Paying it straight from the card reaches the bank at once."))
                text = _("It was planned for %(p)s.") % {"p": _d(g.planned)} + " " + text + " " + hurry
            out.append(Alert(key, level, title, " ".join(x for x in (first, text, back) if x), plan_url, act, act_url, g.on,
                             dashboard=False))
    return out


CHECK_DAYS = 10      # the word about last month's charges stays this many days


def offer_steps(user, today, days):
    """A saved card offer (offers.py) about to end."""
    from . import offers as of

    out = []
    for x in of.live(user, today):
        if x.offer.until is None or x.left > days or x.used_up:          # all used: nothing left to lose
            continue
        title = (_("Last day: %(what)s at %(shop)s") if not x.left else _("Ends tomorrow: %(what)s at %(shop)s") if x.left == 1 else
                 _("Ends %(d)s: %(what)s at %(shop)s")) % {"what": x.what, "shop": x.offer.shop, "d": _d(x.offer.until)}
        used = f"{x.used_text}. " if x.used_text else _("You haven't used it yet. ") if not x.uses else ""
        if x.more:
            used += _("About %(a)s more shopping there gets the rest. ") % {"a": money(x.more)}
        out.append(Alert(f"cardoffer:{x.offer.pk}:{x.offer.until:%Y%m%d}", "info", title, used
                         + _("With %(who)s. Worth it only for something you were going to buy anyway.") % {"who": x.names}, reverse("card_offers"),
                         _("See the offers"), reverse("card_offers"), x.offer.until))
    return out


def charge_steps(user, today):
    """What's worth a word about the charges you've saved (charges.py): an offer that begins today, one about to end, and
    a card linked to a wallet yesterday — the full amount can go from now."""
    from apps.accounts.models import ServerSettings

    from . import charges as chg

    out, url = [], reverse("card_charges")
    for o in chg.offers(user, today, starting=True):
        ids = "-".join(str(r.pk) for r in o.rules)
        until = _(" Until %(d)s.") % {"d": _d(o.until)} if o.until else ""
        out.append(Alert(f"offer:{ids}:{today:%Y%m%d}:start", "info",
                         _("%(names)s: %(what)s from today") % {"names": o.names(), "what": o.what},
                         _("The offer you saved has begun.") + until + " " + _("The app counts with it on those days."), url,
                         _("See the charges"), url, today))
    for o in chg.offers(user, today, ends_within=ServerSettings.current().offer_end_days):
        if o.start == today:
            continue                                     # said above already, with its last day
        days = (o.until - today).days
        ids = "-".join(str(r.pk) for r in o.rules)
        r = o.rules[0]
        back = ch_text(r) if len(o.rules) == 1 else ""
        title = (_("Last day: %(names)s — %(what)s") if not days else _("Ends tomorrow: %(names)s — %(what)s") if days == 1 else
                 _("Ends %(d)s: %(names)s — %(what)s")) % {"names": o.names(), "what": o.what, "d": _d(o.until)}
        out.append(Alert(f"offer:{ids}:{o.until:%Y%m%d}:end", "warn", title,
                         (_("After %(d)s it's back to %(was)s.") % {"d": _d(o.until), "was": back} if back else
                          _("After %(d)s the usual charges are back.") % {"d": _d(o.until)})
                         + " " + _("If you need to move money, this is the time — moving a bill doesn't pay it off, though."), url,
                         _("See the charges"), url, o.until))
    out += offer_steps(user, today, ServerSettings.current().offer_end_days)
    for x in chg.opened_links(user):
        out.append(Alert(f"link:{x.card_id}:{x.wallet_id}:{x.linked_at:%Y%m%d}", "info",
                         _("%(c)s → %(w)s: the full amount can go now") % {"c": x.card.name, "w": x.wallet.name},
                         _("The first %(h)s hours after linking them are over.") % {"h": ServerSettings.current().mfs_link_hours}, url,
                         _("Send money"), reverse("card_entry_add", args=[x.card_id, "cash"]) + f"?wallet={x.wallet_id}", today))
    day = ServerSettings.current().charge_check_day
    if day and day <= today.day < day + CHECK_DAYS:                          # last month's statements are out: did the charges match?
        from . import charge_check as cc

        m = cc.waiting(user, today)
        if m is not None:
            url = reverse("card_charge_check") + f"?month={m.start:%Y-%m}"
            out.append(Alert(f"chargecheck:{m.start:%Y%m}", "info", _("Did %(m)s's charges match?") % {"m": date_format(m.start, "F")},
                             ngettext("%(n)s way of moving money to check: %(a)s in charges. One tap when it matches.",
                                      "%(n)s ways of moving money to check: %(a)s in charges. One tap each when they match.", m.left) % {
                                 "n": m.left, "a": money(m.recorded)}, url, _("Check them"), url, today))
    return out


def ch_text(rule):
    """The usual charge of a rule, without its offer."""
    from .charges import Charge

    return " · ".join(Charge(rule.rate, "rule", rule).parts())


def emi_step(today, plan):
    """A bill that EMI would clearly cost less for, while there's time to call the bank (emi_compare.tip) — once a bill."""
    from . import emi_compare as ec

    t = ec.tip(plan, today)
    if t is None:
        return []
    c, o = t.bill.card, t.option
    url = reverse("card_emi_compare") + f"?bill={t.key}"
    v = {"c": c.name, "a": money(t.amount), "s": money(o.saves.quantize(Decimal(1))), "n": o.months, "e": money(o.each), "d": _d(t.bill.due),
         "b": t.terms.bank.name if t.known else "", "r": f"{Decimal(t.terms.rate).normalize():f}", "f": f"{Decimal(t.terms.fee).normalize():f}"}
    text = (_("By %(b)s's terms: %(a)s over %(n)s months, %(e)s a month. Ask the bank before %(d)s.") if t.known else
            _("Even if the bank takes %(r)s%% a year and a %(f)s%% fee: %(a)s over %(n)s months, %(e)s a month. Ask the bank its rate before %(d)s.")) % v
    return [Alert(f"emi:{c.pk}:{t.bill.date.isoformat()}", "info", _("EMI could save you about %(s)s on the %(c)s bill") % v, text, url,
                  _("Compare"), url, t.bill.due)]


def pace_step(today, plan):
    """The last week of the month, when some of this month's bills still wait for your own money: "December:
    ৳12,000 of your own money still to put in". Emailed once a month; on the dashboard until it's paid."""
    from urllib.parse import urlencode

    from . import plan as pl

    pc = pl.pace(plan, today)
    if pc is None or not pc.behind:
        return []
    each = " · ".join(_("%(c)s %(a)s by %(d)s") % {"c": c.name, "a": money(a), "d": _d(d)} for c, a, d in pc.bills)
    title = _("%(m)s: %(a)s of your own money still to put in") % {"m": date_format(pc.month, "F"), "a": money(pc.left)}
    text = (_("You planned %(meant)s this month; %(so_far)s is in so far.") % {"meant": money(pc.meant), "so_far": money(pc.so_far)}
            + " " + each + ". " + _("Not this month? Change the month's amount on the pay plan — it works the rest out again."))
    plan_url = reverse("card_plan") + "#own"
    if len(pc.bills) == 1:
        c, a, _d2 = pc.bills[0]
        act, act_url = _("Pay %(a)s") % {"a": money(a)}, reverse("card_entry_add", args=[c.pk, "pay"]) + "?" + urlencode(
            {"amount": f"{a:f}", "next": reverse("card_plan") + "#glance"})
    else:
        act, act_url = _("Open the pay plan"), reverse("card_plan") + "#glance"
    return [Alert(f"plan:pace:{pc.month:%Y-%m}", "warn", title, text, plan_url, act, act_url, min(d for _c, _a, d in pc.bills))]


PAYDAY_DAYS = 7          # the payday reminder stays on the dashboard this many days (while there's still something to pay)


def payday_step(today, plan):
    """On payday (card_plan["payday"]): what to pay from the money that has just come — the plan's own money for the
    bills due before the next payday. "Payday: put ৳30,000 on City Amex". Emailed once each payday; on the dashboard
    for PAYDAY_DAYS days, until it's paid (what's paid comes off by itself: the plan counts it)."""
    from urllib.parse import urlencode

    from . import plan as pl

    if not plan.months or not plan.payday:
        return []
    pd = pl.payday_in(today, plan.payday)
    if pd > today:                                             # this month's hasn't come: the last one was last month's
        pd = pl.payday_in(today.replace(day=1) - timedelta(days=1), plan.payday)
    if (today - pd).days > PAYDAY_DAYS:
        return []
    nxt = next((m.payday for m in plan.months if m.payday and m.payday > pd), None)
    pays = {}
    for m in plan.months[:3]:
        for b in m.bills:
            if nxt is not None and b.due >= nxt:
                continue
            for p in b.parts:
                if p.kind == "own" and p.amount >= 1:
                    by = b.early_by if p.before else b.due          # before the bill day (healthy use), else its pay-by date
                    c, a, due = pays.get(b.card.pk, (b.card, ZERO, by))
                    pays[b.card.pk] = (c, a + p.amount, min(due, by))
    if not pays:
        return []
    rows = sorted(pays.values(), key=lambda x: x[2])
    total = sum((a for _c, a, _d2 in rows), ZERO)
    plan_url = reverse("card_plan") + "#glance"
    if len(rows) == 1:
        c, a, due = rows[0]
        title = _("Payday: put %(a)s on %(c)s") % {"a": money(a), "c": c.name}
        act, act_url = _("Paid it"), reverse("card_entry_add", args=[c.pk, "pay"]) + "?" + urlencode({"amount": f"{a:f}", "next": plan_url})
    else:
        title = _("Payday: %(a)s for your cards") % {"a": money(total)}
        act, act_url = _("Open the pay plan"), plan_url
    each = " · ".join(_("%(c)s %(a)s by %(d)s") % {"c": c.name, "a": money(a), "d": _d(due)} for c, a, due in rows)
    text = each + ". " + _("That's your own money in the pay plan — paid now, no merchant's cut on it. What you've paid already isn't asked again.")
    return [Alert(f"plan:payday:{pd:%Y%m%d}", "info", title, text, plan_url, act, act_url, pd)]


def income_step(user, today):
    """Money came in: how much of it is for the cards? (salary.py) — emailed once; the pages ask it themselves (_salary_ask.html)."""
    from . import salary as sl

    data = saved_plan(user)
    said = sl.words(user, today, data)
    if said is None:
        return []
    t = sl.waiting(user, today, data)[0]
    url = reverse("card_plan") + "#income"
    return [Alert(f"income:{t.date:%Y%m%d}:{t.amount:.0f}", "info", *said, url, _("Answer"), url, t.date, dashboard=False)]


def shop_step(user, today, states):
    """This month's card shopping over the usual month, or an amount of your own nearly used (shop_limit.py). Once each a month."""
    from . import shop_limit as sh

    data = saved_plan(user)
    s = sh.month(user, states, today, data) if states and not sh.setting(data)[1] else None
    if s is None or not s.state:
        return []
    title, text = sh.words(s)
    url = reverse("card_dashboard") + "?tab=spend#shop"
    return [Alert(f"shop:{today:%Y-%m}:{s.key}", "warn" if s.state == "over" else "info", title, text, url, _("See the month"), url, today)]


def back_steps(user, today, merchants, plan=None):
    """Paid a merchant by card, nothing written after it: "Did Rahim give you the ৳1,40,000?" (open_money.py) — once, and
    again when a "not yet" is over. The dashboard, the plan and the today page ask it themselves (_money_back.html). In the
    last week before it's needed the merchant's own warning says it (build)."""
    from . import open_money as om

    from . import claims

    if claims.waiting_ids(user):                     # they say it's given: that's asked instead
        said = {w.merchant.pk for w in claims.waiting(merchants)}
        merchants = [r for r in merchants if r.merchant.pk not in said]
    data = saved_plan(user)
    url = reverse("card_today") + "#back"
    counts = plan is not None and any(p.kind == "merchant" for b in plan.bills for p in b.parts)
    return [Alert(b.key, "warn", _("Did %(m)s give you the %(a)s?") % {"m": b.merchant.name, "a": money(b.amount)},
                  (_("You paid them by card on %(d)s and nothing is written after it, so the pay plan counts on that money for the %(c)s bill due %(due)s. "
                     "Got it, or used it already? One tap keeps the plan right.") if counts else
                   _("You paid them by card on %(d)s and nothing is written after it. It's needed for the %(c)s bill due %(due)s. One tap: yes, not yet, or they keep it for the bill.")) % {
                       "d": _d(b.last), "c": b.card.name, "due": _d(b.needed_by)}, url, _("Answer"), url, today, dashboard=False)
            for b in om.waiting([r for r in merchants if r.days is None or r.days > SOON], today, data) if not b.told]      # (told: promise.py said it)


CUT_DAYS = 5             # a promised cut has begun: said in its first days


def cut_steps(merchants, today):
    """A lower cut a merchant promised (lower_cut.py): the day it begins — and when they take more than was agreed."""
    from . import lower_cut as lc

    out = []
    for r in merchants:
        m, url = r.merchant, reverse("card_merchant_detail", args=[r.merchant.pk]) + "#cut"
        if not m.is_active:
            continue
        if m.cut_next is not None and m.cut_next_from and 0 <= (today - m.cut_next_from).days < CUT_DAYS:
            out.append(Alert(
                f"cutfrom:{m.pk}:{m.cut_next_from.isoformat()}", "info",
                _("%(m)s takes %(r)s%% from now on") % {"m": m.name, "r": lc.pct(m.cut_next)},
                _("They promised it from %(d)s; before that it was %(o)s%%. The pay plan counts it already. If they still take the old one, you're told.") % {
                    "d": _d(m.cut_next_from), "o": lc.pct(m.fee_rate)}, url, _("See %(m)s") % {"m": m.name}, url, m.cut_next_from))
        if (x := lc.over(m)) is not None:
            out.append(Alert(
                f"cutover:{x.last.pk}", "warn",
                _("%(m)s took %(r)s%%, not the %(to)s%% you agreed on") % {"m": m.name, "r": lc.pct(x.taken), "to": lc.pct(x.rate)},
                _("That's %(x)s too much. Ask for it back, or say it's their new cut. One tap keeps the plan right.") % {"x": money(x.total)},
                url, _("Answer"), url, x.last.date))
    return out


def risk_steps(merchants, today):
    """Too much of your money with one merchant (risk.py): once, and again each week it stays so."""
    from . import risk

    year, week, _wd = today.isocalendar()
    out = []
    for r in merchants:
        if r.owed < 1 or (x := risk.level(r)) is None or x.over < 1:
            continue
        url = reverse("card_merchant_detail", args=[r.merchant.pk]) + "#limit"
        out.append(Alert(
            f"hold:{r.merchant.pk}:{year}-{week}", "warn",
            _("Too much with %(m)s: %(x)s over your limit") % {"m": r.merchant.name, "x": money(x.over)},
            _("They hold %(h)s, and you set %(l)s as the most. Get some of it back before you pay them again, or use someone else for the next bill.") % {
                "h": money(x.held), "l": money(x.limit)}, url, _("See %(m)s") % {"m": r.merchant.name}, url, today))
    return out


def ask_steps(user, today):
    """A bill a merchant was to pay, or cash they were to hand back, marked done on its day: from the day after, "Did
    Rahim pay it?" — emailed once; the dashboard, the plan and the today page ask it themselves (_merchant_ask.html)."""
    from apps.accounts.models import UserProfile

    from . import plan as pl

    profile = UserProfile.objects.filter(user=user).first()
    url = reverse("card_today") + "#asks"
    out = []
    for e in pl.merchant_asks(user, today, profile.card_plan if profile else None):
        if e.ask == "back":
            out.append(Alert(
                f"askback:{e.pk}", "info",
                _("Did %(m)s hand you the %(a)s?") % {"m": e.merchant.name, "a": money(e.amount)},
                _("Marked received on %(d)s%(w)s. One tap: on time, later or not yet — so your wallet and %(m)s's record are right.") % {
                    "d": _d(e.date), "w": (_(", into %(w)s") % {"w": e.wallet.name}) if e.wallet else "", "m": e.merchant.name},
                url, _("Answer"), url, e.date, dashboard=False))
        else:
            out.append(Alert(
                f"ask:{e.pk}", "info",
                _("Did %(m)s pay the %(card)s bill?") % {"m": e.merchant.name, "card": e.card.name},
                _("%(a)s, marked paid on %(d)s — pay by %(due)s. One tap: on time, later or not yet. It keeps %(m)s's record right, so the plan knows how early to ask them.") % {
                    "a": money(e.amount), "d": _d(e.date), "due": _d(e.due), "m": e.merchant.name},
                url, _("Answer"), url, e.date, dashboard=False))
    return out


def _dormant():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().card_dormant_months


def idle_step(c, z, today):
    """A card nobody uses (closing.idle): one word before it counts as dormant, one when it does, one before the bank may switch it off."""
    title = (_("%(card)s: never used since you got it") if z.never else _("%(card)s: not used since %(d)s")) % {"card": c, "d": _d(z.last, "j M Y")}
    text = {
        "near": _("On %(on)s the bank marks a card this quiet as dormant. A small purchase keeps it in use."),
        "dormant": _("The bank may have marked it as dormant by now. A small purchase brings it back, or ask the bank."),
        "off": _("After %(off)s the bank may switch it off for good. Want to keep it? Tell the bank, or buy something small."),
    }[z.stage] % {"on": _d(z.on, "j M Y"), "off": _d(z.off, "j M Y")}
    if c.annual_fee:
        text += " " + _("Not worth its %(a)s a year? Close it.") % {"a": money(c.annual_due)}
    else:
        text += " " + _("Don't need it? Close it.")
    return Alert(f"idle:{c.pk}:{z.last.isoformat()}:{z.stage}", "info", title, text, reverse("card_close", args=[c.pk]), _("Close this card"),
                 reverse("card_close", args=[c.pk]), today)


def _use_days():
    from apps.accounts.models import ServerSettings

    return ServerSettings.current().card_use_days


def waive_settings():
    """(the days before the fee bill to remind on, largest first; a monthly word when behind?) — set by an admin."""
    from apps.accounts.models import ServerSettings, day_list

    st = ServerSettings.current()
    try:
        days = day_list(st.card_waive_days)
    except ValueError:
        days = []
    return days, st.card_waive_pace


PACE_AFTER = 60       # the monthly "behind" word waits this many days into the card's year


def waive_alert(w, today, settings, url):
    """The one reminder for a card's annual-fee target today, or None.

    * reached: good news, once a year (the fee should be skipped — and what to do if it's charged anyway);
    * short of it, the fee bill within one of the admin's days (60, 30, 14, 7, 3…): how many more by when, once
      for each of those days (warn from 14 days);
    * short of it before those, well behind an even pace: once a month (if the admin keeps it on).
    Not when the regular charges still to come reach it by themselves."""
    days, pace = settings
    c = w.card
    fee, end = w.fee_text, _d(w.end)
    url = url + "#waiver"
    if w.done:
        return Alert(
            f"waived:{sv.fee_key(c)}:{w.bill.isoformat()}", "good",
            _("%(card)s: target reached — no %(fee)s annual fee this year") % {"card": c, "fee": fee},
            _("%(have)s since %(start)s. The bank should skip the fee on the %(bill)s bill. If it's charged anyway, the app "
              "points it out — call the bank and ask for it back.") % {
                "have": _have(w), "start": _d(w.start), "bill": _d(w.bill)},
            url, when=w.end)
    if w.will_do:
        return None
    action, action_url = _("Record a purchase"), reverse("card_entry_add", args=[c.pk, "spend"]) + (f"?holder={sv.fee_for(c).pk}" if sv.fee_for(c) else "")
    near = [m for m in days if w.days_left <= m]
    if near:
        m = min(near)
        return Alert(
            f"waive:{sv.fee_key(c)}:{w.bill.isoformat()}:{m}", "warn" if m <= 14 else "info",
            _("%(card)s: %(left)s by %(date)s skips the %(fee)s fee") % {"card": c, "left": w.left_text, "date": end, "fee": fee},
            _("So far: %(have)s.") % {"have": _have(w)} + " " + w.text,
            url, action, action_url, w.end)
    if pace and w.pace == "behind" and (today - w.start).days >= PACE_AFTER:
        return Alert(
            f"waivepace:{sv.fee_key(c)}:{today:%Y-%m}", "info",
            _("%(card)s: a little behind on skipping the %(fee)s fee") % {"card": c, "fee": fee},
            _("So far: %(have)s, with %(m)s months to go.") % {"have": _have(w), "m": w.months_left} + " " + w.text,
            url, action, action_url, w.end, dashboard=False)
    return None


def _have(w):
    """"7 of 18 purchases and ৳42,000 of ৳3,00,000" — where it stands."""
    parts = []
    if w.need_count:
        parts.append(ngettext("%(c)s of %(n)s purchase", "%(c)s of %(n)s purchases", w.need_count) % {"c": w.count, "n": w.need_count})
    if w.need_spend:
        parts.append(_("%(a)s of %(b)s spent") % {"a": money(w.spent), "b": money(w.need_spend)})
    return (_(" or ") if w.either else _(" and ")).join(parts)


def use_words(s, today):
    """The numbers a healthy-use reminder speaks of (an alert, the bell)."""
    days = (s.next_bill - today).days
    return {"card": s.card, "pct": s.use_pct, "t": s.target, "a": money(s.to_healthy), "after": s.healthy_after,
            "used": money(s.used), "limit": money(s.card.limit), "day": _d(s.next_bill, "D, j M"),
            "when": _("today") if days <= 0 else _("tomorrow") if days == 1 else ngettext("in %(n)s day", "in %(n)s days", days) % {"n": days},
            "bd": s.bill_day_pct, "coming": coming_words(s)}


def coming_words(s):
    """The repeating purchases still to come before the bill day, in a few words: "Netflix ৳1,200 on 22 Dec and Mobile
    ৳500 on 25 Dec" ("" when none)."""
    parts = [_("%(name)s %(a)s on %(d)s") % {"name": x.name, "a": money(x.amount), "d": _d(x.day)} for x in s.coming[:3]]
    if len(s.coming) > 3:
        parts.append(ngettext("%(n)s more", "%(n)s more", len(s.coming) - 3) % {"n": len(s.coming) - 3})
    if not parts:
        return ""
    return parts[0] if len(parts) == 1 else _("%(list)s and %(last)s") % {"list": ", ".join(parts[:-1]), "last": parts[-1]}


def coming_line(s, w):
    """A sentence about them for a healthy-use reminder ("" when none)."""
    if not s.coming:
        return ""
    if s.coming_pushes:
        return " " + _("It's under %(t)s%% now, but with %(coming)s still to come, the bill would show about %(bd)s%%.") % w
    return " " + _("Counted in: %(coming)s, still to come before then.") % w


def use_alert(s, today, lead, url, pay):
    """A card owing more than its healthy level. Within `lead` days of its bill day — when the bank reports what's owed
    — it's emailed (once at the start, once more the day before); earlier, it's only on the dashboard."""
    c, b = s.card, s.to_pay
    days = (s.next_bill - today).days
    w = use_words(s, today)
    act, act_url = _("Pay %(a)s") % w, f"{pay}?amount={s.to_healthy}"
    also = ""
    if b and b.left >= s.to_healthy:
        also = " " + _("Paying the bill of %(made)s does it too.") % {"made": _d(b.date)}
    if days > lead:
        return Alert(
            f"use:{c.pk}:{s.next_bill.isoformat()}:early", "info",
            (_("%(card)s's next bill will be over your %(t)s%%") if s.coming_pushes else _("%(card)s is %(pct)s%% used — over your %(t)s%%")) % w,
            _("Pay %(a)s before its bill day, %(day)s (%(when)s), and the bill shows about %(after)s%% — better for your credit "
              "score.") % w + coming_line(s, w) + also,
            url + "#use", act, act_url, s.next_bill, email=False)
    step = "last" if days <= 1 else "soon"
    title = (_("%(card)s: pay %(a)s today to keep the bill under %(t)s%%") if days <= 0 else
             _("%(card)s: pay %(a)s by tomorrow to keep the bill under %(t)s%%") if days == 1 else
             _("%(card)s: pay %(a)s before %(day)s to keep the bill under %(t)s%%")) % w
    text = _("It's %(pct)s%% used now (%(used)s of %(limit)s). On the bill day, %(day)s, the bank reports what you owe — owing "
             "more than %(t)s%% of the limit can lower your credit score and make a loan harder to get. Pay %(a)s before then "
             "and it shows about %(after)s%%.") % w + coming_line(s, w) + also
    return Alert(f"use:{c.pk}:{s.next_bill.isoformat()}:{step}", "warn", title, text, url + "#use", act, act_url, s.next_bill)


def auto_pay(user, c, b):
    """The card's auto-debit for this bill: {"amount", "wallet", "have", "gap", "rest", "full"} or None (none set)."""
    if not (c.auto_pay and c.auto_pay_wallet_id and b and b.left > 0):
        return None
    from apps.wallets.services import balances

    full = c.auto_pay == "full"
    amount = b.left if full else min(b.min_due, b.left)
    have = balances(user, only=c.auto_pay_wallet_id).get(c.auto_pay_wallet_id, ZERO)
    return {"amount": amount, "wallet": c.auto_pay_wallet, "have": have, "gap": max(amount - have, ZERO),
            "rest": max(b.left - amount, ZERO), "full": full}


def auto_pay_text(a, due):
    """What the reminder says about the auto-debit."""
    v = {"a": money(a["amount"]), "wallet": a["wallet"], "due": due, "have": money(a["have"]), "gap": money(a["gap"]),
         "rest": money(a["rest"])}
    text = _("The bank takes %(a)s from %(wallet)s by itself on %(due)s (auto-debit).") % v
    if not a["full"] and a["rest"] > 0:
        text += " " + _("That's only the minimum — pay the other %(rest)s yourself by then, or interest is charged on it.") % v
    if a["gap"] > 0:
        text += " " + _("%(wallet)s has %(have)s: put %(gap)s more there before then, or the auto-debit fails and a late fee may follow.") % v
    return text


def build(user, today, states=None, merchants=None, plan=None):
    """Every warning for this person today, most urgent first. `plan`: the pay plan, if it's worked out already."""
    states = sv.states(user, today) if states is None else states
    merchants = sv.merchant_rows(user, today) if merchants is None else merchants
    if plan is None and states:
        plan = _plan_for(user, today, states, merchants)
    out = plan_steps(user, today, states, merchants, plan) + ask_steps(user, today) + back_steps(user, today, merchants, plan) + (income_step(user, today) if plan and plan.bills else []) + emi_step(today, plan) + shop_step(user, today, states) + cut_steps(merchants, today) + risk_steps(merchants, today)
    fresh = {f.card.pk: f for f in pl_fresh(states, plan, today)}
    lead = _use_days()
    waive = waive_settings()
    caps, dormant = rules.caps(), _dormant()
    for s in states:
        c, b = s.card, s.to_pay
        url = reverse("card_detail", args=[c.pk])
        pay = reverse("card_entry_add", args=[c.pk, "pay"])
        if s.over:
            year, week, _wd = today.isocalendar()
            out.append(Alert(
                f"over:{c.pk}:{year}-{week}", "critical",
                _("%(card)s is %(over)s over its limit") % {"card": c, "over": money(s.over)},
                _("The limit is %(limit)s and you owe %(owed)s. Pay at least %(over)s before using this card again — "
                  "the bank may charge an over-limit fee. If the app is wrong, use “Match the bank” on the card.") % {
                    "limit": money(c.limit), "owed": money(s.owed), "over": money(s.over)}
                + ((" " + _("Paying its bill fixes this too.")) if b and b.left >= s.over else ""),
                url, _("Pay %(a)s") % {"a": money(s.over)}, f"{pay}?amount={s.over}", today))
        if b:
            step = _step(b.days)
            key = f"bill:{c.pk}:{b.date.isoformat()}"
            values = {"card": c, "left": money(b.left), "min": money(b.min_due), "due": _d(b.due, "D, j M"),
                      "bill": money(b.closing), "made": _d(b.date)}
            act, act_url = _("Pay %(a)s") % {"a": money(b.left)}, f"{pay}?amount={b.left}"
            ap = auto_pay(user, c, b) if b.status in (sv.OPEN, sv.MISSED, sv.PARTIAL) else None
            taken = None
            if ap and b.status != sv.OPEN:              # past the day: the bank most likely took it — one tap records it
                taken = (_("If the bank took it from %(wallet)s, record that payment.") % {"wallet": ap["wallet"]},
                         _("Record the bank's payment"), f"{pay}?amount={ap['amount']}&wallet={c.auto_pay_wallet_id}")
            grace = b.last_day if b.status in (sv.MISSED, sv.PARTIAL) and b.last_day and today <= b.last_day else None
            if grace:                                   # its date was a holiday: paid by the next working day, it's on time
                out.append(Alert(
                    f"{key}:grace", "critical",
                    (_("%(card)s: pay the bill today and it's still on time") if grace == today else
                     _("%(card)s: pay the bill by %(d)s and it's still on time")) % {"card": c, "d": _d(grace, "D, j M")},
                    _("It was due %(due)s, a day banks are closed. By Bangladesh Bank's rules a payment on the next working day counts as on time. "
                      "Pay all %(left)s and there's no interest.") % values + (" " + taken[0] if taken else ""),
                    url, *(taken[1:] if taken else (act, act_url)), grace))
            elif b.status == sv.MISSED:
                fee = (_(" (%(fee)s on this card)") % {"fee": money(c.late_fee)}) if c.late_fee else ""
                out.append(Alert(
                    f"{key}:missed", "critical",
                    _("%(card)s bill is late — not even the minimum was paid") % values,
                    _("It was due %(due)s. Pay at least the minimum, %(min)s, right away — a late fee%(fee)s and interest are likely. "
                      "Pay all %(left)s to stop the interest. Under the minimum, the bank also reports the card to the credit bureau (CIB).") % {**values, "fee": fee} + (" " + taken[0] if taken else ""),
                    url, *(taken[1:] if taken else (act, act_url)), b.due))
            elif b.status == sv.PARTIAL:
                interest = (_(" — about %(x)s a month") % {"x": money(b.interest)}) if b.interest else ""
                out.append(Alert(
                    f"{key}:partial", "warn",
                    _("%(card)s: %(left)s of the bill is still unpaid") % values,
                    _("The minimum was paid, so there's no late fee. But interest is charged until the bill is paid in full%(interest)s.") % {
                        "interest": interest} + (" " + taken[0] if taken and ap["full"] else ""),
                    url, *(taken[1:] if taken and ap["full"] else (act, act_url)), b.due))
            elif b.status == sv.OPEN and step != "new":
                title = {
                    "today": _("%(card)s bill is due today"),
                    "1": _("%(card)s bill is due tomorrow"),
                }.get(step, _("%(card)s bill is due %(when)s")) % {**values, "when": _in_days(b.days, b.due)}
                text = _("Pay %(left)s by %(due)s and there's no interest. The least you must pay is %(min)s: that avoids the late fee, "
                         "but interest is charged on the rest.") % values
                if b.left <= b.min_due:
                    text = _("Pay %(left)s by %(due)s and there's no interest.") % values
                if c.pk in fresh and cover_line(fresh[c.pk]):        # made in the last few days: how the plan pays it
                    text += " " + cover_line(fresh[c.pk])
                if b.last_day and b.days <= 3 and not ap:
                    text += " " + _("Banks are closed that day, so pay before it. If you can't, %(d)s still counts as on time.") % {"d": _d(b.last_day, "D, j M")}
                level = "critical" if b.days <= 1 else "warn"
                if ap:
                    text = auto_pay_text(ap, values["due"])
                    if ap["gap"] > 0:
                        act, act_url = _("Move money to %(wallet)s") % {"wallet": ap["wallet"]}, reverse("wallet_transfer") + f"?to={c.auto_pay_wallet_id}&amount={ap['gap']}"
                    elif ap["full"]:
                        level = "info"                      # the bank pays it and the money is there: nothing to do
                out.append(Alert(f"{key}:{step}", level, title, text, url, act, act_url, b.due))
            elif b.status == sv.OPEN:
                cover = cover_line(fresh[c.pk]) if c.pk in fresh else ""
                out.append(Alert(
                    f"{key}:new", "info",
                    _("New %(card)s bill: %(bill)s") % values,
                    (_("Made on %(made)s.") % values + " " + auto_pay_text(ap, values["due"]) if ap else
                     _("Made on %(made)s. Pay %(left)s by %(due)s and there's no interest (the minimum is %(min)s).") % values
                     + (" " + cover if cover else "")),
                    url, act, act_url, b.due, dashboard=False))     # the dashboard lists it under Bills to pay
                if ap and ap["gap"] > 0:                    # early enough to move the money: its own heads-up, on the dashboard too
                    out.append(Alert(
                        f"{key}:autopay-short", "warn",
                        _("%(card)s: keep %(a)s in %(wallet)s by %(due)s") % {"card": c, "a": money(ap["amount"]), "wallet": ap["wallet"], "due": values["due"]},
                        _("The bank takes the bill from there by itself. It has %(have)s now — %(gap)s short.") % {
                            "have": money(ap["have"]), "gap": money(ap["gap"])},
                        url, _("Move money to %(wallet)s") % {"wallet": ap["wallet"]},
                        reverse("wallet_transfer") + f"?to={c.auto_pay_wallet_id}&amount={ap['gap']}", b.due))
        if s.use_nudge:
            out.append(use_alert(s, today, lead, url, pay))
        u = s.usd
        if c.is_active and u and u.limit and u.used_pct is not None and u.used_pct >= 80:
            full = u.free is not None and u.free <= 0
            out.append(Alert(
                f"usd:{c.pk}:{'full' if full else 'near'}:{today.isocalendar()[1]}", "warn" if full else "info",
                (_("%(card)s: the dollar part is full") if full else _("%(card)s: the dollar part is %(pct)s%% used")) % {
                    "card": c, "pct": u.used_pct},
                (_("%(owed)s of the %(limit)s you converted is spent — %(free)s left. Convert more taka to dollars before the next "
                   "online or foreign purchase, or pay the dollar part of the bill.") if u.convert else
                 _("%(owed)s of %(limit)s used — %(free)s free. Pay the dollar part of the bill to free it for the next "
                   "online or foreign purchase.")) % {"owed": dollars(u.owed), "limit": dollars(u.limit), "free": dollars(max(u.free or ZERO, ZERO))},
                url, _("Pay the dollar part"), f"{pay}?currency=usd&usd={max(u.owed, ZERO)}" if u.owed > 0 else "", today,
                email=full))
        idle = sv.idle_usd(c, today, u) if u else None
        if idle:                                     # converted dollars sitting unused: they keep part of the limit tied up
            out.append(Alert(
                f"idle:{c.pk}:{idle['since'].isoformat()}", "info",
                _("%(card)s: %(usd)s unspent for %(days)s days") % {"card": c, "usd": dollars(idle["usd"]), "days": idle["days"]},
                _("Converted on the dollar part and not used since %(since)s — %(taka)s of the limit is tied up in it. Not buying in "
                  "dollars soon? Convert it back to taka to free the limit.") % {"since": _d(idle["since"]), "taka": money(idle["taka"])},
                url, _("Convert %(usd)s back") % {"usd": dollars(idle["usd"])},
                reverse("card_usd_move", args=[c.pk]) + f"?direction=to_bdt&usd={idle['usd']}", today))
        for f in sv.fee_cards(c) if c.is_active else ():       # its yearly fee, and its add-on cards'
            addon = sv.fee_for(f)
            w = sv.waiver(f, today)
            if w and not (addon and addon.waive_with_card):    # the bank's target for skipping it: reminders on the way
                a = waive_alert(w, today, waive, url)
                if a:
                    out.append(a)
                continue
            yr = today.year + (1 if f.annual_fee_month < today.month else 0)
            if (f.annual_fee_month - today.month) % 12 > 1 or w and w.done or sv.fee_free(f, date(yr, f.annual_fee_month, 1)):
                continue
            out.append(Alert(
                f"annual:{sv.fee_key(f)}:{yr}", "info",
                _("%(card)s: annual fee of %(fee)s around %(month)s") % {"card": f, "fee": money(f.annual_due), "month": f.get_annual_fee_month_display()},
                (_("It's for %(name)s's add-on card and comes on this card's bill. Nobody uses it any more? Ask the bank to close it before then.") % {"name": addon.name}
                 + (" " + _("It's skipped if this card reaches its own target.") if addon.waive_with_card else "")) if addon else
                _("Call the bank and ask if it can be waived — many banks waive it after enough card use. If yours does, put "
                  "its target on the card and the app keeps count."),
                url + ("#addons" if addon else ""), when=date(yr, f.annual_fee_month, 1)))
        chk = sv.bill_to_check(s, today, wait=sv.STATEMENT_WAIT_DAYS) if c.is_active else None
        if chk:                                      # the bank's statement has come by now: a minute to check it
            out.append(Alert(
                f"stmt:{c.pk}:{chk.date.isoformat()}", "info",
                _("%(card)s: check the %(d)s bill against the bank's statement") % {"card": c, "d": _d(chk.date)},
                _("The statement should be in your email or the bank app by now. Type its total — the app worked out %(t)s. "
                  "A minute now catches a purchase left out, a fee or a wrong date before you pay.") % {"t": money(chk.closing)},
                url, _("Check the bill"), reverse("card_bill_check", args=[c.pk, chk.date.isoformat()]), chk.date))
        for f in wt.fee_flags(s, today):            # a bank charge that looks wrong: worth a call to the bank
            e = f.entry
            out.append(Alert(
                f.key, "warn", f.title, f.text, reverse("card_entry_detail", args=[e.pk]),
                _("Got it back"), reverse("card_entry_add", args=[c.pk, "refund"]) + f"?fee={e.pk}", e.date))
        ahead = rules.credit_over(s, caps)
        if c.is_active and ahead >= 1:                # too much of your own money on it: the bank may charge for that
            out.append(Alert(
                f"ahead:{c.pk}:{today:%Y-%m}", "info",
                _("%(card)s: %(a)s too much paid ahead") % {"card": c, "a": money(ahead)},
                _("You've paid %(p)s more than you owe. A card may hold %(m)s of your own money (%(cap)s of its limit), and the bank can charge a fee for "
                  "more. Use the card for your next purchases, or ask the bank to send it back.") % {
                    "p": money(-s.owed), "m": money(rules.credit_most(c, caps)), "cap": rules.pct(caps.credit)},
                url, when=today))
        z = cl.idle(s, today, dormant)
        if z:
            out.append(idle_step(c, z, today))
        if c.is_active and rules.rate_over(c, caps.rate):
            out.append(Alert(
                f"rate:{c.pk}:{rules.pct(c.interest_rate)}", "info",
                _("%(card)s: interest of %(r)s a year is over the %(cap)s allowed") % {
                    "card": c, "r": rules.pct(c.interest_rate), "cap": rules.pct(caps.rate)},
                _("Bangladesh Bank set %(cap)s as the most in March 2026. Check the rate on your last bill: if it's lower now, change it under "
                  "Edit card; if not, ask the bank.") % {"cap": rules.pct(caps.rate)},
                reverse("card_rights"), _("Your rights"), reverse("card_rights"), today))
        n = wt.limit_nudge(s, today)
        if n and not c.limit_asked:                  # 6, 12, 18… bills in a row paid on time: ask for a higher limit
            out.append(Alert(
                f"limit:{c.pk}:{n.milestone}", "info",
                _("%(card)s: %(n)s bills in a row paid on time — ask for a higher limit") % {"card": c, "n": n.streak},
                _("Banks often raise the limit for a record like this. With a limit of %(new)s, the %(peak)s%% your bills took of it "
                  "would be about %(after)s%% — better for your credit record. Only ask if you won't spend more because of it.") % {
                    "new": money(n.new_limit), "peak": n.peak_pct, "after": n.peak_after},
                reverse("card_limit_nudge", args=[c.pk]), _("How much, and the letter"), reverse("card_limit_nudge", args=[c.pk]), today))
        for r in wt.addon_rows(c, today, active_only=True) if c.is_active else ():
            records = reverse("card_records") + f"?holder={r.addon.pk}"
            for k in r.cats:                         # their cap on one kind of spending
                if k.pct < wt.CAP_NEAR:
                    continue
                over = k.spent > k.limit
                out.append(Alert(
                    f"addoncat:{k.cap.pk}:{today:%Y-%m}:{'over' if over else 'near'}", "warn" if over else "info",
                    (_("%(name)s is over their %(cat)s cap on %(card)s") if over else
                     _("%(name)s has used %(pct)s%% of their %(cat)s cap on %(card)s")) % {
                        "name": r.addon.name, "cat": k.cap.category.name, "card": c, "pct": k.pct},
                    wt.cat_cap_text(k), records + f"&category={k.cap.category_id}", when=today))
            if today.day <= 7 and r.owes and not r.owes.said and r.owes.rows[0][0] == wt.prev_month(today):
                # a new month, and they still owe for last month: the statement, and a reminder ready to send
                # (they gave a day: the bell says it on that day instead)
                last = wt.statement(r.addon, wt.prev_month(today), today)
                url_st = reverse("card_addon_statement", args=[r.addon.pk]) + f"?month={last.month:%Y-%m}"
                older = r.owes.total - last.left
                out.append(Alert(
                    f"famstmt:{r.addon.pk}:{last.month:%Y-%m}", "info",
                    _("%(name)s's %(m)s statement: %(a)s") % {"name": r.addon.name, "m": date_format(last.month, "F"), "a": money(last.net)},
                    _("What %(name)s spent on the %(card)s add-on card last month: %(left)s is left to settle.") % {
                        "name": r.addon.name, "card": c, "left": money(last.left)}
                    + ((" " + _("With earlier months, %(a)s in all.") % {"a": money(r.owes.total)}) if older > 0 else "")
                    + " " + _("The reminder is written — send it on WhatsApp, or record what they paid on the statement."),
                    url_st, _("Remind on WhatsApp"), r.owes.wa, today))
            if r.cap is None or r.pct < wt.CAP_NEAR:
                continue
            over = r.month > r.cap                   # a family member's add-on card near (or over) the cap you set
            out.append(Alert(
                f"addon:{r.addon.pk}:{today:%Y-%m}:{'over' if over else 'near'}", "warn" if over else "info",
                (_("%(name)s is over their monthly cap on %(card)s") if over else
                 _("%(name)s has used %(pct)s%% of their monthly cap on %(card)s")) % {"name": r.addon.name, "card": c, "pct": r.pct},
                wt.cap_text(r) + " " + _("It all comes out of the same card limit and bill."),
                reverse("card_records") + f"?holder={r.addon.pk}", when=today))
        if c.points_per is not None:
            soon = sv.points_state(c, today).soon
            if soon and soon["days"] <= 30:              # points about to go: once at 30 days, again in the last week
                step = "7" if soon["days"] <= 7 else "30"
                worth = (" " + _("They're worth about %(v)s.") % {"v": money(soon["worth"])}) if soon["worth"] else ""
                out.append(Alert(
                    f"points:{c.pk}:{soon['date'].isoformat()}:{step}", "warn" if step == "7" else "info",
                    _("%(card)s: %(n)s reward points go %(when)s") % {
                        "card": c, "n": f"{soon['points']:,}", "when": _in_days(soon["days"], soon["date"])},
                    _("The bank takes back points not used by %(d)s.") % {"d": _d(soon["date"], "j M Y")} + worth
                    + " " + _("Use them for a bill credit, a voucher or miles before then."),
                    url, _("Use points"), reverse("card_points", args=[c.pk, "use"]) + f"?points={soon['points']}", soon["date"]))
        if c.usable and c.expiry:
            try:
                mm, yy = (int(x) for x in c.expiry.split("/"))
            except ValueError:
                continue
            left = (2000 + yy - today.year) * 12 + mm - today.month
            if 0 <= left <= 2:
                out.append(Alert(
                    f"expiry:{c.pk}:{c.expiry}", "info",
                    _("%(card)s runs out at the end of %(expiry)s") % {"card": c, "expiry": c.expiry},
                    _("Check the bank has sent the new card. Then change the date under Edit card."),
                    url, _("Edit card"), reverse("card_edit", args=[c.pk]) + "#id_expiry", when=today))
    mconf = mmail.settings()
    for m in merchants:
        if m.owed <= 0 or not m.needed_by:
            continue
        step = merchant_step(m.days, mconf[0])
        if step == "new":
            continue
        values = {"merchant": m.merchant, "owed": money(m.owed), "card": m.needed_card, "due": _d(m.needed_by, "D, j M")}
        told = (" " + _("%(merchant)s is reminded by email too.") % values) if mmail.can_email(m.merchant) else ""
        back = reverse("card_return_new") + f"?merchant={m.merchant.pk}"
        if m.days < 0:
            out.append(Alert(
                f"merchant:{m.merchant.pk}:{m.needed_by.isoformat()}:late", "critical",
                _("%(merchant)s still owes you %(owed)s") % values,
                _("The %(card)s bill this money was for was due %(due)s. Ask for it now — or pay the bill another way.") % values + told,
                reverse("card_merchant_detail", args=[m.merchant.pk]), _("Got it back"), back, m.needed_by))
        else:
            out.append(Alert(
                f"merchant:{m.merchant.pk}:{m.needed_by.isoformat()}:{step}", "warn",
                _("%(merchant)s owes you %(owed)s — needed %(when)s") % {**values, "when": _in_days(m.days, m.needed_by)},
                _("It's for the %(card)s bill due %(due)s. Ask them to give it back, or to pay that bill for you, before then.") % values + told,
                reverse("card_merchant_detail", args=[m.merchant.pk]), _("Got it back"), back, m.needed_by))
    for row in mmail.by_hand(user, today, merchants):         # no email: their monthly statement goes by WhatsApp, from you
        out.append(Alert(
            f"wastmt:{row.merchant.pk}:{today:%Y-%m}", "info",
            _("Send %(m)s their statement") % {"m": row.merchant.name},
            _("It's their statement day and they have no email here. A WhatsApp message with what they hold is ready: open it, press send, then tick it off."),
            reverse("card_merchant_detail", args=[row.merchant.pk]), _("Send on WhatsApp"), wt.wa_link(mmail.statement_text(user, row, today), row.merchant.phone), today,
            email=False, posts=[(_("I've sent it"), reverse("card_merchant_statement_sent", args=[row.merchant.pk]), {})]))
    q = sv.quota_state(user, today)
    if q.limit is not None and (q.used_pct or 0) >= 80:            # the yearly dollar quota on the passport, all cards
        full = q.left <= 0
        out.append(Alert(
            f"quota:{q.year}:{'full' if full else 'near'}", "warn" if full else "info",
            (_("Your yearly dollar quota is used up") if full else _("%(pct)s%% of your yearly dollar quota is used")) % {"pct": q.used_pct},
            (_("%(spent)s of %(limit)s spent in dollars in %(year)s, on all your cards. The bank may decline more dollar spending until January.")
             if full else _("%(spent)s of %(limit)s spent in dollars in %(year)s, on all your cards — %(left)s left until January.")) % {
                "spent": dollars(q.spent), "limit": dollars(q.limit), "year": q.year, "left": dollars(max(q.left, ZERO))},
            reverse("card_dashboard") + "#qt-title", when=today))
    for k in wt.card_cap_rows(user, today):       # your own cap on a kind of spending, over all your cards
        if k.pct < wt.CAP_NEAR and k.after > k.limit:      # not near yet, but repeating purchases still to come take it over
            out.append(Alert(
                f"cap:{k.cap.pk}:{today:%Y-%m}:coming", "info",
                _("Repeating purchases will take your %(cat)s cap over this month") % {"cat": k.cap.category.name},
                wt.cat_cap_text(k) + " " + _("Spend a little less on it, or raise the cap."),
                reverse("card_categories") + "#caps", when=today))
            continue
        if k.pct < wt.CAP_NEAR:
            continue
        over = k.spent > k.limit
        out.append(Alert(
            f"cap:{k.cap.pk}:{today:%Y-%m}:{'over' if over else 'near'}", "warn" if over else "info",
            (_("You're over your %(cat)s cap on cards this month") if over else
             _("You've used %(pct)s%% of your %(cat)s cap on cards this month")) % {"cat": k.cap.category.name, "pct": k.pct},
            wt.cat_cap_text(k) + " " + _("Everything bought on your cards with this “What for?” counts, family add-on cards too."),
            reverse("card_categories") + "#caps", when=today))
    from .repeats import missed
    for rep in missed(user):                      # a repeating purchase that couldn't be entered: no room on the card
        out.append(Alert(
            f"repeat:{rep.pk}:{rep.missed_on.isoformat()}", "warn",
            _("%(name)s couldn't be entered on %(card)s") % {"name": rep.label, "card": rep.card},
            (_("It was due %(d)s, but the card is blocked. It's entered by itself once the new card is in — give the provider the "
               "new number too, or move it to another card.") if rep.card.lost_on else
             _("It was due %(d)s, but there wasn't room for it on the card. The bank may have declined it — or charged it anyway. "
               "If it was charged, record it once there's room; if not, skip this month.")) % {"d": _d(rep.missed_on, "j M")},
            reverse("card_repeats"), _("Record it"), reverse("card_entry_new", args=["spend"]) + f"?repeat={rep.pk}", rep.missed_on))
    out += care_steps(user, today) + charge_steps(user, today)
    from . import repeats as rp
    for rep in CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).filter(
            Q(trial_until__gte=today, trial_until__lte=today + timedelta(days=rp.TRIAL_DAYS)) | Q(until__isnull=False)).select_related("card"):
        price = dollars(rep.usd) if rep.usd else money(rep.amount)
        if rep.trial_until and today <= rep.trial_until <= today + timedelta(days=rp.TRIAL_DAYS):   # a free trial about to be paid
            days = (rep.trial_until - today).days
            out.append(Alert(
                f"trial:{rep.pk}:{rep.trial_until.isoformat()}", "warn",
                _("Your free %(name)s ends %(when)s") % {"name": rep.label, "when": _in_days(days, rep.trial_until)},
                _("After that it's %(a)s (%(every)s) on %(card)s. Don't want it? Cancel it with the provider before then.") % {
                    "a": price, "every": rep.get_every_display().lower(), "card": rep.card},
                reverse("card_repeats") + f"#rep-{rep.pk}", _("Keep or cancel"), reverse("card_repeats") + f"#rep-{rep.pk}", rep.trial_until))
        c = rp.cutoff(rep)
        if c and rep.until < c and 0 <= (c - today).days <= rp.STOP_DAYS:        # set to stop: cancel it before the next one
            days = (c - today).days
            out.append(Alert(
                f"stop:{rep.pk}:{c.isoformat()}", "warn",
                _("Cancel %(name)s with the provider %(when)s") % {"name": rep.label, "when": _("by today") if days == 0 else _in_days(days, c)},
                _("You set it to stop after %(d)s. If it isn't cancelled, %(card)s is charged %(a)s again on %(c)s. It stops here by itself.") % {
                    "d": _d(rep.until, "j M"), "card": rep.card, "a": price, "c": _d(c, "j M")},
                reverse("card_repeats") + f"#rep-{rep.pk}", when=c))
    live = list(CardRepeat.objects.filter(card__user=user, card__is_active=True, is_active=True).select_related("card"))
    for rep in live:                              # the last charge wasn't its price: the price changed
        last = rep.entries.filter(kind=EntryKind.SPEND).order_by("-date", "-id").first()
        new = rp.new_price(rep, last) if last else None
        if new is None or (today - new.date).days > PRICE_DAYS:
            continue
        now, was = (new.usd, rep.usd) if rep.usd else (new.amount, rep.amount)
        fmt = dollars if rep.usd else money
        out.append(Alert(
            f"price:{rep.pk}:{new.pk}", "info",
            (_("%(name)s costs more now: %(a)s") if now > was else _("%(name)s costs less now: %(a)s")) % {"name": rep.label, "a": fmt(now)},
            _("It's set at %(was)s, but the one on %(d)s was %(now)s. Use the new price, so your totals and caps see the right amount.") % {
                "was": fmt(was), "d": _d(new.date), "now": fmt(now)},
            reverse("card_repeats") + f"#rep-{rep.pk}", _("Use the new price"), reverse("card_repeats") + f"#rep-{rep.pk}", new.date))
    for rep in live:                              # a free trial is over and the first charge came: say so once
        if not rep.trial_until or rep.trial_until > today or (today - rep.trial_until).days > PRICE_DAYS:
            continue
        first = rep.entries.filter(kind=EntryKind.SPEND, date__gte=rep.trial_until).order_by("date", "id").first()
        if first:
            out.append(Alert(
                f"paidnow:{rep.pk}:{rep.trial_until.isoformat()}", "info",
                _("%(name)s is paid now: %(a)s") % {"name": rep.label, "a": dollars(rep.usd) if rep.usd else money(rep.amount)},
                _("The free trial is over. It was charged on %(card)s on %(d)s, and comes %(every)s from now on. Not using it? Cancel it with "
                  "the provider, then pause it here.") % {"card": rep.card, "d": _d(first.date), "every": rep.get_every_display().lower()},
                reverse("card_repeats") + f"#rep-{rep.pk}", _("Keep or cancel"), reverse("card_repeats") + f"#rep-{rep.pk}", first.date))
    for rep, bills in rp.unseen(live, today):            # not ticked on the last two checked statements: is it still charged?
        out.append(Alert(
            f"unseen:{rep.pk}:{bills[0].isoformat()}", "info",
            _("Is %(name)s still charged?") % {"name": rep.label},
            _("It wasn't on the bank's statements of %(a)s and %(b)s when you checked them, but it's entered here every time. If it "
              "was cancelled, pause it — your bills and totals show too much until then.") % {"a": _d(bills[1]), "b": _d(bills[0])},
            reverse("card_repeats") + f"#rep-{rep.pk}", _("Have a look"), reverse("card_repeats") + f"#rep-{rep.pk}", today))
    for rep, on in rp.renewals(live, today):      # paid yearly (or every 6 months): renews soon — time to cancel if not wanted
        days = (on - today).days
        link = rp.cancel_link(rep)
        out.append(Alert(
            f"renew:{rep.pk}:{on.isoformat()}", "info",
            _("%(name)s renews %(when)s: %(a)s") % {"name": rep.label, "when": _in_days(days, on), "a": dollars(rep.usd) if rep.usd else money(rep.amount)},
            _("It's paid %(every)s on %(card)s. Keep it? Nothing to do. Don't want it? Cancel it with the provider before %(d)s.") % {
                "every": rep.get_every_display().lower(), "card": rep.card, "d": _d(on)},
            reverse("card_repeats") + f"#rep-{rep.pk}", _("How to cancel") if link else _("Have a look"),
            link or reverse("card_repeats") + f"#rep-{rep.pk}", on))
    for rep in live:                              # a break ends soon: it's entered again — or pause it longer
        if rp.on_hold(rep, today) and (rep.hold_until - today).days <= rp.BACK_DAYS:
            out.append(Alert(
                f"back:{rep.pk}:{rep.hold_until.isoformat()}", "info",
                _("%(name)s starts again %(when)s") % {"name": rep.label, "when": _in_days((rep.hold_until - today).days, rep.hold_until)},
                _("Its break ends: %(a)s is entered on %(card)s again from %(d)s. Still on hold with the provider? Pause it longer.") % {
                    "a": dollars(rep.usd) if rep.usd else money(rep.amount), "card": rep.card, "d": _d(rep.hold_until)},
                reverse("card_repeats") + f"#rep-{rep.pk}", _("Pause it longer"), reverse("card_repeats") + f"#rep-{rep.pk}", rep.hold_until,
                posts=[(ngettext("%(n)s more month", "%(n)s more months", n) % {"n": n}, reverse("card_repeat_hold", args=[rep.pk]), {"months": n})
                       for n in rp.HOLD_MONTHS if rp.hold_plan(rep, today, n)]))
    from .models import PlanAnswer
    for x in (PlanAnswer.objects.filter(repeat__card__user=user, repeat__is_active=True, repeat__card__is_active=True, uses=False)
              .select_related("repeat", "addon")):
        if not x.repeat.share_with.filter(pk=x.addon_id).exists():
            continue                              # taken off already
        out.append(Alert(
            f"planno:{x.repeat_id}:{x.addon_id}:{x.on.isoformat()}", "info",
            _("%(who)s doesn't use %(name)s any more") % {"who": x.addon.name, "name": x.repeat.label},
            _("They said so on %(d)s, from the link you sent. Take them off the family plan, so they don't pay a part — or keep them on.") % {
                "d": _d(x.on)},
            reverse("card_repeats") + "#rp-family", _("Have a look"), reverse("card_repeats") + "#rp-family", x.on))
    ask = rp.to_check(live, today)
    if ask:                                       # once a quarter: still using these?
        out.append(Alert(
            f"check:{today.year}-q{(today.month - 1) // 3 + 1}", "info",
            _("Still using all your subscriptions?"),
            ngettext("%(names)s hasn't been looked at for three months — %(a)s a month. Not using it? Pause it, and cancel it with the provider.",
                     "%(n)s haven't been looked at for three months — %(names)s… together %(a)s a month. A quick look could save money.", len(ask)) % {
                "n": len(ask), "names": ", ".join(r.label for r in ask[:2]), "a": money(sum((rp.per_month(r) for r in ask), ZERO))},
            reverse("card_repeats") + "#rp-check", _("Have a look"), reverse("card_repeats") + "#rp-check", today))
    if today.month == 1 and today.day <= 15 and CardEntry.objects.filter(card__user=user, date__year=today.year - 1, date__lte=date(today.year - 1, 12, 1)).exists():
        out.append(Alert(                            # a new year: last year's card review is ready (a month of it at least)
            f"review:{today.year - 1}", "info",
            _("Your %(y)s card review is ready") % {"y": today.year - 1},
            year_line(user, today.year - 1, today, states)
            + _("All the cuts, fees and interest on one page, the best and the dearest merchant, and what to change this year."),
            reverse("card_year") + f"?year={today.year - 1}", _("See the review"), reverse("card_year") + f"?year={today.year - 1}",
            today))
    r = ready(user, today, states, merchants, plan)
    from . import plan as pl_
    covered = pl_.cover(plan, r.by) if r.short > 0 and plan is not None and plan.monthly > 0 else None
    if covered:                                   # not enough in the wallets, but the pay plan has a way for every bill
        out.append(Alert(
            f"cover:{r.by.isoformat()}", "info",
            (_("Late bills: %(due)s — your plan covers them") if r.late else _("Bills due by %(by)s: %(due)s — your plan covers them")) % {
                "by": _d(r.by), "due": money(r.due)},
            pl_.cover_text(covered, r.wallets), reverse("card_plan") + "#glance", _("See the steps"), reverse("card_plan") + "#glance", r.by))
    elif r.short > 0:
        tip = ""
        if r.room:
            card, free = r.room[0]
            tip = " " + _("%(card)s has %(free)s free — it could pay part of a bill (with its fee).") % {"card": card, "free": money(free)}
        out.append(Alert(
            f"short:{r.by.isoformat()}", "critical",
            (_("Not enough money ready for the late bills — short by %(short)s") if r.late else
             _("Not enough money ready for this week's bills — short by %(short)s")) % {"short": money(r.short)},
            (_("Late bills: %(due)s. In your wallets: %(wallets)s · merchants owe you: %(merchants)s.") if r.late else
             _("Bills due by %(by)s: %(due)s. In your wallets: %(wallets)s · merchants owe you: %(merchants)s.")) % {
                "by": _d(r.by), "due": money(r.due), "wallets": money(r.wallets), "merchants": money(r.merchants)} + tip,
            reverse("card_dashboard"), when=r.by))
    out.sort(key=lambda a: (LEVELS[a.level], a.when or today, a.title))
    return out


def refunds_late(user, today, every):
    """A refund or cashback that should have come by now (refunds.py): the day after, and again as often as a complaint."""
    from . import refunds as rf

    out, page = [], reverse("card_refunds")
    for w in rf.waiting(user, today):
        o = w.obj
        if not w.late:
            continue
        v = {"a": money(o.amount), "who": o.who, "card": o.card, "on": _d(o.asked_on), "by": _d(o.by)}
        out.append(Alert(
            f"refund:{o.pk}:{(w.late - 1) // every if every else 0}", "warn",
            _("%(a)s from %(who)s hasn't come back to %(card)s yet") % v,
            _("They said so on %(on)s, and it should have come by %(by)s. Look at the card's last records in the bank's app. If it isn't there, ask them: the message is ready.") % v,
            page + f"#rw-{o.pk}", _("It came"), w.came_url, o.by))
    return out


def letters_missing(user, today, every):
    """Closed cards whose bank never sent the letter that says so (papers.py): asked for every so often, for half a year."""
    from . import papers

    out = []
    for c in papers.letter_missing(user, today) if every else ():
        here = reverse("card_close", args=[c.pk])
        out.append(Alert(
            f"closepaper:{c.pk}:{((today - c.closed_on).days - papers.ASK_AFTER) // every}", "info", _("%(card)s: did the bank send its closing letter?") % {"card": c},
            _("It was closed on %(d)s. Keep a photo of the letter here. Without it, an old record can say years later that you owe something.") % {"d": _d(c.closed_on)},
            here, _("Ask for it"), here + "#letter", today))
    return out


def new_cards(user, today):
    """A new card that still isn't activated, or has no PIN or SMS alerts (first_month.py): once a week in its first month."""
    from . import first_month as fm

    out = []
    for c, left in fm.waiting(user, today):
        here = reverse("card_first", args=[c.pk])
        out.append(Alert(
            f"first:{c.pk}:{((today - c.opened_on).days - fm.TELL_FROM) // 7}", "info", _("%(card)s is new: %(n)s small things first") % {"card": c, "n": len(left)} if len(left) > 1
            else _("%(card)s is new: one small thing first") % {"card": c},
            _("Still to do: %(what)s. Done already? Tick it, and this goes away.") % {"what": ", ".join(left)}, here, _("See the steps"), here, today))
    return out


def care_steps(user, today):
    """Complaints the bank hasn't settled, a higher limit asked for, blocked cards, and subscriptions that need a new card's number (care.py)."""
    from . import care

    out, every, answer = [], care.dispute_days(), care.answer_days()
    for e in care.open_disputes(user) if every or answer else ():
        days = (today - e.disputed_on).days
        by = care.answer_by(e, answer)
        if by and today > by:                     # the bank had its time: Bangladesh Bank is next, once every two weeks
            out.append(Alert(
                f"central:{e.pk}:{(today - by).days // 14}", "warn",
                _("%(card)s: the bank's %(n)s days to answer are over") % {"card": e.card, "n": answer},
                _("You told them on %(on)s that “%(what)s” (%(a)s) is wrong. If it still isn't settled, write to Bangladesh Bank: the letter is ready.") % {
                    "on": _d(e.disputed_on), "what": e.note or e.title, "a": money(e.amount)},
                reverse("card_entry_detail", args=[e.pk]) + "#dispute", _("Write to Bangladesh Bank"), reverse("card_letter", args=[e.pk]) + "?to=bb", by))
            continue
        if not every:
            continue
        n = days // every
        if n < 1:
            continue
        ref = (" " + _("Their number for it: %(ref)s.") % {"ref": e.dispute_ref}) if e.dispute_ref else ""
        out.append(Alert(
            f"dispute:{e.pk}:{n}", "warn",
            _("%(card)s: %(a)s not back yet — ask the bank again") % {"card": e.card, "a": money(e.amount)},
            _("You told the bank %(n)s days ago that “%(what)s” of %(d)s is wrong.") % {
                "n": days, "what": e.note or e.title, "d": _d(e.date)} + ref + " "
            + _("Call and ask where it stands. When the money is back, tap “Got it back”."),
            reverse("card_entry_detail", args=[e.pk]) + "#dispute", _("Got it back"), care.back_url(e), today))
    out += refunds_late(user, today, every) + letters_missing(user, today, every) + new_cards(user, today)
    in_use = list(Card.objects.filter(user=user, is_active=True))
    share_out(in_use, "changes", "card", lambda: CardChange.objects.filter(card__in=in_use))
    for c in in_use:
        if c.close_asked:
            by = cl.due(c)
            if today > by:
                here = reverse("card_close", args=[c.pk])
                out.append(Alert(
                    f"close:{c.pk}:{c.close_asked.isoformat()}:{(today - by).days // 7}", "warn",
                    _("%(card)s: has the bank closed it?") % {"card": c},
                    _("You asked on %(on)s. With nothing owed it has %(n)s working days, up to %(by)s. Call and ask, and get it in writing.") % {
                        "on": _d(c.close_asked), "n": rules.CLOSE_DAYS, "by": _d(by)}, here, _("It's closed"), here, by))
        if c.limit_asked and every and (n := (today - c.limit_asked).days // every):      # asked for a higher limit: what did they say?
            here = reverse("card_limit_nudge", args=[c.pk])
            out.append(Alert(
                f"limitask:{c.pk}:{c.limit_asked.isoformat()}:{n}", "info", _("%(card)s: has the bank answered about the limit?") % {"card": c},
                _("You asked for a higher one on %(d)s. Call and ask where it stands, then say here what they said.") % {"d": _d(c.limit_asked)},
                here, _("Say what they said"), here + "#answer", today))
        if c.lost_on:
            weeks = (today - c.lost_on).days // 7
            if weeks >= 1:                        # a new card usually comes within days: a word a week until it does
                out.append(Alert(
                    f"lost:{c.pk}:{c.lost_on.isoformat()}:{weeks}", "warn",
                    _("%(card)s: has the new card come?") % {"card": c},
                    _("It's been blocked since %(d)s. Got the new one? Put in its last 4 digits. Not yet? Ask the bank — and keep "
                      "paying its bill meanwhile: what you owe stays the same.") % {"d": _d(c.lost_on)},
                    reverse("card_lost", args=[c.pk]), _("The new card came"), reverse("card_lost", args=[c.pk]) + "#new", today))
            continue
        got = care.new_number(c, today)
        if got:
            change, subs = got
            names = ", ".join(r.label for r in subs[:4]) + ("…" if len(subs) > 4 else "")
            out.append(Alert(
                f"newnum:{change.pk}", "info",
                ngettext("%(card)s: give %(n)s subscription the new number", "%(card)s: give %(n)s subscriptions the new number", len(subs)) % {
                    "card": c, "n": len(subs)},
                _("%(names)s — each is charged to the old card until you change it on their site or app. Do it before the next charge, "
                  "so nothing is cut off.") % {"names": names},
                reverse("card_lost", args=[c.pk]) + "#subs", _("See them"), reverse("card_lost", args=[c.pk]) + "#subs", change.date))
    return out


def year_line(user, year, today, states):
    """The year's journey in one line, for the January word: "2026 on your cards: ৳2,13,198 paid off, ৳6,953 to
    merchants, 4 wins. " ("" when nothing was owed or paid)."""
    from . import plan as pl

    j = pl.year_journey(user, year, today, states)
    if j is None or j.empty:
        return ""
    bits = []
    if j.down >= 1:
        bits.append(_("%(a)s paid off") % {"a": money(j.down)})
    elif j.own >= 1:
        bits.append(_("%(a)s of your own money in") % {"a": money(j.own)})
    elif j.up >= 1:
        bits.append(_("%(a)s more owed than in January") % {"a": money(j.up)})
    if j.cut >= 1:
        bits.append(_("%(a)s to merchants") % {"a": money(j.cut)})
    if j.wins:
        bits.append(ngettext("%(n)s win", "%(n)s wins", len(j.wins)) % {"n": len(j.wins)})
    if not bits:
        return ""
    return _("%(y)s on your cards: %(what)s.") % {"y": year, "what": ", ".join(bits)} + " "


def guard_step(today, states, plan):
    """Every card was clear, and the debt built up again past what your own money covers (plan.Guard.needs_merchant):
    said once for each clearing, by email — the dashboard shows it already."""
    from . import plan as pl

    g = pl.guard(states, today, plan)
    if g is None or not g.needs_merchant:
        return []
    url = reverse("card_plan") + "#glance"
    return [Alert(f"guard:{g.cleared_on.isoformat()}", "warn", _("Card debt is building up again"),
                  _("%(a)s on your cards since you cleared them on %(d)s — more than your own money covers, so the pay plan needs a merchant again. Spend less on the cards for a while, or put more in each month.") % {
                      "a": money(g.owed), "d": _d(g.cleared_on)} + _family_line(g.family),
                  url, _("Open the pay plan"), url, today, dashboard=False)]


def debt_again(user, today):
    """guard_step for the bell: nothing is worked out for someone with no cards."""
    states = sv.states(user, today)
    if not any(s.card.is_active for s in states):
        return []
    plan = _plan_for(user, today, states, sv.merchant_rows(user, today))
    return guard_step(today, states, plan) if plan is not None else []


def _family_line(family):
    """ " Of it: ৳15,000 on Mitu's add-on card, ৳4,000 on Rafi's." — or "" with no add-on spending."""
    if not family:
        return ""
    return " " + _("Of it: %(list)s.") % {"list": ", ".join(
        _("%(a)s on %(n)s's add-on card") % {"a": money(a), "n": n} for n, a in family)}


YEAR_END_DAY = 24          # from this day of December: the year so far, and a goal for the next one


def next_year_goal(user, plan, today):
    """One line for the year to come, from the pay plan: "2027 goal: every card clear by Jun 2027 — keep ৳30,000 a
    month going in." Once the cards are clear: the savings it could be (or is, with an auto-save running)."""
    from apps.goals.models import AutoSave

    y, m = today.year + 1, plan.monthly
    if not plan.bills:
        auto = AutoSave.objects.filter(goal__user=user, goal__is_active=True, is_active=True).select_related("goal").first()
        if auto:
            return _("%(y)s goal: %(a)s into “%(g)s” — %(m)s a month.") % {"y": y, "a": money(auto.per_month * 12), "g": auto.goal.name,
                                                                              "m": money(auto.per_month)}
        if m >= 1:
            return _("%(y)s goal: keep the cards clear, and put %(m)s a month into savings — %(a)s by the end of the year.") % {
                "y": y, "m": money(m), "a": money(m * 12)}
        return _("%(y)s goal: keep the cards clear.") % {"y": y}
    if m < 1:
        return _("%(y)s goal: tell the pay plan how much of your own money you can put in each month — it shows when the cards are clear.") % {"y": y}
    if plan.free_by is None:
        return _("%(y)s goal: put in more each month — at %(m)s the cards don't clear within 3 years.") % {"y": y, "m": money(m)}
    if plan.free_by.year <= y:
        return _("%(y)s goal: every card clear by %(d)s — keep %(m)s a month going in.") % {"y": y, "d": date_format(plan.free_by, "F Y"), "m": money(m)}
    return _("%(y)s goal: keep %(m)s a month going in — the cards are clear by %(d)s.") % {"y": y, "m": money(m), "d": date_format(plan.free_by, "F Y")}


def year_end_step(user, today, states, plan):
    """The last week of December: the year on the cards so far and a goal for the next one — emailed once, on the
    dashboard till the year ends. Key yearend:<year>."""
    if today.month != 12 or today.day < YEAR_END_DAY:
        return []
    line = year_line(user, today.year, today, states)
    if not line:
        return []
    url = reverse("card_year") + f"?year={today.year}"
    return [Alert(f"yearend:{today.year}", "info", _("Your %(y)s on the cards") % {"y": today.year},
                  line + next_year_goal(user, plan, today), url, _("See your year"), url, today)]


def plan_digest(user, today, states=None):
    """The pay plan in a few lines, for the monthly email: this month's steps (next month's if this one has none),
    when the cards are clear and how far you've come. None without a saved plan or anything to pay."""
    from apps.accounts.models import UserProfile

    from . import plan as pl

    profile = UserProfile.objects.filter(user=user).first()
    data = (profile.card_plan if profile else None) or {}
    if "monthly" not in data:
        return None
    states = sv.states(user, today) if states is None else states
    if not states:
        return None
    plan = pl.simulate_kept(pl.prepare(user, today, states), *pl.saved(profile, today))
    if not plan.bills:
        return None
    month = next((m for m in plan.months[:2] if m.bills), plan.months[0])

    def to(g):
        return ", ".join(_("%(c)s bill %(a)s") % {"c": c.name, "a": money(a)} for c, a in g.bills)

    lines = []
    for g in month.glance:
        if g.kind == "held":
            lines.append((_("%(a)s kept in %(w)s → %(to)s") if g.kept else _("%(a)s of card money waiting in %(w)s → %(to)s")) % {"a": money(g.sent), "w": g.wallet.name, "to": to(g)})
        elif g.kind == "own":
            lines.append(_("%(a)s from your own money → %(to)s, by %(d)s") % {"a": money(g.amount), "to": to(g), "d": _d(g.on)})
        elif g.kind == "merchant":
            lines.append(_("%(a)s that %(m)s still owes you → %(to)s") % {"a": money(g.amount), "m": g.merchant.name, "to": to(g)})
        elif g.kind == "short":
            lines.append(_("%(a)s can't be paid — no card has room (%(to)s)") % {"a": money(g.amount), "to": to(g)})
        else:
            when = (_("between %(a)s and %(b)s") % {"a": _d(max(g.start, today)), "b": _d(g.on)} if max(g.start, today) < g.on
                    else _("on %(d)s") % {"d": _d(g.on)})
            if g.route == "card":
                lines.append(_("%(c)s: pay %(a)s of the bills from it, %(when)s → %(to)s") % {
                    "c": g.card.name, "a": money(g.amount), "when": when, "to": to(g)})
            elif g.route == "wallet":
                lines.append(_("%(c)s: send %(t)s to %(w)s, %(when)s → pay the %(to)s from it") % {
                    "c": g.card.name, "t": money(g.sent), "w": g.wallet.name, "when": when, "to": to(g)} + (f" ({g.piece_text})" if g.piece else ""))
            else:
                lines.append(_("%(c)s: pay %(m)s %(t)s by card, %(when)s → they pay the %(to)s") % {
                    "c": g.card.name, "m": g.merchant.name if g.merchant else _("a merchant"), "t": money(g.charge), "when": when, "to": to(g)})
    prog = pl.progress(user, today, states, pl.since_from(data, today))
    return {"month": month.start, "this": month is plan.months[0], "lines": lines, "plan": plan, "prog": prog,
            "monthly": plan.monthly, "payday": plan.payday}
