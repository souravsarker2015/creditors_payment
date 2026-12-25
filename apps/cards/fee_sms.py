"""The charge check, filled in from SMS: a month of bKash, Nagad, Rocket or Upay messages pasted together, each found among the
records, with the charge the message says beside the one written down.

A wallet's message ("… Tk 5,000.00 … successful. Fee Tk 9.25. Balance … TrxID …") says what the wallet took for money sent out of
it. A bank's message about money sent from a card to a wallet says it only when the amount is above what arrived: the difference
is the charge. Money that came in, cash outs, shops and mobile recharge aren't card money moving, so they are left out.

A message is matched by its amount and day (within NEAR_DAYS), not by its wording: how each wallet words a card bill isn't fixed.
Nothing is changed before it's looked over (rows → save). The text is only read, never kept.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.db import transaction
from django.urls import reverse

from apps.wallets.models import Wallet, WalletKind

from . import charge_check as cc
from . import charges as ch
from . import guard
from . import sms as sm
from .models import Card, CardEntry, EntryKind, MoveWay

ZERO = Decimal(0)
MANY = 150                       # messages read from one paste: a busy month has them all in it
MANY_CHARS = 60000
NEAR_DAYS = 2                    # an SMS and its record can be this far apart
MOST = Decimal("0.06")           # a bank takes up to about 3.5% with VAT: more above the amount than this is another transaction
CUR, NUM = sm.CUR, sm.NUM

FEE = re.compile(rf"(?:\bfees?\b|\bcharges?\b|চার্জ|ফি)\s*(?:amount|of|is|was)?\s*[:=]?\s*(?:{CUR})?[\s.:]*({NUM})(?![\d/-])", re.I)
FREE = re.compile(r"\b(?:no|without)\s+(?:fee|charge)|\bfree of charge", re.I)
TRX = re.compile(r"\b(?:trx|txn|transaction|trans)\.?\s*(?:id|no)\.?\s*[:#]?\s*([A-Z0-9]{3,20})\b", re.I)
END = re.compile(r"(\b(?:trx|txn)\.?\s*id\s*[:#]?\s*[A-Z0-9]{3,20}\.?(?:\s*(?:at|on|date\s*:?)\s*\d{1,2}[-/][\w/-]+(?:[ ,]+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[ap]m)?)?)?\.?)[ \t]+(?=[A-Z\u0980-\u09ff])", re.I)
START = re.compile(r"^\W*(?:cash (?:in|out)|send money|payment|bill (?:pay|success)|you(?:r| have)\b|money (?:received|sent)|add money|fund transfer|transfer|dear\b|"
                   r"mobile recharge|received\b|প্রিয়|(?:tk|bdt|৳)[\s.]*\d[\d,.]*\s+(?:received|has been|debited|credited|sent))", re.I)
WALLET = re.compile(r"\b(?:trx|txn)\.?\s*id\b|\bbkash\b.{0,20}\b(?:account|a/c)\b|\buddokta\b", re.I)
IN = re.compile(r"^\W*(?:cash in\b|(?:you have |money )?received\b|add(?:ed)? money|(?:tk|bdt|৳)[\s.]*[\d,.]+\s+received\b)|you have received|\bcashback\b|remittance", re.I)
NOT_CARD = re.compile(r"cash ?out|mobile recharge|recharge request|send money (?:tk|bdt|৳|success)[^\n]{0,30}|\bagent\b|uddokta", re.I)
TO_CARD = re.compile(r"credit ?card|\bcard\b[^.\n]{0,12}\bbill|\b(?:visa|master ?card|amex)\b", re.I)
TO_DEBIT = re.compile(r"debit ?card", re.I)
TO_BANK = re.compile(r"\bto\b[^.\n]{0,30}\bbank\b|bank (?:transfer|account)|transfer to bank|\ba/c\b.{0,12}\bbank\b", re.I)
NAMES = (("bkash", r"bkash|বিকাশ"), ("nagad", r"nagad|নগদ"), ("rocket", r"rocket|রকেট"), ("upay", r"upay|উপায়"))


@dataclass
class Msg:
    amounts: list
    day: object = None
    fee: Decimal = None                 # None: it doesn't say
    trx: str = ""
    bank: bool = False                  # a bank's message about a card (else the wallet's own)
    way: str = ""                       # what the wording points to, "" when it doesn't say
    wallet: str = ""                    # …and which wallet
    last4: list = field(default_factory=list)
    start: str = ""                     # its first words, to know it by


def split(text):
    """A paste → each message's text. A new one starts after an empty line, at the way such messages start, or right after a TrxID."""
    text = END.sub(r"\1\n", sm._ascii(text or "")[:MANY_CHARS].replace("\r", "\n"))
    out, now = [], []

    def whole():
        joined = " ".join(now)
        return sm.AMOUNT.search(joined) and (TRX.search(joined) or sm.IT.search(joined))

    for line in (x.strip() for x in text.split("\n")):
        if now and (not line and whole() or line and START.match(line) and sm.AMOUNT.search(" ".join(now))):
            out.append("\n".join(now))
            now = []
        if line:
            now.append(line)
    if now:
        out.append("\n".join(now))
    return out[:MANY]


