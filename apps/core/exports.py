"""Downloads of a list: the same rows as a spreadsheet (Excel .xlsx) or a PDF report to print or send.

A list page builds one Report — the title, what it was filtered by, the columns and rows, and the totals — and asks
for it in the format the person picked (respond()). Every format carries the totals row and the filters, so a
download always says what it adds up to and what it shows.

  Excel: a styled sheet — title, filters, a header row that stays in view, real numbers and dates (so it sums and
         sorts), lakh grouping like the app (৳12,34,567.00), a totals row; prints landscape, one page wide.
  PDF:   A4 landscape — a header with who it's for and when, summary boxes, the table (its header again on every
         page, late ones in red), the totals, page numbers. Bangla is shaped properly (Noto fonts, HarfBuzz).

Notes with coloured parts (apps/core/colornote.py) keep their colours in both: rich text in Excel, coloured words in
the PDF. A signature block (who prepared it, a second person to sign) can close the PDF and the sheet — the person
fills it in from the Download menu (signature_from()).

A report that says which kind it is (`look`) is dressed the way the person set that kind up — their own title, text on top and
at the bottom, columns, paper, colour (apps/core/filelook.py). `Style` is all of that; the plain one is the app's own look.

The file is in the language that's on while it's made: the Download menu says which (?file_lang=bn|en), and FileLanguageMiddleware turns it
on for that one request. In Bangla its figures are in Bangla digits too (Report.speak, numerals.py); in the Excel sheet they stay real
numbers and only look so, with a number format.
"""
import io
from copy import copy
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from django.http import HttpResponse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import slugify
from django.utils.translation import get_language, gettext as _

from . import colornote, numerals

FONTS = Path(__file__).resolve().parent / "fonts"
ACCENT, INK, MUTED, LINE, GOLD = (15, 92, 80), (27, 30, 26), (110, 116, 106), (216, 212, 196), (169, 121, 31)
ZEBRA, WHITE = (248, 247, 242), (255, 255, 255)
TONES = {"critical": (176, 58, 46), "warn": (154, 102, 8), "good": (46, 125, 79), "muted": (138, 144, 134)}
# Lakh grouping, as the app writes amounts: ৳12,34,567.00 (Excel has no built-in for it).
XLSX_MONEY = '[>=10000000]"৳"##\\,##\\,##\\,##0.00;[>=100000]"৳"##\\,##\\,##0.00;"৳"#,##0.00'
XLSX_DATE = "dd mmm yyyy"
# In a Bangla file: 0845 is Bangla (Bangladesh), for the months' names; the 5 before it, Bangla digits. The cells stay numbers and dates.
XLSX_BN, XLSX_BN_LATIN = "[$-5000845]", "[$-845]"


# Inside the PDF a coloured part of a note is wrapped in two private-use characters, so only note cells are coloured
# (a name someone typed with "[[red]]" in it stays as typed).
CN_OPEN, CN_CLOSE = "\ue000", "\ue001"


@dataclass
class Col:
    label: str
    kind: str = "text"        # text | money | date | pct | int | note (text with coloured parts)
    width: float = 1.0        # share of the page (PDF) — Excel widths follow from it
    tone: bool = False        # this column shows the row's tone (late in red…); none marked → the last column
    only: str = ""            # "" both | "xlsx" | "pdf" — e.g. the Bangla name in its own Excel column, under the name in the PDF
    key: str = ""             # its name in a person's own setup of the file (filelook.py): turned off, moved, renamed


@dataclass
class Signature:
    name: str = ""            # who prepared it (printed under the line)
    title: str = ""           # their role, e.g. "Owner"
    second: str = ""          # a second person to sign, e.g. "Received by" — empty: only one line
    dated: bool = True        # a "Date" under each line


@dataclass
class Style:
    """What a person can change about a file (filelook.dress fills it in)."""
    accent: tuple = ACCENT
    upright: bool = False
    paper: str = "A4"
    table: str = ""           # the letters in the table: "small" | "" | "large"
    text: str = ""            # the letters of the two texts below
    top: str = ""             # above the figures and the table; may have coloured parts
    top_side: str = "left"
    bottom: str = ""          # under the table (above the place to sign)
    bottom_side: str = "left"
    foot: str = ""            # the small line on every page; empty: the app's own
    hidden: frozenset = frozenset()      # "mark" | "who" | "made" | "filters" | "summary" | "note"

    @property
    def tint(self):
        """The totals row: the colour, very light."""
        return (226, 239, 233) if self.accent == ACCENT else tuple(round(v * 0.12 + 255 * 0.88) for v in self.accent)


