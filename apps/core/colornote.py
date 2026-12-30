"""Notes with styled parts (a creditor's or debtor's note) — a small rich-text editor's worth:
"Lent for the shop. [[b red]]Late twice[[/]] [[on yellow]]ask before Eid[[/]] [[i green on blue]]paid 5,000[[/]]".

Each part may be bold (b), italic (i), underlined (u), have its own text colour, its own highlight (background),
or any mix — written in this order inside the marker:

    [[red]]…[[/]]                red words
    [[on yellow]]…[[/]]          yellow highlight, normal words
    [[b u red on yellow]]…[[/]]  bold, underlined red words on a yellow highlight

A line that starts with "• " or "1. " is a line of a list (the editor's button writes it, Enter goes on with it), and a web address
(https://…) can be tapped on the page. Neither has a marker of its own: they are plain text everywhere else.

Stored as plain text with tiny markers, so a note still reads (and searches) as text anywhere; the editor
(core/widgets/color_note.html + js/colornote.js) shows the styles and writes the markers. A marker it doesn't
know ("[[pink]]…" — pink is a highlight, not a text colour) stays as typed. The same styles come out on the page
(`colornote` filter), in the PDF (exports.py — words, styles and highlights) and in Excel (rich text: the words
keep their colour and style; Excel can't highlight only some words of a cell, so the note's cell takes the
highlight that covers most of it — `main_back`).
"""
import re
from typing import NamedTuple

from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _

# text colours: name → (label, RGB) — the RGB is what Excel and the PDF use; the page uses the cn-<name> classes (app.css)
COLORS = {
    "red": (_("Red"), (185, 28, 28)),
    "amber": (_("Amber"), (180, 83, 9)),
    "green": (_("Green"), (21, 128, 61)),
    "blue": (_("Blue"), (29, 78, 216)),
    "purple": (_("Purple"), (126, 34, 206)),
    "gray": (_("Gray"), (87, 83, 78)),
}
# highlights (light, so any text colour still reads on them): name → (label, RGB); the page uses cn-on-<name>
BACKS = {
    "yellow": (_("Yellow"), (254, 240, 138)),
    "green": (_("Green"), (187, 247, 208)),
    "blue": (_("Blue"), (191, 219, 254)),
    "pink": (_("Pink"), (251, 207, 232)),
    "orange": (_("Orange"), (254, 215, 170)),
    "purple": (_("Purple"), (233, 213, 255)),
}
RX = re.compile(r"\[\[([a-z ]{1,40})\]\](.*?)\[\[/\]\]", re.S)
STYLES = ("b", "i", "u")
ITEM = re.compile(r"(?:•|[0-9০-৯]{1,2}\.) ")                           # how a line of a list starts
LINK = re.compile(r"https?://[^\s<>\"'“”]+[^\s<>\"'“”.,;:!?)\]।]", re.I)


def read_tag(tag):
    """The inside of a marker → (fg, bg, b, i, u), or None when it isn't one of ours."""
    words, fg, bg, flags = tag.split(" "), None, None, set()
    k = 0
    while k < len(words) and words[k] in STYLES and words[k] not in flags:
        flags.add(words[k])
        k += 1
    if k < len(words) and words[k] in COLORS:
        fg = words[k]
        k += 1
    if k + 1 < len(words) and words[k] == "on" and words[k + 1] in BACKS:
        bg = words[k + 1]
        k += 2
    if k != len(words) or not (fg or bg or flags):
        return None
    return fg, bg, "b" in flags, "i" in flags, "u" in flags


class Part(NamedTuple):
    fg: str | None      # text colour (a COLORS key) or None
    bg: str | None      # highlight (a BACKS key) or None
    text: str
    b: bool = False     # bold
    i: bool = False     # italic
    u: bool = False     # underlined

    @property
    def styled(self):
        return bool(self.fg or self.bg or self.b or self.i or self.u)

    @property
    def tag(self):
        """The marker's inside: "red", "on yellow", "b u red on yellow"."""
        return " ".join([x for x, on in (("b", self.b), ("i", self.i), ("u", self.u)) if on]
                        + ([self.fg] if self.fg else []) + (["on " + self.bg] if self.bg else []))


