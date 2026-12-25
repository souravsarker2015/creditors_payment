"""Simple Excel sheets for downloads and imports — every "CSV" in the app is an Excel file now.

Downloads: Writer works like the old CSV writer (writerow / writerows), then .response(filename) sends a tidy .xlsx —
a bold header row that stays in view with filters on it, real numbers and dates (so they sort and add up), columns as
wide as what's in them, light stripes, and it prints landscape one page wide. A blank row starts a new section: the
row after it is a header again. Text is never read as a formula ("=…" stays text).

Imports: dict_reader(file) reads an Excel file (.xlsx) or, for older files, a CSV, and gives the rows like
csv.DictReader does (.fieldnames, then a dict per row, every value as text). So each import reads both.

The list reports with totals and a summary (creditors, debtors) are apps/core/exports.py; the backup's sheets
(my_data.py, business/core/export.py) stay CSV inside the zip, for restoring.
"""
import csv
import io
import re
from datetime import date, datetime, time
from decimal import Decimal

from django.http import HttpResponse

ACCENT, ZEBRA, LINE, SECTION = "0F5C50", "F6F4EC", "D8D4C4", "E2EFE9"
NUMBER = re.compile(r"^-?(?:[1-9]\d{0,13}|0)(?:\.\d+)?$")     # "1250.50" — not "01711…" (a phone number stays text)
XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class Unreadable(Exception):
    """The file is neither an Excel sheet nor a CSV we can read."""


class Writer:
    """writerow() adds a row; title() a big line on top; header() the column names; total() a bold totals row.
    With only writerow(), the first row is the header and a row after a blank one starts a new section."""

    def __init__(self, title="Sheet"):
        self.title_text = title
        self.rows = []
        self.kinds = []

    def writerow(self, row, kind=""):
        self.rows.append(list(row))
        self.kinds.append(kind)

    def writerows(self, rows):
        for row in rows:
            self.writerow(row)

    def title(self, *texts):
        self.writerow(texts, "title")

    def header(self, row):
        self.writerow(row, "header")

    def total(self, row):
        self.writerow(row, "total")

    def workbook(self):
        return build(self.rows, self.title_text, self.kinds if any(self.kinds) else None)

    def content(self):
        buf = io.BytesIO()
        self.workbook().save(buf)
        return buf.getvalue()

    def response(self, filename):
        return xlsx_response(self.content(), filename)


def xlsx_name(filename):
    """"bazar_log.csv" → "bazar_log.xlsx"."""
    base = filename[:-4] if filename.lower().endswith(".csv") else filename
    return base if base.lower().endswith(".xlsx") else f"{base}.xlsx"


def xlsx_response(content, filename):
    from django.utils.http import content_disposition_header

    response = HttpResponse(content, content_type=XLSX_TYPE)
    response["Content-Disposition"] = content_disposition_header(True, xlsx_name(filename))
    response["Cache-Control"] = "no-store"
    return response


def response(filename, header, rows, title=None):
    """One table as an Excel download (what _csv_response used to send as CSV)."""
    w = Writer(title or xlsx_name(filename)[:-5].replace("_", " ").replace("-", " ").strip().capitalize())
    w.writerow(header)
    w.writerows(rows)
    return w.response(filename)


def _value(v):
    """(value, number format) as Excel should hold it."""
    if v is None or v == "":
        return None, None
    if isinstance(v, bool):
        return ("Yes" if v else "No"), None
    if isinstance(v, datetime):
        return v.replace(tzinfo=None), "dd mmm yyyy hh:mm"
    if isinstance(v, date):
        return v, "dd mmm yyyy"
    if isinstance(v, time):
        return v, "hh:mm"
    if isinstance(v, Decimal):
        return float(v), "#,##0.00" if v != v.to_integral_value() or v.as_tuple().exponent < 0 else "#,##0"
    if isinstance(v, float):
        return v, "#,##0.00"
    if isinstance(v, int):
        return v, "0" if abs(v) < 10000 else "#,##0"
    text = str(v)
    if NUMBER.match(text):
        return (float(text), "#,##0.00") if "." in text else (int(text), "0")
    return text, None