@dataclass
class Report:
    title: str
    filename: str                                   # without the extension
    columns: list
    rows: list                                      # [[value per column]]
    totals: list = None                             # [value per column] or None; text in the first one ("Total")
    subtitle: str = ""
    filters: list = field(default_factory=list)     # ["Unpaid", "Category: Family"…]; None: no such line
    summary: list = field(default_factory=list)     # [(label, value text, tone)] boxes on top of the PDF
    tones: list = field(default_factory=list)       # per row: None | "critical" | "warn" | "good" | "muted" | "head" (a bold line that starts a part)
    prepared_for: str = ""
    note: str = ""                                  # a line under the table (what was left out…)
    note_kind: str = "text"                         # "note": the line has coloured parts (a person's note)
    signature: Signature = None                     # a block to sign at the end, or None
    look: str = ""                                  # which kind of file it is (filelook.KINDS): the person's own setup of it is put on
    words: dict = field(default_factory=dict)       # what {total}, {name}… stand for in the person's own texts
    style: Style = field(default_factory=Style)
    typed: list = field(default_factory=list)       # what somebody typed that stands in its texts (names, phones, a search): never changed
    lang: str = ""                                  # "bn" | "en", once speak() was called
    digits: str = ""                                # "bn": its figures are in Bangla digits

    def speak(self, latin=False):
        """The file in the language that's on now, its figures too (`latin`: a Bangla file with 1 2 3 all the same). Once, before the
        person's own texts are put on: those stay as they typed them."""
        if self.lang:
            return self
        self.lang = "bn" if (get_language() or "").startswith("bn") else "en"
        self.digits = "bn" if self.lang == "bn" and not latin else ""
        self.columns = [replace(c, label=str(c.label)) for c in self.columns]
        self.title, self.subtitle = self.say(self.title), self.say(self.subtitle)
        self.filters = [self.say(x) for x in self.filters] if self.filters is not None else None
        self.summary = [(self.say(label), self.say(value), tone) for label, value, tone in self.summary]
        self.note = str(self.note) if self.note_kind == "note" else self.say(self.note)
        self.words = {k: v if k in ("person", "phone", "name", "card") else self.say(v) for k, v in self.words.items()}
        if self.totals and isinstance(self.totals[0], str):
            self.totals = [self.say(self.totals[0]), *self.totals[1:]]
        if self.digits:
            self.rows = [[self.say(v) if isinstance(v, numerals.Said) else v for v in row] for row in self.rows]
        return self

    def say(self, text):
        """Words of the app's own, with the file's digits."""
        return numerals.bangla(text, [*self.typed, self.prepared_for]) if self.digits else str(text)

    def number_format(self, kind):
        """How Excel shows an amount, a day, a share or a count."""
        plain = {"money": XLSX_MONEY, "date": XLSX_DATE, "pct": "0%", "int": "#,##0"}[kind]
        if self.lang != "bn" or not self.digits and kind != "date":
            return plain
        mark = XLSX_BN if self.digits else XLSX_BN_LATIN
        return ";".join(part[:part.index("]") + 1] + mark + part[part.index("]") + 1:] if part.startswith("[>") else mark + part for part in plain.split(";"))

    def view(self, fmt):
        """(columns, rows, totals, tones) for one format: the columns marked only for the other one left out."""
        keep = [i for i, c in enumerate(self.columns) if c.only in ("", fmt)]
        pick = lambda values: [values[i] for i in keep] if values is not None else None  # noqa: E731
        return [self.columns[i] for i in keep], [pick(r) for r in self.rows], pick(self.totals), self.tones

    def tone_index(self, columns):
        for i, c in enumerate(columns):
            if c.tone:
                return i
        return len(columns) - 1

    @property
    def made_at(self):
        return timezone.localtime()

    def stamp(self):
        return self.say(date_format(self.made_at, "j M Y, H:i"))

    def heads(self):
        """[who it's for, when it was made], without the ones the person left out."""
        return [x for key, x in (("who", self.prepared_for and _("Prepared for %(who)s") % {"who": self.prepared_for}),
                                 ("made", _("Made %(when)s") % {"when": self.stamp()})) if x and key not in self.style.hidden]

    def foot(self):
        if self.style.foot:
            return self.style.foot
        return " · ".join(["FinTrack", str(self.title), *([] if "made" in self.style.hidden else [self.stamp()])])

    def filter_line(self):
        if self.filters is None:                                 # nothing to pick from (a slip)
            return ""
        return _("Showing: %(what)s") % {"what": " · ".join(self.filters)} if self.filters else _("Showing: everything")


def _name(report, ext):
    base = slugify(report.filename, allow_unicode=False) or "report"
    base += "-bangla" if report.digits else ""               # the two languages side by side in one folder
    return f"{base}-{timezone.localdate():%Y-%m-%d}.{ext}"


def _attachment(response, report, ext):
    response["Content-Disposition"] = f'attachment; filename="{_name(report, ext)}"'
    response["Cache-Control"] = "no-store"
    return response


def _text(value, kind, digits=""):
    """A value as the app writes it (the PDF and the preview); `digits` "bn": in Bangla digits."""
    from apps.core.templatetags.ui import bd_number, money

    if value is None or value == "":
        return ""
    if kind in ("money", "date", "pct", "int"):
        said = (money(value) if kind == "money" else f"{int(value)}%" if kind == "pct" else bd_number(value, 0) if kind == "int" else
                date_format(value, "j M Y") if isinstance(value, (date, datetime)) else str(value))
        return numerals.bangla(said) if digits else str(said)
    text = str(value).replace(CN_OPEN, "").replace(CN_CLOSE, "")
    if kind == "note":
        return "".join(f"{CN_OPEN}{p.fg or ''}|{p.bg or ''}|{'b' * p.b}{'i' * p.i}{'u' * p.u}{CN_CLOSE}{p.text}{CN_OPEN}/{CN_CLOSE}"
                       if p.styled else p.text
                       for p in colornote.parse(text))
    return text


