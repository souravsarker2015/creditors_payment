"""The months of test_plan_life.py, with Rahim giving the money back into the bank account each time (kept for the bill it's
meant for) instead of paying the bill himself. That money isn't your own: it must never count as the month's salary."""
from . import test_plan_life as life


class TwoLakhTenIntoTheBank(life.TwoLakhTen):
    payback = "bank"


class FortySixtyFortyIntoTheBank(life.FortySixtyForty):
    payback = "bank"
