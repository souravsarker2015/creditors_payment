"""The pay plan kept ready: what takes long to work out is kept, and the page opens at once.

The plan itself is quick. The page also asks "and with ৳5,000 more? and ৳10,000? and without bKash?": the same plan made 40 to 90
times. Those answers are kept in the cache (`keep`) under a fingerprint of everything they were worked out from (`mark`): every
field of plan.Setup — each card, bill, merchant, charge, today's date — the amounts asked for, the language and the code itself.
So an answer can't be an old one: record anything, change any setting, and the fingerprint is another one. Nothing has to be cleared,
and nothing is trusted that the database didn't say again just now. What can't be put in a fingerprint isn't kept, only worked out.

Kept without the records in it (cards, merchants, wallets are put back from the Setup at hand: _Pickler), packed, for KEEP_FOR.
After something changes the worker makes the answers before you ask for them (`later` → tasks.plan_ready → `warm`): a record saved
or deleted (`_changed`), and anything else a page saved (`PlanReadyMiddleware` — many settings are kept with an update(), which tells
nobody). Every hour it looks again (core/jobs.py), for what the jobs changed and for the new day. No worker: the first opening works
them out, as before.
"""
import contextvars
import dataclasses
import hashlib
import io
import logging
import pickle
import zlib
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from django.core.cache import cache
from django.db import models
from django.utils import translation
from django.utils.functional import Promise

log = logging.getLogger(__name__)
KEEP_FOR = 60 * 60 * 26          # a day and a bit: tomorrow's plan is another one
MOST = 200_000                   # bytes: a bigger answer isn't worth the memory (the server has 1 GB)
WAIT = 4                         # seconds after a change before the worker begins: several records are often saved together
MISSING = object()
_busy = contextvars.ContextVar("plan_answer_being_made", default=False)


class Skip(Exception):
    """Something in it has no fingerprint, or can't be put back: not kept."""


# ── The fingerprint ──────────────────────────────────────────────────────────

# worked out from the rest as it goes, not something it's worked out from
# …and what a record keeps that the plan never asks: a reminder you sent doesn't make it another plan
UNASKED = {("cards.Merchant", "reminded_on"), ("cards.Merchant", "mail_sent"), ("cards.Merchant", "text_sent")}
LEAVE = {("Setup", "memo"), ("Setup", "marked"), ("Setup", "keep"), ("Purses", "known"), ("Purses", "best")}


def _put(x, add, seen):
    if x is None or isinstance(x, (bool, int, float)):
        add(repr(x))
    elif isinstance(x, (str, Promise)):
        x = str(x)
        add(f"s{len(x)}:{x}")
    elif isinstance(x, Decimal):
        add(f"d{x}")
    elif isinstance(x, (date, time)):                       # (a datetime is a date)
        add(f"t{x.isoformat()}")
    elif isinstance(x, timedelta):
        add(f"l{x.total_seconds()}")
    elif isinstance(x, (list, tuple)):
        add("[")
        for v in x:
            _put(v, add, seen)
        add("]")
    elif isinstance(x, dict):                               # in its own order: the plan may go by it
        add("{")
        for k, v in x.items():
            _put(k, add, seen)
            _put(v, add, seen)
        add("}")
    elif isinstance(x, (set, frozenset)):
        rows = []
        for v in x:
            row = []
            _put(v, row.append, seen)
            rows.append("".join(row))
        add("<" + "|".join(sorted(rows)) + ">")
    elif isinstance(x, models.Model):
        _put_record(x, add, seen)
    elif dataclasses.is_dataclass(x) and not isinstance(x, type):
        name = type(x).__name__
        add(f"({name}")
        for f in dataclasses.fields(x):
            if (name, f.name) not in LEAVE:
                _put(getattr(x, f.name), add, seen)
        add(")")
    elif type(x).__name__ == "Book":                        # charges.Book reads what it needs as it's asked: all of it now
        add("(Book")
        for part in (x.exclude, x.rules, x._fees, x._last, x._card_rates, x._moved):
            _put(part, add, seen)
        add(")")
    else:
        raise Skip(type(x).__name__)


