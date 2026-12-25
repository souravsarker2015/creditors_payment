"""The bank's own statement (PDF), read: its figures and its lines, put beside what's in the app.

`read` takes the file apart: the total, the minimum, the pay-by date, the dollar part, and every line of the transaction list.
`compare` puts the lines beside the card's records: what's in both, what only the bank has (offered to be saved, like a paste of
many SMS: many.Row), and what only the app has. Nothing of the file is kept, nor its password.

Every bank lays its statement out in its own way and none of them says how, so figures are found by their labels — the amount
after "Minimum Amount Due", or the one under it in a table — and a line is anything that starts with a date and ends with an
amount. What isn't found is left for the person to type, or to point out: the page offers every amount and date of the file with
the words beside it (`picks`), and the words they choose are kept for that bank (`learn`, CardBank.pdf_labels). From then on they're
looked for before the app's own.
"""
import io
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils.translation import gettext as _

from . import from_sms as fs
from . import services as sv
from . import sms as sm
from .many import Known, Row, fill
from .models import CardEntry, ChargeType, EntryKind

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 30
MAX_CHARS = 400_000
NEAR = 5                            # days between the bank's day for a line and the app's (the bank posts it later)

AMT = r"(?:\d{1,3}(?:,\d{2,3})+|\d+)\.\d{2}"
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
DAY = rf"\d{{1,2}}[-/ .]?{MONTH}(?:[-/ .,']*\d{{4}}|[-/ .,']*\d{{2}}(?!\d|[.,]\d))?|{MONTH}\.? \d{{1,2}}(?:,? \d{{4}})?|\d{{1,2}}[-/.]\d{{1,2}}[-/.](?:\d{{4}}|\d{{2}})|\d{{4}}-\d{{1,2}}-\d{{1,2}}|\d{{1,2}}/\d{{1,2}}(?![/\d])"
LINE = re.compile(rf"^\s*(?:\d{{1,3}}\s+)?(?P<day>{DAY})(?:\s+(?P<posted>{DAY}))?\s+(?P<rest>\S.*)$", re.I)
SIGNED = re.compile(rf"(?P<open>\()?(?P<minus>[-−]\s?)?(?P<cur>usd|us\$|\$|bdt|tk\.?|৳)?\s*(?P<minus2>[-−]\s?)?(?P<num>{AMT})\s?(?P<close>\))?(?P<after>\s?(?:cr|dr)\b\.?|[-−])?", re.I)
OTHER_CUR = re.compile(rf"\b(?!usd|bdt)(eur|gbp|inr|sgd|aed|myr|thb|cad|aud|jpy|sar|cny|try)\b", re.I)
LABELS = {
    "opening": re.compile(r"(?:opening|previous|last|prior)\s*(?:month(?:'s)?\s*)?(?:statement\s*|bill\s*)?(?:balance|outstanding|bill\s*amount|due)\b|(?:previous|last)\s*(?:statement|bill)\b(?!\s*date)|"
                          r"balance\s*(?:brought\s*forward|b/?f\b)", re.I),
    "min_due": re.compile(r"min(?:imum)?\.?\s*(?:amount|payment|amt\.?)?\s*(?:due|payable)|minimum payment", re.I),
    "due": re.compile(r"(?:payment\s*)?due\s*date|pay(?:ment)?\s*(?:by|before)|last\s*(?:payment\s*)?date|last date of payment", re.I),
    "total": re.compile(r"total\s*(?:amount|payment|outstanding|amt\.?)?\s*(?:due|payable|outstanding)|(?:statement|closing|current|new|outstanding)\s*balance|total\s*outstanding|total\s*(?:amount\s*)?due|"
                        r"net\s*(?:payable|outstanding)", re.I),
    "made": re.compile(r"(?:statement|bill(?:ing)?)\s*(?:generation\s*)?date|date\s*of\s*statement", re.I),
}
KINDS = ("total", "min_due", "due", "usd", "made")        # what a bank can be taught
DAYS = re.compile(DAY, re.I)
TAIL_CUR = re.compile(r"[\s:(]*(?:usd|us\$|\$|bdt|tk\.?|৳)?[\s:(]*$", re.I)
LABEL_MAX, MAX_PICKS = 60, 60
IN_USD = re.compile(r"\busd\b|us\s?\$|\bdollar", re.I)
IN_BDT = re.compile(r"\bbdt\b|\btk\b|taka|৳|local currency", re.I)
NOT_A_LINE = re.compile(r"\b(?:opening|previous|closing|last)\s+(?:balance|bill|outstanding|statement)|\b(?:sub|grand)?\s*-?total\b|balance\s+(?:brought|carried|b/?f|c/?f)|credit limit|available", re.I)
PAY = re.compile(r"payment|\breceived\b|thank|auto.?(?:pay|debit)|deposit|bill\s*pay|\bfund\s*transfer|\bnpsb\b|\bbeftn\b|\brtgs\b", re.I)
EMI = re.compile(r"\bemi\b|instal|equated", re.I)
CARD_NO = re.compile(r"(?:\d{4}|\d{6})[\s-]?[\dxX*•#]{2,8}[\s-]?[\dxX*•#]{0,6}[\s-]?(\d{4})\b|[*xX•#]{2,}[\s-]*(\d{4})\b")


