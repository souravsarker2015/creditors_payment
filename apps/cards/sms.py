"""The bank's SMS about a card payment, read: how much, which day, which card — and whether it says the payment failed.

Banks write it in their own ways ("BDT 15,000.00 has been debited…", "Tk.15,000 received for card 4***1234 on 24-DEC-26,
Avail limit BDT 85,000"), so every amount is read and scored by the words beside it: a balance, a limit or what's still due
isn't the payment. The likeliest comes first and the others are offered beside it. The text is only read, never kept.
"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
CUR = r"(?:bdt|tk|taka|৳|টাকা)"
NUM = r"\d[\d,]*(?:\.\d{1,2})?"
AMOUNT = re.compile(rf"{CUR}[\s.:]*({NUM})|({NUM})\s*/?-?\s*{CUR}", re.I)
NOT_IT = re.compile(r"bal(?:ance)?\b|avail|\blimit|outstanding|\bdue\b|minimum|\bmin\b|\bfee\b|charge|\bvat\b|remaining|ব্যালেন্স|বাকি|লিমিট", re.I)
IT = re.compile(r"paid|payment|received|debited|deducted|credited|debit|transfer|auto.?pay|পরিশোধ|জমা|কেটে|পেমেন্ট", re.I)
FAILED = re.compile(r"unsuccess|insufficient|\bfail|declin|could not|couldn.t|unable|not processed|returned|dishono|ব্যর্থ|অপর্যাপ্ত", re.I)
DIGITS = re.compile(r"(?:[*xX•#]+[\s-]*|ending\s*(?:with|in|no\.?)?\s*)(\d{4})\b")
DATES = (
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-/ .]([A-Za-z]{3})[a-z]*[-/ .,]*(\d{4}|\d{2})\b"), "dmy"),
    (re.compile(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})\b"), "mdy"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b"), "dmy"),
)


@dataclass
class Sms:
    amounts: list = field(default_factory=list)      # the likeliest payment first, each once
    day: date = None
    last4: list = field(default_factory=list)        # every "****1234" in it: the card's, perhaps the account's
    failed: bool = False                             # the bank says it couldn't take the money

    @property
    def amount(self):
        return self.amounts[0] if self.amounts else None


def _ascii(text):
    """Bangla digits (১৫,০০০) as plain ones."""
    return "".join(str(unicodedata.digit(ch)) if ch.isdigit() and not ch.isascii() else ch for ch in text)


def _day(text, today):
    """The latest date in it that isn't after today (a pay-by date still to come isn't the payment's)."""
    found, seen = [], text
    for rx, order in DATES:
        for m in rx.finditer(seen):
            g = dict(zip(order, m.groups()))
            month = MONTHS.get(g["m"][:3].lower()) if g["m"].isalpha() else int(g["m"])
            year = int(g["y"]) + (2000 if len(g["y"]) == 2 else 0)
            try:
                found.append(date(year, month or 0, int(g["d"])))
            except ValueError:
                continue
        seen = rx.sub(" ", seen)
    past = [d for d in found if d <= today]
    return max(past) if past else None


def read(text, today):
    text = _ascii(text or "")[:2000]
    out = Sms(day=_day(text, today), failed=bool(FAILED.search(text)))
    for n in DIGITS.findall(text):
        if n not in out.last4:
            out.last4.append(n)
    scored, end = [], 0
    for i, m in enumerate(AMOUNT.finditer(text)):
        value = Decimal((m.group(1) or m.group(2)).replace(",", ""))
        before = re.split(r"[;\n]|\.\s", text[max(end, m.start() - 45):m.start()])[-1]       # this amount's own words, not the last one's
        after = re.split(r"[;,\n]|\.(?:\s|$)", text[m.end():m.end() + 40])[0]
        end = m.end()
        if value <= 0:
            continue
        other = bool(NOT_IT.search(before))
        score = (2 if IT.search(before) else 0) + (1 if IT.search(after) else 0)
        scored.append((other, -score, i, value))
    if any(not x[0] for x in scored):                # a balance or a limit is only offered when there's nothing else
        scored = [x for x in scored if not x[0]]
    for _other, _score, _i, value in sorted(scored):
        if value not in out.amounts:
            out.amounts.append(value)
    return out
