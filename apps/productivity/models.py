"""Productivity: time tracking, tasks, focus sessions, notes, snippets,
habits and a daily journal. Everything belongs to one person (`owner`) and
nobody else sees it — not even other admins.
"""
import os
import re
from datetime import time, timedelta
from urllib.parse import urlparse

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _, pgettext_lazy

OWNER = {"to": settings.AUTH_USER_MODEL, "on_delete": models.CASCADE, "related_name": "+"}


class Color(models.TextChoices):
    SLATE = "slate", _("Slate")
    BLUE = "blue", _("Blue")
    TEAL = "teal", _("Teal")
    GREEN = "green", _("Green")
    LIME = "lime", _("Lime")
    AMBER = "amber", _("Amber")
    ORANGE = "orange", _("Orange")
    RED = "red", _("Red")
    PINK = "pink", _("Pink")
    PURPLE = "purple", _("Purple")


class Project(models.Model):
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=120)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.BLUE)
    client = models.CharField(_("Client / team"), max_length=120, blank=True)
    repo_url = models.URLField(_("Repository"), max_length=300, blank=True,
                               help_text=_("Its GitHub, GitLab or Bitbucket page — tasks then open their branch and a pull request in one click."))
    description = models.TextField(_("Description"), blank=True)
    estimate_hours = models.DecimalField(_("Time budget (hours)"), max_digits=7, decimal_places=1, null=True, blank=True,
                                         validators=[MinValueValidator(0)], help_text=_("Optional: how many hours this should take."))
    hourly_rate = models.DecimalField(_("Hourly rate"), max_digits=10, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(0)], help_text=_("Optional: for billable work."))
    is_archived = models.BooleanField(_("Archived"), default=False)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Project"), _("Projects")
        ordering = ["is_archived", "order", "name"]
        indexes = [models.Index(fields=["owner", "is_archived"])]

    def __str__(self):
        return self.name


class Tag(models.Model):
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=40)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.SLATE)

    class Meta:
        ordering = ["name"]
        constraints = [models.UniqueConstraint(fields=["owner", "name"], name="work_tag_unique_name")]

    def __str__(self):
        return self.name


class Status(models.TextChoices):
    BACKLOG = "backlog", _("Backlog")
    TODO = "todo", _("To do")
    DOING = "doing", _("In progress")
    REVIEW = "review", _("In review")       # a pull request open, waiting on code review
    DONE = "done", _("Done")


class Priority(models.IntegerChoices):
    NONE = 0, _("No priority")
    LOW = 1, _("Low")
    MEDIUM = 2, _("Medium")
    HIGH = 3, _("High")
    URGENT = 4, _("Urgent")


class TaskKind(models.TextChoices):
    """What sort of work it is, as an issue tracker sorts it."""
    TASK = "task", _("Task")
    FEATURE = "feature", _("Feature")
    BUG = "bug", _("Bug")
    CHORE = "chore", _("Chore")            # refactoring, tests, CI, upgrades
    RESEARCH = "research", _("Research")   # a spike: find out before building
    DOCS = "docs", _("Docs")
    REVIEW = "review", _("Code review")    # someone else's pull request to read
    DEBT = "debt", _("Tech debt")


KIND_ICONS = {"feature": "sparkles", "bug": "bug", "chore": "wrench", "research": "beaker", "docs": "book", "task": "check", "review": "code", "debt": "alert"}
KIND_BRANCH = {"feature": "feat", "bug": "fix", "chore": "chore", "research": "spike", "docs": "docs", "task": "task", "review": "review", "debt": "refactor"}    # branch and commit prefixes


class Repeat(models.TextChoices):
    NONE = "", _("Doesn't repeat")
    DAILY = "daily", _("Every day")
    WEEKDAYS = "weekdays", _("Every work day")
    WEEKLY = "weekly", _("Every week")
    MONTHLY = "monthly", _("Every month")
    YEARLY = "yearly", _("Every year")


class Sprint(models.Model):
    """A fixed stretch of work (a week or a few), as in Jira: pick the tasks for it,
    watch them burn down, and when it ends move what's left to the next one."""
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=80)
    goal = models.CharField(_("Sprint goal"), max_length=300, blank=True, help_text=_("What this sprint is for, in one line."))
    start_date = models.DateField(_("Starts"))
    end_date = models.DateField(_("Ends"))
    completed_at = models.DateTimeField(null=True, blank=True, help_text="When it was closed (what was left went on).")
    retro = models.TextField(_("Retrospective"), blank=True, help_text="What went well, what to improve, action items (Markdown).")
    summary = models.JSONField(default=dict, blank=True, help_text="Kept when it's closed: done, left, done_minutes, burndown [[day, open]…].")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Sprint"), _("Sprints")
        ordering = ["-start_date", "-pk"]

    def __str__(self):
        return self.name

    @property
    def length(self):
        return (self.end_date - self.start_date).days + 1

    def state(self, today=None):
        """'done', 'active' or 'planned'."""
        today = today or timezone.localdate()
        if self.completed_at:
            return "done"
        return "active" if self.start_date <= today else "planned"


class Task(models.Model):
    owner = models.ForeignKey(**OWNER)
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks", verbose_name=_("Project"))
    title = models.CharField(_("Title"), max_length=300)
    notes = models.TextField(_("Notes"), blank=True, help_text=_("Markdown works: **bold**, `code`, lists, links."))
    status = models.CharField(_("Status"), max_length=10, choices=Status.choices, default=Status.TODO, db_index=True)
    kind = models.CharField(_("Type"), max_length=10, choices=TaskKind.choices, default=TaskKind.TASK)
    priority = models.PositiveSmallIntegerField(_("Priority"), choices=Priority.choices, default=Priority.NONE)
    points = models.PositiveSmallIntegerField(_("Story points"), null=True, blank=True, validators=[MaxValueValidator(100)],
                                              help_text=_("How big it is, not how long: 1, 2, 3, 5, 8, 13."))
    due_date = models.DateField(_("Due"), null=True, blank=True)
    remind_at = models.DateTimeField(_("Remind me"), null=True, blank=True)
    estimate_minutes = models.PositiveIntegerField(_("Estimate (minutes)"), null=True, blank=True)
    my_day = models.DateField(_("In My Day"), null=True, blank=True, help_text="Picked for this day's focus list.")
    scheduled_at = models.DateTimeField(_("Planned for"), null=True, blank=True,
                                        help_text="Start of its block on the day planner (as long as the estimate, else 30 minutes).")
    repeat = models.CharField(_("Repeat"), max_length=10, choices=Repeat.choices, default=Repeat.NONE, blank=True)
    repeat_every = models.PositiveSmallIntegerField(_("Every"), default=1, validators=[MinValueValidator(1)],
                                                    help_text=_("Every 2 weeks, every 3 months…"))
    repeat_days = models.CharField(_("On these days"), max_length=14, blank=True,
                                   help_text="Weekly repeats: the weekdays it falls on, Monday=0 (\"0,3\" = Monday and Thursday).")
    repeat_from_done = models.BooleanField(_("Count from when it's done"), default=False,
                                           help_text=_("The next one is set from the day you finish it, not from its due date — for things like “water the plants”."))
    start_date = models.DateField(_("Starts"), null=True, blank=True, help_text=_("When work on it begins — it's drawn from here to its due date on the timeline."))
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="subtasks", verbose_name=_("Part of"),
                               help_text=_("Makes this a subtask of a bigger task."))
    blocked_by = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="blocking", verbose_name=_("Blocked by"),
                                        help_text=_("Tasks that must be done before this one can start."))
    sprint = models.ForeignKey(Sprint, on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks", verbose_name=_("Sprint"))
    tags = models.ManyToManyField(Tag, blank=True, related_name="tasks", verbose_name=_("Tags"))
    link = models.URLField(_("Link"), max_length=500, blank=True,
                           help_text=_("The pull request, issue, ticket or doc this is about."))
    goal = models.ForeignKey("Goal", on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks", verbose_name=_("Goal"))
    roadmap_item = models.ForeignKey("RoadmapItem", on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks", verbose_name=_("Roadmap item"),
                                     help_text=_("The bigger piece of work on a roadmap this task is part of — its progress counts there."))
    path_node = models.ForeignKey("PathNode", on_delete=models.SET_NULL, null=True, blank=True, related_name="tasks", verbose_name=_("Learning roadmap topic"),
                                  help_text="The topic on a learning roadmap this task is for.")
    from_note = models.ForeignKey("Note", on_delete=models.SET_NULL, null=True, blank=True, related_name="action_tasks",
                                  verbose_name=_("From note"), help_text="Made from a to-do line in this note (ticked there too).")
    left_off = models.CharField(_("Where I left off"), max_length=300, blank=True, help_text="The next thing to do, written on stopping work on it.")
    waiting_for = models.CharField(_("Waiting on"), max_length=120, blank=True,
                                   help_text=_("Who or what it's stuck on: a code review, Rahim, the client, a deploy…"))
    order = models.FloatField(default=0, help_text="Position in its column (smaller first).")
    reminder_sent_at = models.DateTimeField(null=True, blank=True, help_text="When its reminder was emailed (once per remind_at).")
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Task"), _("Tasks")
        ordering = ["order", "-priority", "created_at"]
        indexes = [models.Index(fields=["owner", "status"]), models.Index(fields=["owner", "due_date"]),
                   models.Index(fields=["owner", "scheduled_at"])]

    def __str__(self):
        return self.title

    @property
    def block_minutes(self):
        """How long its block on the day planner is."""
        return self.estimate_minutes or 30

    @property
    def is_done(self):
        return self.status == Status.DONE

    def is_overdue(self, today=None):
        return bool(self.due_date and not self.is_done and self.due_date < (today or timezone.localdate()))


    @property
    def link_label(self):
        return link_label(self.link)

    @property
    def kind_icon(self):
        return KIND_ICONS.get(self.kind, "check")

    def key(self, prefix="T"):
        """Its short name, like an issue key: T-42."""
        return f"{prefix}-{self.pk}"

    @property
    def open_blockers(self):
        """The unfinished tasks in this one's way (uses prefetched blocked_by when there)."""
        return [b for b in self.blocked_by.all() if b.status != Status.DONE]

    @property
    def subtask_counts(self):
        """"2/5" for a task with subtasks (uses prefetched subtasks when there), else ""."""
        subs = list(self.subtasks.all())
        return f"{sum(1 for s in subs if s.status == Status.DONE)}/{len(subs)}" if subs else ""

    @property
    def is_blocked(self):
        return not self.is_done and bool(self.open_blockers)

    @property
    def repeat_label(self):
        from .services import repeat_text

        return repeat_text(self)


def link_label(url):
    """A short name for a link: "PR #482", "#91", "ABC-123", or the site's name."""
    if not url:
        return ""
    u = urlparse(url)
    path = u.path.rstrip("/")
    m = re.search(r"/(pull|pulls|merge_requests)/(\d+)", path)
    if m:
        return f"PR #{m.group(2)}" if m.group(1) != "merge_requests" else f"MR !{m.group(2)}"
    m = re.search(r"/issues/(\d+)", path)
    if m:
        return f"#{m.group(1)}"
    m = re.search(r"\b([A-Z][A-Z0-9]{1,9}-\d+)\b", url)   # Jira / Linear keys
    if m:
        return m.group(1)
    host = (u.hostname or "").removeprefix("www.")
    return host or url[:30]


class TaskActivity(models.Model):
    """A task's history: what changed and when, and comments written on it."""

    class Kind(models.TextChoices):
        COMMENT = "comment", _("Comment")
        CHANGE = "change", _("Change")

    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="activity")
    kind = models.CharField(max_length=8, choices=Kind.choices, default=Kind.CHANGE)
    text = models.TextField(blank=True)                    # a comment's words
    data = models.JSONField(default=dict, blank=True)      # a change: {"field": "status", "old": "todo", "new": "doing"} — worded when shown
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Task activity"), _("Task activity")
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["task", "created_at"])]

    def __str__(self):
        return self.text[:60] or str(self.data)[:60]

    @property
    def words(self):
        """A change, put into words in the reader's language."""
        from .activity import describe

        return describe(self)

    ID_FIELDS = {"project_id": "productivity.project", "goal_id": "productivity.goal", "sprint_id": "productivity.sprint"}

    def backup_ids(self, new_id):
        """After a restore with new ids (core/relink.py): a project/goal/sprint change names the new ones."""
        label = self.ID_FIELDS.get((self.data or {}).get("field"))
        if not label:
            return []
        for side in ("old", "new"):
            if isinstance(self.data.get(side), int):
                self.data[side] = new_id(label, self.data[side]) or self.data[side]
        return ["data"]