class Locked(Exception):
    """The file needs a password, or this one is wrong (args[0] True)."""


class Unreadable(Exception):
    """str() is what to tell the person. `layout`: how the file is laid out, when there was text in it (mask); `picks`: its figures."""
    layout, picks = "", ()


@dataclass
class Line:
    day: date
    note: str
    amount: Decimal                 # always above zero
    usd: bool = False
    credit: bool = False            # money onto the card: a payment, a refund


@dataclass
class Statement:
    total: Decimal = None
    min_due: Decimal = None
    due: date = None
    usd: Decimal = None
    made: date = None
    opening: Decimal = None         # what was owed when it began: only to see whether the lines add up (adds_up)
    last4: list = field(default_factory=list)
    layout: str = ""                # its text with names and numbers hidden (mask): to teach the app a bank's layout
    lines: list = field(default_factory=list)
    picks: list = field(default_factory=list)       # Pick: every amount and date outside the list, to point one out

    @property
    def found(self):
        return self.total is not None or bool(self.lines)


@dataclass
class Pick:
    value: object                   # Decimal or date
    label: str = ""                 # the words the app would find it by next time; "" when it couldn't
    usd: bool = False

    @property
    def is_date(self):
        return isinstance(self.value, date)

    @property
    def raw(self):
        """As the form's field takes it."""
        return self.value.isoformat() if self.is_date else f"{self.value:.2f}"


# ── Taking the file apart ────────────────────────────────────────────────────

def text_of(data, password=""):
    """The PDF's text, each page's columns kept side by side."""
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    if len(data) > MAX_BYTES:
        raise Unreadable(_("The file is too big: up to 5 MB."))
    if not data[:1024].lstrip().startswith(b"%PDF"):
        raise Unreadable(_("That isn't a PDF file."))
    try:
        pdf = PdfReader(io.BytesIO(data))
        if pdf.is_encrypted and not pdf.decrypt(password or ""):
            raise Locked(bool(password))
        if len(pdf.pages) > MAX_PAGES:
            raise Unreadable(_("The file has too many pages: up to %(n)s.") % {"n": MAX_PAGES})
        out, size = [], 0
        for page in pdf.pages:
            try:
                text = page.extract_text(extraction_mode="layout") or ""
            except (Locked, MemoryError):
                raise
            except Exception:                    # a page the layout reader can't follow: its plain text
                text = page.extract_text() or ""
            size += len(text)
            if size > MAX_CHARS:
                raise Unreadable(_("The file is too long to read."))
            out.append(text)
    except (Locked, Unreadable):
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, IndexError, RecursionError, NotImplementedError, OSError, ArithmeticError) as exc:
        raise Unreadable(_("The file couldn't be opened. Download it from the bank again and try once more.")) from exc
    text = "\n".join(out)
    if len(re.sub(r"\s", "", text)) < 40:
        raise Unreadable(_("There's no text in the file, only pictures. Type the figures instead."))
    return text


