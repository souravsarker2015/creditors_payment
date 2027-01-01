"""The "If something happens" sheet: one paper for the family with who to call, the banks, where the papers are and what to
do first. Made to be printed and kept at home, so it works when nobody can open the phone.

  * The owner writes people, banks, papers and things to do (SheetLine), and picks what FinTrack adds by itself (OWN): the
    banks and accounts, who owes them, whom they owe, what is paid every month. Amounts only if they ask for them: paper
    grows old, and others may see it.
  * Never a PIN, a password or a full card number: `no_secrets` stops them from being written, and account numbers that look
    like a card's are cut to the last four digits.
  * In the language of the people who will read it (SafetySheet.language), whatever the app is in.
  * `mark` remembers what was on the last printed one, so the page can say when it's time to print it again.
  * Once a year (ServerSettings.sheet_check_months) it asks if all of it is still right, even if nothing changed: a phone
    number grows old by itself (check_due, notifications/sources.sheet).
  * A bank or a paper can have photos (SheetPhoto). Only the owner sees them: never printed, never on anyone else's page.
  * A trusted person (trusted.py) sees what's written here on their page, if the owner ticked it.
"""
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy

from .models import SafetySheet, SheetKind, SheetLine, SheetPhoto

MOST = 60                     # lines one person can write
MOST_PHOTOS = 6               # of one paper
WITH_PHOTOS = (SheetKind.BANK, SheetKind.PAPER)
OWN = [
    ("banks", gettext_lazy("My banks, cards and accounts"), gettext_lazy("Names, customer care numbers and account numbers. Never a full card number.")),
    ("owed", gettext_lazy("Who owes me money"), gettext_lazy("With their phone numbers.")),
    ("owe", gettext_lazy("Who I owe money"), gettext_lazy("With their phone numbers.")),
    ("bills", gettext_lazy("What I pay regularly"), gettext_lazy("Rent, school, internet… from your regular spending.")),
]
ICONS = {SheetKind.CALL: "phone", SheetKind.TODO: "check", SheetKind.BANK: "bank", SheetKind.PAPER: "folder", "owed": "arrow-down", "owe": "arrow-up", "bills": "repeat"}
# One tap fills the name in: what most families would look for.
IDEAS = {
    SheetKind.CALL: [gettext_lazy("My wife"), gettext_lazy("My husband"), gettext_lazy("My brother"), gettext_lazy("My sister"), gettext_lazy("My office"), gettext_lazy("A lawyer"), gettext_lazy("My doctor")],
    SheetKind.TODO: [gettext_lazy("Tell the banks"), gettext_lazy("Block my cards"), gettext_lazy("Pay the house rent"), gettext_lazy("Tell my office"), gettext_lazy("Keep my phone number on")],
    SheetKind.BANK: [gettext_lazy("Fixed deposit (FDR)"), gettext_lazy("DPS"), gettext_lazy("Sanchayapatra"), gettext_lazy("Life insurance"), gettext_lazy("Bank locker"), gettext_lazy("Provident fund")],
    SheetKind.PAPER: [gettext_lazy("National ID card"), gettext_lazy("Land papers"), gettext_lazy("Cheque books"), gettext_lazy("Passport"), gettext_lazy("Tax papers"), gettext_lazy("Marriage paper"), gettext_lazy("Vehicle papers")],
}
ORDER = [SheetKind.CALL, SheetKind.TODO, SheetKind.BANK, SheetKind.PAPER]


# ── Nothing secret on paper ─────────────────────────────────────────────────

_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){14,15}\d(?!\d)")
_SECRET = re.compile(r"(?i)(?:\b(?:pin|password|passcode|cvv|otp)\b|পিন|পাসওয়ার্ড|পাসওয়ার্ড|সিভিভি)\s*(?:number|no\.?|নম্বর|code|কোড)?\s*(?:is|হলো|হচ্ছে)?\s*[:=\-–]?\s*(?=\S*\d)\S{3,}")


def _is_card(digits):
    """15 or 16 digits that a card could have: the first digit, and the check digit at the end."""
    if len(digits) not in (15, 16) or digits[0] not in "3456":
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _plain(text):
    return "".join(str(int(c)) if c.isdecimal() else c for c in text)          # ১২৩ → 123


def has_card(text):
    return any(_is_card(re.sub(r"\D", "", m.group())) for m in _CARD.finditer(_plain(text)))


def no_secrets(text):
    """Stops a full card number, or a PIN or password with its value. "The PIN is with my wife" is fine."""
    if has_card(text or ""):
        raise ValidationError(_("This looks like a full card number. Write only the bank's name and the last 4 digits."))
    if _SECRET.search(_plain(text or "")):
        raise ValidationError(_("This looks like a PIN or a password. Leave it out: others may see this."))