class TaskTemplate(models.Model):
    """A task kept to make again: its notes, checklist and subtasks — "Release
    checklist", "New client onboarding"."""

    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=120)
    data = models.JSONField(default=dict, help_text="title, notes, priority, estimate, tags, project, due_in (days), checklist [..], subtasks [{title, estimate, due_in}]")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Task template"), _("Task templates")
        ordering = ["name"]

    def __str__(self):
        return self.name

    def backup_ids(self, new_id):
        """After a restore with new ids (core/relink.py): its project by the new id."""
        if not isinstance(self.data, dict) or not self.data.get("project"):
            return []
        self.data["project"] = new_id("productivity.project", self.data["project"])
        return ["data"]


class SavedView(models.Model):
    """A task filter kept under a name — "Urgent at work", "Waiting on others"."""

    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=60)
    query = models.CharField(max_length=500, help_text="The task list's query string: view=board&project=3&priority=3…")
    order = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Saved view"), _("Saved views")
        ordering = ["order", "created_at"]

    def __str__(self):
        return self.name


class ChecklistItem(models.Model):
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="checklist")
    text = models.CharField(max_length=300)
    done = models.BooleanField(default=False)
    order = models.FloatField(default=0)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.text


class EntryKind(models.TextChoices):
    TIMER = "timer", _("Timer")
    MANUAL = "manual", _("Added by hand")
    FOCUS = "focus", _("Focus session")


class TimeEntry(models.Model):
    owner = models.ForeignKey(**OWNER)
    task = models.ForeignKey(Task, on_delete=models.SET_NULL, null=True, blank=True, related_name="entries", verbose_name=_("Task"))
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="entries", verbose_name=_("Project"))
    description = models.CharField(_("What you worked on"), max_length=300, blank=True)
    started_at = models.DateTimeField(_("Start"), db_index=True)
    ended_at = models.DateTimeField(_("End"), null=True, blank=True, help_text="Empty while the timer runs.")
    kind = models.CharField(max_length=10, choices=EntryKind.choices, default=EntryKind.TIMER)
    billable = models.BooleanField(_("Billable"), default=False)
    invoiced_at = models.DateTimeField(_("Billed"), null=True, blank=True, help_text="Put on an invoice (so it isn't billed twice).")
    tags = models.ManyToManyField(Tag, blank=True, related_name="entries", verbose_name=_("Tags"))
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Time entry"), _("Time entries")
        ordering = ["-started_at"]
        indexes = [models.Index(fields=["owner", "started_at"])]
        constraints = [models.UniqueConstraint(fields=["owner"], condition=Q(ended_at__isnull=True), name="work_one_running_timer")]

    def __str__(self):
        return self.label

    @property
    def is_running(self):
        return self.ended_at is None

    @property
    def seconds(self):
        end = self.ended_at or timezone.now()
        return max(int((end - self.started_at).total_seconds()), 0)

    @property
    def label(self):
        return self.description or (self.task.title if self.task_id else "") or (self.project.name if self.project_id else "") or str(_("No description"))


class NoteCategory(models.Model):
    """A person's own tree of categories for their notes (Ideas › Books › To read), kept apart from the
    exam categories: a note can be in any number of them, or none, and a category's notes are also those
    of the categories under it (exam.branch)."""
    owner = models.ForeignKey(**OWNER)
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="children", verbose_name=_("Inside"))
    name = models.CharField(_("Name"), max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Note category"), _("Note categories")
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class Note(models.Model):
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Title"), max_length=200, blank=True)
    icon = models.CharField(_("Icon"), max_length=16, blank=True, default="", help_text="An emoji shown with the title, as a Notion page's icon.")
    body = models.TextField(_("Note"), blank=True)
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="notes", verbose_name=_("Project"))
    tags = models.ManyToManyField(Tag, blank=True, related_name="notes", verbose_name=_("Tags"))
    # the notes' own tree of categories (not the exam ones): Ideas › Books, any number, none needed
    categories = models.ManyToManyField(NoteCategory, blank=True, related_name="notes", verbose_name=_("Categories"))
    is_pinned = models.BooleanField(_("Pinned"), default=False)
    is_archived = models.BooleanField(_("Archived"), default=False)
    is_template = models.BooleanField(_("A template"), default=False, help_text="Offered under Template → Your templates; not in the notes lists.")
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, blank=True, default="")
    book_order = models.FloatField(default=0, help_text="Its place as a chapter when its category is read as a book (the Reader).")
    # Edit history (note_history.py): on unless turned off for this note; kept this many months, or — empty — as long as
    # the default in Work settings (2 months unless changed there).
    history_off = models.BooleanField(_("No edit history"), default=False)
    history_months = models.PositiveSmallIntegerField(_("Keep edit history for (months)"), null=True, blank=True,
                                                      validators=[MinValueValidator(1), MaxValueValidator(120)])
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Note"), _("Notes")
        ordering = ["-is_pinned", "-updated_at"]

    def __str__(self):
        return self.display_title

    @property
    def display_title(self):
        if self.title:
            return self.title
        return note_title_line(self.body)[1][:80] or str(_("Untitled note"))


# Your own thought on a highlight, right after it: ==words=={>>why this matters<<} (as CriticMarkup writes a comment)
THOUGHT = re.compile(r"(?<===)\{>>[^\n]*?<<\}")


def without_thoughts(text):
    """The text as it's read: a thought is seen by tapping its highlight, not among the words."""
    return THOUGHT.sub("", text) if text and "{>>" in text else text


_MD_LEAD = re.compile(r"^\s*(?:#{1,6}\s+|>\s*|[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)")


def plain_line(line):
    """One line of Markdown as the words a person reads: no heading, list or quote marks, no **, `, ~~ or
    ==highlight==, a link as its words. An untitled note's card said "`hello`" with the backticks."""
    s = _MD_LEAD.sub("", without_thoughts(line).strip())
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[\[([^\]|]*)(?:\|([^\]]*))?\]\]", lambda m: m.group(2) or m.group(1), s)
    s = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"[*`]|~~|==(?:\{\w+\})?|(?<!\w)_+|_+(?!\w)", "", s)
    return s.strip()


def note_title_line(body):
    """(line number, words) of the line an untitled note goes by: the first with words in it — a ``` fence has none."""
    for n, line in enumerate((body or "").replace("\r", "").split("\n")):
        if text := plain_line(line):
            return n, text
    return None, ""


class Language(models.TextChoices):
    TEXT = "plaintext", "Plain text"
    BASH = "bash", "Bash / shell"
    C = "c", "C"
    CPP = "cpp", "C++"
    CSHARP = "csharp", "C#"
    CSS = "css", "CSS"
    DART = "dart", "Dart"
    DOCKER = "dockerfile", "Dockerfile"
    GO = "go", "Go"
    HTML = "xml", "HTML / XML"
    JAVA = "java", "Java"
    JS = "javascript", "JavaScript"
    JSON = "json", "JSON"
    KOTLIN = "kotlin", "Kotlin"
    MARKDOWN = "markdown", "Markdown"
    PHP = "php", "PHP"
    PYTHON = "python", "Python"
    RUBY = "ruby", "Ruby"
    RUST = "rust", "Rust"
    SQL = "sql", "SQL"
    SWIFT = "swift", "Swift"
    TS = "typescript", "TypeScript"
    YAML = "yaml", "YAML"