def read(text, today):
    """Msg, or None: nothing in it about money that could have gone out of a wallet or a card."""
    if sm.OTP.search(text) or sm.REFUSED.search(text) or sm.BACK.search(text):
        return None
    amounts = sm._amounts(text, sm.AMOUNT, re.compile(sm.NOT_NEW.pattern + "|" + sm.FEE_BESIDE.pattern, re.I), sm.IT, only=True)
    trx, wallet = TRX.search(text), WALLET.search(text)
    if not amounts or IN.search(text) or NOT_CARD.search(text):
        return None
    fee = FEE.search(text)
    out = Msg(amounts, sm._day(text, today), trx=trx.group(1).upper() if trx else "", bank=not wallet, last4=sm._digits(text), start=" ".join(text.split())[:70])
    if fee or FREE.search(text):
        out.fee = Decimal(fee.group(1).replace(",", "")) if fee else ZERO
    out.wallet = next((n for n, rx in NAMES if re.search(rx, text, re.I)), "")
    if not out.bank:
        out.way = MoveWay.DEBIT if TO_DEBIT.search(text) else MoveWay.BILL if TO_CARD.search(text) else MoveWay.BANK if TO_BANK.search(text) else ""
    elif sm.PAID.search(text) or not out.wallet and not sm.CASH.search(text) or re.search(r"\ba/?c\b|\baccount\b", text, re.I) and not re.search(r"card", text, re.I):
        return None                     # a bill payment the bank got, a purchase, the bank account's own messages
    return out


@dataclass
class Row:
    """One message found among the records."""
    msg: Msg
    move: object                        # CardEntry or Transfer
    line: cc.Line
    month: object
    fee: Decimal = None                 # what the message says was taken; None: it doesn't

    @property
    def key(self):
        return f"{'e' if isinstance(self.move, CardEntry) else 't'}{self.move.pk}"

    @property
    def same(self):
        return self.fee is not None and self.fee == self.move.fee

    @property
    def fee_text(self):
        return f"{self.fee:.2f}" if self.fee is not None else ""


@dataclass
class Loose:
    """A message about a card bill or a transfer that isn't written down."""
    msg: Msg
    url: str = ""


@dataclass
class Found:
    rows: list = field(default_factory=list)
    loose: list = field(default_factory=list)
    out: int = 0                        # messages about something else
    total: int = 0

    @property
    def differ(self):
        return [r for r in self.rows if r.fee is not None and not r.same]

    @property
    def same(self):
        return [r for r in self.rows if r.same]

    @property
    def silent(self):
        return [r for r in self.rows if r.fee is None]


def _months(start, msgs, today):
    """The months to look in: the page's own, and those the messages are from."""
    first, this = cc._first(today), today.replace(day=1)
    days = [d for m in msgs if m.day for d in (m.day - timedelta(days=NEAR_DAYS), m.day)]
    return sorted({start} | {d.replace(day=1) for d in days if first <= d.replace(day=1) <= this})


def _charge(msg, move, way):
    """(does this message fit this record?, the charge it says)"""
    if msg.bank != (way == MoveWay.IN):
        return False, None
    if not msg.bank:
        for a in msg.amounts:
            if a == move.amount or msg.fee and a == move.amount + msg.fee:       # some say the amount with the charge in it
                return True, msg.fee
        return False, None
    for a in msg.amounts:
        if a == move.amount:
            return True, msg.fee
        if move.amount < a <= move.amount * (1 + MOST):
            return True, a - move.amount
    return False, None


