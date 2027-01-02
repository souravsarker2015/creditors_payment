"""The complaint letter to the bank about one charge, written from what the app knows of it — in English or Bangla, whatever the
app's own language is. The person can change any word before it's copied, sent or made into a PDF; nothing of it is kept.

Only the card's last 4 digits are ever written (the app has no more), and a line at the bottom of the page says never to add the
full number, PIN or OTP.

write() is to the bank, or to Bangladesh Bank (to="bb") when the bank hasn't settled it. closing() asks the bank to close a card,
lost() tells it in writing that a card is gone, higher_limit() asks for a higher limit, closing_proof() asks for the letter that a card is
closed, cib_ask() and cib_wrong() are about the CIB report (cib.py), fee_back() asks nicely for a fee to be taken back.
"""
from django.http import HttpResponse
from django.utils import translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext, pgettext

from apps.core.templatetags.ui import money, usd

from .models import ChargeType, EntryKind
from .rules import CLOSE_DAYS, REFUND_DAYS, caps, pct

LANGS = (("bn", "বাংলা"), ("en", "English"))
REASONS = (
    ("lost", gettext_lazy("The card was reported lost by then")),
    ("notme", gettext_lazy("I didn't make it")),
    ("twice", gettext_lazy("It came twice")),
    ("amount", gettext_lazy("The amount is wrong")),
    ("missing", gettext_lazy("I paid, but got nothing")),
    ("cancelled", gettext_lazy("I'd cancelled it or sent it back")),
    ("fee", gettext_lazy("A fee that shouldn't be there")),
    ("rule", gettext_lazy("It's over Bangladesh Bank's rules")),
    ("kind", gettext_lazy("It's right, but please take it back this once")),
)
KIND = (ChargeType.LATE, ChargeType.ANNUAL)           # fees banks often take back when asked nicely (fee_back)
RULES = (ChargeType.LATE, ChargeType.INTEREST)        # the charges the rules put a limit on


BB = "bb"                                              # to Bangladesh Bank, not the bank


def reasons(e, flag="", lost=None):
    """The reasons that fit this charge: a bank's own fee isn't something bought, and the other way round. `flag`: what the app found odd
    about it (watch.FeeFlag.why); `lost`: the day the card was reported lost, when it was charged after that (care.after_loss)."""
    skip = ("missing", "cancelled", "notme") if e.kind == EntryKind.CHARGE else ("fee", "rule")
    if e.charge_type not in RULES and flag != "before_card":
        skip += ("rule",)
    if e.charge_type not in KIND:
        skip += ("kind",)
    if not lost:
        skip += ("lost",)
    return [r for r in REASONS if r[0] not in skip]


def _rule(e, flag):
    """What Bangladesh Bank's circular says about it, with its paragraph, and what to do."""
    says = {
        "late_nonew": _("paragraph 7(l)(i): a late fee may be charged only once if there is no new transaction. One was charged already, and nothing "
                        "new was bought or taken on the card since. Please take this one back."),
        "late_fees": _("paragraph 7(k)(ii): no penalty may be added when only the bank's own fees are unpaid. There was no purchase or cash "
                       "unpaid on that bill. Please take this late fee back."),
        "late_day": _("paragraph 10(f): when the due date is a Friday, a Saturday or a holiday, payment on the next working day is on time. I paid "
                      "by then. Please take this charge back."),
        "before_card": _("paragraph 7(k)(i): no fee may be charged before the card is activated. Please take this charge back."),
        "late": _("paragraph 7(l)(i): a late fee may be charged only once for the same unpaid bill. One was charged for it already. Please take this "
                  "one back."),
    }
    text = says.get(flag) or (says["late"] if e.charge_type == ChargeType.LATE else
           _("paragraphs 7(c), 7(f) and 7(l)(ii): interest may not be over %(r)s a year, only on what is unpaid, only from the day after the due "
             "date, and not on late fees. This charge looks higher. Please show me how it was counted, and take back what is over.") % {
               "r": pct(caps().rate or 25)})
    return _("As I understand Bangladesh Bank's guidelines on credit cards (BRPD-1 Circular No. 9 of 15 March 2026), %(says)s") % {"says": text}


