"""Your own words for the ready messages (WhatsApp and SMS): asking for money back, "I haven't forgotten", "I got your payment"…

The page (/core/my-words/) has a box for each message, in Bangla and in English apart, with the app's own words shown in it until you type.
{name}, {amount}, {date}, {left} and {me} are filled in for each person. A text with a word there is nothing for this time (a {date} when
no day was agreed) isn't used that once: the app's own words go instead, so a message never has a hole in it.

Used by nudges.py (debtors, creditors, shops, family members), household/month_end.py (their month's account), slip.py, debtors/split.py, trips.py and things.py, goals/samity_run.py and the cards' merchants (cards/views._remind_text). What the app
sends by itself (merchants' emails and SMS) and reminders of a day someone promised keep the app's words.
"""
import re
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone, translation
from django.utils.formats import date_format
from django.utils.translation import gettext as _, gettext_lazy, pgettext_lazy

from .models import MessageText
from .once import once
from . import pay_to

MOST = 600                                    # letters: a WhatsApp link and an SMS must hold it
WORDS = {"name": gettext_lazy("Their name"), "amount": gettext_lazy("The amount"), "date": pgettext_lazy("in a message", "The day"),
         "left": gettext_lazy("What's left"), "me": gettext_lazy("Your name"),
         "month": pgettext_lazy("in a message", "The month"), "account": gettext_lazy("The whole account"), "bought": gettext_lazy("What they bought"),
         "given": gettext_lazy("What you gave back"), "title": pgettext_lazy("in a message", "What it was for"), "total": gettext_lazy("The whole bill"), "to": pgettext_lazy("in a message", "Who gets it"),
         "pay_to": gettext_lazy("Where to send it")}


@dataclass(frozen=True)
class Kind:
    key: str
    title: str
    when: str                                 # who gets it, and when
    words: tuple = ("name", "amount", "date", "me")


KINDS = {k.key: k for k in (
    Kind("ask", gettext_lazy("Asking for your money"), gettext_lazy("To a debtor, before the day or when there is none"), ("name", "amount", "date", "pay_to", "me")),
    Kind("ask_late", gettext_lazy("The day has passed"), gettext_lazy("To a debtor who is late"), ("name", "amount", "date", "pay_to", "me")),
    Kind("merchant", gettext_lazy("Asking a card merchant"), gettext_lazy("To a merchant who still has your card money")),
    Kind("owe", gettext_lazy("I haven't forgotten"), gettext_lazy("To a creditor, a shop or a family member you owe")),
    Kind("owe_late", gettext_lazy("Sorry, I'm late"), gettext_lazy("To a creditor or a shop, after the day")),
    Kind("new_day", gettext_lazy("I need more time"), gettext_lazy("To a creditor or a shop, from “When will you be clear?”: the new day you'll pay")),
    Kind("account", gettext_lazy("The month's account"), gettext_lazy("To a family member: what they bought, what you gave back and what's left"),
         ("name", "month", "account", "bought", "given", "left", "me")),
    Kind("split", gettext_lazy("Your part of a bill"), gettext_lazy("To each one you shared a bill with (“Split a bill”)"), ("name", "title", "amount", "total", "date", "pay_to", "me")),
    Kind("trip", gettext_lazy("Your part of a trip"), gettext_lazy("To each one who has something to give at the end (“Trips and shared costs”)"), ("name", "title", "amount", "to", "total", "me")),
    Kind("samity", gettext_lazy("Your samity payment"), gettext_lazy("To a member who hasn't paid, of a samity you run"), ("name", "title", "amount", "date", "pay_to", "me")),
    Kind("thing", gettext_lazy("Asking for your thing back"), gettext_lazy("To somebody who has your book, drill or charger (“Things lent”)"), ("name", "title", "date", "me")),
    Kind("got", gettext_lazy("I got your money"), gettext_lazy("From a slip: someone paid you or lent to you"), ("name", "amount", "date", "left", "me")),
    Kind("gave", gettext_lazy("I paid you"), gettext_lazy("From a slip: you paid someone or lent to them"), ("name", "amount", "date", "left", "me")),
)}


