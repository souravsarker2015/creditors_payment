"""Your own thought on a highlight, reading highlights again (a few a day), and the plan of the days before an exam."""

import datetime as dt
import json
import re
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from .. import emails, exam, highlights, services
from ..models import ExamNote, ExamSubject, HighlightReview, Note, WorkSettings
from ..templatetags.work import note_preview
from .test_highlights import Base

DAY = dt.date(2026, 12, 31)


class ThoughtTextTests(SimpleTestCase):
    def test_found_with_the_highlight(self):
        text = "A ==first=={>> why it matters <<} and =={green}second== end"
        self.assertEqual([(text[a:z], c, n) for _s, _e, a, z, c, n in highlights.spans(text)], [("first", "yellow", "why it matters"), ("second", "green", "")])
        s, e = highlights.spans(text)[0][:2]
        self.assertEqual(text[s:e], "==first=={>> why it matters <<}")

    def test_what_is_in_it_starts_nothing_outside(self):
        text = "==a=={>>costs $5 `x <b> ==no==<<} then ==b== and `code` $y$"
        self.assertEqual([text[a:z] for _s, _e, a, z, _c, _n in highlights.spans(text)], ["a", "b"])

    def test_bare_takes_it_off_too(self):
        self.assertEqual(highlights.bare("x ==a=={>>t<<} y =={pink}b== z"), "x a y b z")

    def test_put_changed_and_taken_off(self):
        text = "x ==a== y ==b=="
        one = highlights.with_thought(text, 1, "b", "think\n of it")
        self.assertEqual(one, "x ==a== y ==b=={>>think of it<<}")
        self.assertEqual(highlights.with_thought(one, 1, "b", "other"), "x ==a== y ==b=={>>other<<}")
        self.assertEqual(highlights.with_thought(one, 1, "b", ""), text)
        self.assertEqual(highlights.with_thought(one, 0, "b", "moved"), "x ==a== y ==b=={>>moved<<}")       # (found by its words when the order changed)
        self.assertIsNone(highlights.with_thought(text, 0, "gone", "t"))

    def test_nothing_in_it_ends_it_or_cuts_a_table(self):
        self.assertEqual(highlights.tidy_thought("a <<} b | c\r\nd"), "a ‹‹} b ｜ c d")
        self.assertEqual(len(highlights.tidy_thought("x" * 900)), highlights.MAX_THOUGHT)


class ThoughtTests(Base):
    def test_written_in_the_reader(self):
        was = "Nothing runs until you need the rows."
        r = self.mark(kind="note", id=self.n.pk, was=was, now="==Nothing runs== until you need the rows.".replace("runs==", "runs=={>>lazy<<}"), line=2)
        self.assertEqual(r.status_code, 200)
        self.n.refresh_from_db()
        self.assertIn("==Nothing runs=={>>lazy<<} until", self.n.body)

    def test_nowhere_among_the_words(self):
        self.n.body = "==Nothing runs=={>>secret thought<<} until.\n\n- [ ] ==call the bank=={>>before noon<<} today"
        self.n.save()
        self.assertNotIn("secret", str(note_preview(self.n)))
        self.q1.answer = "==A key=={>>secret thought<<} names a row."
        self.assertNotIn("secret", exam.plain(self.q1.answer))
        task = services.note_todos_to_tasks(self.me, self.n)[0]
        self.assertNotIn("before noon", task.title)
        self.n.refresh_from_db()
        self.assertIn("before noon", self.n.body)            # (but it isn't lost)

    def test_from_the_list(self):
        self.n.body = "==Nothing runs== until ==the rows==."
        self.n.save()
        r = self.client.post(reverse("work:api_highlight"), {"action": "think", "kind": "note", "id": self.n.pk, "n": 1, "words": "the rows", "note": "a queryset"})
        self.assertEqual(r.json(), {"ok": True, "note": "a queryset"})
        page = self.client.get(reverse("work:highlights"))
        self.assertContains(page, 'data-note="a queryset"')
        self.assertContains(self.client.get(reverse("work:highlights"), {"q": "queryset"}), "the rows")          # found by it as well
        self.assertIn("  - 💭 a queryset", self.client.get(reverse("work:highlights_export")).content.decode())
        r = self.client.post(reverse("work:api_highlight"), {"action": "think", "kind": "note", "id": self.n.pk, "n": 1, "words": "not there", "note": "x"})
        self.assertEqual(r.status_code, 409)

    def test_nobody_elses(self):
        other = User.objects.create_user("other", password="Str0ng-pass-123")
        n = Note.objects.create(owner=other, title="T", body="==mine==")
        for action in ("think", "got", "out", "back"):
            r = self.client.post(reverse("work:api_highlight"), {"action": action, "kind": "note", "id": n.pk, "words": "mine", "note": "x", "key": highlights.key_of("mine")})
            self.assertEqual(r.status_code, 404, action)
        n.refresh_from_db()
        self.assertEqual(n.body, "==mine==")
        self.assertFalse(HighlightReview.objects.exists())


