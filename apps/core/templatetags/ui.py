from decimal import Decimal, InvalidOperation

import re

from django import template
from django.conf import settings
from django.template.base import TextNode
from django.template.loader import get_template
from django.template.loader_tags import do_include
from django.utils.translation import get_language

register = template.Library()


def group_bd(digits):
    """'12500000' → '1,25,00,000': the last three digits, then pairs (lakh, crore)."""
    if len(digits) <= 3:
        return digits
    head, tail = digits[:-3], digits[-3:]
    pairs = []
    while len(head) > 2:
        pairs.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(([head] if head else []) + pairs + [tail])


def bd_number(value, places=2):
    """Plain figure with Bangladeshi grouping, for statements and exports:
    12345678.5 → '1,23,45,678.50'."""
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return value
    sign = "-" if amount < 0 else ""
    whole, _, frac = f"{abs(amount):.{places}f}".partition(".")
    return sign + group_bd(whole) + (f".{frac}" if frac else "")


def _format(value, force_sign=False):
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        return value
    amount = amount.quantize(Decimal("0.01"))
    if amount < 0:
        sign = "−"
    elif force_sign and amount > 0:
        sign = "+"
    else:
        sign = ""
    amount = abs(amount)
    # Lakh and crore grouping (৳1,25,000), the way amounts are read in Bangladesh.
    # Whole amounts drop the ".00" to keep figures short on small screens.
    body = bd_number(amount, 0 if amount == amount.to_integral_value() else 2)
    return f"{sign}৳{body}"


def plain_amount(value):
    """An amount for a message that already has its "৳": 1,80,000 / 250 / 12.50 — the way every page shows it,
    not the stored "180000.00"."""
    return _format(value).replace("৳", "", 1)


@register.simple_tag
def icon_svg(name="", farm=False):
    from apps.core.icons import svg

    return svg(name, farm)


ICON = re.compile(r'''include "(business/)?partials/icon\.html" with name="([\w-]+)"''')


@register.tag("include")
def include(parser, token):
    """{% include %}, but an icon by a fixed name ({% include "partials/icon.html" with name="check" %}, a hundred or more on a page)
    is put in place when the template is read, not looked up each time the page is drawn."""
    icon = ICON.fullmatch(token.contents)
    if icon:
        from apps.core.icons import svg

        return TextNode(svg(icon[2], farm=bool(icon[1])) + "\n")               # (the line end of icon.html: a space beside words)
    return do_include(parser, token)


_kept = {}


@register.simple_tag
def kept(name, **given):
    """A part of the page that's the same for everyone (the calculator, the calendar…): drawn once per language and kept while the app
    runs. It's drawn with nothing but what is given here, so nothing of a person or a page can end up in it."""
    key = (name, get_language(), tuple(sorted(given.items())))
    if key not in _kept or settings.DEBUG:
        if len(_kept) > 60:
            _kept.clear()
        _kept[key] = get_template(name).render(given)
    return _kept[key]


@register.simple_tag(takes_context=True)
def again(context, name):
    """{% include %} for a part that stands more than once on the same page, the same each time (the menu: on the side, in the phone's
    drawer and in the "More" sheet): drawn once, then repeated."""
    drawn = context["request"].__dict__.setdefault("_drawn", {})
    if name not in drawn:
        drawn[name] = get_template(name).template.render(context)
    return drawn[name]


@register.filter
def money(value):
    """৳ amount with Bangladeshi grouping, e.g. 1234567.5 -> ৳12,34,567.50."""
    return _format(value)


@register.filter
def signed_money(value):
    """Like `money`, but positive amounts get an explicit "+"."""
    return _format(value, force_sign=True)


def dollars(value, force_sign=False):
    """$ amount, grouped in thousands the way dollars are written: 1234.5 -> $1,234.50, 30 -> $30."""
    try:
        amount = Decimal(value).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return value
    sign = "−" if amount < 0 else "+" if force_sign and amount > 0 else ""
    amount = abs(amount)
    return f"{sign}${amount:,.0f}" if amount == amount.to_integral_value() else f"{sign}${amount:,.2f}"


