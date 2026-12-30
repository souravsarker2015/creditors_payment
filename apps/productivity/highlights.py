"""Highlights: ==words== (or =={green}words==) marked while reading or writing a note or an exam answer.

They live in the Markdown itself, so a note is whole wherever it goes (backup, export, Obsidian) — and so does your own thought on
one, right after it: ==words=={>>why this matters<<}. Here: finding them
(the same way static/js/work.js does — hlMask, hlSpans), a highlight made in the Reader written into the note or the
answer, and all of them in one place to read again (Work → Highlights).
"""
import hashlib
import random
import re
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from apps.core.dates import parse_date, parse_datetime

from .exam import STEPS
from .models import THOUGHT, ExamNote, HighlightReview, Note, WorkSettings, plain_line
from .reading import once_for

COLORS = ("yellow", "green", "blue", "pink", "purple")
_COLOR = "|".join(COLORS)
MARK = re.compile(r"==(?:\{(" + _COLOR + r")\})?(?=[^\s=])((?:[^=\n]|=(?!=))+?)(?<=\S)==(\{>>[^\n]*?<<\})?")
_CODE = re.compile(r"(```.*?(?:```|\Z)|~~~.*?(?:~~~|\Z)|`[^`\n]+`)", re.S)
_COVER = "\ue000"
# a == in a formula, a picture, a tag or an address starts and ends nothing
_MATHS = re.compile(r"\$\$[^$]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|(?<![\\$A-Za-z0-9_])\$(?!\s)[^\n$]+?(?<!\s)\$(?![A-Za-z0-9_])")
_TAGS = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)|\[\[[^\[\]|\n]*\||</?[a-zA-Z][^>\n]*>|(?<=\])\([^)\n]*\)")
_ADDRESS = re.compile(r"https?://[^\s<>()\]]+?(?===(?:[\s.,;:!?)|\]{]|\Z)|[\s<>()\]]|\Z)")


def _cover(m):
    return _COVER * len(m.group())


def _mask(text):
    """The text, as long, with what can't hold a highlight's marks covered: code, formulas, addresses, tags."""
    out = []
    if "{>>" in text:                                        # a thought first: a $, a ` or a < in it starts nothing outside it
        text = THOUGHT.sub(lambda m: "{>>" + _COVER * (len(m.group()) - 6) + "<<}", text)
    for i, part in enumerate(_CODE.split(text)):
        if i % 2:
            out.append(_COVER * len(part) if part[0] == "`" and part[1:2] != "`" else "\n" * len(part))
        else:
            out.append(_ADDRESS.sub(_cover, _TAGS.sub(_cover, _MATHS.sub(_cover, part))))
    return "".join(out)


def spans(text):
    """The highlights in a Markdown text, in order: [(start, end, words from, words to, colour, your thought on it)]."""
    text = text or ""
    if "==" not in text:
        return []
    return [(m.start(), m.end(), m.start(2), m.end(2), m.group(1) or "yellow", text[m.start(3) + 3:m.end(3) - 3].strip() if m.group(3) else "")
            for m in MARK.finditer(_mask(text))]


def bare(text):
    """The text with its highlights (and the thoughts on them) taken off."""
    for s, e, a, z, _color, _thought in reversed(spans(text)):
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


MAX_THOUGHT = 500


def tidy_thought(text):
    """A thought as it can be kept: one line, and nothing in it that would end it early or cut a table's row (as hlTidy in work.js)."""
    text = " ".join((text or "").split()).replace("<<}", "‹‹}").replace("|", "｜")
    return text[:MAX_THOUGHT].strip()


def with_thought(text, n, words, thought):
    """`text` with your thought on its n-th highlight, `words` (none: taken off). None: that highlight isn't there any more."""
    found = spans(text)
    at = n if n < len(found) and key_of(text[found[n][2]:found[n][3]]) == key_of(words) else \
        next((i for i, x in enumerate(found) if key_of(text[x[2]:x[3]]) == key_of(words)), None)
    if at is None:
        return None
    _s, e, _a, z, _color, _was = found[at]
    thought = tidy_thought(thought)
    return text[:z + 2] + (f"{{>>{thought}<<}}" if thought else "") + text[e:]


def key_of(md):
    """What a highlight is known by for revising it: its words, however they're marked, spaced or capitalised."""
    return hashlib.blake2b(" ".join(plain_line(md).casefold().split()).encode("utf-8", "surrogatepass"), digest_size=12).hexdigest()


# ── All of them, to read again ───────────────────────────────────────────────
_HEAD = re.compile(r"(?m)^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")


def _found(text):
    """[(which, words, Markdown, colour, heading over it, thought, key)] of a text."""
    heads = [(m.start(), plain_line(m.group(1))) for m in _HEAD.finditer(text)]
    out = []
    for n, (s, _e, a, z, color, thought) in enumerate(spans(text)):
        words = plain_line(text[a:z])
        if words:
            out.append((n, words, text[a:z], color, next((h for at, h in reversed(heads) if at < s), ""), thought, key_of(text[a:z])))
    return out


def _rows(text, url, title="", **where):
    # (worked out once for a text: Today asks how many are waiting each time it's opened, and notes hardly ever change)
    return [{"n": n, "text": words, "md": md, "color": color, "under": "" if under == title else under, "url": f"{url}hl={n}", "note": thought, "key": key, **where}
            for n, words, md, color, under, thought, key in once_for("highlights", text, lambda: _found(text))]


