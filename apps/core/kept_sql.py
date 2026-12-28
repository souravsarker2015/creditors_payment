"""Big totals without writing the question again each time.

Home and every entry form add up all your wallets: one question over a dozen tables. The database answers it in a millisecond or
two; Django spends twenty times that putting its text together. The text is the same each time for the same person, so it's kept
here, for as long as the app runs. Only the text: the answer always comes from the database.

`build()` gives a values_list() queryset. Whatever changes the question has to be in `key` (the person, the wallets, the day).
Numbers come back as the database gives them: read them with `num`, and don't put dates in the columns."""
from collections import OrderedDict
from decimal import Decimal

from django.db import connection

ZERO = Decimal(0)
CENT = Decimal("0.01")
KEEP = 256
_texts = OrderedDict()


def rows(key, build):
    key = (connection.vendor, *key)
    text = _texts.get(key)
    if text is None:
        text = _texts[key] = build().query.sql_with_params()
        while len(_texts) > KEEP:
            _texts.popitem(last=False)
    with connection.cursor() as cursor:
        cursor.execute(*text)
        return cursor.fetchall()


def num(value):
    """A sum as a Decimal: PostgreSQL gives one, SQLite a float."""
    if value is None:
        return ZERO
    return value if isinstance(value, Decimal) else Decimal(value).quantize(CENT)
