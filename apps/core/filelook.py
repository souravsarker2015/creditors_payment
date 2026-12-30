"""Your own Excel and PDF files: for each kind of file a person sets the title, a text on top and one at the bottom, which columns and
in what order (and what they're called), the paper, the colour, the small line on every page and who signs. Kept in core.FileLook, one
row per person, kind and language; with no row the file looks as the app makes it.

  bn / en     a file in Bangla and one in English have each their own words (WORDY: texts, column names, who signs). A language nobody has
              set up yet borrows the rest from the other one: colour, paper, which columns (of()).

  KINDS       the files that can be set up. A Report with `look="creditors"` and a `key` on each column takes part by itself:
              exports.respond() finds the person's setup and dress() puts it on.
  {date} …    small names in a text that are filled in each time the file is made (WORDS says what each stands for).
  the page    /files/<kind>/: everything on one page with the paper beside it, redrawn as you type (preview_view); it can be opened as
              the real PDF before anything is saved.
"""
import re
from copy import copy
from dataclasses import dataclass, replace

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import resolve, reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.http import urlencode
from django.utils.translation import gettext as _, gettext_lazy, ngettext, pgettext_lazy
from django.views.decorators.http import require_POST

from . import colornote, filelang
from .exports import FORMATS, Signature, _label_span, _text, respond
from .models import FileLook

ACCENTS = {"blue": (29, 78, 150), "purple": (88, 50, 130), "maroon": (128, 30, 50), "brown": (110, 70, 30), "black": (45, 45, 45)}
TEXT_MAX = 3000

# what can be left out, in the order they stand on the paper
PARTS = [
    ("mark", gettext_lazy("The ৳ mark"), gettext_lazy("In the PDF, beside the title")),
    ("who", gettext_lazy("Who it's for"), gettext_lazy("“Prepared for” and your name")),
    ("made", gettext_lazy("When it was made"), gettext_lazy("The day and the time")),
    ("filters", pgettext_lazy("file", "What it shows"), gettext_lazy("The line that says which filters and which order")),
    ("summary", gettext_lazy("The boxes with the totals"), gettext_lazy("Above the table")),
    ("note", gettext_lazy("The note under the table"), gettext_lazy("What was left out, or the person's note")),
]

WORDS = {
    "date": gettext_lazy("Today's date"), "month": gettext_lazy("This month"), "name": gettext_lazy("Your name"),
    "person": gettext_lazy("Their name"), "phone": gettext_lazy("Their phone"), "period": gettext_lazy("The period"),
    "count": gettext_lazy("How many"), "left": gettext_lazy("Still open"), "out": gettext_lazy("Given or taken"), "back": gettext_lazy("Paid back"),
    "left_words": gettext_lazy("Still open, in words"), "total": gettext_lazy("The total"), "card": gettext_lazy("The card"), "due": gettext_lazy("Pay by"), "bill": gettext_lazy("Bills to pay now"),
}
LIST_WORDS = ("date", "month", "name", "count", "left", "left_words", "out", "back")
ONE_WORDS = ("date", "month", "name", "person", "phone", "period", "left", "left_words", "out", "back")
SUM_WORDS = ("date", "month", "name", "count", "total")


def _busiest(app, model, entries):
    """user → (args, query) of the one with the most entries, to show the setup on; None when there is nobody yet."""
    def find(user):
        from django.apps import apps
        from django.db.models import Count

        one = apps.get_model(app, model).objects.filter(user=user).annotate(n_entries=Count(entries)).order_by("-is_active", "-n_entries", "pk").first()
        return one and ([one.pk], {})
    return find


def _a_slip(user):
    from .slip import newest

    return newest(user)


def _a_wallet(user):
    """The wallet used by default, or the first."""
    from apps.wallets.models import Wallet

    w = Wallet.objects.filter(user=user, is_active=True).order_by("-is_default", "pk").first()
    return w and ([w.pk], {})


def _a_bill(user):
    """The newest bill of any card."""
    from apps.cards.services import states

    bills = [(st.bill.date, st.card.pk) for st in states(user, timezone.localdate()) if st.bill]
    return ([max(bills)[1]], {"bill": max(bills)[0].isoformat()}) if bills else None