def saved(user_id):
    """{(key, language): text} of one person, and their name as {"me": …}. Asked once per page."""
    def ask():
        texts = {(t.key, t.lang): t.text for t in MessageText.objects.filter(user=user_id)}
        if any("{me}" in t for t in texts.values()):
            from django.contrib.auth import get_user_model

            u = get_user_model().objects.get(pk=user_id)
            texts["me"] = u.get_full_name() or u.username
        return texts
    return once(("my words", user_id), ask)


def used(text):
    """The {words} in a text."""
    return re.findall(r"\{(\w*)\}", text)


def text_for(person, key, **values):
    """Your own words for `key` in the language that's on, filled in for this person; "" when there are none, or when they need
    something there is nothing for this time."""
    user_id = getattr(person, "user_id", None)
    if not user_id:
        return ""
    texts = saved(user_id)
    text = texts.get((key, (translation.get_language() or "en")[:2]), "")
    if not text:
        return ""
    values["me"], values["pay_to"] = texts.get("me", ""), texts.get((pay_to.MINE, ""), "")
    if any(not values.get(w) for w in used(text)):
        return ""
    return re.sub(r"\{(\w+)\}", lambda m: str(values[m[1]]), text)


# ── the page ──

def _account_sample(person, today):
    """A made-up month of a family member: three purchases, a part given back."""
    from apps.household.month_end import Account, first_of
    from .nudges import name_for
    from .templatetags.ui import money

    month = first_of(first_of(today) - timedelta(days=1))
    things = [SimpleNamespace(amount=Decimal(a), date=month, description="", category=SimpleNamespace(name=name))
              for a, name in ((1800, _("Fish")), (900, _("Groceries")), (300, _("Vegetables")))]
    a = Account(person, month, today, bought=things, given=Decimal(1000))
    values = {"name": name_for(person), "month": date_format(month, "F Y"), "account": a.sums(), "bought": money(a.spent), "given": money(a.given), "left": money(a.left)}
    text = start = a.text()
    for word in ("account", "name", "month"):
        start = start.replace(values[word], "{%s}" % word)
    return text, start, values


def _split_sample(person, lang):
    """A made-up restaurant bill."""
    from apps.debtors import split
    from .nudges import name_for
    from .templatetags.ui import money

    amount, bill = Decimal(450), SimpleNamespace(title=_("Dinner with friends"), total=Decimal(1800), date=timezone.localdate())
    values = {"title": bill.title, "name": name_for(person), "amount": money(amount), "total": money(bill.total), "date": date_format(bill.date, "j F")}
    text = start = split.message(person, bill, amount, lang).text
    for word, said in values.items():
        start = start.replace(said, "{%s}" % word)
    return text, start, values


def _thing_sample(person, kind, lang):
    """A made-up trip, samity or thing lent."""
    from .nudges import name_for
    from .templatetags.ui import money

    today, amount, total = timezone.localdate(), Decimal(1250), Decimal(9600)
    day = today - timedelta(days=12)
    values = {"name": name_for(person), "date": date_format(day, "j F")}
    who = SimpleNamespace(name=values["name"], phone="", user_id=None)
    if kind == "trip":
        from apps.debtors.trips import message

        values = {"name": values["name"], "title": _("Cox's Bazar"), "amount": money(amount), "to": _("Rahim"), "total": money(total)}
        text = message(who, SimpleNamespace(title=values["title"]), [(values["to"], amount)], total, lang).text
    elif kind == "samity":
        from apps.goals.samity_run import message

        values.update(title=_("Office samity"), amount=money(amount))
        text = message(who, SimpleNamespace(name=values["title"]), amount, day, lang=lang).text
    else:
        from apps.debtors.things import message

        values["title"] = _("Drill machine")
        text = message(SimpleNamespace(name=values["name"], phone="", user_id=None, way="LENT", thing=values["title"], since=day), None, lang).text
    start = text
    for word, said in values.items():
        start = start.replace(said, "{%s}" % word)
    return text, start, values


