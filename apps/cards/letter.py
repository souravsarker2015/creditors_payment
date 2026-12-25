"""The complaint letter to the bank about one charge, written from what the app knows of it — in English or Bangla, whatever the
app's own language is. The person can change any word before it's copied, sent or made into a PDF; nothing of it is kept.

Only the card's last 4 digits are ever written (the app has no more), and a line at the bottom of the page says never to add the
full number, PIN or OTP.
"""
from django.http import HttpResponse
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, pgettext

from apps.core.templatetags.ui import money, usd

from .models import ChargeType, EntryKind
from .rules import caps, pct

LANGS = (("bn", "বাংলা"), ("en", "English"))
REASONS = (
    ("notme", gettext_lazy("I didn't make it")),
    ("twice", gettext_lazy("It came twice")),
    ("amount", gettext_lazy("The amount is wrong")),
    ("missing", gettext_lazy("I paid, but got nothing")),
    ("cancelled", gettext_lazy("I'd cancelled it or sent it back")),
    ("fee", gettext_lazy("A fee that shouldn't be there")),
    ("rule", gettext_lazy("It's over Bangladesh Bank's rules")),
)
RULES = (ChargeType.LATE, ChargeType.INTEREST)        # the charges the rules put a limit on


def reasons(e):
    """The reasons that fit this charge: a bank's own fee isn't something bought, and the other way round."""
    skip = ("missing", "cancelled", "notme") if e.kind == EntryKind.CHARGE else ("fee", "rule")
    if e.charge_type not in RULES:
        skip += ("rule",)
    return [r for r in REASONS if r[0] not in skip]


def _rule(e):
    if e.charge_type == ChargeType.LATE:
        return _("A late fee has already been charged for this bill. As I understand Bangladesh Bank's guideline on credit cards (March 2026), "
                 "it may be charged only once. Please take this one back.")
    return _("As I understand Bangladesh Bank's guideline on credit cards (March 2026), interest may not be over %(r)s a year, and only on what "
             "is unpaid. This charge looks higher. Please show me how it was counted, and take back what is over.") % {"r": pct(caps().rate or 25)}


def _why(reason, right, e):
    return {
        "rule": _rule(e) if reason == "rule" else "",
        "notme": _("I did not make this transaction, and I did not allow anyone else to. Please also check whether my card has been misused."),
        "twice": _("I made this payment once, but it has been charged twice. Please take the second one back."),
        "amount": _("The amount is wrong: it should be %(a)s. Please take back the difference.") % {"a": money(right)} if right
        else _("The amount charged is not what I agreed to pay. Please take back the difference."),
        "missing": _("The payment was taken from my card, but I did not receive what I paid for."),
        "cancelled": _("I cancelled this (or returned the goods), but the money has not come back to my card."),
        "fee": _("I was not told about this fee, and by the card's terms it should not apply to me. Please take it back."),
    }[reason]


def _amount(e):
    return f"{usd(e.usd)} ({money(e.amount)})" if e.in_usd else money(e.amount)


def _shown_as(e):
    if e.kind == EntryKind.CHARGE:
        return str(e.title)
    return (e.merchant.name if e.merchant_id else "") or e.note.strip() or str(e.title)


def write(e, reason, lang, today, right=None):
    """(subject, the letter's text) in `lang`."""
    from .statements import _who

    c, user = e.card, e.card.user
    phone = getattr(getattr(user, "profile", None), "phone", "")
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        ending = _(" ending %(n)s") % {"n": c.last4} if c.last4 else ""
        subject = _("Complaint about a charge on my credit card%(ending)s") % {"ending": ending}
        facts = [_("Date: %(d)s") % {"d": day(e.date)}, _("Amount: %(a)s") % {"a": _amount(e)}, _("Shown as: %(w)s") % {"w": _shown_as(e)}]
        told = ""
        if e.disputed_on:
            told = _("I told your customer care about this on %(d)s; the complaint number is %(r)s.") % {"d": day(e.disputed_on), "r": e.dispute_ref} \
                if e.dispute_ref else _("I told your customer care about this on %(d)s.") % {"d": day(e.disputed_on)}
        parts = [
            _("Date: %(d)s") % {"d": day(today)},
            pgettext("letter", "To") + "\n" + _("The Manager, Credit Card Division") + (f"\n{c.bank.name}" if c.bank_id else ""),
            _("Subject: %(s)s") % {"s": subject},
            _("Dear Sir or Madam,"),
            _("I hold your %(card)s credit card%(ending)s. The following charge on it is wrong:") % {"card": c.name, "ending": ending},
            "\n".join(facts),
            _why(reason, right, e),
            told,
            _("Please look into it, put the money back on my card along with any interest, fee or VAT charged because of it, and let me know "
              "your decision in writing."),
            _("Thank you.") + "\n\n" + _who(user) + (f"\n{_('Mobile')}: {phone}" if phone else ""),
        ]
        return subject, "\n\n".join(p for p in parts if p)


def as_pdf(text, title, lang, filename):
    """The letter on one A4 page (or more, if it's long), ready to print and sign."""
    from apps.core.exports import FONTS, INK

    from fpdf import FPDF

    pdf = FPDF(orientation="P", unit="mm", format="A4")
    pdf.set_title(title)
    pdf.set_creator("FinTrack")
    pdf.add_font("Body", "", str(FONTS / "NotoSans-Regular.ttf"))
    pdf.add_font("Bangla", "", str(FONTS / "NotoSansBengali-Regular.ttf"))
    pdf.set_fallback_fonts(["Bangla"], exact_match=False)
    pdf.set_text_shaping(True)
    pdf.set_margins(24, 24, 24)
    pdf.set_auto_page_break(True, margin=22)
    pdf.add_page()
    pdf.set_text_color(*INK)
    pdf.set_font("Body", "", 11)
    for line in text.replace("\r\n", "\n").split("\n"):
        if line.strip():
            pdf.set_font("Bangla", "", 11)      # fpdf forgets that a line's Bangla left another font set: an English line after it
            pdf.set_font("Body", "", 11)        # would come out empty, so the font is said again for every line
            pdf.multi_cell(0, 6.6, line, align="L", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.ln(4)
    out = HttpResponse(bytes(pdf.output()), content_type="application/pdf")
    out["Content-Disposition"] = f'attachment; filename="{filename}.pdf"'
    return out