@dataclass(frozen=True)
class Kind:
    key: str
    name: str                 # on the page's tabs
    side: str = ""            # "creditor" | "debtor" | "shop"
    one: bool = False         # one person's statement; else the whole list
    area: str = "people"      # which of AREAS it stands under
    page: str = ""            # the page it's downloaded from: shown on this page as that page makes it (sample)
    of: object = None         # user → what the page is about (the busiest one, for the preview), or None when there is none yet
    fills: tuple = ()         # its words, when not the usual ones
    mine: str = ""            # a list that can have your own order (core/serials.py): its name there

    @property
    def order(self):
        """What "Set the order" calls it, or "" for a file without your own serial numbers."""
        return self.mine or (self.side if not self.one else "")

    @property
    def words(self):
        return self.fills or (ONE_WORDS if self.one else LIST_WORDS)


KINDS = {k.key: k for k in (
    Kind("creditors", gettext_lazy("Creditors list"), "creditor"),
    Kind("creditor_statement", gettext_lazy("One creditor"), "creditor", one=True),
    Kind("debtors", gettext_lazy("Debtors list"), "debtor"),
    Kind("debtor_statement", gettext_lazy("One debtor"), "debtor", one=True),
    Kind("shops", gettext_lazy("Shops list"), "shop"),
    Kind("shop_statement", gettext_lazy("One shop"), "shop", one=True),
    Kind("slip", gettext_lazy("Slip for one payment"), one=True, area="people", page="slip", of=_a_slip, fills=("date", "month", "name", "person", "phone", "total", "left")),
    Kind("contributors", gettext_lazy("Contributors"), area="people", page="contributor_list", fills=SUM_WORDS, mine="contributor"),
    Kind("contributor", gettext_lazy("One contributor"), one=True, area="people", page="contributor_statement",
         of=_busiest("contributors", "Contributor", "contributions"), fills=("date", "month", "name", "person", "phone", "period", "count", "total")),
    Kind("wallet", gettext_lazy("One wallet"), one=True, area="money", page="wallet_detail", of=_a_wallet,
         fills=("date", "month", "name", "person", "period", "count", "left", "left_words")),
    Kind("expenses", gettext_lazy("Expenses"), area="money", page="expense_list", fills=SUM_WORDS),
    Kind("income_sources", gettext_lazy("Income sources"), area="money", page="income_source_list", fills=SUM_WORDS),
    Kind("income_source", gettext_lazy("One income source"), one=True, area="money", page="income_source_detail",
         of=_busiest("income", "IncomeSource", "transactions"), fills=("date", "month", "name", "person", "period", "count", "total")),
    Kind("money_report", gettext_lazy("Money report"), area="money", page="money_report", fills=("date", "month", "name", "period", "count", "total")),
    Kind("year", gettext_lazy("Your year"), area="money", page="year", fills=("date", "month", "name", "period", "count", "total")),
    Kind("bazar", gettext_lazy("Bazar purchases"), area="household", page="household_purchase_all", fills=SUM_WORDS),
    Kind("bazar_months", gettext_lazy("Bazar by month"), area="household", page="household_list", fills=SUM_WORDS),
    Kind("bazar_categories", gettext_lazy("Bazar by category"), area="household", page="household_category_list", fills=SUM_WORDS),
    Kind("members", gettext_lazy("Family members"), area="household", page="household_member_list", mine="member"),
    Kind("member_account", gettext_lazy("One member's account"), one=True, area="household", page="household_member_detail",
         of=_busiest("household", "HouseholdMember", "purchases")),
    Kind("cards", gettext_lazy("My credit cards"), area="cards", page="card_list", fills=("date", "month", "name", "count", "left", "bill"), mine="card"),
    Kind("card_bill", gettext_lazy("One card bill"), one=True, area="cards", page="card_export", of=_a_bill,
         fills=("date", "month", "name", "card", "period", "total", "left", "due")),
    Kind("card_records", gettext_lazy("All records of a card"), one=True, area="cards", page="card_export", of=_busiest("cards", "Card", "entries"),
         fills=("date", "month", "name", "card", "period", "left")),
    Kind("merchant", gettext_lazy("Merchant statement"), one=True, area="cards", page="card_merchant_export", of=_busiest("cards", "Merchant", "entries")),
)}
AREAS = [("people", gettext_lazy("Creditors, debtors, shops")), ("money", gettext_lazy("Income and expenses")), ("household", gettext_lazy("Household")),
         ("cards", gettext_lazy("Credit cards"))]
