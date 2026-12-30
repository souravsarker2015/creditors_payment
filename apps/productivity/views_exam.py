"""Exam notes pages (see exam.py): the subjects, a subject's questions and
answers (added, pasted, edited and deleted in place), flipping through them,
and the text download."""
import json
from datetime import timedelta

from django.contrib import messages
from django.db.models import Count, Max, Q, prefetch_related_objects
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone
from apps.core.dates import parse_date
from django.utils.formats import date_format
from django.utils.http import content_disposition_header
from django.utils.translation import gettext as _, ngettext, pgettext
from django.views.decorators.http import require_GET, require_POST

from apps.trash.services import trash

from . import exam, reading, services
from .access import work_required
from .forms import ExamSubjectForm
from .models import Color, ExamCategory, ExamNote, ExamSubject
from .views import render_work

WHICH = ("plan", "today", "due", "unknown", "all", "starred", "missed")      # plan: today's share before the exam; today: to learn, and the ones due again


def _texts():
    return {
        "notSaved": _("Not saved — check your connection."), "writeFirst": _("Write the question first."), "added": _("Added"),
        "deleted": _("Question deleted"), "noAnswer": _("No answer written yet."),
        "pasteFirst": _("Paste some questions first."), "resetAsk": _("Mark every question as not known yet?"),
        "leftOne": _("1 question left"), "left": _("%(n)s questions left"),
        "countOne": ngettext("%(counter)s question", "%(counter)s questions", 1), "count": ngettext("%(counter)s question", "%(counter)s questions", 2),
        "copied": _("Copied — paste it into ChatGPT or Claude."), "moved": _("Moved to %(name)s"), "noChapter": _("No chapter"),
        "renameAsk": _("New name for this chapter (empty: no chapter):"), "saved": pgettext("state", "Saved"),
        "found": _("%(n)s new questions found"), "picked": _("%(n)s picked"),
        "showMore": _("Show all"), "showLess": _("Show less"), "flipThese": _("Flip through these"),
        "important": _("Important"), "others": _("Others"),
        "bulkDeleteAsk": _("Delete the picked questions? You can bring them back from Recently deleted."),
        "notHere": _("This subject isn't on this device yet. Open it once with a connection."),
        "deletedMany": _("%(n)s questions deleted"),
        "subjectsAsk": _("Delete the %(n)s picked subjects with all their questions? You can bring them back from Recently deleted."),
        "subjectsDeleted": _("%(n)s subjects deleted"), "undo": _("Undo"), "chapterAsk": _("Chapter for the picked questions (empty: no chapter):"),
        "sectionAsk": _("Section for the picked questions — a part of their chapter (empty: no section):"),
        "leave": _("You have changes that aren't saved yet. Leave anyway?"), "draftBack": _("Your unsaved question is back."),
        "conflict": _("This question was changed somewhere else too. That text is kept in History."),
        "catDeleteAsk": _("Delete “%(name)s” and everything inside it? The questions stay. You can bring it back from Recently deleted."),
        "catDeleted": _("Category deleted"), "catOffline": _("Adding or changing a category needs a connection."),
        "catAll": _("All categories"), "catNone": _("No category"), "catAdded": _("Added to categories"),
        "restoreAsk": _("Bring back this version? What's there now is kept as a version too."),
        "allKnown": _("You know them all — keep them fresh with a quick review."),
    }


def _ai_prompt(subject):
    return _("Make revision notes for my exam on %(subject)s: the 20 most important questions, each with a clear, complete answer.\n\n"
             "Write them in Markdown, exactly like this:\n\n"
             "# Chapter name\n"
             "## The question?\n"
             "The answer — short paragraphs, lists, tables, code or formulas where they help.\n\n"
             "Use # only for chapters and ## only for questions. Write formulas as $…$.") % {"subject": subject.name}


def _subjects(user):
    return ExamSubject.objects.filter(owner=user).annotate(
        n=Count("notes"), known=Count("notes", filter=Q(notes__is_known=True)), missed=Count("notes", filter=Q(notes__misses__gt=0)),
        due=Count("notes", filter=Q(notes__is_known=True, notes__due_on__lte=timezone.localdate())),
        revised=Max("notes__reviewed_at"))


