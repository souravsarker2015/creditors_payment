"""Ready messages about money: to someone who owes you, and to someone you owe (creditors, shops).

The words are only a start: WhatsApp and SMS open on the phone with them typed in, you change what you like and press send yourself.
Your own words go instead when you wrote some (mywords.py). They're in the language you picked for messages (`language`): the app's own
until you choose — many read the app in English and write to people in Bangla. A Bangla message uses the name written in Bangla, when there is one.
"""
from dataclasses import dataclass
from urllib.parse import quote

from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from . import pay_to, theirs
from .mywords import text_for

LANGUAGES = (("bn", "বাংলা"), ("en", "English"))
KEY = "message_language"


def language(request, person=None):
    """The language messages to people are written in: the one picked, else the app's. For one `person` with a language of their own
    (theirs.py): theirs, or what's picked on their page for this once."""
    said = request.GET.get("say", "")
    if theirs.of(person):
        return said if said in dict(LANGUAGES) else theirs.of(person)
    if said in dict(LANGUAGES):
        if request.session.get(KEY) != said:
            request.session[KEY] = said
        return said
    kept = request.session.get(KEY)
    return kept if kept in dict(LANGUAGES) else "bn" if (translation.get_language() or "").startswith("bn") else "en"


@dataclass
class Message:
    text: str
    phone: str = ""

    @property
    def number(self):
        from .templatetags.ui import whatsapp_number

        return whatsapp_number(self.phone)

    @property
    def whatsapp(self):
        """To that number — or, with none saved, WhatsApp asks who."""
        return f"https://wa.me/{self.number}?text={quote(self.text)}"

    @property
    def sms(self):
        return f"sms:{self.phone}?&body={quote(self.text)}"          # "?&body=" works on both Android and iOS


def name_for(person):
    return (getattr(person, "name_bn", "") if translation.get_language() == "bn" else "") or person.name


def owes_you(person, amount, due=None, lang=None, promise=None):
    """A polite reminder to someone who owes you. `promise` (contact.Promise): the day they said themselves is what it's about."""
    from .templatetags.ui import money, reminder

    with theirs.on(person, lang):
        if promise:
            values = {"name": name_for(person), "amount": money(min(promise.left, amount) if promise.left else amount), "date": date_format(promise.day, "j F")}
            text = _("Hello %(name)s, you said you'd pay %(amount)s today. Just a small reminder. Thank you!") if promise.is_today else \
                _("Hello %(name)s, just to note: you said you'll pay %(amount)s on %(date)s. Thank you!") if promise.days > 0 else \
                _("Hello %(name)s, you said you'd pay %(amount)s by %(date)s, but it hasn't reached me yet. Could you please send it today? Thank you!")
            return Message(pay_to.asked(person, text % values), person.phone)
        own = text_for(person, "ask_late" if due and due < timezone.localdate() else "ask", name=name_for(person), amount=money(amount),
                       date=date_format(due, "j F") if due else "")
        return Message(pay_to.asked(person, own or reminder(name_for(person), amount, due, person.phone)["text"]), person.phone)


def you_owe(person, amount, due=None, today=None, lang=None, promise=None):
    """To someone you owe: you haven't forgotten, and when you'll pay. `promise` (contact.Promise): the day you told them already."""
    from .templatetags.ui import money

    with theirs.on(person, lang):
        values = {"name": name_for(person), "amount": money(amount)}
        if promise:
            text = (_("Hello %(name)s, I said I'd pay %(amount)s by %(date)s and I'm late, sorry. I'll pay it as soon as I can. Thank you for waiting!") if promise.over else
                    _("Hello %(name)s, as I said, I'll pay you %(amount)s today. Thank you!") if promise.is_today else
                    _("Hello %(name)s, I'll pay you %(amount)s on %(date)s. Thank you for waiting!")) % {
                        **values, "amount": money(min(promise.left, amount) if promise.left else amount), "date": date_format(promise.day, "j F")}
        elif own := text_for(person, "owe_late" if due and today and due < today else "owe", **values, date=date_format(due, "j F") if due else ""):
            text = own
        elif due and today and due < today:
            text = _("Hello %(name)s, sorry, I'm late with the %(amount)s I owe you. I'll pay it as soon as I can. Thank you for waiting!") % values
        elif due:
            text = _("Hello %(name)s, I haven't forgotten the %(amount)s I owe you. I'll pay it by %(date)s. Thank you!") % {**values, "date": date_format(due, "j F")}
        else:
            text = _("Hello %(name)s, I haven't forgotten the %(amount)s I owe you. I'll pay it back soon. Thank you!") % values
        return Message(text, person.phone)


def new_day(person, amount, day, late=False, part=0, lang=None):
    """To someone you owe, whose day the plan can't keep (overview/pay_back.py): the day it can. `part`: what they get this month already."""
    from .templatetags.ui import money

    with theirs.on(person, lang):
        values = {"name": name_for(person), "amount": money(amount), "date": date_format(day, "j F Y")}
        if own := text_for(person, "new_day", **values):
            return Message(own, person.phone)
        text = _("Hello %(name)s, sorry, I'm late with the %(amount)s I owe you.") if late else _("Hello %(name)s, about the %(amount)s I owe you: I need a little more time.")
        text += " " + (_("I'll give you %(part)s this month, and all of it by %(date)s.") if part else _("I'll pay all of it by %(date)s."))
        return Message((text + " " + _("Thank you for waiting!")) % {**values, "part": money(part)}, person.phone)


def part_due(person, remaining):
    """What to ask for: on an installment plan the installment (and anything late), else all of it. `person`: a ledger's, with its plan."""
    from apps.plans.services import status

    plan = getattr(person, "plan", None)
    return (status(plan).next_amount or remaining) if plan else remaining
