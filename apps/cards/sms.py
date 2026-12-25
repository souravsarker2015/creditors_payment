"""The bank's SMS about a card, read: how much, which day, which card — and whether it says it failed.

`read` is for a payment already written down (is this what the bank took?); `read_new` for something not written yet: it also says
what happened (bought, paid, cash, a fee, money back), the shop's name and dollars.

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
DIGITS = re.compile(r"(?:[*xX•#]+[\s-]*|ending\s*(?:with|in|no\.?)?\s*|\bcard\s*(?:no\.?|number)?\s*[:#]?\s*)(\d{4})\b(?![-/])")
DATES = (
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-/ .]?([A-Za-z]{3})[a-z]*[-/ .,]*(\d{4}|\d{2})\b"), "dmy"),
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
    return Sms(day=_day(text, today), failed=bool(FAILED.search(text)), last4=_digits(text), amounts=_amounts(text, AMOUNT, NOT_IT, IT))


def _digits(text):
    return list(dict.fromkeys(DIGITS.findall(text)))


def _amounts(text, rx, not_it, it, only=False):
    """Every amount `rx` finds, the likeliest first, each once: by the words beside it. `only`: none that is a balance or a limit."""
    scored, end = [], 0
    for i, m in enumerate(rx.finditer(text)):
        value = Decimal((m.group(1) or m.group(2)).replace(",", ""))
        before = re.split(r"[;\n]|\.\s", text[max(end, m.start() - 45):m.start()])[-1]       # this amount's own words, not the last one's
        after = re.split(r"[;,\n]|\.(?:\s|$)", text[m.end():m.end() + 40])[0]
        end = m.end()
        if value <= 0:
            continue
        other = bool(not_it.search(before))
        score = (2 if it.search(before) else 0) + (1 if it.search(after) else 0)
        scored.append((other, -score, i, value))
    if only or any(not x[0] for x in scored):        # a balance or a limit is only offered when there's nothing else
        scored = [x for x in scored if not x[0]]
    return list(dict.fromkeys(x[3] for x in sorted(scored)))


# ── Something not written down yet ───────────────────────────────────────────

USD = re.compile(rf"(?:usd|us\s?\$|\$)\s*({NUM})|({NUM})\s*(?:usd\b|us\s?\$)", re.I)
# "OTP is 123456" — not "never share your OTP", which ends half of all bank messages
OTP = re.compile(r"(?:\botp\b|one.?time\s+(?:password|pin|code)|verification code|ওটিপি)(?:\s+\S+){0,6}?\s*(?:\bis\b|:|=|হলো)\s*\d{4,8}\b|"
                 r"\b\d{4,8}\s+is\s+(?:your|the)\b[^.]{0,30}(?:otp|one.?time|verification|code)", re.I)
REFUSED = re.compile(r"unsuccess|insufficient|\bfailed\b|declin|reject|not (?:been )?(?:processed|approved|successful)|could not be|ব্যর্থ|অপর্যাপ্ত|বাতিল", re.I)
BACK = re.compile(r"refund|revers|cash.?back|money back|ফেরত|ক্যাশব্যাক", re.I)
PAID = re.compile(r"payment\b[^.\n]{0,60}\b(?:received|credited|accepted|posted)|\breceived\b[^.\n]{0,40}\bpayment|credited (?:to|in|into) (?:your )?[^.\n]{0,30}card|"
                  r"thank(?:s| you)\b[^.\n]{0,20}payment|auto.?(?:pay|debit)|for (?:your )?(?:credit )?card (?:bill|payment)|card bill (?:payment|paid)|"
                  r"বিল (?:পরিশোধ|পেমেন্ট)|পেমেন্ট (?:পাওয়া|গৃহীত|জমা)|জমা হয়েছে", re.I)
BILL = re.compile(r"\bstatement\b|total (?:amount |payment )?(?:due|outstanding)|min(?:imum)?\.? (?:amount |payment |amt\.? )?due|due date|pay(?:ment)? by\b|স্টেটমেন্ট", re.I)
FEE = re.compile(r"\b(?:late|annual|yearly|renewal|over.?limit|cash advance|processing|replacement|sms|markup)\b[^.\n]{0,20}\b(?:fee|charge)s?\b|\binterest\b|finance charge|"
                 r"\bfee\b[^.\n]{0,25}\b(?:charged|debited|applied|added|deducted|of)\b|\b(?:vat|excise duty)\b[^.\n]{0,25}\b(?:charged|debited|applied|added|deducted|of)\b", re.I)
FEE_TYPES = (("late", r"\blate\b"), ("interest", r"interest|finance charge"), ("annual", r"annual|yearly|renewal"), ("foreign", r"foreign|markup|cross.?border"),
             ("vat", r"\bvat\b|excise"))
CASH = re.compile(r"\batm\b|cash (?:advance|withdraw)|add money|fund transfer|\bbkash\b|\bnagad\b|\brocket\b|\bupay\b|বিকাশ|নগদ|রকেট", re.I)
BOUGHT = re.compile(r"purchase|\bspent\b|\bused\b|transaction|\btxn\b|\btrx\b|\bpos\b|e-?com|\bcharged\b|\bpaid\b|payment|debited|কেনাকাটা|লেনদেন|খরচ|ব্যবহার", re.I)
NOT_NEW = re.compile(r"bal(?:ance)?\b|avail|\blimit|outstanding|\bdue\b|minimum|\bmin\b|remaining|ব্যালেন্স|বাকি|লিমিট", re.I)
FEE_BESIDE = re.compile(r"\bfees?\b|\bcharges?\b|\bvat\b|ফি\b", re.I)
SHOP_END = (r"(?=\s*(?:$|[\n,;]|\.(?:\s|$)|\b(?:on|dated|dt|using|via|with|for|date|time|at|avail\w*|bal\w*|is|has|was|were|your|by|from|card|credited|debited|charged|refunded|approved|successful\w*|amount|amt|ref|bdt|usd|tk)\b|\d{1,2}[-/:]\d))")
AT = re.compile(r"(?:\bat\b|@|\bmerchant\b\s*:?)\s*([A-Za-z\u0980-\u09ff][\w&'’*./ \u0980-\u09ff-]{1,38}?)" + SHOP_END, re.I)
FROM = re.compile(r"\bfrom\s+([A-Za-z][\w&'’*./ -]{1,38}?)" + SHOP_END, re.I)
NOT_SHOP = re.compile(r"^(?:your|the|any|our|a|an|atm|merchant|pos)\b", re.I)


# "Enjoy 15% cashback at Shwapno": nothing has happened, the bank would like it to (offer_sms.py reads it)
DEAL = re.compile(r"\d\s*(?:%|percent|শতাংশ)[^.\n]{0,30}(?:cash\s?-?back|earn\s?-?back|discount|\boff\b|saving|ছাড়|ছাড়|ক্যাশব্যাক|ডিসকাউন্ট)|buy\s*(?:1|one)\W*get|\bbogo\b|\bb1g1\b|"
                  r"\b0\s*%[^.\n]{0,18}(?:emi|instal|interest)|\bsave (?:up ?to )?(?:(?:bdt|tk|taka|৳)[\s.]*)?\d|টাকা\s*(?:ছাড়|ছাড়|ক্যাশব্যাক)|(?:enjoy|get|grab|save|avail|offer|flat|উপভোগ|অফার)\b[^\n]{0,60}(?:cash\s?-?back|discount|\boff\b|saving|ছাড়|ছাড়|ক্যাশব্যাক)", re.I)
WILL = re.compile(r"\b(?:will|shall|to|can|may|must|would|not) be (?:\w+ ){0,2}\w+|\bis (?:\w+ )?(?:credited|adjusted) (?:within|after|by)\b", re.I)
HAPPENED = re.compile(r"\b(?:debited|credited|charged|spent|refunded|reversed|withdrawn|deducted|posted|purchased|received|earned|transferred|approved|declined)\b|\byou(?:'ve| have) (?:got|won|paid|used)\b|"
                      r"avail\w*\.? (?:cr\w*\.? )?(?:limit|bal)|\bbalance\b|\boutstanding\b|\bdue\b|\bstatement\b|\btxn\b.{0,20}\bat\b.{0,60}\d:\d\d|হয়েছে|হয়েছে|ব্যালেন্স", re.I)


def is_offer(text):
    """The bank advertising, not telling you what happened."""
    text = _ascii(text or "")[:2000]
    return bool(DEAL.search(text) and not HAPPENED.search(WILL.sub(" ", text)) and not OTP.search(text))


@dataclass
class NewSms(Sms):
    kind: str = ""                                   # an EntryKind value; "" when it doesn't say
    usd: list = field(default_factory=list)          # dollars, the likeliest first
    shop: str = ""
    charge: str = ""                                 # a ChargeType value, for a fee
    nothing: str = ""                                # why there's nothing to write down: "otp", "failed", "bill" or "offer"


SMALL_WORDS = {"YOU", "FEE", "HUT", "THE", "AND", "FOR", "OF", "NEW", "TEA", "BAR", "AIR", "MY", "AT", "TO", "BY", "ON", "IN"}


def nice(name):
    """SHWAPNO DHANMONDI → Shwapno Dhanmondi, PIZZA HUT → Pizza Hut; KFC stays, and so does what isn't all capitals."""
    if not name.isupper():
        return name
    return " ".join(w if not w.isalpha() or len(w) <= 3 and w not in SMALL_WORDS else w.capitalize() for w in name.split(" "))


