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


class OnceMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in ("GET", "HEAD"):
            return self.get_response(request)
        with page():
            return self.get_response(request)
