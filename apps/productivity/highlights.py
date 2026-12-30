"""Highlights: ==words== (or =={green}words==) marked while reading or writing a note or an exam answer.

They live in the Markdown itself, so a note is whole wherever it goes (backup, export, Obsidian). Here: finding them
(the same way static/js/work.js does — hlMask, hlSpans), a highlight made in the Reader written into the note or the
answer, and all of them in one place to read again (Work → Highlights).
"""
import random
import re

from django.urls import reverse
from django.utils import timezone

from .models import ExamNote, Note, plain_line

COLORS = ("yellow", "green", "blue", "pink", "purple")
_COLOR = "|".join(COLORS)
MARK = re.compile(r"==(?:\{(" + _COLOR + r")\})?(?=[^\s=])((?:[^=\n]|=(?!=))+?)(?<=\S)==")
_CODE = re.compile(r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]+`)", re.S)
_COVER = "\ue000"
# a == in a formula, a picture, a tag or an address starts and ends nothing
_MATHS = re.compile(r"\$\$[^$]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$\w])\$(?!\s)[^\n$]+?(?<!\s)\$(?!\w)")
_TAGS = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)|\[\[[^\[\]|\n]*\||</?[a-zA-Z][^>\n]*>|(?<=\])\([^)\n]*\)")
_ADDRESS = re.compile(r"https?://[^\s<>()\]]+?(?===(?:[\s.,;:!?)|\]]|\Z)|[\s<>()\]]|\Z)")


def _cover(m):
    return _COVER * len(m.group())


def _mask(text):
    """The text, as long, with what can't hold a highlight's marks covered: code, formulas, addresses, tags."""
    out = []
    for i, part in enumerate(_CODE.split(text)):
        if i % 2:
            out.append(_COVER * len(part) if part[0] == "`" and part[1:2] != "`" else "\n" * len(part))
        else:
            out.append(_ADDRESS.sub(_cover, _TAGS.sub(_cover, _MATHS.sub(_cover, part))))
    return "".join(out)


def spans(text):
    """The highlights in a Markdown text, in order: [(start, end, words from, words to, colour)]."""
    text = text or ""
    if "==" not in text:
        return []
    return [(m.start(), m.end(), m.start(2), m.end(2), m.group(1) or "yellow") for m in MARK.finditer(_mask(text))]


def bare(text):
    """The text with its highlights taken off."""
    for s, e, a, z, _color in reversed(spans(text)):
        text = text[:s] + text[a:z] + text[e:]
    return text


def written(text, was, now, line=None):
    """`text` with the part `was` turned into `now` (the same words, highlighted another way) — the one nearest to `line`
    when it's there more than once. None: it isn't there any more (changed somewhere else)."""
    places, at = [], text.find(was)
    while at >= 0:
        places.append(at)
        at = text.find(was, at + 1)
    if not places:
        return None
    if len(places) > 1 and line is not None:
        places.sort(key=lambda p: abs(text.count("\n", 0, p) - line))
    return text[:places[0]] + now + text[places[0] + len(was):]


# ── All of them, to read again ───────────────────────────────────────────────
_HEAD = re.compile(r"(?m)^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def _rows(text, url, title=""):
    heads = [(m.start(), plain_line(m.group(1))) for m in _HEAD.finditer(text)]
    out = []
    for n, (s, _e, a, z, color) in enumerate(spans(text)):
        words = plain_line(text[a:z])
        if words:
            under = next((h for at, h in reversed(heads) if at < s), "")
            out.append({"n": n, "text": words, "md": text[a:z], "color": color, "under": "" if under == title else under, "url": f"{url}hl={n}"})
    return out


def everything(user, q="", color="", kind=""):
    """Every highlight, by note and by exam subject, the ones changed last first:
    [{kind, title, icon, url, rows: [{text, color, under, url, question}]}]."""
    groups = []
    if kind != "exam":
        for note in Note.objects.filter(owner=user, is_archived=False, is_template=False, body__contains="==").only("title", "icon", "body", "updated_at"):
            rows = _rows(note.body.replace("\r\n", "\n"), reverse("work:read_note", args=[note.pk]) + "?", note.display_title)
            groups.append({"kind": "note", "title": note.display_title, "icon": note.icon, "url": reverse("work:note", args=[note.pk]), "rows": rows, "at": note.updated_at})
    if kind != "note":
        by = {}
        for x in ExamNote.objects.filter(owner=user, answer__contains="==").select_related("subject").order_by("subject_id", "order", "pk"):
            g = by.setdefault(x.subject_id, {"kind": "exam", "title": x.subject.name, "icon": "", "url": reverse("work:exam_subject", args=[x.subject_id]), "rows": [], "at": x.updated_at})
            g["at"] = max(g["at"], x.updated_at)
            question = plain_line(x.question.strip().split("\n")[0])
            for row in _rows(x.answer.replace("\r\n", "\n"), reverse("work:read_exam", args=[x.subject_id]) + f"?q={x.pk}&", question):
                g["rows"].append(dict(row, question=question))
        groups += by.values()
    want = q.casefold().split()
    for g in groups:
        g["rows"] = [r for r in g["rows"] if (not color or r["color"] == color) and
                     all(w in " ".join((r["text"], g["title"], r["under"], r.get("question", ""))).casefold() for w in want)]
    return sorted((g for g in groups if g["rows"]), key=lambda g: g["at"], reverse=True)


def of_the_day(user, groups, today=None):
    """One highlight to remember today: the same all day, another tomorrow."""
    rows = [dict(r, title=g["title"], icon=g["icon"]) for g in groups for r in g["rows"] if len(r["text"]) > 12]
    if not rows:
        return None
    rows.sort(key=lambda r: r["url"])
    return random.Random(f"{user.pk}:{today or timezone.localdate()}").choice(rows)


def as_markdown(groups):
    """The highlights as a Markdown file: a heading for each note or subject, a line for each highlight."""
    out = []
    for g in groups:
        out.append(f"## {g['title']}\n")
        question = None
        for r in g["rows"]:
            if r.get("question") and r["question"] != question:
                question = r["question"]
                out.append(f"\n**{question}**\n")
            out.append(f"- {r['md']}" + (f" — *{r['under']}*" if r["under"] else ""))
        out.append("")
    return "\n".join(out).strip() + "\n"