class Snippet(models.Model):
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Title"), max_length=200)
    language = models.CharField(_("Language"), max_length=20, choices=Language.choices, default=Language.PYTHON)
    code = models.TextField(_("Code"))
    description = models.TextField(_("When to use it"), blank=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="snippets", verbose_name=_("Tags"))
    is_favorite = models.BooleanField(_("Favourite"), default=False)
    uses = models.PositiveIntegerField(default=0, help_text="Times copied.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Snippet"), _("Snippets")
        ordering = ["-is_favorite", "-uses", "title"]

    def __str__(self):
        return self.title


class Habit(models.Model):
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Habit"), max_length=120)
    emoji = models.CharField(_("Emoji"), max_length=8, blank=True, default="✅")
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.GREEN)
    days = models.CharField(_("Days"), max_length=7, default="0123456",
                            help_text="Weekdays it's for: 0 = Monday … 6 = Sunday.")
    # Loop / Streaks: "3 times a week" on any days (its streak counts weeks), and an amount a day ("8 glasses")
    per_week = models.PositiveSmallIntegerField(_("Times a week"), default=0, validators=[MaxValueValidator(7)],
                                                help_text=_("0: on the days chosen. 1–7: that many times a week, on any days."))
    target = models.PositiveIntegerField(_("Goal each day"), default=1, validators=[MinValueValidator(1), MaxValueValidator(100000)],
                                         help_text=_("How much counts as done: 8 glasses, 20 pages, 30 minutes. 1 for a plain tick."))
    unit = models.CharField(_("Unit"), max_length=20, blank=True, help_text=_("glasses, pages, minutes…"))
    is_archived = models.BooleanField(_("Archived"), default=False)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Habit"), _("Habits")
        ordering = ["is_archived", "order", "created_at"]

    def __str__(self):
        return self.name

    def is_due(self, day):
        """A day it can be done on: any day for a "times a week" habit."""
        return bool(self.per_week) or str(day.weekday()) in self.days

    @property
    def counted(self):
        """An amount to reach (8 glasses), not a plain tick."""
        return self.target > 1 or bool(self.unit)


class HabitCheck(models.Model):
    habit = models.ForeignKey(Habit, on_delete=models.CASCADE, related_name="checks")
    date = models.DateField()
    amount = models.PositiveIntegerField(default=1, help_text="How much that day (a plain tick is 1); done when it reaches the habit's goal.")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["habit", "date"], name="work_habit_once_a_day")]