@register.filter
def lookup(mapping, key):
    """mapping[key], or None: {{ told|lookup:g.tell_key }}."""
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.filter
def usd(value):
    """A dollar amount: $1,234.50 (the dollar part of a credit card)."""
    return dollars(value)


@register.filter
def signed_usd(value):
    return dollars(value, force_sign=True)


@register.simple_tag(takes_context=True)
def query_with(context, **kwargs):
    """The current query string with the given params replaced (and `page`
    dropped), e.g. {% query_with status="inactive" %} -> "?q=x&status=inactive"."""
    params = context["request"].GET.copy()
    params.pop("page", None)
    for key, value in kwargs.items():
        if value in (None, ""):
            params.pop(key, None)
        else:
            params[key] = value
    encoded = params.urlencode()
    return f"?{encoded}" if encoded else "?"


@register.simple_tag
def quick_add_popup(kind):
    """Context for the quick-add popup of one kind (form, url, title)."""
    from apps.core.quick_create import popup_context

    return popup_context(kind)



@register.simple_tag
def asset(path):
    """{% static %} plus ?v=<last modified> so browsers (phones especially)
    fetch a changed CSS/JS file instead of reusing a stale cached copy.
    With a hashed storage (ManifestStaticFilesStorage) the URL already
    changes, and the extra query string is harmless."""
    import os

    from django.contrib.staticfiles import finders
    from django.templatetags.static import static

    url = static(path)
    found = finders.find(path)
    if not found:
        return url
    return f"{url}?v={int(os.path.getmtime(found))}"


def whatsapp_number(phone):
    """Local Bangladeshi numbers (01XXXXXXXXX) → 8801XXXXXXXXX, the
    international form wa.me needs. Other numbers keep their digits."""
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    if len(digits) == 11 and digits.startswith("01"):
        return "88" + digits
    if digits.startswith("00"):
        return digits[2:]
    return digits


@register.simple_tag
def reminder(name, amount, due_date=None, phone="", message=None):
    """A polite payment reminder plus ready-made WhatsApp / SMS links. `message`: a nudges.Message with the words already chosen."""
    from urllib.parse import quote

    from django.utils.formats import date_format
    from django.utils.translation import gettext as _

    if message:
        return {"text": message.text, "whatsapp": message.whatsapp, "sms": message.sms, "has_phone": bool(message.number)}
    values = {"name": name, "amount": _format(amount)}
    if due_date:
        values["date"] = date_format(due_date, "j F Y")
        text = _("Hello %(name)s, a friendly reminder that %(amount)s is still due (due date: %(date)s). "
                 "Please pay when convenient. Thank you!") % values
    else:
        text = _("Hello %(name)s, a friendly reminder that %(amount)s is still due. "
                 "Please pay when convenient. Thank you!") % values
    number = whatsapp_number(phone)
    return {
        "text": text,
        "whatsapp": f"https://wa.me/{number}?text={quote(text)}",
        # "?&body=" works on both Android and iOS.
        "sms": f"sms:{phone}?&body={quote(text)}",
        "has_phone": bool(number),
    }


@register.simple_tag
def promise_days():
    """The days people usually say when they promise to pay: [(date, words)] (core/contact.py)."""
    from django.utils import timezone

    from ..contact import day_choices

    return day_choices(timezone.localdate())


@register.filter
def undo_id(message):
    """The Recently deleted id carried by a "deleted" message (extra_tags "undo:12"), or ""."""
    for tag in (getattr(message, "extra_tags", "") or "").split():
        if tag.startswith("undo:") and tag[5:].isdigit():
            return tag[5:]
    return ""


