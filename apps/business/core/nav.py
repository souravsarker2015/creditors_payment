"""Finding your way on the farm: every page, for its bar and "All" box (core/page_bar.py) and the app's search.

A new farm page gets a line in GROUPS: (url name, name, what it's for, icon, other words people type[, capability]). The
capability is the one its view asks for (core/access.py): a farm worker never sees a page they can't open.
"""
from django.utils.translation import gettext_lazy, gettext_noop as N_

from apps.core.page_bar import Area

ENTER, REPORTS, MONEY, SETTINGS, TEAM, DELETE = "enter_data", "view_reports", "view_finance", "manage_settings", "manage_team", "delete"

GROUPS = [
    (gettext_lazy("Every day"), [
        ("business:home", N_("Farm dashboard"), N_("Today on the farm: what needs you, and how it's going"), "home", "start overview"),
        ("business:feed_usage_bulk", N_("Feed given"), N_("Write down the feed each pond got today"), "beaker", "feed usage record daily", ENTER),
        ("business:sale_add", N_("New sale"), N_("Fish sold: weight, price and who bought it"), "cart", "sell record add", ENTER),
        ("business:staff_work", N_("Work sheet"), N_("Who worked today, and on what"), "users", "labour attendance daily", ENTER),
        ("business:water_check", N_("Water check"), N_("Oxygen, pH and temperature of every pond in one go"), "dropper", "ph oxygen quality", ENTER),
        ("business:calendar", N_("Calendar"), N_("Tasks, reminders and what's coming on the farm"), "calendar", "task reminder date"),
        ("business:calendar_add", N_("Task or reminder"), N_("Put something on the farm calendar"), "plus", "add event", ENTER),
        ("business:day_summary", N_("Evening summary"), N_("The day in a few lines, to read or send"), "note", "report send"),
    ]),
    (gettext_lazy("Ponds & fish"), [
        ("business:ponds", N_("Ponds"), N_("Every pond and what's in it: open, add or change one"), "fish", "stock cycle batch list"),
        ("business:harvest_forecast", N_("When to harvest"), N_("When each pond's fish reach a good size, and what they may fetch"), "chart", "forecast size"),
        ("business:fish_health", N_("Fish health"), N_("Sickness, treatment and deaths"), "heart", "disease medicine mortality"),
        ("business:supplies", N_("Pond supplies"), N_("Lime, salt and medicine: what's left and what to buy"), "beaker", "lime medicine stock"),
        ("business:equipment", N_("Equipment"), N_("Aerators, pumps and nets, and when they need service"), "cog", "machine pump service"),
        ("business:pond_weather", N_("Weather"), N_("Rain and heat over your ponds in the coming days"), "sun", "rain temperature"),
        ("business:pond_alerts", N_("Pond warnings"), N_("When the app should warn you about a pond"), "alert", "limit notification", SETTINGS),
    ]),
    (gettext_lazy("Feed"), [
        ("business:feed_stock", N_("Feed"), N_("Feed in the store, and how many days it will last"), "banknotes", "stock store bags"),
        ("business:feed_purchases", N_("Feed bought"), N_("Every purchase of feed, and what it cost"), "truck", "purchase supplier"),
        ("business:feed_plan", N_("Feed plan"), N_("How much each pond should get"), "target", "ration"),
        ("business:feed_usage", N_("Feed used"), N_("Which pond got how much, day by day"), "list", "usage history"),
        ("business:feed_count", N_("Count the store"), N_("Count the bags, and put the stock right"), "scale", "stock correct"),
        ("business:feed_products", N_("Kinds of feed"), N_("The feeds you buy, and their bag sizes"), "tag", "product brand"),
    ]),
    (gettext_lazy("Buy & sell"), [
        ("business:sales", N_("Fish sales"), N_("Every sale: open, change or print one"), "cart", "sell list invoice"),
        ("business:buyers", N_("Buyers"), N_("Who buys your fish, and what they still owe"), "users", "customer paikar"),
        ("business:suppliers", N_("Suppliers"), N_("Who sells you feed, fry and medicine"), "truck", "seller"),
        ("business:prices", N_("Fish prices"), N_("What fish sells for, market by market"), "arrow-up", "rate market"),
        ("business:markets", N_("Markets & aarots"), N_("Where you sell, and what each one takes"), "map", "arot commission"),
    ]),
    (gettext_lazy("Money"), [
        ("business:dues", N_("Baki (dues)"), N_("Who owes the farm, and whom it owes"), "book", "credit due baki", MONEY),
        ("business:payment_add", N_("Baki payment"), N_("Record money paid or received for a baki"), "plus", "pay receive", ENTER),
        ("business:transactions", N_("Money in & out"), N_("Every income and cost of the farm"), "banknotes", "income expense cash", MONEY),
        ("business:transaction_add", N_("Money in or out"), N_("Record a cost, a bill or other income"), "plus", "add expense record", ENTER),
        ("business:upcoming", N_("Upcoming money"), N_("What's coming in and going out, day by day"), "clock", "due date", MONEY),
        ("business:staff", N_("Staff & wages"), N_("Your workers, their pay and what's due to them"), "users", "salary labour", MONEY),
        ("business:partners", N_("Partners"), N_("Who put money in, and their share"), "group", "investor", MONEY),
        ("business:partner_sharing", N_("Profit sharing"), N_("Split the profit between the partners"), "pie", "share", MONEY),
        ("business:loans", N_("Loans"), N_("The farm's loans, their instalments and interest"), "bank", "borrow kisti", MONEY),
        ("business:recurring", N_("Regular bills"), N_("Rent, power and what comes every month"), "repeat", "monthly", MONEY),
        ("business:budget", N_("Budget"), N_("What you planned to spend, against what you spent"), "tag", "plan limit", MONEY),
        ("business:family_income", N_("Family income"), N_("What the family earns outside the farm"), "heart", "household", MONEY),
        ("business:accounts", N_("Accounts"), N_("Cash, bank and mobile accounts of the farm"), "wallet", "bank bkash cash", MONEY),
    ]),
    (gettext_lazy("Reports"), [
        ("business:dashboard", N_("Business dashboard"), N_("Profit, costs and sales in charts"), "chart", "profit graph", REPORTS),
        ("business:statement", N_("Income & expenses"), N_("Profit or loss, month by month"), "scale", "profit loss statement", REPORTS),
        ("business:reports", N_("All reports"), N_("Every report, to read, print or save"), "list", "pdf excel print", REPORTS),
        ("business:worth", N_("What the farm is worth"), N_("What it owns, less what it owes"), "trend", "value asset", MONEY),
    ]),
    (gettext_lazy("Settings"), [
        ("business:setup_hub", N_("Farm setup"), N_("Fish species, categories, units and other lists"), "squares", "settings species units"),
        ("business:papers", N_("Farm papers"), N_("Licences, deeds and agreements, with photos"), "note", "document licence deed", SETTINGS),
        ("business:team", N_("Team & roles"), N_("Who can open the farm, and what they may do"), "shield", "member access permission", TEAM),
        ("business:profile", N_("Business details"), N_("The farm's name, phone and address"), "cog", "name address logo", SETTINGS),
        ("business:activity", N_("Activity log"), N_("Who changed what, and when"), "history", "audit", SETTINGS),
        ("business:deleted", N_("Deleted"), N_("What was deleted, to bring back"), "trash", "restore undo", DELETE),
        ("business:guide", N_("How it works"), N_("The farm part of the app, step by step"), "info", "help guide"),
    ]),
]
SHORT = {
    "business:home": N_("Home"), "business:sales": N_("Sales"), "business:dues": N_("Baki"), "business:transactions": N_("Money"),
    "business:dashboard": N_("Charts"), "business:staff": N_("Staff"), "business:prices": N_("Prices"), "business:markets": N_("Markets"),
    "business:upcoming": N_("Upcoming"), "business:reports": N_("Reports"), "business:setup_hub": N_("Setup"), "business:supplies": N_("Supplies"),
    "business:harvest_forecast": N_("Harvest"), "business:fish_health": N_("Health"), "business:calendar_add": N_("Add a task"),
    "business:partner_sharing": N_("Sharing"), "business:worth": N_("Worth"), "business:feed_count": N_("Count bags"),
}
COVERS = {
    "business:ponds": r"^business:(pond_|cycle_detail|harvest_forecast|fish_health)",
    "business:feed_stock": r"^business:feed_",
    "business:sales": r"^business:sale",
    "business:dues": r"^business:(payments|party_statement)",
    "business:transactions": r"^business:(transactions_|account)",
    "business:staff": r"^business:staff_",
    "business:partners": r"^business:partner_",
    "business:loans": r"^business:(loan_detail|lenders)",
    "business:reports": r"^business:(report$|statement|worth)",
    "business:equipment": r"^business:equipment_detail",
    "business:supplies": r"^business:supply_detail",
    "business:setup_hub": r"^business:(species|categories|units|deduction_types|family_members)$",
}


