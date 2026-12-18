"""Downloads of a list: the same rows as a spreadsheet (Excel .xlsx), a CSV file, or a PDF report to print or send.

A list page builds one Report — the title, what it was filtered by, the columns and rows, and the totals — and asks
for it in the format the person picked (respond()). Every format carries the totals row and the filters, so a
download always says what it adds up to and what it shows.

  Excel: a styled sheet — title, filters, a header row that stays in view, real numbers and dates (so it sums and
         sorts), lakh grouping like the app (৳12,34,567.00), a totals row; prints landscape, one page wide.
  CSV:   for other programs; a BOM so Excel reads Bangla, formula-safe (csvsafe), the totals as the last row.
  PDF:   A4 landscape — a header with who it's for and when, summary boxes, the table (its header again on every
         page, late ones in red), the totals, page numbers. Bangla is shaped properly (Noto fonts, HarfBuzz).
"""
import io
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from django.http import HttpResponse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.text import slugify
from django.utils.translation import gettext as _

FONTS = Path(__file__).resolve().parent / "fonts"
ACCENT, INK, MUTED, LINE, GOLD = (15, 92, 80), (27, 30, 26), (110, 116, 106), (216, 212, 196), (169, 121, 31)
ZEBRA, WHITE = (248, 247, 242), (255, 255, 255)
TONES = {"critical": (176, 58, 46), "warn": (154, 102, 8), "good": (46, 125, 79), "muted": (138, 144, 134)}
# Lakh grouping, as the app writes amounts: ৳12,34,567.00 (Excel has no built-in for it).
XLSX_MONEY = '[>=10000000]"৳"##\\,##\\,##\\,##0.00;[>=100000]"৳"##\\,##\\,##0.00;"৳"#,##0.00'
XLSX_DATE = "dd mmm yyyy"


@dataclass
class Col:
    label: str
    kind: str = "text"        # text | money | date | pct | int
    width: float = 1.0        # share of the page (PDF) — Excel widths follow from it


@dataclass
class Report:
    title: str
    filename: str                                   # without the extension
    columns: list
    rows: list                                      # [[value per column]]
    totals: list = None                             # [value per column] or None; text in the first one ("Total")
    subtitle: str = ""
    filters: list = field(default_factory=list)     # ["Unpaid", "Category: Family"…]
    summary: list = field(default_factory=list)     # [(label, value text, tone)] boxes on top of the PDF
    tones: list = field(default_factory=list)       # per row: None | "critical" | "warn" | "good" | "muted"
    prepared_for: str = ""
    note: str = ""                                  # a line under the table (what was left out…)

    @property
    def made_at(self):
        return timezone.localtime()

    def stamp(self):
        return date_format(self.made_at, "j M Y, H:i")

    def filter_line(self):
        return _("Showing: %(what)s") % {"what": " · ".join(self.filters)} if self.filters else _("Showing: everything")


def _name(report, ext):
    base = slugify(report.filename, allow_unicode=False) or "report"
    return f"{base}-{timezone.localdate():%Y-%m-%d}.{ext}"


def _attachment(response, report, ext):
    response["Content-Disposition"] = f'attachment; filename="{_name(report, ext)}"'
    response["Cache-Control"] = "no-store"
    return response


def _text(value, kind):
    """A value as the app writes it (PDF and CSV)."""
    from apps.core.templatetags.ui import bd_number, money

    if value is None or value == "":
        return ""
    if kind == "money":
        return money(value)
    if kind == "date":
        return date_format(value, "j M Y") if isinstance(value, (date, datetime)) else str(value)
    if kind == "pct":
        return f"{int(value)}%"
    if kind == "int":
        return bd_number(value, 0)
    return str(value)


# ── CSV ─────────────────────────────────────────────────────────────────────

def as_csv(report):
    from .csvsafe import safe_writer

    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response.write("﻿")                       # so Excel reads Bangla right
    writer = safe_writer(response)
    writer.writerow([c.label for c in report.columns])

    def plain(v, c):
        if v is None:
            return ""
        if c.kind == "date" and isinstance(v, (date, datetime)):
            return v.isoformat()
        if c.kind == "pct":
            return f"{int(v)}%"
        return v

    for row in report.rows:
        writer.writerow([plain(v, c) for v, c in zip(row, report.columns)])
    if report.totals:
        writer.writerow([plain(v, c) for v, c in zip(report.totals, report.columns)])
    return _attachment(response, report, "csv")


# ── Excel ───────────────────────────────────────────────────────────────────