class JournalEntry(models.Model):
    """A day's log: the plan, what got done or learnt, blockers, and how it felt."""

    owner = models.ForeignKey(**OWNER)
    date = models.DateField(_("Date"))
    plan = models.TextField(_("Plan for the day"), blank=True)
    wins = models.TextField(_("Done & learnt"), blank=True)
    blockers = models.TextField(_("Blockers"), blank=True)
    notes = models.TextField(_("Notes"), blank=True)
    mood = models.PositiveSmallIntegerField(_("Mood"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    energy = models.PositiveSmallIntegerField(_("Energy"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date"]
        constraints = [models.UniqueConstraint(fields=["owner", "date"], name="work_journal_one_a_day")]

    def __str__(self):
        return f"Journal {self.date}"


class WeekStart(models.IntegerChoices):
    MONDAY = 0, _("Monday")
    SATURDAY = 5, _("Saturday")
    SUNDAY = 6, _("Sunday")


class Sound(models.TextChoices):
    # all made in the browser (static/js/work.js: SOUNDS), nothing to download
    CHIME = "chime", _("Chime")
    BELL = "bell", _("Bell")
    DIGITAL = "digital", _("Digital")
    SOFT = "soft", _("Soft")
    MARIMBA = "marimba", _("Marimba")
    DING = "ding", _("Ding")
    HARP = "harp", _("Harp")
    GONG = "gong", _("Gong")
    KITCHEN = "kitchen", _("Kitchen timer")
    BIRDS = "birds", _("Birds")
    ALARM = "alarm", _("Alarm clock")


class Ring(models.IntegerChoices):
    """How long a finished focus, break or timer rings."""
    ONCE = 1, _("Once")
    THREE = 3, _("3 times")
    UNTIL_STOPPED = 0, _("Until I stop it")


class TickStyle(models.TextChoices):
    CLOCK = "clock", _("Clock (tick-tock)")
    SOFT = "soft", _("Soft tick")
    WOOD = "wood", _("Wood block")
    GRAND = "grand", _("Grandfather clock")
    WATCH = "watch", _("Pocket watch")
    METRO = "metro", _("Metronome")
    HEART = "heart", _("Heartbeat (calming)")


# A mix of background sounds, each at its own level (0–100): "rain:60,fire:30" (the sounds: ambient.py). Empty: quiet.
validate_mix = RegexValidator(r"^$|^[a-z]{3,10}:\d{1,3}(,[a-z]{3,10}:\d{1,3}){0,11}$", _("Not a mix of sounds."))


class WorkSettings(models.Model):
    owner = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="work_settings")
    daily_target_minutes = models.PositiveIntegerField(_("Daily target (minutes)"), default=360,
                                                       validators=[MinValueValidator(15), MaxValueValidator(1440)])
    work_days = models.CharField(_("Work days"), max_length=7, default="60123",
                                 help_text="Weekdays you work: 0 = Monday … 6 = Sunday.")
    week_start = models.PositiveSmallIntegerField(_("Week starts on"), choices=WeekStart.choices, default=WeekStart.SUNDAY)
    focus_minutes = models.PositiveSmallIntegerField(_("Focus length (minutes)"), default=25, validators=[MinValueValidator(1), MaxValueValidator(180)])
    short_break_minutes = models.PositiveSmallIntegerField(_("Short break (minutes)"), default=5, validators=[MinValueValidator(1), MaxValueValidator(60)])
    long_break_minutes = models.PositiveSmallIntegerField(_("Long break (minutes)"), default=15, validators=[MinValueValidator(1), MaxValueValidator(120)])
    long_break_every = models.PositiveSmallIntegerField(_("Long break after every"), default=4, validators=[MinValueValidator(2), MaxValueValidator(12)],
                                                        help_text=_("Focus sessions."))
    task_goal = models.PositiveSmallIntegerField(_("Tasks done a day (goal)"), default=5, validators=[MaxValueValidator(100)],
                                                 help_text=_("On Today, with the days in a row you reached it (as Todoist's Karma). 0: no goal."))
    focus_goal = models.PositiveSmallIntegerField(_("Focus sessions a day (goal)"), default=8, validators=[MaxValueValidator(30)],
                                                  help_text=_("Shown as a ring on the focus page, with the days in a row you reached it. 0: no goal."))
    auto_start_breaks = models.BooleanField(_("Start breaks by themselves"), default=False)
    auto_start_focus = models.BooleanField(_("Start the next focus by itself"), default=False)
    sound_enabled = models.BooleanField(_("Sounds"), default=True)
    sound = models.CharField(_("Sound"), max_length=10, choices=Sound.choices, default=Sound.CHIME,
                             help_text=_("When a focus session ends."))
    break_sound = models.CharField(_("When a break ends"), max_length=10, choices=Sound.choices, blank=True, default="",
                                   help_text=_("Empty: the same as a focus session's."))
    timer_sound = models.CharField(_("When a timer ends"), max_length=10, choices=Sound.choices, blank=True, default="",
                                   help_text=_("Empty: the same as a focus session's."))
    ring = models.PositiveSmallIntegerField(_("Ring"), choices=Ring.choices, default=Ring.ONCE,
                                            help_text=_("How long the sound plays when time is up."))
    volume = models.PositiveSmallIntegerField(pgettext_lazy("sound", "Volume"), default=70, validators=[MaxValueValidator(100)])
    tick_sound = models.BooleanField(_("Ticking during focus"), default=False)
    tick_style = models.CharField(_("Ticking sound"), max_length=8, choices=TickStyle.choices, default=TickStyle.CLOCK)
    tick_everywhere = models.BooleanField(_("Tick on every page"), default=False,
                                          help_text=_("The ticking and the background sound. Off: only on the focus page."))
    sound_with_timers = models.BooleanField(_("Also while a timer or the stopwatch runs"), default=False,
                                            help_text=_("The ticking and the background sound — not only during focus."))
    focus_mix = models.CharField(_("Background sound while you focus"), max_length=160, blank=True, default="", validators=[validate_mix])
    break_mix = models.CharField(_("Background sound on breaks"), max_length=160, blank=True, default="", validators=[validate_mix])
    reading_mix = models.CharField(_("Background sound while you read"), max_length=160, blank=True, default="", validators=[validate_mix])
    mix_volume = models.PositiveSmallIntegerField(_("Background volume"), default=40, validators=[MaxValueValidator(100)])
    notifications = models.BooleanField(_("Notifications"), default=True,
                                        help_text=_("When a focus session or break ends, a reminder is due, or a timer runs very long."))
    long_timer_hours = models.PositiveSmallIntegerField(_("Remind me when a timer runs over (hours)"), default=3,
                                                        validators=[MinValueValidator(1), MaxValueValidator(24)])
    default_project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="+", verbose_name=_("Default project"))
    idle_minutes = models.PositiveSmallIntegerField(_("Ask about idle time after (minutes)"), default=15,
                                                    validators=[MinValueValidator(0), MaxValueValidator(240)],
                                                    help_text=_("When you come back to a running timer after this long away. 0 = never ask."))
    timer_follows_status = models.BooleanField(_("The timer follows the task's status"), default=False,
                                               help_text=_("Moving a task to In progress starts its timer; to In review or Done stops it."))
    feed_token = models.CharField(max_length=40, blank=True, help_text="Secret part of the calendar feed address.")
    key_prefix = models.CharField(_("Task key prefix"), max_length=8, default="T", validators=[RegexValidator(r"^[A-Za-z][A-Za-z0-9]{0,7}$")],
                                  help_text=_("Tasks are named with it and their number — T-42 — in branches, commits and search."))
    branch_format = models.CharField(_("Branch name"), max_length=80, default="{type}/{key}-{slug}",
                                     help_text=_("For “Copy branch name”. Use {type} (feat, fix…), {key} (T-42), {id} (42) and {slug} (the title)."))
    api_token_hash = models.CharField(max_length=64, blank=True, db_index=True, help_text="SHA-256 of the personal API token: the token itself is only shown once.")
    api_token_hint = models.CharField(max_length=12, blank=True, help_text="The token's last characters, to recognise it by.")
    api_token_used_at = models.DateTimeField(null=True, blank=True)
    ask_left_off = models.BooleanField(_("Ask where I left off"), default=True, help_text=_("On stopping the timer on a task, a line for what to do next."))
    git_token = models.CharField(max_length=40, blank=True, help_text="Secret part of the Git webhook address (and its signing secret).")
    day_start = models.TimeField(_("Work day starts"), default=time(9, 0),
                                 help_text=_("The day planner opens here, and “Fill my day” plans from here."))
    day_end = models.TimeField(_("Work day ends"), default=time(18, 0))
    wip_limit = models.PositiveSmallIntegerField(_("Most tasks in progress at once"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(50)],
                                                 help_text=_("Optional. The board warns when “In progress” holds more — finishing beats starting."))
    reading_goal = models.PositiveSmallIntegerField(_("Reading a day (minutes)"), default=10, validators=[MaxValueValidator(240)],
                                                    help_text=_("A small daily goal in the Reader, with the days in a row you reached it. 0: no goal."))
    reading_remind_at = models.TimeField(_("Remind me to read at"), null=True, blank=True,
                                         help_text=_("Once a day, while the app is open — unless you've read enough already. Empty: no reminder."))
    highlights_a_day = models.PositiveSmallIntegerField(_("Highlights to revise a day"), default=5, validators=[MaxValueValidator(50)],
                                                        help_text=_("A few of what you marked in notes and exam answers, read again before you forget it. 0: none."))
    invoice_from = models.TextField(_("Your details on invoices"), blank=True,
                                    help_text=_("Your name, address, phone and how to pay you (bank, bKash…). Printed at the top of an invoice."))
    currency = models.CharField(_("Currency"), max_length=8, default="৳", help_text=_("Shown on invoices and earnings: ৳, $, €…"))
    daily_email = models.BooleanField(_("Email me my day each morning"), default=False,
                                      help_text=_("When your work day starts: what's late and due, your plan, reminders, habits and flashcards."))
    reminder_emails = models.BooleanField(_("Email my task reminders too"), default=False,
                                          help_text=_("So a reminder reaches you even when the app is closed."))
    daily_email_sent_on = models.DateField(null=True, blank=True)
    progress_email = models.BooleanField(_("Email me a progress report every 3 days"), default=True,
                                         help_text=_("When you open the Dashboard and the last report is 3 days old or more: your time, focus, tasks, "
                                                     "reading and practice, with charts."))
    progress_email_sent_at = models.DateTimeField(null=True, blank=True)
    prep_exam = models.CharField(_("Preparing for"), max_length=120, blank=True, help_text=_("The exam or interview: “Google onsite”, “AWS SAA”…"))
    prep_exam_date = models.DateField(_("Its date"), null=True, blank=True)
    prep_new_per_day = models.PositiveSmallIntegerField(_("New questions a day"), default=10, validators=[MaxValueValidator(200)],
                                                        help_text=_("How many questions you haven't seen yet join each day's practice."))
    cards_remind_at = models.TimeField(_("Remind me to review flashcards at"), null=True, blank=True,
                                       help_text=_("A notification when cards are waiting. Leave empty for none."))
    note_history_months = models.PositiveSmallIntegerField(_("Keep note edit history for (months)"), default=2,
                                                           validators=[MinValueValidator(1), MaxValueValidator(120)],
                                                           help_text=_("For every note that doesn't have its own setting. Each note can change it in its History."))
    note_history_minutes = models.PositiveSmallIntegerField(_("A new copy at most every (minutes)"), default=10,
                                                            validators=[MinValueValidator(1), MaxValueValidator(240)],
                                                            help_text=_("While you write, a copy of the note is kept before each round of edits."))
    note_history_new = models.BooleanField(_("Keep edit history for new notes"), default=True,
                                           help_text=_("Off: new notes start with history off. Each note can still turn it on."))

    def __str__(self):
        return f"Work settings for {self.owner}"

    @classmethod
    def for_user(cls, user):
        """The person's settings (made on first use), kept on the user for the rest of the request."""
        cached = getattr(user, "_work_settings", None)
        if cached is not None and cached.owner_id == user.pk:
            return cached
        obj, _created = cls.objects.get_or_create(owner=user)
        user._work_settings = obj
        return obj

    def is_work_day(self, day):
        return str(day.weekday()) in self.work_days

    def new_git_token(self):
        import secrets
        self.git_token = secrets.token_urlsafe(24)
        self.save(update_fields=["git_token"])
        return self.git_token

    def new_api_token(self):
        """A new token, returned this once: only its hash is kept."""
        import hashlib
        import secrets

        token = "ftk_" + secrets.token_urlsafe(32)
        self.api_token_hash, self.api_token_hint, self.api_token_used_at = hashlib.sha256(token.encode()).hexdigest(), token[-6:], None
        self.save(update_fields=["api_token_hash", "api_token_hint", "api_token_used_at"])
        return token

    def new_feed_token(self):
        import secrets

        self.feed_token = secrets.token_urlsafe(24)
        self.save(update_fields=["feed_token"])
        return self.feed_token

    def week_of(self, day):
        """(first, last) day of the week `day` is in."""
        first = day - timedelta(days=(day.weekday() - self.week_start) % 7)
        return first, first + timedelta(days=6)


# ── Goals: where all this work is heading ─────────────────────────────────
class GoalArea(models.TextChoices):
    CAREER = "career", _("Career")
    LEARNING = "learning", _("Learning")
    PROJECT = "project", _("Project")
    HEALTH = "health", _("Health")
    MONEY = "money", _("Money")
    PERSONAL = "personal", _("Personal")


class GoalStatus(models.TextChoices):
    ACTIVE = "active", _("Active")
    DONE = "done", _("Reached")
    DROPPED = "dropped", _("Dropped")


class Goal(models.Model):
    """Something bigger than a task: "Become a senior engineer", "Ship v2",
    "Read 12 books". Progress comes from a number (12 books), its milestones,
    or the tasks linked to it — whichever it has."""

    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Goal"), max_length=200)
    why = models.TextField(_("Why it matters"), blank=True, help_text=_("Markdown works. Read it when motivation dips."))
    area = models.CharField(_("Area"), max_length=10, choices=GoalArea.choices, default=GoalArea.CAREER)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.PURPLE)
    status = models.CharField(_("Status"), max_length=10, choices=GoalStatus.choices, default=GoalStatus.ACTIVE, db_index=True)
    target_date = models.DateField(_("By when"), null=True, blank=True)
    unit = models.CharField(_("Measured in"), max_length=30, blank=True,
                            help_text=_("Optional: books, users, LeetCode problems, kg… Leave empty to track by milestones."))
    start_value = models.DecimalField(_("Starting from"), max_digits=12, decimal_places=2, default=0)
    current_value = models.DecimalField(_("Now at"), max_digits=12, decimal_places=2, null=True, blank=True)
    target_value = models.DecimalField(_("Target"), max_digits=12, decimal_places=2, null=True, blank=True)
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="goals", verbose_name=_("Project"))
    completed_at = models.DateTimeField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Goal"), _("Goals")
        ordering = ["order", "target_date", "-created_at"]
        indexes = [models.Index(fields=["owner", "status"])]

    def __str__(self):
        return self.title

    @property
    def has_number(self):
        return self.target_value is not None and self.target_value != self.start_value

    def progress(self, steps=None, tasks=None):
        """0–100. `steps` / `tasks` are (done, total), when already counted."""
        if self.status == GoalStatus.DONE:
            return 100
        if self.has_number:
            now = self.current_value if self.current_value is not None else self.start_value
            pct = float((now - self.start_value) / (self.target_value - self.start_value) * 100)
            return max(0, min(100, round(pct)))
        for done, total in (steps or (0, 0), tasks or (0, 0)):
            if total:
                return round(100 * done / total)
        return 0

    def days_left(self, today=None):
        if not self.target_date:
            return None
        return (self.target_date - (today or timezone.localdate())).days


class GoalStep(models.Model):
    """A milestone on the way to a goal."""

    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, related_name="steps")
    text = models.CharField(max_length=300)
    done = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    order = models.FloatField(default=0)

    class Meta:
        ordering = ["order", "pk"]

    def __str__(self):
        return self.text


# ── Roadmaps: the plan for the months ahead (Linear, Jira Plans, ProductPlan, Aha!) ──
class RoadmapStatus(models.TextChoices):
    IDEA = "idea", _("Idea")
    PLANNED = "planned", _("Planned")
    ACTIVE = "active", _("In progress")
    DONE = "done", _("Done")
    DROPPED = "dropped", _("Dropped")


class Horizon(models.TextChoices):
    """When, roughly — the Now / Next / Later board, for when dates would be a guess."""
    NOW = "now", _("Now")
    NEXT = "next", _("Next")
    LATER = "later", _("Later")


class Health(models.TextChoices):
    NONE = "", _("Not set")
    ON_TRACK = "on_track", _("On track")
    AT_RISK = "at_risk", _("At risk")
    OFF_TRACK = "off_track", _("Off track")


class RoadmapItemKind(models.TextChoices):
    ITEM = "item", _("Piece of work")       # a bar, from its start to its end
    MILESTONE = "milestone", _("Milestone")  # one day: a release, a deadline, a launch


class Roadmap(models.Model):
    """A plan made of bigger pieces of work laid out in time, in lanes:
    "Product 2027", "My path to senior", "Learn machine learning"."""
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Name"), max_length=120)
    description = models.TextField(_("What it's for"), blank=True)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.BLUE)
    is_archived = models.BooleanField(_("Archived"), default=False)
    order = models.PositiveIntegerField(default=0)
    baseline_at = models.DateTimeField(null=True, blank=True, help_text="When the plan was last saved to compare against (each item's plan_start / plan_end).")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Roadmap"), _("Roadmaps")
        ordering = ["is_archived", "order", "-updated_at"]
        indexes = [models.Index(fields=["owner", "is_archived"])]

    def __str__(self):
        return self.title