# not copied by "the same for my other files": they belong to one kind of file
OWN = {"id", "user", "key", "lang", "title", "subtitle", "columns", "numbers", "updated_at"}
# what is written in one language: never lent to the other one
WORDY = ("title", "subtitle", "top_text", "bottom_text", "foot_line", "sign_name", "sign_title", "sign_second")
LENT = [f.name for f in FileLook._meta.concrete_fields if f.name not in {"id", "user", "key", "lang", "figures", "columns", "updated_at", *WORDY}]


def _rows(user, key):
    return {row.lang: row for row in FileLook.objects.filter(user=user, key=key)}


def _nameless(columns, names=()):
    """The columns' order and which are on, with the names of another setup (or none)."""
    named = {c["key"]: c.get("label", "") for c in names}
    return [{**c, "label": named.get(c["key"], "")} for c in columns]


def _pick(rows, lang):
    """What holds for files in `lang`: its own setup, the one made for both, or the other language's without its words."""
    look = rows.get(lang) or rows.get("")
    if look or not rows:
        return look
    from_ = rows[filelang.other(lang)]
    return FileLook(user_id=from_.user_id, key=from_.key, lang=lang, columns=_nameless(from_.columns), **{name: getattr(from_, name) for name in LENT})


def of(user, key, lang=""):
    """The person's setup of this kind of file in this language (the one that's on), or None."""
    return _pick(_rows(user, key), lang or filelang.now())


def _apart(user, key):
    """A setup made before each language had its own holds for both: from now on each has a copy, so changing one leaves the other."""
    rows = _rows(user, key)
    both = rows.pop("", None)
    if both is None:
        return rows
    for lang in filelang.KNOWN:
        if lang not in rows:
            values = {f.name: getattr(both, f.name) for f in FileLook._meta.concrete_fields if f.name not in ("id", "user", "key", "lang")}
            rows[lang] = FileLook.objects.create(user=user, key=key, lang=lang, **values)
    both.delete()
    return rows


# ── putting it on a report ──

def fill(text, words):
    """{left} → ৳5,000. A name this file has nothing for goes away; anything else in braces stays as typed."""
    return re.sub(r"\{(\w+)\}", lambda m: str(words.get(m[1], "")) if m[1] in WORDS else m[0], text or "")


def words_for(report):
    today, say = timezone.localdate(), report.say
    return {"date": say(date_format(today, "j F Y")), "month": say(date_format(today, "F Y")), "name": report.prepared_for, "count": say(1), **report.words}


def arrange(natural, saved):
    """The columns' names in the order wanted. One the setup doesn't know (new since) comes where it naturally stands."""
    order = [c["key"] for c in saved if c.get("key") in natural]
    for i, key in enumerate(natural):
        if key not in order:
            before = [k for k in natural[:i] if k in order]
            order.insert(order.index(before[-1]) + 1 if before else 0, key)
    return order


def _columns(report, look):
    natural = list(dict.fromkeys(c.key for c in report.columns))
    if "" in natural:                                        # a report whose columns have no names can't be rearranged
        return
    saved = {c["key"]: c for c in look.columns if isinstance(c, dict) and c.get("key")}
    order = [k for k in arrange(natural, look.columns) if saved.get(k, {}).get("on", True)]
    if not order:
        return
    at = [i for k in order for i, c in enumerate(report.columns) if c.key == k]
    totals = report.totals
    label = totals[0] if totals else ""
    if totals:
        totals = ["", *totals[1:]]                           # its words ("Total (6)") go on whatever comes first
    had_tone = any(c.tone for c in report.columns)
    report.columns = [replace(report.columns[i], label=saved.get(report.columns[i].key, {}).get("label") or report.columns[i].label) for i in at]
    report.rows = [[row[i] for i in at] for row in report.rows]
    if had_tone and not any(c.tone for c in report.columns):
        report.tones = [t if t == "head" else None for t in report.tones]      # the column that carried the colours is off
    if totals:
        totals = [totals[i] for i in at]
        first = totals[0]
        totals[0] = label if first in ("", None) else f"{label}: {_text(first, report.columns[0].kind, report.digits)}"
        report.totals = totals