@register.filter
def go_url(message):
    """A page on this site a message points to (extra_tags "go:/cards/entry/12/"): shown as a "Show me" button, or ""."""
    for tag in (getattr(message, "extra_tags", "") or "").split():
        if tag.startswith("go:/") and not tag.startswith("go://"):
            return tag[3:]
    return ""


@register.filter
def by_month(items, attr="date"):
    """Rows (newest first) in month groups: [{"month": date, "items": [...]}].
    `attr` is the date's attribute name, or its index for tuples."""
    groups = []
    for item in items:
        day = item[int(attr)] if isinstance(item, (tuple, list)) else getattr(item, attr)
        if not groups or (groups[-1]["month"].year, groups[-1]["month"].month) != (day.year, day.month):
            groups.append({"month": day.replace(day=1), "items": []})
        groups[-1]["items"].append(item)
    return groups


@register.filter
def sum_attr(items, attr):
    """Adds up one attribute over rows (skips empty ones)."""
    total = Decimal(0)
    for item in items:
        value = getattr(item, attr, None)
        if value is not None:
            total += Decimal(value)
    return total


@register.filter
def ai_text(text):
    """The AI helper's answer as safe HTML: everything escaped, then only paragraphs, "- " / "1. " lists and **bold**."""
    import re

    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    out, items, kind = [], [], None

    def close():
        nonlocal items, kind
        if items:
            out.append(f"<{kind}>" + "".join(f"<li>{i}</li>" for i in items) + f"</{kind}>")
        items, kind = [], None

    def inline(s):
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escape(s.strip()))

    para = []
    for line in str(text or "").splitlines() + [""]:
        bullet = re.match(r"^\s*[-•*]\s+(.*)", line)
        number = re.match(r"^\s*\d+[.)]\s+(.*)", line)
        if bullet or number:
            if para:
                out.append("<p>" + "<br>".join(para) + "</p>")
                para = []
            k = "ul" if bullet else "ol"
            if kind != k:
                close()
                kind = k
            items.append(inline((bullet or number).group(1)))
        elif line.strip():
            close()
            para.append(inline(re.sub(r"^#+\s*", "", line)))
        else:
            close()
            if para:
                out.append("<p>" + "<br>".join(para) + "</p>")
                para = []
    close()
    return mark_safe("".join(out))


@register.filter
def colornote(text):
    """A note with coloured parts (core/colornote.py), as safe HTML."""
    from apps.core.colornote import to_html

    return to_html(text)


@register.filter
def plainnote(text):
    """A note without its colour markers."""
    from apps.core.colornote import plain

    return plain(text)


@register.simple_tag(takes_context=True)
def file_lang(context, person=None):
    """{"now": the language downloaded files are in for this person, "all": [(code, name)]} for a Download menu (core/filelang.py).
    `person`: whose statement or slip it is; with a language of their own (core/theirs.py) it starts from theirs ("own")."""
    from apps.core import filelang, theirs

    request = context.get("request")
    own = theirs.of(person)
    return {"now": own or (filelang.usual(request.user) if request is not None else filelang.now()), "all": filelang.LANGUAGES, "own": own}


@register.filter
def pay_to_lines(text):
    """Where to send someone money, line by line, each with the number to copy (pay_to.py)."""
    from apps.core.pay_to import lines

    return lines(text)


@register.simple_tag
def paid_pct(paid, whole):
    """How much of it is paid, 0–100, counted down: 99.6% isn't "100%" while something is still owed (the lists count the same way)."""
    return min(100, max(0, int(paid / whole * 100))) if whole and whole > 0 else 0


@register.simple_tag
def paid_over(kind, remaining):
    """The words for a balance below zero (overpaid.py), or None."""
    from apps.core.overpaid import over

    return over(kind, remaining)


@register.simple_tag
def things_with(person):
    """Things still out between you and a debtor or creditor (debtors/things.py)."""
    from apps.debtors.things import with_person

    return with_person(person)
