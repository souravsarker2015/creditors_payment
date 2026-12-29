"""The balance in a bank's, bKash's, Nagad's or Rocket's SMS, put beside the wallet or card it's about ("Check your balances").

Paste one message or many: each balance is found by the words before it ("Balance Tk 1,234.50", "Avl Bal: BDT 5,000", "ব্যালেন্স ৳৫০০"),
for a card by "outstanding". Whose it is: by the number's last digits, then by the name, then by the way that company writes its
messages (bKash "TrxID", Nagad "TxnID", Rocket "NetBal"). When that doesn't settle it, the page asks. With several about the same one,
the newest is taken. Nothing is saved here and the text isn't kept: the amounts only go into the page's boxes.
"""
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.cards.sms import CUR, MANY_CHARS, NUM, _ascii, _day
from apps.core.templatetags.ui import money

WHOSE = r"(?:\s*(?:in|of|for)\s+(?:your\s+)?(?:(?:a/?c|acc(?:oun)?t|card|wallet)\s*(?:no\.?|number)?\s*[:#]?\s*)?(?:[\dxX*•#-]{4,24})?)?"
JOIN = rf"(?:\s*(?:is|now|after\s+(?:this\s+)?(?:transaction|trx|txn)|[:=.\-]|{CUR})){{0,5}}\s*"
BALANCE = re.compile(rf"(?:\bnet\s*bal(?:ance)?|\bbal(?:ance)?|\bavl\.?\s*amt|ব্যালেন্স|ব্যালান্স|স্থিতি)(?![a-z]){WHOSE}{JOIN}({NUM})", re.I)
OWED = re.compile(rf"\boutstanding(?:\s*(?:balance|bal|amount|amt|due))?\.?(?![a-z]){WHOSE}{JOIN}({NUM})", re.I)
TAIL = re.compile(r"^\s*(?:(?:trx|txn)\s*id|ref|date|time|thank|\d{1,2}[-/:])", re.I)
CLOCK = re.compile(r"\b(\d{1,2}):(\d{2})(?::\d{2})?\s*([ap]\.?m)?", re.I)
FAMILIES = {"bkash": (r"b\s?kash|বিকাশ", r"\btrxid\b"), "nagad": (r"nagad|নগদ", r"\btxnid\b"), "rocket": (r"rocket|রকেট", r"\bnet\s*bal"), "upay": (r"upay|উপায়|উপায়", None)}
PLAIN = {"bank", "card", "credit", "debit", "account", "wallet", "visa", "master", "mastercard", "amex", "gold", "platinum", "classic", "limited", "ltd", "the", "my",
         "cash", "personal", "savings", "saving", "current", "salary", "mobile", "main", "balance", "hand"}


@dataclass
class Found:
    amount: Decimal
    text: str                 # the message it stood in
    owed: bool                # a card's outstanding, not money held
    day: date = None
    time: tuple = (0, 0)
    at: int = 0


def find(text, today):
    """Every balance in the paste, in its order."""
    text = _ascii(text or "")[:MANY_CHARS].replace("\r", "\n")
    out = []
    for part in re.split(r"\n\s*\n", text):
        hits = sorted([(m.start(), m, True) for m in OWED.finditer(part)] + [(m.start(), m, False) for m in BALANCE.finditer(part)], key=lambda h: h[0])
        taken = []                                           # "outstanding balance BDT 500" is one, though both ways of reading see it
        for _at, m, owed in hits:
            if not taken or m.start(1) != taken[-1][0].start(1):
                taken.append((m, owed))
        start = 0
        for m, owed in taken:
            end = part.find("\n", m.end())
            end = len(part) if end < 0 else end
            while end < len(part):                           # "TxnID…", the date: lines under the balance that are still its message
                line_end = part.find("\n", end + 1)
                line_end = len(part) if line_end < 0 else line_end
                if not TAIL.match(part[end + 1:line_end]):
                    break
                end = line_end
            mine = part[start:max(end, m.end())].strip()
            start = max(end, m.end()) if "\n" in part[m.end():] else m.end()
            clock = CLOCK.findall(mine)
            hour = (0, 0)
            if clock:
                h, minute, half = int(clock[-1][0]), int(clock[-1][1]), clock[-1][2].lower()[:1]
                hour = (h % 12 + (12 if half == "p" else 0) if half else h, minute)
            out.append(Found(Decimal(m[1].replace(",", "")), mine, owed, _day(mine, today), hour, len(out)))
    return out


def _words(name):
    return [w for w in re.findall(r"[a-z\u0980-\u09ff]{3,}", name.lower()) if w not in PLAIN]


def _score(row, f):
    """How surely this message is about this wallet or card; 0: nothing says so."""
    low, name = f.text.lower(), row.thing.name.lower()
    digits = re.sub(r"\D", "", row.thing.last4 if row.is_card else row.thing.number)
    score = 0
    masked = re.findall(r"[*x•#]+[\s-]*(\d{3,6})\b", low)
    if len(digits) >= 3 and (any(digits.endswith(m) for m in masked) or (len(digits) >= 8 and digits in re.sub(r"[^\d]", " ", low).split())):
        score += 8
    elif len(digits) >= 4 and masked:
        return 0                                             # another account's number
    words = _words(name)
    if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", low) for w in words):
        score += 4
    if not row.is_card:
        for said, way in FAMILIES.values():
            if re.search(said, name):
                if way and re.search(way, low) and not any(re.search(other, low) for other, _w in FAMILIES.values() if other != said):
                    score += 2
                elif re.search(said, low):
                    score += 2
    return score


def place(found, rows):
    """({row key: Found}, [Found nobody could be named for])."""
    put, loose = {}, []
    for f in found:
        scored = sorted(((_score(r, f), r.key) for r in rows if r.is_card == f.owed), reverse=True)
        if not scored or not scored[0][0] or (len(scored) > 1 and scored[1][0] == scored[0][0]):
            loose.append(f)
            continue
        key, old = scored[0][1], put.get(scored[0][1])
        if old is None or (f.day or date.min, f.time, f.at) >= (old.day or date.min, old.time, old.at):
            put[key] = f
    return put, loose


@login_required
@require_POST
def read_view(request):
    from .check import rows

    today = timezone.localdate()
    every = rows(request.user)
    found = find(request.POST.get("text", ""), today)
    put, loose = place(found, every)
    names = {r.key: r.thing.name for r in every}

    def when(f):
        if f.day is None or f.day == today:
            return ""
        return _("a message of %(d)s: what moved after it isn't in it") % {"d": date_format(f.day, "j M")}

    def one(f):
        return {"v": str(f.amount), "say": money(f.amount), "when": when(f)}

    return JsonResponse({
        "put": [{"key": r.key, "name": names[r.key], **one(put[r.key])} for r in every if r.key in put],
        "loose": [{**one(f), "text": f.text[:110], "for": [{"key": r.key, "name": r.thing.name} for r in every if r.is_card == f.owed]} for f in loose if f.amount][:10],
        "none": "" if found else _("No balance was found in that. Paste the whole message: it has a word like “Balance” or “Outstanding” with an amount."),
    })