def parse(text):
    """[Part(fg, bg, text, b, i, u)] in order — the plain parts and the styled ones."""
    text = text or ""
    out, i, pos = [], 0, 0
    while (m := RX.search(text, pos)) is not None:
        style = read_tag(m.group(1))
        if style is None:
            pos = m.start() + 2                   # not ours: stays in the text as typed (one of ours may follow)
            continue
        pos = m.end()
        if m.start() > i:
            out.append(Part(None, None, text[i:m.start()]))
        if m.group(2):
            fg, bg, b, it, u = style
            out.append(Part(fg, bg, m.group(2), b, it, u))
        i = m.end()
    if i < len(text):
        out.append(Part(None, None, text[i:]))
    return out


def has_color(text):
    """Whether the note has any styled part (a colour, a highlight, bold…)."""
    return bool(text) and any(p.styled for p in parse(text))


def plain(text):
    """The words without the colour markers (search, WhatsApp, short previews)."""
    return "".join(p.text for p in parse(text))


def _linked(text):
    """The words as HTML, their web addresses to tap."""
    out, at = [], 0
    for m in LINK.finditer(text):
        url = escape(m.group())
        out += [escape(text[at:m.start()]), f'<a href="{url}" class="cn-link" target="_blank" rel="noopener noreferrer nofollow">{url}</a>']
        at = m.end()
    return "".join([*out, escape(text[at:])])


def _lines(text):
    """The note's parts, line by line."""
    lines = [[]]
    for p in parse(text):
        first, *rest = p.text.split("\n")
        lines[-1].append(p._replace(text=first))
        lines += [[p._replace(text=t)] for t in rest]
    return lines


def to_html(text):
    """Safe HTML: each styled part in a <span class="cn cn-b cn-red cn-on-yellow">, line breaks kept, the lines of a list set in."""
    out, after = [], ""
    for parts in _lines(text):
        line = []
        for p in parts:
            if not p.text:
                continue
            body = _linked(p.text)
            if p.styled:
                classes = " ".join(["cn"] + [f"cn-{x}" for x, on in (("b", p.b), ("i", p.i), ("u", p.u)) if on]
                                   + ([f"cn-{p.fg}"] if p.fg else []) + ([f"cn-on-{p.bg}"] if p.bg else []))
                body = f'<span class="{classes}">{body}</span>'
            line.append(body)
        item = ITEM.match("".join(p.text for p in parts))
        body = "".join(line)
        out.append(f'<span class="cn-item">{body}</span>' if item else (after + body))
        after = "" if item else "<br>"               # a list's line is a block: the next one begins under it by itself
    return mark_safe("".join(out))


def rgb(color):
    """A text colour's RGB."""
    return COLORS[color][1]


def back_rgb(color):
    """A highlight's RGB."""
    return BACKS[color][1]


def main_back(text):
    """The highlight that covers most of the note's words (for an Excel cell, which takes one fill), or None."""
    size = {}
    for p in parse(text):
        if p.bg and p.text.strip():
            size[p.bg] = size.get(p.bg, 0) + len(p.text.strip())
    return max(size, key=size.get) if size else None


def widget(**attrs):
    """The editor for a note with coloured parts (a form's widget)."""
    from django import forms

    class ColorNoteWidget(forms.Textarea):
        template_name = "core/widgets/color_note.html"

        def get_context(self, name, value, attrs):
            ctx = super().get_context(name, value, attrs)
            ctx["widget"]["colors"] = [(k, label) for k, (label, _rgb) in COLORS.items()]
            ctx["widget"]["backs"] = [(k, label) for k, (label, _rgb) in BACKS.items()]
            return ctx

    return ColorNoteWidget(attrs=attrs)