def signature_from(request, default_name=""):
    """The signature block the person asked for in the Download menu (?sign=1&sign_name=…), or None."""
    get = request.GET
    if get.get("sign") != "1":
        return None
    clean = lambda key, n=80: " ".join((get.get(key) or "").split())[:n]  # noqa: E731
    return Signature(name=clean("sign_name") or default_name, title=clean("sign_title"), second=clean("sign_second"),
                     dated=get.get("sign_date") == "1")


# ── Excel ───────────────────────────────────────────────────────────────────

def _lines(text, chars):
    """How many lines a wrapped cell takes (to give the row its height — Excel won't on its own for rich text)."""
    import math

    return sum(max(1, math.ceil(len(line) / max(chars, 1))) for line in str(text).split("\n"))


def _xlsx_widths(cols, rows):
    """Each column as wide as what's in it (within limits): dates and amounts never show ####, notes get room."""
    fixed = {"money": 15, "date": 13, "pct": 9, "int": 6}
    widths = []
    for i, col in enumerate(cols):
        if col.kind in fixed:
            widths.append(max(fixed[col.kind], min(18, len(str(col.label)) + 3)))
            continue
        longest = max([len(line) for r in rows if r[i] not in (None, "")
                       for line in colornote.plain(str(r[i])).split("\n")] + [len(str(col.label))])
        widths.append(min(50 if col.kind == "note" else 34, max(10, longest + 2)))
    return widths