def _shop(text, rx):
    for m in rx.finditer(text):
        name = re.sub(r"\s+", " ", m.group(1)).strip(" .-*/")
        name = re.sub(r"\s+pos$", "", name, flags=re.I)
        if len(name) < 2 or NOT_SHOP.search(name):
            continue
        return nice(name)[:60]
    return ""


def _kind(text, shop):
    if BACK.search(text):
        return "refund"
    paid = PAID.search(text)
    if paid and not (shop and re.search(r"purchase|\bspent\b|\bused\b", text, re.I)):
        return "pay"
    if FEE.search(text) and not shop:
        return "charge"
    if CASH.search(text):
        return "cash"
    return "spend" if shop or BOUGHT.search(text) else ""


def read_new(text, today):
    """What the SMS says happened on a card."""
    text = _ascii(text or "")[:2000]
    out = NewSms(day=_day(text, today), last4=_digits(text))
    if OTP.search(text):
        out.nothing = "otp"
        return out
    if is_offer(text):
        out.nothing = "offer"
        return out
    out.shop = _shop(text, AT)
    out.kind = _kind(text, out.shop)
    if REFUSED.search(text) and out.kind != "refund":
        out.nothing, out.failed = "failed", True
        return out
    if out.kind != "refund" and BILL.search(text) and not PAID.search(text) and not out.shop:
        out.nothing = "bill"
        out.amounts = _amounts(text, AMOUNT, re.compile(r"min|avail|limit", re.I), re.compile(r"total|statement|outstanding", re.I))
        return out
    if out.kind == "refund" and not out.shop:
        out.shop = _shop(text, FROM)
    beside = NOT_NEW if out.kind == "charge" else re.compile(NOT_NEW.pattern + "|" + FEE_BESIDE.pattern, re.I)
    likely = re.compile(IT.pattern + "|" + BOUGHT.pattern, re.I)
    out.amounts, out.usd = _amounts(text, AMOUNT, beside, likely, only=True), _amounts(text, USD, beside, likely, only=True)
    if not out.amounts and not out.usd:              # nothing but a balance or a limit: offered, for you to say
        out.amounts, out.usd = _amounts(text, AMOUNT, beside, likely), _amounts(text, USD, beside, likely)
    if out.kind == "charge":
        out.charge = next((k for k, rx in FEE_TYPES if re.search(rx, text, re.I)), "other")
    return out