def build(rows, title="Sheet", kinds=None):
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = (title or "Sheet")[:31].translate({ord(ch): None for ch in "[]:*?/\\"}) or "Sheet"
    width = max((len(r) for r in rows), default=1)
    widths = [8] * width
    head_fill, zebra, section = PatternFill("solid", fgColor=ACCENT), PatternFill("solid", fgColor=ZEBRA), PatternFill("solid", fgColor=SECTION)
    line = Border(bottom=Side(style="thin", color=LINE))
    header_rows, first_header, band = [], None, 0
    after_blank = True
    for r, row in enumerate(rows, 1):
        kind = kinds[r - 1] if kinds else ""
        if not any(v not in (None, "") for v in row):
            after_blank = True
            continue
        if kind == "title":
            for c, v in enumerate(row, 1):
                cell = ws.cell(row=r, column=c, value=ILLEGAL_CHARACTERS_RE.sub("", str(v)) if v not in (None, "") else None)
                cell.font = Font(bold=True, size=15 if c == 1 and r == 1 else 11, color=ACCENT if c == 1 else "6E746A")
            ws.row_dimensions[r].height = 24 if r == 1 else 18
            continue
        if kinds:
            is_header = kind == "header"
        else:
            is_header = after_blank and (first_header is None or sum(v not in (None, "") for v in row) >= 2)
        after_blank = False
        if is_header:
            header_rows.append(r)
            first_header = first_header or r
            band = 0
        else:
            band += 1
        for c, v in enumerate(row, 1):
            cell = ws.cell(row=r, column=c)
            value, fmt = (str(v) if v not in (None, "") else None, None) if is_header else _value(v)
            if isinstance(value, str):
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell.value = value
            if isinstance(value, str):
                cell.data_type = "s"               # never a formula
            if fmt:
                cell.number_format = fmt
            if is_header:
                main = r == first_header
                cell.font = Font(bold=True, color="FFFFFF" if main else "1B1E1A")
                cell.fill = head_fill if main else section
                cell.alignment = Alignment(vertical="center", wrap_text=True)
            elif kind == "total":
                cell.font = Font(bold=True)
                cell.fill = section
                cell.border = Border(top=Side(style="medium", color=ACCENT), bottom=Side(style="medium", color=ACCENT))
            else:
                cell.border = line
                cell.alignment = Alignment(vertical="top", wrap_text=isinstance(value, str) and len(value) > 40)
                if band % 2 == 0:
                    cell.fill = zebra
            longest = max((len(x) for x in str(value).split("\n")), default=0) if value is not None else 0
            if isinstance(value, (date, datetime)):
                longest = 12
            elif isinstance(value, float):
                longest = len(f"{value:,.2f}") + 1
            widths[c - 1] = max(widths[c - 1], min(48, longest + 2))
        if is_header:
            ws.row_dimensions[r].height = 22
    for c, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(c)].width = w
    if first_header:
        ws.freeze_panes = ws.cell(row=first_header + 1, column=1)
        ws.print_title_rows = f"{first_header}:{first_header}"
        end = next((h - 2 for h in header_rows[1:]), len(rows))
        while end > first_header and (kinds and kinds[end - 1] == "total" or not any(v not in (None, "") for v in rows[end - 1])):
            end -= 1
        if end > first_header:
            ws.auto_filter.ref = f"A{first_header}:{get_column_letter(width)}{end}"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.oddFooter.left.text = f"FinTrack · {title}"
    ws.oddFooter.right.text = "&P / &N"
    wb.properties.title = title
    wb.properties.creator = "FinTrack"
    return wb


# ── reading an import ───────────────────────────────────────────────────────

