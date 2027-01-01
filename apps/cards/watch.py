"""What the app keeps an eye on for you, beyond the bills themselves:

Bank charges you may not owe (fee_flags)
    A bank charge recorded on a card is checked against the card's own bills:

    * a late fee after a bill whose minimum was paid by its date;
    * interest after a bill paid in full by its date (and the bill before it too —
      interest still owed from a bill paid late can come one bill later);
    * an annual fee when the bank's target for skipping it was reached, or one
      well above the fee set on the card (more than the fee + 15% VAT);
    * the same charge twice on one bill;
    * by Bangladesh Bank's rules (rules.py): a second late fee for the same missed bill, or on a later one with
      nothing new spent since; a late fee when only the bank's own fees were unpaid; more interest than the most
      allowed a year could come to; and a charge from before you had the card.

    Each is a FeeFlag: what's odd, why, and what to do (call the bank). Once you
    say it's right, or record the money back, it's checked (CardEntry.fee_checked)
    and not raised again.

A higher limit (limit_nudge)
    Six bills in a row paid in full on time — and again at 12, 18… — is a good
    time to ask the bank for a higher limit: the same spending is then a smaller
    share of the limit, which is better for your credit record. Not on a card
    hardly used (under 30% of its limit on every one of those bills, and now):
    it doesn't need one. Once you say you asked (or not now), it rests six
    months (Card.limit_nudged).

Family add-on cards (addon_rows)
    An add-on (supplementary) card shares the main card's limit and bill. Records
    say who used the card (CardEntry.holder); this adds up each person's spending
    this month, against the cap you set for them, and their part of the bill.
    Each month is a Statement to send them or settle up; each year a FamilyYear.

Reminders (unsettled, reminder_text, wa_link)
    A family member who pays you back and still owes for a month gone by: a
    polite message, ready to send on WhatsApp (to their number, if you saved it).

Your caps by category (card_cap_rows) and the trend (cat_trends)
    "Eating out up to ৳5,000 a month" over everything bought on your cards; and
    each category this month against the same days last month.

"What for?" from the note (category_hints)
    The category your past purchases with the same note had — "Shwapno" was
    Groceries — so the purchase form can fill it in for you.
"""
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Max, Sum
from django.db.models.functions import TruncMonth
from django.utils.formats import date_format
from django.utils.translation import gettext as _, ngettext

from apps.core.templatetags.ui import money

from . import rules, services as sv
from .models import AddonCap, AddonCard, AddonSettle, CardCap, CardEntry, CardSplit, ChargeType, EntryKind

ZERO = Decimal(0)
VAT = Decimal("1.15")
TWICE_TYPES = (ChargeType.LATE, ChargeType.ANNUAL, ChargeType.INTEREST, ChargeType.OTHER)   # not VAT or the automatic foreign fee


def _d(d, fmt="j M"):
    return date_format(d, fmt)


WHOLE_DAYS = 45            # a card added longer ago than this has no unknown older bill left


# ── Bank charges you may not owe ─────────────────────────────────────────────

@dataclass
class FeeFlag:
    entry: CardEntry
    why: str                  # late_paid · interest_paid · annual_waived · annual_free · annual_more · twice · before_card · too_early · late_again · late_nonew · late_fees · interest_high
    title: str
    text: str
    vat: CardEntry = None     # the VAT the bank put on it, if recorded: it comes back with it
    rule: str = ""            # which of Bangladesh Bank's rules it's against, for the letter (letter._rule)

    @property
    def back(self):
        """What to ask back: the charge, and the VAT on it."""
        return self.entry.amount + (self.vat.amount if self.vat else ZERO)

    @property
    def key(self):
        return f"fee:{self.entry.pk}"


def _bill_before(st, d):
    """The newest bill whose pay-by date was day d or before it: the one a late fee or interest on day d is about."""
    return next((b for b in reversed(st.bills) if b.due <= d), None)


def _vat_for(st, e, used):
    """The VAT recorded with charge e: on the same bill, about 15% of it."""
    b = sv.bill_for(st.card, e.date)
    want = e.amount * (VAT - 1)
    for x in st.events:
        v = x.entry
        if (v is not None and v.kind == EntryKind.CHARGE and v.charge_type == ChargeType.VAT and v.pk not in used
                and sv.bill_for(st.card, v.date) == b and abs(v.amount - want) <= 1):
            used.add(v.pk)
            return v
    return None


def _nothing_due_yet(st, e):
    """A late fee or interest before any bill's pay-by date. Only when the records are whole: nothing was owed when the card was added, and
    it's new or was added long enough ago that the fee can't be about a bill from before."""
    c = st.card
    if _bill_before(st, e.date) or c.opening_balance or not (c.opened_on or e.date >= c.opening_date + timedelta(days=WHOLE_DAYS)):
        return False
    return e.charge_type == ChargeType.LATE or not any(x.entry is not None and x.kind == EntryKind.CASH and x.date <= e.date for x in st.events)


