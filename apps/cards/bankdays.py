"""Days the banks are closed: Friday, Saturday, the fixed national holidays, and the ones the admin wrote down
(ServerSettings.bank_holidays: the Eids and others that move each year; Bangladesh Bank lists them before each year begins).

Why the app cares (Bangladesh Bank, BRPD-1 Circular 9 of 15 March 2026):
  * paragraph 10(f): a pay-by date on a closed day — a payment on the next working day is still on time (last_day, Bill.until);
  * paragraph 12(g): a transaction after a lost card was reported comes back within 7 working days (add);
  * paragraph 16(c): a card with nothing owed is closed within 7 working days (add).
The app still says to pay by the printed date: the later day is there when something went wrong, not to plan with.
"""
import re
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

WEEKEND = (4, 5)                    # Friday, Saturday
# the same date every year: the national days, Bangla New Year, and the two days banks close their books
FIXED = {(2, 21), (3, 26), (4, 14), (5, 1), (7, 1), (12, 16), (12, 25), (12, 31)}
LONGEST = 15                        # no run of closed days is longer: looking further would be a mistake in the list
MAX_RANGE = 15                      # days in one line of the admin's list
DAY = r"(\d{4}-\d{1,2}-\d{1,2})"
LINE = re.compile(rf"^{DAY}(?:\s*(?:to|-|–|—|থেকে)\s*{DAY})?(?:[\s:,–—-]+(.*))?$", re.I)
_BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def read(text):
    """The admin's list → [(first day, last day, name)], in order. A line: "2027-03-08 to 2027-03-12 Eid-ul-Fitr", or one date."""
    out = []
    for n, line in enumerate((text or "").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        m = LINE.match(line.translate(_BN))
        try:
            a = date(*map(int, m.group(1).split("-")))
            b = date(*map(int, m.group(2).split("-"))) if m.group(2) else a
        except (AttributeError, ValueError):
            raise ValidationError(_("Line %(n)s couldn't be read: “%(t)s”. Write it like 2027-03-08 to 2027-03-12 Eid-ul-Fitr.") % {
                "n": n, "t": line[:60]}) from None
        if not a <= b <= a + timedelta(days=MAX_RANGE):
            raise ValidationError(_("Line %(n)s: the last day comes before the first, or is more than %(d)s days after it.") % {"n": n, "d": MAX_RANGE})
        out.append((a, b, (m.group(3) or "").strip()[:80]))
    return sorted(out)


def tidy(text):
    """The list as it's kept: in order, one line each."""
    return "\n".join(f"{a}" + (f" to {b}" if b != a else "") + (f" {name}" if name else "") for a, b, name in read(text))


def validate(text):
    read(text)


class Days:
    """The closed days, the admin's list read once and only when it's needed."""

    def __init__(self, extra=None):
        self._extra = extra

    @property
    def extra(self):
        if self._extra is None:
            from apps.accounts.models import ServerSettings

            try:
                rows = read(ServerSettings.current().bank_holidays)
            except ValidationError:                      # from an old backup: better none than a broken page
                rows = []
            self._extra = {a + timedelta(days=i) for a, b, _n in rows for i in range((b - a).days + 1)}
        return self._extra

    def closed(self, d):
        return d.weekday() in WEEKEND or (d.month, d.day) in FIXED or d in self.extra

    def last_day(self, due):
        """The last day a payment for `due` is on time: `due` itself, or the next working day when it's a closed one."""
        d = due
        for _i in range(LONGEST):
            if not self.closed(d):
                return d
            d += timedelta(days=1)
        return due

    def add(self, start, n):
        """The n-th working day after `start`."""
        d = start
        while n > 0:
            d += timedelta(days=1)
            if not self.closed(d):
                n -= 1
        return d

    def left(self, today, end):
        """Working days from tomorrow to `end` (0 when it's today or gone)."""
        return sum(1 for i in range(1, (end - today).days + 1) if not self.closed(today + timedelta(days=i)))