def _date(text, made=None):
    """A date as banks print it; without a year, the latest one not after the statement's day."""
    text = text.strip()
    d = sm._day(text, date.max)
    if d:
        return d
    m = re.match(rf"(\d{{1,2}})[-/ .]?({MONTH})|({MONTH})\.? (\d{{1,2}})|(\d{{1,2}})/(\d{{1,2}})", text, re.I)
    if not m or made is None:
        return None
    if m.group(5):
        day, month = int(m.group(5)), int(m.group(6))
    else:
        day, month = int(m.group(1) or m.group(4)), sm.MONTHS[(m.group(2) or m.group(3))[:3].lower()]
    for year in (made.year, made.year - 1):
        try:
            d = date(year, month, day)
        except ValueError:
            return None
        if d <= made:
            return d
    return None


def _value(kind, lines, i, m, known=()):
    """The figure of the label `m` on line i: after it on the line, or under it (a table's heading row). `known`: the labels the bank was
    taught, which count as labels too."""
    rx = DAYS if kind in ("due", "made") else SIGNED
    line = lines[i]
    labels = [*LABELS.values(), *known]
    stop = min((x.start() for r in labels for x in r.finditer(line) if x.start() >= m.end()), default=len(line))
    v = rx.search(line, m.end(), stop)
    if v:
        return v
    centre = (m.start() + m.end()) / 2
    for below in lines[i + 1:i + 4]:
        if any(r.search(below) for r in labels) and not rx.search(below):
            continue
        found = [x for x in rx.finditer(below) if x.group(0).strip()]
        if found:
            best = min(found, key=lambda x: abs((x.start() + x.end()) / 2 - centre))
            return best if abs((best.start() + best.end()) / 2 - centre) <= 22 else None
    return None


def _taught(lines, out, words):
    """The figures by the words the person pointed out for this bank ({"total": "Net Payable Now"}), before the app's own labels."""
    labels = {k: _label_rx(v) for k, v in words.items() if k in KINDS and isinstance(v, str) and v.strip()}
    known = tuple(labels.values())
    for kind, rx in labels.items():
        v = _first(kind, rx, lines, known)
        if v is None:
            continue
        if kind in ("due", "made"):
            setattr(out, kind, _date(v.group(0)))
        else:
            num = Decimal(v.group("num").replace(",", ""))
            setattr(out, kind, -num if kind == "total" and _is_credit(v) else num)


def _label_rx(words):
    return re.compile(r"(?<!\w)" + r"\s+".join(re.escape(w) for w in words.split()) + r"(?!\w)", re.I)


def _first(kind, rx, lines, known=()):
    """The first figure these words lead to."""
    for i, line in enumerate(lines):
        for m in rx.finditer(line):
            v = _value(kind, lines, i, m, known)
            if v is not None:
                return v
    return None


def _figures(lines, out):
    """The total, the minimum, the dates and the dollar part, by their labels."""
    made = out.made
    for i, line in enumerate(lines):
        for m in LABELS["made"].finditer(line):
            v = _value("made", lines, i, m)
            made = made or (_date(v.group(0)) if v else None)
    out.made = made
    part = ""                                    # which part of a dual-currency statement these lines are in
    for i, line in enumerate(lines):
        if not re.search(AMT, line):
            if IN_USD.search(line) and not IN_BDT.search(line):
                part = "usd"
            elif IN_BDT.search(line) and not IN_USD.search(line):
                part = "bdt"
        taken = []
        for kind in ("opening", "min_due", "due", "total"):         # "previous balance" before "balance", "minimum amount due" before "amount due"
            for m in LABELS[kind].finditer(line):
                if any(a < m.end() and m.start() < b for a, b in taken):
                    continue
                taken.append((m.start(), m.end()))
                v = _value(kind, lines, i, m)
                if v is None:
                    continue
                if kind == "due":
                    d = _date(v.group(0))
                    if out.due is None and d and (made is None or made < d <= made + timedelta(days=62)):
                        out.due = d
                    continue
                num = Decimal(v.group("num").replace(",", ""))
                beside = line[max(0, m.start() - 12):m.end() + 8]
                cur = (v.group("cur") or "").lower()
                usd = cur in ("usd", "us$", "$") or not cur and (bool(IN_USD.search(beside)) or part == "usd" and not IN_BDT.search(beside))
                if kind in ("total", "opening") and _is_credit(v):
                    num = -num
                if kind == "opening":
                    if not usd and out.opening is None:
                        out.opening = num
                elif kind == "min_due":
                    if not usd and out.min_due is None:
                        out.min_due = num
                elif usd:
                    out.usd = num if out.usd is None else out.usd
                elif out.total is None:
                    out.total = num


