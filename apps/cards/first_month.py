"""The first month with a new card (cards/first_month.html): what to do, in order, each with its day.

Some steps the app sees by itself (the bank and its rates filled in, the papers kept, the first bill checked and paid, the yearly fee's target);
the rest are ticked and kept on the card (Card.start_done). Shown on the card for SHOW days from the day you got it, unless it's all done or put
away ("x"). If the card still isn't activated, or has no PIN or SMS alerts, the bell says so from day TELL_FROM, once a week (alerts.care_steps).
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

from django.urls import reverse
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core.templatetags.ui import money

from . import services as sv
from .models import PaperKind

SHOW = 60
TELL_FROM, TELL_UNTIL = 3, 30
AWAY = "x"
FIRST = ("activate", "pin", "sms")                       # what the bell reminds of
TICKS = (*FIRST, "app", "abroad", "gift")


@dataclass
class Step:
    key: str
    title: str
    text: str = ""
    by: date = None
    done: bool = False
    tick: bool = False           # ticked by hand
    url: str = ""
    action: str = ""
    wait: bool = False           # nothing to do before its day comes
    late: bool = False


@dataclass
class Start:
    card: object
    today: date
    steps: list = field(default_factory=list)

    @property
    def left(self):
        return [s for s in self.steps if not s.done]

    @property
    def n(self):
        return len(self.steps) - len(self.left)

    @property
    def next(self):
        """The one to do now: the first that isn't waiting for its day."""
        return next((s for s in self.left if not s.wait), None) or next(iter(self.left), None)

    @property
    def old(self):
        """Got long ago: the days of the steps are past, and not shown."""
        return self.day is not None and self.day > SHOW + 1

    @property
    def day(self):
        return (self.today - self.card.opened_on).days + 1 if self.card.opened_on else None


def is_new(card, today):
    """Shown on the card's page: new, and not put away."""
    o = card.opened_on
    return bool(card.is_active and o and 0 <= (today - o).days <= SHOW and AWAY not in card.start_done)


def _filled(c):
    """What the app needs to warn in time: (the names still empty)."""
    out = []
    if not c.bank_id:
        out.append(_("the bank"))
    elif not c.bank.hotline:
        out.append(_("the bank's phone number"))
    if c.limit is None:
        out.append(_("the limit"))
    if c.interest_rate is None:
        out.append(_("the interest rate"))
    if c.annual_fee is None:
        out.append(_("the yearly fee (0 if it's free)"))
    return out


def look(card, today, st=None):
    """The steps of a card with a day it was got on (Card.opened_on)."""
    c, got, done = card, card.opened_on, set(card.start_done)
    out = Start(c, today)
    edit, papers = reverse("card_edit", args=[c.pk]), reverse("card_paper_add") + f"?card={c.pk}&kind="

    def add(key, title, text="", days=None, **kw):
        by = got + timedelta(days=days) if days is not None else kw.pop("by", None)
        s = Step(key, title, text, by, kw.pop("done", key in done), key in TICKS, **kw)
        s.late = bool(not s.done and s.by and s.by < today)
        out.steps.append(s)

    add("activate", _("Activate it"), _("By phone, SMS or the bank's app. Until you do, the bank may not charge any fee on it."), 3)
    add("pin", _("Set your own PIN"), _("At the bank's ATM or in its app. Not your birth year, and never written on the card."), 3)
    add("sms", _("Turn on SMS for every payment"), _("Then you see at once if someone else uses it. Check the phone number the bank has."), 3)
    add("app", _("Put the bank's app on your phone"), _("To see the bill, and to block the card in seconds if it's ever lost."), 7)
    add("abroad", _("Turn off what you don't use"), _("Payments abroad and online can be off until the day you need them. It's in the app, or ask on the phone."), 7)
    empty = _filled(c)
    add("details", _("Fill in the card here"), _("Still empty: %(what)s.") % {"what": ", ".join(empty)} if empty else _("So the app can warn you in time."), 7, done=not empty, url=edit,
        action=_("Fill in"))
    kinds = set(c.papers.values_list("kind", flat=True))
    need = next((k for k in (PaperKind.AGREE, PaperKind.FEES) if k not in kinds), None)
    add("papers", _("Keep a photo of its papers"), _("The agreement and the list of fees. They settle it if a wrong fee ever comes."), 7, done=need is None, url=papers + (need or ""),
        action=_("Add a photo"))
    add("gift", _("Ask about the welcome gift"), _("How much to spend, and by which day? Then save it as an offer, and the app reminds you."), 14,
        url=reverse("card_offer_add") + f"?card={c.pk}", action=_("Save it"))
    _bill_steps(add, c, today, st or sv.card_state(c, today))
    w = sv.waiver(c, today)
    if w is not None:
        left = []
        if w.count_left:
            left.append(ngettext("%(n)s more purchase", "%(n)s more purchases", w.count_left) % {"n": w.count_left})
        if w.spend_left:
            left.append(_("%(a)s more spent") % {"a": money(w.spend_left)})
        joined = (_(" or ") if w.either else _(" and ")).join(left)
        add("waive", _("Use it enough to skip the yearly fee"), _("The %(fee)s fee is skipped with %(what)s.") % {"fee": money(c.annual_due), "what": joined} if left else _("You've done enough: no yearly fee."),
            by=w.end, done=w.done, wait=True, url=reverse("card_detail", args=[c.pk]), action=_("See"))
    return out


def _bill_steps(add, c, today, st):
    """Its first bill: checked, then paid in full."""
    first = sv.bill_for(c, c.opened_on)
    due = sv.due_for(c, first)
    b = next((x for x in st.bills if x.date == first), None)
    made = first <= today
    checked = first in sv.last_checks(c)
    url = reverse("card_bill_check", args=[c.pk, f"{first:%Y-%m-%d}"]) if b is not None else ""
    add("check", _("Check the first bill"), _("It comes on %(d)s. Look for a fee nobody told you about.") % {"d": date_format(first, "j M")} if not made else
        _("It came on %(d)s. Look for a fee nobody told you about.") % {"d": date_format(first, "j M")}, by=first + timedelta(days=3), done=checked or (made and b is None),
        wait=not made, url=url, action=_("Check it"))
    left = b.left if b is not None and b.to_pay else 0
    add("pay", _("Pay the first bill in full"), _("All of it, not only the minimum. Then shopping costs you no interest."), by=due, done=made and not left,
        wait=not made, url=reverse("card_entry_add", args=[c.pk, "pay"]) + f"?amount={left}" if left else "", action=_("Pay it"))


def waiting(user, today):
    """New cards still without one of FIRST: [(card, [the steps' names])]."""
    from .models import Card

    names = {"activate": _("activate it"), "pin": _("set a PIN"), "sms": _("turn on SMS alerts")}
    out = []
    for c in Card.objects.filter(user=user, is_active=True, lost_on=None, opened_on__lte=today - timedelta(days=TELL_FROM), opened_on__gte=today - timedelta(days=TELL_UNTIL)):
        if AWAY not in c.start_done and (left := [names[k] for k in FIRST if k not in c.start_done]):
            out.append((c, left))
    return out
