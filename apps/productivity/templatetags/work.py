from datetime import timedelta

from django import template
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.productivity import services

register = template.Library()


@register.filter
def hm(seconds):
    """3725 → 1h 02m."""
    return services.hm(seconds)


@register.filter
def minutes_hm(minutes):
    return services.hm((minutes or 0) * 60)


@register.filter
def hours(seconds):
    """3725 → 1.03 (for a spreadsheet-like table)."""
    return f"{(seconds or 0) / 3600:.2f}"


@register.filter
def due_label(day):
    if not day:
        return ""
    today = timezone.localdate()
    if day == today:
        return _("Today")
    if day == today + timedelta(days=1):
        return _("Tomorrow")
    if day == today - timedelta(days=1):
        return _("Yesterday")
    if today < day <= today + timedelta(days=6):
        return date_format(day, "l")
    return date_format(day, "j M" if day.year == today.year else "j M Y")


@register.filter
def due_tone(task):
    if not task.due_date or task.is_done:
        return ""
    today = timezone.localdate()
    return "late" if task.due_date < today else ("today" if task.due_date == today else "")


@register.filter
def checklist_counts(task):
    items = list(task.checklist.all())
    return f"{sum(1 for i in items if i.done)}/{len(items)}" if items else ""


@register.filter
def local_time(dt):
    return timezone.localtime(dt).strftime("%H:%M") if dt else ""


@register.filter
def when_short(dt):
    """When something changed, as a list shows it: 14:05 today, Yesterday, Mon, 12 Oct, 12 Oct 2025."""
    if not dt:
        return ""
    local = timezone.localtime(dt)
    days = (timezone.localdate() - local.date()).days
    if days <= 0:
        return local.strftime("%H:%M")
    if days == 1:
        return _("Yesterday")
    if days < 7:
        return date_format(local, "D")
    return date_format(local, "j M" if local.year == timezone.localdate().year else "j M Y")


@register.filter
def note_snippet(note, length=110):
    """A note's first words for a list, without the title again when the body starts with it — a first line
    that is only the title ("# 🏦 Loans" under "Loans", or an untitled note's own first line) is left out."""
    title = (note.title or "").strip() or note.display_title
    lines = (note.body or "").replace("\r", "").split("\n")
    first = next((n for n, line in enumerate(lines) if line.strip()), None)
    if first is not None and _words(plain(lines[first])) == _words(title):
        del lines[first]
    text = plain("\n".join(lines))
    if title and text.lower().startswith(title.lower()):
        text = text[len(title):].lstrip(" —-:")
    return text[:length - 1].rstrip() + "…" if len(text) > length else text


def _words(text):
    """Only the letters, marks and digits, case left out: emoji, dashes and spaces don't make two titles differ."""
    import unicodedata

    return "".join(ch for ch in (text or "").casefold() if unicodedata.category(ch)[0] in "LMN")


@register.filter
def plain(text):
    """Markdown without its marks, for a one-line preview."""
    import re

    text = re.sub(r"```.*?(```|$)", " ", text or "", flags=re.S)
    text = re.sub(r"^\s{0,3}(#{1,6}\s+|[-*+]\s+(\[[ xX]\]\s+)?|\d+\.\s+|>\s?)", "", text, flags=re.M)
    text = re.sub(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]", lambda m: m.group(2) or m.group(1), text)    # [[Note|words]] → words
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)            # [link](url) → link
    text = re.sub(r"==(?:\{(?:yellow|green|blue|pink|purple)\})?", "", text)    # ==highlight== / =={green}highlight==
    text = re.sub(r"`+|~~|\*+|(?<!\w)_+|_+(?!\w)", "", text)        # marks, but not the _ in work_mem
    return " ".join(text.split())


_ICONS = None


def _icon_table():
    """name → <svg>, read once from templates/partials/icon.html (the app's
    icon set). A dictionary lookup instead of the template's long if/elif
    chain keeps long task lists quick to draw."""
    global _ICONS
    if _ICONS is None:
        import re

        from django.template.loader import get_template

        source = open(get_template("partials/icon.html").origin.name, encoding="utf-8").read()
        _ICONS = {m.group(1): m.group(2).strip() for m in re.finditer(r'name == "([\w-]+)" %\}(.*?)(?=\{% (?:elif|endif))', source, re.S)}
    return _ICONS


@register.simple_tag
def icon(name):
    from django.utils.safestring import mark_safe

    return mark_safe(_icon_table().get(name, ""))


@register.filter
def pay(value):
    """A pay figure with its thousands marked, in every language ("3,600,000"): whole numbers stay whole."""
    if value is None:
        return ""
    return f"{value:,.2f}".removesuffix(".00")


@register.filter
def note_preview(note, length=420):
    """A note's text for a card on the notes board: its lines kept, light Markdown marks dropped, and
    without the first line when that line is already the card's title (a note with no title)."""
    import re

    lines = (note.body or "").replace("\r", "").split("\n")
    if not (note.title or "").strip():
        while lines and not lines[0].strip():
            lines.pop(0)
        lines = lines[1:]
    lines = [line for line in lines if not re.match(r"^\s*(```|~~~)", line)]        # a code block's fences (and its language) aren't text
    text = "\n".join(re.sub(r"^\s{0,3}(#{1,6}\s+|>\s?)|[*_`]|==|!\[[^\]]*\]\([^)]*\)", "", line) for line in lines)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return text[:length - 1].rstrip() + "…" if len(text) > length else text


