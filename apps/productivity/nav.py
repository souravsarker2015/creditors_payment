"""Finding your way in Productivity: every page, for its bar and "All" box (core/page_bar.py) and the app's search.

A new page here gets a line in GROUPS: (url name, name, what it's for, icon, other words people type).
"""
from django.utils.translation import gettext_lazy, gettext_noop as N_

from apps.core.page_bar import Area

GROUPS = [
    (gettext_lazy("Plan & do"), [
        ("work:today", N_("Today"), N_("What to do now, and how the day is going"), "sun", "my day home start"),
        ("work:tasks", N_("Tasks"), N_("Everything to do: a list, a board or a timeline"), "check", "todo kanban board"),
        ("work:task_new", N_("New task"), N_("Something to do, with its day, project and notes"), "plus", "add create todo"),
        ("work:plan", N_("Plan my day"), N_("Give each task its hour"), "clock", "schedule timebox"),
        ("work:week", N_("Plan the week"), N_("Spread the tasks over the week"), "board", "weekly schedule"),
        ("work:calendar", N_("Calendar"), N_("Tasks, time and journal, day by day"), "calendar", "month date"),
        ("work:projects", N_("Projects"), N_("Tasks, time and notes of each project"), "folder", "client"),
        ("work:sprints", N_("Sprints"), N_("Two weeks of work at a time"), "repeat", "agile scrum"),
        ("work:roadmaps", N_("Roadmaps"), N_("The months ahead, on one line"), "timeline", "gantt plan"),
        ("work:dashboard", N_("Dashboard"), N_("Your work in charts"), "chart", "overview stats"),
    ]),
    (gettext_lazy("Focus & time"), [
        ("work:focus", N_("Focus & timers"), N_("Work in peace for 25 minutes, then a break"), "bolt", "pomodoro stopwatch timer"),
        ("work:time", N_("Time"), N_("Where your hours went"), "timer", "timesheet hours track"),
        ("work:entry_new", N_("Time by hand"), N_("Write down work you've already done"), "plus", "add hours manual"),
        ("work:habits", N_("Habits"), N_("What you want to do every day"), "flame", "streak daily"),
    ]),
    (gettext_lazy("Notes & know-how"), [
        ("work:notes", N_("Notes"), N_("Everything you wrote down: open, change or find one"), "note", "write document"),
        ("work:highlights", N_("My highlights"), N_("Everything you highlighted in notes and exam answers"), "highlighter", "marked underline quotes reread"),
        ("work:diagrams", N_("Diagrams"), N_("Mind maps, flows and system designs"), "diagram", "mind map draw system design"),
        ("work:snippets", N_("Snippets"), N_("Bits of code to use again"), "code", "code copy"),
        ("work:tools", N_("Dev tools"), N_("JSON, time, text and other small helpers"), "wrench", "json base64 regex"),
    ]),
    (gettext_lazy("Study"), [
        ("work:exam", N_("Exam notes"), N_("Questions and answers by subject"), "exam", "subject question"),
        ("work:cards", N_("Flashcards"), N_("Remember more with a few cards a day"), "cards", "deck review anki"),
        ("work:learning", N_("Learning"), N_("Books and courses, and how far you are"), "book", "course reading"),
        ("work:paths", N_("Learning roadmaps"), N_("What to learn, step by step"), "journey", "path syllabus"),
    ]),
    (gettext_lazy("Career"), [
        ("work:jobs", N_("Job search"), N_("Where you applied, and what's next"), "map", "job applications apply"),
        ("work:offers", N_("Compare offers"), N_("Job offers side by side"), "swap", "salary"),
        ("work:prep", N_("Interview prep"), N_("Questions to practise, and how ready you are"), "target", "practice"),
        ("work:patterns", N_("Coding patterns"), N_("The ways of solving that come up again and again"), "sequence", "algorithm leetcode"),
        ("work:stories", N_("STAR stories"), N_("What you did, ready to tell in an interview"), "star", "behavioural"),
        ("work:review", N_("Review & brag doc"), N_("What you got done, for your next review"), "trophy", "brag document achievement"),
    ]),
    (gettext_lazy("Review & grow"), [
        ("work:wrapup", N_("Wrap up the day"), N_("Close the day and set up tomorrow"), "history", "evening shutdown"),
        ("work:journal", N_("Journal & standup"), N_("What you did, and what to say at the standup"), "journal", "diary daily log"),
        ("work:goals", N_("Goals"), N_("What you're working towards"), "flag", "okr target"),
        ("work:reports", N_("Reports"), N_("Your hours by day, week and project"), "chart", "pdf invoice hours"),
    ]),
    (gettext_lazy("Settings"), [
        ("work:settings", N_("Timer, focus & sounds"), N_("How long you focus, and what you hear"), "bell", "pomodoro length sound"),
        ("work:help", N_("Shortcuts & tips"), N_("Keys that make it quicker"), "keyboard", "keyboard help"),
    ]),
]
SHORT = {"work:focus": N_("Focus"), "work:review": N_("Review"), "work:journal": N_("Journal"), "work:plan": N_("My day"), "work:week": N_("Week"),
         "work:wrapup": N_("Wrap up"), "work:stories": N_("Stories"), "work:patterns": N_("Patterns"), "work:prep": N_("Interviews"),
         "work:jobs": N_("Jobs"), "work:offers": N_("Offers"), "work:exam": N_("Exams"), "work:paths": N_("Learning paths"),
         "work:settings": N_("Settings"), "work:help": N_("Tips")}
COVERS = {
    "work:projects": r"^work:project$", "work:sprints": r"^work:sprint$", "work:cards": r"^work:deck$", "work:jobs": r"^work:(job|offers)$",
    "work:prep": r"^work:(questions|prep_topic|prep_contents|patterns)$", "work:goals": r"^work:goal$", "work:habits": r"^work:habit$",
    "work:exam": r"^work:(exam_subject|exam_overview|exam_plan)$", "work:reports": r"^work:report_",
}


def ways_in(request):
    """Somebody who can open Productivity can open all of it."""
    from .access import can_use

    return (lambda capability: True) if can_use(request.user) else None


AREA = Area(
    key="work", title=gettext_lazy("Everything in Productivity"), label=gettext_lazy("Productivity pages"), groups=GROUPS,
    usual=("work:today", "work:tasks", "work:notes", "work:calendar", "work:projects", "work:time", "work:focus"),
    short=SHORT, covers=COVERS,
    # The pages with a list or a figure to look at. Not where you write, draw, read, focus or sit an exam: nothing else belongs there.
    pages=r"^work:(today|dashboard|tasks|plan|week|calendar|projects?|sprints?|roadmaps|time|habits?|notes|highlights|diagrams|snippets|tools|exam|exam_subject"
          r"|exam_overview|exam_plan|cards|deck|learning|paths|jobs?|offers|prep|questions|prep_topic|prep_contents|patterns|stories|review|wrapup|journal"
          r"|goals?|reports|report_\w+|settings|help)$",
    forms=r"^$", hint=gettext_lazy("Nothing by that name. Try another word, like “task” or “note”."), home="work:today",
    choose="work:page_bar", ways_in=ways_in)


def search_pages():
    """(name, url name, area, other words) for the app's search (core/search.py)."""
    return [(name, key, "work", words) for _title, rows in GROUPS for key, name, _text, _icon, words in rows]
