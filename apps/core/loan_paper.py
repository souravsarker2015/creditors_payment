"""A loan paper to sign (/people/paper/…): one page with the amount, the day, the terms, and places for both people and two witnesses.

Kept in a table of the app the person belongs to (CreditorPaper, DebtorPaper: this abstract model), so it goes with them into backups and out
with them when they're deleted. It isn't money: nothing here changes a balance. `content` is what the paper says, once, for the page and the
PDF alike; what isn't filled in is a dotted line there, to write by hand. The paper has its own language, whatever the app's is.

`stamp`: it's going to be printed on stamp paper, whose top is printed already: the PDF starts below it.
The PDF is always one page (`pdf`): when there's much to say, everything gets a little smaller until it fits.
"""
from dataclasses import dataclass
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import models
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.text import slugify
from django.utils.translation import gettext as _, gettext_lazy as _l
from django.views.decorators.http import require_POST

from .receipts import RECEIPT_VALIDATORS, personal_receipt_path
from .validators import above_zero

LANGS = [("bn", "বাংলা"), ("en", "English")]
SIDE = ("name", "father", "address", "nid", "phone")
STAMP_TOP = 105                  # mm left empty on stamp paper
# How big the letters are, and whether the places to sign stand closer together: the first that fits on one page.
SIZES = ((1, 0), (.95, 0), (.9, 0), (.85, 0), (.85, 1), (.8, 1), (.74, 1), (.68, 1), (.62, 1))


