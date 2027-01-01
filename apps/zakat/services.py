"""The Zakat sheet: lines worked out from the app's records, plus what you type."""
from dataclasses import dataclass, field
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils.translation import gettext as _

from .models import GOLD_NISAB_G, RATE, SILVER_NISAB_G

ZERO = Decimal(0)


def dec(v):
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


@dataclass
class Line:
    key: str
    label: str
    amount: Decimal
    hint: str = ""
    side: str = "own"          # own | owe
    auto: bool = True
    full: Decimal | None = None  # a farm line before your share is applied


@dataclass
class Sheet:
    settings: object
    lines: list = field(default_factory=list)

    def _sum(self, side):
        return sum((l.amount for l in self.lines if l.side == side and l.key not in self.settings.skip), ZERO)

    @property
    def own(self):
        return self._sum("own")

    @property
    def owe(self):
        return self._sum("owe")

    @property
    def net(self):
        return self.own - self.owe

    @property
    def nisab(self):
        s = self.settings
        return (SILVER_NISAB_G * dec(s.silver_price) if s.basis == "silver" else GOLD_NISAB_G * dec(s.gold_price)).quantize(Decimal("1"))

    @property
    def due(self):
        return (self.net * RATE).quantize(Decimal("1")) if (self.nisab and self.net >= self.nisab) else ZERO


YEAR = 354               # days in a lunar year


def reminder(user, today, days):
    """What to say in the bell about this person's zakat day (ZakatSettings.zakat_on): on the admin's `days` before it
    ("30, 7, 1"), on the day, and after it until it's marked as paid. None when there's nothing to say."""
    from django.utils.formats import date_format
    from django.utils.translation import ngettext

    from apps.accounts.models import day_list

    from .models import ZakatSettings

    on = ZakatSettings.objects.filter(user=user).values_list("zakat_on", flat=True).first()
    if on is None:
        return None
    left = (on - today).days
    steps = [n for n in day_list(days) if left <= n]
    if left > 0 and not steps:
        return None
    if left <= -YEAR // 2:                       # half a year late: they don't use this any more
        return None
    day = date_format(on, "j M Y")
    if left > 0:
        title = ngettext("Your zakat day is in %(n)s day", "Your zakat day is in %(n)s days", left) % {"n": left}
        text = _("%(d)s. Put in today's gold or silver price, look over what's counted, and have the money ready.") % {"d": day}
        key = f"{on.isoformat()}:{min(steps)}"
    elif left == 0:
        title, key = _("Today is your zakat day"), f"{on.isoformat()}:0"
        text = _("Work it out with today's prices, and tick “I've paid it” when it's given.")
    else:
        title, key = _("Your zakat day has passed"), f"{on.isoformat()}:late"
        text = _("It was %(d)s. Given it already? Tick “I've paid it” and the next one is set for you.") % {"d": day}
    return {"title": title, "text": text, "key": key, "days": left, "late": left < 0}


def next_day(on, today):
    """The zakat day after this one: a lunar year (354 days) on, and still to come."""
    from datetime import timedelta

    on += timedelta(days=YEAR)
    while on <= today:
        on += timedelta(days=YEAR)
    return on


# ── What you've given ─────────────────────────────────────────────────────────

NAMES = ("zakat", "zakah", "jakat", "যাকাত", "জাকাত")


@dataclass
class Given:
    """The zakat of one zakat day (or, with no day set, of one calendar year): each part given, and what's left of it."""
    day: object                      # the zakat day, or None
    year: int
    payments: list = field(default_factory=list)

    @property
    def paid(self):
        return sum((p.expense.amount for p in self.payments), ZERO)

    @property
    def due(self):
        """What was worked out when the first part was given (giving some makes the sheet's own figure smaller)."""
        return next((p.due for p in sorted(self.payments, key=lambda p: p.pk) if p.due), ZERO)

    @property
    def left(self):
        return max(self.due - self.paid, ZERO)


def given(user):
    """Every zakat given, the latest first: [Given]."""
    from .models import ZakatPayment

    out = {}
    for p in ZakatPayment.objects.filter(user=user).select_related("expense", "expense__wallet"):
        year = p.zakat_day.year if p.zakat_day else p.expense.date.year
        out.setdefault((p.zakat_day, None if p.zakat_day else year), Given(p.zakat_day, year)).payments.append(p)
    return sorted(out.values(), key=lambda g: (g.day or max(p.expense.date for p in g.payments)), reverse=True)


def days_to_choose(on, rows):
    """The zakat days a payment can be for, the likeliest first: the coming one, or the one before while some of that is
    left or the coming one is still far."""
    from datetime import timedelta

    from django.utils import timezone

    if on is None:
        return []
    before = max([g.day for g in rows if g.day and g.day < on], default=on - timedelta(days=YEAR))
    unfinished = any(g.day == before and g.left for g in rows)
    early = (on - timezone.localdate()).days > YEAR - 60
    return [before, on] if unfinished or early else [on, before]


def category(user):
    """The expense category zakat goes under: the one they have already (in English or Bangla), or a new one."""
    from apps.expense.models import CategoryColor, ExpenseCategory

    mine = list(ExpenseCategory.objects.filter(user=user))
    found = next((c for c in mine if c.name.strip().lower() in NAMES), None)
    return found or ExpenseCategory.objects.create(user=user, name=_("Zakat"), icon="🤲", color=CategoryColor.GREEN)


def give(user, amount, date, wallet=None, note="", day=None, due=ZERO):
    """Write down zakat given: the expense, and its line under the zakat day."""
    from django.db import transaction

    from apps.expense.models import Expense

    from .models import ZakatPayment

    with transaction.atomic():
        e = Expense.objects.create(user=user, category=category(user), amount=amount, wallet=wallet, date=date, note=note)
        return ZakatPayment.objects.create(user=user, expense=e, zakat_day=day, due=due)