def _why(st, e, charges, today):
    """(why, the bill or waiver it's about) for a charge that looks wrong, or None."""
    c = st.card
    if c.opened_on and e.date < c.opened_on:
        return "before_card", c.opened_on
    if e.charge_type in (ChargeType.LATE, ChargeType.INTEREST) and _nothing_due_yet(st, e):
        return "too_early", next((b for b in st.bills if b.due > e.date), None)
    if e.charge_type == ChargeType.LATE:
        b = _bill_before(st, e.date)
        if b and b.status in (sv.PAID, sv.PARTIAL, sv.NONE):
            return "late_paid", b
    elif e.charge_type == ChargeType.INTEREST:
        b = _bill_before(st, e.date)
        if b and b.status in (sv.PAID, sv.NONE):
            i = st.bills.index(b)
            prev = st.bills[i - 1] if i else None
            # money taken out (a cash advance) has interest from the first day, paid on time or not
            cash = any(x.entry is not None and x.kind == EntryKind.CASH and (prev.date if prev else date.min) < x.date <= e.date
                       for x in st.events)
            if (prev is None or prev.status in (sv.PAID, sv.NONE)) and not cash:
                return "interest_paid", b
    owners = {}
    if e.charge_type == ChargeType.ANNUAL:
        owners = sv.fee_owners(sv.fee_cards(c), [x for x in charges if x.charge_type == ChargeType.ANNUAL])
        f = owners.get(e.pk) or c                      # the card's own fee, or an add-on card's
        if sv.fee_free(f, e.date):
            return "annual_free", f
        if f.annual_fee and e.amount > f.annual_fee * VAT + 1:
            return "annual_more", f
        w = waiver_at(f, e.date, today)
        if w and w.done:
            return "annual_waived", w
    if e.charge_type in TWICE_TYPES:
        b = sv.bill_for(c, e.date)
        first = next((x for x in charges if x.pk != e.pk and x.charge_type == e.charge_type and x.amount == e.amount
                      and owners.get(x.pk) is owners.get(e.pk)
                      and sv.bill_for(c, x.date) == b and (x.date, x.pk) < (e.date, e.pk)), None)
        if first:
            return "twice", first
    if e.charge_type == ChargeType.LATE:
        b = _bill_before(st, e.date)
        first = next((x for x in charges if x.charge_type == ChargeType.LATE and (x.date, x.pk) < (e.date, e.pk)
                      and _bill_before(st, x.date) is b), None) if b else None
        if first:
            return "late_again", (b, first)
        last = next((x for x in reversed(charges) if x.charge_type == ChargeType.LATE and (x.date, x.pk) < (e.date, e.pk)), None) if b else None
        was = _bill_before(st, last.date) if last else None
        if was and was.status in rules.UNPAID and rules.no_new_debt(st, was, b):
            return "late_nonew", (b, last)
        if b and rules.fees_only(st, b):
            return "late_fees", b
    if e.charge_type == ChargeType.INTEREST:
        cap = rules.caps().rate
        most = rules.most_interest(st, e, _bill_before(st, e.date), cap)
        if most is not None and e.amount > most * rules.SLACK + 1:
            return "interest_high", (most, cap)
    return None


def waiver_at(card, d, today):
    """The bank's target for skipping the annual fee, as it stood for a fee charged on day d (the fee bill nearest
    to it), or None when the card has no target."""
    if not (card.annual_fee_month and (card.waive_count or card.waive_spend)):
        return None
    bills = [sv.bill_on(card, y, card.annual_fee_month) for y in (d.year - 1, d.year, d.year + 1)]
    bill = min(bills, key=lambda b: abs((sv.cutoff(card, b) - d).days))
    start, end = sv.waive_days(card, bill)
    return sv._counts(sv.Waiver(card, start, end, today, bill=bill))


def _flag(st, e, why, about, vat):
    c, a = st.card, money(e.amount)
    if why == "late_paid":
        b = about
        title = _("%(card)s: a late fee of %(a)s you may not owe") % {"card": c, "a": a}
        if b.status == sv.NONE:
            text = _("Nothing was owed on the %(bill)s bill, so there should be no late fee.") % {"bill": _d(b.date)}
        elif b.status == sv.PAID:
            text = _("The %(bill)s bill was paid in full by its date (%(due)s), so there should be no late fee.") % {
                "bill": _d(b.date), "due": _d(b.due)}
            text += _next_day(b)
        else:
            text = _("The minimum of the %(bill)s bill (%(min)s) was paid by its date (%(due)s), so there should be no late fee.") % {
                "bill": _d(b.date), "min": money(b.min_due), "due": _d(b.due)}
            text += _next_day(b)
    elif why == "interest_paid":
        b = about
        title = _("%(card)s: interest of %(a)s you may not owe") % {"card": c, "a": a}
        text = (_("Nothing was owed on the %(bill)s bill, so there should be no interest.") if b.status == sv.NONE else
                _("The %(bill)s bill was paid in full by its date (%(due)s), so there should be no interest.")) % {
            "bill": _d(b.date), "due": _d(b.due)}
        text += _next_day(b)
    elif why == "annual_waived":
        w = about
        title = _("%(card)s: an annual fee of %(a)s the bank should have skipped") % {"card": w.card, "a": a}
        did = []
        if w.need_count:
            did.append(ngettext("%(n)s purchase", "%(n)s purchases", w.count) % {"n": w.count})
        if w.need_spend:
            did.append(_("%(s)s spent") % {"s": money(w.spent)})
        text = _("Between %(start)s and %(end)s you made %(did)s on it, which reaches the bank's target for skipping the fee.") % {
            "start": _d(w.start, "j M Y"), "end": _d(w.end, "j M Y"), "did": _(" and ").join(did)}
    elif why == "annual_free":
        c = about
        title = _("%(card)s: an annual fee of %(a)s in its free first year") % {"card": c, "a": a}
        text = _("You got this card on %(d)s, and its first year has no annual fee.") % {"d": _d(c.opened_on, "j M Y")}
    elif why == "annual_more":
        c = about
        title = _("%(card)s: an annual fee of %(a)s, more than the card's %(fee)s") % {"card": c, "a": a, "fee": money(c.annual_fee)}
        text = _("The fee set on this card is %(fee)s (%(vat)s with 15%% VAT). Ask the bank why it's more. If it raised the fee, "
                 "change it under Edit card.") % {"fee": money(c.annual_fee), "vat": money(sv.q(c.annual_fee * VAT))}
    elif why == "too_early":
        b = about
        title = (_("%(card)s: a late fee of %(a)s you may not owe") if e.charge_type == ChargeType.LATE else
                 _("%(card)s: interest of %(a)s you may not owe")) % {"card": c, "a": a}
        text = _("No bill had reached its pay-by date yet, so nothing was late.")
        if b:
            text += " " + _("The first one, of %(bill)s, is to pay by %(due)s.") % {"bill": _d(b.date), "due": _d(b.due)}
    elif why == "before_card":
        title = _("%(card)s: %(what)s of %(a)s from before you had the card") % {"card": c, "what": e.title, "a": a}
        text = _("You got this card on %(d)s. A bank can't charge anything before a card is in use. If the date under Edit card is wrong, "
                 "put it right there.") % {"d": _d(about, "j M Y")}
    elif why == "late_again":
        b, first = about
        title = _("%(card)s: a second late fee of %(a)s for the same bill") % {"card": c, "a": a}
        text = _("The late fee for the bill due on %(due)s was charged on %(d)s already. By Bangladesh Bank's rules a late fee is charged only "
                 "once for a missed bill.") % {"due": _d(b.due), "d": _d(first.date)}
    elif why == "late_nonew":
        b, first = about
        title = _("%(card)s: another late fee of %(a)s, with nothing new spent") % {"card": c, "a": a}
        text = _("A late fee was charged on %(d)s already, and nothing new has gone on the card since. By Bangladesh Bank's rules it can only be "
                 "charged again when there's new spending.") % {"d": _d(first.date)}
    elif why == "late_fees":
        b = about
        title = _("%(card)s: a late fee of %(a)s on the bank's own fees") % {"card": c, "a": a}
        text = _("Only the bank's own fees were unpaid on the %(bill)s bill, no purchase or cash. By Bangladesh Bank's rules there's no late fee on "
                 "those (interest may still be charged).") % {"bill": _d(b.date)}
    elif why == "interest_high":
        most, cap = about
        title = _("%(card)s: interest of %(a)s looks too high") % {"card": c, "a": a}
        text = _("At %(cap)s a year, the most Bangladesh Bank allows, it comes to about %(most)s at most: counted from the day after the pay-by date, "
                 "only on what was unpaid. Ask the bank how it was counted — or some records may be missing here.") % {"cap": rules.pct(cap), "most": money(most)}
    else:
        first = about
        title = _("%(card)s: %(what)s charged twice — %(a)s") % {"card": c, "what": e.title, "a": a}
        text = _("The same charge is on %(d1)s and %(d2)s, on the same bill. If the bank charged it twice by mistake, ask for one back. "
                 "If both were recorded by mistake, delete one.") % {"d1": _d(first.date), "d2": _d(e.date)}
    if vat:
        text += " " + _("The %(v)s VAT on it should come back with it.") % {"v": money(vat.amount)}
    if why != "twice":
        text += " " + _("Call the bank (or write in its app) and ask them to take it off. When they do, tap “Got it back”.")
    rule = why if why in ("late_again", "late_nonew", "late_fees", "interest_high", "before_card") else \
        "late_day" if why in ("late_paid", "interest_paid") and about.until else ""
    return FeeFlag(e, why, title, text, vat, rule)


