import copy
import json
from datetime import date
from decimal import Decimal

from django import forms
from django.core.validators import MaxLengthValidator
from django.db.models import Q as models_q
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext_lazy as _

from apps.core import serials, theirs
from apps.core.receipts import ReceiptInput, attach_viewer
from apps.core.templatetags.ui import money

from .models import (AddonCap, AddonCard, AddonSettle, BillCheck, BillCovers, Card, CardCap, CardBank, CardColor, CardEntry, CardNetwork, CardOffer, CardPaper, CardRepeat, CardSplit, ChargeType, EmiPlan, EntryKind, LoungeVisit, Merchant, MerchantReturn, MfsFees, MoveFee, OfferKind, PaperKind, RefundWait,
                     PayRoute, PointsMove, TextVia, UsdMove, UsdQuota, WaiveWindow)
from . import services as sv
from .services import convert_error, free_limit, q, usd_room

MONEY = {"inputmode": "decimal", "step": "0.01", "placeholder": "0.00"}
RATE = {"inputmode": "decimal", "step": "0.01", "placeholder": "0"}
DATE = {"class": "form-input datepicker", "autocomplete": "off"}


def _input(**attrs):
    return forms.TextInput(attrs={"class": "form-input", **attrs})


def _num(**attrs):
    return forms.NumberInput(attrs={"class": "form-input", **attrs})


