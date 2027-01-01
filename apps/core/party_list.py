"""The Creditors, Debtors and Shops lists: one engine for all three (the same page, different words).

Filters: a search (name, phone, note), categories (include or leave out), paid or still open, when it's due
(late / within 7 days / this month / no date), how much is still open (from–to), and nothing moved for months.
Quick tabs (In use, You owe / They owe you, Late, Due soon, Paid up, Inactive, All), each with how many it has; an empty one
isn't shown. Inactive people are set aside — not in the list and not in the totals — and the line under the totals says how
many and how much, with a link to count them too. Every total follows what's shown.

Each one with money still open has two buttons, in the cards and in the table: "got it back" / "paid" (opens the form on their
page), and a ready WhatsApp message (nudges.py) — a reminder to someone who owes you, "I haven't forgotten" to someone you owe.

Shown as cards or as a table, sorted by what's still open, name, amount, due date, latest activity or how much has come
back: both are remembered for each list. Downloads (apps/core/exports.py): Excel and PDF of everything the
filters show — not only this page — with the totals, the Bangla names, the notes in their colours, and (if asked
for) a signature block at the end.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.core.paginator import Paginator
from django.db.models import DecimalField, F, Max, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, pgettext

from . import nudges, promises, serials
from . import people_categories as pc
from .ledger_views import _build_pagination_window, party_search
from .overpaid import over
from .status import STATUS_ACTIVE, STATUS_ALL, apply_status_filter

ZERO = Decimal(0)
DUE_SOON = 7
PER_PAGE = {"cards": 12, "table": 25}
DUE_CHOICES = [("", gettext_lazy("Any time")), ("late", gettext_lazy("Late")), ("soon", gettext_lazy("Due within 7 days")),
               ("month", gettext_lazy("Due this month")), ("none", gettext_lazy("No due date"))]
QUIET_CHOICES = [("", gettext_lazy("Any")), ("90", gettext_lazy("Nothing moved for 3+ months")),
                 ("180", gettext_lazy("Nothing moved for 6+ months")), ("365", gettext_lazy("Nothing moved for a year+"))]
SORT_OPTIONS = [
    ("open", gettext_lazy("Still open first")),
    ("name", gettext_lazy("Name (A–Z)")),
    ("-name", gettext_lazy("Name (Z–A)")),
    ("-remaining", gettext_lazy("Remaining (High to Low)")),
    ("remaining", gettext_lazy("Remaining (Low to High)")),
    ("due", gettext_lazy("Due date (soonest first)")),
    ("-last", gettext_lazy("Latest activity first")),
    ("progress", gettext_lazy("Least paid back first")),
]
BY_SERIAL = serials.BY_NUMBER                                  # offered (and first) once someone has a serial number: serials.py


@dataclass(frozen=True)
class Side:
    key: str                  # "creditors" | "debtors"
    model: type
    category_model: type
    out_type: str             # BORROW / LEND
    back_type: str            # REPAY / RECEIVE
    words: dict               # see creditors() / debtors()
    urls: dict
    owe: bool = True          # you owe them (creditors, shops); False: they owe you

    @property
    def kind(self):
        """One of them, as core/promises.py calls it: "creditor", "debtor", "shop"."""
        return self.key[:-1]


def creditors():
    from apps.creditors.models import Creditor, CreditorCategory, Transaction

    return Side("creditors", Creditor, CreditorCategory, Transaction.BORROW, Transaction.REPAY, {
        "title": _("Creditors"), "one": _("Creditor"),
        "subtitle": _("People and institutions you have borrowed from, and how much of it you've paid back."),
        "out": _("Borrowed"), "back": _("Repaid"), "left": _("Still owed"),
        "total_out": _("Total Borrowed"), "total_back": _("Total Paid"), "total_left": _("Remaining Debt"),
        "settled": _("Paid Completely"), "open": _("Unpaid"), "progress": _("Repayment Progress"),
        "set_aside": _("still owed"), "done": _("Paid back"), "done_short": pgettext("button", "Paid"), "progress_col": _("Paid back"),
    }, {"list": "creditor_list", "detail": "creditor_detail", "edit": "creditor_edit", "toggle": "creditor_toggle_active",
        "create": "creditor_create", "record": "REPAY"})


def debtors():
    from apps.debtors.models import Debtor, DebtorCategory, Transaction

    return Side("debtors", Debtor, DebtorCategory, Transaction.LEND, Transaction.RECEIVE, {
        "title": _("Debtors"), "one": _("Debtor"),
        "subtitle": _("People who owe you money, and how much of it you have collected so far."),
        "out": _("Lent"), "back": _("Received"), "left": _("Still to collect"),
        "total_out": _("Total Lent"), "total_back": _("Total Received"), "total_left": _("Remaining to Collect"),
        "settled": _("Fully Collected"), "open": _("Unpaid"), "progress": _("Collection Progress"),
        "set_aside": _("still to collect"), "done": _("Got money back"), "done_short": pgettext("button", "Got it"), "progress_col": _("Collected"),
    }, {"list": "debtor_list", "detail": "debtor_detail", "edit": "debtor_edit", "toggle": "debtor_toggle_active",
        "create": "debtor_create", "record": "RECEIVE"}, owe=False)


def shops():
    from apps.shops.models import Shop, ShopCategory, Transaction

    return Side("shops", Shop, ShopCategory, Transaction.PURCHASE, Transaction.PAYMENT, {
        "title": _("Shop Dues (বাকি)"), "one": _("Shop"),
        "subtitle": _("Local shops you buy from on credit (বাকি), and how much you still owe each one."),
        "out": _("Bought on credit"), "back": _("Paid"), "left": _("Current Due"),
        "total_out": _("Total Due (বাকি)"), "total_back": _("Total Paid"), "total_left": _("Current Due"),
        "settled": _("Paid Completely"), "open": _("Unpaid"), "progress": _("Paid Off"),
        "set_aside": _("still owed"), "done": _("Paid the shop"), "done_short": pgettext("button", "Paid"), "progress_col": _("Paid Off"),
    }, {"list": "shop_list", "detail": "shop_detail", "edit": "shop_edit", "toggle": "shop_toggle_active",
        "create": "shop_create", "record": "PAYMENT"})


def _amount(raw):
    raw = (raw or "").replace(",", "").replace("৳", "").strip()
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        return None
    return value if value >= 0 else None


@dataclass
class Totals:
    out: Decimal = ZERO
    back: Decimal = ZERO
    left: Decimal = ZERO
    count: int = 0
    open_count: int = 0
    over: object = None                                       # what was paid too much, all together (overpaid.py)
    late_count: int = 0
    late_amount: Decimal = ZERO
    soon_count: int = 0
    soon_amount: Decimal = ZERO

    @property
    def pct(self):
        return min(100, int(self.back / self.out * 100)) if self.out > 0 else 0


@dataclass
class PartyList:
    request: object
    side: Side
    today: object = field(default_factory=timezone.localdate)

    def __post_init__(self):
        r, user = self.request, self.request.user
        g = r.GET
        self.filter_type = g.get("filter_type", "include").strip().lower()
        if self.filter_type not in ("include", "exclude"):
            self.filter_type = "include"
        pc.ensure_starters(self.side.category_model, user, self.side.model.objects.filter(user=user))
        self.categories = pc.selected(r, self.side.category_model, user)
        self.payment = g.get("payment_status", "ALL").strip().upper()
        if self.payment not in ("ALL", "PAID", "UNPAID"):
            self.payment = "ALL"
        self.q = g.get("q", "").strip()
        self.due = g.get("due", "")
        if self.due not in dict(DUE_CHOICES):
            self.due = ""
        self.quiet = g.get("quiet", "")
        if self.quiet not in dict(QUIET_CHOICES):
            self.quiet = ""
        self.min, self.max = _amount(g.get("min")), _amount(g.get("max"))
        if self.min is not None and self.max is not None and self.min > self.max:
            self.min, self.max = self.max, self.min
        self.numbered = serials.any_numbered(self.side.model, user)
        self.sorts = [BY_SERIAL, *SORT_OPTIONS] if self.numbered else SORT_OPTIONS
        sorts, key, first = dict(self.sorts), f"list_sort:{self.side.key}", self.sorts[0][0]
        self.sort = g.get("sort") if g.get("sort") in sorts else r.session.get(key)
        self.sort = self.sort if self.sort in sorts else first
        if r.session.get(key, first) != self.sort:
            r.session[key] = self.sort
        key = f"list_view:{self.side.key}"
        view = g.get("view", "")
        if view in PER_PAGE:
            r.session[key] = view
        self.view = view if view in PER_PAGE else r.session.get(key, "cards")
        if self.view not in PER_PAGE:
            self.view = "cards"

        base = self.side.model.objects.filter(user=user).select_related("category", "plan")
        if self.categories:
            base = base.exclude(category_id__in=self.categories) if self.filter_type == "exclude" else base.filter(category_id__in=self.categories)
        base = party_search(base, self.q)
        self.status, shown, self.status_counts = apply_status_filter(r, base)
        self.rows = self._rows(shown)
        self.totals = self._totals(self.rows)
        self.base = base
        # inactive ones left out (Active tab), or counted (All tab): said under the totals
        self.set_aside = self.counted_inactive = None
        if self.status in (STATUS_ACTIVE, STATUS_ALL) and self.status_counts["inactive"]:
            idle = [p for p in (self.rows if self.status == STATUS_ALL else self._rows(base.filter(is_active=False))) if not p.is_active]
            if idle:
                info = {"count": len(idle), "amount": sum((p.remaining_amt for p in idle), ZERO)}
                if self.status == STATUS_ACTIVE:
                    self.set_aside = info
                else:
                    self.counted_inactive = info

    @classmethod
    def everyone(cls, request, side):
        """All of them, whatever the page is filtered by, in the order it's sorted (serials.order_view)."""
        from copy import copy

        from django.http import QueryDict

        r = copy(request)
        r.GET = QueryDict("status=all")
        return cls(r, side).rows

    # ── the quick tabs ──
    def tabs(self):
        """[{key, name, n, on, query}]: one tap each. How many: with the search and the other filters as they are."""
        everyone = self._rows(self.base, tab=False)
        used = [p for p in everyone if p.is_active]
        owes = pgettext("tab", "You owe") if self.side.owe else pgettext("tab", "Owe you")
        rows = [
            ("", pgettext("list tab", "In use"), {}, used),
            ("open", owes, {"payment_status": "UNPAID"}, [p for p in used if p.remaining_amt > 0]),
            ("late", _("Late"), {"due": "late"}, [p for p in used if p.due_status == "overdue"]),
            ("soon", _("Due soon"), {"due": "soon"}, [p for p in used if p.due_status == "due_soon"]),
            ("paid", _("Paid up"), {"payment_status": "PAID"}, [p for p in used if p.remaining_amt <= 0]),
            ("inactive", _("Inactive"), {"status": "inactive"}, [p for p in everyone if not p.is_active]),
            ("all", _("All"), {"status": "all"}, everyone if len(everyone) > len(used) else []),
        ]
        now = {"status": "" if self.status == STATUS_ACTIVE else self.status, "due": self.due, "payment_status": "" if self.payment == "ALL" else self.payment}
        out = []
        for key, name, want, people in rows:
            on = all(now[k] == want.get(k, "") for k in now)
            if not key or people or on:
                q = self.request.GET.copy()
                for k in ("page", "export", *now):
                    q.pop(k, None)
                q.update(want)
                out.append({"key": key, "name": name, "n": len(people), "on": on, "query": q.urlencode()})
        return out

    # ── the rows ──
    def _rows(self, qs, tab=True):
        """`tab=False`: whatever tab is open (paid or not, when it's due) left out of it, to count what each tab has."""
        payment, due_in = (self.payment, self.due) if tab else ("ALL", "")
        zero = Value(0, output_field=DecimalField())
        s = self.side
        qs = qs.annotate(
            out_amt=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=s.out_type)), zero),
            back_amt=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=s.back_type)), zero),
            last_date=Max("transactions__date"),
        ).annotate(remaining_amt=F("out_amt") - F("back_amt"))
        if payment == "PAID":
            qs = qs.filter(remaining_amt__lte=0)
        elif payment == "UNPAID":
            qs = qs.filter(remaining_amt__gt=0)
        if self.min is not None:
            qs = qs.filter(remaining_amt__gte=self.min)
        if self.max is not None:
            qs = qs.filter(remaining_amt__lte=self.max)
        t = self.today
        if due_in == "month":
            qs = qs.filter(due_date__year=t.year, due_date__month=t.month)
        elif due_in == "none":
            qs = qs.filter(due_date__isnull=True)
        said = promises.open_for(self.request.user, s.kind, t)
        if self.quiet:
            qs = qs.filter(Q(last_date__lt=t - timedelta(days=int(self.quiet))) | Q(last_date__isnull=True), remaining_amt__gt=0)
        rows = list(qs.order_by("name", "pk"))
        for p in rows:
            p.pct = min(100, max(0, int(p.back_amt / p.out_amt * 100))) if p.out_amt > 0 else 0
            p.due_status = None
            p.said = said.get(p.pk) if p.remaining_amt > 0 else None             # the day they gave themselves counts instead of the due date
            p.when = p.said.day if p.said else p.due_date
            if p.when and p.remaining_amt > 0:
                if p.when < t:
                    p.due_status = "overdue"
                elif p.when <= t + timedelta(days=DUE_SOON):
                    p.due_status = "due_soon"
            p.over = over(s.kind, p.remaining_amt)
            p.empty = not p.out_amt and not p.back_amt                           # nobody has written anything with them yet: not "paid completely"
            p.days_quiet = (t - p.last_date).days if p.last_date else None
        if due_in in ("late", "soon"):
            rows = [p for p in rows if p.due_status == ("overdue" if due_in == "late" else "due_soon")]
        return self._sorted(rows)

    def _sorted(self, rows):
        far = self.today + timedelta(days=365 * 100)
        keys = {
            "serial": lambda p: (*serials.order_key(p), p.remaining_amt <= 0, p.name.lower()),
            "open": lambda p: (p.remaining_amt <= 0, p.name.lower()),
            "name": lambda p: p.name.lower(),
            "-name": lambda p: p.name.lower(),
            "remaining": lambda p: (p.remaining_amt, p.name.lower()),
            "-remaining": lambda p: (-p.remaining_amt, p.name.lower()),
            "due": lambda p: (p.when is None, p.when or far, p.name.lower()),
            "-last": lambda p: (p.last_date is None, -(p.last_date.toordinal() if p.last_date else 0), p.name.lower()),
            "progress": lambda p: (p.remaining_amt <= 0, p.pct, p.name.lower()),
        }
        return sorted(rows, key=keys[self.sort], reverse=self.sort == "-name")

    def _totals(self, rows):
        t = Totals(count=len(rows))
        for p in rows:
            t.out += p.out_amt
            t.back += p.back_amt
            if p.remaining_amt > 0:
                t.open_count += 1
            if p.due_status == "overdue":
                t.late_count += 1
                t.late_amount += p.remaining_amt
            elif p.due_status == "due_soon":
                t.soon_count += 1
                t.soon_amount += p.remaining_amt
        t.left = t.out - t.back
        t.over = over(self.side.kind, sum((p.remaining_amt for p in rows if p.remaining_amt < 0), ZERO))
        return t

    # ── for the page ──
    @property
    def filtered(self):
        """Whether any filter (not the tab) narrows the list."""
        return bool(self.q or self.categories or self.payment != "ALL" or self.due or self.quiet or self.min is not None or self.max is not None)

    def chips(self, tab=False):
        """[(label, value text, the address without it)] for the filters in use. `tab`: a quick tab that's lit says its part itself."""
        payment, due = ("ALL", "") if tab else (self.payment, self.due)
        out = []
        if self.q:
            out.append((_("Search"), f"“{self.q}”", {"q": ""}))
        if payment != "ALL":
            out.append((_("Status"), _("Paid") if payment == "PAID" else _("Unpaid"), {"payment_status": ""}))
        if self.categories:
            names = dict(pc.choices(self.side.category_model, self.request.user))
            label = _("Excluding") if self.filter_type == "exclude" else _("Categories")
            out.append((label, ", ".join(str(names.get(c, c)) for c in self.categories), {"category": "", "filter_type": ""}))
        if due:
            out.append((_("Due"), dict(DUE_CHOICES)[due], {"due": ""}))
        if self.min is not None or self.max is not None:
            from .templatetags.ui import money

            text = (f"{money(self.min)} – {money(self.max)}" if self.min is not None and self.max is not None else
                    _("at least %(a)s") % {"a": money(self.min)} if self.min is not None else _("up to %(a)s") % {"a": money(self.max)})
            out.append((self.side.words["left"], text, {"min": "", "max": ""}))
        if self.quiet:
            out.append((_("Activity"), dict(QUIET_CHOICES)[self.quiet], {"quiet": ""}))
        chips = []
        for label, value, drop in out:
            params = self.request.GET.copy()
            for k in ("page", "export", *drop):
                params.pop(k, None)
            chips.append((label, value, "?" + params.urlencode()))
        return chips

    def _quick(self, people):
        """The ready message of each one who still has money open (`message`), and when they were last reminded."""
        lang = nudges.language(self.request)
        for p in people:
            if p.remaining_amt <= 0 or not p.is_active:
                continue
            p.promise_url, p.ask = reverse("people_promise", args=[self.side.kind, p.pk]), promises.ask_for(p, p.remaining_amt, p.said)
            if self.side.owe:
                p.message = nudges.you_owe(p, p.ask, p.due_date, self.today, lang, p.said)
            else:
                p.message = nudges.owes_you(p, p.ask, p.due_date, lang, p.said)
                p.told_url = reverse("people_reminded", args=["debtor", p.pk])
                p.reminded_days = (self.today - p.reminded_on).days if p.reminded_on else None

    def context(self):
        r = self.request
        page = Paginator(self.rows, PER_PAGE[self.view]).get_page(r.GET.get("page"))
        self._quick(page.object_list)
        query = r.GET.copy()
        query.pop("page", None)
        query.pop("export", None)
        export_query = query.copy()
        for key in ("sign", "sign_name", "sign_title", "sign_second", "sign_date"):
            export_query.pop(key, None)
        tabs = self.tabs()
        chips = self.chips(tab=any(t["on"] for t in tabs))
        return {
            "side": self.side, "words": self.side.words, "urls": self.side.urls, "pl": self,
            "page_obj": page, "pagination_window": _build_pagination_window(page), "base_query_string": query.urlencode(),
            "tabs": tabs, "sort_pairs": [(k, v) for k, values in query.lists() for v in values if k != "sort" and v],
            "export_query": export_query.urlencode(),
            "export_pairs": [(k, v) for k, values in export_query.lists() for v in values],
            "sign_name": r.user.get_full_name() or r.user.username,
            "totals": self.totals, "set_aside": self.set_aside, "counted_inactive": self.counted_inactive,
            "selected_categories": self.categories, "category_choices": pc.choices(self.side.category_model, r.user),
            "filter_type": self.filter_type, "payment_status": self.payment, "search_query": self.q,
            "status": self.status, "status_counts": self.status_counts, "sort": self.sort, "sort_options": self.sorts, "numbered": self.numbered,
            "due": self.due, "due_choices": DUE_CHOICES, "quiet": self.quiet, "quiet_choices": QUIET_CHOICES,
            "min_amount": "" if self.min is None else f"{self.min:f}".rstrip("0").rstrip("."),
            "max_amount": "" if self.max is None else f"{self.max:f}".rstrip("0").rstrip("."),
            "view": self.view, "filtered": self.filtered, "chips": chips,
            "narrowed": len(chips) > bool(self.q),              # by something in the filter panel: a dot on its button
        }

    # ── the download ──
    def filter_words(self):
        words = [{"active": _("Active"), "inactive": _("Inactive"), "all": _("Active and inactive")}[self.status]]
        words += [f"{label}: {value}" for label, value, _url in self.chips()]
        words.append(_("Sorted: %(how)s") % {"how": dict(self.sorts)[self.sort]})
        return words

    def report(self):
        from .exports import Col, Report
        from . import inwords
        from .numerals import Said
        from .templatetags.ui import money

        w, t = self.side.words, self.totals
        people = list(self.rows)
        with_bn = any(getattr(p, "name_bn", "") for p in people)
        with_note = any((p.note or "").strip() for p in people)
        with_to = any(getattr(p, "pay_to", "") for p in people)
        with_no = any(p.serial for p in people)               # "#" may be a plain count: the sheet keeps the number itself too, so it can be read back in
        cols = [Col("#", "int", 0.45, key="no"), Col(w["one"], "text", 2.4, only="xlsx" if with_bn else "", key="name"),
                *([Col(w["one"], "text", 2.4, only="pdf", key="name"), Col(_("Name in Bangla"), "text", 2.2, only="xlsx", key="name_bn")] if with_bn else []),
                Col(_("Category"), "text", 1.3, key="category"), Col(_("Phone"), "text", 1.25, key="phone"),
                Col(_("Due date"), "date", 1.3, key="due"), Col(w["out"], "money", 1.3, key="out"), Col(w["back"], "money", 1.3, key="back"),
                Col(w["left"], "money", 1.3, key="left"), Col(w["progress_col"], "pct", 0.8, key="pct"),
                Col(_("Last activity"), "date", 1.3, key="last"), Col(_("Status"), "text", 1.45, tone=True, key="status"),
                *([Col(_("Note"), "note", 3.2, key="note")] if with_note else []),
                *([Col(_("Where to send the money"), "text", 2.4, only="xlsx", key="pay_to")] if with_to else []),
                *([Col(_("Serial number"), "int", 1, only="xlsx", key="serial")] if with_no else [])]
        numbers = serials.numbers(people) if self.sort == "serial" else range(1, len(people) + 1)
        rows, tones = [], []
        for i, p in zip(numbers, people):
            if p.empty:
                status, tone = _("Nothing written yet"), "muted"
            elif p.over:
                status, tone = p.over.label, "warn"
            elif p.remaining_amt <= 0:
                status, tone = w["settled"], "good"
            elif p.said:
                status, tone = p.said.words, p.said.tone if p.said.tone != "info" else None
            elif p.due_status == "overdue":
                status, tone = _("Late since %(d)s") % {"d": date_format(p.due_date, "j M")}, "critical"
            elif p.due_status == "due_soon":
                status, tone = _("Due soon"), "warn"
            else:
                status, tone = w["open"], None
            if not p.is_active:
                status, tone = f"{status} · {_('Inactive')}", tone or "muted"
            bn = getattr(p, "name_bn", "")
            names = [p.name, *([f"{p.name}\n{bn}" if bn else p.name, bn] if with_bn else [])]
            rows.append([i, *names, p.get_category_display(), p.phone, p.due_date, p.out_amt, p.back_amt, p.remaining_amt,
                         p.pct, p.last_date, Said(status), *([(p.note or "").strip()] if with_note else []),
                         *([p.pay_to] if with_to else []), *([p.serial] if with_no else [])])
            tones.append(tone)
        blank = [""] * (3 if with_bn else 1)
        totals = [_("Total (%(n)s)") % {"n": t.count}, *blank, "", "", None, t.out, t.back, t.left, t.pct, None, "",
                  *([""] if with_note else []), *([""] if with_to else []), *([""] if with_no else [])]
        summary = [(w["total_left"], money(t.left), "critical" if self.side.owe and t.left > 0 else None),
                   (w["total_out"], money(t.out), None), (w["total_back"], money(t.back), "good")]
        if t.late_count:
            summary.append((_("Late"), f"{money(t.late_amount)} · {t.late_count}", "critical"))
        else:
            summary.append((_("Shops") if self.side.key == "shops" else _("People"), str(t.count), None))
        note = ""
        if self.set_aside:
            note = _("Not counted: %(n)s inactive, %(amount)s %(what)s.") % {
                "n": self.set_aside["count"], "amount": money(self.set_aside["amount"]), "what": w["set_aside"]}
        return Report(title=w["title"], filename=self.side.key, columns=cols, rows=rows, totals=totals, subtitle=w["subtitle"],
                      filters=self.filter_words(), summary=summary, tones=tones,
                      prepared_for=self.request.user.get_full_name() or self.request.user.username, note=note, look=self.side.key,
                      words={"count": str(t.count), "left": money(t.left), "out": money(t.out), "back": money(t.back), "left_words": inwords.taka(t.left)},
                      typed=[self.q, *(str(name) for _key, name in pc.choices(self.side.category_model, self.request.user))])