class LoanPaper(models.Model):
    """`person` is added by each app's own table (related_name="papers")."""

    DAY, PARTS, ASKED = "day", "parts", "asked"
    BACK = [(DAY, _l("On one day")), (PARTS, _l("Bit by bit")), (ASKED, _l("When asked"))]
    OFTEN = [("month", _l("Every month")), ("week", _l("Every week"))]

    amount = models.DecimalField(_l("How much is the loan?"), max_digits=12, decimal_places=2, validators=[above_zero])
    date = models.DateField(_l("When was the money given?"))
    purpose = models.CharField(_l("What is it for?"), max_length=120, blank=True, default="")
    back = models.CharField(_l("How is it paid back?"), max_length=6, choices=BACK, default=DAY)
    due = models.DateField(_l("All of it by"), null=True, blank=True)
    part = models.DecimalField(_l("Each time"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[above_zero])
    often = models.CharField(_l("How often"), max_length=5, choices=OFTEN, default="month")
    first = models.DateField(_l("The first one on"), null=True, blank=True)
    interest = models.CharField(_l("Interest or profit"), max_length=120, blank=True, default="")
    terms = models.TextField(_l("What else did you agree on?"), max_length=1200, blank=True, default="")
    my_name = models.CharField(_l("Your name"), max_length=200)
    my_father = models.CharField(_l("Father's or husband's name"), max_length=200, blank=True, default="")
    my_address = models.CharField(_l("Address"), max_length=250, blank=True, default="")
    my_nid = models.CharField(_l("NID number"), max_length=30, blank=True, default="")
    my_phone = models.CharField(_l("Phone"), max_length=20, blank=True, default="")
    their_name = models.CharField(_l("Their name"), max_length=200)
    their_father = models.CharField(_l("Father's or husband's name"), max_length=200, blank=True, default="")
    their_address = models.CharField(_l("Address"), max_length=250, blank=True, default="")
    their_nid = models.CharField(_l("NID number"), max_length=30, blank=True, default="")
    their_phone = models.CharField(_l("Phone"), max_length=20, blank=True, default="")
    witness1 = models.CharField(_l("First witness"), max_length=200, blank=True, default="")
    witness2 = models.CharField(_l("Second witness"), max_length=200, blank=True, default="")
    lang = models.CharField(_l("The paper is in"), max_length=2, choices=LANGS, default="bn")
    stamp = models.BooleanField(_l("I'll print it on stamp paper"), default=False)
    file = models.FileField(_l("Photo of the signed paper"), upload_to=personal_receipt_path, blank=True, validators=RECEIPT_VALIDATORS)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["-date", "-pk"]

    def __str__(self):
        return f"{self.their_name} ৳{self.amount}"


def model_of(kind):
    """The table of one kind of person's papers ("creditor", "debtor")."""
    from django.apps import apps

    name = {"creditor": "creditors.CreditorPaper", "debtor": "debtors.DebtorPaper"}.get(kind)
    if name is None:
        raise Http404
    return apps.get_model(name)


# ── What it says ────────────────────────────────────────────────────────────

@dataclass
class Party:
    role: str
    name: str
    lines: list                  # [(what, value or "")]


@dataclass
class Content:
    title: str
    date: str
    amount: str
    words: str
    lender: Party
    borrower: Party
    says: str
    terms: list                  # [("1.", text)]
    witnesses: list              # [name or ""]
    signs: str                   # "Signature or thumbprint"
    labels: dict


def content(paper, kind):
    """What the paper says, in its own language. `kind`: "creditor" (they lent you) or "debtor" (you lent them)."""
    from . import inwords, numerals
    from .templatetags.ui import money

    with translation.override(paper.lang):
        bn = paper.lang == "bn"
        fig = numerals.bangla if bn else str
        day = lambda d: fig(date_format(d, "j F Y"))
        cash = lambda a: fig(money(a))
        say = lambda text, **typed: str(text) % typed                  # (figures are turned before what was typed goes in)
        what = {"father": _("Father's or husband's name"), "address": _("Address"), "nid": _("NID number"), "phone": _("Phone")}
        party = lambda side, role: Party(str(role), getattr(paper, f"{side}_name"), [(str(label), getattr(paper, f"{side}_{f}")) for f, label in what.items()])
        me_lender = kind == "debtor"
        lender, borrower = party("my" if me_lender else "their", _("Who gives the money")), party("their" if me_lender else "my", _("Who takes the money"))
        about = {"b": borrower.name, "l": lender.name, "a": cash(paper.amount), "w": inwords.taka(paper.amount, paper.lang), "d": day(paper.date), "p": paper.purpose}
        says = say(_("I, %(b)s, took a loan of %(a)s (%(w)s) from %(l)s on %(d)s, for %(p)s. I agree to what is written below."), **about) if paper.purpose else \
            say(_("I, %(b)s, took a loan of %(a)s (%(w)s) from %(l)s on %(d)s. I agree to what is written below."), **about)
        terms = []
        if paper.back == paper.PARTS and paper.part:
            values = {"a": cash(paper.part), "d": day(paper.first or paper.date)}
            terms.append(say(_("I will pay back %(a)s every week, from %(d)s, until all of it is paid.") if paper.often == "week" else
                             _("I will pay back %(a)s every month, from %(d)s, until all of it is paid."), **values))
        elif paper.back == paper.DAY and paper.due:
            terms.append(say(_("I will pay back all of it by %(d)s."), d=day(paper.due)))
        else:
            terms.append(str(_("I will pay back all of it when the lender asks for it.")))
        terms.append(say(_("Interest or profit: %(i)s."), i=paper.interest.rstrip(".।")) if paper.interest else str(_("No interest or profit is taken on this money.")))
        terms.append(str(_("Each payment is written down with its date, and both of us keep a copy.")))
        terms += [t for line in paper.terms.splitlines() if (t := " ".join(line.split()))]
        terms.append(str(_("We both read this paper, understood it, and signed it of our own free will. Each of us keeps one copy.")))
        terms = [(fig(f"{n}."), t) for n, t in enumerate(terms, 1)]
        return Content(str(_("Loan agreement")), day(paper.date), cash(paper.amount), inwords.taka(paper.amount, paper.lang), lender, borrower, says, terms,
                       [paper.witness1, paper.witness2], str(_("Signature or thumbprint")),
                       {"date": str(_("Date")), "amount": str(_("Amount")), "terms": str(_("What we agreed on")), "name": str(_("Name")),
                        "witness": [str(_("First witness")), str(_("Second witness"))], "address": str(_("Address")), "phone": str(_("Phone"))})


# ── The PDF ─────────────────────────────────────────────────────────────────

def pdf(paper, kind):
    return bytes(_smallest(paper, kind).output())


def _smallest(paper, kind):
    c = content(paper, kind)
    for size, tight in SIZES:
        doc = _draw(c, size, paper.stamp, tight)
        if doc.pages_count == 1:
            break
    return doc


def _draw(c, k, stamp, tight=0):
    from .exports import FONTS, INK, LINE, MUTED
    from .pdfbase import PDF

    doc = PDF(orientation="P", unit="mm", format="A4")
    doc.set_title(c.title)
    doc.set_creator("FinTrack")
    for family, style, name in (("Body", "", "NotoSans-Regular"), ("Body", "B", "NotoSans-Bold"), ("Bangla", "", "NotoSansBengali-Regular"), ("Bangla", "B", "NotoSansBengali-Bold")):
        doc.add_font(family, style, str(FONTS / f"{name}.ttf"))
    doc.set_fallback_fonts(["Bangla"], exact_match=False)
    doc.set_text_shaping(True)
    doc.set_margins(18, 15, 18)
    doc.set_auto_page_break(True, margin=12)
    doc.add_page()
    if stamp:
        doc.set_y(STAMP_TOP)
    left, width = doc.l_margin, doc.w - doc.l_margin - doc.r_margin
    gap = 8
    half = (width - gap) / 2

    def font(size, bold=False, ink=INK):
        doc.set_font("Body", "B" if bold else "", size * k)
        doc.set_text_color(*ink)

    def dots(x, y, w):
        doc.set_draw_color(*MUTED)
        doc.set_line_width(0.2)
        doc.set_dash_pattern(dash=0.4, gap=0.9)
        doc.line(x, y, x + w, y)
        doc.set_dash_pattern()

    def pair(x, w, label, value):
        """"Phone: 017…", or a dotted line to write on. The next line's height comes back."""
        y = doc.get_y()
        font(8.5, ink=MUTED)
        head = f"{label}: "
        lw = doc.get_string_width(head) + 1
        doc.set_xy(x, y)
        doc.cell(lw, 6 * k, head)
        if value:
            font(10)
            doc.set_xy(x + lw, y)
            doc.multi_cell(w - lw, 5.4 * k, value, align="L", new_x="LEFT", new_y="NEXT")
        else:
            dots(x + lw + 1, y + 5 * k, w - lw - 1)
        return max(doc.get_y(), y + 6.6 * k)

    # the title, the day
    font(17, True)
    doc.multi_cell(width, 9 * k, c.title, align="C", new_x="LMARGIN", new_y="NEXT")
    font(9.5, ink=MUTED)
    doc.cell(width, 5.5 * k, f"{c.labels['date']}: {c.date}", align="C", new_x="LMARGIN", new_y="NEXT")
    doc.ln(3 * k)

    # who
    top, bottom = doc.get_y(), 0
    for i, p in enumerate((c.lender, c.borrower)):
        x = left + i * (half + gap)
        doc.set_xy(x, top)
        font(9, True, MUTED)
        doc.cell(half, 5 * k, p.role, new_x="LEFT", new_y="NEXT")
        doc.set_draw_color(*LINE)
        doc.set_line_width(0.3)
        doc.line(x, doc.get_y() + .5, x + half, doc.get_y() + .5)
        doc.set_xy(x, doc.get_y() + 1.5)
        font(11.5, True)
        doc.multi_cell(half, 6 * k, p.name, align="L", new_x="LEFT", new_y="NEXT")
        for label, value in p.lines:
            doc.set_y(pair(x, half, label, value))
        bottom = max(bottom, doc.get_y())
    doc.set_xy(left, bottom + 3 * k)

    # how much
    y, inner = doc.get_y(), width - 10
    font(10)
    lines = doc.multi_cell(inner, 5.4 * k, c.words, align="C", dry_run=True, output="LINES")
    high = (13 + 5.4 * len(lines)) * k
    doc.set_draw_color(*INK)
    doc.set_line_width(0.35)
    doc.rect(left, y, width, high, round_corners=True, corner_radius=2)
    doc.set_xy(left, y + 2 * k)
    font(17, True)
    doc.cell(width, 8 * k, c.amount, align="C")
    doc.set_xy(left + 5, y + 10.5 * k)
    font(10)
    doc.multi_cell(inner, 5.4 * k, c.words, align="C")
    doc.set_xy(left, y + high + 4 * k)

    # what was agreed
    font(11)
    doc.multi_cell(width, 6.4 * k, c.says, align="L", new_x="LMARGIN", new_y="NEXT")
    doc.ln(2.5 * k)
    font(9.5, True, MUTED)
    doc.cell(width, 6 * k, c.labels["terms"], new_x="LMARGIN", new_y="NEXT")
    for number, text in c.terms:
        font(10.5)
        y = doc.get_y()
        doc.set_x(left)
        doc.cell(8, 6 * k, number)
        doc.set_xy(left + 8, y)
        doc.multi_cell(width - 8, 6 * k, text, align="L", new_x="LMARGIN", new_y="NEXT")
        doc.ln(.8 * k)

    # the names under it: at the foot of the page when there's room
    sign, own, more = (12, 13, 26) if tight else (17, 20, 34)        # room to sign, for a witness to sign, down to the witnesses
    need = (more + own + 32) * k
    y = doc.get_y() + 3 * k
    if y + need < doc.h - 14:
        y = min(max(y, doc.h - 14 - need), y + 18)
    elif y + need > doc.h - 11:
        doc.add_page()
        y = doc.get_y()
    for i, p in enumerate((c.lender, c.borrower)):
        x = left + i * (half + gap)
        dots(x, y + sign * k, half)
        doc.set_xy(x, y + (sign + 1) * k)
        font(10, True)
        doc.cell(half, 5.4 * k, _fit(doc, p.name, half), align="C", new_x="LEFT", new_y="NEXT")
        font(8.5, ink=MUTED)
        doc.cell(half, 4.6 * k, f"{p.role} · {c.signs}", align="C")
    y += more * k
    for i, name in enumerate(c.witnesses):
        x = left + i * (half + gap)
        doc.set_xy(x, y)
        font(9, True, MUTED)
        doc.cell(half, 5 * k, c.labels["witness"][i], new_x="LEFT", new_y="NEXT")
        dots(x, y + own * k, half)
        doc.set_xy(x, y + (own + 1) * k)
        font(8.5, ink=MUTED)
        doc.cell(half, 4.6 * k, c.signs, align="C")
        doc.set_y(y + (own + 8 - 2 * tight) * k)
        doc.set_y(pair(x, half, c.labels["name"], _fit(doc, name, half - 20)))
        doc.set_y(pair(x, half, c.labels["address"], ""))
        pair(x, half, c.labels["phone"], "")
    return doc


def _fit(doc, text, width):
    while text and doc.get_string_width(text) > width:
        text = text[:-2].rstrip() + "…" if len(text) > 2 else ""
    return text


# ── The form ────────────────────────────────────────────────────────────────

def ideas():
    """Lines people often add, in both languages: tapped, one goes into the terms."""
    out = []
    for lang, _name in LANGS:
        with translation.override(lang):
            out.append((lang, [str(t) for t in (
                _("If I can't pay on the day, I will say so before it, and we will agree on another day together."),
                _("I can pay it back earlier, all of it or a part."),
                _("If something happens to me, my family will pay back what is left."),
                _("As security I leave: "),
            )]))
    return out


def _text(**attrs):
    return forms.TextInput(attrs={"class": "form-input", **attrs})


def _day():
    return forms.DateInput(attrs={"class": "form-input datepicker", "placeholder": _l("Select Date")})


SIDE_ATTRS = {"nid": {"inputmode": "numeric"}, "phone": {"type": "tel", "inputmode": "tel"}}


class PaperForm(forms.ModelForm):
    class Meta:
        fields = ["lang", "amount", "date", "purpose", "back", "due", "part", "often", "first", "interest", "terms",
                  *(f"my_{f}" for f in SIDE), *(f"their_{f}" for f in SIDE), "witness1", "witness2", "stamp"]
        widgets = {
            "amount": forms.NumberInput(attrs={"class": "form-input"}), "date": _day(),
            "purpose": _text(placeholder=_l("e.g. the shop, treatment, building a house")),
            "due": _day(), "first": _day(),
            "part": forms.NumberInput(attrs={"class": "form-input", "placeholder": "0.00"}), "often": forms.Select(attrs={"class": "form-input"}),
            "interest": _text(placeholder=_l("Empty: none is taken")),
            "terms": forms.Textarea(attrs={"class": "form-input", "rows": 3, "x-ref": "terms"}),
            **{f"my_{f}": _text(**SIDE_ATTRS.get(f, {})) for f in SIDE}, **{f"their_{f}": _text(**SIDE_ATTRS.get(f, {})) for f in SIDE}, "witness1": _text(), "witness2": _text(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        f = self.fields
        f["lang"].choices, f["lang"].seg = LANGS, "lang"
        f["back"].choices, f["back"].seg = LoanPaper.BACK, "back"
        f["due"].show_when = "back === 'day'"
        for name in ("part", "often", "first"):
            f[name].show_when = "back === 'parts'"
        f["part"].taka = True
        for name in ("due", "part", "first"):
            f[name].hide_optional = True
        f["terms"].help_text = _("One on each line.")
        f["stamp"].help_text = _("The top of the page is left empty, where stamp paper has its print.")
        back, lang = self["back"].value(), self["lang"].value()
        self.alpine = "{ back: '%s', lang: '%s' }" % (back if back in dict(LoanPaper.BACK) else LoanPaper.DAY, lang if lang in dict(LANGS) else "bn")

    def group(self, *names):
        return [self[n] for n in names]

    @property
    def money(self):
        return self.group("lang", "amount", "date", "purpose", "back", "due", "part", "often", "first", "interest", "terms")

    @property
    def mine(self):
        return self.group(*(f"my_{f}" for f in SIDE))

    @property
    def theirs(self):
        return self.group(*(f"their_{f}" for f in SIDE))

    @property
    def last(self):
        return self.group("witness1", "witness2", "stamp")

    def clean(self):
        data = super().clean()
        back, given = data.get("back"), data.get("date")
        if back == LoanPaper.DAY:
            if not data.get("due") and "due" not in self.errors:
                self.add_error("due", _("By which day? If there's none, choose “When asked”."))
            elif given and data.get("due") and data["due"] < given:
                self.add_error("due", _("That's before the money was given."))
        if back == LoanPaper.PARTS:
            if not data.get("part") and "part" not in self.errors:
                self.add_error("part", _("How much each time?"))
            elif data.get("part") and data.get("amount") and data["part"] > data["amount"]:
                self.add_error("part", _("That's more than the loan."))
            if not data.get("first") and "first" not in self.errors:
                self.add_error("first", _("From which day?"))
        return data


def _start(user, kind, person):
    """What's known already: the money between you, their page, and your own details from your last paper."""
    side = {"creditor": "BORROW", "debtor": "LEND"}[kind]
    last = person.transactions.filter(transaction_type=side).order_by("-date", "-created_at").first()
    lang = getattr(person, "language", "") or translation.get_language()[:2]
    lang = lang if lang in dict(LANGS) else "en"
    out = {"lang": lang, "amount": max(person.remaining, Decimal(0)) or None, "date": last.date if last else timezone.localdate(),
           "their_name": person.name_bn if lang == "bn" and person.name_bn else person.name, "their_phone": person.phone,
           "my_name": user.get_full_name() or user.username, "my_phone": user.profile.phone if hasattr(user, "profile") else ""}
    if person.due_date and person.due_date >= out["date"]:
        out["due"] = person.due_date
    plan = getattr(person, "plan", None)
    if plan is not None and plan.frequency in ("monthly", "weekly"):
        out.update(back=LoanPaper.PARTS, part=plan.amount, often="week" if plan.frequency == "weekly" else "month", first=plan.start_date)
    mine = max((p for k in ("creditor", "debtor") if (p := model_of(k).objects.filter(person__user=user).order_by("-updated_at").first())), key=lambda p: p.updated_at, default=None)
    if mine:
        out.update({f"my_{f}": v for f in SIDE if (v := getattr(mine, f"my_{f}"))})
    before = person.papers.order_by("-updated_at").first()
    if before:
        out.update({f"their_{f}": v for f in SIDE if (v := getattr(before, f"their_{f}"))})
    return out


# ── The pages ───────────────────────────────────────────────────────────────

def _page_of(kind, person):
    return reverse(f"{kind}_detail", args=[person.pk])


def _one(request, kind, pk):
    return get_object_or_404(model_of(kind).objects.select_related("person"), pk=pk, person__user=request.user)


def _form(request, kind, person, paper=None):
    Form = forms.modelform_factory(model_of(kind), form=PaperForm)
    form = Form(request.POST or None, instance=paper, initial=None if paper else _start(request.user, kind, person))
    if request.method == "POST" and form.is_valid():
        row = form.save(commit=False)
        if (len(row.terms) > 300 or row.terms.count("\n") > 6) and _smallest(row, kind).pages_count > 1:
            form.add_error("terms", _("That's more than one page can hold. Write it shorter."))
        else:
            row.person = person
            row.save()
            messages.success(request, _("The paper is ready. Read it once, then print it and sign it together."))
            return redirect("loan_paper", kind, row.pk)
    return render(request, "core/loan_paper_form.html", {"form": form, "person": person, "kind": kind, "paper": paper, "ideas": ideas(),
                                                         "back": reverse("loan_paper", args=[kind, paper.pk]) if paper else _page_of(kind, person)})


@login_required
def new_view(request, kind, pk):
    from .promises import KINDS

    model_of(kind)                                      # (404 for any other kind)
    return _form(request, kind, get_object_or_404(KINDS[kind].model, pk=pk, user=request.user))


@login_required
def edit_view(request, kind, pk):
    paper = _one(request, kind, pk)
    return _form(request, kind, paper.person, paper)


@login_required
def paper_view(request, kind, pk):
    """The paper as it will be printed, and the photo of it once it's signed."""
    paper = _one(request, kind, pk)
    c = content(paper, kind)
    return render(request, "core/loan_paper.html", {"paper": paper, "c": c, "parties": (c.lender, c.borrower), "witnesses": list(zip(c.labels["witness"], c.witnesses)),
                                                    "person": paper.person, "kind": kind, "back": _page_of(kind, paper.person)})


@login_required
def pdf_view(request, kind, pk):
    paper = _one(request, kind, pk)
    name = slugify(paper.person.name) or str(paper.pk)
    response = HttpResponse(pdf(paper, kind), content_type="application/pdf")
    response["Content-Disposition"] = f'{"attachment" if request.GET.get("save") else "inline"}; filename="loan-paper-{name}.pdf"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
@require_POST
def photo_view(request, kind, pk):
    """The signed paper's photo: put, or taken away."""
    paper = _one(request, kind, pk)
    here = redirect("loan_paper", kind, pk)
    if request.POST.get("clear"):
        paper.file = ""
        paper.save(update_fields=["file", "updated_at"])
        messages.success(request, _("The photo is taken away."))
        return here
    Form = forms.modelform_factory(model_of(kind), fields=["file"])
    form = Form(request.POST, request.FILES, instance=paper)
    if not request.FILES.get("file") or not form.is_valid():
        messages.error(request, " ".join(form.errors.get("file", [])) or _("Choose a photo first."))
        return here
    form.save()
    messages.success(request, _("The signed paper is kept."))
    return here


@login_required
@require_POST
def delete_view(request, kind, pk):
    from apps.trash.undo import delete_with_undo

    paper = _one(request, kind, pk)
    back = _page_of(kind, paper.person)
    delete_with_undo(request, paper, _("Paper deleted."), label=str(paper), back_url=back)
    return redirect(back)
