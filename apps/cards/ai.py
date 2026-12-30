"""The AI helper for the cards: ask in your own words — "Which card should I pay this month?", "Can I buy a ৳50,000 phone
on UCB?" — and get a short answer in plain language.

The AI never works a number out. The app does every sum (plan.py), and the AI gets:
    * `facts()` — a short sheet: the cards, the bills, the plan's steps this month and the next two, when it's all clear;
    * three tools that run the app's own sums: `try_purchase` (plan.what_if), `try_own_money` (plan.simulate with
      another amount) and `month_steps` (a later month's steps).
Few tokens: a sheet of a few hundred words instead of the records, a short fixed system prompt, a capped answer, and the
same question about the same plan answered from before (CardAsk.key) without asking the AI again.
"""
import hashlib
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core import ai as core_ai
from apps.core.templatetags.ui import money

from . import plan as pl
from . import services as sv
from .models import CardAsk

ZERO = Decimal(0)
FACT_MONTHS = 3          # months of steps on the sheet: this month and the next two (a tool gives later ones)
KEEP = 8                 # questions shown under the box

SYSTEM = """You are the credit-card helper inside FinTrack, a personal money app used in Bangladesh. One person asks about \
their own credit cards. They often pay a bill by paying a merchant by card (the merchant's QR): the merchant pays the \
other card's bill, or hands the cash back to their bank account or bKash, keeping a small cut. Their own money (salary) \
goes to the bills each month; the amount can change month to month.

The app has already worked everything out. FACTS below is exact and complete for today.

Rules:
- Every number you write must be copied exactly from FACTS or from a tool result. Never add, subtract, multiply, \
divide, round or estimate a number yourself. If you need a number that isn't there, call a tool. If no tool gives it, \
say where in the app to look ("Pay plan", "Card step today", "Check before paying a merchant").
- Buying something is a CHARGE on a card, never a payment. Paying a merchant's QR with a card is also a CHARGE on \
that card; the merchant then PAYS another card's bill. Say it that way: "charge UCB ৳10,153 at Rahim's QR; he pays \
৳10,000 into your DBBL bill".
- For a question about buying something, use CHECKED FOR THIS QUESTION if it's there, else call try_purchase. Never \
judge a purchase from the free limit alone.
- Never make up a step. The only steps are those in FACTS and in tool results.
- Never suggest going over a card's limit, skipping a bill, or paying less than the minimum.
- Keep it short and warm: at most about 150 words. Lead with the answer. Use a short numbered list for steps, each \
with the card, the amount and the day. No tables, no headings.
- If FACTS shows money that can't be paid ("not covered"), say so kindly and suggest the app's options: put in more \
own money that month, or an EMI.
- Write in the language asked for. Copy numbers digit for digit as written (৳ and English digits) and card and \
merchant names exactly as in FACTS, even in Bangla."""