def _is_credit(m):
    return bool(m.group("minus") or m.group("minus2") or (m.group("open") and m.group("close")) or (m.group("after") or "").strip().lower()[:2] == "cr"
                or (m.group("after") or "").strip() in ("-", "−"))


def _list(lines, out):
    """Every line of the transaction list. Returns which lines those are."""
    part, listed = "", set()
    for n, line in enumerate(lines):
        m = LINE.match(line)
        if not m:
            if not re.search(AMT, line):
                if IN_USD.search(line) and not IN_BDT.search(line):
                    part = "usd"
                elif IN_BDT.search(line) and not IN_USD.search(line):
                    part = ""
            continue
        rest = m.group("rest")
        if NOT_A_LINE.search(rest):
            continue
        amounts = [x for x in SIGNED.finditer(rest)]
        amounts = [x for x in amounts if Decimal(x.group("num").replace(",", "")) > 0]
        if not amounts:
            continue
        last = amounts[-1]
        if len(rest) - last.end() > 12:          # an amount in the middle of a sentence isn't the line's
            continue
        day = _date(m.group("day"), out.made or date.today())
        if day is None or (out.made and not out.made - timedelta(days=100) <= day <= out.made + timedelta(days=3)):
            continue
        cur = (last.group("cur") or "").lower()
        note = rest[:amounts[0].start()]
        note = re.sub(r"\s+", " ", OTHER_CUR.sub(" ", note)).strip(" -–:|,*")
        note = re.sub(r"\s+(?:bd|bgd|dhaka bd|us|usa)$", "", note, flags=re.I)
        if len(re.findall(r"[^\W\d_]", note)) < 2:       # dates and amounts alone: the figures' table, not a purchase
            continue
        listed.add(n)
        credit = _is_credit(last) or bool(re.search(r"\bcr\b", rest[last.end():], re.I))
        amount = Decimal(last.group("num").replace(",", ""))
        if not cur and re.search(r"\b(?:usd|us\$)\s*$", rest[:last.start()], re.I):
            cur = "usd"
        out.lines.append(Line(day, sm.nice(note[:80].strip()), amount, cur in ("usd", "us$", "$") or not cur and part == "usd", credit))
    return listed


def _words_of(lines, i, m, before):
    """The words an amount or a date is found by: the ones before it on its line, or the heading above it in a table."""
    chunk = [x for x in re.split(r"\s{2,}|[:|]", TAIL_CUR.sub("", lines[i][before:m.start()].rstrip(" :.-–|="))) if x.strip()]
    if chunk and _is_label(chunk[-1]):
        return " ".join(chunk[-1].split())
    centre = (m.start() + m.end()) / 2
    for up in reversed(lines[max(0, i - 3):i]):
        near = [x for x in re.finditer(r"\S+(?: \S+)*", up) if abs((x.start() + x.end()) / 2 - centre) <= 22]
        if near:
            best = min(near, key=lambda x: abs((x.start() + x.end()) / 2 - centre))
            if _is_label(best.group(0)):
                return best.group(0).strip(" :.-–|")
    return ""


def _is_label(words):
    """Words only: with a digit in it, it's another figure (or someone's address), not a name for one."""
    words = words.strip(" :.-–|")
    return 3 <= len(words) <= LABEL_MAX and len(re.findall(r"[^\W\d_]", words)) >= 3 and not re.search(r"\d", words)


def _picks(lines, listed):
    """Every amount and date of the statement outside its list of purchases, with the words that lead to it."""
    out, seen = [], set()
    for i, line in enumerate(lines):
        if i in listed:
            continue
        end = 0
        found = sorted([*((m, True) for m in DAYS.finditer(line)), *((m, False) for m in SIGNED.finditer(line))], key=lambda x: x[0].start())
        for m, is_day in found:
            if m.start() < end:
                continue
            value = _date(m.group(0)) if is_day else Decimal(m.group("num").replace(",", ""))
            if value is None:
                continue
            if not is_day and _is_credit(m):
                value = -value
            label, end = _words_of(lines, i, m, end), m.end()
            if label:                                # the same words may lead to another figure first: then they're no use
                v = _first("due" if is_day else "total", _label_rx(label), lines)
                if v is None or v.group(0) != m.group(0):
                    label = ""
            if (value, label) not in seen and (label or value not in {v for v, _w in seen}) and (is_day or value):
                seen.add((value, label))
                out.append(Pick(value, label, not is_day and (m.group("cur") or "").lower() in ("usd", "us$", "$")))
    return out[:MAX_PICKS]