def as_xlsx(report):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = (report.title or "Sheet")[:31].translate({ord(ch): None for ch in "[]:*?/\\"}) or "Sheet"
    n = len(report.columns)
    hex_ = lambda rgb: "%02X%02X%02X" % rgb  # noqa: E731

    def put(r, c, value, kind="text", **style):
        cell = ws.cell(row=r, column=c)
        if kind == "text" or isinstance(value, str):
            cell.value = ILLEGAL_CHARACTERS_RE.sub("", str(value)) if value not in (None, "") else None
            if cell.value is not None:
                cell.data_type = "s"               # never a formula, whatever it starts with
        elif kind == "money":
            cell.value = float(value) if value is not None else None
            cell.number_format = XLSX_MONEY
        elif kind == "date":
            cell.value = value
            cell.number_format = XLSX_DATE
        elif kind == "pct":
            cell.value = (float(value) / 100) if value is not None else None
            cell.number_format = "0%"
        else:
            cell.value = value
            cell.number_format = "#,##0"
        for k, v in style.items():
            setattr(cell, k, v)
        return cell

    put(1, 1, report.title, font=Font(bold=True, size=16, color=hex_(ACCENT)))
    line2 = " · ".join(x for x in (report.subtitle, report.prepared_for and _("Prepared for %(who)s") % {"who": report.prepared_for},
                                    _("Made %(when)s") % {"when": report.stamp()}) if x)
    put(2, 1, line2, font=Font(size=10, color=hex_(MUTED)))
    put(3, 1, report.filter_line(), font=Font(size=10, italic=True, color=hex_(MUTED)))
    head = 5
    thin = Side(style="thin", color=hex_(LINE))
    for c, col in enumerate(report.columns, 1):
        put(head, c, col.label, font=Font(bold=True, color="FFFFFF"), fill=PatternFill("solid", fgColor=hex_(ACCENT)),
            alignment=Alignment(horizontal="right" if col.kind in ("money", "pct", "int") else "left", vertical="center", wrap_text=True))
    ws.row_dimensions[head].height = 22
    zebra = PatternFill("solid", fgColor="F6F4EC")
    r = head
    for i, row in enumerate(report.rows):
        r += 1
        tone = report.tones[i] if i < len(report.tones) else None
        for c, (value, col) in enumerate(zip(row, report.columns), 1):
            cell = put(r, c, value, col.kind, border=Border(bottom=thin))
            if i % 2:
                cell.fill = zebra
            if tone and c == n:                    # the status column carries the colour
                cell.font = Font(bold=True, color=hex_(TONES.get(tone, INK)))
    if report.totals:
        r += 1
        for c, (value, col) in enumerate(zip(report.totals, report.columns), 1):
            put(r, c, value, col.kind if c > 1 else "text", font=Font(bold=True), fill=PatternFill("solid", fgColor="E2EFE9"),
                border=Border(top=Side(style="medium", color=hex_(ACCENT)), bottom=Side(style="medium", color=hex_(ACCENT))))
        span = _label_span(report.totals)
        if span > 1:
            ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=span)
    if report.note:
        put(r + 2, 1, report.note, font=Font(size=10, italic=True, color=hex_(MUTED)))

    total_w = sum(c.width for c in report.columns) or 1
    for c, col in enumerate(report.columns, 1):
        ws.column_dimensions[get_column_letter(c)].width = max(8, round(col.width / total_w * 150))
    ws.freeze_panes = ws.cell(row=head + 1, column=1)
    if report.rows:
        ws.auto_filter.ref = f"A{head}:{get_column_letter(n)}{head + len(report.rows)}"
    ws.print_title_rows = f"{head}:{head}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    wb.properties.title = report.title
    wb.properties.creator = "FinTrack"

    buf = io.BytesIO()
    wb.save(buf)
    response = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return _attachment(response, report, "xlsx")


# ── PDF ─────────────────────────────────────────────────────────────────────

def _pdf_class():
    from fpdf import FPDF

    class ReportPDF(FPDF):
        report = None

        def footer(self):
            self.set_y(-11)
            self.set_font("Body", "", 7.5)
            self.set_text_color(*MUTED)
            self.cell(0, 5, f"FinTrack · {self.report.title} · {self.report.stamp()}", align="L")
            self.set_x(self.l_margin)
            self.cell(0, 5, _("Page %(n)s of %(total)s") % {"n": self.page_no(), "total": "{nb}"}, align="R")

    return ReportPDF


