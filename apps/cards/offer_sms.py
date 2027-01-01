"""A bank's offer message → the offer form, filled in: what you get, the most, the least you must spend, the last day, the shop,
which card, and the small print worth remembering (the code, the days, how often).

"Enjoy 15% cashback up to BDT 250 at Shwapno with EBL credit cards. Min. spend BDT 2,000. Valid till 31 Dec 2026."

Every bank words it its own way, so each amount is told apart by the words beside it ("up to", "min.", "or more", "off"), and
what isn't found is left empty and said so (`Read.missing`). Nothing is saved here: the person looks the form over first. The
text is only read, never kept.
"""
import re
import unicodedata
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from django.utils.dates import WEEKDAYS
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from apps.core import serials
from apps.core.templatetags.ui import money

from . import sms as sm
from .models import Card, CardEntry, CardOffer, EntryKind, OfferKind

LONGEST = 2000
CASHBACK = r"cash\s?-?back|earn\s?-?back|money\s?back|ক্যাশ\s?ব্যাক"
CUT = r"discount|\boff\b|sav(?:e|ings?)\b|ছাড়|ডিসকাউন্ট|মূল্যছাড়"
PERCENT = re.compile(r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:%|percent\b|per cent\b|pc\b|শতাংশ|পার্সেন্ট)", re.I)
TAX = re.compile(r"\s*(?:vat|sd\b|tax|service charge|interest|ভ্যাট)", re.I)
MOST = re.compile(r"(?:up\s?to|\bmax(?:imum)?\b\.?|\bcap(?:ped)?\b|not exceeding|highest|সর্বোচ্চ)(?:[\s:.\-(]|\b(?:at|to|of|is|a|cash\s?-?back|discount|amount|limit|benefit|savings?)\b|ক্যাশব্যাক|ছাড়)*$", re.I)
LEAST = re.compile(r"(?:\bmin(?:imum)?\b\.?|at least|\babove\b|\bover\b|more than|\bspend(?:ing)?\b|\b(?:purchases?|orders?|transactions?|bills?|shopping|shop|txns?)\b\s*(?:of|above|over|worth|for)|ন্যূনতম|নূন্যতম|কমপক্ষে|সর্বনিম্ন)"
                   r"(?:[\s:.\-(]|\b(?:of|is|a|the|on|spend(?:ing)?|purchases?|transactions?|txns?|orders?|bills?|amount|value|shopping|worth)\b|কেনাকাটায়?|খরচ|লেনদেন)*$", re.I)
OR_MORE = re.compile(r"^\s*(?:/-)?\s*(?:or (?:more|above|over|higher)|(?:and|&) (?:above|over|more)|\+|minimum|বা তার বেশি|বা তার উপরে|এর বেশি|টাকার বেশি|কেনাকাটায়|খরচ করলে)", re.I)
LOWER = re.compile(r"^\W*(?:whichever|which ever)\b[^.\n]{0,12}\b(?:lower|less)", re.I)
GIVES = re.compile(rf"^\s*(?:/-)?\s*(?:flat |instant )?(?:{CASHBACK}|{CUT})", re.I)
GIVEN = re.compile(rf"(?:{CASHBACK}|{CUT}|\bflat\b)(?:\s|\b(?:of|worth|flat|taka)\b|:)*$", re.I)
UNTIL_BN = re.compile(r"^\s*(?:টাকা\s*)?পর্যন্ত")
EACH = re.compile(r"^\W{0,3}(?:(?:per|a|every|each|in a)\s*(month|day|week|year)|(monthly|daily|weekly))", re.I)
EACH_BEFORE = re.compile(r"\b(monthly|daily|weekly|per month|per day)\b[^.;\n]{0,25}$", re.I)
BOGO = re.compile(r"buy\s*(?:1|one)\W*(?:and|&)?\s*get\s*(?:1|one|2|two|another)|\bbogo\b|\bb1g1\b|\b1\s*\+\s*1\b|(?:বাই|একটি|একটা|১টি|1টি)\s*(?:ওয়ান|কিনলে)[^.\n।]{0,20}(?:গেট|আরেকটি|আরেকটা|একটি|1টি)", re.I)
EMI = re.compile(r"\b0+\s*%[^.\n]{0,18}(?:emi|install?ment|flexi|interest|কিস্তি|ইএমআই)|\bzero\b[^.\n]{0,14}(?:emi|install?ment)|(?:emi|install?ment|কিস্তি|ইএমআই)[^.\n]{0,14}\b0+\s*%|interest.?free[^.\n]{0,12}(?:emi|install?ment)|সুদবিহীন", re.I)
MONTHS_LONG = re.compile(r"(\d{1,2})\s*(?:-|\s)?(?:months?|মাস)", re.I)
CODE = re.compile(r"\b(?:promo(?:tional)?|coupon|voucher|discount)?\s*code\b\s*(?:is|:|-|=)?\s*[\"'“]?([A-Za-z0-9]{3,20})\b|(?:কোড|প্রোমো)\s*:?\s*([A-Za-z0-9]{3,20})|\bpromo\b\s*:\s*([A-Za-z0-9]{3,20})\b", re.I)
OFTEN = re.compile(r"\b(once|twice|one time|two times|(\d{1,2})\s*times?)\b(?:\s*(?:only|in))?(?:\s*(?:per|a|every|each|in a)\s*(?:card|customer|account)\b)?(?:\s*(?:per|a|every|each|in a)\s*(month|day|week|card|customer|campaign))?", re.I)
FIRST = re.compile(r"\bfirst\s+(?:order|purchase|transaction|txn)\b", re.I)
ONLINE = re.compile(r"\bonline\b|\be-?com(?:merce)?\b|\bwebsite\b|\bapp\b|অনলাইন", re.I)
IN_SHOP = re.compile(r"\bin.?store\b|\bpos\b|\boutlets?\s+only\b", re.I)
WEEKEND = re.compile(r"\bweekends?\b", re.I)
DAYS = (r"mon", r"tue(?:s)?", r"wed(?:nes)?", r"thu(?:rs)?", r"fri", r"sat(?:ur)?", r"sun")
DAYS_BN = ("সোমবার", "মঙ্গলবার", "বুধবার", "বৃহস্পতিবার", "শুক্রবার", "শনিবার", "রবিবার")