class RoadmapLane(models.Model):
    """A row of the roadmap: a theme, a team, a part of the product."""
    roadmap = models.ForeignKey(Roadmap, on_delete=models.CASCADE, related_name="lanes")
    name = models.CharField(_("Name"), max_length=80)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.BLUE)
    order = models.FloatField(default=0)

    class Meta:
        verbose_name, verbose_name_plural = _("Roadmap lane"), _("Roadmap lanes")
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name


class RoadmapItem(models.Model):
    """A piece of work bigger than a task (an epic, a feature, a course) or a
    milestone. Its progress comes from the tasks linked to it, else its goal,
    else what was set by hand."""
    roadmap = models.ForeignKey(Roadmap, on_delete=models.CASCADE, related_name="items")
    lane = models.ForeignKey(RoadmapLane, on_delete=models.SET_NULL, null=True, blank=True, related_name="items", verbose_name=_("Lane"))
    title = models.CharField(_("Title"), max_length=200)
    description = models.TextField(_("Description"), blank=True)
    kind = models.CharField(_("Type"), max_length=10, choices=RoadmapItemKind.choices, default=RoadmapItemKind.ITEM)
    status = models.CharField(_("Status"), max_length=10, choices=RoadmapStatus.choices, default=RoadmapStatus.PLANNED)
    horizon = models.CharField(_("When"), max_length=5, choices=Horizon.choices, default=Horizon.NEXT)
    health = models.CharField(_("Health"), max_length=10, choices=Health.choices, default=Health.NONE, blank=True,
                              help_text="Set by hand or by the last update; empty = worked out from the dates and the progress.")
    start_date = models.DateField(_("Starts"), null=True, blank=True)
    end_date = models.DateField(_("Ends"), null=True, blank=True)
    plan_start = models.DateField(null=True, blank=True, help_text="Its start in the saved plan (the baseline), to see how far it moved.")
    plan_end = models.DateField(null=True, blank=True, help_text="Its end in the saved plan.")
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, blank=True, help_text="Empty = the lane's colour.")
    progress = models.PositiveSmallIntegerField(_("Progress"), null=True, blank=True, validators=[MaxValueValidator(100)],
                                                help_text="Set by hand (0–100), for when no tasks or goal are linked.")
    impact = models.PositiveSmallIntegerField(_("Value"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    effort = models.PositiveSmallIntegerField(_("Effort"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    goal = models.ForeignKey(Goal, on_delete=models.SET_NULL, null=True, blank=True, related_name="roadmap_items", verbose_name=_("Goal"))
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="roadmap_items", verbose_name=_("Project"))
    depends_on = models.ManyToManyField("self", symmetrical=False, blank=True, related_name="unblocks", verbose_name=_("Waits on"))
    order = models.FloatField(default=0)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Roadmap item"), _("Roadmap items")
        ordering = ["order", "start_date", "pk"]
        indexes = [models.Index(fields=["roadmap", "status"])]

    def __str__(self):
        return self.title


class RoadmapUpdate(models.Model):
    """A short note on how a piece of work is going, with its health (as Linear's project updates)."""
    item = models.ForeignKey(RoadmapItem, on_delete=models.CASCADE, related_name="updates")
    health = models.CharField(max_length=10, choices=Health.choices, blank=True)
    text = models.TextField(blank=True)
    progress = models.PositiveSmallIntegerField(default=0, help_text="The progress when it was written.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Roadmap update"), _("Roadmap updates")
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.text[:60] or self.health


# ── Learning roadmaps: step-by-step skill maps (as roadmap.sh has them) ──────
class PathStatus(models.TextChoices):
    TODO = "todo", _("To learn")
    LEARNING = "learning", _("Learning")
    DONE = "done", _("Done")
    SKIPPED = "skipped", _("Skipped")


class PathNodeKind(models.TextChoices):
    STEP = "step", _("Step")
    TOPIC = "topic", _("Topic")
    CHECKPOINT = "checkpoint", _("Checkpoint")
    NOTE = "note", _("Note")


class LearningPath(models.Model):
    """A map of what to learn, step by step: "Backend developer", "Rust: beginner to senior".
    Its boxes (PathNode) sit anywhere on a canvas; `edges` joins them by their keys."""
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Name"), max_length=150)
    description = models.TextField(_("What it's for"), blank=True)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.BLUE)
    template = models.CharField(max_length=40, blank=True, help_text="The ready-made roadmap it started from, if any.")
    edges = models.JSONField(default=list, blank=True, help_text='Lines between boxes: [{"from": key, "to": key, "style": "solid"|"dashed"}].')
    is_archived = models.BooleanField(_("Archived"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Learning roadmap"), _("Learning roadmaps")
        ordering = ["is_archived", "-updated_at"]
        indexes = [models.Index(fields=["owner", "is_archived"])]

    def __str__(self):
        return self.title


class PathNode(models.Model):
    """One box on a learning roadmap: a step on the main path, a topic under it, a checkpoint
    (something to build) or a note. `key` names it within its roadmap (lines and imports use it)."""
    path = models.ForeignKey(LearningPath, on_delete=models.CASCADE, related_name="nodes")
    key = models.CharField(max_length=64)
    kind = models.CharField(_("Kind"), max_length=12, choices=PathNodeKind.choices, default=PathNodeKind.TOPIC)
    title = models.CharField(_("Title"), max_length=200)
    description = models.TextField(_("Description"), blank=True)
    x = models.FloatField(default=0)
    y = models.FloatField(default=0)
    w = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Width; empty = the kind's own.")
    status = models.CharField(_("Status"), max_length=10, choices=PathStatus.choices, default=PathStatus.TODO)
    optional = models.BooleanField(_("Optional"), default=False)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, blank=True)
    resources = models.JSONField(default=list, blank=True, help_text='[{"title", "url", "type"}]')
    parent = models.CharField(max_length=64, blank=True, help_text="The key of the box it hangs under.")
    order = models.PositiveIntegerField(default=0)
    done_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Learning roadmap topic"), _("Learning roadmap topics")
        ordering = ["order", "pk"]
        constraints = [models.UniqueConstraint(fields=["path", "key"], name="pathnode_key_once")]

    def __str__(self):
        return self.title


# ── Learning: books, courses, talks and docs ──────────────────────────────
class LearningKind(models.TextChoices):
    BOOK = "book", _("Book")
    COURSE = "course", _("Course")
    VIDEO = "video", _("Video / talk")
    ARTICLE = "article", _("Article / blog")
    DOCS = "docs", _("Docs / tutorial")
    PODCAST = "podcast", _("Podcast")
    PAPER = "paper", _("Paper")
    OTHER = "other", _("Other")


class LearningStatus(models.TextChoices):
    QUEUED = "queued", _("Want to")
    ACTIVE = "active", _("In progress")
    DONE = "done", _("Finished")
    DROPPED = "dropped", _("Dropped")


class LearningUnit(models.TextChoices):
    PAGES = "pages", _("pages")
    CHAPTERS = "chapters", _("chapters")
    LESSONS = "lessons", _("lessons")
    VIDEOS = "videos", _("videos")
    MINUTES = "minutes", _("minutes")
    PERCENT = "percent", _("%")


class LearningItem(models.Model):
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Title"), max_length=250)
    kind = models.CharField(_("Kind"), max_length=10, choices=LearningKind.choices, default=LearningKind.BOOK)
    url = models.URLField(_("Link"), max_length=500, blank=True)
    author = models.CharField(_("Author / source"), max_length=150, blank=True)
    status = models.CharField(_("Status"), max_length=10, choices=LearningStatus.choices, default=LearningStatus.QUEUED, db_index=True)
    unit = models.CharField(_("Progress in"), max_length=10, choices=LearningUnit.choices, default=LearningUnit.PAGES)
    progress = models.PositiveIntegerField(_("Done so far"), default=0)
    total = models.PositiveIntegerField(_("Out of"), null=True, blank=True, help_text=_("Pages in the book, lessons in the course…"))
    rating = models.PositiveSmallIntegerField(_("Rating"), null=True, blank=True, validators=[MinValueValidator(1), MaxValueValidator(5)])
    takeaways = models.TextField(_("Takeaways"), blank=True, help_text=_("What you learnt, in your own words. Markdown works."))
    tags = models.ManyToManyField(Tag, blank=True, related_name="learning", verbose_name=_("Tags"))
    goal = models.ForeignKey(Goal, on_delete=models.SET_NULL, null=True, blank=True, related_name="learning", verbose_name=_("Goal"))
    started_on = models.DateField(_("Started"), null=True, blank=True)
    finished_on = models.DateField(_("Finished"), null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Learning item"), _("Learning")
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["owner", "status"])]

    def __str__(self):
        return self.title

    @property
    def percent(self):
        if self.status == LearningStatus.DONE:
            return 100
        if self.unit == LearningUnit.PERCENT:
            return min(self.progress, 100)
        return min(round(100 * self.progress / self.total), 100) if self.total else 0

    @property
    def link_label(self):
        return link_label(self.url)


# ── Diagrams: mind maps, system design boards and text diagrams ─────────────
class DiagramKind(models.TextChoices):
    MINDMAP = "mindmap", _("Mind map")
    SYSTEM = "system", _("System design")
    DRAWING = "drawing", _("Free drawing")
    FLOWCHART = "flowchart", _("Flowchart")
    SEQUENCE = "sequence", _("Sequence diagram")
    ER = "er", _("Database (ER) diagram")
    CLASS = "class", _("Class diagram")
    STATE = "state", _("State diagram")
    GANTT = "gantt", _("Gantt chart")
    TIMELINE = "timeline", _("Timeline")
    JOURNEY = "journey", _("User journey")
    C4 = "c4", _("C4 context")
    ARCHITECTURE = "architecture", _("Cloud architecture")
    BLOCK = "block", _("Block diagram")
    GITGRAPH = "gitgraph", _("Git branches")
    PIE = "pie", _("Pie chart")
    QUADRANT = "quadrant", _("Priority matrix")
    XYCHART = "xychart", _("Bar & line chart")
    SANKEY = "sankey", _("Sankey (flows)")


# Drawn with the mouse or a finger (their shapes are kept in `data`); every
# other kind is written as Mermaid text (`source`) and drawn by the browser.
VISUAL_KINDS = (DiagramKind.MINDMAP, DiagramKind.SYSTEM, DiagramKind.DRAWING)
# Text diagrams that can also be drawn by dragging shapes: the shapes are kept
# in `data["draw"]` and the text follows them.
DRAG_KINDS = (DiagramKind.FLOWCHART, DiagramKind.STATE, DiagramKind.CLASS, DiagramKind.ER)


class Diagram(models.Model):
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Title"), max_length=200)
    kind = models.CharField(_("Kind"), max_length=12, choices=DiagramKind.choices, default=DiagramKind.MINDMAP)
    source = models.TextField(_("Diagram text"), blank=True, help_text="Mermaid text, for the written kinds.")
    data = models.JSONField(default=dict, blank=True, help_text="Nodes and links, for mind maps and system design boards.")
    notes = models.TextField(_("Notes"), blank=True, help_text=_("Requirements, decisions, trade-offs… Markdown works."))
    preview = models.TextField(blank=True, help_text="An SVG picture of the diagram, drawn by the browser on save, for the list.")
    project = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name="diagrams", verbose_name=_("Project"))
    is_pinned = models.BooleanField(_("Pinned"), default=False)
    is_archived = models.BooleanField(_("Archived"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Diagram"), _("Diagrams")
        ordering = ["-is_pinned", "-updated_at"]
        indexes = [models.Index(fields=["owner", "is_archived", "kind"])]

    def __str__(self):
        return self.title

    @property
    def is_visual(self):
        return self.kind in VISUAL_KINDS


class DiagramVersion(models.Model):
    """An earlier state of a diagram, kept so it can be brought back: taken
    by itself before a new round of editing, or on purpose with a name."""
    diagram = models.ForeignKey(Diagram, on_delete=models.CASCADE, related_name="versions")
    name = models.CharField(_("Name"), max_length=120, blank=True, help_text="Given by hand; empty for automatic copies.")
    title = models.CharField(max_length=200)
    source = models.TextField(blank=True)
    data = models.JSONField(default=dict, blank=True)
    notes = models.TextField(blank=True)
    preview = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return self.name or f"{self.title} @ {self.created_at:%Y-%m-%d %H:%M}"


def note_image_path(instance, filename):
    import uuid
    ext = os.path.splitext(filename)[1].lower()[:6] or ".png"
    return f"work/images/{instance.owner_id}/{uuid.uuid4().hex}{ext}"


class NoteImage(models.Model):
    """A picture pasted or dropped into a note. Served only to its owner
    (views.note_image_view), never as a public media address."""
    owner = models.ForeignKey(**OWNER)
    note = models.ForeignKey(Note, on_delete=models.SET_NULL, null=True, blank=True, related_name="images")
    file = models.FileField(upload_to=note_image_path)
    name = models.CharField(max_length=200, blank=True)
    size = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name or self.file.name


def task_file_path(instance, filename):
    import uuid
    ext = os.path.splitext(filename)[1].lower()[:10]
    return f"work/files/{instance.owner_id}/{uuid.uuid4().hex}{ext}"


class TaskFile(models.Model):
    """A file kept with a task — a brief, a design, a PDF, a spreadsheet.
    Served only to its owner (views.task_file_view), never as a public media address."""
    IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp")

    owner = models.ForeignKey(**OWNER)
    task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name="files")
    file = models.FileField(upload_to=task_file_path)
    name = models.CharField(max_length=200)
    size = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return self.name

    @property
    def ext(self):
        return os.path.splitext(self.file.name)[1].lower()

    @property
    def is_image(self):
        return self.ext in self.IMAGE_EXTS


class NoteVersion(models.Model):
    """An earlier state of a note, kept before each new round of editing (note_history.py).

    `added`/`removed`/`sections` say what changed from the copy before it to this one (worked out once, then kept);
    a pinned copy is kept for good — it never runs out or thins out."""
    class Reason(models.TextChoices):
        WRITING = "", _("While writing")
        SAVED = "saved", _("Saved by you")
        RESTORE = "restore", _("Before bringing back an older version")
        CONFLICT = "conflict", _("Changed in two places at once")
        LINK = "link", _("A linked note was renamed")

    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name="versions")
    title = models.CharField(max_length=200, blank=True)
    body = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    reason = models.CharField(max_length=10, choices=Reason.choices, blank=True, default="")
    pinned = models.BooleanField(default=False, help_text="Kept for good: never deleted when older than the note's history time.")
    label = models.CharField(max_length=80, blank=True, default="", help_text="A name for it: “Before the rewrite”.")
    added = models.PositiveIntegerField(null=True, blank=True, help_text="Words added since the copy before it (empty: not worked out yet).")
    removed = models.PositiveIntegerField(null=True, blank=True)
    sections = models.JSONField(default=dict, blank=True, help_text="What changed, in short: {\"title\": true if the title did, \"under\": [headings]}.")

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.title or self.note_id} @ {self.created_at:%Y-%m-%d %H:%M}"