def _lost(day):
    return _("I reported this card lost or stolen on %(d)s. This was charged after that, and I did not make or allow it. As I understand paragraph "
             "12(g) of Bangladesh Bank's guidelines on credit cards (BRPD-1 Circular No. 9 of 15 March 2026), the bank is liable for it and returns it "
             "within %(n)s working days.") % {"d": date_format(day, "j F Y") if day else "—", "n": REFUND_DAYS}


def _why(reason, right, e, flag="", lost=None):
    return {
        "rule": _rule(e, flag) if reason == "rule" else "",
        "lost": _lost(lost),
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


def _told(e, day):
    if not e.disputed_on:
        return ""
    if e.dispute_ref:
        return _("I told your customer care about this on %(d)s; the complaint number is %(r)s.") % {"d": day(e.disputed_on), "r": e.dispute_ref}
    return _("I told your customer care about this on %(d)s.") % {"d": day(e.disputed_on)}


def _sign(user):
    from .statements import _who

    phone = getattr(getattr(user, "profile", None), "phone", "")
    return _("Thank you.") + "\n\n" + _who(user) + (f"\n{_('Mobile')}: {phone}" if phone else "")


def to_central(e, reason, lang, today, right=None, flag="", lost=None):
    """(subject, text): the same charge to Bangladesh Bank, when the bank hasn't settled it."""
    c = e.card
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        bank = c.bank.name if c.bank_id else _("my bank")
        subject = _("Complaint against %(bank)s about a credit card charge") % {"bank": bank}
        n = (today - e.disputed_on).days if e.disputed_on else 0
        told = _("I complained to the bank on %(d)s, %(n)s days ago%(ref)s. It has not been settled. By paragraph 10(g) of your guidelines the bank "
                 "has to explain an objected bill within 30 calendar days.") % {
            "d": day(e.disputed_on), "n": n, "ref": _(" (complaint number %(r)s)") % {"r": e.dispute_ref} if e.dispute_ref else ""} if e.disputed_on else ""
        parts = [
            _("Date: %(d)s") % {"d": day(today)},
            pgettext("letter", "To") + "\n" + _("Customers' Interests Protection Centre") + "\n" + _("Bangladesh Bank, Head Office, Motijheel, Dhaka"),
            _("Subject: %(s)s") % {"s": subject},
            _("Dear Sir or Madam,"),
            _("I hold a credit card of %(bank)s: %(card)s%(ending)s. I believe the following charge on it is wrong:") % {
                "bank": bank, "card": c.name, "ending": _(" ending %(n)s") % {"n": c.last4} if c.last4 else ""},
            "\n".join([_("Date: %(d)s") % {"d": day(e.date)}, _("Amount: %(a)s") % {"a": _amount(e)}, _("Shown as: %(w)s") % {"w": _shown_as(e)}]),
            _("What I wrote to the bank:") + " " + _why(reason, right, e, flag, lost),
            told,
            _("Please look into it and have the bank put it right. I attach my complaint to the bank, its answer if there was one, and the card's bill."),
            _sign(c.user),
        ]
        return subject, "\n\n".join(p for p in parts if p)


def closing(c, lang, today, credit=None):
    """(subject, text): asking the bank to close the card."""
    with translation.override(lang):
        ending = _(" ending %(n)s") % {"n": c.last4} if c.last4 else ""
        subject = _("Please close my credit card%(ending)s") % {"ending": ending}
        parts = [
            _("Date: %(d)s") % {"d": date_format(today, "j F Y")},
            pgettext("letter", "To") + "\n" + _("The Manager, Credit Card Division") + (f"\n{c.bank.name}" if c.bank_id else ""),
            _("Subject: %(s)s") % {"s": subject},
            _("Dear Sir or Madam,"),
            _("Please close my %(card)s credit card%(ending)s for good, with any supplementary card on it. Nothing is owed on it by my records.") % {
                "card": c.name, "ending": ending},
            _("If anything is still due, please tell me the exact amount before you close it."),
            _("Please send the %(a)s that is on the card as my own money to my bank account:") % {"a": money(credit)} + " ____________________" if credit else "",
            _("As I understand paragraph 16(c) of Bangladesh Bank's guidelines on credit cards (BRPD-1 Circular No. 9 of 15 March 2026), this is done within "
              "%(n)s working days. Please confirm the closure, and that nothing is owed, in writing.") % {"n": CLOSE_DAYS},
            _sign(c.user),
        ]
        return subject, "\n\n".join(p for p in parts if p)


def _to_bank(c, subject, lang_day, *parts):
    """A letter to the card's bank around these paragraphs (empty ones left out)."""
    return "\n\n".join(p for p in (
        _("Date: %(d)s") % {"d": lang_day},
        pgettext("letter", "To") + "\n" + _("The Manager, Credit Card Division") + (f"\n{c.bank.name}" if c.bank_id else ""),
        _("Subject: %(s)s") % {"s": subject}, _("Dear Sir or Madam,"), *parts, _sign(c.user)) if p)


def _ending(c):
    return _(" ending %(n)s") % {"n": c.last4} if c.last4 else ""


def lost(c, lang, today, on=None):
    """(subject, text): the card is lost or stolen — after the call, in writing. `on`: the day it was blocked."""
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        subject = _("My credit card%(ending)s is lost") % {"ending": _ending(c)}
        return subject, _to_bank(
            c, subject, day(today),
            _("My %(card)s credit card%(ending)s has been lost or stolen.") % {"card": c.name, "ending": _ending(c)},
            _("I told your customer care on %(d)s and asked for it to be blocked.") % {"d": day(on)} if on else _("Please block it at once, if that isn't done yet."),
            _("I did not make or allow any payment with it since then. As I understand paragraph 12(g) of Bangladesh Bank's guidelines on credit cards (BRPD-1 "
              "Circular No. 9 of 15 March 2026), a payment made after the card was reported is not mine to bear."),
            _("Please send me a new card with a new number, and confirm in writing the date and time it was blocked."))


def higher_limit(c, lang, today, amount, streak=0):
    """(subject, text): asking for a higher limit, on the record there is."""
    with translation.override(lang):
        subject = _("Please raise the limit of my credit card%(ending)s") % {"ending": _ending(c)}
        since = _("I have held your %(card)s credit card%(ending)s since %(d)s.") % {"card": c.name, "ending": _ending(c), "d": date_format(c.opened_on, "F Y")} if c.opened_on \
            else _("I hold your %(card)s credit card%(ending)s.") % {"card": c.name, "ending": _ending(c)}
        return subject, _to_bank(
            c, subject, date_format(today, "j F Y"),
            since + (" " + ngettext("I paid my last bill in full and on time.", "I paid my last %(n)s bills in full and on time.", streak) % {"n": streak} if streak else ""),
            _("Its limit is %(a)s now. Please raise it to %(b)s.") % {"a": money(c.limit), "b": money(amount)},
            _("I can give my salary certificate, bank statement or tax papers if you need them. Please let me know your decision, and any fee for it, before you change "
              "anything."))


def closing_proof(c, lang, today):
    """(subject, text): the card was closed, and the bank hasn't sent the letter that says so."""
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        subject = _("Please send the closing letter of my credit card%(ending)s") % {"ending": _ending(c)}
        return subject, _to_bank(
            c, subject, day(today),
            _("My %(card)s credit card%(ending)s was closed on %(d)s.") % {"card": c.name, "ending": _ending(c), "d": day(c.closed_on or today)}
            + (" " + _("Your number for my request was %(r)s.") % {"r": c.close_ref} if c.close_ref else ""),
            _("I have not got your letter about it yet. Please send me one that says the card is closed for good and that nothing is owed on it."),
            _("Please also report it as closed to the Credit Information Bureau (CIB) of Bangladesh Bank, if that isn't done yet."))


def cib_ask(c, lang, today):
    """(subject, text): asking a bank to look up your own CIB report."""
    with translation.override(lang):
        subject = _("Please show me my CIB report")
        return subject, _to_bank(
            c, subject, date_format(today, "j F Y"),
            _("I hold your %(card)s credit card%(ending)s.") % {"card": c.name, "ending": _ending(c)},
            _("Please look up my report at the Credit Information Bureau (CIB) of Bangladesh Bank, and give me a copy or tell me what it says about each "
              "loan, card and guarantee in my name. I want to check that it is right."),
            _("I agree to this inquiry. A copy of my NID is attached. If there is a charge for it, please tell me first."))


def cib_wrong(c, reason, lang, today, owed=None, right=None, proof=False):
    """(subject, text): something the bank reported to CIB about this card is wrong. `right`: what it should be (reason "amount").
    `proof`: the closing letter is there to attach (reason "open")."""
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        mine = reason != "notmine"
        subject = _("Please correct what you reported about me to CIB")
        what = {
            "open": (_("The card was closed on %(d)s, but my CIB report still shows it as open.") % {"d": day(c.closed_on)} if c.closed_on else
                     _("The card is closed, but my CIB report still shows it as open.")) + (" " + _("Your closing letter is attached.") if proof else ""),
            "late": _("My CIB report shows a late or unpaid amount on it. I have paid my bills. My payment slips and statements are attached."),
            "amount": _("My CIB report shows a wrong amount on it.") + (" " + _("By my records %(a)s is owed on %(d)s.") % {"a": money(right if right is not None else owed), "d": day(today)}
                                                                         if right is not None or owed is not None else ""),
            "notmine": _("My CIB report shows a card or loan from your bank that isn't mine. I never took it, and I didn't allow anyone to take it in my name. Please tell me "
                         "what papers it was opened with, and take my name off it."),
        }[reason]
        return subject, _to_bank(
            c, subject, day(today),
            _("I hold your %(card)s credit card%(ending)s.") % {"card": c.name, "ending": _ending(c)} if mine and not c.closed_on else
            _("I had your %(card)s credit card%(ending)s.") % {"card": c.name, "ending": _ending(c)} if mine else "",
            what,
            _("As the bank that reported it, please send the correction to the Credit Information Bureau (CIB) of Bangladesh Bank, and confirm to me in writing when it is "
              "done. A wrong entry there can stop me from getting a loan."),
            _("A copy of my NID is attached. Please tell me if you need anything else."))


def fee_back(e, lang, today, streak=0):
    """(subject, text): a fee that's allowed, asked back as a favour: a good record, or the card about to go. `e`: the charge."""
    c = e.card
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        what = str(e.title)
        subject = _("A request about the %(what)s on my credit card%(ending)s") % {"what": what, "ending": _ending(c)}
        return subject, _to_bank(
            c, subject, day(today),
            _("I hold your %(card)s credit card%(ending)s.") % {"card": c.name, "ending": _ending(c)} + (
                " " + ngettext("I paid my last bill in full and on time.", "I paid my last %(n)s bills in full and on time.", streak) % {"n": streak} if streak else ""),
            _("On %(d)s, %(a)s was charged as %(what)s.") % {"d": day(e.date), "a": money(e.amount), "what": what},
            _("I ask you to take it back this once, as a favour to a customer who wants to stay with you. Please also take back the VAT on it."),
            _("Please let me know your decision."))


def write(e, reason, lang, today, right=None, flag="", lost=None):
    """(subject, the letter's text) in `lang`. flag, lost: as for reasons()."""
    c = e.card
    with translation.override(lang):
        day = lambda d: date_format(d, "j F Y")  # noqa: E731
        ending = _(" ending %(n)s") % {"n": c.last4} if c.last4 else ""
        subject = _("Complaint about a charge on my credit card%(ending)s") % {"ending": ending}
        facts = [_("Date: %(d)s") % {"d": day(e.date)}, _("Amount: %(a)s") % {"a": _amount(e)}, _("Shown as: %(w)s") % {"w": _shown_as(e)}]
        parts = [
            _("Date: %(d)s") % {"d": day(today)},
            pgettext("letter", "To") + "\n" + _("The Manager, Credit Card Division") + (f"\n{c.bank.name}" if c.bank_id else ""),
            _("Subject: %(s)s") % {"s": subject},
            _("Dear Sir or Madam,"),
            _("I hold your %(card)s credit card%(ending)s. The following charge on it is wrong:") % {"card": c.name, "ending": ending},
            "\n".join(facts),
            _why(reason, right, e, flag, lost),
            _told(e, day),
            _("Please look into it, put the money back on my card along with any interest, fee or VAT charged because of it, and let me know "
              "your decision in writing."),
            _sign(c.user),
        ]
        return subject, "\n\n".join(p for p in parts if p)


def as_pdf(text, title, lang, filename):
    """The letter on one A4 page (or more, if it's long), ready to print and sign."""
    from apps.core.exports import FONTS, INK
    from apps.core.pdfbase import PDF

    pdf = PDF(orientation="P", unit="mm", format="A4")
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