# ── Several messages pasted at once ──────────────────────────────────────────

MANY = 40                          # messages read from one paste
MANY_CHARS = 20000
HELLO = re.compile(r"^\s*(?:dear\b|প্রিয়|সম্মানিত|hello\b|hi\b)", re.I)
# a phone's own line above a message: a date or time, a sender's name — no amount in it
STAMP = re.compile(r"^\W*(?:(?:\d{1,4}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/., ]*(?:\d{2,4})?|today|yesterday|sun|mon|tue|wed|thu|fri|sat)\w*[\s,]*)?"
                   r"(?:\d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?m\.?)?)?\W*$", re.I)


def _event(text):
    """This text says something happened by itself: "bill" for a statement, True for the rest."""
    if OTP.search(text) or is_offer(text):
        return True
    clean = _amounts(text, AMOUNT, NOT_NEW, IT, only=True) or _amounts(text, USD, NOT_NEW, IT, only=True)
    if BILL.search(text) and not PAID.search(text) and not _shop(text, AT):
        return "bill"
    return bool(clean and _kind(text, _shop(text, AT)))


def split(text):
    """A paste with many messages in it → each message's text. A new one starts at a greeting, after an empty line, at a line with
    its own amount and event, or at the phone's date line; any other line goes on with the message before it."""
    text = _ascii(text or "")[:MANY_CHARS].replace("\r", "\n")
    text = re.sub(r"(?<=[.!।])[ \t]+(?=(?:Dear|প্রিয়)\b)", "\n", text)
    out, now, full = [], [], False                   # full: what's gathered says something happened

    def flush():
        nonlocal now, full
        if now:
            out.append("\n".join(now))
        now, full = [], False

    for line in text.split("\n"):
        line = line.strip()
        if not line:
            if full:
                flush()
            continue
        ev = _event(line)
        stamp = bool(STAMP.match(line)) and _day(chr(10).join(now), date.max) is not None      # (a day of its own already: this one is the next's)
        shop = not ev and _shop(line, AT) and BOUGHT.search(line)
        if full and (HELLO.match(line) or stamp or ev and not (ev == "bill" and full == "bill") or shop and _shop(" ".join(now), AT)):
            flush()
        now.append(line)
        full = full or _event("\n".join(now))
    if now and not full and out and not HELLO.match(now[0]):       # a last loose line ("Thank you") isn't a message
        out[-1] += "\n" + "\n".join(now)
        now = []
    flush()
    return out[:MANY]