def _notes(s):
    return [exam.as_json(n, i) for i, n in enumerate(exam.ordered(s.notes.prefetch_related("categories")), 1)]


def _chapters(notes):
    return list(dict.fromkeys(n["chapter"] for n in notes if n["chapter"]))


@work_required
def exam_home_view(request):
    """Every subject, soonest exam first, and a search through all the questions."""
    if request.method == "POST" and request.POST.get("action") == "delete_many":      # subjects picked on this page, with their questions
        ids = [int(i) for i in (request.POST.get("ids") or "").split(",") if i.strip().isdigit()]
        undo = []
        for subject in ExamSubject.objects.filter(owner=request.user, pk__in=ids):
            n = subject.notes.count()
            item = trash(request.user, subject, _("Subject: %(name)s (%(n)s questions)") % {"name": subject.name, "n": n}, reverse("work:exam"))
            undo.append(reverse("trash_restore", args=[item.pk]))
        return JsonResponse({"ok": True, "count": len(undo), "undo": undo})
    form = ExamSubjectForm(request.POST or None, owner=request.user)
    if request.method == "POST" and form.is_valid():
        s = form.save(commit=False)
        s.owner = request.user
        s.save()
        return redirect("work:exam_subject", pk=s.pk)
    subjects = sorted(_subjects(request.user), key=lambda s: (s.exam_date is None or s.days_left < 0, s.exam_date or s.created_at.date(), s.name.lower()))
    for s in subjects:
        s.plan = exam.plan(s) if s.n and s.exam_date and s.days_left > 0 else None
        s.today = s.plan["today"] if s.plan else s.n - s.known + s.due          # what a review today goes through: its share, or all there is to learn and due again
    q = (request.GET.get("q") or "").strip()
    tree, totals = exam.category_tree(request.user), exam.category_totals(request.user)
    current = next((c for c in tree if str(c["id"]) == request.GET.get("category")), None)
    found = []
    if q or current:
        mine = exam.in_category(ExamNote.objects.filter(owner=request.user), request.user, current["id"] if current else None)
        found = list(exam.matching(mine, q).select_related("subject")[:100])
        for n in found:
            n.snippet = exam.plain(n.answer)
    return render_work(request, "work/exam/home.html", {
        "exam_text": _texts(), "subjects": subjects, "continue_reading": reading.keep_going(request.user, "exam"), "form": form, "q": q, "found": found, "total": sum(s.n for s in subjects), "current": current,
        "branches": [dict(c, n=totals[c["id"]]) for c in tree if c["id"] in totals and c["parent"] == (current["id"] if current else None)],
    })


@work_required
def exam_subject_view(request, pk):
    """A subject's questions, numbered in order, chapter by chapter. Edit the subject here too."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    form = ExamSubjectForm(request.POST or None, instance=s, owner=request.user)
    if request.method == "POST":
        if request.POST.get("action") == "delete":
            n = s.notes.count()
            trash(request.user, s, _("Subject: %(name)s (%(n)s questions)") % {"name": s.name, "n": n}, reverse("work:exam"))
            messages.success(request, _("Subject deleted with its questions. You can bring it back from Recently deleted."))
            return redirect("work:exam")
        if form.is_valid():
            form.save()
            messages.success(request, _("Subject saved."))
            return redirect("work:exam_subject", pk=s.pk)
    return render_work(request, "work/exam/subject.html", {
        "s": s, "form": form, "n": s.notes.count(), "prompt": _ai_prompt(s), "colors": Color.choices,
        "data": _board_data(request, s), "exam_text": _texts(), "plan": exam.plan(s),
    })


@work_required
def exam_plan_view(request, pk):
    """The countdown to a subject's exam: today's share, and what each day until then holds. The exam's date is set here too."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    if request.method == "POST":
        raw = (request.POST.get("exam_date") or "").strip()
        day = parse_date(raw)
        if raw and day is None:
            messages.error(request, _("Pick a date."))
        else:
            s.exam_date = day
            s.save(update_fields=["exam_date", "updated_at"])
            messages.success(request, _("The exam is on %(day)s. The questions are shared out over the days left.") % {"day": date_format(day, "j F")} if day and day > timezone.localdate()
                             else _("Exam date saved."))
        return redirect("work:exam_plan", pk=s.pk)
    return render_work(request, "work/exam/plan.html", {"s": s, "plan": exam.plan(s), "n": s.notes.count()})