# ── Flashcards: remember what you learn (spaced repetition) ─────────────────
class Deck(models.Model):
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Name"), max_length=120)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.TEAL)
    description = models.TextField(_("About this deck"), blank=True)
    learning = models.ForeignKey(LearningItem, on_delete=models.SET_NULL, null=True, blank=True, related_name="decks",
                                 verbose_name=_("From what you're learning"))
    new_per_day = models.PositiveSmallIntegerField(_("New cards a day"), default=20, validators=[MaxValueValidator(500)],
                                                   help_text=_("How many cards you haven't seen yet come up each day."))
    is_archived = models.BooleanField(_("Archived"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Deck"), _("Decks")
        ordering = ["is_archived", "name"]

    def __str__(self):
        return self.name


class Card(models.Model):
    """One question and its answer. `due`, `interval` (days) and `ease` say
    when it comes up next: sooner when it was hard, later when it was easy."""
    owner = models.ForeignKey(**OWNER)
    deck = models.ForeignKey(Deck, on_delete=models.CASCADE, related_name="cards", verbose_name=_("Deck"))
    front = models.TextField(_("Question"))
    back = models.TextField(_("Answer"), blank=True)
    due = models.DateField(_("Next review"), default=timezone.localdate, db_index=True)
    interval = models.PositiveIntegerField(default=0, help_text="Days until the next review.")
    ease = models.FloatField(default=2.5)
    reps = models.PositiveIntegerField(default=0, help_text="Times answered right in a row.")
    lapses = models.PositiveIntegerField(default=0, help_text="Times forgotten.")
    last_reviewed = models.DateTimeField(null=True, blank=True)
    is_suspended = models.BooleanField(_("Paused"), default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Flashcard"), _("Flashcards")
        ordering = ["due", "pk"]
        indexes = [models.Index(fields=["owner", "is_suspended", "due"])]

    def __str__(self):
        return self.front[:60]

    @property
    def is_new(self):
        return self.last_reviewed is None


class CardReview(models.Model):
    """One answer in a review: kept for the streak and the "how am I doing" numbers."""
    owner = models.ForeignKey(**OWNER)
    card = models.ForeignKey(Card, on_delete=models.CASCADE, related_name="reviews")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    interval = models.PositiveIntegerField(default=0)
    before = models.JSONField(default=dict, blank=True, help_text="The card's schedule before this answer, so it can be undone.")
    reviewed_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-reviewed_at"]


# ── Interview prep: a question bank to practise and be tested on ─────────────
class PrepTopic(models.Model):
    """A subject to prepare: Python, SQL, System design, Behavioural…"""
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Topic"), max_length=80)
    code = models.CharField(_("Short code"), max_length=6, blank=True,
                            help_text=_("Starts each question's number, like PY in PY-2.3. Made from the name when left empty."))
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.BLUE)
    description = models.CharField(_("About"), max_length=200, blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Topic"), _("Topics")
        ordering = ["order", "name"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.code = (re.sub(r"[^A-Za-z0-9\u0980-\u09ff]", "", self.code or "")[:6] or topic_code(self.name)).upper()
        super().save(*args, **kwargs)


def topic_code(name):
    """A short code from a topic's name: "SQL & databases" → SQL, "System design" → SD, "Python" → PY."""
    words = re.findall(r"[A-Za-z0-9\u0980-\u09ff]+", name or "")
    if not words:
        return "Q"
    if words[0].isupper() and 2 <= len(words[0]) <= 4:
        return words[0]
    if len(words) > 1:
        return "".join(w[0] for w in words[:3]).upper()
    return words[0][:2].upper()


class PrepSection(models.Model):
    """A part of a topic, like a chapter: Basics, Data model, Concurrency… Questions are numbered within it."""
    owner = models.ForeignKey(**OWNER)
    topic = models.ForeignKey(PrepTopic, on_delete=models.CASCADE, related_name="sections", verbose_name=_("Topic"))
    name = models.CharField(_("Section"), max_length=120)
    order = models.PositiveIntegerField(default=0)

    class Meta:
        verbose_name, verbose_name_plural = _("Section"), _("Sections")
        ordering = ["order", "pk"]

    def __str__(self):
        return self.name


class Level(models.TextChoices):
    """Who a question is asked of — separate from how hard it is."""
    ANY = "", _("Any level")
    FRESHER = "fresher", _("Fresher / intern")
    JUNIOR = "junior", _("Junior")
    MID = "mid", _("Mid-level")
    SENIOR = "senior", _("Senior")
    LEAD = "lead", _("Lead / architect")


class QuestionKind(models.TextChoices):
    CHOICE = "choice", _("Multiple choice")
    SHORT = "short", _("Short answer")
    CODE = "code", _("Coding")
    LONG = "long", _("Explain / design")


class Difficulty(models.IntegerChoices):
    EASY = 1, _("Easy")
    MEDIUM = 2, _("Medium")
    HARD = 3, _("Hard")


class Question(models.Model):
    """One question with its model answer. Multiple choice is marked by the app;
    the others are checked against the answer (and its key points) by you.
    The schedule fields work as a flashcard's do (cards.next_state)."""
    owner = models.ForeignKey(**OWNER)
    topic = models.ForeignKey(PrepTopic, on_delete=models.CASCADE, related_name="questions", verbose_name=_("Topic"))
    section = models.ForeignKey(PrepSection, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions", verbose_name=_("Section"))
    order = models.PositiveIntegerField(_("Position"), default=0, db_index=True)
    kind = models.CharField(_("Type"), max_length=8, choices=QuestionKind.choices, default=QuestionKind.SHORT)
    difficulty = models.PositiveSmallIntegerField(_("Difficulty"), choices=Difficulty.choices, default=Difficulty.MEDIUM)
    level = models.CharField(_("Level"), max_length=8, choices=Level.choices, default=Level.ANY, blank=True)
    prompt = models.TextField(_("Question"), help_text=_("Markdown works: `code`, ```code blocks```, lists, tables."))
    answer = models.TextField(_("Answer"), blank=True, help_text=_("The model answer or solution. Markdown works."))
    key_points = models.TextField(_("Key points"), blank=True,
                                  help_text=_("One per line: what a good answer must mention. You tick the ones you got when you check yourself."))
    options = models.JSONField(_("Choices"), default=list, blank=True, help_text='Multiple choice: [{"text": "…", "correct": true}, …]')
    explanation = models.TextField(_("Why"), blank=True, help_text=_("Why the answer is right — shown after you answer."))
    language = models.CharField(_("Language"), max_length=20, blank=True, help_text=_("For coding questions: python, javascript, sql…"))
    starter = models.TextField(_("Starting code"), blank=True, help_text=_("Code to begin from, for coding questions."))
    tests = models.TextField(_("Checks"), blank=True,
                             help_text=_("For Run: Python or JavaScript asserts run after your code; for SQL, the tables and rows to make first "
                                         "(your result is compared with the model answer's)."))
    hints = models.TextField(_("Hints"), blank=True, help_text=_("One per line, from a nudge to nearly the answer. Shown one at a time."))
    source = models.URLField(_("Link"), max_length=500, blank=True, help_text=_("Where it's from: LeetCode, a blog, the docs…"))
    companies = models.CharField(_("Asked at"), max_length=200, blank=True, help_text=_("Companies known to ask it, separated by commas."))
    tags = models.ManyToManyField(Tag, blank=True, related_name="questions", verbose_name=_("Tags"))
    notes = models.TextField(_("My notes"), blank=True)
    is_starred = models.BooleanField(_("Starred"), default=False)
    # The schedule (spaced repetition) and the numbers
    due = models.DateField(default=timezone.localdate, db_index=True)
    interval = models.PositiveIntegerField(default=0)
    ease = models.FloatField(default=2.5)
    reps = models.PositiveIntegerField(default=0)
    lapses = models.PositiveIntegerField(default=0)
    last_reviewed = models.DateTimeField(null=True, blank=True)
    last_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    right = models.PositiveIntegerField(default=0, help_text="Answers rated Good or Easy (or a right choice).")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    MASTERED = 21     # days between reviews from which it counts as mastered

    class Meta:
        verbose_name, verbose_name_plural = _("Question"), _("Questions")
        # the sequence: topic by topic, questions outside a section first, then section by section, each in its order
        ordering = ["topic__order", "topic__name", "topic_id", models.F("section__order").asc(nulls_first=True), "section_id", "order", "pk"]
        indexes = [models.Index(fields=["owner", "due"])]

    def __str__(self):
        return self.prompt[:60]

    @property
    def is_new(self):
        return self.last_reviewed is None

    @property
    def status(self):
        """'new', 'weak' (last answer wrong), 'mastered' (comes back in three weeks or more) or 'learning'."""
        if self.last_reviewed is None:
            return "new"
        if self.last_rating == 1:
            return "weak"
        return "mastered" if self.interval >= self.MASTERED else "learning"

    @property
    def status_label(self):
        return {"new": _("New"), "weak": _("Weak"), "mastered": _("Mastered"), "learning": _("Learning")}[self.status]

    @property
    def accuracy(self):
        return round(100 * self.right / self.attempts) if self.attempts else None

    @property
    def points_list(self):
        return [p.strip(" -*•\t") for p in self.key_points.splitlines() if p.strip(" -*•\t")]

    @property
    def hint_list(self):
        return [h.strip(" -*•\t") for h in self.hints.splitlines() if h.strip(" -*•\t")]

    @property
    def company_list(self):
        return [c.strip() for c in self.companies.split(",") if c.strip()]

    @property
    def title(self):
        """The first line of the question, without Markdown marks — for lists."""
        first = next((ln for ln in self.prompt.splitlines() if ln.strip() and not ln.strip().startswith("```")), self.prompt)
        return re.sub(r"[#*_`>]+", "", first).strip()[:160]


class PrepExam(models.Model):
    """A timed mock exam: its questions, what you answered, and the score once marked."""
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Name"), max_length=120)
    question_ids = models.JSONField(default=list)
    minutes = models.PositiveSmallIntegerField(_("Time (minutes)"), default=30, validators=[MinValueValidator(1), MaxValueValidator(600)])
    answers = models.JSONField(default=dict, blank=True, help_text='{question id: {"choice": [0, 2], "text": "…", "flag": true}}')
    marks = models.JSONField(default=dict, blank=True, help_text="{question id: 0–1}: what each answer scored.")
    started_at = models.DateTimeField(default=timezone.now)
    finished_at = models.DateTimeField(null=True, blank=True)
    graded_at = models.DateTimeField(null=True, blank=True)
    score = models.FloatField(null=True, blank=True, help_text="0–100, once every answer is marked.")

    class Meta:
        verbose_name, verbose_name_plural = _("Mock exam"), _("Mock exams")
        ordering = ["-started_at"]

    def __str__(self):
        return self.title

    @property
    def ends_at(self):
        return self.started_at + timedelta(minutes=self.minutes)

    def backup_ids(self, new_id):
        """After a restore with new ids (core/relink.py): its questions, answers and marks by the new ids."""
        from apps.core.relink import new_ids

        label = "productivity.question"

        def keyed(d):
            out = {}
            for k, v in (d or {}).items():
                new = new_id(label, int(k)) if str(k).isdigit() else None
                if new is not None:
                    out[str(new)] = v
            return out

        self.question_ids = new_ids(self.question_ids, label, new_id)
        self.answers, self.marks = keyed(self.answers), keyed(self.marks)
        return ["question_ids", "answers", "marks"]


class PrepAttempt(models.Model):
    """One answer to a question (in practice or in an exam): for the numbers and the history."""
    owner = models.ForeignKey(**OWNER)
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name="history")
    exam = models.ForeignKey(PrepExam, on_delete=models.CASCADE, null=True, blank=True, related_name="attempts")
    rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(4)])
    score = models.FloatField(default=0, help_text="0–1: right, partly, wrong.")
    seconds = models.PositiveIntegerField(default=0)
    response = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at"]


# ── Exam notes: questions and answers written down to revise before an exam ──
class ExamSubject(models.Model):
    """A subject to revise (Physics, AWS exam, Chapter 4…): a plain list of
    questions and answers. No scheduling — read them, or flip through them."""
    owner = models.ForeignKey(**OWNER)
    name = models.CharField(_("Subject"), max_length=120)
    exam_date = models.DateField(_("Exam date"), null=True, blank=True, help_text=_("Optional: shows how many days are left."))
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, default=Color.PURPLE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Subject"), _("Subjects")
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name

    @property
    def days_left(self):
        return (self.exam_date - timezone.localdate()).days if self.exam_date else None


class ExamCategory(models.Model):
    """A person's own tree of categories, shared by all their subjects (Backend › Databases › Indexing). Where a
    chapter is the one place a question has in a subject's order, a question can be in any number of these, or
    none; a category's questions are also those of the categories under it (exam.branch). Notes have their own
    tree (NoteCategory)."""
    owner = models.ForeignKey(**OWNER)
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, blank=True, related_name="children", verbose_name=_("Inside"))
    name = models.CharField(_("Name"), max_length=80)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Exam category"), _("Exam categories")
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class ExamNote(models.Model):
    """One question and its answer (Markdown). `order` is its place in the
    subject; a chapter's questions are shown together, chapters in the order
    their first question comes."""
    owner = models.ForeignKey(**OWNER)
    subject = models.ForeignKey(ExamSubject, on_delete=models.CASCADE, related_name="notes", verbose_name=_("Subject"))
    chapter = models.CharField(_("Chapter"), max_length=120, blank=True, help_text=_("Optional: questions with the same chapter are shown together."))
    section = models.CharField(_("Section"), max_length=120, blank=True, default="",
                               help_text=_("Optional: a part of the chapter — questions with the same section are shown together in it."))
    categories = models.ManyToManyField(ExamCategory, blank=True, related_name="notes", verbose_name=_("Categories"))
    question = models.TextField(_("Question"))
    answer = models.TextField(_("Answer"), blank=True)
    is_starred = models.BooleanField(_("Important"), default=False)
    is_known = models.BooleanField(_("I know it"), default=False)
    color = models.CharField(_("Colour"), max_length=10, choices=Color.choices, blank=True, default="")
    misses = models.PositiveIntegerField(default=0, help_text="Times answered \"Not yet\" in a review.")
    # spaced repetition (as Anki): when it should come back, and how many days the last gap was
    due_on = models.DateField(_("Due"), null=True, blank=True, db_index=True)
    interval = models.PositiveSmallIntegerField(default=0, help_text="Days until it comes back after the last “I knew it”.")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Exam question"), _("Exam questions")
        ordering = ["subject_id", "order", "pk"]

    def __str__(self):
        return self.question[:60]


class ReadingProgress(models.Model):
    """How far a chapter has been read in the Reader: a note (read on its own or as a chapter of its category), or
    one chapter of an exam subject. Where you stopped, whether it's done, the time spent, and one line to remember."""
    owner = models.ForeignKey(**OWNER)
    note = models.ForeignKey(Note, on_delete=models.CASCADE, null=True, blank=True, related_name="readings")
    subject = models.ForeignKey(ExamSubject, on_delete=models.CASCADE, null=True, blank=True, related_name="readings")
    chapter = models.CharField(max_length=120, blank=True, help_text="An exam subject's chapter (its name; empty: no chapter; "
                               "“name#2”: the second part of a long one) — or, for a note read in parts, which part (“3”; empty: the whole note).")
    book = models.ForeignKey(NoteCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
                             help_text="The category it was last read in as a book (to go back to it).")
    position = models.FloatField(default=0, help_text="How far down it was read: 0 to 1.")
    done = models.BooleanField(default=False)
    done_at = models.DateTimeField(null=True, blank=True)
    seconds = models.PositiveIntegerField(default=0)
    takeaway = models.CharField(_("One line to remember"), max_length=300, blank=True)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)

    class Meta:
        ordering = ["-updated_at"]
        constraints = [
            models.UniqueConstraint(fields=["owner", "note", "chapter"], condition=models.Q(note__isnull=False), name="reading_one_per_note_part"),
            models.UniqueConstraint(fields=["owner", "subject", "chapter"], condition=models.Q(subject__isnull=False), name="reading_one_per_chapter"),
        ]