def learn(bank, words):
    """Keep what the person pointed out: {"total": "Net Payable Now"}. Only words are kept, never a figure. True when something is new."""
    new = {k: " ".join(v.split()) for k, v in words.items() if k in KINDS and isinstance(v, str) and _is_label(v)}
    old = bank.pdf_labels if isinstance(bank.pdf_labels, dict) else {}
    if all(old.get(k) == v for k, v in new.items()):
        return False
    bank.pdf_labels = {**old, **new}
    bank.save(update_fields=["pdf_labels"])
    return True


def parse(text, words=None):
    """A statement's text → its figures and lines. `words`: what this bank calls its figures (CardBank.pdf_labels)."""
    text = sm._ascii(text)
    lines = [ln.rstrip() for ln in text.split("\n") if ln.strip()]
    out = Statement(last4=list(dict.fromkeys(a or b for a, b in CARD_NO.findall(text))))
    _taught(lines, out, words if isinstance(words, dict) else {})
    _figures(lines, out)
    out.picks = _picks(lines, _list(lines, out))
    return out


# the words a statement is read by, or that say what a column is: these stay when the rest is hidden
PLAIN = frozenset("""statement bill billing date due payment pay payable minimum min amount amt total outstanding balance previous opening closing new last
current net limit credit card cash available used unused transaction transactions trans txn posting posted post details description particulars merchant
reference ref no number currency usd bdt tk taka us dollar local foreign international conversion rate purchase purchases advance withdrawal fee fees charge
charges interest vat late annual received thank you emi instalment installment installments refund reversal reward points debit dr cr by before of the in on
for and to from your this month monthly period account a c page summary generation generated sub grand brought carried forward auto""".split())
MONTH_WORD = re.compile(rf"^{MONTH}$", re.I)
WORD = re.compile(r"[^\W\d_]+(?:[\u0980-\u09ff]+)?", re.UNICODE)
LAYOUT_LINES = 160


def mask(text):
    """A statement's text with every digit 0 and every word that isn't one of a statement's own (PLAIN, a month) as x's: how it is
    laid out, and nothing about whose it is."""
    def word(m):
        w = m.group(0)
        if w.lower() in PLAIN or MONTH_WORD.match(w) and len(w) <= 9:
            return w
        return "".join("X" if ch.isupper() else "x" for ch in w)

    out = []
    for ln in sm._ascii(text).split("\n"):
        if ln.strip():
            out.append(re.sub(r"\d", "0", WORD.sub(word, ln.rstrip())))
    return "\n".join(out[:LAYOUT_LINES])


def read(data, password="", words=None):
    text = text_of(data, password)
    out = parse(text, words)
    out.layout = mask(text)
    if not out.found:
        err = Unreadable(_("The app couldn't find the bill's figures in it. Type them instead."))
        err.layout, err.picks = out.layout, out.picks
        raise err
    return out


# ── Does it add up? ──────────────────────────────────────────────────────────

@dataclass
class Sum:
    """The statement checked against itself: what was owed + what was added − what was paid should be the bank's total."""
    opening: Decimal
    added: Decimal
    paid: Decimal
    total: Decimal
    suspect: Line = None            # the one line that would explain the gap, were it money the other way

    @property
    def gap(self):
        """What the lines don't explain of the bank's total (below 0: they come to more)."""
        return self.total - (self.opening + self.added - self.paid)

    @property
    def off(self):
        return abs(self.gap)

    @property
    def ok(self):
        return self.off < 1


def adds_up(stmt):
    """Sum for the taka part, or None when the statement doesn't give enough to tell."""
    if stmt.total is None or stmt.opening is None or not stmt.lines:
        return None
    mine = [x for x in stmt.lines if not x.usd]
    out = Sum(stmt.opening, sum((x.amount for x in mine if not x.credit), Decimal(0)), sum((x.amount for x in mine if x.credit), Decimal(0)), stmt.total)
    if not out.ok:
        turned = [x for x in mine if abs(out.gap + (2 if not x.credit else -2) * x.amount) < 1]
        out.suspect = turned[0] if len(turned) == 1 else None
    return out