class CardForm(forms.ModelForm):
    GROUPS = (       # (title, fields, help, folded): the first is all a new card needs, the rest wait under "More"
        (_("The card"), ("name", "limit", "statement_day", "due_day"),
         _("The two days are printed on your card bill. Never type the full card number, the CVV or the PIN: the app doesn't need them."), False),
        (_("What you owe today"), ("opening_balance", "opening_date"),
         _("What you already owe on the card today (0 for a new card). Everything you record from then on adds to it or takes it down."), True),
        (_("Bank, look and number"), ("bank", "network", "color", "last4", "expiry"),
         _("To tell your cards apart, call the bank with one tap, and get a reminder before the card runs out."), True),
        (_("Which days a bill counts"), ("bill_covers",), "", True),
        (_("Fees and interest"), ("transfer_fee_rate", "interest_rate", "min_due_rate", "min_due_floor", "late_fee", "cash_limit"),
         _("For the cheapest way to move money, the minimum payment and the interest warning. Left empty, the usual values are used."), True),
        (_("Healthy use"), ("use_target", "use_alerts"),
         _("Banks report what you owe on the bill day. Owing under about 30% of the limit then is good for your credit score; "
           "more can make a loan harder to get. Each bank's card can have its own level."), True),
        (_("Dollar part (dual-currency card)"), ("usd_limit", "usd_rate", "usd_convert", "usd_fee_rate", "usd_opening"),
         _("For buying online or abroad in dollars. It's part of the same limit: $30 at ৳120 takes ৳3,600 off what's free on the card. Left empty, the card is taka only."), True),
        (_("Reward points"), ("points_per", "points_value", "points_opening", "points_expire_months", "points_on_qr"),
         _("If the card gives points on purchases: the app counts them for you, and what they're worth."), True),
        (_("Annual fee"), ("annual_fee", "fee_vat", "annual_fee_month", "opened_on", "first_year_free", "waive_count", "waive_spend", "waive_rule",
                             "waive_window", "waive_min"),
         _("Many banks skip the annual fee if you use the card enough in the year before it — e.g. 18 purchases a year. Put in the bank's "
           "target and the app counts it for you, and reminds you by email before the fee bill."), True),
        (_("Airport lounge"), ("lounge_free",), _("If the card lets you into airport lounges free: note each visit on the card's page and the app says how many are left."), True),
        (_("Auto-debit"), ("auto_pay", "auto_pay_wallet", "auto_pay_write"),
         _("If you asked the bank to take the bill from your account on the pay-by day. The reminders then tell you how much to keep there."), True),
        (_("Note"), ("note",), "", True),
    )

    class Meta:
        model = Card
        fields = ["name", "bank", "network", "color", "last4", "expiry", "limit", "cash_limit", "statement_day", "due_day",
                  "bill_covers", "transfer_fee_rate", "interest_rate", "min_due_rate", "min_due_floor", "late_fee", "annual_fee", "fee_vat", "annual_fee_month", "opened_on", "first_year_free",
                  "waive_count", "waive_spend", "waive_rule", "waive_window", "waive_min", "usd_limit", "usd_rate", "usd_convert", "usd_fee_rate", "usd_opening", "points_per", "points_value", "points_opening", "points_expire_months", "points_on_qr",
                  "opening_balance", "opening_date", "use_target", "use_alerts", "lounge_free", "auto_pay", "auto_pay_wallet", "auto_pay_write", "note"]
        widgets = {
            "name": _input(placeholder=_("e.g. UCB Visa Platinum"), autofocus=True),
            "bank": forms.Select(attrs={"class": "form-input"}),
            "network": forms.Select(attrs={"class": "form-input"}),
            "color": forms.RadioSelect,          # drawn as small cards in each colour (partials/field.html: `card_colours`)
            "last4": _input(inputmode="numeric", maxlength=4, placeholder="1234", autocomplete="off"),
            "expiry": _input(inputmode="numeric", maxlength=5, placeholder="08/28", autocomplete="off"),
            "limit": _num(**MONEY),
            "cash_limit": _num(**MONEY),
            "use_target": _num(min=1, max=100, step=1, inputmode="numeric"),
            "statement_day": _num(min=1, max=31, inputmode="numeric", placeholder=_("e.g. 5")),   # "5" alone looked already filled in
            "due_day": _num(min=1, max=31, inputmode="numeric", placeholder=_("e.g. 25")),
            "bill_covers": forms.RadioSelect,
            "waive_rule": forms.RadioSelect,
            "waive_window": forms.RadioSelect,
            "fee_vat": _num(**{**RATE, "placeholder": _("e.g. 15")}),
            "opened_on": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "auto_pay": forms.RadioSelect,
            "auto_pay_wallet": forms.Select(attrs={"class": "form-input"}),
            "transfer_fee_rate": _num(**RATE),
            "interest_rate": _num(**{**RATE, "placeholder": _("e.g. 25")}),
            "min_due_rate": _num(**RATE),
            "min_due_floor": _num(**MONEY),
            "late_fee": _num(**MONEY),
            "annual_fee": _num(**MONEY),
            "annual_fee_month": forms.Select(attrs={"class": "form-input"}),
            "waive_count": _num(min=1, max=1000, inputmode="numeric", placeholder=_("e.g. 12")),
            "waive_spend": _num(**MONEY),
            "waive_min": _num(**{**MONEY, "placeholder": _("e.g. 500")}),
            "opening_balance": _num(**MONEY),
            "opening_date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": forms.Textarea(attrs={"class": "form-input", "rows": 2}),
            "usd_limit": _num(**{**MONEY, "placeholder": _("e.g. 500")}),
            "usd_rate": _num(**{**MONEY, "placeholder": _("e.g. 122")}),
            "usd_opening": _num(**MONEY),
            "usd_fee_rate": _num(**{**RATE, "placeholder": _("e.g. 2")}),
            "lounge_free": _num(min=1, max=99, step=1, inputmode="numeric", placeholder=_("e.g. 4")),
            "points_per": _num(step="0.01", min="0", inputmode="decimal", placeholder=_("e.g. 1")),
            "points_value": _num(step="0.0001", min="0", inputmode="decimal", placeholder=_("e.g. 0.25")),
            "points_opening": _num(min="0", step="1", inputmode="numeric", placeholder="0"),
            "points_expire_months": _num(min="1", max="120", step="1", inputmode="numeric", placeholder=_("e.g. 36")),
        }
        help_texts = {
            "last4": _("Optional. Only the last 4. The app then knows which card a bank SMS is about."),
            "use_alerts": _("By email and in the bell, a few days before the bill day — with how much to pay to get back under."),
            "expiry": _("Optional. For a reminder before it runs out."),
            "lounge_free": _("Counted from January to December, guests included. Put 99 if there's no limit."),
            "cash_limit": _("Optional. How much of the limit can go to bKash / Nagad or cash. Up to half of it, by Bangladesh Bank's rules."),
            "statement_day": _("The day of the month the bill is made, 1–31."),
            "due_day": _("The last day to pay it, 1–31. If it comes before the bill day, it's in the next month."),
            "transfer_fee_rate": _("% the bank takes when you send money from this card to bKash, Nagad or Rocket. 0 if free. You can change it on each entry."),
            "interest_rate": _("% a year, charged when a bill isn't paid in full. The most a bank may take is 25% (Bangladesh Bank, March 2026)."),
            "min_due_rate": _("% of the bill, usually 5%."),
            "min_due_floor": _("The smallest minimum payment, e.g. ৳500."),
            "late_fee": _("Charged if not even the minimum is paid in time."),
            "annual_fee_month": _("The month it comes on the bill."),
            "fee_vat": _("Banks add 15% VAT to the annual fee on the bill. Empty if the fee above already has it."),
            "opened_on": _("For the first year's fee, and so the app knows how old the card is."),
            "first_year_free": _("Many banks charge nothing for the first 12 months. No fee is expected until then."),
            "waive_window": _("Ask your bank which it is: the wrong one can leave you a purchase short."),
            "auto_pay_write": _("When the account has enough, the payment is entered on the pay-by day by itself, and you get a word to check it "
                                "against the bank's SMS. Untick to write it down yourself."),
            "waive_count": _("Purchases and merchant (QR / POS) payments count — not cash, bKash / Nagad, fees or EMI."),
            "waive_spend": _("Fill in one or both, as the bank says."),
            "waive_rule": _("Only matters when both are filled in. Most banks say “18 purchases or ৳3 lakh” — either one is enough."),
            "waive_min": _("Optional. Some banks count only purchases of at least this much (e.g. ৳500). Empty: every purchase counts."),
            "usd_limit": _("The most you can spend in dollars, as the bank set it (e.g. $500). If you convert yourself: the most the bank lets you convert — empty if there's no cap."),
            "usd_rate": _("What the bank counts for $1 on this card. Change it when the bank's rate changes — what you already recorded keeps its own rate."),
            "usd_opening": _("Dollars owed on it today, shown apart in the bank app. 0 if none."),
            "usd_fee_rate": _("% the bank adds to each purchase in dollars (foreign / cross-border fee — with its VAT, if the bank adds VAT). "
                              "It's added with the purchase as its own bank charge, in dollars. Empty if there's none."),
            "points_per": _("From the bank's reward rules — e.g. 1 point for each ৳100. Empty if the card gives no points."),
            "points_value": _("What one point gets you when you use it — e.g. 1,000 points = ৳250 means 0.25. Optional."),
            "points_opening": _("The points the bank app shows today. Purchases you record from now on add to it."),
            "points_expire_months": _("Many banks take points back 3 years (36 months) after the month they're earned. The app uses "
                                      "the oldest first and warns you before any go. Empty if they never expire."),
            "points_on_qr": _("Most banks count QR / POS payments as purchases. Untick if yours doesn't."),
            "auto_pay_wallet": _("The bank account it comes out of. Keep enough there before the pay-by day — a failed auto-debit can bring a late fee."),
            "usd_convert": _("No fixed dollar limit: you move part of the limit to dollars in the bank app (and back). Then the dollar part "
                             "has only what you converted — $50 at ৳120 takes ৳6,000 off the taka part — and with no dollars there, "
                             "nothing can be bought in dollars."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        last4 = self.fields["last4"]                 # a whole number typed by mistake gets a plain message, not "at most 4 characters"
        last4.max_length = None
        last4.validators = [v for v in last4.validators if not isinstance(v, MaxLengthValidator)]
        from apps.wallets.models import Wallet

        wf = self.fields["auto_pay_wallet"]
        keep_wallet = self.instance.auto_pay_wallet_id
        wallets = Wallet.objects.filter(user=user, is_active=True)
        wf.queryset = (wallets | Wallet.objects.filter(pk=keep_wallet)).distinct().order_by(*serials.first("name")) if keep_wallet else wallets.order_by(*serials.first("name"))
        wf.empty_label = _("Choose the account")
        self.fields["auto_pay"].seg_plain = True
        self.fields["auto_pay"].hide_optional = wf.hide_optional = True
        for name, model, kind, empty in (("bank", CardBank, "card_bank", _("Choose the bank")), ("network", CardNetwork, "card_network", _("Don't say"))):
            f = self.fields[name]
            keep = getattr(self.instance, f"{name}_id", None)
            qs = model.objects.filter(user=user, is_active=True)
            f.queryset = (qs | model.objects.filter(pk=keep)).distinct() if keep else qs
            f.empty_label = empty
            f.quick_add = kind            # the + beside it (apps/core/quick_create.py)
        self.fields["bank"].help_text = _("Not in the list? Tap + to add it.")
        self.fields["annual_fee_month"].choices = [("", "—")] + list(self.fields["annual_fee_month"].choices)[1:]
        for name in ("transfer_fee_rate", "min_due_rate", "min_due_floor", "opening_balance", "bill_covers", "usd_opening", "points_opening"):
            self.fields[name].required = False
        self.fields["color"].card_colours = True
        if not self.instance.pk:                   # a colour none of your other cards has, so it's easy to tell apart
            used = set(Card.objects.filter(user=user, is_active=True).values_list("color", flat=True))
            self.initial["color"] = next((c for c in CardColor.values if c not in used), CardColor.BLUE)
        for name in ("usd_limit", "usd_opening"):
            self.fields[name].dollar = True
        self.fields["usd_rate"].taka = True
        for name in ("transfer_fee_rate", "interest_rate", "min_due_rate", "usd_fee_rate", "use_target", "fee_vat"):
            self.fields[name].percent = True
        usual = sv.use_default()                   # the site's level (the admin's): what an empty box means
        self.use_usual = usual
        self.fields["use_target"].widget.attrs["placeholder"] = str(usual)
        self.fields["use_target"].help_text = _("Empty: the usual %(t)s%%. Lower is better for your score — 10%% is excellent.") % {"t": usual}
        if not self.instance.pk:                   # a new card: most banks need only one of the two
            self.fields["waive_rule"].initial = "any"
        self.fields["waive_rule"].required = False
        self.fields["waive_rule"].hide_optional = True
        self.fields["waive_window"].required = False
        self.fields["waive_window"].hide_optional = True
        for name in ("limit", "cash_limit", "min_due_floor", "late_fee", "annual_fee", "waive_spend", "waive_min", "opening_balance"):
            self.fields[name].taka = True

    def groups(self):
        """[{title, id, fields, help, folded, open, filled}]: a folded part opens by itself when one of its fields has an error, and
        says so when something is in it already (on an old card, so what's set is found without opening them all)."""
        out = []
        for title, names, help, folded in self.GROUPS:
            fields = [self[f] for f in names]
            out.append({"title": title, "id": f"{names[0]}-group", "fields": fields, "help": help, "folded": folded, "wrong": any(f.errors for f in fields),
                        "open": not folded or any(f.errors for f in fields), "filled": bool(self.instance.pk) and self._filled(names)})
        return out

    @property
    def rest_wrong(self):
        """Something under "More" needs correcting: it opens, so the message is seen."""
        return any(g["folded"] and g["wrong"] for g in self.groups())

    def _filled(self, names):
        """Something of the person's own is in one of these (not just what every card starts with)."""
        for n in names:
            value, usual = getattr(self.instance, n), Card._meta.get_field(n).get_default()
            if n not in ("opening_date", "color", "auto_pay_write") and value not in (None, "", 0, usual):
                return True
        return False

    def clean_last4(self):
        digits = "".join(ch for ch in self.cleaned_data.get("last4", "") if ch.isdigit())
        if digits and len(digits) != 4:
            raise forms.ValidationError(_("Enter the last 4 digits only — the full number isn't needed."))
        return digits

    def clean_bill_covers(self):
        """Not sent (an old page, a form saved while offline): keep what the card has, or the usual way for a new card."""
        return self.cleaned_data.get("bill_covers") or self.instance.bill_covers or BillCovers.DAY_BEFORE

    def clean_waive_rule(self):
        """Not sent (an old page): keep what the card has."""
        return self.cleaned_data.get("waive_rule") or self.instance.waive_rule or "all"

    def clean_waive_window(self):
        """Not sent (an old page): keep what the card has."""
        return self.cleaned_data.get("waive_window") or self.instance.waive_window or WaiveWindow.FEE_YEAR

    def clean_opened_on(self):
        day = self.cleaned_data.get("opened_on")
        if day and day > timezone.localdate():
            raise forms.ValidationError(_("This day hasn't come yet."))
        return day

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if Card.objects.filter(user=self.user, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("You already have a card called “%(name)s”.") % {"name": name})
        return name

    def clean(self):
        data = super().clean()
        defaults = {"transfer_fee_rate": Decimal(0), "min_due_rate": Decimal(5), "min_due_floor": Decimal(500), "opening_balance": Decimal(0),
                    "usd_opening": Decimal(0), "points_opening": 0}
        for k, v in defaults.items():
            if data.get(k) is None:
                data[k] = v
        if not data.get("usd_rate") and (data.get("usd_limit") or data.get("usd_opening") or data.get("usd_convert")):
            self.add_error("usd_rate", _("Put in the bank's rate for $1 too (e.g. 122) — the app needs it to take dollars off the card's limit."))
        if data.get("cash_limit") and data.get("limit") and data["cash_limit"] > data["limit"]:
            self.add_error("cash_limit", _("This can't be more than the credit limit."))
        already = (data.get("opening_balance") or 0) + (data.get("usd_opening") or 0) * (data.get("usd_rate") or 0)
        if data.get("limit") and already > data["limit"] and {"opening_balance", "usd_opening"} & set(self.changed_data):
            self.add_error("opening_balance", _("That's more than the card's limit. Check both numbers."))
        if (data.get("waive_count") or data.get("waive_spend")) and not (data.get("annual_fee") and data.get("annual_fee_month")):
            self.add_error("annual_fee" if not data.get("annual_fee") else "annual_fee_month",
                           _("Put in the fee and its month too, so the app knows which year to count."))
        if data.get("first_year_free") and not data.get("opened_on") and "opened_on" not in self.errors:
            self.add_error("opened_on", _("Put in the day you got the card, so the app knows when the first year ends."))
        if data.get("auto_pay") and not data.get("auto_pay_wallet"):
            self.add_error("auto_pay_wallet", _("Pick the account the bank takes it from."))
        if not data.get("auto_pay"):
            data["auto_pay_wallet"] = None
        return data


MOST_AT_ONCE = 20          # payments to a merchant saved together
KIND_FIELDS = {
    EntryKind.CASH: ["card", "wallet", "amount", "fee_rate", "fee", "keep", "date", "note"],
    EntryKind.MERCHANT: ["card", "holder", "merchant", "amount", "more", "fee_rate", "fee", "then", "then_card", "then_wallet", "then_keep", "then_amount", "then_date", "back_day", "back_time", "date", "taken_at", "note"],
    EntryKind.SPEND: ["card", "holder", "currency", "amount", "usd", "usd_rate", "add_fee", "category", "splits", "date", "note"],
    EntryKind.CHARGE: ["card", "charge_type", "holder", "currency", "amount", "usd", "usd_rate", "date", "note"],
    EntryKind.PAY: ["card", "currency", "amount", "usd", "usd_rate", "source", "wallet", "route", "from_card", "merchant", "fee_rate", "fee", "date", "note"],
    EntryKind.REFUND: ["card", "holder", "currency", "amount", "usd", "usd_rate", "category", "splits", "date", "note"],
}
USD_FIELDS = ("currency", "usd", "usd_rate")      # in dollars, on a dual-currency card: the amount is usd × usd_rate

# What goes onto a card (and so has to fit under its limit): the entry's kind → how much it adds.
ADDS_TO_CARD = {
    EntryKind.CASH: lambda d: d["amount"] + d.get("fee", 0),
    EntryKind.MERCHANT: lambda d: d["amount"],
    EntryKind.SPEND: lambda d: d["amount"],
}

# Through a merchant: what they did with the money — recorded with it in one go (a new record only).
USED = "used"                        # money back that isn't in any wallet: given at home, or used already
USED_NAME = _("Given at home, or used already")
WHERE_HELP = _("Cash in hand, your bank / debit card, or bKash: its balance goes up. Given at home or used already: no wallet changes.")


class WhereField(forms.ModelChoiceField):
    """Where a merchant's money went: one of your wallets, or USED (no wallet; cleans to None)."""

    def __init__(self, **kwargs):
        from apps.wallets.models import Wallet
        super().__init__(queryset=Wallet.objects.none(), **kwargs)

    def clean(self, value):
        return None if value == USED else super().clean(value)


THEN = (("later", _("Later")), ("bill", _("Paid a card bill")), ("back", _("Gave it to me")))

SOURCES = (("wallet", _("Wallet, bank or debit card")), ("card", _("Another credit card")), ("merchant", _("A merchant paid it")))


def over_limit(card, add, on, exclude=None, extra=None):
    """The error to show when `add` more on `card` from day `on` would take it over its limit; None if it fits.
    `extra`: the record itself (not saved), when what it takes isn't simply `add` — dollars on a card you convert
    on come out of the taka already set aside for them."""
    free = free_limit(card, on, exclude)
    if free is None:
        return None
    if extra is not None:
        after = free_limit(card, on, exclude, extra=extra)
        if after >= 0:
            return None
        add = free - after
    elif add <= free:
        return None
    if free <= 0:
        return _("%(card)s is already at its limit (%(limit)s) — nothing more fits on it. Pay it down first, or use another card.") % {
            "card": card, "limit": money(card.limit)}
    return _("Only %(free)s is free on %(card)s (limit %(limit)s), and this needs %(need)s. Use less, or another card.") % {
        "free": money(free), "card": card, "limit": money(card.limit), "need": money(add)}


def _dollars(v):
    from apps.core.templatetags.ui import dollars

    return dollars(v)


def over_usd(card, add, on, exclude=None):
    """The error to show when `add` more dollars from day `on` would take the card's dollar part over its dollar limit."""
    from apps.core.templatetags.ui import usd

    room = usd_room(card, on, exclude)
    if room is None or add <= room:
        return None
    if card.usd_convert:
        if room <= 0:
            return _("No dollars are on the dollar part of %(card)s. Convert taka to dollars first — or record it in taka.") % {"card": card}
        return _("Only %(free)s is on the dollar part of %(card)s, and this is %(need)s. Convert %(more)s more to dollars first.") % {
            "free": usd(room), "card": card, "need": usd(add), "more": usd(add - room)}
    if room <= 0:
        return _("The dollar part of %(card)s is full (%(limit)s) — pay some of it first, or record it on another card.") % {
            "card": card, "limit": usd(card.usd_limit)}
    return _("Only %(free)s is free on the dollar part of %(card)s (limit %(limit)s), and this is %(need)s.") % {
        "free": usd(room), "card": card, "limit": usd(card.usd_limit), "need": usd(add)}


def card_choices(cards, free):
    """Each card with what's free on it, so the one with room is easy to pick: “UCB Visa · ৳52,000 free”."""
    out = []
    for c in cards:
        f = free.get(c.pk)
        out.append((c.pk, c.name if f is None else _("%(card)s · %(free)s free") % {"card": c.name, "free": money(max(f, Decimal(0)))}))
    return out


def other_parts(entry):
    """A split purchase's parts but the one for its "What for?" (that one is what's left): for the form."""
    rows, main = [], entry.category_id
    for s in entry.splits.all():
        if s.category_id == main and main is not None:
            main = None                       # the main part: once
            continue
        rows.append({"category": s.category_id or "", "amount": f"{s.amount.normalize():f}"})
    return rows


class EntryForm(forms.ModelForm):
    source = forms.ChoiceField(label=_("Paid from"), choices=SOURCES, required=False, initial="wallet")
    then = forms.ChoiceField(label=_("What did the merchant do with it?"), choices=THEN, required=False, initial="later")
    then_card = forms.ModelChoiceField(label=_("Whose bill?"), queryset=Card.objects.none(), required=False,
                                       widget=forms.Select(attrs={"class": "form-input", "x-model": "thenCard"}))
    then_wallet = WhereField(label=_("Where is it now?"), required=False,
                             widget=forms.Select(attrs={"class": "form-input", "x-model": "thenWallet"}))
    then_keep = forms.CharField(label=_("Is it for a card bill?"), required=False)       # "" · "any" · a card's pk (KeepMixin)
    # money out of a card: "no" (yours) · "any" · a card's pk; not sent at all (no bills, an old page): as it was (_keep_clean)
    keep = forms.CharField(label=_("Is it for a card bill?"), required=False)
    then_amount = forms.DecimalField(label=_("How much"), max_digits=12, decimal_places=2, required=False,
                                     widget=_num(**MONEY, **{"x-model": "thenAmount", "@input": "thenTyped = true"}))
    then_date = forms.DateField(label=_("When did they do it?"), required=False,
                                widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))
    # When they said they'd give it back (CardEntry.back_at, promise.py)
    back_day = forms.DateField(label=_("Day"), required=False, widget=forms.DateInput(attrs={"type": "date", "class": "form-input", "x-model": "backDay"}, format="%Y-%m-%d"))
    back_time = forms.TimeField(label=_("Time"), required=False, widget=forms.TimeInput(attrs={"type": "time", "class": "form-input", "x-model": "backTime"}, format="%H:%M"))
    currency = forms.ChoiceField(label=_("In taka or dollars?"), choices=(("bdt", _("Taka")), ("usd", _("Dollars"))), required=False,
                                 initial="bdt", widget=forms.HiddenInput(attrs={"x-model": "cur"}))
    # Bought in dollars on a card with a fee on dollar purchases (Card.usd_fee_rate): add it, as its own bank charge
    add_fee = forms.BooleanField(label=_("Add the bank's fee"), required=False, initial=True,
                                 widget=forms.CheckboxInput(attrs={"x-model": "addFee"}))
    # A purchase split across categories: [{"category": id, "amount": "2000"}, …] — the other parts; the rest is "What for?"
    splits = forms.CharField(required=False, widget=forms.HiddenInput(attrs={":value": "splitsJson()"}))
    # Paid the same merchant more than once that day (a QR takes only so much at a time): the other amounts, "5000,7000"
    more = forms.CharField(required=False, widget=forms.HiddenInput(attrs={":value": "moreText()"}))

    class Meta:
        model = CardEntry
        fields = ["card", "holder", "wallet", "charge_type", "route", "from_card", "merchant", "amount", "usd", "usd_rate", "fee_rate", "fee", "category", "date", "taken_at", "note"]
        widgets = {
            "card": forms.Select(attrs={"class": "form-input"}),
            "wallet": forms.Select(attrs={"class": "form-input"}),
            "charge_type": forms.Select(attrs={"class": "form-input"}),
            "route": forms.Select(attrs={"class": "form-input"}),
            "from_card": forms.Select(attrs={"class": "form-input"}),
            "merchant": forms.Select(attrs={"class": "form-input"}),
            "amount": _num(**MONEY),
            "usd": _num(**{**MONEY, "x-model": "usd"}),
            "usd_rate": _num(**{**MONEY, "x-model": "usdRate", "@input": "rateTyped = true"}),
            "fee_rate": _num(**RATE),
            "fee": _num(**MONEY),
            "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "taken_at": forms.TimeInput(attrs={"type": "time", "class": "form-input", "x-model": "takenAt"}, format="%H:%M"),
            "note": _input(),
        }

    def __init__(self, *args, user, kind, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.wallets.models import Wallet, WalletKind
        from apps.wallets.services import balances

        self.user, self.kind = user, kind
        keep = set(KIND_FIELDS[kind])
        for name in list(self.fields):
            if name not in keep:
                del self.fields[name]
        cards = Card.objects.filter(user=user, is_active=True)
        if self.instance.pk:
            cards = (cards | Card.objects.filter(pk=self.instance.card_id)).distinct()
        self.fields["card"].queryset = cards
        self.fields["card"].empty_label = None
        self.fields["card"].label = _("Card")
        self.money_field = "amount"                 # where an error about the amount goes: "usd" when it's in dollars
        # the page follows what's typed on every kind (fees, "earns about N points", what's free after it)
        self.fields["amount"].widget.attrs["x-model"] = "amount"
        if "currency" in self.fields:
            if not self.instance.in_usd and not any(c.has_usd for c in cards):
                for name in USD_FIELDS:              # no dual-currency card: the form stays taka only
                    del self.fields[name]
            else:
                self.fields["amount"].required = False          # in dollars it's worked out (checked in clean)
                self.fields["amount"].hide_optional = True      # …in taka it's needed: never "(optional)"
                f = self.fields["usd"]
                f.label, f.dollar, f.hide_optional = _("Dollars"), True, True
                f = self.fields["usd_rate"]
                f.label, f.taka, f.hide_optional = _("Taka for $1"), True, True
                f.help_text = _("The card's rate is filled in. Change it if the bank counted another.")
                if self.instance.in_usd:
                    self.initial["currency"] = "usd"
        if "add_fee" in self.fields and (self.instance.pk or "usd" not in self.fields or not any(c.usd_fee_rate for c in cards)):
            del self.fields["add_fee"]                 # only a new purchase, on a card with such a fee (an edit: the fee is its own record)
        self.fee_usd, self.fee_entry = Decimal(0), None
        self.split_rows = []
        if kind not in (EntryKind.SPEND, EntryKind.REFUND) or "category" not in self.fields:     # money back splits like its purchase
            self.fields.pop("splits", None)
        elif self.instance.pk and not self.is_bound:
            self.initial["splits"] = json.dumps(self.initial_splits())
        today = timezone.localdate()
        self.free = {c.pk: free_limit(c, today, self.instance.pk) for c in cards}
        if kind in ADDS_TO_CARD:                   # what's free on each, so the card with room is easy to pick
            self.fields["card"].choices = card_choices(cards, self.free)
        if "from_card" in self.fields:
            others = Card.objects.filter(user=user, is_active=True)
            if self.instance.from_card_id:
                others = (others | Card.objects.filter(pk=self.instance.from_card_id)).distinct()
            self.free.update({c.pk: free_limit(c, today, self.instance.pk) for c in others if c.pk not in self.free})
            self.fields["from_card"].queryset = others
            self.fields["from_card"].choices = [("", "—")] + card_choices(others, self.free)
            self.fields["from_card"].label = _("Paid with card")
            self.fields["from_card"].help_text = _("The payment and its fee go on this card instead — it has to have the room.")
            self.fields["from_card"].widget.attrs.update({"x-model": "fromCard"})
            self.fields["from_card"].hide_optional = True          # needed once "Another credit card" is picked (checked in clean)
            self.fields["source"].widget = forms.HiddenInput(attrs={"x-model": "src"})
            if self.instance.pk:
                self.initial["source"] = {PayRoute.CARD: "card", PayRoute.MERCHANT: "merchant"}.get(self.instance.route, "wallet")
        if "merchant" in self.fields:
            merchants = Merchant.objects.filter(user=user, is_active=True)
            if self.instance.merchant_id:
                merchants = (merchants | Merchant.objects.filter(pk=self.instance.merchant_id)).distinct()
            f = self.fields["merchant"]
            f.queryset = merchants
            f.empty_label = _("Choose the merchant")
            f.quick_add = "card_merchant"
            f.widget.attrs.update({"x-model": "merchant"})
            if kind == EntryKind.MERCHANT:
                f.required = True
                f.label = _("Paid to")
                f.help_text = _("The shop or agent whose QR you paid. They give the money back — in cash, to bKash or your bank, or by paying a card bill. Not in the list? Tap +.")
            else:
                f.label = _("Merchant")
                f.help_text = _("It comes off what they owe you.")
                f.hide_optional = True
        if "holder" in self.fields:                # a family member's add-on card: who used it (picked on the page, per card)
            addons = AddonCard.objects.filter(card__user=user, is_active=True, card__is_active=True)
            if self.instance.holder_id:
                addons = (addons | AddonCard.objects.filter(pk=self.instance.holder_id)).distinct()
            if addons.exists():
                f = self.fields["holder"]
                f.queryset = addons
                f.required = False
                f.label = _("Whose card is it for?") if kind == EntryKind.CHARGE else _("Who used it?")
                f.widget = forms.HiddenInput(attrs={"x-model": "holder"})
            else:
                del self.fields["holder"]
        if "category" in self.fields:              # what it was for: your own expense categories (family caps use it)
            from apps.expense.models import ExpenseCategory

            cats = ExpenseCategory.objects.filter(user=user, is_active=True)
            if self.instance.category_id:
                cats = (cats | ExpenseCategory.objects.filter(pk=self.instance.category_id)).distinct()
            f = self.fields["category"]
            f.queryset = cats
            f.required = False
            f.empty_label = "—"
            f.label_from_instance = lambda c: c.label
            f.label = _("What for?")
            f.help_text = _("Groceries, medicine, school… Your own expense categories — tap + for a new one.")
            f.quick_add = "expense_category"
            f.hide_optional = True
            f.widget.attrs.update({"class": "form-input", "x-model": "category"})
        if "wallet" in self.fields:
            wallets = Wallet.objects.filter(user=user, is_active=True)
            if self.instance.wallet_id:
                wallets = (wallets | Wallet.objects.filter(pk=self.instance.wallet_id)).distinct()
            held = balances(user)
            mobile_first = sorted(wallets, key=lambda w: (*serials.order_key(w), w.kind != WalletKind.MOBILE, w.name.lower()))
            self.fields["wallet"].queryset = wallets
            self.fields["wallet"].quick_add = "card_wallet"
            self.fields["wallet"].choices = ([("", _("Not from a wallet"))] if kind == EntryKind.PAY else [("", "—")]) + [
                (w.pk, f"{w.name} · {money(held.get(w.pk, w.opening_balance))}") for w in mobile_first]
            if kind == EntryKind.CASH:
                self.fields["wallet"].required = True
                self.fields["wallet"].label = _("Sent to")
                self.fields["wallet"].help_text = _("The bKash, Nagad or Rocket wallet (or bank) the money went to. Its balance goes up.")
                self.fields["amount"].label = _("Amount received")
                self.fields["fee"].help_text = _("Added to what you owe on the card.")
                if self.instance.pk:
                    x = self.instance
                    self.initial["keep"] = str(x.for_card_id or "any") if x.for_bills else "no" if x.for_bills is False else usual_keep(x.wallet)
            else:
                self.fields["wallet"].required = False
                self.fields["wallet"].label = _("Paid from")
                self.fields["wallet"].help_text = _("The payment and its fee come out of this wallet.")
                self.fields["fee"].help_text = _("The mobile banking (or bank) charge. It comes out of the wallet, not off the card.")
        if "route" in self.fields:
            self.fields["route"].widget = forms.HiddenInput()
            self.fields["route"].required = False
            self.fields["route"].choices = [c for c in PayRoute.choices if c[0] not in (PayRoute.CARD, PayRoute.MERCHANT)]
        if "charge_type" in self.fields:
            self.fields["charge_type"].required = True
            self.fields["charge_type"].choices = [c for c in self.fields["charge_type"].choices if c[0]]
        if "fee_rate" in self.fields:
            self.fields["fee_rate"].label = _("Fee %")
            self.fields["fee_rate"].percent = True
            self.fields["fee"].required = False
            self.fields["fee"].taka = True
            # live fee: amount × rate, until the fee is typed by hand (cards/entry_form.html)
            self.fields["fee_rate"].widget.attrs.update({"x-model": "rate", "@input": "typed = false; calc()"})
            self.fields["fee"].widget.attrs.update({"x-model": "fee", "@input": "typed = true"})
            self.fields["amount"].widget.attrs.update({"x-model": "amount"})
        if "wallet" in self.fields:
            self.fields["wallet"].widget.attrs.update({"x-model": "wallet"})
        if "route" in self.fields:
            self.fields["route"].widget.attrs.update({"x-model": "route"})
        self.fields["card"].widget.attrs.update({"x-model": "card"})
        self.fields["note"].required = False
        if kind == EntryKind.SPEND:
            self.fields["note"].widget.attrs["placeholder"] = _("What did you buy? e.g. Laptop, Daraz order")
        elif kind == EntryKind.PAY:
            self.fields["amount"].label = _("Amount paid to the card")
        elif kind == EntryKind.MERCHANT:
            self.fields["amount"].label = _("Amount paid by card")
            self.fields["fee_rate"].label = _("Their cut %")
            self.fields["fee_rate"].hide_optional = True             # said once, on the box beside it: both labels stay on one line
            self.fields["fee"].label = _("Their cut")
            self.fields["fee"].help_text = _("What the merchant keeps. They owe you the rest; it isn't added to the card.")
            self.fields["note"].widget.attrs["placeholder"] = _("e.g. for the house rent")
        self.others = []                             # [(amount, cut)] of the other payments (save_others)
        if "more" in self.fields:
            if self.instance.pk:
                del self.fields["more"]              # saved already: each is its own record
            else:
                self.fields["amount"].widget.attrs["x-model"] = "first"          # the page adds them up into `amount`
        if "then" in self.fields:
            self._then_setup(user)
        if "back_day" in self.fields:
            self._back_setup()
        self.order_fields(KIND_FIELDS[kind])

    def _back_setup(self):
        """The time the merchant took it, and when they'll give the money back."""
        self.fields["date"].label = _("Day they took it")
        f = self.fields["taken_at"]
        f.hide_optional, f.help_text = True, _("When you paid with the card there.")
        f = self.fields["back_day"]
        f.hide_optional = True
        f = self.fields["back_time"]
        f.hide_optional = True
        x = self.instance
        if x.pk and x.back_at:
            at = timezone.localtime(x.back_at)
            self.initial.update(back_day=at.date(), back_time=at.time().replace(second=0, microsecond=0))

    def _back_clean(self, data):
        """The day and time together. Only while they still have it (a new record: "Later")."""
        from . import promise as pr

        x, day, at = self.instance, data.get("back_day"), data.get("back_time")
        if self.errors.get("back_day") or self.errors.get("back_time"):
            return
        if data.get("then", "later") != "later" or (day is None and at is None):
            pr.stamp(x, None)
            return
        if day is None:
            self.add_error("back_day", _("Pick the day too."))
            return
        when = pr.moment(day, at)
        if x.back_at and timezone.localtime(x.back_at).replace(second=0, microsecond=0) == when:
            return                                       # as it was
        if data.get("date") and (why := pr.problem(when, data["date"], data.get("taken_at"))):
            self.add_error("back_day", why)
            return
        pr.stamp(x, when)

    def _then_setup(self, user):
        """Through a merchant, a new record: what they did with the money, saved with it (editing: each is its own record)."""
        from apps.wallets.models import Wallet, WalletKind
        from apps.wallets.services import balances

        if self.instance.pk:
            for name in ("then", "then_card", "then_wallet", "then_keep", "then_amount", "then_date"):
                del self.fields[name]
            return
        self.fields["then"].widget = forms.HiddenInput(attrs={"x-model": "then"})
        f = self.fields["then_card"]
        f.queryset = Card.objects.filter(user=user, is_active=True)
        f.empty_label = _("Choose the card")
        f.hide_optional = True
        f.help_text = _("The card whose bill they paid. It's recorded as paid by them, so it comes off what they owe you.")
        held = balances(user)
        order = {WalletKind.CASH: 0, WalletKind.BANK: 1, WalletKind.MOBILE: 2}
        wallets = Wallet.objects.filter(user=user, is_active=True)
        f = self.fields["then_wallet"]
        f.queryset = wallets
        f.hide_optional = True
        f.quick_add = "card_wallet"
        f.choices = [("", _("Choose where it went"))] + [(w.pk, f"{w.name} · {money(held.get(w.pk, w.opening_balance))}")
                                                         for w in sorted(wallets, key=lambda w: (*serials.order_key(w), order.get(w.kind, 3), w.name.lower()))] + [(USED, USED_NAME)]
        f.help_text = WHERE_HELP
        self.fields["then_amount"].hide_optional = True
        self.fields["then_amount"].taka = True
        self.fields["then_amount"].help_text = _("All of it, unless they kept some for later.")
        f = self.fields["then_date"]
        f.hide_optional = True
        f.help_text = _("Leave it empty if it was the same day. A day or more later? Put that day — if a bill was paid late, "
                        "the pay plan asks them earlier next time.")

    def _usd_clean(self, data):
        """In dollars: the amount in taka is the dollars × the rate. In taka: no dollars saved."""
        card = data.get("card")
        if data.get("currency") != "usd":
            data["currency"], data["usd"], data["usd_rate"] = "bdt", None, None
            if data.get("amount") is None and "amount" not in self.errors:
                self.add_error("amount", self.fields["amount"].error_messages["required"])
            return
        self.money_field = "usd"
        self.errors.pop("amount", None)                 # the hidden taka box isn't what was typed
        usd, rate = data.get("usd"), data.get("usd_rate") or (card.usd_rate if card else None)
        if card is not None and not card.has_usd and not self.instance.in_usd:
            self.add_error("usd", _("%(card)s has no dollar part yet. Add its dollar limit and rate under Edit card — or record this in taka.") % {"card": card})
        elif usd is None:
            if "usd" not in self.errors:
                self.add_error("usd", _("How many dollars?"))
        elif usd <= 0:
            self.add_error("usd", _("Enter an amount above zero."))
        elif not rate:
            self.add_error("usd_rate", _("Put in the taka for $1."))
        else:
            data["usd_rate"], data["amount"] = rate, q(usd * rate)

    def clean(self):
        data = super().clean()
        if "currency" in self.fields:
            self._usd_clean(data)
        amount = data.get("amount")
        if amount is not None and amount <= 0:
            self.add_error("amount", _("Enter an amount above zero."))
        first, amounts = amount, self._more_clean(data) if amount and "more" in self.fields else []
        if amounts:                                  # everything below is about them together: the limit, their cut, what came back
            amount = data["amount"] = first + sum(amounts)
        if data.get("date") and data["date"] > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        fee_blank = "fee" in self.fields and data.get("fee") in (None, "")
        if "fee" in self.fields:
            rate = data.get("fee_rate")
            if fee_blank and rate and amount:
                data["fee"] = q(amount * rate / 100)
            data["fee"] = data.get("fee") or Decimal(0)
            if data["fee"] < 0:
                self.add_error("fee", _("The fee can't be below zero."))
        if self.kind == EntryKind.PAY:
            src = data.get("source") or "wallet"
            if src == "card":
                other = data.get("from_card")
                data["wallet"], data["merchant"], data["route"] = None, None, PayRoute.CARD
                if other is None:
                    self.add_error("from_card", _("Pick the card you paid with."))
                elif other == data.get("card"):
                    self.add_error("from_card", _("A card can't pay its own bill — pick another card."))
                elif amount and amount > 0 and data.get("date"):
                    err = over_limit(other, amount + data.get("fee", 0), data["date"], self.instance.pk)
                    if err:
                        self.add_error("from_card", err)
            elif src == "merchant":
                data["wallet"], data["from_card"], data["route"] = None, None, PayRoute.MERCHANT
                data["fee"], data["fee_rate"] = Decimal(0), None
                if data.get("merchant") is None:
                    self.add_error("merchant", _("Pick the merchant who paid it."))
            else:
                data["from_card"], data["merchant"] = None, None
                w = data.get("wallet")
                route = data.get("route")
                if w is None or w.kind != "mobile":
                    data["route"] = PayRoute.DIRECT
                elif route not in (PayRoute.MFS_BILL, PayRoute.MFS_BANK, PayRoute.MFS_DEBIT):
                    data["route"] = PayRoute.MFS_BILL
        if fee_blank and self.kind in (EntryKind.CASH, EntryKind.PAY):
            self._saved_charge(data)
        if data.get("keep"):
            self._keep_clean(data)
        holder = data.get("holder")
        if holder is not None and data.get("card") is not None and holder.card_id != data["card"].pk:
            data["holder"] = None              # picked for another card, then the card changed: it's yours
        if self.kind == EntryKind.MERCHANT and amount and data.get("fee", 0) > amount:
            self.add_error("fee", _("Their cut can't be more than the amount."))
        in_usd = self.money_field == "usd" and data.get("card") and data.get("usd") and data.get("date")
        self.fee_usd, fee_taka = Decimal(0), Decimal(0)
        if "add_fee" in self.fields and in_usd and data.get("add_fee") and data["card"].usd_fee_rate and data.get("usd_rate"):
            self.fee_usd = q(data["usd"] * data["card"].usd_fee_rate / 100)     # the bank's fee: checked together with the purchase
            fee_taka = q(self.fee_usd * data["usd_rate"])
        if self.kind == EntryKind.SPEND and in_usd and not self.errors.get("usd"):      # the dollar part first: it's what's short
            err = over_usd(data["card"], data["usd"] + self.fee_usd, data["date"], self.instance.pk)
            if err:
                self.add_error("usd", err + ((" " + _("(With the bank's fee of %(fee)s.)") % {"fee": _dollars(self.fee_usd)}) if self.fee_usd else ""))
        if self.kind in ADDS_TO_CARD and data.get("card") and amount and amount > 0 and data.get("date") and not self.errors.get(self.money_field):
            extra = None
            if in_usd and data["card"].usd_convert:      # out of the taka set aside for the dollars: only a rate difference is new
                extra = CardEntry(card=data["card"], kind=self.kind, amount=amount + fee_taka, usd=data["usd"] + self.fee_usd,
                                  usd_rate=data["usd_rate"], date=data["date"])
            err = over_limit(data["card"], ADDS_TO_CARD[self.kind](data) + fee_taka, data["date"], self.instance.pk, extra=extra)
            if err:
                self.add_error(self.money_field, err)
        if "splits" in self.fields:
            self._splits_clean(data)
        if "then" in self.fields:
            self._then_clean(data)
        if "back_day" in self.fields:
            self._back_clean(data)
        if amounts and not self.errors:
            self._share(data, first, amounts)
        return data

    def _more_clean(self, data):
        """The other amounts paid that day, each above zero; empty boxes left out."""
        out = []
        for raw in filter(None, (x.strip() for x in (data.get("more") or "").split(","))):
            try:
                a = q(Decimal(raw))
            except ArithmeticError:
                a = Decimal(0)
            if not a.is_finite() or a <= 0 or a >= Decimal(10) ** 10:
                self.add_error("amount", _("One of the other payments isn't an amount above zero."))
                return []
            out.append(a)
        if len(out) >= MOST_AT_ONCE:
            self.add_error("amount", _("%(n)s payments at once is the most. Save these, then add the rest.") % {"n": MOST_AT_ONCE})
            return []
        return out

    def _share(self, data, first, amounts):
        """The cut, worked out on all of them, shared over the payments by their size to the paisa, none below zero."""
        whole, fee = data["amount"], data.get("fee") or Decimal(0)
        cuts, so_far, given = [], Decimal(0), Decimal(0)
        for a in (first, *amounts):
            so_far += a
            cuts.append(q(fee * so_far / whole) - given)
            given += cuts[-1]
        data["amount"], data["fee"] = first, cuts[0]
        self.others = list(zip(amounts, cuts[1:]))

    def save_others(self, entry):
        """The other payments of that day, each its own record as the bank lists them. Returns them."""
        out = []
        for amount, cut in self.others:
            x = copy.copy(entry)
            x.pk, x.amount, x.fee, x._state = None, amount, cut, type(entry._state)()
            x.save()
            out.append(x)
        return out

    def _keep_clean(self, data):
        """Kept for a bill, or yours to use? Only what differs from usual_keep is a choice worth keeping."""
        x = self.instance
        if data["keep"] == usual_keep(data.get("wallet")):
            x.for_bills = x.for_card = None
        elif data["keep"] == "no":
            x.for_bills, x.for_card = False, None
        else:
            kept, x.for_card = read_keep(self, "keep", self.user)
            x.for_bills = kept or None

    def _saved_charge(self, data):
        """No fee typed, and the % is the saved charge's own: the whole charge counts (its most, its free amount, VAT)."""
        from .charges import WAY_OF, Book

        w, card, rate, amount = data.get("wallet"), data.get("card"), data.get("fee_rate"), data.get("amount")
        way = "in" if self.kind == EntryKind.CASH else WAY_OF.get(data.get("route"))
        if not (w and card and way and rate is not None and amount and data.get("date")) or w.kind != "mobile":
            return
        book = Book(card.user, exclude=self.instance.pk)
        charge = book.charge(w, way, card)
        if charge.source == "rule" and charge.allowed and charge.rate_on(data["date"]) == rate:
            data["fee"] = book.fee(w, way, amount, data["date"], card)

    def initial_splits(self):
        return other_parts(self.instance)

    def _splits_clean(self, data):
        """The other parts of a split purchase: each a category of yours, above zero, together less than the whole."""
        raw = (data.get("splits") or "").strip()
        rows = []
        try:
            given = json.loads(raw) if raw else []
            if not isinstance(given, list):
                raise ValueError
            for r in given:
                cat, amt = r.get("category"), r.get("amount")
                if cat in (None, "") and amt in (None, ""):
                    continue                      # an empty row left on the page
                rows.append((cat, amt))
        except (ValueError, TypeError, AttributeError):
            self.add_error("category", _("The split didn't come through. Try again."))
            return
        if not rows:
            return
        cats = self.fields["category"].queryset
        main = data.get("category")
        if main is None:
            self.add_error("category", _("Pick what the rest is for — the split's first part."))
            return
        seen, parts = {main.pk}, []
        for cat, amt in rows:
            try:
                c = cats.get(pk=int(cat))
            except (ValueError, TypeError, cats.model.DoesNotExist):
                self.add_error("category", _("Pick a category for each part of the split."))
                return
            if c.pk in seen:
                self.add_error("category", _("%(cat)s is in the split twice. Put it in one part.") % {"cat": c.name})
                return
            seen.add(c.pk)
            try:
                a = q(Decimal(str(amt)))
            except (ArithmeticError, ValueError, TypeError):
                a = None
            if a is None or not a.is_finite() or a <= 0:
                self.add_error("category", _("Give each part of the split an amount above zero."))
                return
            parts.append((c, a))
        amount = data.get("amount")
        if amount is None:
            return
        rest = amount - sum(a for _c, a in parts)
        if rest <= 0:
            self.add_error("category", _("The parts come to %(parts)s, and the whole is %(amount)s — leave some for %(cat)s.") % {
                "parts": money(amount - rest), "amount": money(amount), "cat": main.name})
            return
        self.split_rows = [(main, rest)] + parts

    def _then_clean(self, data):
        then = data.get("then") or "later"
        data["then"] = then if then in dict(THEN) else "later"
        if data["then"] == "later":
            return
        amount, fee = data.get("amount"), data.get("fee") or Decimal(0)
        net = (amount - fee) if amount else None
        extra = data.get("then_amount")
        if extra is None and net is not None:
            extra = data["then_amount"] = net
        if extra is not None and extra <= 0:
            self.add_error("then_amount", _("Enter an amount above zero."))
        elif extra is not None and net is not None and data.get("merchant"):
            from .services import merchant_owed
            most = merchant_owed(data["merchant"], timezone.localdate()) + net
            if extra > most:
                self.add_error("then_amount", _("More than they owe you (%(most)s, with this). Record only what they paid.") % {"most": money(most)})
        if extra is not None and net is not None and 0 < net - extra < 1:
            data["fee"] = fee + (net - extra)                # the paisa they don't hand back: part of their cut
        when, paid_on = data.get("then_date"), data.get("date")
        if when and paid_on and when < paid_on:
            self.add_error("then_date", _("That's before you paid them — pick that day or a later one."))
        elif when and when > timezone.localdate():
            self.add_error("then_date", _("This date is in the future."))
        if data["then"] == "bill":
            other = data.get("then_card")
            if other is None:
                self.add_error("then_card", _("Pick the card whose bill they paid."))
            elif other == data.get("card"):
                self.add_error("then_card", _("That's the card you just paid them with — pick the card whose bill they paid."))
        elif data.get("then_wallet") is None and self["then_wallet"].value() != USED:
            self.add_error("then_wallet", _("Pick where the money went."))
        if data["then"] == "back":
            data["then_keep"] = read_keep(self, "then_keep", self.user) if data.get("then_wallet") else (False, None)

    def save_then(self, entry):
        """Through a merchant: the payment or the money back they made with it, as its own record. None if later."""
        data = self.cleaned_data
        then = data.get("then")
        when = max(data.get("then_date") or entry.date, entry.date)      # the day they did it: later if they took their time
        if then == "bill":
            return CardEntry.objects.create(card=data["then_card"], kind=EntryKind.PAY, route=PayRoute.MERCHANT, merchant=entry.merchant,
                                            amount=data["then_amount"], date=when)
        if then == "back":
            for_bills, for_card = data["then_keep"]
            return MerchantReturn.objects.create(merchant=entry.merchant, wallet=data["then_wallet"], amount=data["then_amount"], date=when,
                                                 for_bills=for_bills, for_card=for_card)
        return None

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.kind = self.kind
        if "fee" in self.cleaned_data:
            obj.fee = self.cleaned_data["fee"]
        if "route" in self.cleaned_data:
            obj.route = self.cleaned_data["route"]
        for name in ("wallet", "from_card", "merchant", "fee_rate"):
            if name in self.cleaned_data:
                setattr(obj, name, self.cleaned_data[name])
        if commit:
            obj.save()
            if "splits" in self.fields:
                self.save_splits(obj)
            if self.fee_usd > 0:                 # the bank's fee on a dollar purchase: its own charge, in dollars, the same day
                rate = obj.card.usd_fee_rate.normalize()
                note = _("%(rate)s%% on %(usd)s") % {"rate": f"{rate:f}", "usd": _dollars(obj.usd)} + (f" · {obj.note}" if obj.note else "")
                self.fee_entry = CardEntry.objects.create(card=obj.card, holder=obj.holder, category=obj.category, kind=EntryKind.CHARGE, charge_type=ChargeType.FOREIGN, usd=self.fee_usd,
                                                          usd_rate=obj.usd_rate, amount=q(self.fee_usd * obj.usd_rate), date=obj.date,
                                                          note=note[:200])
        return obj


    def save_splits(self, obj):
        """The purchase's parts, the main one too — or none when it isn't split (any old split goes)."""
        obj.splits.all().delete()
        CardSplit.objects.bulk_create([CardSplit(entry=obj, category=c, amount=a) for c, a in self.split_rows])


class UsdMoveForm(forms.ModelForm):
    """Taka limit to dollars (or back) on a card you convert on yourself."""

    class Meta:
        model = UsdMove
        fields = ["direction", "usd", "rate", "date", "note"]
        widgets = {
            "direction": forms.RadioSelect,
            "usd": _num(**{**MONEY, "placeholder": _("e.g. 50"), "autofocus": True, "x-model": "usd"}),
            "rate": _num(**{**MONEY, "x-model": "rate"}),
            "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(placeholder=_("e.g. for a Netflix bill")),
        }

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        self.card = card
        f = self.fields["usd"]
        f.label, f.dollar, f.hide_optional = _("How many dollars?"), True, True
        f = self.fields["rate"]
        f.label, f.taka, f.hide_optional = _("Taka for $1"), True, True
        if card.usd_rate:
            f.help_text = _("The card's rate is filled in. Change it if the bank used another today.")
        else:
            f.help_text = _("What the bank took for $1 — it shows in the bank app (e.g. 120).")
            f.widget.attrs["placeholder"] = _("e.g. 120")
        if not self.instance.pk and not self.initial.get("rate"):
            self.initial["rate"] = card.usd_rate

    def clean(self):
        data = super().clean()
        d, usd = data.get("date"), data.get("usd")
        if d and d > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        if data.get("direction") == UsdMove.TO_USD:
            data["rate"] = data.get("rate") or self.card.usd_rate
            if not data["rate"]:
                self.add_error("rate", _("Put in the taka for $1."))
        else:
            data["rate"] = None                  # back to taka: at the rate those dollars were converted at
        if d and usd and data.get("direction") and not self.errors:
            if not self.card.usd_rate and data["rate"]:
                self.card.usd_rate = data["rate"]          # a card's first conversion: its rate becomes the card's
            m = UsdMove(card=self.card, direction=data["direction"], usd=usd, rate=data["rate"], date=d, pk=self.instance.pk)
            err = convert_error(self.card, m, skip=self.instance.pk)
            if err:
                self.add_error("usd", err)
        return data


class AddonForm(forms.ModelForm):
    """A family member's add-on (supplementary) card on one of your cards."""

    class Meta:
        model = AddonCard
        fields = ["name", "last4", "month_cap", "phone", "pays_back", "note", "is_active", "annual_fee", "fee_vat", "annual_fee_month",
                  "waive_with_card", "waive_count", "waive_spend", "waive_rule", "opened_on", "first_year_free"]
        widgets = {
            "name": _input(placeholder=_("e.g. Rina (wife), Abba"), autofocus=True),
            "phone": _input(type="tel", inputmode="tel", autocomplete="off", placeholder="01XXXXXXXXX"),
            "last4": _input(inputmode="numeric", maxlength="4", placeholder="1234", autocomplete="off"),
            "month_cap": _num(**MONEY),
            "note": _input(placeholder=_("e.g. for groceries and school fees")),
            "annual_fee": _num(**{**MONEY, "x-model": "fee"}),
            "fee_vat": _num(**{**RATE, "placeholder": _("e.g. 15")}),
            "annual_fee_month": forms.Select(attrs={"class": "form-input"}),
            "waive_with_card": forms.CheckboxInput(attrs={"x-model": "along"}),
            "waive_count": _num(min=1, max=1000, inputmode="numeric", placeholder=_("e.g. 18")),
            "waive_spend": _num(**MONEY),
            "waive_rule": forms.RadioSelect,
            "opened_on": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
        }
        help_texts = {
            "name": _("Whose add-on card it is — shown on their purchases."),
            "last4": _("To tell it apart from your own card on the statement."),
            "month_cap": _("What they may spend in a month. The app warns when it's nearly used. Their spending "
                           "still comes out of this card's limit."),
            "phone": _("Their statement and reminders then open a WhatsApp chat with them, ready to send."),
            "pays_back": _("Off if what they spend is yours to pay: then nothing shows “to settle” and no reminders go."),
            "annual_fee": _("What the bank takes for this add-on card each year. Empty if it's free, as the first one or two often are."),
            "fee_vat": _("Banks add 15% VAT to the annual fee on the bill. Empty if the fee above already has it."),
            "waive_with_card": _("Some banks skip both together. Then only the main card's target is counted."),
            "waive_count": _("Some banks count each card by itself, e.g. 18 purchases. Then what they buy no longer counts for the main card."),
            "waive_spend": _("Fill in one or both, as the bank says."),
            "waive_rule": _("Only matters when both are filled in. Most banks say “18 purchases or ৳3 lakh” — either one is enough."),
            "first_year_free": _("No fee is expected for the first 12 months."),
        }

    FEE_FIELDS = ("annual_fee", "fee_vat", "annual_fee_month", "waive_with_card", "waive_count", "waive_spend", "waive_rule", "opened_on", "first_year_free")

    def __init__(self, *args, card=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.card = card
        for name in ("month_cap", "annual_fee", "waive_spend"):
            self.fields[name].taka = True
        self.fields["fee_vat"].percent = True
        self.fields["waive_rule"].required = False
        self.fields["waive_rule"].hide_optional = True
        own = card.get_annual_fee_month_display() if card is not None and card.annual_fee_month else "—"
        self.fields["annual_fee_month"].choices = [("", _("The same as the main card (%(m)s)") % {"m": own} if own != "—" else "—")] + list(
            self.fields["annual_fee_month"].choices)[1:]
        if not self.instance.pk:
            del self.fields["is_active"]

    def main_fields(self):
        return [f for f in self if f.name not in self.FEE_FIELDS]

    def fee_fields(self):
        return [self[n] for n in self.FEE_FIELDS]

    @property
    def fee_open(self):
        return bool(self.instance.annual_fee or any(self[n].errors for n in self.FEE_FIELDS))

    def clean_waive_rule(self):
        return self.cleaned_data.get("waive_rule") or self.instance.waive_rule

    def clean_opened_on(self):
        day = self.cleaned_data.get("opened_on")
        if day and day > timezone.localdate():
            raise forms.ValidationError(_("This day hasn't come yet."))
        return day

    def clean(self):
        data = super().clean()
        if data.get("annual_fee") and not data.get("annual_fee_month") and not (self.card and self.card.annual_fee_month):
            self.add_error("annual_fee_month", _("Pick the month the fee comes on the bill."))
        if (data.get("waive_count") or data.get("waive_spend")) and not data.get("annual_fee") and "annual_fee" not in self.errors:
            self.add_error("annual_fee", _("Put in the fee too, so the app knows what the target skips."))
        if data.get("first_year_free") and not data.get("opened_on") and "opened_on" not in self.errors:
            self.add_error("opened_on", _("Put in the day they got the card, so the app knows when the first year ends."))
        return data

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if self.card and AddonCard.objects.filter(card=self.card, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("This card already has an add-on card for %(name)s.") % {"name": name})
        return name

    def clean_last4(self):
        v = (self.cleaned_data.get("last4") or "").strip()
        if v and not (len(v) == 4 and v.isdigit()):
            raise forms.ValidationError(_("The last 4 digits, like 1234."))
        return v

    def clean_phone(self):
        v = " ".join((self.cleaned_data.get("phone") or "").split())
        digits = "".join(ch for ch in v if ch.isdigit())
        if v and (not 10 <= len(digits) <= 15 or any(ch not in "0123456789+-() " for ch in v)):
            raise forms.ValidationError(_("A phone number, like 01712345678 or +8801712345678."))
        return v


class LoungeForm(forms.ModelForm):
    """An airport lounge visit on a card."""

    class Meta:
        model = LoungeVisit
        fields = ["date", "people", "place"]
        widgets = {"date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"), "people": _num(min=1, max=20, step=1, inputmode="numeric"),
                   "place": _input(placeholder=_("e.g. Balaka, Dhaka airport"))}
        help_texts = {"people": _("You and your guests: each one usually uses up a visit.")}

    def clean_date(self):
        d = self.cleaned_data["date"]
        if d > timezone.localdate():
            raise forms.ValidationError(_("This day hasn't come yet."))
        return d


class CardCapForm(forms.ModelForm):
    """Your monthly cap on one of your expense categories, over everything bought on your cards."""

    class Meta:
        model = CardCap
        fields = ["category", "month_cap"]
        widgets = {"category": forms.Select(attrs={"class": "form-input"}), "month_cap": _num(**MONEY)}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.expense.models import ExpenseCategory

        self.user = user
        f = self.fields["category"]
        f.queryset = ExpenseCategory.objects.filter(user=user, is_active=True)      # one already capped: its cap changes
        f.label_from_instance = lambda c: c.label
        f.empty_label = _("Pick a category")
        f.quick_add = "expense_category"
        self.fields["month_cap"].taka = True
        self.fields["month_cap"].label = _("Up to, a month")

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.user = self.user
        if commit:
            obj.save()
        return obj


class RepeatForm(forms.ModelForm):
    """A purchase the bank charges to a card every month (Netflix, a mobile package): entered for you on its day."""

    class Meta:
        model = CardRepeat
        fields = ["name", "account", "card", "amount", "usd", "day", "every", "category", "holder", "share_with", "share_me", "start",
                  "trial_until", "until", "yearly_price", "manage_url"]
        widgets = {
            "name": _input(placeholder=_("e.g. Netflix, GP internet pack, gym"), autocomplete="off"),
            "account": _input(placeholder=_("e.g. Office, Personal, rafi@…"), autocomplete="off", list="rp-accounts"),
            "card": forms.Select(attrs={"class": "form-input"}),
            "amount": _num(**MONEY),
            "usd": _num(**MONEY),
            "day": _num(inputmode="numeric", min="1", max="31", step="1", placeholder="5"),
            "category": forms.Select(attrs={"class": "form-input"}),
            "holder": forms.Select(attrs={"class": "form-input"}),
            "start": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "every": forms.Select(attrs={"class": "form-input"}),
            "trial_until": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "until": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "yearly_price": _num(**MONEY),
            "share_with": forms.CheckboxSelectMultiple,
            "manage_url": forms.URLInput(attrs={"class": "form-input", "placeholder": "https://…", "inputmode": "url", "autocomplete": "off"}),
        }

    # a family plan: equal parts, or each one's percentage (pct_<add-on id>; you pay the rest)
    share_how = forms.ChoiceField(choices=[("equal", _("Equal parts")), ("pct", _("By percentage"))], required=False,
                                  widget=forms.RadioSelect)

    MORE = ("trial_until", "until", "yearly_price", "manage_url")    # under "Free trial, yearly price, or going to cancel?"
    FAMILY = ("share_with", "share_me", "share_how")        # "A family plan?" (drawn by the page)

    def main_fields(self):
        return [f for f in self if f.name not in self.MORE + self.FAMILY]

    def family_choices(self):
        """[(add-on card, ticked, their percentage as typed or saved)] for "Shared with"."""
        if "share_with" not in self.fields:
            return []
        picked = {str(v) for v in (self["share_with"].value() or [])}
        if self.is_bound:
            pct = {a.pk: self.data.get(f"pct_{a.pk}", "") for a in self.fields["share_with"].queryset}
        else:
            pct = {p.addon_id: f"{p.percent.normalize():f}" for p in self.instance.parts.all()} if self.instance.pk else {}
        return [(a, str(a.pk) in picked, pct.get(a.pk, "")) for a in self.fields["share_with"].queryset]

    def share_mode(self):
        """"pct" — split by percentage — or "equal"."""
        if self.is_bound:
            return "pct" if self.data.get("share_how") == "pct" else "equal"
        return "pct" if self.instance.pk and self.instance.parts.exists() else "equal"

    def more_fields(self):
        return [f for f in self if f.name in self.MORE]

    def more_open(self):
        return any(self[n].value() for n in self.MORE) or any(n in self.errors for n in self.MORE)

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.expense.models import ExpenseCategory

        self.user = user
        cards = Card.objects.filter(user=user, is_active=True)
        if self.instance.pk:
            cards = (cards | Card.objects.filter(pk=self.instance.card_id)).distinct()
        f = self.fields["card"]
        f.queryset, f.empty_label, f.label = cards, None, _("Charged to")
        self.fields["name"].label = _("What is it?")
        f = self.fields["account"]
        f.label, f.hide_optional = _("Which account?"), True
        f.help_text = _("Paying for more than one — like Claude for work and for home? Say which one this is: a name or an email.")
        self.fields["amount"].taka = True
        self.fields["amount"].label = _("Amount each month")
        if any(c.has_usd for c in cards) or self.instance.usd:
            f = self.fields["usd"]
            f.dollar, f.hide_optional = True, True
            f.label = _("Or, in dollars")
            f.help_text = _("Charged in dollars, like Netflix on a dual-currency card: leave the taka empty. The taka is worked out at the card's rate.")
        else:
            del self.fields["usd"]
        self.fields["amount"].required = False
        self.fields["amount"].hide_optional = True
        self.fields["day"].label = _("Day of the month")
        self.fields["day"].help_text = _("The day the bank charges it. 31 means the last day of a shorter month.")
        self.fields["day"].required = False                   # a free trial gives it
        f = self.fields["every"]
        f.required = False                                    # empty: every month
        f.label = _("How often")
        f.help_text = _("Paid every few months or yearly? It's charged in the month of “From”, then every 3, 6 or 12 months.")
        f = self.fields["trial_until"]
        f.label, f.hide_optional = _("Free trial until"), True
        f.help_text = _("Nothing is entered before this day. You're reminded a few days before, so you can cancel in time.")
        f = self.fields["until"]
        f.label, f.hide_optional = _("Stop after"), True
        f.help_text = _("Going to cancel it? The last day you'll pay. You're reminded to cancel with the provider before the next one, and it stops here by itself.")
        cats = ExpenseCategory.objects.filter(user=user, is_active=True)
        if self.instance.category_id:
            cats = (cats | ExpenseCategory.objects.filter(pk=self.instance.category_id)).distinct()
        f = self.fields["category"]
        f.queryset, f.empty_label, f.label = cats, "—", _("What for?")
        f.label_from_instance = lambda c: c.label
        f.quick_add = "expense_category"
        f.hide_optional = True
        f.help_text = _("Your caps count it before it comes.")
        addons = AddonCard.objects.filter(card__user=user, is_active=True)
        if self.instance.holder_id:
            addons = (addons | AddonCard.objects.filter(pk=self.instance.holder_id)).distinct()
        if addons.exists():
            f = self.fields["holder"]
            f.queryset, f.empty_label, f.label = addons.select_related("card"), _("Me"), _("Who uses it?")
            f.label_from_instance = lambda a: f"{a.name} · {a.card.name}"
            f.hide_optional = True
            f.help_text = _("A family member's add-on card — it goes on their statement.")
            shared = AddonCard.objects.filter(card__user=user, is_active=True)
            if self.instance.pk:
                shared = (shared | self.instance.share_with.all()).distinct()
            f = self.fields["share_with"]
            f.queryset, f.label, f.required = shared.select_related("card").order_by("name"), _("Shared with"), False
            f = self.fields["share_me"]
            f.label = _("I pay a part too")
        else:
            del self.fields["holder"]
            del self.fields["share_with"]
            del self.fields["share_me"]
            del self.fields["share_how"]
        f = self.fields["manage_url"]
        f.label, f.hide_optional = _("Where to cancel it"), True
        f.help_text = _("A link to the provider's page for it — opened when you stop it. Netflix, ChatGPT, Claude and other known ones have theirs already.")
        f = self.fields["yearly_price"]
        f.label, f.hide_optional = _("Yearly price, if they sell one"), True
        f.help_text = _("What a whole year costs — in dollars if it's charged in dollars. You're told what paying yearly would save.")
        self.fields["start"].label = _("From")
        self.fields["start"].help_text = _("The first month it's charged. An earlier day enters the months gone by too.")
        if not self.instance.pk:
            self.initial.setdefault("start", timezone.localdate())

    def clean_name(self):
        return (self.cleaned_data.get("name") or "").strip()

    def clean_account(self):
        return " ".join((self.cleaned_data.get("account") or "").split())

    def clean(self):
        data = super().clean()
        amount, usd, card = data.get("amount"), data.get("usd"), data.get("card")
        if amount and usd:
            self.add_error("usd", _("Put it in taka or in dollars — not both."))
        elif not amount and not usd and "amount" not in self.errors and "usd" not in self.errors:
            self.add_error("amount", _("How much is it each month?"))
        elif usd and card and not card.has_usd:
            self.add_error("usd", _("%(card)s has no dollar part. Put the amount in taka, or pick a dual-currency card.") % {"card": card})
        name, account = data.get("name"), data.get("account") or ""
        if name and card is not None:              # the same thing twice: another account needs its own name
            from .repeats import key_of

            same = [r for r in CardRepeat.objects.filter(card=card).exclude(pk=self.instance.pk)
                    if key_of(r.name) == key_of(name) and r.account.lower() == account.lower()]
            if same:
                r = same[0]
                if account:
                    msg = _("%(name)s for %(acct)s is already on %(card)s.") % {"name": r.name, "acct": r.account, "card": card}
                else:
                    msg = _("%(name)s is already on %(card)s. If this is another account, say which one under “Which account?”.") % {
                        "name": r.name, "card": card}
                if not r.is_active:
                    msg += " " + _("That one is paused — you can resume it instead.")
                self.add_error("account" if not account else "name", msg)
        holder = data.get("holder")
        if holder is not None and card is not None and holder.card_id != card.pk:
            self.add_error("holder", _("%(name)s's add-on card is on %(card)s — pick that card, or “Me”.") % {"name": holder.name, "card": holder.card})
        if amount is not None and amount <= 0:
            self.add_error("amount", _("Enter an amount above zero."))
        today = timezone.localdate()
        data["every"] = data.get("every") or 1
        start, trial, until = data.get("start"), data.get("trial_until"), data.get("until")
        old = self.instance if self.instance.pk else None        # (compared with what's saved: "changed_data" needs the hidden initial)
        if trial and trial < today and (old is None or trial != old.trial_until):
            self.add_error("trial_until", _("That day has passed. Put the day the free trial ends — or leave it empty."))
            trial = None
        if trial and trial > today.replace(day=1).replace(year=today.year + 1):
            self.add_error("trial_until", _("That's more than a year away."))
            trial = None
        if trial and start and start < trial:            # free till then: the first one is charged on the day it ends
            data["start"] = start = trial
        if not data.get("day") and "day" not in self.errors:
            if trial:
                data["day"] = trial.day
            else:
                self.add_error("day", _("Which day of the month does the bank charge it?"))
        new_start = old is None or start != old.start
        if start and new_start and start > today.replace(day=1).replace(year=today.year + 1):
            self.add_error("start", _("That's more than a year away."))
        if start and new_start and start < today.replace(day=1).replace(year=today.year - 1):
            self.add_error("start", _("Go back a year at most."))
        self._clean_share(data)
        if until and start and until < start:
            self.add_error("until", _("That's before it starts (%(d)s).") % {"d": date_format(start, "j M Y")})
        return data

    def _clean_share(self, data):
        """A family plan: not for one a family member uses (it's all on their statement); by percentage, each one's part
        (1–100) — together at most all of it. You pay what's left."""
        self.parts = {}
        if "share_with" not in self.fields:
            return
        holder, shared = data.get("holder"), [a for a in (data.get("share_with") or [])]
        if holder is not None:
            shared = [a for a in shared if a.pk != holder.pk]
            if shared:
                self.add_error("share_with", _("%(name)s pays all of it — it's on their statement. To share it, set “Who uses it?” to “Me”.") % {
                    "name": holder.name})
        data["share_with"] = shared
        if not shared or self.data.get("share_how") != "pct":
            return
        for a in shared:
            try:
                v = Decimal((self.data.get(f"pct_{a.pk}") or "").strip().rstrip("%").strip())
            except ArithmeticError:
                v = None
            if v is None or not v.is_finite() or v <= 0 or v > 100:
                self.add_error("share_with", _("Put %(name)s's part, from 1 to 100%%.") % {"name": a.name})
                return
            self.parts[a] = v.quantize(Decimal("0.01"))
        total = sum(self.parts.values(), Decimal(0))
        if total > 100:
            self.add_error("share_with", _("Their parts come to %(t)s%% — more than all of it.") % {"t": f"{total.normalize():f}"})
            self.parts = {}
            return
        data["share_me"] = total < 100                    # what's left is yours

    def _save_parts(self, obj):
        from .models import RepeatPart

        if "share_with" not in self.fields:
            return
        obj.parts.all().delete()
        RepeatPart.objects.bulk_create([RepeatPart(repeat=obj, addon=a, percent=v) for a, v in getattr(self, "parts", {}).items()])

    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.pk:                                # changed: a missed day stays to be dealt with; a new start goes on from there
            old = CardRepeat.objects.get(pk=obj.pk)
            if old.start != obj.start and (obj.last_made is None or obj.last_made < obj.start):
                obj.last_made = None
        if commit:
            obj.save()
            self._save_m2m()                      # who shares it
            self._save_parts(obj)
        return obj


class AddonCapForm(forms.ModelForm):
    """A family member's monthly cap on one of your expense categories."""

    class Meta:
        model = AddonCap
        fields = ["category", "month_cap"]
        widgets = {"category": forms.Select(attrs={"class": "form-input"}), "month_cap": _num(**MONEY)}

    def __init__(self, *args, addon, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.expense.models import ExpenseCategory

        self.addon = addon
        f = self.fields["category"]
        f.queryset = ExpenseCategory.objects.filter(user=addon.card.user, is_active=True).exclude(
            pk__in=addon.caps.exclude(pk=self.instance.pk).values("category"))
        f.label_from_instance = lambda c: c.label
        f.empty_label = _("Pick a category")
        f.quick_add = "expense_category"
        self.fields["month_cap"].taka = True
        self.fields["month_cap"].label = _("Up to, a month")

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.addon = self.addon
        if commit:
            obj.save()
        return obj


class AddonSettleForm(forms.ModelForm):
    """A family member paid you back for a month's spending on their add-on card."""

    class Meta:
        model = AddonSettle
        fields = ["amount", "wallet", "date", "note"]
        widgets = {"amount": _num(**MONEY), "wallet": forms.Select(attrs={"class": "form-input"}),
                   "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"), "note": _input(placeholder=_("e.g. cash, bKash"))}

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.wallets.models import Wallet
        from apps.wallets.services import balances

        wallets = Wallet.objects.filter(user=user, is_active=True)
        held = balances(user)
        f = self.fields["wallet"]
        f.queryset = wallets
        f.choices = [("", _("Not into a wallet"))] + [(w.pk, f"{w.name} · {money(held.get(w.pk, w.opening_balance))}") for w in wallets]
        f.label = _("Into")
        f.help_text = _("The wallet the money went into — its balance goes up. Leave it empty to only mark it as paid.")
        f.quick_add = "card_wallet"
        self.fields["amount"].taka = True

    def clean(self):
        data = super().clean()
        if data.get("date") and data["date"] > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        return data


class MerchantForm(forms.ModelForm):
    allow_same_name = True                     # from the + popup: an existing name is picked instead of refused

    class Meta:
        model = Merchant
        fields = ["name", "fee_rate", "hold_most", "phone", "email", "mail_on", "statement_day", "text_via", "language", "note"]
        widgets = {
            "email": _input(type="email", inputmode="email", placeholder="name@example.com", autocomplete="off"),
            "name": _input(placeholder=_("e.g. Rahim Store, Bismillah Telecom"), autofocus=True),
            "fee_rate": _num(**RATE),
            "hold_most": _num(min="0", step="1"),
            "phone": _input(inputmode="tel", placeholder="01XXXXXXXXX", autocomplete="off"),
            "note": _input(placeholder=_("e.g. weekdays only, bKash only, gives cash the same day")),
        }
        help_texts = {
            "fee_rate": _("% they keep when they give you the money back (e.g. 1.5). 0 if they don't take any. You can change it each time."),
            "hold_most": _("Optional, in taka. Paying them more than this at one time gets a warning, so not all your money is with one person. 0: no limit."),
            "phone": _("Optional — to call when the money is due, or to send a WhatsApp reminder."),
            "email": _("Optional — they get a polite reminder (Bangla and English) a couple of days before your money is needed back, "
                       "and you get a copy."),
            "mail_on": _("The days are set by the admin (usually 2 days and 1 day before, on the day, and again if it's late)."),
            "statement_day": _("A PDF of every payment, what came back and what they still hold — only in a month they hold money "
                               "or something moved. No email? On that day you get a WhatsApp message to send, ready written. “Same as all merchants” goes while the reminders are on; a day of their own goes either way."),
            "language": _("Your WhatsApp messages, their statement and their page are in it. “As usual”: messages as the app is, the statement and the page in Bangla."),
            "note": _("Shown whenever you're about to use them: on the check page, the pay plan and its questions."),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["fee_rate"].required = False
        self.fields["fee_rate"].percent = True
        if self.instance.pk:
            self.initial["fee_rate"] = self.instance.cut_now         # (a cut they promised, once its day has come)
        from apps.accounts.models import ServerSettings
        from apps.core import texting

        site = ServerSettings.current()
        ways = texting.ways(site)                # only what the admin has turned on, and what's picked already
        keep = [c for c in TextVia.choices if c[0] in ways or c[0] == self.instance.text_via]
        if keep:
            self.fields["text_via"].choices = [("", _("No")), *keep]
            self.fields["text_via"].help_text = _("The same days as the email. A short message in Bangla or English; the site pays for each one.")
            if self.instance.text_via and self.instance.text_via not in ways:
                self.fields["text_via"].help_text = _("The admin has this turned off just now, so nothing goes to their phone.")
        else:
            del self.fields["text_via"]
        day = site.merchant_statement_day or 0
        self.fields["statement_day"].choices = [("", _("Same as all merchants (off)") if not day else
                                                 _("Same as all merchants (the last day of the month)") if day == 31 else
                                                 _("Same as all merchants (day %(d)s)") % {"d": day}),
                                                *[c for c in self.fields["statement_day"].choices if c[0] != ""]]

    def clean_name(self):
        name = self.cleaned_data["name"].strip()
        if self.user and Merchant.objects.filter(user=self.user, name__iexact=name).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError(_("You already have a merchant called “%(name)s”.") % {"name": name})
        return name

    def clean_fee_rate(self):
        return self.cleaned_data.get("fee_rate") or Decimal(0)

    def clean(self):
        from apps.core import texting

        data = super().clean()
        if data.get("text_via") and "phone" not in self.errors and not texting.number(data.get("phone")):
            self.add_error("phone", _("A mobile number is needed for the messages, like 01712345678."))
        return data


def usual_keep(wallet):
    """What card money is for when you don't say: sent to bKash, Nagad… it waits for the next bill; cash or in the bank, it's yours."""
    return "any" if wallet is not None and wallet.kind == "mobile" else "no"


def read_keep(form, name, user):
    """(kept for a card bill?, whose — None: whichever comes first) from "" · "any" · a card's pk."""
    value = form.cleaned_data.get(name) or ""
    if value in ("", "any"):
        return value == "any", None
    card = Card.objects.filter(user=user, pk=value).first() if value.isdecimal() else None
    if card is None:
        form.add_error(name, _("Pick the bill from the list."))
    return card is not None, card


class MerchantReturnForm(forms.ModelForm):
    wallet = WhereField(label=_("Into"), widget=forms.Select(attrs={"class": "form-input", "x-model": "wallet"}))
    keep = forms.CharField(label=_("Is it for a card bill?"), required=False)            # "" · "any" · a card's pk (read_keep)

    class Meta:
        model = MerchantReturn
        fields = ["merchant", "wallet", "amount", "date", "note"]
        widgets = {
            "merchant": forms.Select(attrs={"class": "form-input", "x-model": "merchant"}),
            "amount": _num(**MONEY, **{"x-model": "amount"}),
            "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(placeholder=_("e.g. gave it in cash")),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.wallets.models import Wallet, WalletKind
        from apps.wallets.services import balances

        merchants = Merchant.objects.filter(user=user, is_active=True)
        if self.instance.merchant_id:
            merchants = (merchants | Merchant.objects.filter(pk=self.instance.merchant_id)).distinct()
        self.fields["merchant"].queryset = merchants
        self.fields["merchant"].empty_label = _("Choose the merchant")
        self.fields["merchant"].label = _("From")
        self.fields["merchant"].quick_add = "card_merchant"
        wallets = Wallet.objects.filter(user=user, is_active=True)
        if self.instance.wallet_id:
            wallets = (wallets | Wallet.objects.filter(pk=self.instance.wallet_id)).distinct()
        held = balances(user)
        order = {WalletKind.CASH: 0, WalletKind.BANK: 1, WalletKind.MOBILE: 2}
        f = self.fields["wallet"]
        f.queryset = wallets
        f.quick_add = "card_wallet"
        f.choices = [("", _("Choose where it went"))] + [(w.pk, f"{w.name} · {money(held.get(w.pk, w.opening_balance))}")
                                                         for w in sorted(wallets, key=lambda w: (*serials.order_key(w), order.get(w.kind, 3), w.name.lower()))] + [(USED, USED_NAME)]
        f.help_text = WHERE_HELP
        if self.instance.pk and self.instance.wallet_id is None:
            self.initial["wallet"] = USED
        self.fields["amount"].label = _("Amount you got")
        self.fields["note"].required = False
        self.user = user
        if self.instance.for_bills:
            self.initial["keep"] = str(self.instance.for_card_id or "any")
        self.order_fields(["merchant", "amount", "wallet", "keep", "date", "note"])

    def clean(self):
        data = super().clean()
        self.instance.for_bills, self.instance.for_card = read_keep(self, "keep", self.user) if data.get("wallet") else (False, None)
        if data.get("amount") is not None and data["amount"] <= 0:
            self.add_error("amount", _("Enter an amount above zero."))
        if data.get("date") and data["date"] > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        return data


class OfferForm(forms.ModelForm):
    """A bank's offer at a shop, on one card or every card of a bank ("c-12" · "b-3")."""
    who = forms.ChoiceField(label=_("Which card is it for?"), widget=forms.Select(attrs={"class": "form-input"}))

    class Meta:
        model = CardOffer
        fields = ["shop", "kind", "rate", "fixed", "most", "least", "total", "times", "monthly", "until", "note"]
        widgets = {
            "shop": _input(placeholder=_("e.g. Shwapno, or: any restaurant"), autocomplete="off"),
            "kind": forms.RadioSelect,
            "rate": _num(**{**RATE, "placeholder": _("e.g. 10")}),
            "fixed": _num(**{**MONEY, "placeholder": _("e.g. 100")}),
            "most": _num(**{**MONEY, "placeholder": _("e.g. 500")}),
            "least": _num(**{**MONEY, "placeholder": _("e.g. 2000")}),
            "total": _num(**{**MONEY, "placeholder": _("e.g. 1000")}),
            "times": _input(inputmode="numeric", maxlength=3, placeholder=_("e.g. 2"), autocomplete="off"),
            "until": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(placeholder=_("e.g. Fridays only, twice a month, code EBL10")),
        }
        help_texts = {
            "shop": _("When you write down a purchase there, the app reminds you of the offer."),
            "fixed": _("For “flat ৳100 off”: the taka, and leave the % empty."),
            "most": _("The most you get each time. Empty: no limit, or you don't know."),
            "least": _("Empty: any amount."),
            "total": _("Over all your purchases together. Empty: no limit, or you don't know."),
            "times": _("How often you may use it in all. Empty: as often as you like."),
            "monthly": _("For “৳500 a month” or “twice a month”."),
            "until": _("Empty: no end date. The app says so shortly before the last day."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user, x = user, self.instance
        cards = [c for c in Card.objects.filter(user=user, is_active=True).select_related("bank").order_by(*serials.first("name")) if c.usable or c.pk == x.card_id]
        if x.card_id and x.card_id not in {c.pk for c in cards}:
            cards.append(x.card)
        banks = {}
        for c in cards:
            if c.bank_id:
                banks.setdefault(c.bank_id, [c.bank, 0])[1] += 1
        if x.bank_id and x.bank_id not in banks:
            banks[x.bank_id] = [x.bank, 0]
        self.fields["who"].choices = [(f"c-{c.pk}", c.name) for c in cards] + [
            (f"b-{pk}", _("Every %(b)s card") % {"b": b.name}) for pk, (b, n) in banks.items() if n > 1 or pk == x.bank_id]
        if x.pk:
            self.initial["who"] = f"c-{x.card_id}" if x.card_id else f"b-{x.bank_id}"
        self.fields["kind"].seg = "kind"
        self.fields["rate"].percent = self.fields["fixed"].taka = self.fields["most"].taka = self.fields["least"].taka = self.fields["total"].taka = True
        for name in ("rate", "fixed", "most", "total"):
            self.fields[name].show_when = "kind === 'off' || kind === 'back'"
        self.fields["rate"].hide_optional = True
        self.order_fields(["who", "shop", "kind", "rate", "fixed", "most", "least", "until", "total", "times", "monthly", "note"])

    def clean_shop(self):
        return " ".join(self.cleaned_data["shop"].split())

    def clean(self):
        data = super().clean()
        if data.get("kind") in (OfferKind.OFF, OfferKind.BACK):
            data["rate"], data["fixed"] = data.get("rate") or None, data.get("fixed") or None
            if data["rate"] and data["fixed"]:
                self.add_error("fixed", _("One of the two: the %, or a fixed amount."))
            elif not data["rate"] and not data["fixed"] and not {"rate", "fixed"} & set(self.errors):
                self.add_error("rate", _("Put in the %, e.g. 10, or a fixed amount below."))
            if data.get("fixed"):
                data["most"] = None
            if data.get("total") and data.get("most") and data["total"] < data["most"]:
                self.add_error("total", _("That's less than what you can get each time."))
        else:
            data["rate"] = data["fixed"] = data["most"] = data["total"] = None
        for name in ("most", "least", "total", "times"):
            data[name] = data.get(name) or None                  # 0 means there isn't one
        data["monthly"] = bool(data.get("monthly") and (data["total"] or data["times"]))
        if data.get("until") and data["until"] < timezone.localdate() and data["until"] != self.initial.get("until"):
            self.add_error("until", _("That day is over."))
        kind, _dash, pk = (data.get("who") or "").partition("-")
        self.instance.card = Card.objects.filter(user=self.user, pk=pk).first() if kind == "c" else None
        self.instance.bank = CardBank.objects.filter(user=self.user, pk=pk).first() if kind == "b" else None
        self.instance.user = self.user
        return data


class EmiForm(forms.ModelForm):
    new_buy = forms.TypedChoiceField(label=_("Is it on the bill you have now?"), choices=[("False", _("Yes")), ("True", _("No, bought since"))],
                                     coerce=lambda v: v == "True", empty_value=False, required=False,
                                     help_text=_("If yes, it comes off that bill. If no, that bill still has to be paid in full."))

    class Meta:
        model = EmiPlan
        fields = ["card", "title", "new_buy", "amount", "months", "rate", "flat", "fee", "start", "note"]
        widgets = {
            "card": forms.Select(attrs={"class": "form-input"}),
            "title": _input(placeholder=_("e.g. Laptop, the March bill")),
            "amount": _num(**MONEY),
            "months": forms.Select(attrs={"class": "form-input"}, choices=[(n, n) for n in (3, 6, 9, 12, 18, 24, 36)]),
            "rate": _num(**RATE),
            "fee": _num(**MONEY),
            "start": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(),
        }
        help_texts = {
            "rate": _("% a year. 0 for a 0% EMI."),
            "flat": _("Flat: interest on the whole amount every month, though you've paid some back. 12% flat is really about 21% a year."),
            "fee": _("One-time, added to the next bill. Often 0–1% of the amount."),
            "start": _("The day the bank turned it into EMI. The first installment comes on the bill after."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        cards = Card.objects.filter(user=user, is_active=True)
        if self.instance.pk:
            cards = (cards | Card.objects.filter(pk=self.instance.card_id)).distinct()
        self.fields["card"].queryset = cards
        self.fields["card"].empty_label = None
        self.fields["card"].label = _("Card")
        self.fields["months"].widget.choices = [(n, _("%(n)s months") % {"n": n}) for n in (3, 6, 9, 12, 18, 24, 36)]
        self.fields["rate"].required = self.fields["fee"].required = False
        self.fields["rate"].percent = True
        self.fields["fee"].taka = True
        self.fields["new_buy"].seg_plain = True
        for name, model in (("amount", "amount"), ("months", "months"), ("rate", "rate"), ("flat", "flat"), ("start", "start")):
            self.fields[name].widget.attrs["x-model"] = model

    def clean(self):
        data = super().clean()
        data["rate"] = data.get("rate") or Decimal(0)
        data["fee"] = data.get("fee") or Decimal(0)
        return data


class MfsFeesForm(forms.ModelForm):
    class Meta:
        model = MfsFees
        fields = ["pays_bills", "bill_rate", "bank_rate", "day_limit", "month_limit", "note"]
        widgets = {
            "bill_rate": _num(**RATE),
            "bank_rate": _num(**RATE),
            "day_limit": _num(**MONEY),
            "month_limit": _num(**MONEY),
            "note": _input(placeholder=_("e.g. free for City Bank cards")),
        }
        help_texts = {
            "pays_bills": _("Its app can pay credit card bills (Pay Bill → Credit card)."),
            "bill_rate": _("% charged when you pay a card bill straight from it. 0 if free."),
            "bank_rate": _("% charged to send money to a bank account or debit card — when you pay the card from the bank."),
            "day_limit": _("From cards into it, and the same out of it. You're only warned. Empty: the usual limit."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("bill_rate", "bank_rate"):
            self.fields[name].required = False
            self.fields[name].percent = True
        for name in ("day_limit", "month_limit"):
            self.fields[name].taka = True

    def clean(self):
        data = super().clean()
        data["bill_rate"] = data.get("bill_rate") or Decimal(0)
        data["bank_rate"] = data.get("bank_rate") or Decimal(0)
        return data


class MoveFeeForm(forms.ModelForm):
    """One charge: this bank's cards → this wallet, or this wallet → a card bill, a debit card, a bank account."""

    also = forms.MultipleChoiceField(required=False, widget=forms.CheckboxSelectMultiple)

    class Meta:
        model = MoveFee
        fields = ["allowed", "rate", "fixed", "minimum", "maximum", "cap_upto", "free_upto", "vat", "offer_rate", "offer_from", "offer_until",
                  "interest_now", "note"]
        widgets = {
            "rate": _num(**RATE), "vat": _num(**RATE), "offer_rate": _num(**{**RATE, "placeholder": _("0 if free")}),
            **{n: _num(**MONEY) for n in ("fixed", "minimum", "maximum", "cap_upto", "free_upto")},
            "offer_from": forms.DateInput(attrs=DATE, format="%Y-%m-%d"), "offer_until": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(placeholder=_("e.g. from the bank's fee list, December")),
        }
        help_texts = {
            "fixed": _("Taka added each time, on top of the %."),
            "minimum": _("The least it charges each time."),
            "maximum": _("The most it charges each time."),
            "cap_upto": _("Some only keep to their most for the first part of a month. Empty: always."),
            "free_upto": _("e.g. the first ৳25,000 of a month."),
            "vat": _("Only if it comes on top of the charge."),
            "offer_rate": _("Instead of everything above, on the days of the offer."),
            "interest_now": _("Many banks count it as a cash advance: no interest-free days. You're reminded before you send."),
        }

    BOX = ("rate", "fixed", "minimum", "maximum", "cap_upto", "free_upto", "vat", "offer_rate")

    def __init__(self, *args, also=(), way="in", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["also"].choices = also
        for name in self.fields:
            self.fields[name].required = False
            self.fields[name].hide_optional = True
        for name in ("rate", "vat", "offer_rate"):
            self.fields[name].percent = True
        for name in ("fixed", "minimum", "maximum", "cap_upto", "free_upto"):
            self.fields[name].taka = True
        for name in self.BOX:
            self.fields[name].widget.attrs["x-model"] = "c." + name
        for name in ("offer_from", "offer_until"):
            self.fields[name].widget.attrs["x-ref"] = name
        for name in ("fixed", "vat", "rate"):            # "0.00" isn't an answer someone typed
            if not self.is_bound and not self.initial.get(name) and (name != "rate" or not self.instance.pk):
                self.initial[name] = None
        if way != "in":
            del self.fields["interest_now"]

    def clean(self):
        data = super().clean()
        for name in ("rate", "fixed", "vat"):
            if name not in self.errors:
                data[name] = data.get(name) or Decimal(0)
        for name in ("minimum", "maximum", "cap_upto", "free_upto"):       # 0 means "none", the same as empty
            data[name] = data.get(name) or None
        if data["minimum"] and data["maximum"] and data["minimum"] > data["maximum"]:
            self.add_error("maximum", _("The most can't be less than the least."))
        if data["cap_upto"] and not data["maximum"]:
            self.add_error("maximum", _("Put in the most it charges, too."))
        start, end = data.get("offer_from"), data.get("offer_until")
        if (start or end) and data.get("offer_rate") is None and "offer_rate" not in self.errors:
            self.add_error("offer_rate", _("What does it charge during the offer? 0 if it's free."))
        if start and end and end < start:
            self.add_error("offer_until", _("The offer ends before it starts."))
        return data


class CorrectForm(forms.Form):
    """Type what the bank says you owe; the difference is saved as a correction."""

    actual = forms.DecimalField(label=_("What you really owe on it now"), max_digits=12, decimal_places=2,
                                widget=forms.NumberInput(attrs={"class": "form-input", **MONEY}))
    note = forms.CharField(label=_("Note"), required=False, max_length=200,
                           widget=forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. checked in the bank app")}))


class _DayForm(forms.Form):
    """A day that has come: when you told the bank, blocked the card, got the new one."""
    early = _("This day hasn't come yet.")

    def clean_on(self):
        on = self.cleaned_data["on"]
        if on > timezone.localdate():
            raise forms.ValidationError(self.early)
        return on


class DisputeForm(_DayForm):
    """You told the bank a charge is wrong: when, and their number for the complaint."""
    on = forms.DateField(label=_("Told the bank on"), widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))
    ref = forms.CharField(label=_("Complaint number"), required=False, max_length=60,
                          widget=_input(placeholder=_("e.g. SR-204518"), autocomplete="off"),
                          help_text=_("Ask for it on the call — it makes the next call short."))

    def __init__(self, *args, entry, **kwargs):
        super().__init__(*args, **kwargs)
        self.entry = entry

    def clean_on(self):
        on = super().clean_on()
        if on < self.entry.date:
            raise forms.ValidationError(_("That's before the charge itself (%(d)s).") % {"d": date_format(self.entry.date, "j M Y")})
        return on


class RefundWaitForm(forms.ModelForm):
    """A refund or cashback someone said is coming to a card (refunds.py)."""

    class Meta:
        model = RefundWait
        fields = ["card", "why", "who", "amount", "asked_on", "by", "ref", "note"]
        widgets = {
            "card": forms.Select(attrs={"class": "form-input"}), "why": forms.RadioSelect,
            "who": _input(placeholder=_("e.g. Daraz, Aarong, City Bank"), autocomplete="off"),
            "amount": _num(**MONEY),
            "asked_on": forms.DateInput(attrs=DATE, format="%Y-%m-%d"), "by": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "ref": _input(placeholder=_("e.g. an order or refund number"), autocomplete="off"),
            "note": _input(placeholder=_("e.g. the blue panjabi, size 42")),
        }
        help_texts = {
            "by": _("Once this day has passed, the app reminds you. Don't know? Leave it as it is."),
            "ref": _("If you have one: it makes asking quicker."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        now = self.instance.card_id
        self.fields["card"].queryset = Card.objects.filter(user=user).filter(models_q(is_active=True) | models_q(pk=now)).order_by(*serials.first("name"))
        self.fields["card"].empty_label = None
        self.fields["why"].seg_plain = True
        self.fields["amount"].taka = True

    def clean_who(self):
        return " ".join(self.cleaned_data["who"].split())

    def clean_asked_on(self):
        on = self.cleaned_data["asked_on"]
        if on and on > timezone.localdate():
            raise forms.ValidationError(_("That day hasn't come yet."))
        return on

    def clean(self):
        data = super().clean()
        if data.get("by") and data.get("asked_on") and data["by"] < data["asked_on"]:
            self.add_error("by", _("That's before the day they said so."))
        return data


class CardPaperForm(forms.ModelForm):
    """A paper the bank gave about a card (papers.py): its photo, or where it's kept."""

    class Meta:
        model = CardPaper
        fields = ["card", "kind", "title", "file", "place", "date", "note"]
        widgets = {
            "card": forms.Select(attrs={"class": "form-input"}),
            "kind": forms.Select(attrs={"class": "form-input", "x-model": "kind"}),
            "title": _input(placeholder=_("e.g. the new limit, insurance paper")),
            "file": ReceiptInput(),
            "place": _input(placeholder=_("e.g. the blue file in the almirah")),
            "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(),
        }
        help_texts = {
            "file": _("A photo or a PDF. Many pages? Add them one by one, or as one PDF. Never the card itself: its number and CVV don't belong in a photo."),
            "place": _("No photo? Then only say where the paper is."),
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["card"].queryset = Card.objects.filter(user=user).order_by("-is_active", *serials.first("name"))
        self.fields["card"].empty_label = None
        self.fields["kind"].choices = PaperKind.choices
        self.fields["title"].show_when = "kind === 'other'"
        attach_viewer(self, "card-paper", _("See it"), "file")

    @property
    def kind_now(self):
        return self["kind"].value() or PaperKind.AGREE

    def clean(self):
        data = super().clean()
        if data.get("kind") != PaperKind.OTHER:
            data["title"] = ""
        elif not (data.get("title") or "").strip():
            self.add_error("title", _("Say what it is."))
        if not data.get("file") and not (data.get("place") or "").strip() and "file" not in self.errors:
            self.add_error("file", _("Add a photo, or say where the paper is."))
        if data.get("date") and data["date"] > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        return data


class CloseForm(_DayForm):
    """The bank was asked to close the card: when, and its number for it."""
    on = forms.DateField(label=_("Asked the bank on"), widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))
    ref = forms.CharField(label=_("Their number for it"), required=False, max_length=60, widget=_input(placeholder=_("e.g. SR-204518"), autocomplete="off"))


class BlockForm(_DayForm):
    """The card is blocked at the bank."""
    on = forms.DateField(label=_("Blocked on"), widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        self.card = card


class NewCardForm(_DayForm):
    """The new card that came in place of a blocked one."""
    last4 = forms.CharField(label=_("Its last 4 digits"), required=False,
                            widget=_input(inputmode="numeric", maxlength=4, placeholder="1234", autocomplete="off"))
    expiry = forms.CharField(label=_("Expires (MM/YY)"), required=False, validators=Card._meta.get_field("expiry").validators[:1],
                             widget=_input(inputmode="numeric", maxlength=5, placeholder="08/31", autocomplete="off"))
    on = forms.DateField(label=_("It came on"), widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        self.card = card

    def clean_last4(self):
        digits = "".join(ch for ch in self.cleaned_data.get("last4", "") if ch.isdigit())
        if digits and len(digits) != 4:
            raise forms.ValidationError(_("Enter the last 4 digits only — the full number isn't needed."))
        return digits

    def clean_on(self):
        on = super().clean_on()
        if self.card.lost_on and on < self.card.lost_on:
            raise forms.ValidationError(_("That's before the old one was blocked (%(d)s).") % {"d": date_format(self.card.lost_on, "j M Y")})
        return on


class LimitAskForm(_DayForm):
    """The bank was asked for a higher limit: when, and up to how much."""
    on = forms.DateField(label=_("Asked the bank on"), widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))
    amount = forms.DecimalField(label=_("The limit you asked for"), min_value=1, max_digits=12, decimal_places=2, required=False, widget=_num(**MONEY),
                                help_text=_("Empty if you left it to the bank."))

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        self.card, self.fields["amount"].taka = card, True

    def clean_amount(self):
        x = self.cleaned_data.get("amount")
        if x and self.card.limit and x <= self.card.limit:
            raise forms.ValidationError(_("That's not higher than the limit now, %(a)s.") % {"a": money(self.card.limit)})
        return x


class LimitRaisedForm(forms.Form):
    """The bank raised it: the new limit."""
    limit = forms.DecimalField(label=_("The new limit"), min_value=1, max_digits=12, decimal_places=2, widget=_num(**MONEY))

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        self.card, self.fields["limit"].taka = card, True

    def clean_limit(self):
        x = self.cleaned_data["limit"]
        if self.card.limit and x <= self.card.limit:
            raise forms.ValidationError(_("That's not higher than the limit now, %(a)s.") % {"a": money(self.card.limit)})
        return x


class PayOffForm(forms.Form):
    closed_on = forms.DateField(label=_("Paid off on"), initial=date.today,
                                widget=forms.DateInput(attrs=DATE, format="%Y-%m-%d"))
    close_fee = forms.DecimalField(label=_("The bank's fee for it"), min_value=0, max_digits=12, decimal_places=2, required=False, widget=_num(**MONEY),
                                   help_text=_("Empty if there was none. It goes on the next bill too."))

    def __init__(self, *args, emi, **kwargs):
        super().__init__(*args, **kwargs)
        self.emi = emi
        self.fields["close_fee"].taka = True

    def clean_closed_on(self):
        d = self.cleaned_data["closed_on"]
        if d < self.emi.start:
            raise forms.ValidationError(_("The EMI only started on %(d)s.") % {"d": date_format(self.emi.start, "j M Y")})
        return d

    def clean_close_fee(self):
        return self.cleaned_data.get("close_fee") or Decimal(0)


# ── The + beside a dropdown (apps/core/quick_create.py) ─────────────────────

class _NameForm(forms.ModelForm):
    allow_same_name = True                     # the popup picks an existing one instead of refusing it

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class CardBankForm(_NameForm):
    class Meta:
        model = CardBank
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. UCB, EBL, DBBL, City Bank")})}


class CardNetworkForm(_NameForm):
    class Meta:
        model = CardNetwork
        fields = ["name"]
        widgets = {"name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. Visa, Mastercard, Amex")})}


class QuickWalletForm(_NameForm):
    """A new wallet from the + beside “Sent to” / “Paid from”: usually bKash, Nagad or Rocket."""

    class Meta:
        from apps.wallets.models import Wallet

        model = Wallet
        fields = ["name", "kind", "opening_balance"]
        widgets = {
            "name": forms.TextInput(attrs={"class": "form-input", "placeholder": _("e.g. bKash, Nagad, Rocket")}),
            "kind": forms.Select(attrs={"class": "form-input"}),
            "opening_balance": forms.NumberInput(attrs={"class": "form-input", **MONEY}),
        }
        help_texts = {"opening_balance": _("What it holds today.")}

    def __init__(self, *args, **kwargs):
        from apps.wallets.models import WalletKind

        super().__init__(*args, **kwargs)
        self.fields["kind"].initial = WalletKind.MOBILE
        self.fields["opening_balance"].required = False

    def clean_opening_balance(self):
        return self.cleaned_data.get("opening_balance") or Decimal(0)


class UsdQuotaForm(forms.ModelForm):
    """The yearly dollar quota on your passport, for all cards together."""

    class Meta:
        model = UsdQuota
        fields = ["usd", "note"]
        widgets = {
            "usd": _num(**{**MONEY, "placeholder": _("e.g. 12000"), "autofocus": True}),
            "note": _input(placeholder=_("e.g. endorsed at the bank in January")),
        }
        help_texts = {
            "usd": _("The most you may spend in dollars in a year, abroad and online, on all your cards together — as endorsed on your "
                     "passport. Ask your bank if you're not sure."),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["usd"].dollar = True


class PointsMoveForm(forms.ModelForm):
    """Reward points used or given as a bonus — or, as kind "fix", the balance the bank shows (the difference is kept)."""
    HOW = (("bill", _("As a credit on the card bill")), ("other", _("A voucher, gift, miles or something else")))
    how = forms.ChoiceField(label=_("What did you get?"), choices=HOW, initial="bill", required=False, widget=forms.RadioSelect)
    bank = forms.IntegerField(label=_("Points the bank shows now"), required=False, min_value=0,
                              widget=_num(min="0", step="1", inputmode="numeric", autofocus=True))

    class Meta:
        model = PointsMove
        fields = ["points", "how", "value", "bank", "date", "note"]
        widgets = {
            "points": _num(min="1", step="1", inputmode="numeric", placeholder=_("e.g. 2000"), autofocus=True, **{"x-model": "points"}),
            "value": _num(**{**MONEY, "x-model": "value"}),
            "date": forms.DateInput(attrs=DATE, format="%Y-%m-%d"),
            "note": _input(placeholder=_("e.g. Daraz voucher")),
        }

    def __init__(self, *args, card, kind, balance, **kwargs):
        super().__init__(*args, **kwargs)
        self.card, self.kind, self.balance = card, kind, balance
        self.fields["value"].taka = True
        if kind == PointsMove.FIX:
            for name in ("points", "how", "value"):
                del self.fields[name]
            self.fields["bank"].required = True
            self.fields["bank"].help_text = _("The app counts %(n)s. Put in the bank's number and the difference is kept as a correction.") % {
                "n": f"{balance:,}"}
            return
        del self.fields["bank"]
        self.fields["points"].label = _("How many points?") if kind == PointsMove.USE else _("Bonus points")
        if kind == PointsMove.BONUS:
            del self.fields["how"]
            del self.fields["value"]
            self.fields["note"].widget.attrs["placeholder"] = _("e.g. welcome bonus")
        else:
            self.fields["value"].label = _("Worth in taka")
            self.fields["value"].help_text = _("What you got for them. As a bill credit it's also recorded on the card as a refund.")
            # an example of the whole worth (not the card's taka for one point, which read like an amount to type)
            pts = self.initial.get("points")
            if card.points_value and pts:
                self.fields["value"].widget.attrs["placeholder"] = _("e.g. %(v)s") % {"v": f"{pts * card.points_value:,.0f}"}
            else:
                self.fields["value"].widget.attrs["placeholder"] = _("e.g. 250")

    def clean(self):
        data = super().clean()
        if data.get("date") and data["date"] > timezone.localdate():
            self.add_error("date", _("This date is in the future."))
        if self.kind == PointsMove.FIX:
            if data.get("bank") is not None:
                data["points"] = data["bank"] - self.balance
                if not data["points"] and not self.instance.pk:
                    self.add_error("bank", _("That's what the app shows already — nothing to correct."))
            return data
        pts = data.get("points")
        if pts is not None and pts <= 0:
            self.add_error("points", _("Enter a number above zero."))
        elif self.kind == PointsMove.USE and pts and pts > self.balance:
            self.add_error("points", _("Only %(n)s points are on the card.") % {"n": f"{max(self.balance, 0):,}"})
        if self.kind == PointsMove.USE and data.get("how") == "bill" and not data.get("value"):
            self.add_error("value", _("How much came off the bill?"))
        return data

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.card, obj.kind, obj.points = self.card, self.kind, self.cleaned_data["points"]
        if commit:
            obj.save()
        return obj


class BillCheckForm(forms.ModelForm):
    """The figures printed on the bank's statement, to check a bill against."""

    class Meta:
        model = BillCheck
        fields = ["total", "min_due", "due", "usd"]
        widgets = {
            "total": _num(**{**MONEY, "autofocus": True, "x-model": "total"}),
            "min_due": _num(**{**MONEY, "x-model": "minDue"}),
            "due": forms.DateInput(attrs={**DATE, "x-model": "due"}, format="%Y-%m-%d"),
            "usd": _num(**{**MONEY, "x-model": "usd"}),
        }
        help_texts = {
            "total": _("“Total amount due” / “Statement balance” on the statement."),
            "min_due": _("Optional — “Minimum amount due”."),
            "due": _("Optional — “Payment due date”."),
            "usd": _("Optional — the USD part's total due, if the statement shows one."),
        }

    def __init__(self, *args, card, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("total", "min_due"):
            self.fields[name].taka = True
        self.fields["usd"].dollar = True
        self.fields["total"].hide_optional = True
        for name in ("min_due", "due", "usd"):
            self.fields[name].hide_optional = True
        if not card.has_usd:
            del self.fields["usd"]