class ReadingDay(models.Model):
    """Minutes read on a day (the Reader's daily goal and streak)."""
    owner = models.ForeignKey(**OWNER)
    day = models.DateField()
    seconds = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-day"]
        constraints = [models.UniqueConstraint(fields=["owner", "day"], name="reading_one_row_a_day")]


class HighlightReview(models.Model):
    """When a highlight (highlights.py: it's in the note's or the answer's own text) comes back to be read again. Known by its words, so
    another colour, a thought or a move in the text doesn't forget it; one changed is a new one."""
    owner = models.ForeignKey(**OWNER)
    note = models.ForeignKey(Note, on_delete=models.CASCADE, null=True, blank=True, related_name="highlight_reviews")
    answer = models.ForeignKey(ExamNote, on_delete=models.CASCADE, null=True, blank=True, related_name="highlight_reviews")
    key = models.CharField(max_length=32, help_text="highlights.key_of its words.")
    interval = models.PositiveSmallIntegerField(default=0, help_text="Days until it comes back after the last look.")
    due_on = models.DateField(db_index=True)
    seen_at = models.DateTimeField(default=timezone.now)
    is_left_out = models.BooleanField(default=False, help_text="Not to be revised: it stays highlighted.")
    before = models.JSONField(default=dict, blank=True, help_text="How it was before the last answer, for Undo.")

    class Meta:
        ordering = ["due_on", "pk"]
        constraints = [
            models.UniqueConstraint(fields=["note", "key"], condition=models.Q(note__isnull=False), name="highlight_one_per_note"),
            models.UniqueConstraint(fields=["answer", "key"], condition=models.Q(answer__isnull=False), name="highlight_one_per_answer"),
        ]


