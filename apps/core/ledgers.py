"""Everyone you lent to, borrowed from or buy from on baki, with what moved and what's still open — read once for a page.

Home, the forecast, the reminder round and "Who pays on time" all go over the same people. `everyone(user)` reads each of the three
ledgers in one question (with the installment plan) and keeps it for the page (core/once.py), so they don't ask again. The rows are
shared: read them, don't change their fields."""
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce

ZERO = Decimal(0)


@dataclass(frozen=True)
class Ledger:
    key: str                  # "creditor" | "shop" | "debtor"
    page: str                 # their page's address name
    sign: int                 # +1 the money comes to you, −1 you pay it
    out_type: str             # the entry that makes the debt: BORROW / PURCHASE / LEND
    back_type: str            # …and the one that pays it: REPAY / PAYMENT / RECEIVE
    rows: tuple               # the people, each with .out .back .left; inactive ones too

    @property
    def active(self):
        return [r for r in self.rows if r.is_active]


def everyone(user):
    """(creditors, shops, debtors): three Ledgers."""
    from .once import once

    return once(("ledgers", user.pk), lambda: _read(user))


def _read(user):
    from apps.creditors.models import Creditor, Transaction as CT
    from apps.debtors.models import Debtor, Transaction as DT
    from apps.shops.models import Shop, Transaction as ST

    out = []
    for key, model, page, sign, out_type, back_type in (("creditor", Creditor, "creditor_detail", -1, CT.BORROW, CT.REPAY),
                                                        ("shop", Shop, "shop_detail", -1, ST.PURCHASE, ST.PAYMENT),
                                                        ("debtor", Debtor, "debtor_detail", 1, DT.LEND, DT.RECEIVE)):
        zero = Value(0, output_field=DecimalField())
        rows = list(model.objects.filter(user=user).select_related("plan").annotate(
            out=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=out_type)), zero),
            back=Coalesce(Sum("transactions__amount", filter=Q(transactions__transaction_type=back_type)), zero)))
        for r in rows:
            r.left = r.out - r.back
        out.append(Ledger(key, page, sign, out_type, back_type, tuple(rows)))
    return tuple(out)