def _put_record(x, add, seen):
    if x.pk is None:
        raise Skip(f"{type(x).__name__} not saved")
    key = (x._meta.label, x.pk)
    add(f"m{key[0]}:{key[1]}")
    if seen.get(key) is x:
        return
    seen.setdefault(key, x)
    for f in x._meta.concrete_fields:
        if (key[0], f.name) in UNASKED:
            continue
        v = x.__dict__.get(f.attname, "—")
        _put(v if isinstance(v, (type(None), bool, int, float, str, Decimal, date, time, list, dict)) else str(v), add, seen)


@lru_cache(maxsize=1)
def code():
    """The code that works it out: a new version of the app never reads what an older one kept."""
    h = hashlib.blake2b(digest_size=12)
    for f in sorted(Path(__file__).parent.glob("*.py")):
        h.update(f.read_bytes())
    return h.hexdigest()


def mark(setup):
    """(fingerprint, {(model, pk): record}) of a Setup — None when it can't have one."""
    if setup.marked is None:
        parts, seen = [], {}
        try:
            _put(setup, parts.append, seen)
            setup.marked = (hashlib.blake2b("\x1f".join(parts).encode(), digest_size=16).hexdigest(), seen)
        except Skip as e:
            log.warning("the pay plan isn't kept ready: %s", e)
            setup.marked = ()
    return setup.marked or None


# ── Kept, and put back ───────────────────────────────────────────────────────

class _Pickler(pickle.Pickler):
    def __init__(self, out, setup, seen):
        super().__init__(out, protocol=5)
        self.setup, self.seen = setup, seen

    def persistent_id(self, x):
        if isinstance(x, models.Model):
            key = (x._meta.label, x.pk)
            if key not in self.seen:
                raise Skip(f"{key[0]} isn't in the setup")
            return key
        if type(x).__name__ == "Setup":
            if x is not self.setup:
                raise Skip("another setup")
            return "setup"
        return None


class _Unpickler(pickle.Unpickler):
    def __init__(self, data, setup, seen):
        super().__init__(data)
        self.setup, self.seen = setup, seen

    def persistent_load(self, key):
        return self.setup if key == "setup" else self.seen[key]


def _pack(x, setup, seen):
    out = io.BytesIO()
    _Pickler(out, setup, seen).dump(x)
    return zlib.compress(out.getvalue(), 1)


def _open(data, setup, seen):
    return _Unpickler(io.BytesIO(zlib.decompress(data)), setup, seen).load()


def keep(setup, name, args, make):
    """`make()` — or what it gave before for the very same `setup`, `name` and `args` (whatever else it depends on goes in there).
    Only for a Setup read from the database (plan.prepare), and only the outer one of two: what's asked inside is part of it."""
    if not getattr(setup, "keep", False) or _busy.get():
        return make()
    key = None
    try:
        if (m := mark(setup)) is not None:
            parts = []
            _put((name, args, translation.get_language()), parts.append, {})
            key = "plan:" + hashlib.blake2b("\x1f".join([code(), m[0], *parts]).encode(), digest_size=20).hexdigest()
            data = cache.get(key)
            if data is not None:
                return _open(data, setup, m[1])
    except Skip:
        key = None
    except Exception:  # noqa: BLE001 — the cache is down, or what it had is broken: worked out again
        log.exception("reading a kept plan")
    token = _busy.set(True)
    try:
        out = make()
    finally:
        _busy.reset(token)
    if key:
        try:
            data = _pack(out, setup, m[1])
            if len(data) <= MOST:
                cache.set(key, data, KEEP_FOR)
        except Skip as e:
            log.info("%s isn't kept: %s", name, e)
        except Exception:  # noqa: BLE001
            log.exception("keeping a plan")
    return out


# ── Made before it's asked for ───────────────────────────────────────────────