def _board_data(request, s):
    """What the board and the overview start with; the questions themselves come a page at a time (notes_api)."""
    return {"api": reverse("work:api_exam_subject", args=[s.pk]), "noteBase": reverse("work:api_exam_note", args=[0])[:-2],
            "notes": reverse("work:api_exam_notes", args=[s.pk]), "fileText": reverse("work:api_exam_file"), "review": reverse("work:exam_review", args=[s.pk]),
            "overview": reverse("work:exam_overview", args=[s.pk]), "back": reverse("work:exam_subject", args=[s.pk]),
            "subject": s.pk, "daysLeft": s.days_left, **exam.counts(s), "categories": exam.category_tree(request.user),
            "categoriesUrl": reverse("work:api_exam_categories"),
            "subjects": [{"id": x.pk, "name": x.name} for x in ExamSubject.objects.filter(owner=request.user)]}


@work_required
def notes_api(request, pk):
    """A page of a subject's questions (30), filtered and searched on the server:
    ?show=all|unknown|missed|starred &chapter= &q= &sort=order|new &pinned=1 &page=N
    — or ?id=N: that one question (opened from search, wherever it is in the list)."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    if request.GET.get("id", "").isdigit():
        one = get_object_or_404(ExamNote, pk=request.GET["id"], subject=s)
        return JsonResponse({"ok": True, "notes": [exam.as_json(one, exam.numbers(s).get(one.pk))], "next": None})
    show = request.GET.get("show") if request.GET.get("show") in exam.SHOWS else "all"
    chapter = request.GET["chapter"] if "chapter" in request.GET else None
    qs = exam.filtered(s, show, chapter, request.GET.get("q", ""), exam.asked_category(request.GET.get("category"))).prefetch_related("categories")
    if request.GET.get("sort") == "new":
        qs = qs.order_by("-created_at", "-pk")
    else:
        qs = exam.in_order(qs, s)
        if request.GET.get("pinned") == "1":            # the board: important ones first, as Keep's pinned notes
            qs = qs.order_by("-is_starred", "chapter_rank", "order", "pk")
    try:
        page = min(max(1, int(request.GET.get("page") or 1)), 10 ** 6)
    except ValueError:
        page = 1
    rows = list(qs[(page - 1) * exam.PAGE: page * exam.PAGE + 1])
    more = len(rows) > exam.PAGE
    number = exam.numbers(s)
    out = {"ok": True, "notes": [exam.as_json(n, number.get(n.pk)) for n in rows[:exam.PAGE]], "next": page + 1 if more else None}
    if page == 1:
        out["total"] = qs.count()
        out.update(exam.counts(s))
    return JsonResponse(out)


@work_required
def exam_overview_view(request, pk):
    """Every question and answer of a subject on one page, chapter by chapter —
    to read through quickly before the exam or interview (on a phone too)."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    return render_work(request, "work/exam/overview.html", {"s": s, "n": s.notes.count(), "exam_text": _texts(), "data": _board_data(request, s)})


@work_required
def exam_review_view(request, pk):
    """Flip through the questions one at a time: think of the answer, show it, say whether you knew it."""
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    notes = _notes(s)
    q = (request.GET.get("q") or "").strip()
    if q or request.GET.get("nochapter") == "1":      # "Flip through these" from the overview: what it was showing
        found = set(exam.matching(s.notes.all(), q).values_list("pk", flat=True))
        notes = [n for n in notes if n["id"] in found and (n["chapter"] == "" or request.GET.get("nochapter") != "1")]
    category = exam.asked_category(request.GET.get("category"))
    if category is not None:                          # a category picked on the board: those questions, what's under it too
        found = set(exam.in_category(s.notes.all(), request.user, category).values_list("pk", flat=True))
        notes = [n for n in notes if n["id"] in found]
    which = request.GET.get("which") if request.GET.get("which") in WHICH else "today"
    share = exam.plan(s) if which == "plan" or s.exam_date else None
    if which == "plan" and not (share and share["ids"]):
        which = "today"                       # no exam ahead, or today's share is done: what's left to learn
    if which in ("today", "unknown") and notes and not any(not n["known"] or (which == "today" and n["due"]) for n in notes):
        which = "all"                         # nothing left for today: the whole subject
    chapters = _chapters(notes)
    chapter = request.GET.get("chapter", "")
    return render_work(request, "work/exam/review.html", {
        "s": s, "n": len(notes), "exam_text": _texts(), "plan": share,
        "data": {"notes": notes, "noteBase": reverse("work:api_exam_note", args=[0])[:-2], "which": which, "plan": share["ids"] if share else [], "chapters": chapters,
                 "chapter": chapter if chapter in chapters else "", "shuffle": request.GET.get("shuffle") == "1", "test": request.GET.get("test") == "1",
                 "back": reverse("work:exam_subject", args=[s.pk])},
    })