def _number(text):
    """An account number for the paper; one that is a card's, only its last four digits."""
    return "•••• " + re.sub(r"\D", "", text)[-4:] if has_card(text) else text


# ── What's on it ────────────────────────────────────────────────────────────

@dataclass
class Line:
    name: str
    detail: str = ""
    phone: str = ""
    amount: Decimal | None = None
    own: SheetLine | None = None           # written by hand: it can be changed on the page


@dataclass
class Section:
    key: str
    title: str
    lines: list = field(default_factory=list)

    @property
    def icon(self):
        return ICONS[self.key]


def of(user):
    """This person's sheet; not saved before they change something. A new one: everything FinTrack can add, no amounts."""
    row = SafetySheet.objects.filter(user=user).first()
    return row or SafetySheet(user=user, shows=[key for key, _name, _text in OWN], language=getattr(getattr(user, "profile", None), "language", "bn"))


def _day(n):
    return _("day %(n)s of the month") % {"n": n}


def _banks(user, today, amounts):
    from apps.cards.models import Card
    from apps.cards.services import states
    from apps.wallets.models import WalletKind
    from apps.wallets.services import holding

    owed = {st.card.pk: st.owed for st in states(user, today)} if amounts else {}
    out, by_bank = [], {}
    for c in Card.objects.filter(user=user, is_active=True, closed_on=None).select_related("bank").order_by("bank__name", "name"):
        by_bank.setdefault(c.bank, []).append(c)
    for bank, cards in by_bank.items():
        said = []
        for c in cards:
            words = _("Credit card %(name)s, pay by %(day)s") % {"name": f"{c.name} {c.masked}".strip(), "day": _day(c.due_day)}
            if owed.get(c.pk, 0) > 0:
                words += ", " + _("%(amount)s owed") % {"amount": _money(owed[c.pk])}
            said.append(words)
        out.append(Line(bank.name if bank else _("Other cards"), "; ".join(said), bank.hotline if bank else ""))
    for w in holding(user):
        if w.kind != WalletKind.CASH:
            out.append(Line(w.name, " · ".join(p for p in (w.get_kind_display(), _number(w.number)) if p), amount=w.balance if amounts else None))
    return out


def _people(user, today, amounts, key):
    from . import trusted

    part = (trusted._owed if key == "owed" else trusted._owe)(user, today)
    return [Line(r.name, r.note, r.phone, r.amount if amounts else None) for r in part.rows]


def _bills(user, amounts):
    from apps.expense.models import RecurringExpense, RecurringFrequency

    out = []
    for r in RecurringExpense.objects.filter(user=user, is_active=True).select_related("category").order_by("next_run_date", "pk"):
        name = (r.note.strip().split("\n")[0] or (r.category.name if r.category_id else _("Regular payment")))[:100]
        when = str(r.get_frequency_display())
        if r.frequency == RecurringFrequency.MONTHLY:
            when += ", " + _day((r.start_date or r.next_run_date).day)
        out.append(Line(name, when, amount=r.amount if amounts else None))
    return out


def _helpers(user):
    from . import trusted

    if not trusted.on():
        return []
    return [Line(t.name, _("My trusted person in FinTrack. The link is in their email.")) for t in user.trusted_people.all()]


def sections(user, sheet, *, everything=True, helpers=True, photos=False):
    """The parts of the paper, in the language that's on. everything=False: without who owes whom and what is paid."""
    today, amounts = timezone.localdate(), sheet.amounts and everything
    lines = {}
    for r in user.sheet_lines.prefetch_related("photos") if photos else user.sheet_lines.all():
        lines.setdefault(r.kind, []).append(Line(r.name, r.detail, r.phone, own=r))
    out = []
    for kind in ORDER:
        rows = lines.get(kind, [])
        if kind == SheetKind.CALL and helpers:
            rows = rows + _helpers(user)
        if kind == SheetKind.BANK and "banks" in sheet.shows:
            rows = _banks(user, today, amounts) + rows
        out.append(Section(kind, str(SheetKind(kind).label), rows))
    if everything:
        if "owed" in sheet.shows:
            out.append(Section("owed", _("Who owes me money"), _people(user, today, amounts, "owed")))
        if "owe" in sheet.shows:
            out.append(Section("owe", _("Who I owe money"), _people(user, today, amounts, "owe")))
        if "bills" in sheet.shows:
            out.append(Section("bills", _("What I pay regularly"), _bills(user, amounts)))
    return out


