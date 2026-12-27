"""Finding your way in Credit cards: the bar on every card page and its "All" box, and the same pages for the app's search.

One list (GROUPS), so a new page is added in one place: (url name, name, what it's for, icon, other words someone may type).
Words shown to people are marked for translation here and translated where they're shown.
"""
import re
from dataclasses import dataclass

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext, gettext_lazy, gettext_noop as N_

GROUPS = [
    (gettext_lazy("Your cards"), [
        ("card_list", N_("My cards"), N_("Every card: open, change, stop using or delete one"), "cards", "list edit delete limit"),
        ("card_create", N_("Add a card"), N_("Its limit, bill day and pay-by day"), "plus", "new create"),
        ("card_dates", N_("Card dates"), N_("When each bill is made and when to pay it"), "calendar", "bill day due statement"),
        ("card_best_day", N_("Best card each day"), N_("The card that gives you the longest time to pay"), "sparkles", "which card use"),
        ("card_offers", N_("Offers on your cards"), N_("Cashback, discounts and 0% EMI you saved"), "gift", "cashback discount buy one get one"),
        ("card_family", N_("Family cards"), N_("What each family member spent on their add-on card"), "users", "add-on supplementary"),
        ("card_lists", N_("Banks & card types"), N_("The names you pick from, and each bank's phone and email"), "bank", "hotline customer care visa mastercard"),
    ]),
    (gettext_lazy("Merchants"), [
        ("card_merchants", N_("All merchants"), N_("Who holds your money: open, change or delete one"), "users", "merchant list qr agent shop cash edit delete"),
        ("card_merchant_add", N_("Add a merchant"), N_("Name, phone and the cut they keep"), "plus", "new create merchant"),
        ("card_entry_new:merchant", N_("Cash through a merchant"), N_("You paid a merchant by card, to get cash"), "banknotes", "qr pay merchant record"),
        ("card_return_new", N_("Money a merchant gave back"), N_("Into your cash, bank or bKash"), "arrow-down", "got it back return"),
        ("card_check", N_("Check first"), N_("Before paying a merchant: which card, and can you pay it back"), "shield", "check before paying merchant"),
        ("card_merchant_report", N_("Merchants' report card"), N_("Who gives it back on time, and what each one cost you"), "trophy", "late best worst"),
        ("card_practice", N_("Practice"), N_("What if a merchant stops? Nothing real is changed"), "target", "what if"),
    ]),
    (gettext_lazy("Paying the bills"), [
        ("card_plan", N_("Pay plan"), N_("Which money pays which bill, month by month"), "pie", "free of debt when"),
        ("card_today", N_("Today's step"), N_("The one thing to do with your cards today"), "check", "today now"),
        ("card_entry_new:pay", N_("Pay a bill"), N_("Record a payment to a card"), "banknotes", "payment record"),
        ("card_emi_compare", N_("Merchant or EMI?"), N_("Which one costs less for a bill"), "scale", "installment compare"),
        ("card_emi_new", N_("Turn it into an EMI"), N_("When the bank splits a bill into monthly parts"), "calc", "installment new emi"),
    ]),
    (gettext_lazy("What you spent"), [
        ("card_entry_new:spend", N_("Bought something"), N_("Record a purchase on a card"), "cart", "purchase shopping record"),
        ("card_sms", N_("Record from an SMS"), N_("Paste the bank's message, the app fills it in"), "chat", "message paste many"),
        ("card_records", N_("All card records"), N_("Everything on every card: find, change or delete one"), "list", "entries history edit delete"),
        ("card_repeats", N_("Repeating purchases"), N_("Netflix, mobile package, gym… charged every month"), "repeat", "subscription"),
        ("card_categories", N_("Card spending by category"), N_("Food, travel, bills… and a cap for each"), "chart", "category cap"),
    ]),
    (gettext_lazy("bKash, Nagad and what it costs"), [
        ("card_mfs", N_("Mobile banking"), N_("Your bKash, Nagad and Rocket, with their charges"), "phone", "bkash nagad rocket upay"),
        ("card_entry_new:cash", N_("Card to bKash or Nagad"), N_("Record money you moved from a card"), "arrow-right", "cash out add money"),
        ("card_charges", N_("What moving money costs"), N_("Each bank's charge for bKash, Nagad, Rocket"), "percent", "charge fee"),
        ("card_ways", N_("What each way cost"), N_("Merchant, bKash or another card: which was cheapest"), "scale", "cheapest compare"),
    ]),
    (gettext_lazy("Looking back, and help"), [
        ("card_summary", N_("Your month in short"), N_("Bought, paid, fees: one page a month"), "note", "month summary"),
        ("card_year", N_("The year on one page"), N_("What the cards cost, and what to do better"), "calendar", "year end"),
        ("card_review", N_("Card review"), N_("Which cards are worth keeping"), "trophy", "keep close annual fee"),
        ("card_guide", N_("Guide"), N_("What to tap for each thing that happens, with examples"), "book", "help how to"),
        ("card_rights", N_("Your rights as a cardholder"), N_("What the bank may charge, and what it may not"), "shield", "bangladesh bank complaint interest"),
    ]),
]

# The bar itself: (url name, name, icon, which pages belong to it, shown on a phone too).
BAR = [
    ("card_dashboard", N_("Overview"), "grid", r"^card_dashboard$", True),
    ("card_list", N_("Cards"), "cards", r"^card_(list|detail|statement|history|close|offers?|best_day|review|lists)$", True),
    ("card_merchants", N_("Merchants"), "users", r"^card_merchant", True),
    ("card_plan", N_("Plan"), "pie", r"^card_(plan|today|practice|check$)", True),
    ("card_records", N_("Records"), "list", r"^card_(records|entry_detail|categories|repeats)", False),
    ("card_dates", N_("Dates"), "calendar", r"^card_dates$", False),
    ("card_mfs", N_("Mobile banking"), "phone", r"^card_(mfs|charge|ways)", False),
]
# No bar on: a form (one job at a time, with its own way back) and a merchant's own page (not the owner looking).
FORMS = re.compile(r"_(new|add|edit|create|delete|remove|save|toggle|ics|sms|text)$|^card_(merchant_page|calendar|return|move)")


@dataclass
class Page:
    url: str
    name: str
    text: str
    icon: str
    words: str = ""
    here: bool = False


def _url(name):
    name, _sep, arg = name.partition(":")
    try:
        return reverse(name, args=[arg] if arg else [])
    except NoReverseMatch:
        return ""


def groups(path=""):
    """[(title, [Page])] in the language that's on."""
    out = []
    for title, rows in GROUPS:
        pages = [Page(_url(u), gettext(n), gettext(t), icon, f"{n} {t} {words}".lower()) for u, n, t, icon, words in rows]
        for p in pages:
            p.here = p.url == path
        out.append((str(title), [p for p in pages if p.url]))
    return out


def bar(match):
    """The bar for this page ([Page], phone or not), or None where there is none."""
    name = getattr(match, "url_name", None) or ""
    if not name.startswith("card_") or match.namespace or FORMS.search(name):
        return None
    out = []
    for u, n, icon, mine, phone in BAR:
        p = Page(_url(u), gettext(n), "", icon, here=bool(re.search(mine, name)))
        p.phone, p.exact = phone, name == u
        out.append(p)
    return out


def search_pages():
    """For the app's search (core/search.PAGES): (title, url name, area, other words)."""
    return [(n, u, "personal", words) for _title, rows in GROUPS for u, n, _text, _icon, words in rows if ":" not in u]
