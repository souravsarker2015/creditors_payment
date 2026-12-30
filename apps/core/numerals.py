"""Figures in the digits of a file's language: ৳12,500 in an English file, ৳১২,৫০০ in a Bangla one.

The app itself always writes 0-9, in Bangla too: it's what people type. A file to print or send is another matter: in Bangla its amounts,
days and counts are in Bangla digits (exports.Report.speak). What a person typed is never touched: a name ("Karim 2"), a phone number, a
note stay as they are. So a report says which of its texts hold something typed (`Report.typed`), and marks the few cells of words that are
the app's own (Said).
"""
import re

BANGLA = str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")


class Said(str):
    """Words the app wrote into a cell of the table ("Late since 3 Dec"): their figures follow the file's language."""


def bangla(text, typed=()):
    """The text with Bangla digits, except inside what somebody typed (`typed`: names, phones, what was searched for)."""
    text = str(text)
    keep = sorted({t for t in map(str, typed) if any(c.isdigit() for c in t)}, key=len, reverse=True)
    if not keep:
        return text.translate(BANGLA)
    parts = re.split(r"(?<!\d)(" + "|".join(map(re.escape, keep)) + r")(?!\d)", text)
    return "".join(p if i % 2 else p.translate(BANGLA) for i, p in enumerate(parts))
