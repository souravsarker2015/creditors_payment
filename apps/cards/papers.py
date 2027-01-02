"""Card papers (cards/papers.html): a photo or PDF of what the bank gave about each card, or where the paper itself is kept.

Each card has a place for the two that settle most arguments (the agreement, the list of fees), and a closed card one for the letter that says so:
without it, a bank's old record can show the card as open for years (cib.py). The app asks for that letter ASK_AFTER days after the card was
closed, then every ServerSettings.card_dispute_days, for ASK_FOR days (alerts.care_steps).

A photo of the card itself, its number or CVV is never asked for, and the page says not to keep one.
"""
from dataclasses import dataclass, field
from datetime import timedelta

from .models import Card, CardPaper, PaperKind

ASK_AFTER = 14
ASK_FOR = 183


@dataclass
class Slot:
    kind: str
    label: str
    rows: list = field(default_factory=list)


@dataclass
class Folder:
    card: Card
    slots: list = field(default_factory=list)        # the ones it should have, found or not
    more: list = field(default_factory=list)         # anything else kept about it

    @property
    def missing(self):
        return [s for s in self.slots if not s.rows]

    @property
    def count(self):
        return sum(len(s.rows) for s in self.slots) + len(self.more)


def folder(card, rows):
    """`rows`: its CardPapers."""
    out = Folder(card)
    wanted = [PaperKind.CLOSED] if card.closed_on else [PaperKind.AGREE, PaperKind.FEES]
    for k in wanted:
        out.slots.append(Slot(k.value, str(k.label), [p for p in rows if p.kind == k]))
    out.more = [p for p in rows if p.kind not in wanted]
    return out


def folders(user):
    """Every card that's in use or closed, or that has a paper: closed without its letter first, then those with something missing."""
    by = {}
    for p in CardPaper.objects.filter(card__user=user).select_related("card"):
        by.setdefault(p.card_id, []).append(p)
    out = [folder(c, by.get(c.pk, [])) for c in Card.objects.filter(user=user).select_related("bank") if c.is_active or c.closed_on or c.pk in by]
    return sorted(out, key=lambda f: (not (f.card.closed_on and f.missing), not f.card.is_active, not f.missing, f.card.name.lower()))


def has(card, kind):
    return card.papers.filter(kind=kind).exists()


def letter_missing(user, today):
    """Closed cards whose letter isn't here yet, and it's time to ask the bank for it."""
    return list(Card.objects.filter(user=user, closed_on__lte=today - timedelta(days=ASK_AFTER), closed_on__gt=today - timedelta(days=ASK_FOR))
                .exclude(papers__kind=PaperKind.CLOSED).select_related("bank"))