def ways_in(request):
    """The test for a capability on the farm that's open, or None for somebody with no farm."""
    from .access import BUSINESS, active_membership, can, has_dashboard

    m = getattr(request, "membership", None) or (active_membership(request) if has_dashboard(request.user, BUSINESS) else None)
    return (lambda capability: can(m, capability)) if m else None


AREA = Area(
    key="farm", title=gettext_lazy("Everything on the farm"), label=gettext_lazy("Farm pages"), groups=GROUPS,
    usual=("business:home", "business:ponds", "business:feed_stock", "business:sales", "business:dues", "business:transactions",
           "business:calendar", "business:staff_work", "business:prices", "business:equipment"),
    short=SHORT, covers=COVERS, pages=r"^business:",
    # one job at a time, with their own way back; and pages with no menu of their own to be in
    forms=r"(_add|_edit|_bulk|_start|_finish|_targets|_quick_add|_pay|_past|_rate|_topup|_close|_service|_password|_entry|_earn|_buy|_sold|_count"
          r"|_remind|_preview|:water_check|:staff_work|:staff_attendance|:setup|:page_bar|:access_\w+|:switch_\w+|:default_\w+|:quick_add|:export)$",
    hint=gettext_lazy("Nothing by that name. Try another word, like “feed” or “baki”."), home="business:home",
    choose="business:page_bar", ways_in=ways_in)


def search_pages():
    """(name, url name, area, capability, other words) for the app's search (core/search.py)."""
    return [(name, key, "business", needs[0] if needs else "", words) for _title, rows in GROUPS for key, name, _text, _icon, words, *needs in rows]