# ── Beside the app's records ─────────────────────────────────────────────────

@dataclass
class Compared:
    rows: list                      # many.Row: only the bank has these
    both: list                      # records of the app that the bank has too
    only_app: list                  # records of the app that aren't on the statement


def bill_date(card, stmt, today):
    """Which of the card's bills the statement is: the nearest to its date (or to the pay-by date), or None when it's no bill yet."""
    near = stmt.made
    bills = [b.date for b in sv.card_state(card, today).bills]
    if not bills:
        return None
    if near is None and stmt.due:
        return min(bills, key=lambda b: abs((sv.due_for(card, b) - stmt.due).days))
    if near is None:
        return bills[-1]
    best = min(bills, key=lambda b: abs((b - near).days))
    return best if abs((best - near).days) <= 10 else None


def _same(entry, line):
    if line.credit != (entry.kind in (EntryKind.PAY, EntryKind.REFUND)):
        return False
    if entry.in_usd:
        return line.usd and entry.usd == line.amount
    if line.usd:
        return False
    return line.amount in (entry.amount, entry.amount + entry.fee) if entry.kind == EntryKind.CASH else entry.amount == line.amount


def compare(user, card, stmt, day, today):
    """The statement's lines beside the records of the bill made on `day`."""
    first, end = sv.covers(card, day)
    entries = list(card.entries.filter(date__gte=first - timedelta(days=NEAR), date__lte=min(end + timedelta(days=NEAR), today))
                   .exclude(kind=EntryKind.ADJUST).select_related("card", "merchant", "wallet", "repeat", "holder").order_by("date", "pk"))
    pairs = sorted(((abs((e.date - ln.day).days), i, j) for i, ln in enumerate(stmt.lines) for j, e in enumerate(entries)
                    if abs((e.date - ln.day).days) <= NEAR and _same(e, ln)))
    lines, recs = {}, {}
    for _gap, i, j in pairs:
        if i not in lines and j not in recs:
            lines[i], recs[j] = j, i
    known, rows = Known(user), []
    for i, ln in enumerate(stmt.lines):
        if i in lines:
            continue
        rows.append(_row(user, card, ln, len(rows), known, today))
    both = [e for j, e in enumerate(entries) if j in recs]
    only = [e for j, e in enumerate(entries) if j not in recs and first <= e.date <= end] if stmt.lines else []
    return Compared(rows, both, only)


def _row(user, card, ln, n, known, today):
    """A line only the bank has, as a record to save."""
    row = Row(n, card=card, amount=ln.amount, usd=ln.usd, day=min(ln.day, today), note=ln.note, on=True)
    fee = sm.FEE.search(ln.note) or re.search(r"\b(?:fee|charges?|vat|interest|excise)\b", ln.note, re.I)
    if ln.credit:
        row.kind = EntryKind.PAY if PAY.search(ln.note) and not sm.BACK.search(ln.note) else EntryKind.REFUND
    elif fee:
        row.kind = EntryKind.CHARGE
        row.charge = next((k for k, rx in sm.FEE_TYPES if re.search(rx, ln.note, re.I)), ChargeType.OTHER)
    elif sm.CASH.search(ln.note) and not ln.usd:
        row.kind = EntryKind.CASH
    else:
        m = None if ln.usd else fs.merchant_for(user, ln.note)
        row.kind, row.merchant = (EntryKind.MERCHANT, m.pk) if m else (EntryKind.SPEND, None)
    if row.kind == EntryKind.PAY:
        row.note = ""
    fill(row, known)
    if EMI.search(ln.note) and card.emis.exists():
        row.on, row.why = False, _("The app counts your EMI by itself. Tick it only if this one isn't in the app.")
    elif row.usd and not card.has_usd:
        row.on, row.why = False, _("In dollars: this card has no dollar part in the app. Change it to taka, or add its dollar limit first.")
    elif row.kind == EntryKind.CASH and not row.wallet:
        row.on, row.why = False, _("Pick where the money went.")
    twins = [e for e in CardEntry.objects.filter(card=card, kind=row.kind, date=row.day).values_list("pk", flat=True)]
    row.seen = " ".join(str(x) for x in twins)
    return row