def _next_day(b):
    """" It was paid on Sunday 27 Dec…" — on time, because the date itself was a day banks are closed."""
    if not b.until:
        return ""
    return " " + _("That date was a day banks are closed, so paying by the next working day, %(d)s, is on time too.") % {"d": _d(b.until, "l, j M")}


def fee_flags(st, today, only=None, told=False):
    """Bank charges on the card (a CardState) that look wrong, newest first. `only`: just this entry's flag. `told`: the bank was told
    about it already, and what's wrong is wanted all the same (for the letter)."""
    charges = [x.entry for x in st.events if x.entry is not None and x.kind == EntryKind.CHARGE and x.entry.amount > 0
               and x.date <= today]
    out, used = [], set()
    for e in sorted(charges, key=lambda x: (x.date, x.pk)):
        if (e.fee_checked or e.disputed_on) and not told or e.charge_type == ChargeType.VAT or (only is not None and e.pk != only):
            continue
        r = _why(st, e, charges, today)
        if r:
            out.append(_flag(st, e, r[0], r[1], _vat_for(st, e, used) if r[0] != "twice" else None))
    out.reverse()
    return out


def flag_for(entry, today, st=None, told=False):
    """The one charge's flag, or None (the record's own page, the message after saving it)."""
    if entry.kind != EntryKind.CHARGE or (entry.fee_checked or entry.disputed_on) and not told:
        return None
    st = st or sv.card_state(entry.card, today)
    return next(iter(fee_flags(st, today, only=entry.pk, told=told)), None)


# ── Asking for a higher limit ────────────────────────────────────────────────

LIMIT_STREAK = 6           # bills in a row paid in full on time
LIMIT_REST_DAYS = 182      # after "I asked" / "Not now"
# a card never used more than its healthy level (CardState.target, 30% unless set) doesn't need more
LIMIT_RAISE = Decimal("1.5")   # banks usually raise by about half


@dataclass
class LimitNudge:
    card: object
    streak: int
    used_pct: int          # how much of the limit is used now
    peak_pct: int          # the most any of those bills took of it
    new_limit: Decimal     # an example: the limit half as much again

    @property
    def milestone(self):
        return self.streak // LIMIT_STREAK * LIMIT_STREAK

    @property
    def peak_after(self):
        return int(self.peak_pct / LIMIT_RAISE)

    @property
    def used_after(self):
        return int(self.used_pct / LIMIT_RAISE)


def limit_nudge(st, today):
    c = st.card
    if not c.is_active or not c.limit or st.over:
        return None
    if c.limit_nudged and (today - c.limit_nudged).days < LIMIT_REST_DAYS:
        return None
    r = sv.pay_record([st], today, days=3 * 365)
    if r.streak < LIMIT_STREAK:
        return None
    done = sorted((b for b in st.bills if b.status == sv.PAID and b.due < today), key=lambda b: b.due)[-r.streak:]
    peak = max([int(b.closing * 100 / c.limit) for b in done] + [st.used_pct or 0])
    if peak < st.target:
        return None
    return LimitNudge(c, r.streak, st.used_pct or 0, peak, sv.q(c.limit * LIMIT_RAISE))


# ── Family add-on cards ──────────────────────────────────────────────────────

ADDON_KINDS = (EntryKind.SPEND, EntryKind.MERCHANT, EntryKind.REFUND, EntryKind.CHARGE)
CAP_NEAR = 80              # % of the monthly cap: "nearly used"


