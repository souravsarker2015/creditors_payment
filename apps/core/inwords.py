"""An amount in words, as it's written on a receipt: "Five thousand two hundred taka only" / "পাঁচ হাজার দুই শত টাকা মাত্র".
Counted the way it's said here: crore, lakh, thousand, hundred."""
from decimal import ROUND_HALF_UP, Decimal

from django.utils.translation import get_language

EN = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen").split()
TENS = "- - twenty thirty forty fifty sixty seventy eighty ninety".split()
BN = ("শূন্য এক দুই তিন চার পাঁচ ছয় সাত আট নয় দশ এগারো বারো তেরো চৌদ্দ পনেরো ষোলো সতেরো আঠারো উনিশ "
      "বিশ একুশ বাইশ তেইশ চব্বিশ পঁচিশ ছাব্বিশ সাতাশ আটাশ ঊনত্রিশ ত্রিশ একত্রিশ বত্রিশ তেত্রিশ চৌত্রিশ পঁয়ত্রিশ ছত্রিশ সাঁইত্রিশ আটত্রিশ ঊনচল্লিশ "
      "চল্লিশ একচল্লিশ বিয়াল্লিশ তেতাল্লিশ চুয়াল্লিশ পঁয়তাল্লিশ ছেচল্লিশ সাতচল্লিশ আটচল্লিশ ঊনপঞ্চাশ পঞ্চাশ একান্ন বায়ান্ন তিপ্পান্ন চুয়ান্ন পঞ্চান্ন ছাপ্পান্ন সাতান্ন আটান্ন ঊনষাট "
      "ষাট একষট্টি বাষট্টি তেষট্টি চৌষট্টি পঁয়ষট্টি ছেষট্টি সাতষট্টি আটষট্টি ঊনসত্তর সত্তর একাত্তর বাহাত্তর তিয়াত্তর চুয়াত্তর পঁচাত্তর ছিয়াত্তর সাতাত্তর আটাত্তর ঊনআশি "
      "আশি একাশি বিরাশি তিরাশি চুরাশি পঁচাশি ছিয়াশি সাতাশি অষ্টাশি ঊননব্বই নব্বই একানব্বই বিরানব্বই তিরানব্বই চুরানব্বই পঁচানব্বই ছিয়ানব্বই সাতানব্বই আটানব্বই নিরানব্বই").split()
UNITS = ((10 ** 7, "crore", "কোটি"), (10 ** 5, "lakh", "লাখ"), (1000, "thousand", "হাজার"), (100, "hundred", "শত"))


def _small(n, bn):
    if bn:
        return BN[n]
    return EN[n] if n < 20 else TENS[n // 10] + (f"-{EN[n % 10]}" if n % 10 else "")


def number(n, bn=False):
    """A whole number in words."""
    if n < 100:
        return _small(n, bn)
    out = []
    for size, en_name, bn_name in UNITS:
        many, n = divmod(n, size)
        if many:
            out.append(f"{number(many, bn)} {bn_name if bn else en_name}")
    return " ".join([*out, *([_small(n, bn)] if n else [])])


def taka(amount, lang=None):
    bn = (lang or get_language() or "en").startswith("bn")
    amount = abs(Decimal(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, paisa = int(amount), int(amount % 1 * 100)
    parts = [f"{number(whole, bn)} {'টাকা' if bn else 'taka'}"] if whole or not paisa else []
    if paisa:
        parts.append(f"{number(paisa, bn)} {'পয়সা' if bn else 'paisa'}")
    text = (" " if bn else " and ").join(parts)
    return f"{text} মাত্র" if bn else f"{text[0].upper()}{text[1:]} only"