class ExamNoteVersion(models.Model):
    """An earlier state of a question and its answer (see exam.remember)."""
    note = models.ForeignKey(ExamNote, on_delete=models.CASCADE, related_name="versions")
    question = models.TextField(blank=True)
    answer = models.TextField(blank=True)
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["-created_at", "-pk"]

    def __str__(self):
        return f"{self.note_id} @ {self.created_at:%Y-%m-%d %H:%M}"


# ── The job search (as Huntr or Teal): applications by stage, their interview rounds, and STAR stories ──
class JobStage(models.TextChoices):
    WISHLIST = "wishlist", _("Wishlist")
    APPLIED = "applied", _("Applied")
    SCREEN = "screen", _("Screening")           # a recruiter call or an online test
    INTERVIEW = "interview", _("Interviewing")
    OFFER = "offer", _("Offer")
    ACCEPTED = "accepted", _("Accepted")
    CLOSED = "closed", _("Closed")              # turned down, withdrawn or no answer


OPEN_STAGES = (JobStage.APPLIED, JobStage.SCREEN, JobStage.INTERVIEW, JobStage.OFFER)


class JobApplication(models.Model):
    """One job: the company, the role and where it stands. `next_step` and `next_on` are what to do next
    and when (follow up, send the take-home…) — shown on Today when the day comes."""
    owner = models.ForeignKey(**OWNER)
    company = models.CharField(_("Company"), max_length=120)
    role = models.CharField(_("Role"), max_length=160)
    stage = models.CharField(_("Stage"), max_length=10, choices=JobStage.choices, default=JobStage.WISHLIST, db_index=True)
    url = models.URLField(_("Job posting"), max_length=500, blank=True)
    location = models.CharField(_("Location"), max_length=120, blank=True, help_text=_("City, or Remote."))
    salary = models.CharField(_("Salary"), max_length=80, blank=True, help_text=_("The range posted, or the offer."))
    source = models.CharField(_("Found on"), max_length=80, blank=True, help_text=_("LinkedIn, a referral, the company's site…"))
    contact = models.CharField(_("Contact"), max_length=200, blank=True, help_text=_("Recruiter or referrer: name, email, LinkedIn."))
    interest = models.PositiveSmallIntegerField(_("How much you want it"), default=3, validators=[MinValueValidator(1), MaxValueValidator(5)])
    applied_on = models.DateField(_("Applied on"), null=True, blank=True)
    next_step = models.CharField(_("Next step"), max_length=200, blank=True, help_text=_("Follow up, send the take-home, prepare system design…"))
    next_on = models.DateField(_("Next step on"), null=True, blank=True, db_index=True)
    description = models.TextField(_("Job description"), blank=True, help_text=_("Paste it: the skills it asks for are what to prepare."))
    notes = models.TextField(_("Notes"), blank=True, help_text=_("Why this company, what you found out, questions to ask them."))
    closed_reason = models.CharField(_("Why it closed"), max_length=120, blank=True)
    # An offer, in numbers, to compare with the others (a year's worth of each)
    offer_currency = models.CharField(_("Currency"), max_length=8, blank=True, help_text=_("BDT, USD… Offers can only be added up in the same one."))
    offer_base = models.DecimalField(_("Base pay a year"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    offer_bonus = models.DecimalField(_("Bonus a year"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)])
    offer_equity = models.DecimalField(_("Stock a year"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
                                       help_text=_("The grant divided by its vesting years."))
    offer_signing = models.DecimalField(_("Joining bonus"), max_digits=12, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(0)],
                                        help_text=_("One time, counted in the first year only."))
    offer_deadline = models.DateField(_("Answer by"), null=True, blank=True, db_index=True)
    offer_notes = models.CharField(_("About the offer"), max_length=300, blank=True, help_text=_("Leave, remote days, insurance, growth…"))
    order = models.PositiveIntegerField(default=0)
    stage_changed_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Job application"), _("Job applications")
        ordering = ["order", "-updated_at", "pk"]

    def __str__(self):
        return f"{self.role} · {self.company}"

    @property
    def is_open(self):
        return self.stage in OPEN_STAGES

    @property
    def yearly_pay(self):
        """What a normal year pays; None until the offer's base pay is written."""
        if self.offer_base is None:
            return None
        return self.offer_base + (self.offer_bonus or 0) + (self.offer_equity or 0)

    @property
    def first_year_pay(self):
        return None if self.yearly_pay is None else self.yearly_pay + (self.offer_signing or 0)

    def days_quiet(self, today=None):
        """Days since it last moved — an application with no answer for two weeks wants a follow-up."""
        return ((today or timezone.localdate()) - timezone.localdate(self.stage_changed_at)).days


class RoundKind(models.TextChoices):
    RECRUITER = "recruiter", _("Recruiter call")
    TEST = "test", _("Online test")
    TECHNICAL = "technical", _("Technical / coding")
    DESIGN = "design", _("System design")
    BEHAVIOURAL = "behavioural", _("Behavioural")
    TAKEHOME = "takehome", _("Take-home")
    MANAGER = "manager", _("Hiring manager")
    ONSITE = "onsite", _("Onsite / final")
    OTHER = "other", _("Other")


class RoundResult(models.TextChoices):
    WAITING = "", _("Waiting")
    PASSED = "passed", _("Passed")
    FAILED = "failed", _("Didn't pass")


class JobRound(models.Model):
    """One interview round of an application: when, with whom, the questions asked and how it went."""
    application = models.ForeignKey(JobApplication, on_delete=models.CASCADE, related_name="rounds", verbose_name=_("Application"))
    kind = models.CharField(_("Round"), max_length=12, choices=RoundKind.choices, default=RoundKind.TECHNICAL)
    at = models.DateTimeField(_("When"), null=True, blank=True)
    with_whom = models.CharField(_("With"), max_length=160, blank=True)
    result = models.CharField(_("Result"), max_length=8, choices=RoundResult.choices, blank=True, default="")
    questions = models.TextField(_("Questions asked"), blank=True, help_text=_("One a line — they can go into your question bank."))
    notes = models.TextField(_("How it went"), blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Interview round"), _("Interview rounds")
        ordering = [models.F("at").asc(nulls_last=True), "pk"]

    def __str__(self):
        return f"{self.get_kind_display()} · {self.application.company}"

    @property
    def question_list(self):
        return [q.strip(" -*•\t") for q in self.questions.splitlines() if q.strip(" -*•\t")]


class Story(models.Model):
    """A behavioural story told the STAR way — what happened, what you had to do, what you did, what came
    of it — tagged with what it shows (leadership, conflict…), so one is ready for any "Tell me about a time…"."""
    owner = models.ForeignKey(**OWNER)
    title = models.CharField(_("Title"), max_length=160, help_text=_("A few words to recall it by: “The payments outage”."))
    situation = models.TextField(_("Situation"), blank=True, help_text=_("Where and when: the team, the project, what was at stake."))
    task = models.TextField(_("Task"), blank=True, help_text=_("What you had to do — your part, not the team's."))
    action = models.TextField(_("Action"), blank=True, help_text=_("What you did, step by step. Say “I”."))
    result = models.TextField(_("Result"), blank=True, help_text=_("What came of it — with numbers — and what you learnt."))
    competencies = models.JSONField(_("Shows"), default=list, blank=True)
    is_starred = models.BooleanField(_("Favourite"), default=False)
    practised = models.PositiveIntegerField(default=0)
    practised_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name, verbose_name_plural = _("Story"), _("Stories")
        ordering = ["-is_starred", "-updated_at", "pk"]

    def __str__(self):
        return self.title