@work_required
def exam_export_view(request, pk):
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    resp = HttpResponse(services.image_links(exam.as_text(s, s.notes.all()), request.build_absolute_uri(reverse("work:notes").rsplit("notes/", 1)[0] + "images/")), content_type="text/plain; charset=utf-8")
    resp["Content-Disposition"] = content_disposition_header(True, f"{s.name.strip()[:60] or 'exam-notes'}.txt".replace("/", "-"))
    return resp


# ── In-page changes (Work.api) ───────────────────────────────────────────
@work_required
@require_POST
def file_text_api(request):
    """An Excel file picked under "Paste a list": its questions as text for the box, to look over before they're added. Nothing is saved."""
    from apps.core import sheets

    f = request.FILES.get("file")
    if f is None or f.size > 2 * 1024 * 1024:
        return JsonResponse({"ok": False, "error": _("That file is too big (over 2 MB).")}, status=400)
    try:
        data = f.read()
        text = exam.from_sheet(data) if sheets.is_xlsx(data) else ""
    except sheets.Unreadable:
        return JsonResponse({"ok": False, "error": _("That Excel file couldn't be opened.")}, status=400)
    if not text:
        return JsonResponse({"ok": False, "error": _("No questions found in it. Put the questions in the first column and the answers in the second.")}, status=400)
    return JsonResponse({"ok": True, "text": text})


def _chapter_of(request):
    return (request.POST.get("chapter") or "").strip()[:exam.MAX_CHAPTER]


def _section_of(request):
    return (request.POST.get("section") or "").strip()[:exam.MAX_CHAPTER]


def _answer_of(request, default=""):
    return services.one_line_end(request.POST.get("answer", default)).rstrip()


def _too_long():
    """Refused, not cut: the end of an answer must never go missing while the page says it's saved."""
    return JsonResponse({"ok": False, "error": _("This answer is too long (over %(n)s characters). Split it into two questions.") % {"n": exam.MAX_ANSWER}}, status=400)