TOOLS = [
    {
        "name": "try_purchase",
        "description": "Buying something on one card today: does it fit the card's free limit, and how the pay plan "
                       "changes (clear-by date, merchants' cuts, anything not covered). Use for 'can I buy…', 'which "
                       "card for…'. Call it once per card to compare cards. For the shop's EMI give installments and its yearly "
                       "rate (mostly 0): it sets it beside buying at once.",
        "input_schema": {
            "type": "object",
            "properties": {
                "card": {"type": "string", "description": "The card's name, as in FACTS."},
                "amount": {"type": "number", "description": "The price in taka."},
                "installments": {"type": "integer", "description": "Months of EMI, 2 to 36. 0: paid at once."},
                "rate": {"type": "number", "description": "The EMI's interest a year in %. 0 for a 0% EMI or paid at once."},
            },
            "required": ["card", "amount", "installments", "rate"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "try_own_money",
        "description": "A different amount of own money for the cards: every month from now (month empty) or one month "
                       "only (month as YYYY-MM). Gives the plan's clear-by date, total cuts, anything not covered, and "
                       "that month's steps. Use for 'what if I pay more/less'.",
        "input_schema": {
            "type": "object",
            "properties": {
                "amount": {"type": "number", "description": "Own money in taka."},
                "month": {"type": "string", "description": "YYYY-MM for one month only; empty for every month."},
            },
            "required": ["amount", "month"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "month_steps",
        "description": "The plan's steps for a later month than FACTS shows.",
        "input_schema": {
            "type": "object",
            "properties": {"month": {"type": "string", "description": "YYYY-MM"}},
            "required": ["month"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


def _d(d):
    return date_format(d, "j M Y") if d else "—"


def _month_name(start):
    return date_format(start, "F Y")


@dataclass
class Context:
    """What one question is answered from: read once from the records."""
    user: object
    today: date
    states: list
    setup: pl.Setup
    monthly: Decimal
    overrides: dict
    plan: pl.Plan


def context(user, today):
    from apps.accounts.models import UserProfile

    profile = UserProfile.objects.filter(user=user).first()
    monthly, overrides = pl.saved(profile, today)
    states = sv.states(user, today)
    setup = pl.prepare(user, today, states)
    return Context(user, today, states, setup, monthly, overrides, pl.simulate_kept(setup, monthly, overrides))


def _step_lines(m):
    """Each step as an action, spelling out which card is CHARGED and which bill is PAID — a small model mixes them up."""
    out = []
    for g in m.glance:
        bills = " and ".join(f"the {c.name} bill ({money(a)})" for c, a in g.bills)
        if g.kind == "held":
            out.append(f"- PAY {bills} from {g.wallet.name} {'by ' + _d(g.on) if g.kept else 'today'}: {money(g.sent)} that came out of a card is {'kept' if g.kept else 'waiting'} there"
                       + (f" (its charge {money(g.fee_out)})." if g.fee_out else "."))
        elif g.kind == "own":
            out.append(f"- PAY {money(g.amount)} of own money into {bills}, by {_d(g.on)}.")
        elif g.kind == "merchant":
            out.append(f"- {g.merchant.name} still owes you {money(g.amount)}: it goes into {bills}.")
        elif g.kind == "short":
            out.append(f"- NOT COVERED: {money(g.amount)} of {bills} can't be paid with the money planned "
                       f"(interest and a late fee follow).")
        elif g.route == "card":
            out.append(f"- PAY {bills} straight from the {g.card.name} card, between {_d(g.start)} and {_d(g.on)}: "
                       f"{money(g.charge)} is CHARGED on {g.card.name} (its fee {money(g.cut)} included). That charge is "
                       f"paid back with {g.card.name}'s bill due {_d(g.back_by)}.")
        elif g.route == "wallet":
            out.append(f"- PAY {bills} through {g.wallet.name}" + (f" (part {g.piece[0]} of {g.piece[1]}: the wallet has a daily limit)" if g.piece else "") + f", between {_d(g.start)} and {_d(g.on)}: send {money(g.sent)} from the "
                       f"{g.card.name} card to {g.wallet.name} ({money(g.charge)} is CHARGED on {g.card.name}, the bank's fee "
                       f"{money(g.fee_in)} included), then pay the bill from {g.wallet.name} (its charge {money(g.fee_out)}). That "
                       f"charge is paid back with {g.card.name}'s bill due {_d(g.back_by)}.")
        else:
            who = g.merchant.name if g.merchant else "a merchant"
            out.append(f"- PAY {bills} through {who}, between {_d(g.start)} and {_d(g.on)}: scan {who}'s QR with the "
                       f"{g.card.name} card for {money(g.charge)} — a CHARGE on {g.card.name}, not a payment to it. {who} "
                       f"pays {money(g.amount)} into {bills} and keeps {money(g.cut)}. That charge is paid back with "
                       f"{g.card.name}'s bill due {_d(g.back_by)}.")
    return out


def _month_block(m, usual=ZERO):
    head = f"{_month_name(m.start)} (own money {money(m.budget + m.paid)}{', changed for this month' if m.custom else ''}"
    if m.kept_before:
        head += f", plus {money(m.kept_before)} kept from the months before"
    if m.paid:
        head += f", {money(m.paid)} of it already paid"
    head += "):"
    tag = date_format(m.start, "M Y")
    lines = [f"- [{tag}] {x[2:]}" for x in _step_lines(m)] or [f"- [{tag}] No bills to pay."]
    if m.kept:
        lines.append(f"- Own money kept for later bills: {money(m.kept)}.")
    lines.append(f"- Owed on all cards at the end of the month, with these steps done "
                 f"({'the everyday shopping included' if usual else 'new purchases not counted'}): {money(m.left_after)}.")
    return "\n".join([head, *lines])


def facts(c):
    """The sheet the AI reads, in English (it answers in the person's language). Exact: worked out by the app."""
    with translation.override("en"):
        p, setup = c.plan, c.setup
        lines = [f"Today: {date_format(c.today, 'l j M Y')}."]
        own = f"Own money for the cards: {money(c.monthly)} a month"
        changed = [f"{_month_name(date(int(k[:4]), int(k[5:]), 1))}: {money(v)}" for k, v in sorted(c.overrides.items())]
        if changed:
            own += f" (changed: {'; '.join(changed)})"
        if setup.payday:
            own += f"; it comes on day {setup.payday} of the month"
        lines.append(own + ".")
        if not c.monthly and not c.overrides:
            lines.append("They haven't set their monthly own money in the Pay plan yet (0 is used).")
        lines.append("Cards (limit · owed now · free now · bill to pay · next bill · use of the limit — owing under the card's healthy "
                     "level on its bill day is better for the credit score):")
        for st in c.states:
            card = st.card
            if not card.is_active and st.owed <= 0:
                continue
            limit = money(card.limit) if card.limit is not None else "no limit"
            free = money(max(st.available, ZERO)) if st.available is not None else "—"
            if st.over > 0:
                free = f"0 (over the limit by {money(st.over)})"
            b = st.to_pay
            bill = (f"{money(b.left)} left of the bill made {_d(b.date)}, pay by {_d(b.due)} (minimum {money(max(b.min_due - b.paid, ZERO))})"
                    + (" — LATE" if b.due < c.today else "")) if b else "none"
            nxt = f"{money(st.next_new)} so far, bill on {_d(st.next_bill)}, pay by {_d(st.next_due)}"
            stopped = "" if card.is_active else " (stopped)"
            use = ""
            if card.limit and card.is_active:
                use = (f" · {st.use_pct}% used, over its healthy {st.target}% — pay {money(st.to_healthy)} before {_d(st.next_bill)} to get under"
                       if st.to_healthy > 0 else f" · {st.use_pct}% used, healthy (under {st.target}%)")
                if st.coming:
                    use += (" (repeating purchases still to come before that bill: "
                            + ", ".join(f"{x.name} {money(x.amount)} on {_d(x.day)}" for x in st.coming)
                            + f" — the bill would show about {st.bill_day_pct}%)")
            lines.append(f"- {card.name}{stopped}: {limit} · {money(st.owed)} · {free} · {bill} · {nxt}{use}.")
            for w in sv.card_waivers(card, c.today) if card.is_active else ():
                lines.append("  " + (f"{w.card.name}: " if sv.fee_for(w.card) else "") + _waive_line(w))
        if setup.merchants:
            lines.append("Merchants who still owe you money: " + "; ".join(
                f"{m.name} {money(a)}" for m, a, _c in setup.merchants) + ".")
        for m, _a, _c in setup.merchants:
            if m.pk in setup.turns:
                t = setup.turns[m.pk]
                lines.append(f"{m.name} usually gives the money back in {t.usual} day(s) (longest {t.longest}); the plan doesn't count it for a bill due sooner than {t.safe} day(s) after paying them.")
        for m, _a, _c in setup.merchants:
            days = sorted(d for pk, d in setup.said if pk == m.pk and d > c.today)
            if days:
                lines.append(f"{m.name} said they'd give money back on " + ", ".join(_d(d) for d in days) + "; the plan counts on it from then.")
        if setup.way and setup.way.merchant:
            lines.append(f"The cheapest merchant: {setup.way.merchant.name}, cut {setup.way.rate}%.")
            for o in setup.board if len(setup.board) > 1 or (setup.board and setup.board[0].word) else ():
                kept = f"kept their time {o.word.kept} of {o.word.times} times lately" if o.word else "no times on record"
                lines.append(f"Merchant {o.merchant.name}: cut {o.rate}%, {kept}, paid {o.lead} days before a pay-by date.")
        elif setup.no_way:
            lines.append("No merchant is saved, so the plan can't use one card to pay another.")
        if not setup.bills:
            lines.append("Nothing to pay on any card.")
            return "\n".join(lines)
        clear = f"all cards clear by {_d(p.free_by)}" if p.free_by else "not clear within 3 years at this amount"
        if p.usual:
            lines.append(f"Everyday shopping on the cards is counted in the plan: {money(p.usual)} a month (they said so). 'Clear' below means the debt is "
                         "gone and only that month's shopping is on the cards.")
        lines.append(f"The plan: everything owed {money(p.total)}; {clear}; merchants' cuts{' and charges' if p.charged else ''} on the way {money(p.cost)}"
                     + (f"; NOT COVERED in all {money(p.unpaid)}" if p.unpaid else "") + ".")
        if p.own_from:
            lines.append(f"From {_month_name(p.own_from)}, own money alone pays every bill (no more merchant steps).")
        tg = pl.targets(setup, c.overrides)
        if tg:
            lines.append("Own money a month to stop using merchants within: " + "; ".join(
                f"{n} months {money(v)}" for n, v in tg) + ".")
        from . import emi_compare as ec

        tip = ec.tip(p, c.today, 31)
        if tip:
            lines.append(f"EMI would cost less: turning {money(tip.amount)} of the {tip.bill.card.name} bill (pay by {_d(tip.bill.due)}) into {tip.option.months} "
                         f"installments of {money(tip.option.each)} saves about {money(tip.saves)} against merchants, "
                         + (f"by {tip.terms.bank.name}'s saved terms" if tip.known else "even at a bank's usual rate and fee")
                         + '. In the app: "Merchant or EMI?". It must be asked of the bank before the pay-by date.')
        lines.append("Steps, month by month:")
        for m in p.months[:FACT_MONTHS]:
            lines.append(_month_block(m, p.usual))
        if len(p.months) > FACT_MONTHS:
            lines.append(f"(Later months: use month_steps. The plan runs to {_month_name(p.months[-1].start)}.)")
        return "\n".join(lines)


# ── The tools: the app's own sums ────────────────────────────────────────────

def _card(c, name):
    name = str(name or "").strip().lower()
    cards = [st.card for st in c.states if st.card.is_active]
    for card in cards:
        if card.name.lower() == name:
            return card
    hits = [card for card in cards if name and (name in card.name.lower() or card.name.lower() in name)]
    if len(hits) == 1:
        return hits[0]
    raise ValueError("No card by that name. The cards are: " + ", ".join(card.name for card in cards) + ".")


def _amount(v):
    try:
        a = Decimal(str(v)).quantize(Decimal("0.01"))
    except Exception:
        raise ValueError("That isn't an amount in taka.")
    if a <= 0 or a >= Decimal("1e10"):
        raise ValueError("The amount must be above zero.")
    return a


def _month(c, key):
    key = str(key or "").strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", key):
        raise ValueError("A month is written YYYY-MM.")
    if key < pl.month_key(c.today):
        raise ValueError("That month is over.")
    return key


def _summary(p):
    out = [f"Clear by: {_d(p.free_by) if p.free_by else 'not within 3 years'}.", f"Merchants' cuts in all: {money(p.cost)}."]
    if p.unpaid:
        out.append(f"NOT COVERED: {money(p.unpaid)}.")
    if p.own_from:
        out.append(f"Own money alone pays every bill from {_month_name(p.own_from)}.")
    return out


def _waive_line(w):
    """The bank's target for skipping the card's annual fee, for the facts."""
    c = w.card
    if w.done:
        return f"Annual fee {money(c.annual_due)} on the {_d(w.bill)} bill: target reached, the bank should skip it."
    need = []
    if w.need_count:
        need.append(f"{w.count} of {w.need_count} purchases")
    if w.need_spend:
        need.append(f"{money(w.spent)} of {money(w.need_spend)} spent")
    out = (f"Annual fee {money(c.annual_due)} on the {_d(w.bill)} bill is skipped with " + (" or " if w.either else " and ").join(need)
           + f" by {_d(w.end)} ({w.days_left} days left; pace: {w.pace})")
    if c.waive_min:
        out += f"; only purchases of {money(c.waive_min)} or more count"
    if w.coming:
        out += f"; regular charges still to come add {w.coming_count}"
    return out + ". Only purchases and merchant (QR) payments count, not cash or fees."


def try_emi(c, card, amount, months, rate):
    """A purchase in installments, beside the same one paid at once (emi_compare.buy)."""
    from . import emi_compare as ec

    try:
        months, rate = int(months), Decimal(str(rate))
    except (ArithmeticError, TypeError, ValueError):
        raise ValueError("Installments are a number of months, the rate a yearly %.")
    if not 2 <= months <= 36 or not rate.is_finite() or not 0 <= rate <= ec.RATE_MOST:
        raise ValueError("Installments go from 2 to 36 months, the rate from 0 to 60% a year.")
    free = sv.free_limit(card, c.today)
    w = ec.buy(c.setup, (c.monthly, c.overrides), card, amount, free, months, rate, False, ZERO)
    out = [f"EMI CHECK: {money(amount)} on {card.name} in {months} installments at {rate.normalize():f}% a year, bought today."]
    if not w.fits:
        return "\n".join([*out, f"- Fits: NO. {card.name} has only {money(max(free, ZERO))} free, and an EMI takes the whole price from the limit at first."])
    out.append(f"- {money(w.each)} a month, the first on the bill of {_d(w.bill)}, to pay by {_d(w.due)}. Interest in all: {money(w.interest)}.")
    out.append(f"- Extra cost in all (interest and more merchants' cuts): {money(max(w.extra_cost, ZERO))}. Bought at once: {money(max(w.once.extra_cost, ZERO))}.")
    if w.short:
        out.append("- Some bills can't be paid with the money planned.")
    out.append(f"- All clear by {_d(w.after.free_by) if w.after.free_by else 'not within 3 years'} (at once: "
               f"{_d(w.once.after.free_by) if w.once.after.free_by else 'not within 3 years'}).")
    out.append("- The bank's processing fee isn't counted: ask about it.")
    return "\n".join(out)


def try_purchase(c, card, amount, installments=0, rate=0):
    card, amount = _card(c, card), _amount(amount)
    if installments:
        return try_emi(c, card, amount, installments, rate)
    free = sv.free_limit(card, c.today)
    w = pl.what_if(c.setup, c.monthly, c.overrides, card, amount, free)
    out = [f"PURCHASE CHECK: {money(amount)} on {card.name}, bought today."]
    if not w.fits:
        out.append(f"- Fits: NO. {card.name} has only {money(max(free, ZERO))} free; it would go over the limit. "
                   f"Don't buy it on {card.name}.")
        return "\n".join(out)
    if free is not None:
        out.append(f"- Fits: yes. Free on {card.name}: {money(max(free, ZERO))} now, {money(w.free_after)} after it.")
    out.append(f"- It is an ordinary purchase on {card.name} (no merchant). It goes on {card.name}'s bill of {_d(w.bill)}, "
               f"to pay by {_d(w.due)}.")
    b, a = w.before, w.after
    effect = []
    if a.free_by != b.free_by:
        effect.append(f"all clear by {_d(a.free_by) if a.free_by else 'not within 3 years'} instead of {_d(b.free_by) if b.free_by else 'not within 3 years'}")
    else:
        effect.append(f"still all clear by {_d(a.free_by) if a.free_by else 'not within 3 years'}")
    if w.extra_cost >= 1:
        effect.append(f"merchants' cuts {money(a.cost)} instead of {money(b.cost)} ({money(w.extra_cost)} more)")
    if w.months_later:
        effect.append(f"merchant steps go on {w.months_later} month(s) longer")
    if w.short:
        effect.append("some bills can't be paid with the money planned")
    out.append("- Effect on the plan: " + "; ".join(effect) + ".")
    verdict = {"good": "Fine — the plan works the same way.",
               "warn": f"Possible, but it costs {money(w.extra_cost)} more in merchants' cuts or takes longer." if w.extra_cost >= 1
               else "Possible, but it takes longer.",
               "critical": "Not a good idea now."}[w.tone]
    wv = sv.waiver(card, c.today) if card.is_active else None
    if wv and not wv.done and wv.start <= c.today <= wv.end and not (card.waive_min and amount < card.waive_min):
        out.append(f"- Annual fee: it counts towards skipping {card.name}'s {money(card.annual_due)} fee "
                   f"({wv.count + 1} of {wv.need_count} purchases after it)." if wv.need_count else
                   f"- Annual fee: it counts towards skipping {card.name}'s {money(card.annual_due)} fee.")
    out.append(f"- Verdict: {verdict}")
    out.append("- The month's steps in FACTS don't include it; the pay plan works them out again once it's recorded.")
    return "\n".join(out)


def try_own_money(c, amount, month=""):
    try:
        amount = Decimal(str(amount if amount not in (None, "") else 0)).quantize(Decimal("0.01"))
    except Exception:
        raise ValueError("That isn't an amount in taka.")
    if not 0 <= amount < Decimal("1e10"):
        raise ValueError("The amount can't be below zero.")
    month = str(month or "").strip()
    if month:
        key = _month(c, month)
        overrides, monthly = {**c.overrides, key: amount}, c.monthly
        what = f"{money(amount)} of own money in {key} only (other months as now)"
    else:
        key = pl.month_key(c.today)
        overrides, monthly = {}, amount
        what = f"{money(amount)} of own money every month from now"
    p = pl.simulate(c.setup, monthly, overrides)
    out = [f"With {what}:", *_summary(p), f"Now (as saved): {' '.join(_summary(c.plan))}"]
    m = next((m for m in p.months if m.key == key), None)
    if m is not None:
        out.append(_month_block(m, c.plan.usual))
    return "\n".join(out)


def month_steps(c, month):
    key = _month(c, month)
    m = next((m for m in c.plan.months if m.key == key), None)
    if m is None:
        return "No bills in that month: the cards are clear by then." if c.plan.free_by else "That month is past the plan's 3 years."
    return _month_block(m, c.plan.usual)


def call_tool(c):
    def run(name, data):
        with translation.override("en"):
            if name == "try_purchase":
                return try_purchase(c, data.get("card"), data.get("amount"), data.get("installments") or 0, data.get("rate") or 0)
            if name == "try_own_money":
                return try_own_money(c, data.get("amount"), data.get("month", ""))
            if name == "month_steps":
                return month_steps(c, data.get("month"))
        raise ValueError("No such tool.")
    return run


# ── Checked before asking: an amount in the question ─────────────────────────

BN_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
AMOUNT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(k\b|thousand|hajar|hazar|হাজার|lakh|lac|lak\b|lacs|lakhs|লাখ|লক্ষ)?", re.I)
BUY = re.compile(r"buy|purchase|spend|afford|kin|কিন|কেন|খরচ|order|phone|fridge|tv|laptop", re.I)


def amounts(question):
    """Taka amounts in a question: "50,000", "50k", "৫০ হাজার", "1.5 lakh" → [50000, …] (at least ৳100)."""
    text = (question or "").translate(BN_DIGITS)
    out = []
    for num, unit in AMOUNT.findall(text):
        try:
            v = Decimal(num.replace(",", ""))
        except Exception:
            continue
        u = (unit or "").lower()
        if not u and "," not in num and 1900 <= v <= 2100:
            continue                                    # a year, not taka
        if u in ("k", "thousand", "hajar", "hazar", "হাজার"):
            v *= 1000
        elif u:
            v *= 100000
        if 100 <= v < Decimal("1e9") and v not in out:
            out.append(v)
    return out[:2]


def checked(c, question):
    """A purchase in the question, checked by the app before the AI sees it: on the card named, else on each card —
    so the answer doesn't hang on the model calling a tool, and it takes one call less."""
    found = amounts(question)
    if not found or not BUY.search(question or "") and not any(st.card.name.lower() in (question or "").lower() for st in c.states):
        return ""
    q = (question or "").lower()
    cards = [st.card for st in c.states if st.card.is_active]
    named = [card for card in cards if card.name.lower() in q]
    with translation.override("en"):
        return "\n".join(try_purchase(c, card.name, a) for a in found for card in (named or cards))


# ── Asking ───────────────────────────────────────────────────────────────────

UNIT = r"\s*(k\b|thousand|hajar|hazar|হাজার|lakhs?|lacs?|লাখ|লক্ষ)?"
FIGURE = re.compile(r"(?:৳|tk\.?|bdt)\s*(\d[\d,]*(?:\.\d+)?)" + UNIT + r"|(\d[\d,]*(?:\.\d+)?)" + UNIT + r"\s*(?:taka|tk\b|টাকা)", re.I)


def _figures(text):
    """Every amount in taka written in `text`: "৳1,85,988", "৳৩০,০০০", "30000 taka", "৳2.1 lakh" → {Decimal}."""
    out = set()
    for a, u, b, w in FIGURE.findall((text or "").translate(BN_DIGITS)):
        try:
            v, unit = Decimal((a or b).replace(",", "")), (u or w).lower()
        except ArithmeticError:
            continue
        out.add(v * (1 if not unit else 1000 if unit[0] in "kth" or unit == "হাজার" else 100000))
    return out


def not_ours(answer, *sources):
    """Amounts in the AI's answer that aren't in anything the app gave it (FACTS, the tools' results, the question):
    it was told to copy, never to work out — so these may be wrong, and the person is told."""
    known = set().union(*(_figures(s) for s in sources))
    return sorted(x for x in _figures(answer) if x not in known)


def presets():
    """Questions to tap, so nothing has to be typed."""
    return [
        _("What should I pay this month and next month, from which card?"),
        _("When will my cards be clear, and how can I get there sooner?"),
        _("Which card is best for a ৳50,000 purchase now?"),
        _("What if I put in ৳10,000 more each month?"),
    ]


def _language():
    return "Bangla (বাংলা)" if (translation.get_language() or "").startswith("bn") else "English"


def _key(question, sheet, lang, model):
    norm = " ".join(question.lower().split())
    return hashlib.sha256("\x1f".join([model, lang, norm, sheet]).encode()).hexdigest()


@dataclass
class Answer:
    ask: CardAsk
    saved: bool                  # answered from before: no new tokens


def ask(user, question, today):
    """Answer `question` about the user's cards: the same one about the same plan from before, else the AI. Raises
    core.ai.AiError (a message for the person)."""
    question = " ".join(str(question or "").split())[:500]
    if len(question) < 3:
        raise core_ai.AiError(_("Type a question first."))
    s = core_ai.server()
    c = context(user, today)
    sheet = facts(c)
    lang = _language()
    key = _key(question, sheet, lang, s.ai_model)
    old = CardAsk.objects.filter(user=user, key=key).first()
    if old is not None:
        return Answer(old, True)
    why = core_ai.room(user, s)
    if why:
        raise core_ai.AiError(why)
    extra = checked(c, question)
    if extra:
        sheet += f"\n\nCHECKED FOR THIS QUESTION (the app's own what-if, exact):\n{extra}"
    prompt = f"FACTS (worked out by the app — exact):\n{sheet}\n\nQUESTION: {question}\n\nAnswer in {lang}."
    said, tool = [], call_tool(c)

    def call(name, data):
        said.append(tool(name, data))
        return said[-1]

    r = core_ai.run(SYSTEM, prompt, TOOLS, call, s)
    odd = not_ours(r.text, prompt, " ".join(f"৳{x}" for x in amounts(question)), *said)
    if odd:
        r.text += "\n\n" + _("Careful: the app didn't work out %(list)s. Go by the pay plan's own figures.") % {"list": ", ".join(money(x) for x in odd)}
    a = CardAsk.objects.create(user=user, question=question, answer=r.text, key=key, model=r.model,
                               tokens_in=r.tokens_in, tokens_out=r.tokens_out)
    return Answer(a, False)


def recent(user):
    return list(CardAsk.objects.filter(user=user)[:KEEP])
