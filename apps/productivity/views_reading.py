"""The Reader's pages (a note category, one note, an exam subject — as a book) and what it saves as you read
(static/js/reader.js). The books themselves: reading.py."""
from django.contrib import messages
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from . import exam, highlights, reading, services
from .access import work_required
from .models import ExamNote, ExamSubject, HighlightReview, Note, NoteCategory, WorkSettings
from .views import render_work
from apps.core.freshness import quiet


def _texts():
    return {
        "minRead": _("≈ %(n)s min read"), "minLeft": _("%(n)s min left"), "chapterOf": _("Chapter %(n)s of %(total)s"),
        "done": _("Chapter done"), "endOf": _("End of the chapter"), "allDone": _("You've read the whole book. Well done!"), "goalMet": _("Today's reading goal reached!"),
        "saved": _("Kept"), "listen": _("Listen"), "pause": _("Pause"), "noVoice": _("This browser can't read aloud."),
        "noBangla": _("No Bangla voice in this browser, so the Bangla parts are skipped. Open Aa to see how to get one."),
        "today": _("%(n)s / %(goal)s min today"), "todayNoGoal": _("%(n)s min today"), "copied": _("Copied"),
        "focusOn": _("Focus line on: ↑ ↓ move it"), "tapAnswer": _("Think of the answer, then tap to see it"),
        "remindSet": _("Reminder set for %(time)s each day"), "remindOff": _("No reminder"), "orderSaved": _("Order saved"), "undo": _("Undo"), "notSaved": _("Not saved."),
        "markChanged": _("This text was changed somewhere else. Open it again, then highlight."), "openAgain": _("Open again"),
        "copiedAll": _("Highlights copied"),
    }


def _page(request, *, title, kind, chapters, book_id, back, back_label, subject=None, start=None, extra=None):
    user = request.user
    progress = reading.progress(user, kind, chapters, subject=subject)
    keys = {c["key"] for c in chapters}
    if start is not None and start not in keys:
        # a note asked for by its number (a link from Notes, a book's ?ch=12) that's read in parts: the part you were
        # in — else the first one not read yet
        group = [c["key"] for c in chapters if str(c.get("note", "")) == str(start)]
        start = None
        if group:
            latest = max(((progress[k]["at"], k) for k in group if k in progress), default=None)
            start = latest[1] if latest and not progress[latest[1]].get("done") else next((k for k in group if not progress.get(k, {}).get("done")), group[0])
    at = _asked_highlight(request, chapters)
    if at:
        start = at["key"]
    if start is None:                 # where you were: the chapter last read, else the first not done
        latest = max(((p["at"], k) for k, p in progress.items() if k in {c["key"] for c in chapters}), default=None)
        start = latest[1] if latest else next((c["key"] for c in chapters if not progress.get(c["key"], {}).get("done")), chapters[0]["key"])
    data = {
        "kind": kind, "book": book_id, "title": title, "chapters": chapters, "progress": progress, "start": str(start),
        "stats": reading.day_stats(user), "api": reverse("work:api_reading"), "mark": reverse("work:api_reading_mark"), "back": back, "highlights": reverse("work:highlights"),
        "review": reverse("work:exam_review", args=[subject.pk]) if subject else "",
        "canOrder": kind == "book",
        "at": at,
        **(extra or {}),
    }
    return render_work(request, "work/read.html", {"title": title, "data": data, "texts": _texts(), "back": back, "back_label": back_label})


def _asked_highlight(request, chapters):
    """?hl=3 (with ?q=12, in an exam subject): the chapter the note's — the answer's — fourth highlight is in, and which it is there."""
    n = request.GET.get("hl", "")
    if not n.isdigit():
        return None
    n, q = int(n), request.GET.get("q", "")
    for c in chapters:
        texts = [(x["id"], "\n".join(c["md"].split("\n")[x["from"]:x["to"]])) for x in c["answers"] if str(x["id"]) == q] if "answers" in c else [(0, c["md"])]
        for pk, text in texts:
            here = len(highlights.spans(text))
            if n < here:
                return {"key": c["key"], "id": pk, "n": n}
            n -= here
    return None