def warm(user, today=None):
    """Work out what the plan page and the check page ask, so it's there when they're opened. In the person's language."""
    from django.utils import timezone

    from apps.accounts.models import UserProfile

    from . import check as ck
    from . import plan as pl
    from . import practice as pc
    from . import services as sv
    from . import views
    from .models import Merchant

    today = today or timezone.localdate()
    profile = UserProfile.objects.filter(user=user).first()
    if profile is None:
        return False
    with translation.override(profile.language or "en"):
        states = sv.states(user, today)
        if not states:
            return False
        setup = pl.prepare(user, today, states)
        monthly, overrides = pl.saved(profile, today)
        plan = pl.simulate_kept(setup, monthly, overrides)
        views.plan_answers(user, setup, plan, monthly, overrides, today, states, profile.card_plan or {})
        # what the check page shows before an amount is typed: how much each card can take, with the merchant it starts on
        merchants = [(m, sv.merchant_rate(m)) for m in Merchant.objects.filter(user=user, is_active=True)]
        board = pl.merchant_board(user, merchants, states, profile.card_plan, today) if merchants else []
        first = board[0].merchant if board else None
        ck.check(user, today, Decimal(0), dict(merchants).get(first, Decimal(0)), first, None, states=states)
        if plan.bills and setup.board:                                   # practice: each merchant stopping
            pc.every(setup, plan, monthly, overrides)
    return True


def warm_all(today=None):
    """Everyone's with a card in use. How many were made."""
    from django.contrib.auth import get_user_model

    n = 0
    for user in get_user_model().objects.filter(is_active=True, cards__is_active=True).distinct():
        try:
            n += warm(user, today)
        except Exception:  # noqa: BLE001 — the next person's
            log.exception("the pay plan of user %s", user.pk)
    return n


def later(user_id):
    """Something the plan is made from has changed: let the worker make it again, once, in a few seconds. Never in the way."""
    try:
        from apps.core.jobs import background

        if not user_id or not background() or not cache.add(f"plan-soon:{user_id}", 1, WAIT):
            return False
        from apps.core.tasks import plan_ready

        plan_ready.apply_async(args=[user_id], countdown=WAIT, retry=False)
        return True
    except Exception:  # noqa: BLE001
        log.exception("asking for the pay plan to be made ready")
        return False


def _owner(x):
    """Whose plan a record belongs to."""
    for path in (("user_id",), ("card", "user_id"), ("merchant", "user_id"), ("wallet", "user_id")):
        at = x
        for name in path:
            at = getattr(at, name, None)
        if at:
            return at
    return None


def _changed(sender, instance, raw=False, **kwargs):
    if raw or sender._meta.label not in WATCHED:
        return
    from django.db import transaction

    if (who := _owner(instance)):
        transaction.on_commit(lambda: later(who), robust=True)


class PlanReadyMiddleware:
    """You saved something: the pay plan is made again in the background, so it's there when you open it. (One that stays the same is
    found by its fingerprint: that costs next to nothing.) Not after the farm's and Productivity's pages: the plan has nothing from there."""
    NOT = ("/business/", "/work/", "/notifications/", "/people/remind/", "/people/promise/", "/people/contact/", "/household/messages/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if request.method == "POST" and response.status_code < 400 and not request.path.startswith(self.NOT):
            user = getattr(request, "user", None)
            if user is not None and user.is_authenticated:
                later(user.pk)
        return response


WATCHED = {"cards.Card", "cards.MerchantClaim", "cards.CardEntry", "cards.Merchant", "cards.MerchantReturn", "cards.EmiPlan", "cards.CardRepeat", "cards.MoveFee",
           "cards.MfsFees", "wallets.Wallet", "wallets.Transfer", "accounts.UserProfile"}


def connect():
    from django.db.models.signals import post_delete, post_save

    post_save.connect(_changed, dispatch_uid="plan-ready-save")
    post_delete.connect(_changed, dispatch_uid="plan-ready-delete")