# ── "We've moved it to your dollar part" ─────────────────────────────────────

MOVED = re.compile(r"(?:transfer|mov|adjust|convert|shift|settl)\w*\b[^.\n]{0,90}(?:\busd\b|us\s?\$|\$|\bdollar|\bfcy\b|foreign currency)|"
                   r"(?:\busd\b|us\s?\$|\$|\bdollar)[^.\n]{0,60}\b(?:adjusted|converted|moved|settled|shifted)\b|ডলার[^.\n।]{0,60}(?:সমন্বয়|স্থানান্তর)", re.I)
NEAR_RATE = Decimal("0.15")        # a taka amount and a dollar one belong together when their rate is this near the card's


@dataclass
class Move:
    usd: Decimal
    taka: Decimal
    worked: str = ""                                 # the one the SMS didn't say, worked out from the rate: "usd" or "taka"
    last4: list = field(default_factory=list)
    day: date = None


def read_move(text, rate, today):
    """The bank's SMS about taka moved to a card's dollar part: how many dollars, and the taka it took. `rate`: taka for $1, about.
    None when neither is in it."""
    text = _ascii(text or "")[:2000]
    cent = Decimal("0.01")
    takas = _amounts(text, AMOUNT, NOT_NEW, IT, only=True)
    dollars = _amounts(text, USD, NOT_NEW, IT, only=True)
    said = next((t for t in takas if abs(t - rate) <= rate * NEAR_RATE and dollars and dollars != [1]), None)     # "@ BDT 122.50"
    dollars = [d for d in dollars if d != 1] or dollars                                                    # "USD 1 = BDT 122.50"
    pairs = [(abs(t / d - rate), i + j, d, t) for i, d in enumerate(dollars) for j, t in enumerate(takas) if abs(t / d - rate) <= rate * NEAR_RATE]
    out = Move(None, None, last4=_digits(text), day=_day(text, today))
    if pairs:
        _gap, _i, out.usd, out.taka = min(pairs)
    elif dollars:
        out.usd, out.taka, out.worked = dollars[0], (dollars[0] * (said or rate)).quantize(cent), "taka"
    elif takas:
        out.taka, out.usd, out.worked = takas[0], (takas[0] / rate).quantize(cent), "usd"
    return out if out.usd else None