def dress(report, look):
    """The person's setup on a report that's about to be made (in place), in the language that's on."""
    report.speak(latin=look is not None and look.figures == "latin")
    if look is None:
        return report
    words = words_for(report)
    if look.numbers == "count":
        n = 0
        for row in report.rows:
            for i, c in enumerate(report.columns):
                if c.key == "no" and isinstance(row[i], int):
                    n += 1
                    row[i] = n
    _columns(report, look)
    report.title = fill(look.title, words).strip() or report.title
    report.subtitle = fill(look.subtitle, words).strip() or report.subtitle
    report.style = replace(
        report.style, accent=ACCENTS.get(look.colour, report.style.accent), upright=look.upright, paper=look.paper, table=look.table_size,
        text=look.text_size, top=fill(look.top_text, words).strip(), top_side=look.top_side, bottom=fill(look.bottom_text, words).strip(),
        bottom_side=look.bottom_side, foot=fill(look.foot_line, words).strip(), hidden=frozenset(look.hidden))
    if look.sign and report.signature is None:
        report.signature = Signature(name=look.sign_name or report.prepared_for, title=look.sign_title, second=look.sign_second, dated=look.sign_date)
    return report


def texts_for_page(user, key, words):
    """The two texts for the statement page that prints from the browser: {"top", "top_side", "bottom", "bottom_side"}, or None."""
    look = of(user, key)
    if look is None or not (look.top_text or look.bottom_text):
        return None
    today = timezone.localdate()
    words = {"date": date_format(today, "j F Y"), "month": date_format(today, "F Y"), "name": user.get_full_name() or user.username, "count": 1, **words}
    return {"top": fill(look.top_text, words), "top_side": look.top_side, "bottom": fill(look.bottom_text, words), "bottom_side": look.bottom_side}


# ── the page ──

def _side(kind):
    from . import party_list

    return {"creditor": party_list.creditors, "debtor": party_list.debtors, "shop": party_list.shops}[kind.side]()


def sample(request, kind, lang):
    """sample_report() in the file's language, its names fixed in it: the page around it is in the app's."""
    with translation.override(lang):
        report = sample_report(request, kind)
        if report is not None:
            report.columns = [replace(c, label=str(c.label)) for c in report.columns]
            report.title, report.subtitle = str(report.title), str(report.subtitle)
        return report


def sample_report(request, kind):
    """A report of the person's own records to show the setup on: the whole list, or the statement of whoever has most entries. None when
    there's nothing of that kind yet (no card, no merchant)."""
    from django.db.models import Count
    from django.http import QueryDict

    from .party_list import PartyList
    from .statements import statement

    r = copy(request)
    r.GET, r.method = QueryDict(""), "GET"
    if kind.page:                                            # asked of its own page, so what's shown here is what's downloaded there
        found = kind.of(request.user) if kind.of else ([], {})
        if found is None:
            return None
        args, query = found
        r.GET = QueryDict(urlencode({**query, "export": "pdf"}))
        r.only_report = True
        return getattr(resolve(reverse(kind.page, args=args)).func(r, *args), "report", None)
    side = _side(kind)
    if not kind.one:
        return PartyList(r, side).report()
    person = side.model.objects.filter(user=request.user).annotate(n=Count("transactions")).order_by("-is_active", "-n", "name").first()
    if person is None:
        person = side.model(user=request.user, name=_("Someone"))
        transactions = side.model.transactions.rel.related_model.objects.none()
    else:
        transactions = person.transactions.all()
    return statement(r, person=person, side=side.words, transactions=transactions, out_type=side.out_type, look=kind.key)