@dataclass
class CapRow:
    """One category cap (AddonCap) against what was spent in it this month."""
    cap: AddonCap
    spent: Decimal = ZERO
    coming: Decimal = ZERO         # repeating purchases still to come this month (repeats.coming)

    @property
    def limit(self):
        return self.cap.month_cap

    @property
    def left(self):
        return self.limit - self.spent

    @property
    def over(self):
        return max(self.spent - self.limit, ZERO)

    @property
    def pct(self):
        return max(0, min(100, int(self.spent * 100 / self.limit)))

    @property
    def after(self):
        """With what's still coming this month."""
        return self.spent + self.coming

    @property
    def coming_pct(self):
        """The part of the bar for what's coming (on top of `pct`)."""
        return max(0, min(100, int(self.after * 100 / self.limit)) - self.pct)

    @property
    def tone(self):
        if self.spent > self.limit:
            return "critical"
        return "warn" if self.pct >= CAP_NEAR or self.after > self.limit else "good"

    def js(self):
        return {"cat": self.cap.category_id, "name": self.cap.category.name, "cap": float(self.limit), "spent": float(self.spent)}


@dataclass
class AddonRow:
    addon: AddonCard
    month: Decimal = ZERO          # spent this calendar month (less refunds)
    bill: Decimal = ZERO           # their part of the card's latest bill
    year: Decimal = ZERO           # spent this calendar year
    count: int = 0                 # purchases this month
    cats: list = None              # CapRow per category cap, this month
    fee: object = None             # the card with this add-on's own fee on it (services.addon_fee_card)
    owes: object = None            # Owing: what they still owe for months gone by (if they pay you back)

    @property
    def cap(self):
        return self.addon.month_cap

    @property
    def left(self):
        return None if self.cap is None else self.cap - self.month

    @property
    def over(self):
        return ZERO if self.cap is None else max(self.month - self.cap, ZERO)

    @property
    def pct(self):
        return None if not self.cap else max(0, min(100, int(self.month * 100 / self.cap)))

    @property
    def own_tone(self):
        if self.cap is None:
            return "good"
        if self.month > self.cap:
            return "critical"
        return "warn" if self.pct >= CAP_NEAR else "good"

    @property
    def tone(self):
        """The worst of the monthly cap and the category caps."""
        tones = [self.own_tone] + [c.tone for c in self.cats or ()]
        return "critical" if "critical" in tones else "warn" if "warn" in tones else "good"

    def js(self):
        return {"id": self.addon.pk, "name": self.addon.name, "last4": self.addon.last4,
                "cap": float(self.cap) if self.cap is not None else None, "month": float(self.month),
                "cats": {str(c.cap.category_id): c.js() for c in self.cats or ()}}


def _signed(kind, amount):
    return -amount if kind == EntryKind.REFUND else amount


def month_spent(addon, today, exclude=None):
    rows = addon.entries.filter(kind__in=ADDON_KINDS, date__year=today.year, date__month=today.month)
    if exclude:
        rows = rows.exclude(pk=exclude)
    rows = list(rows.values_list("kind", "amount"))
    return sum((_signed(k, a) for k, a in rows), ZERO), sum(1 for k, _a in rows if k == EntryKind.SPEND)


def cat_sums(entries, by_holder=False):
    """{category id (None: not given): spent} over these card records — purchases and charges, less refunds — a purchase
    split across categories counted by its parts (CardSplit). Your own payments through a merchant aren't spending: they
    give the money back (their cut is under fees); a family member's are, on their own add-on card. With by_holder, keyed
    (holder id, category id)."""
    entries = entries.filter(kind__in=ADDON_KINDS).exclude(kind=EntryKind.MERCHANT, holder__isnull=True)
    out = {}

    def add(key, kind, total):
        out[key] = out.get(key, ZERO) + _signed(kind, total)

    for r in entries.filter(splits__isnull=True).values("holder_id", "category_id", "kind").annotate(t=Sum("amount")):
        add((r["holder_id"], r["category_id"]) if by_holder else r["category_id"], r["kind"], r["t"])
    for r in (CardSplit.objects.filter(entry__in=entries).values("entry__holder_id", "category_id", "entry__kind")
              .annotate(t=Sum("amount"))):
        add((r["entry__holder_id"], r["category_id"]) if by_holder else r["category_id"], r["entry__kind"], r["t"])
    return out


def entry_categories(entry):
    """The categories a purchase is for: its parts' when it's split, else its own (an empty set: none)."""
    cats = {s.category_id for s in entry.splits.all() if s.category_id}
    return cats or ({entry.category_id} if entry.category_id else set())


def with_categories(sums):
    """[(ExpenseCategory or None, amount)] from cat_sums(), most first, the empty ones left out."""
    from apps.expense.models import ExpenseCategory

    cats = {c.pk: c for c in ExpenseCategory.objects.filter(pk__in=[k for k in sums if k])}
    return sorted(((cats.get(k), v) for k, v in sums.items() if v != 0), key=lambda t: -t[1])


def _cat_spent(addon, category_id, y, m, exclude=None):
    rows = addon.entries.filter(date__year=y, date__month=m)
    if exclude:
        rows = rows.exclude(pk=exclude)
    return cat_sums(rows).get(category_id, ZERO)


def cap_rows(addon, today, exclude=None):
    """Each category cap of a family member, against this month's spending in it."""
    from .repeats import coming_by_cat

    caps = list(addon.caps.select_related("category"))
    soon = coming_by_cat(addon.card.user, today, holder=addon) if caps else {}
    return [CapRow(c, _cat_spent(addon, c.category_id, today.year, today.month, exclude), soon.get(c.category_id, ZERO))
            for c in caps]


def addon_rows(card, today, st=None, active_only=False):
    """Each add-on card on `card`, with this month's spending and their part of the latest bill."""
    from apps.core.once import rows_of
    from apps.core.promises import open_for

    addons = rows_of(card, "addons", card.addons.all)
    if active_only:
        addons = [a for a in addons if a.is_active]
    if not addons:
        return []

    bill, said = None, open_for(card.user, "family", today)
    if st is not None:
        bill = st.to_pay or st.bill
    out = []
    for a in addons:
        r = AddonRow(a)
        r.fee = sv.addon_fee_card(a, card) if a.is_active and a.annual_fee and a.fee_month else None
        r.month, r.count = month_spent(a, today)
        r.cats = cap_rows(a, today)
        rows = unsettled(a, today)
        r.owes = Owing(a, rows, said.get(a.pk)) if rows else None
        r.year = sum((_signed(k, x) for k, x in a.entries.filter(kind__in=ADDON_KINDS, date__year=today.year).values_list("kind", "amount")), ZERO)
        if bill is not None:
            r.bill = sum((x.billable for x in bill.events if x.entry is not None and x.entry.holder_id == a.pk), ZERO)
        out.append(r)
    return out