def not_listed(user):
    """Expenses that say they're zakat (their category, or the note) but aren't in the list yet: written down before the list was
    here, or straight on the expenses page. The latest first."""
    from django.db.models import Q

    from apps.expense.models import Expense

    named = Q()
    for n in NAMES:
        named |= Q(category__name__icontains=n) | Q(note__icontains=n)
    return Expense.objects.filter(named, user=user, zakat__isnull=True).select_related("category", "wallet").order_by("-date", "-pk")


def add_listed(user, pks):
    """Those of them ticked, put in the list under the year they were given; the expenses themselves don't change."""
    from .models import ZakatPayment

    rows = list(not_listed(user).filter(pk__in=pks))
    ZakatPayment.objects.bulk_create([ZakatPayment(user=user, expense=e) for e in rows], ignore_conflicts=True)
    return rows


def _positive_balances(qs, out_type, back_type):
    rows = qs.annotate(
        out=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=out_type)), Value(0, output_field=DecimalField())),
        back=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=back_type)), Value(0, output_field=DecimalField())),
    )
    return sum((max(r.out - r.back, ZERO) for r in rows), ZERO)


def sheet(request, settings):
    from apps.creditors.models import Creditor, Transaction as CT
    from apps.debtors.models import Debtor, Transaction as DT
    from apps.shops.models import Shop, Transaction as ST
    from apps.wallets.services import holding

    user = request.user
    s = Sheet(settings)
    wallets = holding(user)
    if wallets:
        s.lines.append(Line("wallets", _("Cash, bank & bKash (your wallets)"), sum((max(w.balance, ZERO) for w in wallets), ZERO),
                            ", ".join(w.name for w in wallets)))
    else:
        from apps.goals.services import totals

        saved = totals(user)["saved"]
        if saved:
            s.lines.append(Line("goals", _("Saved in your goals"), saved, _("Add your wallets to count cash and bank instead.")))
    s.lines.append(Line("debtors", _("Money others owe you"), _positive_balances(Debtor.objects.filter(user=user, is_active=True), DT.LEND, DT.RECEIVE),
                        _("Debts you expect to get back.")))
    st = settings
    gold = (dec(st.gold_grams) * dec(st.gold_price)).quantize(Decimal("1"))
    silver = (dec(st.silver_grams) * dec(st.silver_price)).quantize(Decimal("1"))
    s.lines.append(Line("gold", _("Gold you own"), gold, _("%(g)s g × price per gram") % {"g": format(dec(st.gold_grams).normalize(), "f")}, auto=False))
    s.lines.append(Line("silver", _("Silver you own"), silver, _("%(g)s g × price per gram") % {"g": format(dec(st.silver_grams).normalize(), "f")}, auto=False))
    s.lines.append(Line("other_assets", _("Other savings & investments"), dec(st.other_assets), _("Typed in below."), auto=False))

    s.lines.append(Line("creditors", _("What you owe creditors"), _positive_balances(Creditor.objects.filter(user=user, is_active=True), CT.BORROW, CT.REPAY),
                        side="owe"))
    s.lines.append(Line("shops", _("Shop dues"), _positive_balances(Shop.objects.filter(user=user, is_active=True), ST.PURCHASE, ST.PAYMENT), side="owe"))
    from apps.cards.services import total_owed
    from django.utils import timezone

    cards = total_owed(user, timezone.localdate())
    if cards:
        s.lines.append(Line("cards", _("Credit cards"), cards, _("What's on your card bills now, and EMIs still to come."), side="owe"))
    from apps.cards.services import merchants_owed

    merchants = merchants_owed(user, timezone.localdate())
    if merchants:
        s.lines.append(Line("merchants", _("Merchants owe you (card cash)"), merchants,
                            _("Paid by card to a merchant, not given back yet."), side="own"))
    household = sum((m.balance_due for m in user.household_members.filter(is_active=True).with_balances() if m.balance_due > 0), ZERO)
    if household:
        s.lines.append(Line("household", _("Owed to family for bazar"), household, side="owe"))
    from apps.goals.samity import balances

    held, owed = balances(user)
    if held:
        s.lines.append(Line("samity", _("Your money in samities"), held, _("What you paid in and haven't got back yet.")))
    if owed:
        s.lines.append(Line("samity_owed", _("Samity payments left"), owed, _("You've had your turn: this is still to be paid in."), side="owe"))
    s.lines.append(Line("other_debts", _("Other debts due now"), dec(st.other_debts), _("Typed in below."), side="owe", auto=False))
    _farm(request, s)
    return s


def _farm(request, s):
    """The farm's cash and dues, at your share — only for someone who may see its money."""
    from apps.business.core.access import BUSINESS, active_membership, can, has_dashboard

    if not has_dashboard(request.user, BUSINESS):
        return
    m = active_membership(request)
    if m is None or not can(m, "view_finance"):
        return
    from apps.business.credit.services import totals as baki
    from apps.business.finance.services import balances

    share = Decimal(s.settings.farm_share) / 100
    name = m.business.name
    cash = sum((max(v, ZERO) for v in balances(m.business).values()), ZERO)
    dues = baki(m.business)
    note = _("%(farm)s, at your %(pct)s%% share") % {"farm": name, "pct": s.settings.farm_share}
    for key, label, full, side in (("farm_cash", _("Farm cash & bank"), cash, "own"),
                                   ("farm_receivable", _("Farm baki to collect"), dues["receivable"], "own"),
                                   ("farm_payable", _("Farm baki to pay"), dues["payable"], "owe")):
        s.lines.append(Line(key, label, (full * share).quantize(Decimal("1")), note, side=side, full=full))