class LookForm(forms.ModelForm):
    """All of it. The columns and the parts to show come as their own boxes (_posted_columns, `show`)."""

    also = forms.BooleanField(required=False, label=gettext_lazy("Use these texts, the colour, the paper and the signature for my other files too"))
    same = forms.BooleanField(required=False)                # the other language too: the paper, the colour and the columns, not the words

    class Meta:
        model = FileLook
        fields = ["title", "subtitle", "top_text", "top_side", "bottom_text", "bottom_side", "text_size", "foot_line", "figures", "numbers", "upright", "paper",
                  "table_size", "colour", "sign", "sign_name", "sign_title", "sign_second", "sign_date"]
        widgets = {
            "title": forms.TextInput(attrs={"class": "form-input", "data-word": ""}),
            "subtitle": forms.TextInput(attrs={"class": "form-input", "data-word": ""}),
            "foot_line": forms.TextInput(attrs={"class": "form-input", "data-word": ""}),
            "top_text": colornote.widget(placeholder=gettext_lazy("e.g. your shop's name and address, or a few words to whoever reads it")),
            "bottom_text": colornote.widget(placeholder=gettext_lazy("e.g. Please tell me if any amount isn't right. Thank you!")),
            "upright": forms.RadioSelect(choices=[(False, gettext_lazy("Lying")), (True, gettext_lazy("Upright"))]),
            **{name: forms.TextInput(attrs={"class": "form-input"}) for name in ("sign_name", "sign_title", "sign_second")},
            **{name: forms.Select(attrs={"class": "form-input"}) for name in ("text_size", "table_size", "figures", "numbers", "paper")},
        }

    def __init__(self, *args, report, twin=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.report, look = report, self.instance
        if look.lang != "bn":
            del self.fields["figures"]
        if twin is None:                                     # the other language has nothing of its own: it follows this one anyway
            del self.fields["same"]
        else:
            self.fields["same"].label = _("The same paper, colour and columns in the %(lang)s files too") % {"lang": filelang.KNOWN[filelang.other(look.lang)]}
            self.initial["same"] = all(getattr(twin, n) == getattr(look, n) for n in LENT) and _nameless(twin.columns) == _nameless(look.columns)
        self.fields["title"].widget.attrs["placeholder"] = str(report.title)
        self.fields["subtitle"].widget.attrs["placeholder"] = str(report.subtitle)
        self.fields["foot_line"].widget.attrs["placeholder"] = "FinTrack"
        self.fields["sign_name"].widget.attrs["placeholder"] = report.prepared_for
        self.fields["sign_title"].widget.attrs["placeholder"] = _("e.g. Owner")
        self.fields["sign_second"].widget.attrs["placeholder"] = _("e.g. Receiver")

    def _short(self, name):
        text = self.cleaned_data.get(name) or ""
        if len(text) > TEXT_MAX:
            raise forms.ValidationError(_("That's too long: keep it under %(n)s letters.") % {"n": TEXT_MAX})
        return text

    def clean_top_text(self):
        return self._short("top_text")

    def clean_bottom_text(self):
        return self._short("bottom_text")

    def _posted_columns(self):
        """[{"key", "on", "label"}] as the page sent them; nothing when it's the usual order, all on, with their usual names."""
        usual = {c.key: str(c.label) for c in self.report.columns}
        natural, out = list(usual), []
        for key in self.data.getlist("col"):
            if key in usual and key not in [c["key"] for c in out]:
                label = " ".join(self.data.get(f"label_{key}", "").split())[:40]
                out.append({"key": key, "on": f"on_{key}" in self.data, "label": "" if label == usual[key] else label})
        kept = [c for c in self.instance.columns if c.get("key") not in usual]         # not there now (nobody has a note): remembered
        if out and [c["key"] for c in out] == natural and all(c["on"] and not c["label"] for c in out) and not kept:
            return []
        return out + kept

    def clean(self):
        data = super().clean()
        self.columns = self._posted_columns()
        known = {c.key for c in self.report.columns}
        if "col" in self.data and self.columns and not any(c["on"] for c in self.columns if c["key"] in known):
            raise forms.ValidationError(_("Leave at least one column on."))
        return data

    def save(self, commit=True):
        self.instance.columns = self.columns
        shown = self.data.getlist("show")
        self.instance.hidden = [key for key, _name, _text in PARTS if key not in shown]
        return super().save(commit)


def _rows_of_columns(report, look):
    """For the page: every column in the order wanted, with its usual name and the person's."""
    usual, only = {}, {}
    for c in report.columns:
        usual.setdefault(c.key, str(c.label))
        only.setdefault(c.key, set()).add(c.only)
    saved = {c["key"]: c for c in look.columns}
    return [{"key": k, "usual": usual[k], "label": saved.get(k, {}).get("label", ""), "on": saved.get(k, {}).get("on", True), "excel": only[k] == {"xlsx"}}
            for k in arrange(list(usual), look.columns)]


CSS = {"money": "num", "pct": "num", "int": "num", "date": "day"}


def _css(col):
    return "day" if col.key == "phone" else CSS.get(col.kind, "")          # a phone number stays on one line, as in the PDF


def _paper(report):
    """What the preview shows: a few rows of the real thing."""
    cols, rows, totals, tones = report.view("pdf")
    shown = len(rows) if len(rows) < 10 else 5
    cells = [[(colornote.to_html(str(v or "")) if c.kind == "note" else _text(v, c.kind, report.digits), _css(c)) for v, c in zip(row, cols)] for row in rows[:shown]]
    cells = [(row, i < len(tones) and tones[i] == "head") for i, row in enumerate(cells)]
    span = _label_span(totals) if totals else 1
    end = [(_text(totals[0], "text"), "", span), *((_text(v, "text" if c.kind == "note" else c.kind, report.digits), _css(c), 1)
                                                   for v, c in zip(totals[span:], cols[span:]))] if totals else []
    s = report.style
    return {"r": report, "s": s, "cols": [(c.label, _css(c)) for c in cols], "rows": cells, "more": (more := len(rows) - shown), "empty_said": _("Your records will stand here."),
            "more_said": report.say(ngettext("and %(counter)s more", "and %(counter)s more", more) % {"counter": more}), "end": end,
            "accent": "#%02x%02x%02x" % s.accent, "tint": "#%02x%02x%02x" % s.tint, "heads": report.heads(), "foot": report.foot(), "filters": report.filter_line(), "page": report.say("1 / 1"), "lang": report.lang,
            "prepared": _("Prepared by"), "named": _("Name"), "dated": _("Date"),
            "note": colornote.to_html(report.note) if report.note_kind == "note" else report.note}


def _kind(key):
    if key not in KINDS:
        raise Http404
    return KINDS[key]


@login_required
def looks_view(request):
    """Every kind of file, by part of the app, with which ones have been set up."""
    done = set(FileLook.objects.filter(user=request.user).values_list("key", flat=True))
    from . import monthly_files

    monthly = monthly_files.most()
    picked = sum(1 for rows in monthly_files.files(request.user).values() for f in rows if f.picked) if monthly else 0
    return render(request, "core/file_looks.html", {
        "monthly": monthly, "picked": picked,
        "areas": [(name, [(k, k.key in done) for k in KINDS.values() if k.area == key]) for key, name in AREAS]})


def _drawn(report, look, lang):
    with translation.override(lang):
        return _paper(dress(report, look))


@login_required
def look_view(request, key):
    kind = _kind(key)
    lang = filelang.asked(request) or filelang.usual(request.user)
    rows = _rows(request.user, key)
    look, twin = _pick(rows, lang) or FileLook(user=request.user, key=key, lang=lang), rows.get(filelang.other(lang)) or rows.get("")
    here = reverse("file_look", args=[key]) + f"?file_lang={lang}"
    if look.lang != lang:                                    # the one for both: what's changed here is for this language only
        look = copy(look)
        look.pk, look.lang, look._state.adding = None, lang, True
    report = sample(request, kind, lang)
    if report is None:
        messages.info(request, _("There's nothing to put in “%(what)s” yet. Come back when there is.") % {"what": kind.name})
        return redirect("file_looks")
    if not rows:
        look.upright = report.style.upright                  # a slip stands upright from the start
    lent = {n: getattr(twin, n) for n in WORDY if getattr(twin, n)} if twin and twin.lang else {}      # the other language's words, to start from
    copied = request.method == "GET" and "copy" in request.GET and lent
    if copied:
        for n, text in lent.items():
            setattr(look, n, getattr(look, n) or text)
    form = LookForm(request.POST or None, instance=look, report=report, twin=twin)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            mine = _apart(request.user, key).get(lang)
            if mine is not None:
                look.pk, look._state.adding = mine.pk, False
            look = form.save()
            if form.cleaned_data.get("same"):
                far = _rows(request.user, key)[filelang.other(lang)]
                for n in LENT:
                    setattr(far, n, getattr(look, n))
                far.columns = _nameless(look.columns, far.columns)
                far.save()
            if form.cleaned_data["also"]:
                same = {f.name: getattr(look, f.name) for f in FileLook._meta.concrete_fields if f.name not in OWN}
                for other in KINDS:
                    if other != key:
                        _apart(request.user, other)
                        FileLook.objects.update_or_create(user=request.user, key=other, lang=lang, defaults=same)
        what = {"what": kind.name, "lang": filelang.KNOWN[lang]}
        messages.success(request, _("Saved, for your other %(lang)s files too.") % what if form.cleaned_data["also"] else
                         _("Saved. Your “%(what)s” files in %(lang)s look like this from now on.") % what)
        return redirect(here)
    columns = _rows_of_columns(report, look)
    side = _side(kind) if kind.side else None
    names = {"left": side.words["left"], "out": side.words["out"], "back": side.words["back"]} if side else {}
    return render(request, "core/file_look.html", {
        "kind": kind, "kinds": [k for k in KINDS.values() if k.area == kind.area], "form": form, "look": look, "columns": columns,
        "parts": [(k, name, text, k not in look.hidden) for k, name, text in PARTS],
        "words": [(w, names.get(w, WORDS[w])) for w in kind.words], "set_up": bool(rows), "here": here,
        "lang": lang, "languages": [(k, name, k in rows or "" in rows) for k, name in filelang.LANGUAGES],
        "lend": filelang.KNOWN[filelang.other(lang)] if lent and not copied and not any(getattr(look, n) for n in WORDY) else "", "copied": copied,
        "borrowed": filelang.KNOWN[filelang.other(lang)] if rows and lang not in rows and "" not in rows else "",
        "colours": [(k, name, "#%02x%02x%02x" % ACCENTS.get(k, (15, 92, 80))) for k, name in FileLook.COLOURS],
        "paper": _drawn(report, look, lang), "back": reverse(side.urls["list"]) if side else reverse("file_looks"),
        "back_name": side.words["title"] if side else _("All your files"), "has_numbers": bool(kind.order),
    })


@login_required
@require_POST
def preview_view(request, key):
    """The paper as it would be with what's on the page now — not saved. With export=pdf|xlsx: the real file."""
    kind = _kind(key)
    lang = filelang.asked(request) or filelang.usual(request.user)
    saved = of(request.user, key, lang)
    look = FileLook(user=request.user, key=key, lang=lang, columns=saved.columns if saved else [])
    report = sample(request, kind, lang)
    if report is None:
        raise Http404
    form = LookForm(request.POST, instance=look, report=report)
    if form.is_valid():
        form.save(commit=False)
    fmt = request.POST.get("export", "")
    if fmt in FORMATS:
        with translation.override(lang):
            dress(report, look)
            report.look = ""                                 # already on
            return respond(report, fmt)
    return render(request, "core/_file_paper.html", {"paper": _drawn(report, look, lang)})


@login_required
@require_POST
def reset_view(request, key):
    """Back to the app's own look, in both languages."""
    kind = _kind(key)
    if FileLook.objects.filter(user=request.user, key=key).delete()[0]:
        messages.success(request, _("“%(what)s” files look as they did at first again.") % {"what": kind.name})
    lang = filelang.asked(request)
    return redirect(reverse("file_look", args=[key]) + (f"?file_lang={lang}" if lang else ""))