def written(user):
    """[(key, title, lines)] with something in it, for a trusted person's page: no amounts, and nobody's debts."""
    return [(s.key, s.title, s.lines) for s in sections(user, of(user), everything=False, helpers=False) if s.lines]


def words(user):
    return SafetySheet.objects.filter(user=user).values_list("note", flat=True).first() or ""


def mark(parts, sheet):
    """What's on the paper as one short text, without amounts: they change every day."""
    said = [sheet.language, sheet.note, sheet.amounts, [[s.key, [[x.name, x.detail if not sheet.amounts else "", x.phone] for x in s.lines]] for s in parts]]
    return hashlib.sha256(json.dumps(said, ensure_ascii=False).encode()).hexdigest()


def add_place(user, kind):
    return (SheetLine.objects.filter(user=user, kind=kind).order_by("-place").values_list("place", flat=True).first() or 0) + 1


def up(line):
    """One place higher in its part. The order is written again from scratch, so old gaps don't matter."""
    rows = list(SheetLine.objects.filter(user=line.user, kind=line.kind))
    at = next(i for i, r in enumerate(rows) if r.pk == line.pk)
    if at:
        rows[at - 1], rows[at] = rows[at], rows[at - 1]
    for i, r in enumerate(rows, 1):
        if r.place != i:
            SheetLine.objects.filter(pk=r.pk).update(place=i)


def looked_at(user, sheet):
    """When someone last had all of it before them: printed, said to be right, changed or written on."""
    last = SheetLine.objects.filter(user=user).order_by("-created_at").values_list("created_at", flat=True).first()
    if last is None and not sheet.printed_at:
        return None                    # nothing of their own on it, and never printed: nothing to ask about
    return max(m for m in (last, sheet.printed_at, sheet.checked_at, sheet.updated_at if sheet.pk else None) if m)


def check_due(user, sheet, months=None, now=None):
    """Since when nobody has looked at it, when that's too long ago (ServerSettings.sheet_check_months). Else None."""
    from .models import ServerSettings

    months = ServerSettings.current().sheet_check_months if months is None else months
    looked = looked_at(user, sheet) if months else None
    if looked is None:
        return None
    return looked if looked <= (now or timezone.now()) - timedelta(days=round(months * 30.44)) else None


def still_right(user):
    """"Yes, it's all still right": asked again next year."""
    sheet = of(user)
    if sheet.pk is None:
        sheet, _made = SafetySheet.objects.get_or_create(user=user, defaults={"shows": sheet.shows, "language": sheet.language})
    SafetySheet.objects.filter(pk=sheet.pk).update(checked_at=timezone.now())


def add_photos(line, files):
    """Photos chosen for a bank or a paper. Returns (how many were added, what was wrong)."""
    room, added, wrong = MOST_PHOTOS - line.photos.count(), 0, []
    for f in files:
        if added >= room:
            wrong.append(_("%(n)s photos at most for one paper.") % {"n": MOST_PHOTOS})
            break
        photo = SheetPhoto(line=line, file=f)
        try:
            photo.full_clean(exclude=["line"])
        except ValidationError as e:
            wrong.append(f"{f.name}: {' '.join(e.messages)}")
            continue
        photo.save()
        added += 1
    return added, wrong


def _money(value):
    from apps.core.templatetags.ui import money

    return money(value)


# ── The paper ───────────────────────────────────────────────────────────────

def _pdf():
    from apps.core.exports import FONTS, MUTED

    from apps.core.pdfbase import PDF

    class Paper(PDF):
        foot = ""

        def footer(self):
            self.set_y(-13)
            say(self, 8, color=MUTED)
            self.cell(0, 5, self.foot, align="L")
            self.set_x(self.l_margin)
            self.cell(0, 5, f"{self.page_no()}/{{nb}}", align="R")

    pdf = Paper(orientation="P", unit="mm", format="A4")
    pdf.add_font("Body", "", str(FONTS / "NotoSans-Regular.ttf"))
    pdf.add_font("Body", "B", str(FONTS / "NotoSans-Bold.ttf"))
    pdf.add_font("Bangla", "", str(FONTS / "NotoSansBengali-Regular.ttf"))
    pdf.add_font("Bangla", "B", str(FONTS / "NotoSansBengali-Bold.ttf"))
    pdf.set_fallback_fonts(["Bangla"], exact_match=False)
    pdf.set_text_shaping(True)
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(True, margin=18)
    pdf.alias_nb_pages()
    return pdf


