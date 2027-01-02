"""Finding your way in Credit cards: every card page, for the bar on top, its "All" box and the app's search (core/page_bar.py).

One list (GROUPS), so a new page is added in one place: (page, name, what it's for, icon, other words someone may type).
Words shown to people are marked for translation here and translated where they're shown.
"""
from django.utils.translation import gettext_lazy, gettext_noop as N_

from apps.core.page_bar import Area

GROUPS = [
    (gettext_lazy("Your cards"), [
        ("card_dashboard", N_("Overview"), N_("What you owe, what to pay next and what to do today"), "grid", "dashboard home summary"),
        ("card_list", N_("My cards"), N_("Every card: open, change, stop using or delete one"), "cards", "list edit delete limit"),
        ("card_create", N_("Add a card"), N_("Its limit, bill day and pay-by day"), "plus", "new create"),
        ("card_dates", N_("Card dates"), N_("When each bill is made and when to pay it"), "calendar", "bill day due statement"),
        ("card_best_day", N_("Best card each day"), N_("The card that gives you the longest time to pay"), "sparkles", "which card use"),
        ("card_travel", N_("Before you travel"), N_("Bills due while you're away, which card to take, and what to tell the bank"), "globe", "trip abroad foreign passport dollar endorsement holiday tour airport lounge"),
        ("card_lost_any", N_("Lost a card?"), N_("Call the bank, then what to do, step by step"), "shield", "stolen lost block theft thief snatched missing card hotline gd police"),
        ("card_higher_limit", N_("A higher limit?"), N_("Is it a good time to ask, how much for, and the letter"), "trend", "raise increase limit enhancement credit limit letter bank ask"),
        ("card_first_any", N_("First month with a new card"), N_("Activate it, PIN, SMS alerts, the first bill: each with its day"), "sparkles", "activate activation pin sms alert new card welcome start"),
        ("card_papers", N_("Card papers"), N_("A photo of each card's agreement, fee list and closing letter"), "doc-check", "document agreement schedule of charges closing letter noc no dues certificate photo pdf"),
        ("card_new_offer", N_("A new card on offer?"), N_("Is it worth it for the way you shop, and what to ask before you sign"), "scale", "apply take another card agent sales yearly annual fee free for life lifetime worth compare"),
        ("card_offers", N_("Offers on your cards"), N_("Cashback, discounts and 0% EMI you saved"), "gift", "cashback discount buy one get one"),
        ("card_family", N_("Family cards"), N_("What each family member spent on their add-on card"), "users", "add-on supplementary"),
        ("wallet_check", N_("Check your balances"), N_("What each card really owes and each wallet holds, matched on one page"), "check", "match reconcile correct wrong bank app"),
        ("card_match_start", N_("Match with the bank"), N_("What the bank shows is different? Tick the records one by one and find it"), "doc-check", "reconcile difference wrong balance statement tick missing"),
        ("people_order:card", N_("Order of your cards"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
        ("card_lists", N_("Banks & card types"), N_("The names you pick from, and each bank's phone and email"), "bank", "hotline customer care visa mastercard"),
    ]),
    (gettext_lazy("Merchants"), [
        ("card_merchants", N_("All merchants"), N_("Who holds your money: open, change or delete one"), "users", "merchant list qr agent shop cash edit delete"),
        ("people_order:merchant", N_("Order of your merchants"), N_("Give them serial numbers: every list you pick a merchant from follows your order"), "list", "serial number sort arrange position"),
        ("card_merchant_add", N_("Add a merchant"), N_("Name, phone and the cut they keep"), "plus", "new create merchant"),
        ("card_entry_new:merchant", N_("Cash through a merchant"), N_("You paid a merchant by card, to get cash"), "banknotes", "qr pay merchant record"),
        ("card_return_new", N_("Money a merchant gave back"), N_("Into your cash, bank or bKash"), "arrow-down", "got it back return"),
        ("card_check", N_("Check first"), N_("Before paying a merchant: which card, and can you pay it back"), "shield", "check before paying merchant"),
        ("people_remind", N_("Remind them"), N_("A message ready for each who holds your money: one tap, then send"), "bell", "whatsapp sms late reminder everyone"),
        ("people_on_time", N_("Who pays on time"), N_("Merchants, family and debtors side by side: look before you give more"), "trophy", "late best worst trust reliable compare"),
        ("card_merchant_report", N_("Merchants' report card"), N_("Who gives it back on time, and what each one cost you"), "trophy", "late best worst"),
        ("card_practice", N_("Practice"), N_("What if a merchant stops? Nothing real is changed"), "target", "what if"),
    ]),
    (gettext_lazy("Paying the bills"), [
        ("card_plan", N_("Pay plan"), N_("Which money pays which bill, month by month"), "pie", "free of debt when"),
        ("card_today", N_("Today's step"), N_("The one thing to do with your cards today"), "check", "today now"),
        ("card_entry_new:pay", N_("Pay a bill"), N_("Record a payment to a card"), "banknotes", "payment record"),
        ("card_emi_compare", N_("Merchant or EMI?"), N_("Which one costs less for a bill"), "scale", "installment compare"),
        ("card_move_balance", N_("Move a balance to another bank"), N_("A bank offers to take over what you owe: is it cheaper?"), "swap", "balance transfer transfer loan takeover interest fee"),
        ("card_emi_new", N_("Turn it into an EMI"), N_("When the bank splits a bill into monthly parts"), "calc", "installment new emi"),
    ]),
    (gettext_lazy("What you spent"), [
        ("card_entry_new:spend", N_("Bought something"), N_("Record a purchase on a card"), "cart", "purchase shopping record"),
        ("card_sms", N_("Record from an SMS"), N_("Paste the bank's message, the app fills it in"), "chat", "message paste many"),
        ("card_records", N_("All card records"), N_("Everything on every card: find, change or delete one"), "list", "entries history edit delete"),
        ("card_refunds", N_("Refunds to come"), N_("A shop's refund or a cashback that isn't on your card yet"), "undo", "return returned cancelled order cashback waiting money back"),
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
        ("people_on_time_me", N_("How you pay"), N_("Your bills, creditors and shops: how often you paid on time"), "trophy", "my late record score streak"),
        ("card_guide", N_("Guide"), N_("What to tap for each thing that happens, with examples"), "book", "help how to"),
        ("card_cib", N_("Your CIB report"), N_("How to see it, what it should say about your cards, and the letter if it's wrong"), "search", "credit report score bureau bangladesh bank loan classified defaulter correction"),
        ("card_tax_year", N_("For your tax return"), N_("What you owed on 30 June, and what you bought in that year"), "note", "income tax return nbr assets liabilities it10b lawyer june"),
        ("card_rights", N_("Your rights as a cardholder"), N_("What the bank may charge, and what it may not"), "shield", "bangladesh bank complaint interest"),
    ]),
]

# The bar until a person chooses their own (the first four on a phone too), and what else lights each one up.
USUAL = ("card_dashboard", "card_list", "card_merchants", "card_plan", "card_records", "card_dates", "card_mfs")
COVERS = {
    "card_list": r"^card_(detail|pay_less|statement|history|close|offers?|best_day|review|lists|family|travel|lost|lost_any|limit_nudge|higher_limit|new_offer|first|first_any|papers|paper_add|paper_edit)$",
    "card_merchants": r"^card_merchant",
    "card_plan": r"^card_(plan|today|practice|check$|move_balance)",
    "card_match_start": r"^card_match",
    "card_records": r"^card_(entry_detail|categories|repeats|refunds)",
    "card_mfs": r"^card_(mfs|charge|ways)",
}
# A word or two for each, for the bar.
SHORT = {
    "card_create": N_("Add card"), "card_list": N_("Cards"), "card_dates": N_("Dates"), "card_best_day": N_("Best card"), "card_offers": N_("Offers"), "card_travel": N_("Travel"), "card_lost_any": N_("Lost card"), "card_higher_limit": N_("Higher limit"), "card_new_offer": N_("New card?"), "card_first_any": N_("First month"), "card_papers": N_("Papers"),
    "card_family": N_("Family"), "card_lists": N_("Banks"), "card_match_start": N_("Match"), "people_order:card": N_("Order"), "people_order:merchant": N_("Order"), "card_merchants": N_("Merchants"), "card_merchant_add": N_("Add merchant"),
    "card_entry_new:merchant": N_("Pay merchant"), "card_return_new": N_("Got it back"), "card_merchant_report": N_("Report card"), "people_remind": N_("Remind"), "people_on_time": N_("On time"), "people_on_time_me": N_("How you pay"),
    "card_plan": N_("Plan"), "card_today": N_("Today"), "card_emi_new": N_("New EMI"), "card_emi_compare": N_("EMI or not"), "card_move_balance": N_("Move balance"),
    "card_entry_new:spend": N_("Bought"), "card_sms": N_("From SMS"), "card_records": N_("Records"), "card_repeats": N_("Repeating"), "card_refunds": N_("Refunds"),
    "card_categories": N_("Categories"), "card_entry_new:cash": N_("To bKash"), "card_charges": N_("Charges"), "card_ways": N_("Ways"),
    "card_summary": N_("Month"), "card_year": N_("Year"), "card_rights": N_("Rights"), "card_cib": N_("CIB"), "card_tax_year": N_("Tax"),
}

AREA = Area(
    key="cards", title=gettext_lazy("Everything in credit cards"), label=gettext_lazy("Credit card pages"), groups=GROUPS, usual=USUAL,
    short=SHORT, covers=COVERS, pages=r"^(card_|people_order:(card|merchant)$)", home="card_dashboard",
    # No bar on: a form (one job at a time, with its own way back) and a merchant's own page (not the owner looking).
    forms=r"_(new|add|edit|create|delete|remove|save|toggle|ics|sms|text)$|^card_(merchant_page|calendar|return|move$|move_(?!balance))",
    hint=gettext_lazy("Nothing by that name. Try another word, like “bill” or “bKash”."))


def search_pages():
    """For the app's search (core/search.PAGES): (title, page, area, other words); the overview is there as "Credit cards"."""
    return [(n, u, "personal", words) for _title, rows in GROUPS for u, n, _text, _icon, words in rows if u not in ("card_dashboard", "people_remind", "people_on_time", "people_on_time_me", "wallet_check")]