def as_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.cell.rich_text import CellRichText, TextBlock
    from openpyxl.cell.text import InlineFont
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    cols, rows, totals, tones = report.view("xlsx")
    style, hidden = report.style, report.style.hidden
    accent, points = style.accent, {"small": 9, "": 11, "large": 13}[style.table]
    wb = Workbook()
    ws = wb.active
    ws.title = (report.title or "Sheet")[:31].translate({ord(ch): None for ch in "[]:*?/\\"}) or "Sheet"
    ws.sheet_view.showGridLines = False
    n = len(cols)
    hex_ = lambda rgb: "%02X%02X%02X" % rgb  # noqa: E731
    clean = lambda v: ILLEGAL_CHARACTERS_RE.sub("", str(v))  # noqa: E731
    widths = [w * points / 11 if points > 11 else w for w in _xlsx_widths(cols, rows)]
    tone_at = report.tone_index(cols)
    thin = Side(style="thin", color=hex_(LINE))
    top_left = Alignment(vertical="top", wrap_text=True)

    def note_fill(value):
        back = colornote.main_back(str(value or ""))
        return PatternFill("solid", fgColor=hex_(colornote.back_rgb(back))) if back else None

    def put(r, c, value, kind="text", **style):
        cell = ws.cell(row=r, column=c)
        if kind == "note" and value not in (None, ""):
            parts = colornote.parse(clean(value))
            if any(p.styled for p in parts):
                # Excel colours and styles the words; it can't highlight only some of them: the cell takes the main
                # highlight (note_fill), and words on another highlight are made bold so they still stand out
                # every piece names the cell's font: a piece with only a colour would fall back to another typeface
                base = style.get("font") or Font()
                face = dict(rFont=base.name or "Calibri", sz=base.sz or 11, i=bool(base.i))
                plain_color = base.color.rgb if base.color is not None and isinstance(base.color.rgb, str) else None
                main = colornote.main_back(clean(value))
                face.pop("i")
                cell.value = CellRichText([
                    TextBlock(InlineFont(color=hex_(colornote.rgb(p.fg)) if p.fg else plain_color, b=p.b or bool(base.b) or bool(p.bg and p.bg != main),
                                         i=p.i or bool(base.i), u="single" if p.u else None, **face), p.text)
                    for p in parts])
            else:
                cell.value = colornote.plain(clean(value))
                cell.data_type = "s"
        elif kind in ("text", "note") or isinstance(value, str):
            cell.value = clean(value) if value not in (None, "") else None
            if cell.value is not None:
                cell.data_type = "s"               # never a formula, whatever it starts with
        elif kind == "money":
            cell.value = float(value) if value is not None else None
            cell.number_format = report.number_format("money")
        elif kind == "date":
            cell.value = value
            cell.number_format = report.number_format("date")
        elif kind == "pct":
            cell.value = (float(value) / 100) if value is not None else None
            cell.number_format = report.number_format("pct")
        else:
            cell.value = value
            cell.number_format = report.number_format("int")
        for k, v in style.items():
            setattr(cell, k, v)
        return cell

    # the heading: title, what it is, who it's for and when, what it shows
    put(1, 1, report.title, font=Font(bold=True, size=18, color=hex_(accent)))
    ws.row_dimensions[1].height = 28
    line2 = " · ".join(str(x) for x in (report.subtitle, *report.heads()) if x)
    put(2, 1, line2, font=Font(size=10, color=hex_(MUTED)))
    if "filters" not in hidden and report.filter_line():
        put(3, 1, report.filter_line(), font=Font(size=10, italic=True, color=hex_(MUTED)))
    r = 4

    def own_text(at, text, side):
        """The person's own words over the whole width, in their colours."""
        size = {"small": 9, "": 11, "large": 14}[style.text]
        put(at, 1, text, "note", font=Font(size=size, color=hex_(INK)))
        if back := note_fill(text):
            for c in range(1, n + 1):
                ws.cell(row=at, column=c).fill = back
        if n > 1:
            ws.merge_cells(start_row=at, start_column=1, end_row=at, end_column=n)
        ws.cell(row=at, column=1).alignment = Alignment(horizontal=side, vertical="top", wrap_text=True)
        lines = _lines(colornote.plain(text), (sum(widths) - 3) * 11 / size)
        ws.row_dimensions[at].height = min(400, size * 1.4 * lines + 4)
        return lines

    top_lines = 0
    if style.top:
        top_lines = own_text(r, style.top, style.top_side)
        r += 1

    # the summary boxes, as on top of the PDF: a small label over a big number
    if report.summary and "summary" not in hidden and n < len(report.summary):      # few columns: one under the other
        for label, value, tone in report.summary:
            r += 1
            put(r, 1, f"{label}: {value}", font=Font(size=11, bold=True, color=hex_(TONES.get(tone, accent))))
        r += 2
    elif report.summary and "summary" not in hidden:
        r += 1
        span = max(1, n // len(report.summary))
        box_fill = PatternFill("solid", fgColor="F7F6F0")
        for i, (label, value, tone) in enumerate(report.summary):
            c1 = 1 + i * span
            if c1 > n:
                break
            c2 = min(n, c1 + span - 1)
            color = hex_(TONES.get(tone, accent))
            edge = Side(style="thick", color=color)
            put(r, c1, str(label).upper(), font=Font(size=8, bold=True, color=hex_(MUTED)), fill=box_fill,
                border=Border(left=edge), alignment=Alignment(vertical="bottom", indent=1))
            put(r + 1, c1, str(value), font=Font(size=14, bold=True, color=color), fill=box_fill,
                border=Border(left=edge), alignment=Alignment(vertical="top", indent=1))
            for c in range(c1 + 1, c2 + 1):
                ws.cell(row=r, column=c).fill = box_fill
                ws.cell(row=r + 1, column=c).fill = box_fill
            if c2 > c1:
                ws.merge_cells(start_row=r, start_column=c1, end_row=r, end_column=c2)
                ws.merge_cells(start_row=r + 1, start_column=c1, end_row=r + 1, end_column=c2)
        ws.row_dimensions[r].height = 18
        ws.row_dimensions[r + 1].height = 26
        r += 3

    head = r
    for c, col in enumerate(cols, 1):
        put(head, c, col.label, font=Font(bold=True, color="FFFFFF"), fill=PatternFill("solid", fgColor=hex_(accent)),
            alignment=Alignment(horizontal="right" if col.kind in ("money", "pct", "int") else "left", vertical="center", wrap_text=True),
            border=Border(bottom=Side(style="medium", color=hex_(accent))))
    ws.row_dimensions[head].height = 24
    zebra = PatternFill("solid", fgColor="F6F4EC")
    wraps = [i for i, c in enumerate(cols) if c.kind in ("note", "text")]
    for i, row in enumerate(rows):
        r += 1
        tone = tones[i] if i < len(tones) else None
        height = 1
        for c, (value, col) in enumerate(zip(row, cols), 1):
            cell = put(r, c, value, col.kind, border=Border(bottom=thin), alignment=top_left if col.kind in ("note", "text") else Alignment(vertical="top"))
            if tone == "head":
                cell.fill = PatternFill("solid", fgColor=hex_(style.tint))
            elif i % 2:
                cell.fill = zebra
            if col.kind == "note" and (back := note_fill(value)):
                cell.fill = back                    # the note's highlight, over the stripe
            if tone in TONES and c - 1 == tone_at:          # the status column carries the colour
                cell.font = Font(bold=True, size=points, color=hex_(TONES[tone]))
            elif tone == "head" or points != 11:
                cell.font = Font(size=points, bold=tone == "head")
            if c - 1 in wraps and value not in (None, ""):
                height = max(height, _lines(colornote.plain(str(value)), widths[c - 1] - 2))
        if height > 1:
            ws.row_dimensions[r].height = min(400, 15 * height * points / 11 + 3)
    if totals:
        r += 1
        for c, (value, col) in enumerate(zip(totals, cols), 1):
            put(r, c, value, col.kind if c > 1 and col.kind != "note" else "text", font=Font(bold=True, size=points), fill=PatternFill("solid", fgColor=hex_(style.tint)),
                border=Border(top=Side(style="medium", color=hex_(accent)), bottom=Side(style="medium", color=hex_(accent))))
        span = _label_span(totals)
        if span > 1:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=span)
        ws.row_dimensions[r].height = 20
    last_row = r
    if report.note and "note" not in hidden:
        r += 2
        cell = put(r, 1, report.note, report.note_kind, font=Font(size=10, italic=report.note_kind != "note", color=hex_(MUTED)))
        if report.note_kind == "note" and (back := note_fill(report.note)):
            cell.fill = back
        if "\n" in report.note or len(report.note) > 120 or cell.fill.fill_type:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=n)
            ws.cell(row=r, column=1).alignment = Alignment(wrap_text=True, vertical="top")
            ws.row_dimensions[r].height = min(400, 15 * _lines(colornote.plain(report.note), sum(widths) - 4) + 3)
    if style.bottom:
        r += 2
        own_text(r, style.bottom, style.bottom_side)
    if report.signature:
        r = _xlsx_signature(ws, put, report.signature, r + 3, n, hex_, Font, Border, Side)

    for line in ws.iter_rows():                # a font with no name shows in another typeface in some apps
        for cell in line:
            if cell.has_style and cell.font.name is None:
                font = copy(cell.font)
                font.name = "Calibri"
                cell.font = font
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    if top_lines <= 4:                         # a long text on top would fill a phone's screen, and the rows couldn't be reached
        ws.freeze_panes = ws.cell(row=head + 1, column=1)
    if rows:
        ws.auto_filter.ref = f"A{head}:{get_column_letter(n)}{head + len(rows)}"
    ws.print_title_rows = f"{head}:{head}"
    ws.print_area = f"A1:{get_column_letter(n)}{max(r, last_row)}"
    ws.page_setup.orientation = "portrait" if style.upright else "landscape"
    ws.page_setup.paperSize = {"Letter": ws.PAPERSIZE_LETTER, "Legal": ws.PAPERSIZE_LEGAL}.get(style.paper, ws.PAPERSIZE_A4)
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.page_margins.top, ws.page_margins.bottom = 0.5, 0.6
    ws.oddFooter.left.text = (style.foot or f"FinTrack · {report.title}").replace("&", "&&")
    ws.oddFooter.left.size = 8
    ws.oddFooter.right.text = _("Page %(n)s of %(total)s") % {"n": "&P", "total": "&N"}
    ws.oddFooter.right.size = 8
    ws.print_options.horizontalCentered = True
    wb.properties.title = report.title
    wb.properties.creator = "FinTrack"

    buf = io.BytesIO()
    wb.save(buf)
    response = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return _attachment(response, report, "xlsx")