@register.filter
def note_card_lines(note, length=420):
    """A note's card, line by line: to-dos as boxes to tick right there (with their place among the
    note's to-dos), the rest as text, as note_preview cuts it. [{"text", "todo", "done", "i"}]"""
    import re

    from ..models import note_title_line, plain_line
    from ..services import CHECK_LINE, FENCE, todo_lines

    lines = (note.body or "").replace("\r", "").split("\n")
    todos = {n: i for i, n in enumerate(todo_lines(note.body))}
    title = (note.title or "").strip()
    if not title:                             # the first line with words is the card's title
        skip = note_title_line(note.body)[0]
    else:                                     # a first heading that only says the title again ("# 🏦 Loans" under "Loans")
        first = next((n for n, line in enumerate(lines) if line.strip()), None)
        skip = first if (first is not None and re.match(r"^\s{0,3}#{1,6}\s", lines[first])
                         and _words(plain_line(lines[first])) == _words(title)) else None
    out, used, code = [], 0, False
    for n, line in enumerate(lines):
        if FENCE.match(line):
            code = not code
            continue
        if n == skip:
            continue
        if code:                              # a line of a code block: as it is, in a code font
            row = {"todo": False, "kind": "code", "text": line.rstrip()}
        elif n in todos:
            m = CHECK_LINE.match(line)
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line[m.end():]).strip()     # a task link: just its words
            row = {"todo": True, "done": m.group(2) != " ", "i": todos[n], "text": re.sub(r"[*_`]|==(?:\{(?:yellow|green|blue|pink|purple)\})?", "", text)}
        else:                                 # the note's shape kept: a heading bold, a list as a list, a quote as a quote
            kind, rest = "", line
            if (m := re.match(r"^\s{0,3}#{1,6}\s+", line)):
                kind, rest = "h", line[m.end():]
            elif (m := re.match(r"^\s*[-*+]\s+", line)):
                kind, rest = "li", line[m.end():]
                if not rest.strip():                # an empty bullet ("- ", a template's gap): a blank line,
                    kind = ""                       # not a lone dot squeezed against the next line
            elif (m := re.match(r"^\s*(\d+)[.)]\s+", line)):
                kind, rest = "ol", m.group(1) + ". " + line[m.end():]
            elif (m := re.match(r"^\s{0,3}>\s?", line)) and line.strip():
                kind, rest = "q", line[m.end():]
            rest = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", re.sub(r"!\[[^\]]*\]\([^)]*\)", "", rest))
            row = {"todo": False, "kind": kind, "text": re.sub(r"[*_`]|==(?:\{(?:yellow|green|blue|pink|purple)\})?", "", rest)}       # (highlights: any colour)
        if not row["todo"] and not row["text"].strip() and (not out or not out[-1]["text"].strip()):
            continue                          # no blank lines at the top, or two in a row
        if used + len(row["text"]) > length:
            row["text"] = row["text"][:max(0, length - used)].rstrip() + "…"
            out.append(row)
            break
        used += len(row["text"]) + 1
        out.append(row)
    while out and not out[-1]["todo"] and not out[-1]["text"].strip():
        out.pop()
    return out


@register.filter
def span(seconds):
    """How long something took, to the right unit: "40 min", "5.5 h", "3.2 days"."""
    if seconds is None:
        return "—"
    hours = seconds / 3600
    if hours < 1:
        return _("%(n)s min") % {"n": max(1, round(seconds / 60))}
    if hours < 24:
        return _("%(n)s h") % {"n": f"{hours:.1f}".rstrip("0").rstrip(".")}
    return _("%(n)s days") % {"n": f"{hours / 24:.1f}".rstrip("0").rstrip(".")}


@register.filter
def split_words(text):
    return (text or "").split()


@register.filter
def goal_days_left(goal):
    return goal.days_left()


@register.filter
def abs_int(value):
    try:
        return abs(int(value))
    except (TypeError, ValueError):
        return 0


@register.filter
def get_item(mapping, key):
    return (mapping or {}).get(key, "")


@register.filter
def first_open(steps):
    return next((st for st in steps if not st.done), None)


@register.filter
def escapejs_json(value):
    """A string as a JavaScript literal, safe inside an HTML attribute."""
    import json

    from django.utils.html import escape
    from django.utils.safestring import mark_safe

    return mark_safe(escape(json.dumps(str(value or ""))))


@register.filter
def cash(value, currency="৳"):
    """An amount in the person's currency: ৳ with lakh grouping (৳1,25,000), others as 1,250.00."""
    from decimal import Decimal, InvalidOperation

    from apps.core.templatetags.ui import money

    if value is None or value == "":
        return ""
    if not currency or currency == "৳":
        return money(value)
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return value
    return f"{'−' if amount < 0 else ''}{currency}{abs(amount):,.2f}"


@register.filter
def can_work(user):
    """Whether this person can use Productivity (for what the whole site shows of it: the quick note)."""
    from ..access import can_use

    return can_use(user)


@register.filter(is_safe=True)
def json_page(value, element_id):
    """Like Django's json_script, for the long texts these pages carry (a note, a book for the Reader, an exam's answers):
    Bangla stays as it is — json_script writes each letter as \\u09xx, twice the size — and only < > & are escaped (all
    that's needed inside a <script>), with str.replace rather than translate(), which took a quarter of a second on a
    note of 150,000 characters."""
    import json

    from django.core.serializers.json import DjangoJSONEncoder
    from django.utils.html import format_html
    from django.utils.safestring import mark_safe

    text = (json.dumps(value, cls=DjangoJSONEncoder, ensure_ascii=False)
            .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    return format_html('<script id="{}" type="application/json">{}</script>', element_id, mark_safe(text))


@register.filter
def ago(value):
    """"2 hours ago", "3 days ago": one unit, the way people say it — not "2 hours, 50 minutes"."""
    if not value:
        return ""
    from django.utils.timesince import timesince

    return _("%(t)s ago") % {"t": timesince(value, depth=1)}