@work_required
@require_POST
def subject_api(request, pk):
    s = get_object_or_404(ExamSubject, pk=pk, owner=request.user)
    action = request.POST.get("action")
    if action == "add":
        question = services.one_line_end(request.POST.get("question")).strip()[:exam.MAX_QUESTION]
        if not question:
            return JsonResponse({"ok": False, "error": _("Write the question first.")}, status=400)
        answer = _answer_of(request)
        if len(answer) > exam.MAX_ANSWER:
            return _too_long()
        n = ExamNote.objects.create(owner=request.user, subject=s, question=question, chapter=_chapter_of(request), section=_section_of(request), order=exam.next_order(s),
                                    color=request.POST.get("color") if request.POST.get("color") in Color.values else "",
                                    is_starred=request.POST.get("starred") == "1", answer=answer)
        n.categories.set(exam.owned_categories(request.user, request.POST.get("categories")))
        return JsonResponse({"ok": True, "note": exam.as_json(n, exam.numbers(s).get(n.pk)), **exam.counts(s)})
    if action == "add_many":
        found = exam.parse(request.POST.get("text"), chapter=_chapter_of(request))
        if not found:
            return JsonResponse({"ok": False, "error": _("No questions found. Put each question on a ## heading, or start it with Q: — or leave an empty line between them.")}, status=400)
        fresh = exam.fresh(s, found)          # not in the subject already, nor twice in the paste
        if request.POST.get("preview"):
            return JsonResponse({"ok": True, "found": [dict(n, answer=n["answer"][:600]) for n in found], "new": len(fresh)})
        if "pick" in request.POST:            # the ones ticked in the preview (numbers in the found list)
            picked = {int(i) for i in request.POST["pick"].split(",") if i.strip().isdigit()}
            fresh = [n for i, n in enumerate(found) if i in picked]
        made = exam.add_found(request.user, s, fresh)
        exam.add_to_categories(made, exam.owned_categories(request.user, request.POST.get("categories")))
        prefetch_related_objects(made, "categories")
        message = ngettext("%(n)s question added.", "%(n)s questions added.", len(made)) % {"n": len(made)}
        skipped = sum(1 for n in found if n["dupe"])
        if skipped and "pick" not in request.POST:
            message += " " + ngettext("%(n)s was already there.", "%(n)s were already there.", skipped) % {"n": skipped}
        number = exam.numbers(s)
        return JsonResponse({"ok": True, "notes": [exam.as_json(n, number.get(n.pk)) for n in made], "message": message, **exam.counts(s)})
    if action == "move":                     # a card dropped before another (or last): it takes that one's chapter
        note = get_object_or_404(ExamNote, pk=request.POST.get("id"), subject=s)
        before = request.POST.get("before")
        exam.move(note, int(before) if (before or "").isdigit() else None)
        number = exam.numbers(s)              # the numbers change: the cards on screen get theirs
        shown = [int(i) for i in (request.POST.get("ids") or "").split(",") if i.isdigit()]
        moved = ExamNote.objects.get(pk=note.pk)
        return JsonResponse({"ok": True, "chapter": moved.chapter, "section": moved.section, "numbers": {i: number.get(i) for i in shown}, **exam.counts(s)})
    if action == "chapter_move":             # a whole chapter one place up or down
        names = [c["name"] for c in exam.chapter_list(s)]
        name, step = request.POST.get("chapter", ""), 1 if request.POST.get("step") == "1" else -1
        if name in names and 0 <= names.index(name) + step < len(names):
            i = names.index(name)
            names[i], names[i + step] = names[i + step], names[i]
            by = {}
            for pk, chapter in exam.in_order(s.notes.all(), s).values_list("pk", "chapter"):
                by.setdefault(chapter, []).append(pk)
            rows = {n.pk: n for n in s.notes.all()}
            for place, pk in enumerate((pk for n in names for pk in by.get(n, [])), 1):
                rows[pk].order = place
            ExamNote.objects.bulk_update(rows.values(), ["order"])
        return JsonResponse({"ok": True, **exam.counts(s)})
    if action == "order":                    # after a drag: [[id, chapter], …] top to bottom
        try:
            rows = [(int(i), str(c or "")[:exam.MAX_CHAPTER]) for i, c in json.loads(request.POST.get("rows") or "[]")]
        except (TypeError, ValueError):
            return JsonResponse({"ok": False, "error": "rows"}, status=400)
        notes = {n.pk: n for n in s.notes.filter(pk__in=[i for i, _c in rows])}
        for place, (i, chapter) in enumerate(rows, 1):
            if i in notes:
                notes[i].order, notes[i].chapter = place, chapter.strip()
        ExamNote.objects.bulk_update(notes.values(), ["order", "chapter"])
        return JsonResponse({"ok": True})
    if action == "bulk":                     # picked questions: delete, mark, chapter, move
        picked = list(s.notes.filter(pk__in=[int(i) for i in (request.POST.get("ids") or "").split(",") if i.strip().isdigit()]))
        op = request.POST.get("op")
        if op == "delete":
            undo = [reverse("trash_restore", args=[trash(request.user, n, _("Exam question: %(title)s") % {"title": n.question[:80]},
                                                          reverse("work:exam_subject", args=[s.pk])).pk]) for n in picked]
            return JsonResponse({"ok": True, "undo": undo})
        if op in ("known", "unknown"):
            s.notes.filter(pk__in=[n.pk for n in picked]).update(is_known=op == "known", updated_at=timezone.now())
            if op == "known":                # marked by hand: it comes back for a check in a few days
                s.notes.filter(pk__in=[n.pk for n in picked], due_on__isnull=True).update(interval=exam.STEPS[1], due_on=timezone.localdate() + timedelta(days=exam.STEPS[1]))
        elif op == "chapter":
            s.notes.filter(pk__in=[n.pk for n in picked]).update(chapter=_chapter_of(request), updated_at=timezone.now())
        elif op == "section":
            s.notes.filter(pk__in=[n.pk for n in picked]).update(section=_section_of(request), updated_at=timezone.now())
        elif op == "categories":             # added to what each one has already
            exam.add_to_categories(picked, exam.owned_categories(request.user, request.POST.get("categories")))
        elif op == "move":
            to = get_object_or_404(ExamSubject, pk=request.POST.get("subject"), owner=request.user)
            start = exam.next_order(to)
            for i, n in enumerate(picked):
                n.subject, n.order = to, start + i
            ExamNote.objects.bulk_update(picked, ["subject", "order"])
            return JsonResponse({"ok": True, "message": ngettext("%(n)s question moved to %(name)s.", "%(n)s questions moved to %(name)s.", len(picked))
                                 % {"n": len(picked), "name": to.name}})
        else:
            return JsonResponse({"ok": False, "error": "op"}, status=400)
        return JsonResponse({"ok": True})
    if action == "rename_chapter":
        s.notes.filter(chapter=request.POST.get("old", "")).update(chapter=_chapter_of(request), updated_at=timezone.now())
        return JsonResponse({"ok": True})
    if action == "reset":
        s.notes.update(is_known=False, due_on=None, interval=0)
        return JsonResponse({"ok": True})
    return JsonResponse({"ok": False, "error": "action"}, status=400)


