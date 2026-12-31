"""The day someone said the money would come (core/contact.py keeps the lines): who has a promise that still counts, theirs and yours.

Four kinds of people:
  * "debtor", "family" (an add-on card holder who pays you back): the day THEY gave. Until then they aren't late anywhere, and the
    forecast expects the money on that day. The day comes: you're told, with a reminder ready.
  * "creditor", "shop": the day YOU gave them. Until then it isn't late, you're told the day before (ServerSettings.promise_eve_days)
    and on the day, and it's late from the day after.
A card merchant's promise has a time and its own reminders: apps/cards/promise.py.
"""
from dataclasses import dataclass
from types import SimpleNamespace

from django.apps import apps
from django.db.models import CharField, Value
from django.utils import timezone

from .contact import What, open_promises, promises_from


@dataclass(frozen=True)
class Kind:
    key: str
    person: str               # the model of the person
    contact: str              # …and of the lines about them
    owner: str                # from the person to the user
    paid: tuple               # the model of payments, the field that says who, what counts as one
    page: str                 # their page's address name
    mine: bool = False        # the promise is yours to keep

    @property
    def model(self):
        return apps.get_model(self.person)

    @property
    def contacts(self):
        return apps.get_model(self.contact).objects

    def payments(self, ids):
        model, who, only = self.paid
        return apps.get_model(model).objects.filter(**{f"{who}__in": ids}, **only).order_by().values_list(who, "created_at", "amount")


KINDS = {k.key: k for k in (
    Kind("debtor", "debtors.Debtor", "debtors.DebtorContact", "user", ("debtors.Transaction", "debtor", {"transaction_type": "RECEIVE", "let_go": False}), "debtor_detail"),
    Kind("family", "cards.AddonCard", "cards.AddonContact", "card__user", ("cards.AddonSettle", "addon", {}), "card_addon_statement"),
    Kind("creditor", "creditors.Creditor", "creditors.CreditorContact", "user", ("creditors.Transaction", "creditor", {"transaction_type": "REPAY"}), "creditor_detail", True),
    Kind("shop", "shops.Shop", "shops.ShopContact", "user", ("shops.Transaction", "shop", {"transaction_type": "PAYMENT"}), "shop_detail", True),
)}
SOON = 7                      # days ahead a due day is "soon"
FIELDS = ("person_id", "pk", "date", "day", "amount", "created_at")


def open_all(user, today=None):
    """{kind: {person id: contact.Promise}} of every promise that still counts. One question for all four kinds (and one for the payments
    of each kind that has any), asked once per page."""
    from .once import once

    today = today or timezone.localdate()
    return once(("promises", user.pk, today), lambda: _open_all(user, today))


def _open_all(user, today):
    asks = [k.contacts.filter(what=What.PROMISED, **{f"person__{k.owner}": user}).order_by()
            .annotate(kind=Value(k.key, output_field=CharField())).values_list("kind", *FIELDS) for k in KINDS.values()]
    lines = {key: [] for key in KINDS}
    for kind, *row in asks[0].union(*asks[1:], all=True).order_by():
        x = SimpleNamespace(**dict(zip(FIELDS, row)))
        lines[kind].append(x)
    return {key: promises_from(sorted(rows, key=lambda x: (x.created_at, x.pk)), KINDS[key].payments, today, KINDS[key].mine) if rows else {}
            for key, rows in lines.items()}


def open_for(user, kind, today=None):
    """{person id: contact.Promise} for one kind."""
    return open_all(user, today)[kind]


def open_now(kind, person, today=None):
    """One person's, asked afresh, on the line itself (it can be deleted)."""
    k = KINDS[kind]
    return open_promises(person.contacts.all(), k.payments, today, k.mine).get(person.pk)


def expected(person, promise):
    """The day to expect the money (or to pay it): what was said, else the due date."""
    return promise.day if promise else getattr(person, "due_date", None)


def ask_for(person, remaining, promise=None):
    """How much it's about now: what's left of the promise, else the installment, else all of it."""
    from .nudges import part_due

    return min(promise.left, remaining) if promise and promise.left else part_due(person, remaining)


def on_page(request, kind, person, remaining, transactions):
    """What the page of a debtor, creditor or shop says about days given: the promise that counts, what it's about, the message ready
    to send, when it's due, and the history. `transactions`: all of theirs."""
    from . import contact, nudges

    k, today = KINDS[kind], timezone.localdate()
    paid = k.paid[2]["transaction_type"]
    said = open_for(request.user, kind, today).get(person.pk) if remaining > 0 else None
    ask, due, status = ask_for(person, remaining, said), expected(person, said), None
    if due and remaining > 0 and (due - today).days <= SOON:
        status = "overdue" if due < today else "due_soon"
    message = None
    if remaining > 0:
        lang = nudges.language(request)
        message = nudges.you_owe(person, ask, person.due_date, today, lang, said) if k.mine else nudges.owes_you(person, ask, person.due_date, lang, said)
    return {
        "said": said, "ask": ask, "message": message, "due_status": status, "paid_url": f"?record={paid}&amount={ask:.2f}#record",
        "history": contact.history(person, [(t.date, t.created_at, t.amount, t.note) for t in transactions if t.transaction_type == paid and not t.let_go], today, mine=k.mine),
        "let_go_sum": sum(t.amount for t in transactions if t.let_go),
    }


def mark_due(user, kind, rows, out, back, today):
    """For a dashboard's "Needs attention": (late, due within a week), soonest first. Each row gets .said .when .remaining_amt.
    `out`, `back`: the fields with what was lent (bought) and what came back."""
    said, late, soon = open_for(user, kind, today), [], []
    for r in rows:
        r.remaining_amt = getattr(r, out) - getattr(r, back)
        r.said = said.get(r.pk) if r.remaining_amt > 0 else None
        r.when = expected(r, r.said)
        if r.when and r.remaining_amt > 0 and (r.when - today).days <= SOON:
            (late if r.when < today else soon).append(r)
    return sorted(late, key=lambda r: r.when), sorted(soon, key=lambda r: r.when)