def everything(user, q="", color="", kind=""):
    """Every highlight, by note and by exam subject, the ones changed last first:
    [{kind, title, icon, url, rows: [{text, color, under, url, question}]}]."""
    groups = []
    if kind != "exam":
        for note in Note.objects.filter(owner=user, is_archived=False, is_template=False, body__contains="==").only("title", "icon", "body", "updated_at"):
            rows = _rows(note.body.replace("\r\n", "\n"), reverse("work:read_note", args=[note.pk]) + "?", note.display_title, kind="note", id=note.pk)
            groups.append({"kind": "note", "title": note.display_title, "icon": note.icon, "url": reverse("work:note", args=[note.pk]), "rows": rows, "at": note.updated_at})
    if kind != "note":
        by = {}
        for x in ExamNote.objects.filter(owner=user, answer__contains="==").select_related("subject").order_by("subject_id", "order", "pk"):
            g = by.setdefault(x.subject_id, {"kind": "exam", "title": x.subject.name, "icon": "", "url": reverse("work:exam_subject", args=[x.subject_id]), "rows": [], "at": x.updated_at})
            g["at"] = max(g["at"], x.updated_at)
            question = plain_line(x.question.strip().split("\n")[0])
            for row in _rows(x.answer.replace("\r\n", "\n"), reverse("work:read_exam", args=[x.subject_id]) + f"?q={x.pk}&", question, kind="exam", id=x.pk):
                g["rows"].append(dict(row, question=question))
        groups += by.values()
    want = q.casefold().split()
    for g in groups:
        g["rows"] = [r for r in g["rows"] if (not color or r["color"] == color) and
                     all(w in " ".join((r["text"], g["title"], r["under"], r.get("question", ""), r["note"])).casefold() for w in want)]
    return sorted((g for g in groups if g["rows"]), key=lambda g: g["at"], reverse=True)


def of_the_day(user, groups, today=None):
    """One highlight to remember today: the same all day, another tomorrow."""
    rows = [dict(r, title=g["title"], icon=g["icon"]) for g in groups for r in g["rows"] if len(r["text"]) > 12]
    if not rows:
        return None
    rows.sort(key=lambda r: r["url"])
    return random.Random(f"{user.pk}:{today or timezone.localdate()}").choice(rows)


# ── A few to revise each day: what was marked comes back before it's forgotten, later each time you still know it ──
def revision(user, today=None, more=0):
    """Today's highlights to read again: {rows, done (looked at today), goal, waiting (how many could still come), left_out}. The ones whose
    day has come first, then some never looked at — a mix of all your notes, the same all day. more: that many beyond today's."""
    today = today or timezone.localdate()
    goal = WorkSettings.for_user(user).highlights_a_day
    states = {("exam", r.answer_id, r.key) if r.answer_id else ("note", r.note_id, r.key): r for r in HighlightReview.objects.filter(owner=user)}
    done = sum(1 for r in states.values() if timezone.localdate(r.seen_at) == today)
    out = {"rows": [], "done": done, "goal": goal, "waiting": 0, "left_out": sum(1 for r in states.values() if r.is_left_out)}
    due, new, seen = [], [], set()
    for g in everything(user):
        for r in g["rows"]:
            key = (r["kind"], r["id"], r["key"])
            if key in seen:                               # (the same words marked twice in one text are one thing to remember)
                continue
            seen.add(key)
            state = states.get(key)
            row = dict(r, title=g["title"], icon=g["icon"], is_new=state is None)
            if state is None:
                new.append((hashlib.blake2b(f"{today}{key}".encode(), digest_size=8).digest(), row))
            elif not state.is_left_out and state.due_on <= today:
                due.append((state.due_on, state.pk, row))
    due.sort(key=lambda x: x[:2])
    new.sort(key=lambda x: x[0])
    every = [x[-1] for x in due] + [x[-1] for x in new]
    out["waiting"] = len(every)
    out["rows"] = every[:max(0, goal - done) + more]
    return out


def looked(user, row, key, how, today=None):
    """A highlight looked at (row: its note or answer): "got" (it comes back later each time), "again" (tomorrow) or "out" (not to be
    revised). Returns its HighlightReview."""
    today = today or timezone.localdate()
    where = {"answer": row} if isinstance(row, ExamNote) else {"note": row}
    r = HighlightReview.objects.filter(owner=user, key=key, **where).first()
    before = {"interval": r.interval, "due_on": r.due_on.isoformat(), "seen_at": r.seen_at.isoformat(), "is_left_out": r.is_left_out} if r else {}
    r = r or HighlightReview(owner=user, key=key, **where)
    r.before, r.seen_at, r.is_left_out = before, timezone.now(), how == "out"
    if how == "got":
        r.interval = next((s for s in STEPS if s > max(1, r.interval)), STEPS[-1])        # (3 days at least: "again" is tomorrow)
    elif how == "again":
        r.interval = 0
    r.due_on = today + timedelta(days=max(1, r.interval))
    r.save()
    return r


def look_back(user, row, key):
    """The last answer taken back: as it was before it."""
    where = {"answer": row} if isinstance(row, ExamNote) else {"note": row}
    r = HighlightReview.objects.filter(owner=user, key=key, **where).first()
    if r is None:
        return False
    if not r.before:
        r.delete()
        return True
    was, r.before = r.before, {}
    r.interval, r.due_on, r.seen_at, r.is_left_out = was["interval"], parse_date(was["due_on"]), parse_datetime(was["seen_at"]), was["is_left_out"]
    r.save()
    return True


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
            out.append(f"- {r['md']}" + (f" — *{r['under']}*" if r["under"] else "") + (f"\n  - 💭 {r['note']}" if r["note"] else ""))
        out.append("")
    return "\n".join(out).strip() + "\n"
