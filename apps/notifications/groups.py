"""A calmer bell: what's alike is one line that opens ("7 are late"), what needs you stands on top, and the number on the bell is red
only while something does.

Alike: the same kind of thing by its key's first words ("late", "signin", "card:back"), read or unread apart. One alone stays a plain
line. Nothing is kept: the groups are made as the page is drawn, so each notification is still its own, read and removed one by one.
"""
from dataclasses import dataclass

from django.utils.translation import gettext as _, ngettext

from .models import Level

RANK = {Level.CRITICAL: 0, Level.WARN: 1, Level.INFO: 2, Level.GOOD: 3}
DEEPER = ("card", "farm", "work", "household")             # their second word says what it is


def family(n):
    """What it's alike with; "" when with nothing."""
    parts = n.key.split(":")
    if len(parts) < 2 or not parts[0]:
        return ""
    head = ":".join(parts[:2]) if parts[0] in DEEPER and not parts[1].isdigit() else parts[0]
    return f"{n.kind}/{head}"


def _title(head, n, first):
    said = {
        "late": lambda: ngettext("%(n)s is late", "%(n)s are late", n),
        "card/late": lambda: ngettext("%(n)s card bill is late", "%(n)s card bills are late", n),
        "card/due": lambda: ngettext("%(n)s card bill coming up", "%(n)s card bills coming up", n),
        "due": lambda: ngettext("%(n)s coming up", "%(n)s coming up", n),
        "signin": lambda: ngettext("%(n)s new sign-in", "%(n)s new sign-ins", n),
        "budget-over": lambda: ngettext("%(n)s budget is over its limit", "%(n)s budgets are over their limit", n),
        "budget-warn": lambda: ngettext("%(n)s budget is close to its limit", "%(n)s budgets are close to their limit", n),
        "repeat-miss": lambda: ngettext("%(n)s card purchase couldn't be entered", "%(n)s card purchases couldn't be entered", n),
        "card:merchant": lambda: ngettext("%(n)s merchant still owes you", "%(n)s merchants still owe you", n),
        "card:back": lambda: ngettext("Did %(n)s merchant give you the money?", "Did %(n)s merchants give you the money?", n),
        "card:stmt": lambda: ngettext("%(n)s bill to check against the bank", "%(n)s bills to check against the bank", n),
    }
    said = said.get(head) or said.get(head.partition("/")[2])
    return said() % {"n": n} if said else _("%(what)s, and %(n)s more like it") % {"what": first, "n": n - 1}


@dataclass
class Group:
    rows: list                   # the newest first
    head: str = ""

    @property
    def one(self):
        return self.rows[0] if len(self.rows) == 1 else None

    @property
    def first(self):
        return self.rows[0]

    @property
    def level(self):
        return min((n.level for n in self.rows), key=lambda x: RANK.get(x, 2))

    @property
    def icon(self):
        return self.first.icon

    @property
    def is_unread(self):
        return self.first.is_unread

    @property
    def ids(self):
        return ",".join(str(n.pk) for n in self.rows)

    @property
    def title(self):
        return _title(self.head, len(self.rows), self.first.title)

    @property
    def names(self):
        """What's in it, for the line under the title."""
        return " · ".join(list(dict.fromkeys(n.title for n in self.rows))[:3])


def group(rows):
    """[Group] in the order the rows come: a group stands where its newest does."""
    out, open_ = [], {}
    for n in rows:
        head = family(n)
        key = (head, n.is_unread)
        if head and key in open_:
            open_[key].rows.append(n)
            continue
        g = Group([n], head)
        out.append(g)
        if head:
            open_[key] = g
    return out


def needs_you(n):
    return n.is_unread and n.level == Level.CRITICAL


def urgent(user):
    """How many unread ones need you (the bell's red)."""
    from .models import Notification

    return Notification.objects.filter(user=user, read_at__isnull=True, level=Level.CRITICAL).count()


def sections(rows):
    """[(name, [Group])] for the drop-down: what needs you, then what's new, then what you've read."""
    rows = list(rows)
    parts = [(_("Needs you"), [n for n in rows if needs_you(n)]), (_("New"), [n for n in rows if n.is_unread and not needs_you(n)]),
             (_("Seen before"), [n for n in rows if not n.is_unread])]
    return [(name, group(part)) for name, part in parts if part]