def all_addon_rows(user, today, states=None):
    """Every add-on card in use on your cards in use (the dashboard), with the card's state when given."""
    by_card = {s.card.pk: s for s in states} if states else {}
    out, cards = [], {}
    for a in AddonCard.objects.filter(card__user=user, is_active=True, card__is_active=True).select_related("card"):
        cards.setdefault(a.card_id, a.card)
    for pk, c in cards.items():
        out.extend(addon_rows(c, today, by_card.get(pk), active_only=True))
    return out


def cap_text(row):
    """“৳12,000 of the ৳15,000 cap used this month — ৳3,000 left.”"""
    if row.cap is None:
        return ""
    if row.month > row.cap:
        return _("%(m)s spent this month — %(over)s over the %(cap)s cap.") % {
            "m": money(row.month), "over": money(row.month - row.cap), "cap": money(row.cap)}
    return _("%(m)s of the %(cap)s cap used this month — %(left)s left.") % {
        "m": money(row.month), "cap": money(row.cap), "left": money(row.left)}


def cat_cap_text(c):
    """“Groceries: ৳6,000 of ৳8,000 this month — ৳2,000 left.”"""
    if c.spent > c.limit:
        return _("%(cat)s: %(m)s this month — %(over)s over the %(cap)s cap.") % {
            "cat": c.cap.category.name, "m": money(c.spent), "over": money(c.over), "cap": money(c.limit)}
    text = _("%(cat)s: %(m)s of %(cap)s this month — %(left)s left.") % {
        "cat": c.cap.category.name, "m": money(c.spent), "cap": money(c.limit), "left": money(c.left)}
    if c.coming > 0:                   # repeating purchases still to come
        if c.after > c.limit:
            text += " " + _("%(c)s more is coming from repeating purchases — that takes it %(over)s over.") % {
                "c": money(c.coming), "over": money(c.after - c.limit)}
        else:
            text += " " + _("%(c)s of that is already promised to repeating purchases.") % {"c": money(c.coming)}
    return text


# ── A family member's monthly statement ──────────────────────────────────────

def month_start(d):
    return d.replace(day=1)


def next_month(d):
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_add(d, n):
    """The 1st of the month n months after d's month."""
    m = month_start(d)
    for _i in range(n):
        m = next_month(m)
    return m


def ahead_from(addon, today):
    """The first month a family member hasn't paid for ahead yet: next month, or the one after the last paid ahead."""
    last = addon.settles.filter(month__gt=month_start(today)).aggregate(m=Max("month"))["m"]
    return next_month(last or month_start(today))


def prev_month(d):
    return (d.replace(day=1) - timedelta(days=1)).replace(day=1)


@dataclass
class Statement:
    """What one family member spent on their add-on card in one calendar month, by category, and what they've
    paid you back for it."""
    addon: AddonCard
    month: date                    # the 1st
    today: date
    entries: list
    spent: Decimal = ZERO          # purchases (and their bank fees)
    refunds: Decimal = ZERO
    by_cat: list = None            # (category or None, amount), most first
    caps: list = None              # CapRow, for this month
    settles: list = None           # AddonSettle for this month
    first: date = None             # the earliest month with anything
    shares: list = None            # CardShare: their part of a family plan on your card (Netflix for the house)

    @property
    def net(self):
        return self.spent - self.refunds

    @property
    def share_total(self):
        """Their parts of family plans this month (in `spent` already)."""
        return sum((x.amount for x in self.shares or ()), ZERO)

    @property
    def paid(self):
        return sum((x.amount for x in self.settles), ZERO)

    @property
    def left(self):
        return max(self.net - self.paid, ZERO)

    @property
    def settled(self):
        return self.net > 0 and self.left == 0

    @property
    def is_current(self):
        return self.month == month_start(self.today)

    @property
    def prev(self):
        p = prev_month(self.month)
        return p if self.first and p >= self.first else None

    @property
    def next(self):
        n = next_month(self.month)
        return n if n <= month_start(self.today) else None

    def text(self):
        """The statement as plain text, to send on WhatsApp or by SMS."""
        a = self.addon
        lines = [_("%(name)s — %(card)s add-on card, %(month)s") % {
            "name": a.name, "card": a.card.name, "month": date_format(self.month, "F Y")}, ""]
        for e in self.entries:
            what = e.note or (e.category.name if e.category_id else e.title)
            sign = "−" if e.kind == EntryKind.REFUND else ""
            lines.append(f"{date_format(e.date, 'j M')} · {what} · {sign}{money(e.amount)}")
        for x in self.shares or ():
            what = x.entry.note or x.entry.title
            lines.append(f"{date_format(x.entry.date, 'j M')} · " + _("%(what)s — your part") % {"what": what} + f" · {money(x.amount)}")
        lines += ["", _("Total: %(t)s") % {"t": money(self.net)}]
        if self.paid:
            lines.append(_("Paid back: %(p)s") % {"p": money(self.paid)})
        if self.net > 0 and a.pays_back:
            lines.append(_("Left to settle: %(l)s") % {"l": money(self.left)} if self.left else _("All settled — thank you!"))
        return "\n".join(lines)


def statement(addon, month, today):
    month = month_start(month)
    end = next_month(month)
    entries = list(addon.entries.filter(kind__in=ADDON_KINDS, date__gte=month, date__lt=end)
                   .select_related("category", "holder", "card").order_by("date", "id"))
    st = Statement(addon, month, today, entries)
    for e in entries:
        if e.kind == EntryKind.REFUND:
            st.refunds += e.amount
        else:
            st.spent += e.amount
    st.shares = list(_shares(addon).filter(entry__date__gte=month, entry__date__lt=end)
                     .select_related("entry", "entry__card", "entry__category").order_by("entry__date", "id"))
    st.spent += sum((x.amount for x in st.shares), ZERO)
    sums = cat_sums(addon.entries.filter(date__gte=month, date__lt=end))
    for x in st.shares:
        sums[x.entry.category_id] = sums.get(x.entry.category_id, ZERO) + x.amount
    st.by_cat = with_categories(sums)
    st.caps = [CapRow(c, _cat_spent(addon, c.category_id, month.year, month.month)) for c in addon.caps.select_related("category")]
    st.settles = list(addon.settles.filter(month=month).select_related("wallet"))
    first = min((d for d in (addon.entries.order_by("date").values_list("date", flat=True).first(),
                             _shares(addon).order_by("entry__date").values_list("entry__date", flat=True).first()) if d), default=None)
    st.first = month_start(first) if first else month
    return st