def _xlsx_signature(ws, put, sign, r, n, hex_, Font, Border, Side):
    """Lines to sign at the bottom of the sheet: who prepared it on the left, a second person on the right."""
    span = max(2, min(4, n // 3))
    blocks = [(1, _("Prepared by"), sign.name, sign.title)]
    if sign.second:
        blocks.append((max(span + 2, n - span + 1), sign.second, "", ""))
    line = Side(style="medium", color=hex_(INK))
    for c1, label, name, title in blocks:
        put(r, c1, label, font=Font(size=9, bold=True, color=hex_(MUTED)))
        ws.row_dimensions[r + 1].height = 34                    # room to sign
        for c in range(c1, c1 + span):
            ws.cell(row=r + 1, column=c).border = Border(bottom=line)
        put(r + 2, c1, name or _("Name"), font=Font(size=10, bold=bool(name), color=hex_(INK if name else MUTED)))
        if title:
            put(r + 3, c1, title, font=Font(size=9, color=hex_(MUTED)))
        if sign.dated:
            put(r + 4, c1, _("Date") + ": ____________", font=Font(size=9, color=hex_(MUTED)))
    return r + 4


# ── PDF ─────────────────────────────────────────────────────────────────────

def _pdf_class():
    from .pdfbase import PDF

    class ReportPDF(PDF):
        report = None

        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._cn_backs = {}                 # id(graphics state) → (state, highlight RGB): the highlighted words

        def _parse_chars(self, text, markdown, **kw):
            """The coloured parts of a note (CN_OPEN "fg|bg" CN_CLOSE … CN_OPEN / CN_CLOSE): the words in their colour,
            and each highlighted piece remembered (by its graphics state, which line wrapping keeps) to paint behind it."""
            if CN_OPEN not in text:
                yield from super()._parse_chars(text, markdown, **kw)
                return
            from fpdf.drawing import DeviceRGB

            saved, saved_fill, fg, bg, flags = self.text_color, self.fill_color, None, None, ""
            for piece in text.split(CN_OPEN):
                if CN_CLOSE in piece:
                    tag, piece = piece.split(CN_CLOSE, 1)
                    fg, bg, flags = (tag.split("|") + ["", ""])[:3]
                    fg = fg if fg in colornote.COLORS else None
                    bg = bg if bg in colornote.BACKS else None
                if not piece:
                    continue
                self.text_color = DeviceRGB(*(v / 255 for v in colornote.rgb(fg))) if fg else saved
                # the piece's state also carries its highlight, so fpdf doesn't merge it into the plain words around it
                # (the state's fill colour isn't used for text; nothing is drawn with it — it's put back below)
                self.fill_color = DeviceRGB(*(v / 255 for v in colornote.back_rgb(bg))) if bg else saved_fill
                start = ("b" in flags or "B" in self.font_style, "i" in flags or "I" in self.font_style, False,
                         "u" in flags or bool(self.underline))
                for frag in super()._parse_chars(piece, markdown, _initial_emphasis=start):
                    key = frag.font_family + frag.font_style            # bold / italic: their own font file
                    if frag.font_style and key in self.fonts and frag.graphics_state.current_font is not self.fonts[key]:
                        frag.font = self.fonts[key]
                    if bg:
                        self._cn_backs[id(frag.graphics_state)] = (frag.graphics_state, colornote.back_rgb(bg))
                    yield frag
            self.text_color, self.fill_color = saved, saved_fill

        def _render_styled_text_line(self, text_line, h=None, border=0, new_x=None, new_y=None, fill=False, link="",
                                     center=False, padding=None, prevent_font_change=False):
            """Paints the highlights behind a line's highlighted words, then the line as usual."""
            kw = dict(h=h, border=border, fill=fill, link=link, center=center, padding=padding,
                      prevent_font_change=prevent_font_change)
            kw.update({k: v for k, v in (("new_x", new_x), ("new_y", new_y)) if v is not None})
            frags = text_line.fragments or []
            if self._cn_backs and any(id(f.graphics_state) in self._cn_backs for f in frags):
                self._cn_paint(text_line, h, padding, center)
            return super()._render_styled_text_line(text_line, **kw)

        def _cn_paint(self, text_line, h, padding, center):
            from fpdf.enums import Align

            frags = text_line.get_ordered_fragments()
            size = max(f.font_size for f in frags)
            h = size if h is None else h
            self._perform_page_break_if_need_be(h)        # the same break the line would make, so the paint goes with it
            left_m = self.c_margin if not padding or padding.left == 0 else 0
            right_m = self.c_margin if not padding or padding.right == 0 else 0
            widths = [f.get_width(initial_cs=i != 0) for i, f in enumerate(frags)]
            text_w = text_line.text_width or sum(widths)
            w = text_line.max_width
            if w is None:
                w = text_w + left_m + right_m
            elif w == 0:
                w = self.w - self.r_margin - self.x
            x0 = self.x
            if center:
                x0 = self.l_margin + (self.epw - w) / 2
            elif text_line.align == Align.X:
                x0 -= w / 2
            if text_line.align == Align.R:
                dx = w - left_m - text_w
            elif text_line.align in (Align.C, Align.X):
                dx = (w - text_w) / 2
            else:
                dx = left_m
            spacing = 0
            if text_line.align == Align.J and text_line.number_of_spaces:
                spacing = (w - left_m - right_m - text_w) / text_line.number_of_spaces
            baseline = self.y + 0.5 * h + 0.3 * size
            x = x0 + dx
            k = self.k
            for f, fw in zip(frags, widths):
                fw += spacing * f.characters.count(" ")
                hit = self._cn_backs.get(id(f.graphics_state))
                if hit and fw > 0:
                    r, g, b = (v / 255 for v in hit[1])
                    top, bottom = baseline - 0.95 * f.font_size, baseline + 0.3 * f.font_size
                    self._out(f"q {r:.3f} {g:.3f} {b:.3f} rg {(x - 0.3) * k:.2f} {(self.h - bottom) * k:.2f} "
                              f"{(fw + 0.6) * k:.2f} {(bottom - top) * k:.2f} re f Q")
                x += fw

        def footer(self):
            self.set_y(-11)
            self.set_font("Body", "", 7.5)
            self.set_text_color(*MUTED)
            self.cell(0, 5, self.report.foot(), align="L")
            if not self.report.digits:
                self.set_x(self.l_margin)
                self.cell(0, 5, _("Page %(n)s of %(total)s") % {"n": self.page_no(), "total": "{nb}"}, align="R")

        def number_pages(self):
            """The page numbers of a Bangla file, once it's known how many there are (fpdf can only put 1 2 3 in for the total itself)."""
            total = self.pages_count
            self.set_auto_page_break(False)
            for n in range(1, total + 1):
                self.page = n
                self.set_font("Body", "B", 9)                # (another one first: each page needs its own mention of the font)
                self.set_font("Body", "", 7.5)
                self.set_text_color(*MUTED)
                self.set_xy(self.l_margin, -11)
                self.cell(0, 5, self.report.say(_("Page %(n)s of %(total)s") % {"n": n, "total": total}), align="R")

    return ReportPDF


def as_pdf(report):
    from fpdf.enums import TableBordersLayout, TableCellFillMode
    from fpdf.fonts import FontFace

    style, hidden = report.style, report.style.hidden
    accent = style.accent
    pdf = _pdf_class()(orientation="P" if style.upright else "L", unit="mm", format=style.paper)
    pdf.report = report
    pdf.set_title(report.title)
    pdf.set_creator("FinTrack")
    pdf.set_author(report.prepared_for or "FinTrack")
    pdf.add_font("Body", "", str(FONTS / "NotoSans-Regular.ttf"))
    pdf.add_font("Body", "B", str(FONTS / "NotoSans-Bold.ttf"))
    pdf.add_font("Body", "I", str(FONTS / "NotoSans-Italic.ttf"))           # notes written in italics
    pdf.add_font("Body", "BI", str(FONTS / "NotoSans-BoldItalic.ttf"))
    pdf.add_font("Bangla", "", str(FONTS / "NotoSansBengali-Regular.ttf"))
    pdf.add_font("Bangla", "B", str(FONTS / "NotoSansBengali-Bold.ttf"))
    pdf.set_fallback_fonts(["Bangla"], exact_match=False)
    pdf.set_text_shaping(True)
    pdf.set_margins(14, 12, 14)
    pdf.set_auto_page_break(True, margin=16)
    pdf.alias_nb_pages()
    pdf.add_page()
    width = pdf.w - pdf.l_margin - pdf.r_margin

    # the header: the mark, the title, who it's for and when
    top = pdf.get_y()
    left = pdf.l_margin
    if "mark" not in hidden:
        pdf.set_fill_color(*GOLD)
        pdf.rect(left, top, 11, 11, style="F", round_corners=True, corner_radius=2.2)
        pdf.set_xy(left, top + 0.6)
        pdf.set_font("Bangla", "B", 15)
        pdf.set_text_color(34, 26, 6)
        pdf.cell(11, 10, "৳", align="C")
        left += 14
    right = report.heads()
    room = pdf.l_margin + width - left                                       # the title's share: what's on the right keeps its place
    if right:
        pdf.set_font("Body", "B", 8.5)
        room -= min(width * 0.45, max(pdf.get_string_width(str(x)) for x in right) + 6)
    pdf.set_xy(left, top - 0.5)
    pdf.set_font("Body", "B", 17)
    pdf.set_text_color(*INK)
    pdf.multi_cell(room, 8, str(report.title), align="L", new_x="LEFT", new_y="NEXT")
    pdf.set_xy(left, max(pdf.get_y() - 0.5, top + 7))
    if report.subtitle:
        pdf.set_font("Body", "", 8.5)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(room, 4.4, str(report.subtitle), align="L", new_x="LEFT", new_y="NEXT")
    below = pdf.get_y()
    for i, line in enumerate(right):
        pdf.set_xy(pdf.l_margin, top + 1 + i * 5)
        pdf.set_font("Body", "B" if i == 0 else "", 8.5)
        pdf.set_text_color(*(INK if i == 0 else MUTED))
        pdf.cell(width, 5, line, align="R")
    pdf.set_y(max(top + 14, below + 1.5))
    pdf.set_draw_color(*accent)
    pdf.set_line_width(0.6)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + width, pdf.get_y())
    pdf.ln(2.5)
    if "filters" not in hidden and report.filter_line():
        pdf.set_font("Body", "", 8)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(width, 4.5, report.filter_line())
        pdf.ln(2)

    def own_text(text, side):
        """The person's own words, in their colours."""
        size = {"small": 8.5, "": 10.5, "large": 13.5}[style.text]
        pdf.set_font("Body", "", size)
        pdf.set_text_color(*INK)
        pdf.multi_cell(width, size * 0.53, _text(text, "note"), align={"center": "C", "right": "R"}.get(side, "L"), new_x="LMARGIN", new_y="NEXT")

    if style.top:
        own_text(style.top, style.top_side)
        pdf.ln(3)

    # the summary boxes
    if report.summary and "summary" not in hidden:
        gap, y = 3, pdf.get_y()
        if y + 20 > pdf.h - pdf.b_margin:                                    # (after a long text on top)
            pdf.add_page()
            y = pdf.get_y()
        box = (width - gap * (len(report.summary) - 1)) / len(report.summary)
        for i, (label, value, tone) in enumerate(report.summary):
            x = pdf.l_margin + i * (box + gap)
            color = TONES.get(tone, accent)
            pdf.set_fill_color(247, 246, 240)
            pdf.set_draw_color(*LINE)
            pdf.set_line_width(0.2)
            pdf.rect(x, y, box, 16, style="DF", round_corners=True, corner_radius=2)
            pdf.set_fill_color(*color)
            pdf.rect(x, y + 2, 1.2, 12, style="F")
            pdf.set_xy(x + 4, y + 2)
            pdf.set_font("Body", "", 7.5)
            pdf.set_text_color(*MUTED)
            pdf.cell(box - 6, 4.5, str(label).upper())
            pdf.set_xy(x + 4, y + 7)
            size = 12.5
            pdf.set_font("Body", "B", size)
            while size > 7 and pdf.get_string_width(str(value)) > box - 7:        # narrow boxes on upright paper
                size -= 0.5
                pdf.set_font_size(size)
            pdf.set_text_color(*color)
            pdf.cell(box - 6, 7, str(value))
        pdf.set_y(y + 20)

    # the table
    cols, rows, totals, tones = report.view("pdf")
    tone_at = report.tone_index(cols)
    total_w = sum(c.width for c in cols) or 1
    widths = [c.width / total_w * width for c in cols]
    align = ["RIGHT" if c.kind in ("money", "pct", "int") else "LEFT" for c in cols]
    points = {"small": 6.5, "": 8, "large": 9.5}[style.table]
    head = FontFace(family="Body", emphasis="BOLD", color=(255, 255, 255), fill_color=accent, size_pt=points)
    pdf.set_font("Body", "", points)
    pdf.set_text_color(*INK)
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.15)
    if not rows:
        pdf.set_font("Body", "", 10)
        pdf.set_text_color(*MUTED)
        pdf.cell(width, 12, _("Nothing matches these filters."), align="C")
    else:
        side = 1.8 if len(cols) < 10 or not style.upright else 1
        widths = _whole_figures(pdf, cols, [*rows, *([totals] if totals else [])], widths, 2 * side + 0.6, report.digits)
        with pdf.table(col_widths=widths, text_align=align, headings_style=head, line_height=5.6 * points / 8, padding=(1.4 * points / 8, side),
                       borders_layout=TableBordersLayout.HORIZONTAL_LINES,
                       cell_fill_mode=TableCellFillMode.NONE, first_row_as_headings=True, repeat_headings=1) as table:
            row = table.row()
            for c in cols:
                row.cell(c.label)
            for i, values in enumerate(rows):
                tone = tones[i] if i < len(tones) else None
                row = table.row()
                starts = tone == "head"
                fill = style.tint if starts else ZEBRA if i % 2 else WHITE                 # every cell says its fill: fpdf would reuse the last one
                for j, (v, c) in enumerate(zip(values, cols)):
                    status = tone in TONES and j == tone_at
                    row.cell(_text(v, c.kind, report.digits), style=FontFace(color=TONES[tone] if status else INK, emphasis="BOLD" if status or starts else None,
                                                              fill_color=fill))
            if totals:
                bold = FontFace(emphasis="BOLD", fill_color=style.tint, color=INK)
                row = table.row()
                span = _label_span(totals)
                row.cell(_text(totals[0], "text"), style=bold, colspan=span, align="LEFT")
                for v, c in zip(totals[span:], cols[span:]):
                    row.cell(_text(v, "text" if c.kind == "note" else c.kind, report.digits), style=bold)
    if report.note and "note" not in hidden:
        pdf.ln(3)
        pdf.set_font("Body", "", 8)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(width, 4.5, _text(report.note, report.note_kind))
    if style.bottom:
        pdf.ln(4)
        own_text(style.bottom, style.bottom_side)
    if report.signature:
        _pdf_signature(pdf, report.signature, width)
    if report.digits:
        pdf.number_pages()

    response = HttpResponse(bytes(pdf.output()), content_type="application/pdf")
    return _attachment(response, report, "pdf")


