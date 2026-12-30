"""The pay plan's first-time walk: five short steps told with your own figures — what you owe, the money that's yours already,
what you can put in each month, what goes through another card, and the day the cards are clear.

Shown by itself until an amount is saved or it's closed (card_plan["tour"] = the day), and again any time from the plan
(?tour=1). A step with nothing to say (nobody owes you, no card needed) is left out or says so."""
from decimal import Decimal

from . import services as sv

ONE = Decimal(1)


def wanted(data, asked):
    """Show it? `asked`: the ?tour= of the address."""
    return bool(asked) or ("monthly" not in (data or {}) and not (data or {}).get("tour"))


def steps(plan, is_set, picks=()):
    """[{"kind", …}] — for _plan_tour.html."""
    bills = [b for b in plan.bills if b.amount - b.usual - b.annual >= ONE]
    first = min(bills, key=lambda b: (b.due, -b.amount), default=None)
    if first is None:
        return []
    cards = {b.card.pk for b in plan.setup.bills if b.amount - b.annual >= ONE}
    out = [{"kind": "owe", "total": plan.total, "cards": len(cards), "bill": first, "late": first.due < plan.today}]
    parts = [(b, p) for b in plan.bills for p in b.parts]
    ready = plan.owed_by_merchants + sum((a for _w, a in plan.waiting), Decimal(0))
    if ready >= ONE:
        out.append({"kind": "have", "total": ready, "merchants": [(m, a) for m, a, _c in plan.setup.merchants if a >= ONE], "wallets": plan.waiting,
                    "bill": next((b for b, p in parts if p.kind in ("merchant", "held")), None)})
    out.append({"kind": "own", "set": is_set, "monthly": plan.monthly, "picks": list(picks)})
    roll = next(((b, p) for b, p in parts if p.kind == "roll"), None)
    way = plan.way
    out.append({"kind": "card", "bill": roll[0] if roll else None, "part": roll[1] if roll else None, "way": way, "until": plan.last_roll if roll else None,
                "free_cut": bool(way and way.merchant and sv.q(way.rate) == 0), "set": is_set, "short": plan.unpaid})
    out.append({"kind": "clear", "set": is_set, "free_by": plan.free_by, "cost": plan.cost, "usual": plan.usual})
    return out