class _SheetReader:
    def __init__(self, header, rows):
        self.fieldnames = header
        self._rows = rows

    def __iter__(self):
        for row in self._rows:
            yield {name: (row[i] if i < len(row) else "") for i, name in enumerate(self.fieldnames) if name}


def _cell_text(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.date().isoformat() if v.time() == time(0) else v.isoformat(sep=" ", timespec="minutes")
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def is_xlsx(data):
    return data[:2] == b"PK"


def rows_from(upload):
    """Every row of the first sheet (or the CSV) as a list of text — for imports that find their own header."""
    data = upload.read() if hasattr(upload, "read") else upload
    if is_xlsx(data):
        return _xlsx_rows(data)
    return list(csv.reader(io.StringIO(_decode(data))))


def _xlsx_rows(data):
    from openpyxl import load_workbook

    try:
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:                       # a broken or password-locked file
        raise Unreadable(str(exc)) from exc
    ws = wb.worksheets[0]
    out = []
    for row in ws.iter_rows(values_only=True):
        cells = [_cell_text(v) for v in row]
        while cells and cells[-1] == "":
            cells.pop()
        out.append(cells)
    wb.close()
    return out


def _decode(data):
    for enc in ("utf-8-sig", "utf-16") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise Unreadable("encoding")


def dict_reader(upload, **csv_kwargs):
    """An Excel sheet (first sheet, first filled row = the column names) or a CSV, read like csv.DictReader."""
    data = upload.read() if hasattr(upload, "read") else upload
    if is_xlsx(data):
        rows = [r for r in _xlsx_rows(data)]
        while rows and not any(rows[0]):
            rows.pop(0)
        # a report (exports.py) or a bank's sheet has its title above the table: the first row with several columns begins it
        if rows and sum(map(bool, rows[0])) == 1:
            start = next((i for i, r in enumerate(rows[:12]) if sum(map(bool, r)) >= 3), 0)
            rows = rows[start:]
        if not rows:
            return _SheetReader(None, [])
        return _SheetReader([h.strip() for h in rows[0]], [r for r in rows[1:] if any(r)])
    return csv.DictReader(io.StringIO(_decode(data)), **csv_kwargs)


def read_bytes(content):
    """The rows of a downloaded sheet as text (for tests and checks)."""
    return _xlsx_rows(content)


def text_from(data, delimiter=",", newline=None):
    """An Excel file's first sheet as CSV text (tab-separated with delimiter="\\t"), or None when it isn't Excel —
    for imports that read text. newline: what a line break inside a cell becomes (e.g. "<br>" for tab-separated)."""
    if not is_xlsx(data):
        return None
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=delimiter, lineterminator="\n")
    for row in _xlsx_rows(data):
        if any(row):
            w.writerow([c.replace("\r", "").replace("\n", newline) if newline is not None else c for c in row])
    return buf.getvalue()


_REVERSE = {}


def header_map(names):
    """{lower-case column name: the name as in the file} — with each Bangla column name also under its English one,
    so a sample sheet downloaded in Bangla ("নাম", "ফোন") imports the same as the English one ("name", "phone")."""
    out = {}
    for name in names or []:
        if name is None:
            continue
        clean = " ".join(str(name).split())
        out.setdefault(clean.lower(), name)
        if clean and not clean.isascii():
            for english in _english(clean):
                out.setdefault(english.lower(), name)
    return out


def _english(text):
    if not _REVERSE:
        from django.utils.translation import trans_real

        catalog = trans_real.translation("bn")._catalog
        for key, value in catalog.items():
            if isinstance(key, str) and isinstance(value, str) and value and len(key) < 40:
                _REVERSE.setdefault(" ".join(value.split()), []).append(key)      # one Bangla word can stand for several
    return _REVERSE.get(text, [])


def as_text(content):
    """A downloaded sheet as CSV-like text, one line per row (for tests: assertIn("Name,Phone", text))."""
    return "\n".join(",".join(row) for row in _xlsx_rows(content))
