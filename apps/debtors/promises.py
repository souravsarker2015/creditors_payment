"""The day a debtor said they'd pay (core/contact.py): which promises still count, and the day to expect their money.

While a promise waits for its day they aren't "late" on the reminder round, and the forecast, the bell, the morning email and Home
expect the money on that day instead of the due date. The day comes: you're told. It passes: it's late from then."""
from django.utils import timezone

from apps.core.contact import open_promises


def _payments(ids):
    from .models import Transaction

    return Transaction.objects.filter(debtor__in=ids, transaction_type=Transaction.RECEIVE).order_by().values_list("debtor", "created_at", "amount")


def open_for(user, today=None):
    """{debtor id: contact.Promise} for everyone whose promise still counts. Asked once per page."""
    from apps.core.once import once

    from .models import DebtorContact

    today = today or timezone.localdate()
    return dict(once(("debtor-promises", user.pk, today), lambda: open_promises(DebtorContact.objects.filter(person__user=user), _payments, today)))


def open_now(debtor, today=None):
    """One debtor's, asked afresh."""
    return open_promises(debtor.contacts.all(), _payments, today).get(debtor.pk)


def expected(debtor, promise):
    """The day to expect their money: what they said, else the due date."""
    return promise.day if promise else debtor.due_date