def _whole_figures(pdf, cols, rows, widths, around, digits=""):
    """An amount, a date or a phone number is never broken over two lines, nor a word of a heading: the column takes what it needs from the
    ones that have more than they need, if they can spare it."""
    wide = lambda text: pdf.get_string_width(text) * 1.06 + around  # noqa: E731  (bold totals and headings are wider)
    heads = [max((wide(word) for word in str(c.label).split()), default=0) for c in cols]
    whole = {i for i, c in enumerate(cols) if c.kind in ("date", "money", "pct", "int") or c.key == "phone"}
    needs = [max(head, max((wide(_text(row[i], c.kind, digits)) for row in rows), default=0)) if i in whole else head
             for i, (c, head) in enumerate(zip(cols, heads))]
    short = sum(max(0, need - w) for need, w in zip(needs, widths))
    spare = {i: w - needs[i] for i, w in enumerate(widths) if w > needs[i]}
    if not short or short > sum(spare.values()) * 0.8:
        return widths
    take = short / sum(spare.values())
    return [w - spare[i] * take if i in spare else needs[i] for i, w in enumerate(widths)]


def _pdf_signature(pdf, sign, width):
    """Lines to sign under the table: who prepared it on the left, a second person on the right."""
    need = 36
    if pdf.get_y() + need > pdf.h - pdf.b_margin:
        pdf.add_page()
    pdf.ln(8)
    y = pdf.get_y()
    box = min(85, width / 2 - 10)
    blocks = [(pdf.l_margin, _("Prepared by"), sign.name, sign.title)]
    if sign.second:
        blocks.append((pdf.l_margin + width - box, sign.second, "", ""))
    for x, label, name, title in blocks:
        pdf.set_xy(x, y)
        pdf.set_font("Body", "B", 7.5)
        pdf.set_text_color(*MUTED)
        pdf.cell(box, 4.5, label.upper())
        pdf.set_draw_color(*INK)
        pdf.set_line_width(0.35)
        pdf.line(x, y + 19, x + box, y + 19)                     # sign above this line
        pdf.set_xy(x, y + 20.5)
        pdf.set_font("Body", "B" if name else "", 9)
        pdf.set_text_color(*(INK if name else MUTED))
        pdf.cell(box, 5, name or _("Name"))
        line = 0
        if title:
            line += 1
            pdf.set_xy(x, y + 20.5 + 4.6 * line)
            pdf.set_font("Body", "", 8)
            pdf.set_text_color(*MUTED)
            pdf.cell(box, 4.5, title)
        if sign.dated:
            line += 1
            pdf.set_xy(x, y + 20.5 + 4.6 * line)
            pdf.set_font("Body", "", 8)
            pdf.set_text_color(*MUTED)
            pdf.cell(box, 4.5, _("Date") + ": ________________")
    pdf.set_y(y + need)


