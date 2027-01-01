"""Finding your way in Creditors, Debtors and Shop dues: the pages for their bars and "All" boxes (core/page_bar.py).

All three share one box, their own pages first: the same person looks at all of them, and "who owes whom" is one question.
"""
from django.utils.translation import gettext_lazy, gettext_noop as N_

from .page_bar import Area

CREDITORS = (gettext_lazy("People you owe (creditors)"), [
    ("dashboard", N_("Creditors Overview"), N_("How much you owe, what's late and what's next"), "grid", "borrowed loan total"),
    ("creditor_list", N_("All creditors"), N_("Everyone you borrowed from: open, change or delete one"), "users", "list lender edit delete excel pdf import"),
    ("creditor_create", N_("Add a creditor"), N_("Someone new you borrowed from"), "plus", "new create person"),
    ("pick:borrow", N_("I borrowed"), N_("Record money you took from someone"), "arrow-down", "loan taken record"),
    ("pick:repay", N_("I paid back"), N_("Record money you gave back"), "arrow-up", "repaid payment record"),
    ("creditor_list?due=late", N_("Late to pay back"), N_("Creditors whose day has passed"), "alert", "overdue due date"),
    ("pay_back", N_("When will you be clear?"), N_("One amount a month: who to pay first, and the month you owe nobody"), "target", "pay back plan debt free loan finish date snowball interest first clear"),
    ("extra_money", N_("Extra money came"), N_("Split a bonus or a gift between your bills, who you owe and your savings"), "gift", "bonus gift eid windfall sold split share sooner clear"),
    ("people_on_time_me", N_("How you pay"), N_("Card bills, creditors and shops: how often you paid on time"), "trophy", "my late record score streak on time"),
    ("creditor_categories", N_("Creditor categories"), N_("Family, bank, friends… the names you pick from"), "tag", "group type"),
    ("people_order:creditor", N_("Order of your creditors"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
    ("file_look:creditors", N_("Look of the creditors' files"), N_("Your text on top or at the bottom, columns, paper, colour, signature"), "palette", "pdf excel design template header footer letterhead"),
])
DEBTORS = (gettext_lazy("People who owe you (debtors)"), [
    ("debtor_dashboard", N_("Debtors Overview"), N_("How much is out, what's late and what's next"), "grid", "lent total"),
    ("debtor_list", N_("All debtors"), N_("Everyone you lent to: open, change or delete one"), "users", "list borrower edit delete excel pdf import"),
    ("debtor_create", N_("Add a debtor"), N_("Someone new you lent money to"), "plus", "new create person"),
    ("pick:lend", N_("I lent"), N_("Record money you gave to someone"), "arrow-up", "loan given record"),
    ("pick:collect", N_("I got it back"), N_("Record money someone gave back"), "arrow-down", "received collected record"),
    ("trip_list", N_("Trips and shared costs"), N_("Several people, many bills: who gives whom at the end, in the fewest payments"), "map", "tour travel friends flatmates mess hotel settle splitwise group"),
    ("thing_list", N_("Things lent"), N_("Who has your book, drill or charger, and what you have of theirs"), "wrench", "borrowed item tool umbrella charger return object stuff"),
    ("split_list", N_("Split a bill"), N_("One restaurant or trip bill, shared: each one's part, with a message ready"), "pie", "share friends restaurant dinner trip divide equally group"),
    ("debtor_list?due=late", N_("Late to give back"), N_("Debtors whose day has passed"), "alert", "overdue due date"),
    ("people_remind", N_("Remind them"), N_("A message ready for each who owes you: one tap, then send"), "bell", "whatsapp sms late reminder everyone merchant"),
    ("people_remind?show=said", N_("They gave a day"), N_("Who told you which day they'll pay"), "calendar", "promise promised date said word"),
    ("pay_me_back", N_("When will they pay me back?"), N_("For each debtor, the likely day, from how they've paid so far"), "target", "expected money back estimate forecast collect date when"),
    ("people_on_time", N_("Who pays on time"), N_("Debtors, merchants and family side by side: look before you lend again"), "trophy", "late best worst trust reliable compare score"),
    ("debtor_categories", N_("Debtor categories"), N_("Family, friends, staff… the names you pick from"), "tag", "group type"),
    ("people_order:debtor", N_("Order of your debtors"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
    ("file_look:debtors", N_("Look of the debtors' files"), N_("Your text on top or at the bottom, columns, paper, colour, signature"), "palette", "pdf excel design template header footer letterhead"),
])
SHOPS = (gettext_lazy("Shop dues (baki)"), [
    ("shop_dashboard", N_("Shop dues overview"), N_("What you owe shops, and what's late"), "grid", "baki due total"),
    ("shop_list", N_("All shops"), N_("Every shop: open, change or delete one"), "cart", "list edit delete excel pdf import"),
    ("shop_create", N_("Add a shop"), N_("A shop you buy from now and pay later"), "plus", "new create"),
    ("pick:shop", N_("Bought or paid"), N_("Record a purchase on baki, or a payment"), "banknotes", "purchase payment record credit"),
    ("shop_list?due=late", N_("Shops to pay now"), N_("Shops whose day has passed"), "alert", "overdue late due date"),
    ("shop_categories", N_("Shop categories"), N_("Grocery, pharmacy… the names you pick from"), "tag", "group type"),
    ("people_order:shop", N_("Order of your shops"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
    ("file_look:shops", N_("Look of the shops' files"), N_("Your text on top or at the bottom, columns, paper, colour, signature"), "palette", "pdf excel design template header footer letterhead"),
])
TOGETHER = (gettext_lazy("All of them together"), [
    ("people", N_("Both ways"), N_("People you owe who also owe you: set one against the other"), "swap", "set off cancel out"),
    ("message_words", N_("Your own words"), N_("How your WhatsApp and SMS messages say it, in Bangla and in English"), "edit", "message text reminder whatsapp sms wording template"),
    ("week", N_("This week"), N_("Everything to do with your money in the next 7 days, one tap each"), "doc-check", "to do bills today tomorrow late"),
    ("upcoming", N_("Upcoming money"), N_("What's coming in and going out, day by day"), "calendar", "due date reminder forecast"),
    ("no_income", N_("A month without income"), N_("How long your money lasts, what can't wait, and whom to ask for more time"), "shield", "job loss lost unemployed salary late emergency runway bad day survive"),
    ("money_report", N_("Money report"), N_("Every part of your money on one page"), "note", "pdf print summary"),
    ("year", N_("Your year"), N_("The whole year on one page, and budgets for the next one"), "sparkles", "end january best month budget last"),
    ("card_merchants", N_("Card merchants"), N_("Who holds your card money"), "banknotes", "merchant qr"),
])

SHORT = {
    "dashboard": N_("Overview"), "debtor_dashboard": N_("Overview"), "shop_dashboard": N_("Overview"),
    "creditor_list": N_("Creditors"), "debtor_list": N_("Debtors"), "shop_list": N_("Shops"),
    "creditor_create": N_("Add"), "debtor_create": N_("Add"), "shop_create": N_("Add"),
    "creditor_list?due=late": N_("Late"), "debtor_list?due=late": N_("Late"), "shop_list?due=late": N_("Late"),
    "creditor_categories": N_("Categories"), "debtor_categories": N_("Categories"), "shop_categories": N_("Categories"),
    "people_order:creditor": N_("Order"), "people_order:debtor": N_("Order"), "people_order:shop": N_("Order"),
    "file_look:creditors": N_("Files"), "file_look:debtors": N_("Files"), "file_look:shops": N_("Files"),
    "people_remind": N_("Remind"), "split_list": N_("Split a bill"), "trip_list": N_("Trips"), "thing_list": N_("Things lent"), "message_words": N_("Your words"), "people_remind?show=said": N_("Gave a day"), "people_on_time": N_("On time"), "people_on_time_me": N_("How you pay"), "pay_back": N_("Clear by"), "extra_money": N_("Extra money"), "no_income": N_("No income"), "pay_me_back": N_("Back by"), "week": N_("This week"), "upcoming": N_("Upcoming"), "money_report": N_("Report"), "year": N_("Your year"), "card_merchants": N_("Merchants"),
}
HINT = gettext_lazy("Nothing by that name. Try another word, like “late” or “paid”.")


def _area(key, one, first, usual, picks, label, more="$^"):
    rest = [g for g in (CREDITORS, DEBTORS, SHOPS) if g is not first]
    return Area(
        key=key, title=gettext_lazy("Borrowing & lending"), label=label, groups=[first, *rest, TOGETHER], usual=usual, short=SHORT,
        covers={f"file_look:{one}s": rf"^file_look:{one}_statement$", f"{one}_list": rf"^({one}_detail|people_order:{one}|file_look:{one}.*)$"},
        pages=rf"^({usual[0]}|{one}_(list|detail|categories)|pick:({picks})|people_order:{one}|file_look:{one}(s|_statement)|{more})$",
        forms=r"^$", hint=HINT, home=usual[0])


AREAS = (
    _area("creditors", "creditor", CREDITORS, ("dashboard", "creditor_list", "pick:borrow", "pick:repay", "pay_back", "creditor_create", "creditor_list?due=late"),
          "borrow|repay", gettext_lazy("Creditor pages"), "people_on_time_me|pay_back|extra_money"),
    _area("debtors", "debtor", DEBTORS, ("debtor_dashboard", "debtor_list", "pick:lend", "pick:collect", "debtor_create", "people_remind", "split_list", "trip_list", "thing_list", "pay_me_back", "debtor_list?due=late"),
          "lend|collect", gettext_lazy("Debtor pages"), "people_remind|people_on_time|pay_me_back|message_words|split_(list|detail)|trip_(list|detail)|thing_list"),
    _area("shops", "shop", SHOPS, ("shop_dashboard", "shop_list", "pick:shop", "shop_create", "shop_list?due=late"),
          "shop", gettext_lazy("Shop dues pages")),
)


def search_pages():
    """For the app's search (core/search.PAGES): (title, page, area, other words), without the ones it names itself."""
    named = {"dashboard", "debtor_dashboard", "shop_dashboard", *(row[0] for row in TOGETHER[1])}
    return [(name, key, "personal", words) for _title, rows in (CREDITORS, DEBTORS, SHOPS) for key, name, _text, _icon, words in rows if key not in named]