@work_required
@require_POST
def note_api(request, pk):
    n = get_object_or_404(ExamNote, pk=pk, owner=request.user)
    action = request.POST.get("action")
    if action == "update":
        question = services.one_line_end(request.POST.get("question", n.question)).strip()
        if not question:
            return JsonResponse({"ok": False, "error": _("Write the question first.")}, status=400)
        answer = _answer_of(request, n.answer)
        if len(answer) > exam.MAX_ANSWER:
            return _too_long()
        question = question[:exam.MAX_QUESTION]
        changed = (question, answer) != (n.question, n.answer)
        # Written over a text the editor never saw (another device, another tab): that text stays in History.
        conflict = bool(changed and request.POST.get("rev") and request.POST["rev"] != exam.rev(n))
        if changed:
            exam.remember(n, force=conflict)
        n.question, n.answer = question, answer
        if "chapter" in request.POST:
            n.chapter = _chapter_of(request)
        if "section" in request.POST:
            n.section = _section_of(request)
        if request.POST.get("color", None) is not None and request.POST["color"] in ("", *Color.values):
            n.color = request.POST["color"]
        if request.POST.get("subject") and str(request.POST["subject"]) != str(n.subject_id):
            n.subject = get_object_or_404(ExamSubject, pk=request.POST["subject"], owner=request.user)
            n.order = exam.next_order(n.subject)
        n.save()
        if "categories" in request.POST:
            n.categories.set(exam.owned_categories(request.user, request.POST["categories"]))
        return JsonResponse({"ok": True, "note": exam.as_json(n), "rev": exam.rev(n), "conflict": conflict})
    if action == "restore":                  # an earlier version comes back (what's there now is kept too)
        version = get_object_or_404(n.versions, pk=request.POST.get("version") or 0)
        exam.remember(n, force=True)
        n.question, n.answer = version.question, version.answer
        n.save()
        return JsonResponse({"ok": True, "note": exam.as_json(n), "rev": exam.rev(n)})
    if action == "color":
        n.color = request.POST.get("color") if request.POST.get("color") in Color.values else ""
        n.save(update_fields=["color", "updated_at"])
        return JsonResponse({"ok": True, "color": n.color})
    if action in ("star", "known"):
        field = "is_starred" if action == "star" else "is_known"
        value = request.POST.get("value")
        setattr(n, field, value in ("1", "true") if value is not None else not getattr(n, field))
        if field == "is_known" and n.is_known and not n.due_on:      # known by hand: a check in a few days
            n.interval, n.due_on = exam.STEPS[1], timezone.localdate() + timedelta(days=exam.STEPS[1])
        n.save(update_fields=[field, "due_on", "interval", "updated_at"])
        return JsonResponse({"ok": True, "value": getattr(n, field)})
    if action == "unreview":                 # "Undo" in a review: back to how it was before that answer
        n.is_known = request.POST.get("known") == "1"
        if (request.POST.get("misses") or "").isdigit():
            n.misses = int(request.POST["misses"])
        if "dueOn" in request.POST:
            n.due_on = parse_date(request.POST["dueOn"] or "")
        if (request.POST.get("interval") or "").isdigit():
            n.interval = min(int(request.POST["interval"]), 999)
        n.save(update_fields=["is_known", "misses", "due_on", "interval", "updated_at"])
        return JsonResponse({"ok": True})
    if action == "review":                   # an answer in a review: knew it, or not yet
        n.is_known = request.POST.get("knew") == "1"
        n.misses += 0 if n.is_known else 1
        n.reviewed_at = timezone.now()
        exam.schedule(n, n.is_known, exam_date=n.subject.exam_date)
        n.save(update_fields=["is_known", "misses", "reviewed_at", "due_on", "interval", "updated_at"])
        return JsonResponse({"ok": True, "misses": n.misses, "dueOn": n.due_on.isoformat(), "interval": n.interval})
    if action == "delete":
        item = trash(request.user, n, _("Exam question: %(title)s") % {"title": n.question[:80]}, reverse("work:exam_subject", args=[n.subject_id]))
        return JsonResponse({"ok": True, "undo": reverse("trash_restore", args=[item.pk])})
    return JsonResponse({"ok": False, "error": "action"}, status=400)