@work_required
def read_book(request, pk):
    """A note category as a book: its notes (and those of what's inside it) are the chapters."""
    cat = get_object_or_404(NoteCategory, pk=pk, owner=request.user)
    notes = reading.notebook_notes(request.user, cat)
    back = reverse("work:notes") + f"?category={cat.pk}"
    if not notes:
        messages.info(request, _("“%(name)s” has no notes yet — write one, then read it here as a book.") % {"name": cat.name})
        return redirect(back)
    chapters = reading.note_chapters(notes)
    asked = request.GET.get("ch", "")
    start = asked if asked in {c["key"] for c in chapters} else None
    return _page(request, title=cat.name, kind="book", chapters=chapters, book_id=cat.pk, back=back, back_label=_("Notes"), start=start,
                 extra={"edit": reverse("work:note", args=[0])[:-2]})


@work_required
def read_note(request, pk):
    """One note, read on its own (when it's in a category, that book is a tap away)."""
    note = get_object_or_404(Note, pk=pk, owner=request.user)
    cat = note.categories.order_by("pk").first()
    chapters = reading.note_chapters([note], alone=True)         # a long one: its parts are the chapters
    asked = request.GET.get("ch", "")
    start = asked if asked in {c["key"] for c in chapters} else (None if len(chapters) > 1 else str(note.pk))
    return _page(request, title=note.display_title, kind="note", chapters=chapters, book_id=None,
                 back=reverse("work:note", args=[note.pk]), back_label=_("Note"), start=start,
                 extra={"edit": reverse("work:note", args=[0])[:-2],
                        "asBook": reverse("work:read_book", args=[cat.pk]) + f"?ch={note.pk}" if cat else "", "asBookName": cat.name if cat else ""})