def as_pdf(report):
    from fpdf.enums import TableBordersLayout, TableCellFillMode
    from fpdf.fonts import FontFace

    pdf = _pdf_class()(orientation="L", unit="mm", format="A4")
    pdf.report = report
    pdf.set_title(report.title)
    pdf.set_creator("FinTrack")
    pdf.set_author(report.prepared_for or "FinTrack")
    pdf.add_font("Body", "", str(FONTS / "NotoSans-Regular.ttf"))
    pdf.add_font("Body", "B", str(FONTS / "NotoSans-Bold.ttf"))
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
    pdf.set_fill_color(*GOLD)
    pdf.rect(pdf.l_margin, top, 11, 11, style="F", round_corners=True, corner_radius=2.2)
    pdf.set_xy(pdf.l_margin, top + 0.6)
    pdf.set_font("Bangla", "B", 15)
    pdf.set_text_color(34, 26, 6)
    pdf.cell(11, 10, "৳", align="C")
    pdf.set_xy(pdf.l_margin + 14, top - 0.5)
    pdf.set_font("Body", "B", 17)
    pdf.set_text_color(*INK)
    pdf.cell(width * 0.6, 8, report.title)
    pdf.set_xy(pdf.l_margin + 14, top + 7)
    pdf.set_font("Body", "", 8.5)
    pdf.set_text_color(*MUTED)
    pdf.cell(width * 0.6, 5, report.subtitle)
    right = [x for x in (report.prepared_for and _("Prepared for %(who)s") % {"who": report.prepared_for},
                         _("Made %(when)s") % {"when": report.stamp()}) if x]
    for i, line in enumerate(right):
        pdf.set_xy(pdf.l_margin, top + 1 + i * 5)
        pdf.set_font("Body", "B" if i == 0 else "", 8.5)
        pdf.set_text_color(*(INK if i == 0 else MUTED))
        pdf.cell(width, 5, line, align="R")
    pdf.set_y(top + 14)
    pdf.set_draw_color(*ACCENT)
    pdf.set_line_width(0.6)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + width, pdf.get_y())
    pdf.ln(2.5)
    pdf.set_font("Body", "", 8)
    pdf.set_text_color(*MUTED)
    pdf.multi_cell(width, 4.5, report.filter_line())
    pdf.ln(2)

    # the summary boxes
    if report.summary:
        gap, y = 3, pdf.get_y()
        box = (width - gap * (len(report.summary) - 1)) / len(report.summary)
        for i, (label, value, tone) in enumerate(report.summary):
            x = pdf.l_margin + i * (box + gap)
            color = TONES.get(tone, ACCENT)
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
            pdf.set_font("Body", "B", 12.5)
            pdf.set_text_color(*color)
            pdf.cell(box - 6, 7, str(value))
        pdf.set_y(y + 20)

    # the table
    cols = report.columns
    total_w = sum(c.width for c in cols) or 1
    widths = [c.width / total_w * width for c in cols]
    align = ["RIGHT" if c.kind in ("money", "pct", "int") else "LEFT" for c in cols]
    head = FontFace(family="Body", emphasis="BOLD", color=(255, 255, 255), fill_color=ACCENT, size_pt=8)
    pdf.set_font("Body", "", 8)
    pdf.set_text_color(*INK)
    pdf.set_draw_color(*LINE)
    pdf.set_line_width(0.15)
    if not report.rows:
        pdf.set_font("Body", "", 10)
        pdf.set_text_color(*MUTED)
        pdf.cell(width, 12, _("Nothing matches these filters."), align="C")
    else:
        with pdf.table(col_widths=widths, text_align=align, headings_style=head, line_height=5.6, padding=(1.4, 1.8),
                       borders_layout=TableBordersLayout.HORIZONTAL_LINES,
                       cell_fill_mode=TableCellFillMode.NONE, first_row_as_headings=True, repeat_headings=1) as table:
            row = table.row()
            for c in cols:
                row.cell(c.label)
            for i, values in enumerate(report.rows):
                tone = report.tones[i] if i < len(report.tones) else None
                row = table.row()
                fill = ZEBRA if i % 2 else WHITE                 # every cell says its fill: fpdf would reuse the last one
                for j, (v, c) in enumerate(zip(values, cols)):
                    status = tone in TONES and j == len(cols) - 1
                    row.cell(_text(v, c.kind), style=FontFace(color=TONES[tone] if status else INK, emphasis="BOLD" if status else None,
                                                              fill_color=fill))
            if report.totals:
                bold = FontFace(emphasis="BOLD", fill_color=(226, 239, 233), color=INK)
                row = table.row()
                span = _label_span(report.totals)
                row.cell(_text(report.totals[0], "text"), style=bold, colspan=span, align="LEFT")
                for v, c in zip(report.totals[span:], cols[span:]):
                    row.cell(_text(v, c.kind), style=bold)
    if report.note:
        pdf.ln(3)
        pdf.set_font("Body", "", 8)
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(width, 4.5, report.note)

    response = HttpResponse(bytes(pdf.output()), content_type="application/pdf")
    return _attachment(response, report, "pdf")


def _label_span(totals):
    """How many cells the totals row's label may take: itself and the empty ones after it ("Total (6)" in the narrow
    # column would break over three lines)."""
    span = 1
    while span < len(totals) and totals[span] in ("", None):
        span += 1
    return span


FORMATS = {"csv": as_csv, "xlsx": as_xlsx, "pdf": as_pdf}


def respond(report, fmt):
    return FORMATS[fmt](report)


def money_total(values):
    return sum((Decimal(v or 0) for v in values), Decimal(0))
