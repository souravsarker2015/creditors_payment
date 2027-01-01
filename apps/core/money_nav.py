"""Finding your way in the everyday money: Household (bazar), Expense, Income, Wallets, Budgets & savings, Contributors — the pages for
their bars and "All" boxes (core/page_bar.py). Like the three ledgers (ledger_nav.py) they share one box, their own pages first.
"""
from django.utils.translation import gettext_lazy, gettext_noop as N_

from .page_bar import Area

HOUSEHOLD = (gettext_lazy("Household (bazar)"), [
    ("household_dashboard", N_("Household overview"), N_("What the bazar cost this month, and who you owe for it"), "grid", "bazar family total"),
    ("household_now", N_("Add bazar"), N_("Write down today's shopping"), "plus", "new purchase buy record this month"),
    ("household_purchase_all", N_("Every purchase"), N_("Find, change or delete one; by day, person or category"), "cart", "list search excel"),
    ("household_list", N_("Bazar by month"), N_("Each month's total, open one to see its days"), "calendar", "log history"),
    ("household_member_list", N_("Family members"), N_("Who paid for bazar from their own money, and what you owe them"), "users", "person edit delete"),
    ("household_member_list?show=owe", N_("Members to pay back"), N_("Only those you owe now"), "arrow-up", "give back settle due"),
    ("household_messages", N_("Month's accounts"), N_("A message for each member: what they bought, what you gave back, what's left"), "chat", "send whatsapp sms summary month end statement"),
    ("household_member_create", N_("Add a member"), N_("Someone who sometimes pays for the bazar"), "plus", "new person family"),
    ("household_category_list", N_("Bazar categories"), N_("Fish, vegetables, rice… the names you pick from"), "tag", "group type"),
    ("people_order:member", N_("Order of the family members"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
])
EXPENSE = (gettext_lazy("Spending"), [
    ("expense_dashboard", N_("Spending overview"), N_("Where your money went this month"), "grid", "expense total chart"),
    ("expense_create", N_("Write down a spend"), N_("Something you paid for"), "plus", "new expense add record"),
    ("expense_list", N_("All expenses"), N_("Find, change or delete one"), "list", "ledger search excel edit delete"),
    ("recurring_expense_list", N_("Repeating expenses"), N_("Rent, bills, school fees: written down by themselves"), "repeat", "recurring monthly automatic"),
    ("warranty_list", N_("Receipts and warranties"), N_("What you bought with a warranty: the receipt, the last day, whom to call"), "shield", "guarantee repair fridge phone tv bill memo photo service"),
    ("category_list", N_("Expense categories"), N_("Food, travel, bills… the names you pick from"), "tag", "group type merge"),
])
INCOME = (gettext_lazy("Income"), [
    ("income_dashboard", N_("Income overview"), N_("What came in, and from where"), "grid", "earning total chart"),
    ("pick:income", N_("I got money"), N_("Write down money that came in"), "plus", "new salary add record"),
    ("income_source_list", N_("Income sources"), N_("Salary, business, rent…: open, change or delete one"), "list", "edit delete statement"),
    ("recurring_income_list", N_("Repeating income"), N_("Salary or rent that comes every month"), "repeat", "recurring monthly automatic"),
    ("income_source_create", N_("Add an income source"), N_("A new place money comes from"), "plus", "new job business"),
])
WALLETS = (gettext_lazy("Wallets"), [
    ("wallet_list", N_("All wallets"), N_("Cash, bank, bKash: how much is in each"), "wallet", "balance money have edit delete"),
    ("wallet_check", N_("Check your balances"), N_("Every wallet and card on one page: type what each really shows"), "check", "match reconcile count cash correct wrong balance bank app"),
    ("wallet_match_start", N_("Match the records"), N_("Tick each record its app or statement shows too, until the difference is found"), "target", "reconcile statement difference wrong balance tick bkash bank list"),
    ("wallet_transfer", N_("Move money"), N_("From one wallet to another"), "swap", "transfer send"),
    ("wallet_create", N_("Add a wallet"), N_("A bank account, a mobile wallet, a money box"), "plus", "new account bkash nagad"),
    ("people_order:wallet", N_("Order of your wallets"), N_("Give them serial numbers: every list you pick a wallet from follows your order"), "list", "serial number sort arrange position"),
])
SAVING = (gettext_lazy("Budgets & savings"), [
    ("budget_list", N_("Budgets"), N_("How much of each month's limit is left"), "pie", "limit cap month"),
    ("budget_create", N_("Set a budget"), N_("A limit for a category, or for the bazar"), "plus", "new limit cap"),
    ("goal_list", N_("Savings goals"), N_("What you're saving for, and how far you are"), "trophy", "target dps save"),
    ("goal_create", N_("Start a goal"), N_("Something to save for, bit by bit"), "plus", "new target"),
    ("samity_list", N_("Samity"), N_("What you pay in each time, whose turn it is, and when yours comes"), "users", "collect members who paid committee somiti lottery turn savings group rosca chit pot"),
    ("samity_create", N_("Add a samity"), N_("A savings group you've joined"), "plus", "new committee somiti lottery"),
    ("big_costs", N_("Big costs of the year"), N_("Eid, school fees, insurance: what to put aside each month"), "calendar", "yearly annual qurbani eid school admission insurance premium tax wedding trip sinking fund jar"),
    ("zakat", N_("Zakat helper"), N_("Whether zakat is due, and how much"), "scale", "nisab charity"),
])
CONTRIBUTORS = (gettext_lazy("Contributors"), [
    ("contributor_dashboard", N_("Contributors overview"), N_("Who gave you money that isn't a loan, and how much"), "grid", "gift help total"),
    ("contributor_list", N_("All contributors"), N_("Open, change or delete one"), "users", "list person edit delete"),
    ("gift_book", N_("Gift book"), N_("What you gave and got at weddings, birthdays and Eid"), "gift", "present wedding envelope birthday akika holud occasion give back upohar"),
    ("gift_new", N_("Write a gift down"), N_("What you give, or what came to your own occasion"), "plus", "new present wedding envelope"),
    ("contributor_create", N_("Add a contributor"), N_("Someone new who gives you money"), "plus", "new person"),
    ("contributor_categories", N_("Contributor categories"), N_("Family, friends… the names you pick from"), "tag", "group type"),
    ("people_order:contributor", N_("Order of your contributors"), N_("Give them serial numbers: the list, Excel and PDF follow your order"), "list", "serial number sort arrange position"),
])
TOGETHER = (gettext_lazy("All of them together"), [
    ("upcoming", N_("Upcoming money"), N_("What's coming in and going out, day by day"), "calendar", "due date reminder forecast"),
    ("no_income", N_("A month without income"), N_("How long your money lasts, what can't wait, and whom to ask for more time"), "shield", "job loss lost unemployed salary late emergency runway bad day survive"),
    ("extra_money", N_("Extra money came"), N_("Split a bonus or a gift between your bills, who you owe and your savings"), "gift", "bonus gift eid windfall sold split share sooner clear"),
    ("money_report", N_("Money report"), N_("Every part of your money on one page"), "note", "pdf print summary"),
    ("year", N_("Your year"), N_("The whole year on one page, and budgets for the next one"), "sparkles", "end january best month budget last"),
])
GROUPS = (HOUSEHOLD, EXPENSE, INCOME, WALLETS, SAVING, CONTRIBUTORS)

SHORT = {
    "household_dashboard": N_("Overview"), "household_now": N_("Add bazar"), "household_purchase_all": N_("Purchases"), "household_list": N_("By month"),
    "household_member_list": N_("Members"), "household_member_list?show=owe": N_("To pay back"), "household_member_create": N_("Add member"), "household_messages": N_("Accounts"),
    "household_category_list": N_("Categories"),
    "expense_dashboard": N_("Overview"), "expense_create": N_("Add"), "expense_list": N_("Expenses"), "recurring_expense_list": N_("Repeating"),
    "category_list": N_("Categories"), "warranty_list": N_("Warranties"),
    "income_dashboard": N_("Overview"), "income_source_list": N_("Sources"), "recurring_income_list": N_("Repeating"), "income_source_create": N_("Add source"),
    "wallet_list": N_("Wallets"), "wallet_check": N_("Check"), "wallet_match_start": N_("Match"), "wallet_create": N_("Add wallet"),
    "goal_list": N_("Goals"), "budget_create": N_("New budget"), "goal_create": N_("New goal"), "zakat": N_("Zakat"), "samity_list": N_("Samity"), "samity_create": N_("Add samity"), "big_costs": N_("Big costs"),
    "contributor_dashboard": N_("Overview"), "contributor_list": N_("Contributors"), "contributor_create": N_("Add"), "gift_book": N_("Gift book"), "gift_new": N_("Add a gift"), "contributor_categories": N_("Categories"),
    "people_order:wallet": N_("Order"), "people_order:member": N_("Order"), "people_order:contributor": N_("Order"),
    "upcoming": N_("Upcoming"), "no_income": N_("No income"), "extra_money": N_("Extra money"), "money_report": N_("Report"), "year": N_("Your year"),
}
HINT = gettext_lazy("Nothing by that name. Try another word, like “bazar” or “add”.")


def _area(key, first, usual, covers, pages, label):
    return Area(key=key, title=gettext_lazy("Everyday money"), label=label, groups=[first, *(g for g in GROUPS if g is not first), TOGETHER], usual=usual,
                short=SHORT, covers=covers, pages=rf"^({pages})$", forms=r"^$", hint=HINT, home=usual[0])


AREAS = (
    _area("household", HOUSEHOLD, ("household_dashboard", "household_now", "household_purchase_all", "household_member_list", "household_list", "household_category_list"),
          {"household_list": r"^household_month_detail$", "household_member_list": r"^household_member_detail$"},
          "household_(dashboard|list|purchase_all|month_detail|member_list|member_detail|category_list|messages)|people_order:member", gettext_lazy("Household pages")),
    _area("expense", EXPENSE, ("expense_dashboard", "expense_create", "expense_list", "recurring_expense_list", "warranty_list", "category_list", "budget_list"),
          {}, "expense_dashboard|expense_list|recurring_expense_list|warranty_list|category_list", gettext_lazy("Expense pages")),
    _area("income", INCOME, ("income_dashboard", "pick:income", "income_source_list", "recurring_income_list"),
          {"income_source_list": r"^income_source_detail$"}, "income_dashboard|income_source_(list|detail)|recurring_income_list|pick:income", gettext_lazy("Income pages")),
    _area("wallets", WALLETS, ("wallet_list", "wallet_transfer", "wallet_check", "wallet_create", "upcoming", "money_report"),
          {"wallet_list": r"^wallet_detail$", "wallet_match_start": r"^wallet_match$"}, "wallet_(list|detail|check|match|match_start)|people_order:wallet", gettext_lazy("Wallet pages")),
    _area("saving", SAVING, ("budget_list", "goal_list", "samity_list", "big_costs", "budget_create", "goal_create", "zakat"),
          {"goal_list": r"^goal_detail$", "samity_list": r"^samity_(detail|members)$"}, "budget_list|goal_(list|detail)|samity_(list|detail|members)|big_costs|zakat", gettext_lazy("Budget and savings pages")),
    _area("contributors", CONTRIBUTORS, ("contributor_dashboard", "contributor_list", "gift_book", "contributor_create", "contributor_categories"),
          {"contributor_list": r"^contributor_detail$", "gift_book": r"^gift_(person|event)$"}, "contributor_(dashboard|list|detail|categories)|gift_(book|person|event)|people_order:contributor", gettext_lazy("Contributor pages")),
)


def search_pages(named=()):
    """For the app's search (core/search.PAGES): (title, page, area, other words), without the ones it names itself (`named`)."""
    return [(name, key, "personal", words) for _title, rows in GROUPS for key, name, _text, _icon, words in rows if key not in named]
