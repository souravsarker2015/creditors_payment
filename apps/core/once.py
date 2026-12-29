"""Ask the database once per page. One page can need the same answer in many places (the wallets' balances, the server's
settings): the first asks, the rest get what it was told.

Only while a page is being read (GET), and never past a change: anything written to the database, by anyone in this request,
forgets every answer. So a figure can't be older than the last save, and nothing is kept from one page to the next.
Outside a page (jobs, tests, a form being saved) every call asks, as if this weren't here.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.db import connection

READS = ("SELECT", "WITH", "SAVEPOINT", "RELEASE", "EXPLAIN")
_told = ContextVar("once", default=None)


def _watch(execute, sql, params, many, context):
    try:
        return execute(sql, params, many, context)
    finally:
        told = _told.get()
        if told and not str(sql).lstrip()[:9].upper().startswith(READS):
            told.clear()


@contextmanager
def page():
    token = _told.set({})
    try:
        with connection.execute_wrapper(_watch):
            yield
    finally:
        _told.reset(token)


def once(key, ask):
    """`ask()`, or what it answered before on this page. Give back a copy if whoever gets it may change it."""
    told = _told.get()
    if told is None:
        return ask()
    if key not in told:
        answer = ask()                # (asking may write, which forgets the rest: so it's kept after)
        told[key] = answer
    return told[key]


def rows_of(obj, name, ask):
    """The rows that belong to `obj` (a card's entries…), read once per page: a list of your own each time, the rows in it
    shared. Kept for this very object, not another one read of the same row: so a row's `.card` is always the card asked."""
    _obj, rows = once((name, id(obj)), lambda: (obj, list(ask())))       # (keeping obj keeps its id its own)
    return list(rows)


def share_out(objs, name, field, ask):
    """rows_of() for many objects with one question instead of one each: the rows of `ask()` (a queryset, in the order wanted) go to
    the object their `field` points to. Only while a page is being read; otherwise nothing is asked, and each asks for its own."""
    told = _told.get()
    if told is None or not objs:
        return
    each = {o.pk: (o, []) for o in objs}
    for row in ask():
        obj, rows = each[getattr(row, f"{field}_id")]
        setattr(row, field, obj)
        rows.append(row)
    for obj, rows in each.values():
        told.setdefault((name, id(obj)), (obj, rows))


class OnceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ("GET", "HEAD"):
            return self.get_response(request)
        with page():
            return self.get_response(request)