def say(pdf, size, bold=False, color=None):
    """The font before every piece of text: fpdf forgets that Bangla left another font set (see cards/letter.py)."""
    from apps.core.exports import INK

    pdf.set_font("Bangla", "B" if bold else "", size)
    pdf.set_font("Body", "B" if bold else "", size)
    pdf.set_text_color(*(color or INK))


def as_pdf(user, sheet):
    """The paper, in its own language. Returns (the PDF's bytes, its mark)."""
    from apps.core.exports import ACCENT, LINE, MUTED

    from . import trusted

    with translation.override(sheet.language):
        parts = sections(user, sheet)
        pdf = _pdf()
        today = date_format(timezone.localdate(), "j F Y")
        pdf.foot = _("Made on %(day)s with FinTrack. No PIN, password or full card number is on this paper.") % {"day": today}
        pdf.set_title(_("If something happens to me"))
        pdf.set_creator("FinTrack")
        pdf.add_page()
        width = pdf.epw

        def text(value, size, h, w=width, **kw):
            say(pdf, size, **kw)
            pdf.multi_cell(w, h, str(value), align="L", new_x="LMARGIN", new_y="NEXT")

        def room(need):
            if pdf.get_y() + need > pdf.h - pdf.b_margin:
                pdf.add_page()

        text(_("If something happens to me"), 21, 10, bold=True)
        text(f"{trusted.owner_name(user)} · {today}", 11, 6, color=MUTED)
        pdf.ln(1)
        text(_("Keep this with the family's papers, and tell one person you trust where it is."), 10, 5.4, color=MUTED)
        if sheet.note.strip():
            pdf.ln(3)
            for line in sheet.note.replace("\r\n", "\n").split("\n"):
                text(line, 11.5, 6.4) if line.strip() else pdf.ln(3)
        for s in parts:
            if not s.lines:
                continue
            room(28)
            pdf.ln(5)
            text(s.title, 13, 7, bold=True, color=ACCENT)
            pdf.set_draw_color(*ACCENT)
            pdf.set_line_width(0.4)
            pdf.line(pdf.l_margin, pdf.get_y() + 0.6, pdf.l_margin + width, pdf.get_y() + 0.6)
            pdf.ln(2.2)
            for x in s.lines:
                side = [v for v in (x.phone, _money(x.amount) if x.amount is not None else "") if v]
                room(16 if x.detail or len(side) > 1 else 10)
                y, page = pdf.get_y(), pdf.page
                for i, v in enumerate(side):
                    say(pdf, 11.5, bold=True)
                    pdf.set_xy(pdf.l_margin + width - 52, y + i * 6)
                    pdf.cell(52, 6, str(v), align="R")
                pdf.set_xy(pdf.l_margin, y)
                text(x.name, 11.5, 6, width - (56 if side else 0), bold=True)
                if x.detail:
                    text(x.detail, 10.5, 5.4, width - (56 if side else 0), color=MUTED)
                if pdf.page == page:
                    pdf.set_y(max(pdf.get_y(), y + 6 * len(side)))
                pdf.set_draw_color(*LINE)
                pdf.set_line_width(0.2)
                pdf.line(pdf.l_margin, pdf.get_y() + 1.2, pdf.l_margin + width, pdf.get_y() + 1.2)
                pdf.ln(2.8)
        free = int((pdf.h - pdf.b_margin - pdf.get_y() - 14) // 9)         # fewer lines rather than a second page for them alone
        if free < 2:
            pdf.add_page()
            free = 4
        pdf.ln(5)
        text(_("Written by hand later"), 13, 7, bold=True, color=ACCENT)
        pdf.set_draw_color(*LINE)
        pdf.set_line_width(0.3)
        for _n in range(min(free, 4)):
            pdf.ln(9)
            pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + width, pdf.get_y())
        return bytes(pdf.output()), mark(parts, sheet)


def respond(user, inline=False):
    """The PDF to the browser, and what was on it remembered."""
    sheet = of(user)
    data, said = as_pdf(user, sheet)
    now = timezone.now()
    if sheet.pk is None:
        sheet, _made = SafetySheet.objects.get_or_create(user=user, defaults={"shows": sheet.shows, "language": sheet.language})
    SafetySheet.objects.filter(pk=sheet.pk).update(printed_at=now, printed_mark=said)
    out = HttpResponse(data, content_type="application/pdf")
    out["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="if-something-happens.pdf"'
    out["Cache-Control"] = "private, no-store"
    return out


def changed(user, sheet):
    """Is something on it different from the last printed one?"""
    if not sheet.printed_at:
        return False
    with translation.override(sheet.language):
        return mark(sections(user, sheet), sheet) != sheet.printed_mark