def find(user, text, start, today):
    """Found: every message of the paste matched to a record, the nearest day first, each record once."""
    texts = split(text)
    msgs, seen, out = [], set(), Found(total=len(texts))
    for t in texts:
        m = read(t, today)
        if m is None or m.trx and m.trx in seen:
            out.out += 1
            continue
        seen.add(m.trx)
        msgs.append(m)
    book = ch.Book(user)
    moves = [(mv.obj, ln, month) for month in _months(start, msgs, today) for ln in cc.lines(user, month, book) for mv in ln.moves]
    pairs = []
    for i, m in enumerate(msgs):
        for j, (obj, ln, month) in enumerate(moves):
            gap = abs((m.day - obj.date).days) if m.day else 0
            if gap > NEAR_DAYS or not m.day and month != start:
                continue
            fits, fee = _charge(m, obj, ln.way)
            if not fits:
                continue
            off = (m.wallet and m.wallet not in ln.wallet.name.lower(), m.way and m.way != ln.way,
                   bool(m.last4) and isinstance(obj, CardEntry) and bool(obj.card.last4) and obj.card.last4 not in m.last4)
            pairs.append(((sum(map(bool, off)), gap, i, j), fee))
    used_m, used_r = set(), set()
    for (_off, _gap, i, j), fee in sorted(pairs, key=lambda p: p[0]):
        if i in used_m or j in used_r:
            continue
        used_m.add(i)
        used_r.add(j)
        out.rows.append(Row(msgs[i], *moves[j], fee))
    out.rows.sort(key=lambda r: (r.same, r.move.date, r.move.pk))
    wallets = {w.name.lower(): w for w in Wallet.objects.filter(user=user, kind=WalletKind.MOBILE, is_active=True)}
    for i, m in enumerate(msgs):
        if i in used_m:
            continue
        if m.way or m.bank and m.wallet:
            out.loose.append(Loose(m, _record_url(m, wallets)))
        else:
            out.out += 1
    return out


def _record_url(m, wallets):
    """The form to write it down, filled in from the message."""
    q = {"amount": m.amounts[0]}
    w = next((w for n, w in wallets.items() if m.wallet and m.wallet in n), None) or (next(iter(wallets.values())) if len(wallets) == 1 else None)
    if w:
        q["wallet"] = w.pk
    if m.day:
        q["date"] = m.day.isoformat()
    if m.fee is not None:
        q["took"] = m.fee
    if m.bank:
        return reverse("card_entry_new", args=[EntryKind.CASH]) + "?" + urlencode(q)
    return reverse("card_entry_new", args=[EntryKind.PAY]) + "?" + urlencode({**q, "route": ch.ROUTE_OF[m.way]})


# ── Saving what was looked over ──

def posted(post):
    """{a record's key: the charge said for it} — the ticked ones only. ValueError when one isn't an amount."""
    out = {}
    for key in post.getlist("row"):
        if not re.fullmatch(r"[et]\d{1,18}", key) or not post.get(f"on-{key}"):
            continue
        try:
            fee = Decimal((post.get(f"fee-{key}") or "").replace(",", "").strip())
        except InvalidOperation:
            raise ValueError(key) from None
        if not fee.is_finite() or fee < 0:
            raise ValueError(key)
        out[key] = ch.q(fee)
    return out


@dataclass
class Saved:
    checked: int = 0                    # records looked at
    changed: int = 0                    # …whose charge was put right
    lines: list = field(default_factory=list)      # the lines of the check filled in whole
    month: object = None                # where to look now
    bad: object = None                  # a record the charge can't be right for (more than what moved)


def save(user, fees, months, today):
    """Each record gets exactly the charge its message said; a line of the check whose every record was found is filled in too.
    guard.OverLimit when a card's charge no longer fits under its limit: then nothing is changed."""
    out, first = Saved(), cc._first(today)
    months = [m for m in months if first <= m <= today.replace(day=1)]
    found = defaultdict(list)
    for month in months:
        for ln in cc.lines(user, month):
            for mv in ln.moves:
                key = f"{'e' if isinstance(mv.obj, CardEntry) else 't'}{mv.obj.pk}"
                if key in fees:
                    found[month, ln.key].append((ln, mv.obj, fees[key]))
    todo = [x for rows in found.values() for x in rows]
    out.bad = next((obj for _ln, obj, fee in todo if fee > obj.amount), None)
    if out.bad or not todo:
        return out
    cards = {obj.card_id for ln, obj, _fee in todo if ln.way == MoveWay.IN}
    with transaction.atomic(), guard.within(Card.objects.filter(pk__in=cards), min(obj.date for _ln, obj, _fee in todo)):
        for _ln, obj, fee in todo:
            out.checked += 1
            out.changed += cc.set_fee(obj, fee)
        for (month, key), rows in found.items():
            line = next((x for x in cc.lines(user, month) if x.key == key), None)
            if line is not None and len(rows) == len(line.moves):
                cc.answer(user, month, line, line.recorded)
                out.lines.append(line)
    out.month = min(found)[0] if len({m for m, _k in found}) == 1 else max(m for m, _k in found)
    return out