MONTHS_BN = {"জানুয়ারি": 1, "জানুয়ারী": 1, "ফেব্রুয়ারি": 2, "ফেব্রুয়ারী": 2, "মার্চ": 3, "এপ্রিল": 4, "মে": 5, "জুন": 6, "জুলাই": 7, "আগস্ট": 8,
             "সেপ্টেম্বর": 9, "অক্টোবর": 10, "নভেম্বর": 11, "ডিসেম্বর": 12}
EN = list(sm.MONTHS)
MON = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
DATES = (
    (re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b"), "dmy"),
    (re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?[-\s/.]*(?:of\s+)?{MON}(?:[-\s/.,']*(\d{{4}}|\d{{2}})(?!\d|\s*(?:%|:|am\b|pm\b|taka|tk)))?", re.I), "dmy"),
    (re.compile(rf"\b{MON}\s*(\d{{1,2}})(?:st|nd|rd|th)?\b(?!\s*%)(?:,?\s*(\d{{4}})\b)?", re.I), "mdy"),
)
WHOLE_MONTH = re.compile(rf"\b(?:till|until|throughout|during|all|end of|month of)\s+(?:the\s+)?(?:end of\s+|month of\s+)*{MON}(?:[\s,']*(\d{{4}}))?(?!\s*\d)", re.I)
THIS_MONTH = re.compile(r"\b(?:throughout|during|end of|till|until|all|only)\s+(?:the\s+|this\s+)*month\b|\bthis month\b|(?:এই|চলতি)\s*মাস", re.I)
TILL = re.compile(r"(?:\btill\b|\buntil\b|\bupto\b|\bup to\b|\bto\b|\bends?\b|\bending\b|\bexpir\w+|\bvalid\w*|\bbefore\b|\bthrough\b|\blast (?:date|day)\b|\bby\b|[-–—]|মেয়াদ|শেষ)(?:[\s:]|\b(?:on|is|the|up\s?to|till|until|midnight)\b)*$", re.I)
NOT_END = re.compile(r"(?:credited|disburs\w+|reimburs\w+|adjusted|paid|given|posted)\b[^.;\n]{0,25}$", re.I)

STOP = (r"(?=\s*(?:$|[\n;!|(।]|\.(?:\s|$)|,\s*(?:enjoy|get|save|valid|use|using|avail|max|min|up|pay|call|visit|with|when|and get|t&c|till|until|on|from|for|only|offer|every)\b|,\s*\d|"
        r"\b(?:on|with|using|via|by|for|till|until|valid|validity|upto|up to|from|when|get|enjoy|through|this|during|every|min|minimum|max|maximum|offers?|t&c|conditions?|your|only|and (?:get|enjoy|save|pay|receive|avail|earn|win)|"
        r"to|against|pay|use|spend|is|are|call|visit|details|now|in|of|purchase|throughout)\b|[-–—:]\s|\d{1,2}[-/:]\d|\d{1,2}\s*%))")
NAME = r"((?:\d{1,4}\+?\s+)?(?:any\s+)?[A-Za-z\u0980-\u09ff][\w&'’*./+, \u0980-\u09ff-]{1,70}?)"
AT = re.compile(rf"(?:\bat\b|@)\s*(?!\s*\d+(?:\.\d+)?\s*%){NAME}" + STOP, re.I)
ORDERS = re.compile(r"\b(?:on|from|for)\s+(?:all\s+|your\s+|any\s+|every\s+)*([A-Za-z][\w&'’.-]*(?:\s+[A-Z][\w&'’.-]*){0,3})\s+(?:orders?|purchases?|app|shopping|rides?|bookings?|tickets?|outlets?|bills?)\b", re.I)
FROM = re.compile(rf"(?:\bfrom|\bon)\s+(?!\s*\d){NAME}" + STOP)
HEAD = re.compile(r"^\s*([A-Z][\w&'’ .]{2,30}?)(?:\s+[Oo](?:ffer|FFER)s?)?\s*(?::|[-–—]\s)")
BN_AT = re.compile(r"([\u0980-\u09ff][\u0980-\u09ff\w ]{1,30}?)\s?[-–]\s?(?:এ|তে|এর)(?=\s|$|,)")
NOT_SHOP = re.compile(r"^(?:your|the|a|an|our|all|this|every|min\w*|max\w*|least|0|dear\b.*|(?:special |exclusive |eid |ramadan )?offers?|purchases?|spend\w*|transactions?|orders?|checkout|emi|jan\w*|feb\w*|mar(?:ch)?|apr\w*|may|jun\w*|jul\w*|aug\w*|sep\w*|oct\w*|nov\w*|dec\w*|"
                      r"(?:credit |debit )?cards?|t&c|hotline|details?|(?:mon|tues?|wednes|thurs?|fri|satur|sun)(?:days?)?\b.*|week(?:ends?|days?))$", re.I)

# What banks and their messages call themselves; whichever of them the person named their bank by, the rest mean the same
BANKS = (
    ("EBL", "eastern bank", "ইবিএল", "ইস্টার্ন ব্যাংক"), ("UCB", "ucbl", "united commercial bank", "ইউসিবি"), ("DBBL", "dutch bangla", "dutch bangla bank", "nexuspay", "ডাচ বাংলা"),
    ("MTB", "mutual trust bank", "এমটিবি"), ("Standard Chartered", "scb", "stanchart", "স্ট্যান্ডার্ড চার্টার্ড"),
    ("City Bank", "city", "citybank", "city bank amex", "amex", "american express", "সিটি ব্যাংক"), ("BRAC Bank", "brac", "bbl", "ব্র্যাক ব্যাংক"), ("Prime Bank", "pbl", "প্রাইম ব্যাংক"),
    ("Southeast Bank", "sebl", "southeast", "সাউথইস্ট ব্যাংক"), ("LankaBangla", "lanka bangla", "lbfl", "লংকাবাংলা"), ("Bank Asia", "ব্যাংক এশিয়া"), ("Dhaka Bank", "dbl", "ঢাকা ব্যাংক"),
    ("Trust Bank", "tbl", "ট্রাস্ট ব্যাংক"), ("One Bank", "obl", "ওয়ান ব্যাংক"), ("NCC Bank", "ncc", "এনসিসি"), ("NRB Bank",), ("NRBC Bank", "nrbc"), ("Premier Bank", "প্রিমিয়ার ব্যাংক"),
    ("Jamuna Bank", "যমুনা ব্যাংক"), ("EXIM Bank", "exim"), ("Standard Bank",), ("SBAC Bank", "sbac"), ("IFIC Bank", "ific", "আইএফআইসি"), ("AB Bank",), ("Mercantile Bank", "mbl"),
    ("Midland Bank", "mdb"), ("Meghna Bank",), ("Community Bank",), ("Islami Bank", "ibbl", "ইসলামী ব্যাংক"), ("SIBL", "social islami bank"), ("Al-Arafah", "al arafah", "aibl"),
    ("SJIBL", "shahjalal islami bank"), ("Commercial Bank of Ceylon", "cbc"), ("HSBC",), ("Sonali Bank", "সোনালী ব্যাংক"), ("Janata Bank",), ("Agrani Bank",), ("Pubali Bank", "পূবালী ব্যাংক"),
    ("Uttara Bank",), ("National Bank", "nbl"),
)
NAMES = [(x[0], {unicodedata.normalize("NFC", a.lower().replace("-", " ")) for a in x}) for x in BANKS]


@dataclass
class Read:
    kind: str = ""                  # an OfferKind value; "" when it doesn't say
    rate: Decimal = None
    fixed: Decimal = None           # "flat BDT 100 off"
    most: Decimal = None
    least: Decimal = None
    total: Decimal = None           # over every purchase together…
    times: int = None
    monthly: bool = False           # …both in a month, not in all
    until: date = None
    shop: str = ""
    note: str = ""
    who: str = ""                   # the form's "c-12" or "b-3"
    bank: str = ""                  # a bank it names that none of your cards is from
    today: date = None
    named: bool = False             # the message itself says which card (its number or its bank)

    @property
    def over(self):
        return bool(self.until and self.until < self.today)

    @property
    def any(self):
        return bool(self.kind or self.shop or self.until)

    @property
    def missing(self):
        """What the person has to look up, in words."""
        out = []
        if not self.shop:
            out.append(_("the shop"))
        if not self.kind:
            out.append(_("what you get"))
        elif self.kind in (OfferKind.OFF, OfferKind.BACK) and not (self.rate or self.fixed):
            out.append(_("how much you get"))
        if not self.until:
            out.append(_("the last day"))
        return out

    def initial(self):
        """The form's fields."""
        out = {k: getattr(self, k) for k in ("kind", "rate", "fixed", "most", "least", "total", "times", "monthly", "until", "shop", "note", "who")}
        return {k: v.normalize() if isinstance(v, Decimal) and v != v.to_integral() else int(v) if isinstance(v, Decimal) else v for k, v in out.items() if v}


# ── The pieces ───────────────────────────────────────────────────────────────

def _percent(text):
    """(rate, kind, "up to" said, where) of the first % that is a discount or cashback."""
    for m in PERCENT.finditer(text):
        rate = Decimal(m.group(1))
        after = text[m.end():m.end() + 40]
        if not 0 < rate <= 100 or TAX.match(after):
            continue
        near = re.split(r"[;\n]|\.\s", after)[0]
        a, b = re.search(CASHBACK, near, re.I), re.search(CUT, near, re.I)
        if a or b:
            kind = OfferKind.BACK if a and (not b or a.start() < b.start()) else OfferKind.OFF
        else:
            kind = OfferKind.BACK if re.search(CASHBACK, text, re.I) and not re.search(CUT, text, re.I) else OfferKind.OFF
        return rate, kind, bool(re.search(r"up\s?to\s*(?:an?\s*)?$|সর্বোচ্চ\s*$", text[:m.start()], re.I) or UNTIL_BN.match(after)), m.start()
    return None


def _sums(text, rate):
    """{"most", "least", "fixed"} and the caps for a month or a day, each amount told apart by the words around it."""
    out, caps, rows, end = {}, [], list(sm.AMOUNT.finditer(text)), 0
    for i, m in enumerate(rows):
        value = Decimal((m.group(1) or m.group(2)).replace(",", ""))
        before = re.split(r"[;\n]|\.\s(?=[A-Z])", text[max(end, m.start() - 60):m.start()])[-1]
        after = text[m.end():rows[i + 1].start() if i + 1 < len(rows) else m.end() + 60]
        end = m.end()
        if value <= 0:
            continue
        each = EACH.match(after) or EACH_BEFORE.search(before)
        if OR_MORE.match(after):
            what = "least"
        elif LOWER.match(after) or rate and re.search(r"\bor\s*$", before, re.I):
            what = "most"
        elif MOST.search(before) or UNTIL_BN.match(after):
            what = "most"
        elif not rate and GIVES.match(after):
            what = "fixed"
        elif LEAST.search(before):
            what = "least"
        elif not rate and GIVEN.search(before):
            what = "fixed"
        elif each and "most" in out:                       # "BDT 250 per transaction and BDT 500 per month"
            what = "most"
        else:
            continue
        if what == "most" and "most" in out:
            if each:
                word = next(x for x in each.groups() if x).lower()
                caps.append((value, "month" if "month" in word else "day" if "da" in word else "week" if "week" in word else "year"))
            continue
        out.setdefault(what, value)
    return out, caps


def _dates(text, today):
    """[(day, it's said to be the last one)], those that are when the money comes left out."""
    found, seen = [], text
    for word, n in MONTHS_BN.items():
        seen = re.sub(rf"(?<=\d)\s*(?:শে|ই|লা|রা|ঠা)?\s*{word}(?![\u0980-\u09ff])", f" {EN[n - 1]} ", seen)
    for rx, order in DATES:
        for m in rx.finditer(seen):
            g = dict(zip(order, m.groups()))
            month = sm.MONTHS[g["m"][:3].lower()] if g["m"].isalpha() else int(g["m"])
            year = int(g["y"]) + (2000 if len(g["y"]) == 2 else 0) if g.get("y") else None
            day = _real(year, month, int(g["d"]), today)
            before = seen[max(0, m.start() - 60):m.start()]
            if day and not NOT_END.search(before):
                found.append((day, bool(TILL.search(before) or UNTIL_BN.match(seen[m.end():]))))
        seen = rx.sub(lambda m: "#" * len(m.group(0)), seen)
    for m in WHOLE_MONTH.finditer(seen):
        month, year = sm.MONTHS[m.group(1)[:3].lower()], int(m.group(2)) if m.group(2) else None
        first = _real(year, month, 1 if month != today.month else today.day, today)
        if first:
            found.append((first.replace(day=monthrange(first.year, first.month)[1]), True))
    return found


def _real(year, month, day, today):
    """That date; with no year, the next time it comes — or the last, when it was under two months ago (an old message)."""
    try:
        if year:
            return date(year, month, day)
        this = date(today.year, month, day)
        if this < today - timedelta(days=60):
            return date(today.year + 1, month, day)
        before = date(today.year - 1, month, day)
        return before if this > today and today - before <= timedelta(days=60) else this
    except ValueError:
        return None


def _until(text, today):
    found = _dates(text, today)
    if found:
        return max([d for d, last in found if last] or [d for d, last in found])
    if re.search(r"\btoday only\b|\bonly today\b|শুধু আজ|আজই শেষ", text, re.I):
        return today
    if THIS_MONTH.search(text):
        return today.replace(day=monthrange(today.year, today.month)[1])
    return None


def _clean(name):
    name = re.sub(r"\s+", " ", name).strip(" .,-*/&+")
    name = re.sub(r"\s+(?:and|or|the|orders?)$" if re.match(r"\d|any\b", name, re.I) else r"\s+(?:and|or|the|outlets?|stores?|orders?)$", "", name, flags=re.I)
    return name


def _bank_word(name):
    said = _words(name)
    return any(re.search(rf"(?:^| ){re.escape(a)}(?: |$)", said) and len(said.split()) <= len(a.split()) + 2 for _show, names in NAMES for a in names)


def _shop(text, known=()):
    for rx in (AT, ORDERS, FROM, BN_AT):
        for m in rx.finditer(text):
            name = _clean(m.group(1))
            if len(name) < 2 or NOT_SHOP.match(name) or _bank_word(name) or re.fullmatch(r"[\d\W]+", name):
                continue
            return sm.nice(name)[:80]
    said = f" {_words(text)}"
    for name in known:                                     # a shop you've written down before
        w = _words(name)
        if len(w) >= 3 and f" {w}" in said:
            return name[:80]
    m = HEAD.match(text)
    if m and not NOT_SHOP.match(m.group(1)) and not _bank_word(m.group(1)) and not PERCENT.search(m.group(1)) and len(m.group(1).split()) <= 3:
        return sm.nice(_clean(m.group(1)))[:80]
    return ""


def _weekdays(text):
    """"Fridays", "Fri–Sat": the days it's on, 0 Monday … 6 Sunday."""
    got = [i for i, rx in enumerate(DAYS) if re.search(rf"\b{rx}(?:day)?s?\b", text, re.I)] if re.search(r"day\b|days\b|fri|every", text, re.I) else []
    # "sat", "sun" and "mon" are words of their own: count them only beside another day or written in full
    got = [i for i in got if re.search(rf"\b{DAYS[i]}days?\b", text, re.I) or re.search(rf"\b(?:every|on|only)\s+{DAYS[i]}\b|\b{DAYS[i]}\s*(?:-|–|&|to|,|/)\s*(?:{'|'.join(DAYS)})|(?:{'|'.join(DAYS)})(?:day)?\s*(?:-|–|&|to|,|/)\s*{DAYS[i]}\b", text, re.I)]
    if not got:
        got = [i for i, w in enumerate(DAYS_BN) if w in text]
    span = re.search(rf"\b({'|'.join(DAYS)})(?:day)?s?\s*(?:-|–|to)\s*({'|'.join(DAYS)})(?:day)?s?\b", text, re.I)
    if span and len(got) == 2:                             # Sunday to Thursday: the days between too
        at = [next(i for i, rx in enumerate(DAYS) if re.fullmatch(rx, g, re.I)) for g in span.groups()]
        got = [(at[0] + n) % 7 for n in range((at[1] - at[0]) % 7 + 1)]
    return got if 0 < len(got) < 7 else []


def _often(text):
    """(how many times, "month" · "day" · "week" · "" for in all), or None."""
    m = OFTEN.search(text)
    if not m:
        return None
    n = int(m.group(2)) if m.group(2) else 2 if m.group(1).lower() in ("twice", "two times") else 1
    per = (m.group(3) or "").lower()
    if n and (per or n > 1 or re.search(r"only|per|maximum|max", text[max(0, m.start() - 12):m.end() + 6], re.I)):
        return n, per if per in ("month", "day", "week") else ""
    return None


def _limits(text, caps):
    """{"total", "times", "monthly"}: what it can give over all the purchases, when that's for a month or for the whole offer (not a day or a week)."""
    total, often = next((v for v, each in caps if each == "month"), None), _often(text)
    times = often[0] if often and often[1] in ("month", "") else None
    if total and times and often[1] != "month":              # one for a month, the other for all of it: only the money is followed
        times = None
    return {"total": total, "times": times, "monthly": bool(total or times and often[1] == "month")}


def _note(text, kind, up_to, caps):
    """The small print worth keeping, short: it's shown beside the offer at the shop."""
    out = []
    if up_to:
        out.append(_("“up to”: some shops give less"))
    days = _weekdays(text)
    if days:
        run = len(days) > 2 and all((b - a) % 7 == 1 for a, b in zip(days, days[1:]))
        out.append(_("only on %(d)s") % {"d": f"{WEEKDAYS[days[0]]}–{WEEKDAYS[days[-1]]}" if run else ", ".join(str(WEEKDAYS[i]) for i in days)})
    elif WEEKEND.search(text):
        out.append(_("weekends only"))
    for value, each in caps:
        out.append({"month": _("%(a)s a month at most"), "day": _("%(a)s a day at most"), "week": _("%(a)s a week at most"), "year": _("%(a)s a year at most")}[each] % {"a": money(value)})
    m = CODE.search(text)
    if m and (code := next(x for x in m.groups() if x)) and (code.isupper() or any(ch.isdigit() for ch in code)):
        out.append(_("code %(c)s") % {"c": code})
    if often := _often(text):
        words = ngettext("%(n)s time", "%(n)s times", often[0]) % {"n": often[0]}
        out.append({"month": _("%(t)s a month"), "day": _("%(t)s a day"), "week": _("%(t)s a week")}.get(often[1], _("%(t)s in all")) % {"t": words})
    if FIRST.search(text):
        out.append(_("the first purchase only"))
    if ONLINE.search(text) and not IN_SHOP.search(text) and re.search(r"online (?:only|purchase|order|payment|transaction)|(?:through|via|using|on)\s+(?:the\s+)?(?:\w+\s+)?(?:app|website)\b|only (?:on|for) online|অনলাইন", text, re.I):
        out.append(_("online only"))
    if kind == OfferKind.EMI and (months := [int(x) for x in MONTHS_LONG.findall(text) if 2 <= int(x) <= 60]):
        out.append(_("up to %(n)s months") % {"n": max(months)})
    note = ""
    for x in out:
        if len(note) + len(x) + 2 <= 200:
            note = f"{note}, {x}" if note else x
    return note


# ── Whose card ───────────────────────────────────────────────────────────────

def _words(text):
    return " ".join(re.findall(r"[^\W_]+(?:[\u0980-\u09ff\u200c\u200d]+[^\W_]*)*", (text or "").lower()))


def _aliases(name):
    """Every way a bank you named "EBL" (or "Eastern Bank Ltd") may be written."""
    said = re.sub(r"\b(?:ltd|limited|plc|the)\b", " ", _words(name))
    said = " ".join(said.split())
    out = {said} if said else set()
    for _show, names in NAMES:
        if said in names or said.removesuffix(" bank") in names or f"{said} bank" in names:
            out |= names
    return out


def _who(text, cards, last4):
    """("c-12" or "b-3" or "", the message names it, a bank that isn't one of yours)."""
    mine = [c for c in cards if c.last4 and c.last4 in last4]
    if len(mine) == 1:
        return f"c-{mine[0].pk}", True, ""
    said = f" {_words(text)} "
    has = lambda a: f" {a} " in said or f" {a}s " in said
    banks = {}
    for c in cards:
        if c.bank_id:
            banks.setdefault(c.bank_id, []).append(c)
    named = [(pk, rows) for pk, rows in banks.items() if any(has(a) for a in _aliases(rows[0].bank.name))]
    if len(named) == 1:
        pk, rows = named[0]
        if len(rows) == 1:
            return f"c-{rows[0].pk}", True, ""
        bank = _aliases(rows[0].bank.name)
        kinds = {c.pk: {w for w in _words(f"{c.name} {c.network.name if c.network_id else ''}").split() if len(w) >= 4 and w not in bank and w not in ("card", "credit", "bank") and has(w)} for c in rows}
        best = max(len(x) for x in kinds.values())
        top = [k for k, x in kinds.items() if len(x) == best]
        return (f"c-{top[0]}", True, "") if best and len(top) == 1 else (f"b-{pk}", True, "")
    if named:
        return "", False, ""
    other = next((show for show, names in NAMES if any(has(a) for a in names if a != "city")), "")
    by_name = [c for c in cards if len(_words(c.name)) >= 3 and has(_words(c.name))]
    if len(by_name) == 1:
        return f"c-{by_name[0].pk}", True, ""
    if other:
        return "", False, other
    return (f"c-{cards[0].pk}", False, "") if len(cards) == 1 else ("", False, "")


def read(text, today, cards=(), known=()):
    text = unicodedata.normalize("NFC", sm._ascii(text or "")[:LONGEST])            # ড় is written in two ways; this file's way is NFC
    out = Read(today=today)
    got, bogo, emi = _percent(text), BOGO.search(text), EMI.search(text)
    first = min((x for x in ((got[3], "rate") if got else None, (bogo.start(), "bogo") if bogo else None, (emi.start(), "emi") if emi else None) if x), default=None)
    sums, caps = _sums(text, got[0] if got else None)
    if first and first[1] == "rate":
        out.rate, out.kind = got[0], got[1]
    elif sums.get("fixed") and not (first and first[0] < 25):
        out.fixed, out.kind = sums["fixed"], OfferKind.BACK if re.search(CASHBACK, text, re.I) else OfferKind.OFF
    elif first:
        out.kind = {"bogo": OfferKind.BOGO, "emi": OfferKind.EMI}[first[1]]
    elif re.search(CASHBACK, text, re.I):
        out.kind = OfferKind.BACK
    elif re.search(CUT, text, re.I):
        out.kind = OfferKind.OFF
    out.kind = str(getattr(out.kind, "value", out.kind))
    if out.kind in (OfferKind.OFF, OfferKind.BACK) and not out.fixed:
        out.most = sums.get("most")
    out.least = sums.get("least")
    out.until = _until(text, today)
    out.shop = _shop(text, known)
    out.note = _note(text, out.kind, bool(out.rate and got[2]), caps if out.rate else [])
    for k, v in _limits(text, caps if out.rate else []).items():
        setattr(out, k, v)
    out.who, out.named, out.bank = _who(text, list(cards), sm._digits(text))
    return out


def read_for(user, text, today):
    """`read`, with your cards and the shops you've written down before."""
    cards = [c for c in Card.objects.filter(user=user, is_active=True).select_related("bank", "network").order_by(*serials.first("name")) if c.usable]
    known = list(CardOffer.objects.filter(user=user).values_list("shop", flat=True))
    known += [n for n in CardEntry.objects.filter(card__user=user, kind=EntryKind.SPEND).exclude(note="").order_by("-date").values_list("note", flat=True)[:300] if len(n) <= 40]
    return read(text, today, cards, list(dict.fromkeys(known)))