def _label_span(totals):
    """How many cells the totals row's label may take: itself and the empty ones after it ("Total (6)" in the narrow
    # column would break over three lines)."""
    span = 1
    while span < len(totals) and totals[span] in ("", None):
        span += 1
    return span


FORMATS = {"xlsx": as_xlsx, "pdf": as_pdf}


def respond(report, fmt, request=None):
    """The report as the format asked for, in the language that's on; with the request, the signature block the person filled in (if any),
    and the way they set up this kind of file in that language."""
    if getattr(request, "only_report", False):               # filelook.sample: the page's report itself, not the file
        got = HttpResponse()
        got.report = report
        return got
    if request is not None and report.signature is None:
        report.signature = signature_from(request, report.prepared_for)
    if request is not None and report.look:
        from . import filelook

        filelook.dress(report, filelook.of(request.user, report.look))
    return FORMATS[fmt](report.speak())


def wanted(request):
    """The file asked for: "pdf", "xlsx" (an old ?export=csv bookmark too), or "" for the page itself."""
    fmt = request.GET.get("export", "")
    return "xlsx" if fmt == "csv" else fmt if fmt in FORMATS else ""


def query_pairs(request):
    """What the page shows (its filters), for every link of the Download menu (partials/download_menu.html)."""
    return [(k, v) for k in request.GET for v in request.GET.getlist(k) if v and k not in ("page", "export", "file_lang") and not k.startswith("sign")]


def money_total(values):
    return sum((Decimal(v or 0) for v in values), Decimal(0))