def _shares(addon):
    """A family member's parts of family plans on your cards (CardShare), purchases only."""
    from .models import CardShare

    return CardShare.objects.filter(addon=addon, entry__kind=EntryKind.SPEND)


def owed_by(addon, today):
    """What a family member hasn't paid back yet, over every month so far (what they spent less what they paid)."""
    spent = sum((_signed(k, a) for k, a in addon.entries.filter(kind__in=ADDON_KINDS, date__lte=today).values_list("kind", "amount")), ZERO)
    spent += _shares(addon).filter(entry__date__lte=today).aggregate(t=Sum("amount"))["t"] or ZERO
    paid = addon.settles.aggregate(t=Sum("amount"))["t"] or ZERO
    return spent - paid


# ── A family member's year ───────────────────────────────────────────────────

@dataclass
class YearRow:
    """What one family member spent on their add-on card in one year: by category, month by month, and what they've
    paid back for it (AddonSettle for that year's months)."""
    addon: AddonCard
    year: int
    today: date
    spent: Decimal = ZERO          # purchases (and their bank fees)
    refunds: Decimal = ZERO
    count: int = 0                 # purchases
    by_cat: list = None            # (category or None, amount, % of the biggest), most first
    months: list = None            # 12 × {"start", "amount", "pct", "future"}
    paid: Decimal = ZERO

    @property
    def net(self):
        return self.spent - self.refunds

    @property
    def left(self):
        return max(self.net - self.paid, ZERO) if self.addon.pays_back else ZERO

    @property
    def settled(self):
        return self.addon.pays_back and self.net > 0 and self.left == 0

    @property
    def wa(self):
        return wa_link(self.text(), self.addon.phone)

    @property
    def share_id(self):
        return f"fy-share-{self.addon.pk}"

    @property
    def top_month(self):
        m = max(self.months, key=lambda r: r["amount"])
        return m if m["amount"] > 0 else None

    @property
    def per_month(self):
        """The average over the months so far (all twelve for a past year)."""
        n = self.today.month if self.year == self.today.year else 12
        return (self.net / n).quantize(Decimal("1")) if n and self.net > 0 else ZERO

    def text(self):
        """The year as plain text, to send on WhatsApp or by SMS."""
        a = self.addon
        lines = [_("%(name)s — %(card)s add-on card, %(year)s") % {"name": a.name, "card": a.card.name, "year": self.year}, ""]
        for cat, amount, _pct in self.by_cat:
            lines.append(f"{cat.name if cat else _('Not given')} · {money(amount)}")
        lines += ["", ngettext("Total: %(t)s (%(n)s purchase)", "Total: %(t)s (%(n)s purchases)", self.count) % {
            "t": money(self.net), "n": self.count}]
        if self.paid:
            lines.append(_("Paid back: %(p)s") % {"p": money(self.paid)})
        if self.net > 0 and a.pays_back:
            lines.append(_("Left to settle: %(l)s") % {"l": money(self.left)} if self.left else _("All settled — thank you!"))
        return "\n".join(lines)


@dataclass
class FamilyYear:
    year: int
    rows: list                     # YearRow, who spent most first
    years: list                    # the years there is anything in, newest first

    @property
    def net(self):
        return sum((r.net for r in self.rows), ZERO)

    @property
    def paid(self):
        return sum((r.paid for r in self.rows), ZERO)

    @property
    def left(self):
        return sum((r.left for r in self.rows), ZERO)

    @property
    def count(self):
        return sum(r.count for r in self.rows)


def family_years(user, today):
    """The years with anything on a family member's add-on card, newest first (this year always)."""
    from .models import CardShare

    ys = {d.year for d in CardEntry.objects.filter(card__user=user, holder__isnull=False).dates("date", "year")}
    ys |= {d.year for d in CardEntry.objects.filter(card__user=user, shares__isnull=False).dates("date", "year")}
    ys |= {d.year for d in AddonSettle.objects.filter(addon__card__user=user).dates("month", "year")}
    return sorted({y for y in ys if y < today.year} | {today.year}, reverse=True)      # paid ahead into next year: not a year yet


def paid_until(user, today):
    """{add-on card id: the last month that family member has paid for ahead}, for those who have."""
    return dict(AddonSettle.objects.filter(addon__card__user=user, month__gt=month_start(today)).order_by()
                .values("addon").annotate(m=Max("month")).values_list("addon", "m"))