class ReviseTests(Base):
    def setUp(self):
        super().setUp()
        self.n.body = "\n\n".join(f"==thing number {i}== is here." for i in range(12))
        self.n.save()
        self.q1.answer = "==A key names a row.=={>>like an ID card<<}"
        self.q1.save()
        self.url = reverse("work:highlights_revise")

    def rows(self, **query):
        html = self.client.get(self.url, query).content.decode()
        return json.loads(re.search(r'<script id="hl-data"[^>]*>(.*?)</script>', html, re.S)[1])["rows"]

    def answer(self, row, action):
        return self.client.post(reverse("work:api_highlight"), {"action": action, "kind": row["kind"], "id": row["id"], "key": row["key"]})

    def test_a_few_a_day_the_same_all_day(self):
        rows = self.rows()
        self.assertEqual(len(rows), 5)
        self.assertEqual([r["key"] for r in rows], [r["key"] for r in self.rows()])
        self.answer(rows[0], "got")
        self.assertEqual([r["key"] for r in self.rows()], [r["key"] for r in rows[1:]])
        self.assertEqual(len(self.rows(more=1)), 9)

    def test_it_comes_back_later_the_better_its_known(self):
        row = self.rows()[0]
        today = timezone.localdate()
        note = ExamNote.objects.get(pk=row["id"]) if row["kind"] == "exam" else self.n
        days = []
        for _ in range(4):
            days.append((highlights.looked(self.me, note, row["key"], "got").due_on - today).days)
        self.assertEqual(days, [3, 7, 16, 35])
        self.assertEqual((highlights.looked(self.me, note, row["key"], "again").due_on - today).days, 1)
        self.assertEqual((highlights.looked(self.me, note, row["key"], "got").due_on - today).days, 3)

    def test_the_ones_due_come_first(self):
        row = self.rows()[4]
        note = ExamNote.objects.get(pk=row["id"]) if row["kind"] == "exam" else self.n
        today = timezone.localdate()
        highlights.looked(self.me, note, row["key"], "again", today=today - dt.timedelta(days=1))
        HighlightReview.objects.update(seen_at=timezone.now() - dt.timedelta(days=1))
        self.assertEqual(self.rows()[0]["key"], row["key"])

    def test_left_out_and_brought_back(self):
        row = self.rows()[0]
        self.answer(row, "out")
        self.assertNotIn(row["key"], [r["key"] for r in self.rows(more=1)])
        self.assertContains(self.client.get(reverse("work:highlights")), "Bring back 1 left out")
        self.client.post(reverse("work:api_highlight"), {"action": "all_back"})
        self.assertFalse(HighlightReview.objects.filter(is_left_out=True).exists())

    def test_the_last_answer_taken_back(self):
        row = self.rows()[0]
        self.answer(row, "got")
        self.answer(row, "back")
        self.assertFalse(HighlightReview.objects.exists())
        self.answer(row, "got")
        first = HighlightReview.objects.get()
        self.answer(row, "again")
        self.answer(row, "back")
        now = HighlightReview.objects.get()
        self.assertEqual((now.interval, now.due_on, now.seen_at), (first.interval, first.due_on, first.seen_at))

    def test_a_colour_or_a_thought_doesnt_start_it_over(self):
        self.assertEqual(highlights.key_of("The **ORM**  is lazy"), highlights.key_of("the ORM is lazy"))

    def test_how_many_a_day_and_none(self):
        self.client.post(reverse("work:api_highlight"), {"action": "goal", "goal": "3"})
        self.assertEqual(len(self.rows()), 3)
        self.client.post(reverse("work:api_highlight"), {"action": "goal", "goal": "0"})
        self.assertEqual(self.rows(), [])
        self.assertNotContains(self.client.get(reverse("work:highlights")), "to read again today")
        self.assertContains(self.client.get(reverse("work:highlights")), "One to remember today")              # (just one to look at)
        self.assertEqual(self.client.post(reverse("work:api_highlight"), {"action": "goal", "goal": "x"}).status_code, 400)

    def test_on_today_and_in_the_morning_email(self):
        self.assertContains(self.client.get(reverse("work:today")), "5 to read again today")
        self.assertEqual(emails.brief(self.me, timezone.localdate()).revise, 5)

    def test_read_aloud_from_the_list(self):
        page = self.client.get(reverse("work:highlights"))
        self.assertContains(page, "whl-player")
        self.assertContains(page, "js/speech.js")
        self.assertContains(page, "Listen from here", count=13 * 2)          # (13 highlights; its name and its tip)

    def test_nothing_highlighted_yet(self):
        self.n.body, self.q1.answer = "plain", "plain"
        self.n.save()
        self.q1.save()
        self.assertContains(self.client.get(self.url), "Nothing to read again today")


class PlanTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_superuser("me", "me@example.com", "Str0ng-pass-123")
        self.client.force_login(self.me)
        self.today = timezone.localdate()
        self.s = ExamSubject.objects.create(owner=self.me, name="Physics", exam_date=self.today + dt.timedelta(days=10))
        ExamNote.objects.bulk_create([ExamNote(owner=self.me, subject=self.s, question=f"Q{i}?", answer="A " * 50, order=i) for i in range(27)])
        self.notes = list(self.s.notes.order_by("order"))

    def set(self, note, **values):
        ExamNote.objects.filter(pk=note.pk).update(**values)

    def test_shared_out_over_the_days_left(self):
        p = exam.plan(self.s)
        self.assertEqual((p["days"], p["left"], p["learn"], p["look"]), (10, 27, 3, 1))              # 9 days to learn, the last to look it all over
        self.assertEqual([r["learn"] for r in p["rows"]], [3] * 9 + [0])
        self.assertTrue(p["rows"][-1]["all"])
        self.assertEqual(p["ids"], [n.pk for n in self.notes[:3]])

    def test_every_question_has_its_day(self):
        for n in (1, 7, 27):
            for days in range(1, 40):
                self.s.exam_date = self.today + dt.timedelta(days=days)
                ids = [x.pk for x in self.notes[:n]]
                self.s.notes.exclude(pk__in=ids).update(is_known=True)
                p = exam.plan(self.s)
                if not p["everything"]:
                    self.assertEqual(sum(r["learn"] for r in p["rows"]), n, (n, days))
                self.assertEqual(len(p["rows"]), days)
                self.s.notes.update(is_known=False)

    def test_the_missed_come_first(self):
        self.set(self.notes[20], misses=1, reviewed_at=timezone.now() - dt.timedelta(days=2))
        self.set(self.notes[22], misses=4, reviewed_at=timezone.now() - dt.timedelta(days=2))
        p = exam.plan(self.s)
        self.assertEqual(p["ids"], [self.notes[22].pk, self.notes[20].pk, self.notes[0].pk])
        self.assertEqual((p["weak"], p["new"]), (2, 1))

    def test_todays_share_gets_done(self):
        url = reverse("work:exam_plan", args=[self.s.pk])
        self.assertContains(self.client.get(url), "Today: 3 questions")
        for n in self.notes[:3]:
            self.set(n, is_known=True, interval=1, reviewed_at=timezone.now(), due_on=self.today + dt.timedelta(days=1))
        p = exam.plan(self.s)
        self.assertEqual((p["ids"], p["learnt"], p["left"]), ([], 3, 24))
        self.assertEqual([r["learn"] for r in p["rows"]], [0] + [3] * 8 + [0])
        self.assertEqual(p["rows"][1]["again"], 3)
        self.assertContains(self.client.get(url), "Today’s share is done")
        self.assertEqual(self.client.get(reverse("work:exam_review", args=[self.s.pk]), {"which": "plan"}).context["data"]["which"], "today")

    def test_a_missed_day_is_shared_out_again(self):
        p = exam.plan(self.s, self.today + dt.timedelta(days=4))
        self.assertEqual((p["days"], p["learn"]), (6, 6))                      # 27 over 5 days

    def test_the_day_before_all_of_it(self):
        self.set(self.notes[0], is_known=True, interval=35, reviewed_at=timezone.now() - dt.timedelta(days=9), due_on=self.today + dt.timedelta(days=30))
        self.s.exam_date = self.today + dt.timedelta(days=1)
        self.assertEqual(exam.plan(self.s)["today"], 27)                       # (the one known too)

    def test_none_without_a_date_ahead(self):
        for day in (None, self.today, self.today - dt.timedelta(days=1)):
            self.s.exam_date = day
            self.s.save()
            self.assertIsNone(exam.plan(self.s))
            self.assertEqual(self.client.get(reverse("work:exam_plan", args=[self.s.pk])).status_code, 200)

    def test_the_date_set_on_the_page(self):
        url, day = reverse("work:exam_plan", args=[self.s.pk]), self.today + dt.timedelta(days=30)
        self.assertContains(self.client.post(url, {"exam_date": day.isoformat()}, follow=True), "shared out over the days left")
        self.s.refresh_from_db()
        self.assertEqual(self.s.exam_date, day)
        self.client.post(url, {"exam_date": "nonsense"})
        self.s.refresh_from_db()
        self.assertEqual(self.s.exam_date, day)
        self.client.post(url, {"exam_date": ""})
        self.s.refresh_from_db()
        self.assertIsNone(self.s.exam_date)

    def test_the_way_to_it(self):
        url = reverse("work:exam_plan", args=[self.s.pk])
        for page in (reverse("work:exam"), reverse("work:exam_subject", args=[self.s.pk])):
            self.assertContains(self.client.get(page), f'href="{url}"')
        self.assertContains(self.client.get(reverse("work:exam")), "?which=plan")
        today = self.client.get(reverse("work:today"))
        self.assertContains(today, "3 questions today")
        self.assertEqual([p["today"] for p in emails.brief(self.me, self.today).shares], [3])

    def test_the_review_goes_through_it(self):
        data = self.client.get(reverse("work:exam_review", args=[self.s.pk]), {"which": "plan"}).context["data"]
        self.assertEqual((data["which"], data["plan"]), ("plan", [n.pk for n in self.notes[:3]]))

    def test_too_many_a_day_is_said(self):
        with mock.patch.object(exam, "TOO_MANY", 2):
            self.set(self.notes[5], is_starred=True)
            page = self.client.get(reverse("work:exam_plan", args=[self.s.pk]))
        self.assertContains(page, "new questions a day: a lot")
        self.assertContains(page, "Review the 1 important")

    def test_nobody_elses(self):
        other = ExamSubject.objects.create(owner=User.objects.create_user("other", password="x"), name="T", exam_date=self.today + dt.timedelta(days=5))
        self.assertEqual(self.client.get(reverse("work:exam_plan", args=[other.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("work:exam_plan", args=[other.pk]), {"exam_date": ""}).status_code, 404)


class SettingsTests(Base):
    def test_kept_when_an_older_page_leaves_it_out(self):
        ws = WorkSettings.for_user(self.me)
        ws.highlights_a_day = 7
        ws.save()
        self.assertContains(self.client.get(reverse("work:settings")), "highlights_a_day")
        self.client.post(reverse("work:settings"), {"day_start": "09:00", "day_end": "18:00"})
        ws.refresh_from_db()
        self.assertEqual(ws.highlights_a_day, 7)


class KeptInTheBackupTests(Base):
    def test_what_was_revised_comes_back_with_its_note_and_answer(self):
        import io
        import zipfile

        self.n.body, self.q1.answer = "==one=={>>why<<}", "==two=="
        self.n.save()
        self.q1.save()
        highlights.looked(self.me, self.n, highlights.key_of("one"), "got")
        highlights.looked(self.me, self.q1, highlights.key_of("two"), "out")
        rows = json.loads(zipfile.ZipFile(io.BytesIO(self.client.get(reverse("work:export")).content)).read("data.json"))
        Note.objects.all().delete()
        ExamSubject.objects.all().delete()
        self.assertFalse(HighlightReview.objects.exists())
        services.restore(self.me, rows)
        self.assertEqual({(r.note and r.note.body, r.answer and r.answer.answer, r.interval, r.is_left_out) for r in HighlightReview.objects.all()},
                         {("==one=={>>why<<}", None, 3, False), (None, "==two==", 0, True)})
