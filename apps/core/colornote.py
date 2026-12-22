"""Notes with coloured parts (a creditor's or debtor's note): "Lent for the shop. [[red]]Late twice[[/]] [[green]]paid 5,000 on 3 Mar[[/]]".

Stored as plain text with tiny markers, so a note still reads (and searches) as text anywhere; the editor
(core/widgets/color_note.html + js/colornote.js) shows the colours and writes the markers. The same colours come
out on the page (`colornote` filter), in Excel (rich text) and in the PDF (exports.py).
"""
import re

from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

# name → (label, RGB) — the RGB is what Excel and the PDF use; the page uses the cn-<name> classes (app.css)
COLORS = {
    "red": (_("Red"), (185, 28, 28)),
    "amber": (_("Amber"), (180, 83, 9)),
    "green": (_("Green"), (21, 128, 61)),
    "blue": (_("Blue"), (29, 78, 216)),
    "purple": (_("Purple"), (126, 34, 206)),
}
RX = re.compile(r"\[\[(" + "|".join(COLORS) + r")\]\](.*?)\[\[/\]\]", re.S)


def parse(text):
    """[(colour or None, text)] in order — the plain parts and the coloured ones."""
    text = text or ""
    out, i = [], 0
    for m in RX.finditer(text):
        if m.start() > i:
            out.append((None, text[i:m.start()]))
        if m.group(2):
            out.append((m.group(1), m.group(2)))
        i = m.end()
    if i < len(text):
        out.append((None, text[i:]))
    return out


def has_color(text):
    return bool(text) and RX.search(text) is not None


def plain(text):
    """The words without the colour markers (search, WhatsApp, CSV, short previews)."""
    return "".join(t for _c, t in parse(text))


def to_html(text):
    """Safe HTML: each coloured part in a <span class="cn cn-red">, line breaks kept."""
    parts = []
    for color, chunk in parse(text):
        body = escape(chunk).replace("\n", "<br>")
        parts.append(f'<span class="cn cn-{color}">{body}</span>' if color else body)
    return mark_safe("".join(parts))


def rgb(color):
    return COLORS[color][1]


def widget(**attrs):
    """The editor for a note with coloured parts (a form's widget)."""
    from django import forms

    class ColorNoteWidget(forms.Textarea):
        template_name = "core/widgets/color_note.html"

        def get_context(self, name, value, attrs):
            ctx = super().get_context(name, value, attrs)
            ctx["widget"]["colors"] = [(k, label) for k, (label, _rgb) in COLORS.items()]
            return ctx

    return ColorNoteWidget(attrs=attrs)