@work_required
def read_exam(request, pk):
    """An exam subject as a book: its chapters, each question a heading and its answer below."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    chapters = reading.exam_chapters(s)
    back = reverse("work:exam_subject", args=[s.pk])
    if not chapters:
        messages.info(request, _("Add a few questions first — then read them here like a book."))
        return redirect(back)
    asked = request.GET.get("ch")
    start = asked if asked is not None and asked in {c["key"] for c in chapters} else None
    return _page(request, title=s.name, kind="exam", chapters=chapters, book_id=s.pk, back=back, back_label=_("Exam notes"), subject=s, start=start)


@work_required
@require_POST
def reading_api(request):
    """What the Reader saves as you read: where you are in a chapter, the time read since the last report, a chapter
    finished or a line kept — or (action=order) the chapters of a note book put in a new order."""
    user, p = request.user, request.POST
    if p.get("action") == "goal":            # the daily goal (minutes) and/or the time of the reminder ("" : none)
        ws, fields = WorkSettings.for_user(user), []
        if "goal" in p:
            try:
                ws.reading_goal = max(0, min(240, int(p.get("goal", ""))))
            except ValueError:
                return JsonResponse({"ok": False}, status=400)
            fields.append("reading_goal")
        if "remind" in p:
            ws.reading_remind_at = reading.parse_time(p["remind"])
            if p["remind"].strip() and ws.reading_remind_at is None:
                return JsonResponse({"ok": False}, status=400)
            fields.append("reading_remind_at")
        if fields:
            ws.save(update_fields=fields)
        return JsonResponse({"ok": True, "stats": reading.day_stats(user)})
    if p.get("action") == "order":
        ids = [int(i) for i in p.get("ids", "").split(",") if i.strip().isdigit()]
        notes = {n.pk: n for n in Note.objects.filter(owner=user, pk__in=ids)}
        for place, pk in enumerate(ids):
            if pk in notes:
                notes[pk].book_order = place
        Note.objects.bulk_update(notes.values(), ["book_order"])
        return JsonResponse({"ok": True})
    kind = p.get("kind")
    try:
        position = float(p["position"]) if p.get("position", "") != "" else None
        add = int(p.get("seconds") or 0)
    except ValueError:
        return JsonResponse({"ok": False}, status=400)
    done = {"1": True, "0": False}.get(p.get("done", ""))
    takeaway = p.get("takeaway") if "takeaway" in p else None
    if done is None and takeaway is None:
        # only the clock and your place: no page needs rebuilding for it — or the Reader (and every other open
        # page) would reload each time you came back from another tab, after its save on the way out
        quiet(request)
    if kind == "exam":
        subject = get_object_or_404(ExamSubject, pk=p.get("book") or 0, owner=user)
        reading.log(user, subject=subject, chapter=p.get("chapter", ""), position=position, add_seconds=add, done=done, takeaway=takeaway)
    else:
        note_id, part = reading.parse_note_key(p.get("chapter"))          # "12" a note, "12.3" the third part of a long one
        note = get_object_or_404(Note, pk=note_id or 0, owner=user)
        book = NoteCategory.objects.filter(owner=user, pk=p.get("book") or 0).first() if kind == "book" else None
        reading.log(user, note=note, chapter=part, book=book, position=position, add_seconds=add, done=done, takeaway=takeaway)
    return JsonResponse({"ok": True, "stats": reading.day_stats(user)})


@work_required
@require_POST
def reading_mark(request):
    """A highlight made (or changed, or taken off) in the Reader, written into the note or the answer it's in:
    `was` → `now`, a part of its text, which may differ in highlights and in nothing else."""
    p = request.POST
    was, now = services.one_line_end(p.get("was", "")), services.one_line_end(p.get("now", ""))
    if not was.strip() or highlights.bare(was) != highlights.bare(now):
        return JsonResponse({"ok": False, "error": _("Not allowed.")}, status=400)
    line = int(p["line"]) if p.get("line", "").isdigit() else None
    if p.get("kind") == "exam":
        row = get_object_or_404(ExamNote, pk=p.get("id") or 0, owner=request.user)
        field, keep, most = "answer", exam.remember, exam.MAX_ANSWER
    else:
        row = get_object_or_404(Note, pk=p.get("id") or 0, owner=request.user)
        field, keep, most = "body", services.remember_note, None
    text = highlights.written(services.one_line_end(getattr(row, field)), was, now, line)
    if text is None or (most and len(text) > most):
        return JsonResponse({"ok": False, "gone": True, "error": _("This text was changed somewhere else. Open it again, then highlight.")}, status=409)
    if was != now:
        keep(row)                                       # what it said before, in its History
        setattr(row, field, text)
        row.save(update_fields=[field, "updated_at"])
    return JsonResponse({"ok": True})


@work_required
@require_GET
def highlights_view(request):
    """Every highlight of your notes and exam answers in one place, to read again; each opens where it is."""
    q, color, kind = _asked(request)
    groups = highlights.everything(request.user, q, color, kind)
    total, shown = sum(len(g["rows"]) for g in groups), 0
    page = []
    for g in groups:                                    # (the newest SHOW_MOST; a search finds the others)
        if shown >= SHOW_MOST:
            break
        g["rows"] = g["rows"][:SHOW_MOST - shown]
        shown += len(g["rows"])
        page.append(g)
    revise = None if q or color or kind else highlights.revision(request.user)
    names = dict(zip(highlights.COLORS, (_("Yellow"), _("Green"), _("Blue"), _("Pink"), _("Purple"))))
    query = request.GET.copy()
    query.pop("color", None)
    return render_work(request, "work/highlights.html", {
        "groups": page, "total": total, "more": total - shown, "q": q, "color": color, "kind": kind, "names": names.items(), "filtered": bool(q or color or kind),
        "hl_text": _hl_texts(), "goals": sorted({0, 3, 5, 10, 15, 20, revise["goal"]}) if revise else (), "revise": revise, "today": None if revise is None or revise["goal"] else highlights.of_the_day(request.user, groups), "query": query.urlencode(), "asked": request.GET.urlencode(),
    })


SHOW_MOST = 300


def _hl_texts():
    return {"api": reverse("work:api_highlight"), "notSaved": _("Not saved."), "thought": _("Your thought"), "noVoice": _("This browser can't read aloud."),
            "noBangla": _("No Bangla voice in this browser, so the Bangla parts are skipped. Open Aa in the Reader to see how to get one."),
            "backOn": _("Comes back on %(day)s"), "backSoon": _("You'll see it again on %(day)s"), "leftOut": _("Left out: it stays highlighted"), "undo": _("Undo")}


@work_required
@require_GET
def highlights_revise(request):
    """Today's highlights to read again, one at a time (highlights.revision). ?more=1: some beyond today's."""
    asked = highlights.revision(request.user, more=MORE if request.GET.get("more") else 0)
    rows = [{k: r.get(k, "") for k in ("kind", "id", "n", "key", "md", "text", "color", "under", "question", "note", "title", "icon", "url", "is_new")} for r in asked["rows"]]
    return render_work(request, "work/highlights_revise.html", {
        "asked": asked, "hl_text": _hl_texts(), "beyond": asked["waiting"] - len(rows),
        "data": {"rows": rows, "api": reverse("work:api_highlight"), "back": reverse("work:highlights"), "done": asked["done"], "goal": asked["goal"]},
    })


MORE = 5


@work_required
@require_POST
def highlight_api(request):
    """One highlight, wherever it's shown outside its text: your thought on it (think), or an answer while revising (got, again, out, back) —
    and how many come a day (goal), or all those left out put back (all_back)."""
    p, user, action = request.POST, request.user, request.POST.get("action")
    if action == "goal":
        try:
            goal = max(0, min(50, int(p.get("goal", ""))))
        except ValueError:
            return JsonResponse({"ok": False}, status=400)
        ws = WorkSettings.for_user(user)
        ws.highlights_a_day = goal
        ws.save(update_fields=["highlights_a_day"])
        return JsonResponse({"ok": True, "goal": goal})
    if action == "all_back":
        n = HighlightReview.objects.filter(owner=user, is_left_out=True).update(is_left_out=False, due_on=timezone.localdate(), before={})
        return JsonResponse({"ok": True, "n": n})
    pk = p.get("id") if (p.get("id") or "").isdigit() else 0
    is_exam = p.get("kind") == "exam"
    row = get_object_or_404(ExamNote if is_exam else Note, pk=pk, owner=user)
    if action == "think":
        field, keep, most = ("answer", exam.remember, exam.MAX_ANSWER) if is_exam else ("body", services.remember_note, None)
        was = services.one_line_end(getattr(row, field))
        text = highlights.with_thought(was, int(p["n"]) if (p.get("n") or "").isdigit() else 0, p.get("words", ""), p.get("note", ""))
        if text is None or (most and len(text) > most):
            return JsonResponse({"ok": False, "gone": True, "error": _("This highlight was changed somewhere else. Open the page again.")}, status=409)
        if text != was:
            keep(row)
            setattr(row, field, text)
            row.save(update_fields=[field, "updated_at"])
        return JsonResponse({"ok": True, "note": highlights.tidy_thought(p.get("note", ""))})
    key = (p.get("key") or "")[:32]
    if action in ("got", "again", "out") and key:
        r = highlights.looked(user, row, key, action)
        return JsonResponse({"ok": True, "days": r.interval, "back": date_format(r.due_on, "j M") if action != "out" else ""})
    if action == "back" and key:
        return JsonResponse({"ok": highlights.look_back(user, row, key)})
    return JsonResponse({"ok": False, "error": "action"}, status=400)


def _asked(request):
    color, kind = request.GET.get("color", ""), request.GET.get("kind", "")
    return request.GET.get("q", "").strip()[:100], color if color in highlights.COLORS else "", kind if kind in ("note", "exam") else ""


@work_required
@require_GET
def highlights_export(request):
    """The highlights (those asked for) as a Markdown file."""
    resp = HttpResponse(highlights.as_markdown(highlights.everything(request.user, *_asked(request))), content_type="text/markdown; charset=utf-8")
    resp["Content-Disposition"] = content_disposition_header(True, _("My highlights") + ".md")
    return resp


@work_required
@require_GET
def reading_nudge(request):
    """For the reminder (static/js/work.js, at the time set): nothing when today's goal is reached already, else
    how far today is and the book to go on with."""
    stats = reading.day_stats(request.user)
    if stats["reached"] and stats["goal"]:
        return JsonResponse({"ok": True, "due": False})
    book = reading.keep_going(request.user)
    return JsonResponse({"ok": True, "due": True, "today": stats["today"], "goal": stats["goal"], "streak": stats["streak"],
                         "title": book["title"] if book else "", "chapter": book["chapter"] if book else "",
                         "url": book["url"] if book else reverse("work:notes")})