def family_year(user, year, today):
    """Each family member's year on their add-on card. Only those with something that year."""
    start, end = date(year, 1, 1), date(year, 12, 31)
    rows = {}
    for a in AddonCard.objects.filter(card__user=user).select_related("card"):
        rows[a.pk] = YearRow(a, year, today, months=[{"start": date(year, m, 1), "amount": ZERO} for m in range(1, 13)])
    year_qs = CardEntry.objects.filter(card__user=user, holder__isnull=False, date__gte=start, date__lte=end)
    cats = {}
    for (holder, cid), amount in cat_sums(year_qs, by_holder=True).items():
        cats.setdefault(holder, {})[cid] = amount
    for e in year_qs.filter(kind__in=ADDON_KINDS):
        r = rows[e.holder_id]
        if e.kind == EntryKind.REFUND:
            r.refunds += e.amount
        else:
            r.spent += e.amount
            r.count += e.kind != EntryKind.CHARGE
        r.months[e.date.month - 1]["amount"] += _signed(e.kind, e.amount)
    from .models import CardShare

    for x in CardShare.objects.filter(addon__card__user=user, entry__kind=EntryKind.SPEND, entry__date__gte=start, entry__date__lte=end).select_related("entry"):
        r = rows[x.addon_id]                      # their part of a family plan
        r.spent += x.amount
        r.count += 1
        r.months[x.entry.date.month - 1]["amount"] += x.amount
        cats.setdefault(x.addon_id, {})
        cats[x.addon_id][x.entry.category_id] = cats[x.addon_id].get(x.entry.category_id, ZERO) + x.amount
    for x in AddonSettle.objects.filter(addon__card__user=user, month__year=year):
        rows[x.addon_id].paid += x.amount
    out = []
    for pk, r in rows.items():
        if not (r.spent or r.refunds or r.paid):
            continue
        items = [(c, amount) for c, amount in with_categories(cats.get(pk, {})) if amount > 0]
        top = items[0][1] if items else ZERO
        r.by_cat = [(c, amount, int(amount / top * 100) if top else 0) for c, amount in items]
        peak = max((m["amount"] for m in r.months), default=ZERO)
        for m in r.months:
            m["pct"] = int(m["amount"] / peak * 100) if peak > 0 and m["amount"] > 0 else 0
            m["future"] = m["start"] > today
        out.append(r)
    out.sort(key=lambda r: (-r.net, r.addon.name.lower()))
    ahead = paid_until(user, today) if year == today.year else {}
    for r in out:
        r.ahead = ahead.get(r.addon.pk)
    return FamilyYear(year, out, family_years(user, today))


# ── "What for?" from the note ────────────────────────────────────────────────

HINT_ROWS = 1500        # the newest past purchases looked at, of each kind
HINT_WORDS = 6          # a note's first words that count (the purchase form cuts the same)


def norm_note(text):
    """A note as words to match on: lower case, punctuation and symbols gone (as the purchase form does it, in JS)."""
    text = "".join(" " if unicodedata.category(ch)[0] in "PSZC" else ch for ch in (text or "").lower())
    return text.split()[:HINT_WORDS]


def category_hints(user):
    """{note words: category id} from the notes on your past purchases — on cards and in Expenses — so a new purchase
    noted "Shwapno" gets the category your Shwapno purchases had. Each note gives three keys: all its words, the first
    two, and the first (3+ letters). A key counts when at least two thirds of its past uses agree (on a tie: card records
    first, then the newest)."""
    from apps.expense.models import Expense, ExpenseCategory

    active = set(ExpenseCategory.objects.filter(user=user, is_active=True).values_list("pk", flat=True))
    if not active:
        return {}
    rows = list(CardEntry.objects.filter(card__user=user, category__in=active).exclude(note="")
                .order_by("-date", "-pk").values_list("note", "category_id")[:HINT_ROWS])
    rows += list(Expense.objects.filter(user=user, category__in=active).exclude(note="")
                 .order_by("-date", "-pk").values_list("note", "category_id")[:HINT_ROWS])
    counts = {}
    for note, cat in rows:
        words = norm_note(note)
        if not words:
            continue
        keys = {" ".join(words), " ".join(words[:2])}
        if len(words[0]) >= 3:
            keys.add(words[0])
        for k in keys:
            per = counts.setdefault(k, {})
            per[cat] = per.get(cat, 0) + 1
    out = {}
    for k, per in counts.items():
        cat, n = max(per.items(), key=lambda t: t[1])      # (max keeps the first of equals)
        if n * 3 >= sum(per.values()) * 2:
            out[k] = cat
    return out


# ── WhatsApp, and reminders to settle up ─────────────────────────────────────

def wa_number(phone):
    """A phone number as WhatsApp wants it: digits with the country code. A Bangladeshi 01XXXXXXXXX gets 88."""
    d = re.sub(r"\D", "", phone or "")
    if len(d) == 11 and d.startswith("01"):
        return "88" + d
    if len(d) == 10 and d.startswith("1"):
        return "880" + d
    return d


def wa_link(text, phone=""):
    """A WhatsApp link with the message typed in: to that number, or to pick a chat."""
    return f"https://wa.me/{wa_number(phone)}?text={quote(text)}"


def unsettled(addon, today):
    """[(month, left)] for each month gone by that a family member hasn't fully paid back, newest first. Nothing for
    one who doesn't pay back (AddonCard.pays_back)."""
    if not addon.pays_back:
        return []
    this = month_start(today)
    spent = {}
    for r in (addon.entries.filter(kind__in=ADDON_KINDS, date__lt=this).annotate(m=TruncMonth("date"))
              .values("m", "kind").annotate(t=Sum("amount"))):
        m = r["m"].date() if hasattr(r["m"], "date") else r["m"]
        spent[m] = spent.get(m, ZERO) + _signed(r["kind"], r["t"])
    for r in _shares(addon).filter(entry__date__lt=this).annotate(m=TruncMonth("entry__date")).values("m").annotate(t=Sum("amount")):
        m = r["m"].date() if hasattr(r["m"], "date") else r["m"]
        spent[m] = spent.get(m, ZERO) + r["t"]
    paid = {r["month"]: r["t"] for r in addon.settles.filter(month__lt=this).values("month").annotate(t=Sum("amount"))}
    return sorted(((m, net - paid.get(m, ZERO)) for m, net in spent.items() if net - paid.get(m, ZERO) > 0), reverse=True)


def reminder_text(addon, rows):
    """A polite reminder of what's left to settle — one month or several."""
    total = sum((left for _m, left in rows), ZERO)
    head = {"name": addon.name, "card": addon.card.name, "a": money(total)}
    if len(rows) == 1:
        lines = [_("Hi %(name)s! A gentle reminder about the %(card)s add-on card: %(a)s is left to settle for %(m)s.") % {
            **head, "m": date_format(rows[0][0], "F Y")}]
    else:
        lines = [_("Hi %(name)s! A gentle reminder about the %(card)s add-on card: %(a)s is left to settle —") % head]
        lines += [f"• {date_format(m, 'F Y')}: {money(left)}" for m, left in rows]
    return "\n".join(lines + ["", _("Thank you!")])