def _sample(kind, lang):
    """The app's own words for it on made-up figures, the same with its {words} in it (to start from), and what they are here."""
    from . import nudges, slip
    from .templatetags.ui import money

    today = timezone.localdate()
    with translation.override(lang):
        person = SimpleNamespace(name="Karim", name_bn="করিম", phone="", user_id=None)
        amount, left, day = Decimal(5000), Decimal(2000), today + timedelta(days=5)
        late = today - timedelta(days=3)
        when = {"ask_late": late, "owe_late": late, "got": today, "gave": today}.get(kind.key, day)
        if kind.key == "account":
            return _account_sample(person, today)
        if kind.key == "merchant":
            from apps.cards.views import _remind_text

            text = _remind_text(SimpleNamespace(name=nudges.name_for(person), user_id=None), amount, due=when)
        elif kind.key in ("got", "gave"):
            text = slip.message("debtor" if kind.key == "got" else "creditor", False, person, SimpleNamespace(amount=amount, date=when), left, lang).text
        elif kind.key == "split":
            return _split_sample(person, lang)
        elif kind.key in ("trip", "samity", "thing"):
            return _thing_sample(person, kind.key, lang)
        elif kind.key.startswith("ask"):
            text = nudges.owes_you(person, amount, when).text
        elif kind.key == "new_day":
            text = nudges.new_day(person, amount, when).text
        else:
            text = nudges.you_owe(person, amount, when, today).text
        values = {"name": nudges.name_for(person), "amount": money(amount), "date": date_format(when, "j F"), "left": money(left)}
        start = text
        for word, said in (("date", date_format(when, "j F Y")), ("date", date_format(when, "j M")), *values.items()):
            start = start.replace(said, "{%s}" % word)
        return text, start, values


def _wrong(kind, text):
    """What's the matter with a typed text, or ""."""
    if len(text) > MOST:
        return _("Too long for a message: at most %(n)s letters.") % {"n": MOST}
    strange = [w for w in used(text) if w not in kind.words]
    if strange:
        return _("{%(w)s} isn't one of the words that are filled in. Tap one below the box.") % {"w": strange[0]}
    return ""


@login_required
def words_view(request):
    from . import nudges

    lang = nudges.language(request)
    kept = {t.key: t.text for t in MessageText.objects.filter(user=request.user, lang=lang)}
    mine = MessageText.objects.filter(user=request.user, key=pay_to.MINE, lang="").values_list("text", flat=True).first() or ""
    typed, errors = {}, {}
    if request.method == "POST":
        typed = {key: request.POST[key].replace("\r\n", "\n").strip() for key in KINDS if key in request.POST}
        errors = {key: e for key, text in typed.items() if (e := _wrong(KINDS[key], text))}
        typed_mine = pay_to.tidy(request.POST[pay_to.MINE]) if pay_to.MINE in request.POST else mine
        if len(typed_mine) > pay_to.MOST:
            errors[pay_to.MINE] = _("Too long for a message: at most %(n)s letters.") % {"n": pay_to.MOST}
        if not errors:
            with transaction.atomic():
                for key, text in typed.items():
                    if text and text != kept.get(key):
                        MessageText.objects.update_or_create(user=request.user, key=key, lang=lang, defaults={"text": text})
                    elif not text and key in kept:
                        MessageText.objects.filter(user=request.user, key=key, lang=lang).delete()
                if typed_mine and typed_mine != mine:
                    MessageText.objects.update_or_create(user=request.user, key=pay_to.MINE, lang="", defaults={"text": typed_mine})
                elif mine and not typed_mine:
                    MessageText.objects.filter(user=request.user, key=pay_to.MINE, lang="").delete()
            messages.success(request, _("Saved. The messages use your words from now on.") if any(typed.values()) else
                             _("Saved. Messages that ask for money say where to send it.") if typed_mine else _("The app's own words are back."))
            return redirect(reverse("message_words"))
    me = request.user.get_full_name() or request.user.username
    rows = []
    with translation.override(lang):
        tail = pay_to.tail(mine) if mine else ""
    for kind in KINDS.values():
        sample, start, values = _sample(kind, lang)
        rows.append({"kind": kind, "text": typed.get(kind.key, kept.get(kind.key, "")), "sample": sample, "start": start, "error": errors.get(kind.key, ""),
                     "tail": tail if "pay_to" in kind.words else "",
                     "values": {**values, "me": me, "pay_to": mine or "bKash 01711-111111"}, "words": [(w, WORDS[w]) for w in kind.words], "mine": kind.key in kept})
    return render(request, "core/my_words.html", {"rows": rows, "lang": lang, "languages": nudges.LANGUAGES, "most": MOST, "bad": bool(errors),
                                                  "pay_to": typed_mine if request.method == "POST" else mine, "pay_to_error": errors.get(pay_to.MINE, ""), "pay_to_most": pay_to.MOST})