@work_required
@require_GET
def note_versions_api(request, pk):
    n = get_object_or_404(ExamNote, pk=pk, owner=request.user)
    return JsonResponse({"ok": True, "versions": [{"id": v.pk, "question": v.question, "answer": v.answer, "time": date_format(timezone.localtime(v.created_at), "j M, H:i"),
                                                   "words": len(v.answer.split())} for v in n.versions.all()]})


@work_required
def categories_api(request):
    """The person's tree of exam categories. Each change answers with the whole tree, for the picker to draw again."""
    return category_tree_api(request, ExamCategory, reverse("work:exam"))


def category_tree_api(request, model, back_url, counts=None):
    """A tree of categories (the exam one, or the notes' own: views.note_categories_api) — the tree, or
    a change to it answered with the whole tree. counts(user): what the page counts in each one."""
    user, action = request.user, request.POST.get("action")

    def tree(**more):
        return JsonResponse({"ok": True, "categories": exam.category_tree(user, model), **more})

    def refuse(text):
        return JsonResponse({"ok": False, "error": text}, status=400)

    if request.method != "POST":
        return tree(counts=counts(user)) if counts else tree()
    if action == "add":
        parent = get_object_or_404(model, pk=request.POST["parent"], owner=user) if (request.POST.get("parent") or "").isdigit() else None
        made = exam.add_category(user, parent, request.POST.get("name"), model)
        return tree(id=made.pk) if made else refuse(_("Write a name first."))
    category = get_object_or_404(model, pk=request.POST["id"] if (request.POST.get("id") or "").isdigit() else 0, owner=user)
    if action == "change":                   # its name, and what it's inside
        name = (request.POST.get("name") or "").strip()[:exam.MAX_CATEGORY]
        parent_id = int(request.POST["parent"]) if (request.POST.get("parent") or "").isdigit() else None
        if not name:
            return refuse(_("Write a name first."))
        if parent_id is not None and (parent_id in exam.branch(user, category.pk, model) or not model.objects.filter(owner=user, pk=parent_id).exists()):
            return refuse(_("A category can't go inside itself."))
        if model.objects.filter(owner=user, parent_id=parent_id, name__iexact=name).exclude(pk=category.pk).exists():
            return refuse(_("There's already a category with this name here."))
        category.name, category.parent_id = name, parent_id
        category.save(update_fields=["name", "parent"])
        return tree()
    if action == "delete":                   # what's under it goes too; what was in it stays, and it can all come back
        item = trash(user, category, _("Category: %(name)s") % {"name": category.name}, back_url)
        return tree(undo=reverse("trash_restore", args=[item.pk]))
    return refuse("action")