@dataclass
class Owing:
    """A family member who still owes for months gone by, with the reminder ready."""
    addon: AddonCard
    rows: list                     # [(month, left)], newest first
    said: object = None            # contact.Promise: the day they said they'd pay (core/promises.py)

    @property
    def total(self):
        return sum((left for _m, left in self.rows), ZERO)

    @property
    def ask(self):
        """What to ask for: what's left of their promise, else all of it."""
        return min(self.said.left, self.total) if self.said and self.said.left else self.total

    @property
    def waiting(self):
        """They gave a day, and it's still to come."""
        return bool(self.said and self.said.days > 0)

    @property
    def oldest(self):
        return self.rows[-1][0]

    @property
    def text(self):
        if self.said:
            from apps.core.nudges import owes_you

            return owes_you(self.addon, self.ask, promise=self.said).text
        return reminder_text(self.addon, self.rows)

    @property
    def wa(self):
        return wa_link(self.text, self.addon.phone)


def owing(user, today):
    """Family members (on cards in use, their add-on card in use) who still owe for months gone by, most first."""
    from apps.core.promises import open_for

    out, said = [], open_for(user, "family", today)
    for a in AddonCard.objects.filter(card__user=user, card__is_active=True, is_active=True, pays_back=True).select_related("card"):
        rows = unsettled(a, today)
        if rows:
            out.append(Owing(a, rows, said.get(a.pk)))
    return sorted(out, key=lambda o: -o.total)


# ── Your caps by category, and the trend ─────────────────────────────────────

def _card_cat_spent(user, category_id, y, m, exclude=None):
    rows = CardEntry.objects.filter(card__user=user, date__year=y, date__month=m)
    if exclude:
        rows = rows.exclude(pk=exclude)
    return cat_sums(rows).get(category_id, ZERO)


def card_cap_rows(user, today, exclude=None):
    """Your caps (CardCap) against what was bought on your cards in each category this month."""
    from .repeats import coming_by_cat

    caps = list(CardCap.objects.filter(user=user).select_related("category"))
    soon = coming_by_cat(user, today) if caps else {}
    return [CapRow(c, _card_cat_spent(user, c.category_id, today.year, today.month, exclude), soon.get(c.category_id, ZERO))
            for c in caps]


TREND_MIN = Decimal(1000)        # a change worth saying in the headline: at least this much now or before…
EARLY = 4                        # before this day of a month it isn't set against the month before
TREND_PCT = 20                   # …and at least this many % up or down


@dataclass
class TrendRow:
    category: object               # ExpenseCategory, or None: “What for?” not given
    now: Decimal = ZERO            # this month, to today
    before: Decimal = ZERO         # last month, the same days
    cap: CapRow = None
    early: bool = False            # the month has only begun: a day or two against a day or two says nothing

    @property
    def change(self):
        """% up (+) or down (−) from the same days last month; None when there was nothing then."""
        return int(round((self.now - self.before) * 100 / self.before)) if self.before > 0 and not self.early else None

    @property
    def size(self):
        return abs(self.change or 0)


@dataclass
class Trends:
    rows: list                     # TrendRow, most this month first (not given last)
    start: date                    # this month's 1st
    upto: date                     # today
    prev_start: date
    prev_upto: date                # last month, the same day (or its last)
    top: Decimal = ZERO            # the biggest amount in rows, for the bars
    whole: bool = False            # a month gone by, against the whole month before it

    @property
    def early(self):
        return not self.whole and self.upto.day < EARLY

    @property
    def now(self):
        return sum((r.now for r in self.rows), ZERO)

    @property
    def before(self):
        return sum((r.before for r in self.rows), ZERO)

    @property
    def change(self):
        return int(round((self.now - self.before) * 100 / self.before)) if self.before > 0 and not self.early else None

    @property
    def given(self):
        return [r for r in self.rows if r.category is not None]

    @property
    def headline(self):
        """The biggest change worth saying: (row, change %), or None."""
        movers = [r for r in self.given if r.change is not None and abs(r.change) >= TREND_PCT and max(r.now, r.before) >= TREND_MIN]
        return max(movers, key=lambda r: abs(r.now - r.before), default=None)

    @property
    def headline_text(self):
        """“Groceries on your cards is up 30% from the same days last month: ৳9,000 → ৳11,700.”"""
        r = self.headline
        if r is None:
            return ""
        d = {"cat": r.category.name, "pct": r.size, "before": money(r.before), "now": money(r.now)}
        return (_("%(cat)s on your cards is up %(pct)s%% from the same days last month: %(before)s → %(now)s.") if r.change > 0 else
                _("%(cat)s on your cards is down %(pct)s%% from the same days last month: %(before)s → %(now)s.")) % d


def cat_trends(user, today, month=None):
    """Everything bought on your cards (family add-on cards too) this month to today, by category, against the
    same days last month — with your cap on each, if you set one. month: one gone by instead, all of it against all of the one before."""
    whole = month is not None and month_start(month) < month_start(today)
    if whole:
        today = next_month(month) - timedelta(days=1)
    start = month_start(today)
    prev_start = prev_month(today)
    prev_upto = start - timedelta(days=1) if whole else min(prev_start + (today - start), start - timedelta(days=1))
    rows = {}
    for since, until, attr in ((start, today, "now"), (prev_start, prev_upto, "before")):
        for cid, amount in cat_sums(CardEntry.objects.filter(card__user=user, date__gte=since, date__lte=until)).items():
            row = rows.setdefault(cid, TrendRow(None))
            setattr(row, attr, getattr(row, attr) + amount)
    caps = {c.cap.category_id: c for c in card_cap_rows(user, today)}
    for cid in caps:
        rows.setdefault(cid, TrendRow(None))
    from apps.expense.models import ExpenseCategory

    names = {c.pk: c for c in ExpenseCategory.objects.filter(pk__in=[k for k in rows if k])}
    out = []
    for cid, r in rows.items():
        r.category, r.cap, r.early = names.get(cid), caps.get(cid), not whole and today.day < EARLY
        if r.now > 0 or r.before > 0 or r.cap:
            out.append(r)
    out.sort(key=lambda r: (r.category is None, -r.now, -r.before))
    t = Trends(out, start, today, prev_start, prev_upto, whole=whole)
    t.top = max([r.now for r in out] + [r.before for r in out] + [r.cap.limit for r in out if r.cap], default=ZERO)
    return t
