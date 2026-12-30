"""Highlights: found in the Markdown as the browser finds them, one made in the Reader written into its note or answer
(and nothing else changed by it), an exam chapter's answers each apart, and all of them on the Highlights page."""
import json

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .. import exam, highlights, nav, reading
from ..models import ExamNote, ExamSubject, Note, NoteCategory
from ..templatetags.work import note_card_lines

PW = "Str0ng-pass-123"


def words(text):
    return [(text[a:z], c) for _s, _e, a, z, c, _thought in highlights.spans(text)]


class FindingTests(SimpleTestCase):
    def test_colours_and_code_among_the_words(self):
        self.assertEqual(words("A ==first== and =={green}use `select_related` here== end"), [("first", "yellow"), ("use `select_related` here", "green")])

    def test_not_in_code_addresses_or_formulas(self):
        self.assertEqual(words("```\nx == 1 and y ==2\n```\n`a==b` c==d"), [])
        self.assertEqual(words("[a](http://x.y/?q=1==&z==) and https://a.com/?id=abc== then x==y"), [])
        self.assertEqual(words("$a==b$ and $$c==d$$ or ==real one=="), [("real one", "yellow")])

    def test_never_over_a_line(self):
        self.assertEqual(words("==one\ntwo== ==three=="), [("three", "yellow")])

    def test_bare_takes_them_off(self):
        self.assertEqual(highlights.bare("A ==first== and =={green}use `x==y` here==."), "A first and use `x==y` here.")

    def test_written_where_it_was(self):
        self.assertEqual(highlights.written("same\n\nsame\n\nsame", "same", "==same==", line=2), "same\n\n==same==\n\nsame")
        self.assertIsNone(highlights.written("other", "same", "==same=="))

    def test_a_highlight_adds_no_words(self):
        self.assertEqual(reading.words("one ==two three== =={green}four== five"), reading.words("one two three four five"))


class Base(TestCase):
    def setUp(self):
        self.me = User.objects.create_superuser("me", "me@example.com", PW)
        self.client.force_login(self.me)
        self.cat = NoteCategory.objects.create(owner=self.me, name="Django")
        self.n = Note.objects.create(owner=self.me, title="ORM", body="# Lazy\r\n\r\nNothing runs until you need the rows.\r\n\r\nUse `select_related` to join.")
        self.n.categories.add(self.cat)
        self.s = ExamSubject.objects.create(owner=self.me, name="DBMS")
        self.q1 = self.ask("What is a key?", "## Primary\n\nA key names a row.\n\n### Foreign\n\nIt points at another table.", 0)
        self.q2 = self.ask("What is a join?\nIn SQL", "A join puts rows together.", 1)
        self.q3 = self.ask("Not answered?", "", 2)

    def ask(self, question, answer, order, chapter="Keys"):
        return ExamNote.objects.create(owner=self.me, subject=self.s, chapter=chapter, question=question, answer=answer, order=order)

    def mark(self, **data):
        return self.client.post(reverse("work:api_reading_mark"), data)

    def page(self, url):
        html = self.client.get(url).content.decode()
        return json.loads(html.split('id="read-data" type="application/json">')[1].split("</script>")[0])


class SavingTests(Base):
    def test_a_highlight_made_in_the_reader_is_in_the_note(self):
        md = self.page(reverse("work:read_note", args=[self.n.pk]))["chapters"][0]["md"]
        now = md.replace("until you need the rows", "=={green}until you need the rows==")
        self.assertEqual(self.mark(kind="note", id=self.n.pk, was=md, now=now).json(), {"ok": True})
        self.n.refresh_from_db()
        self.assertEqual(self.n.body, now)
        self.assertEqual(self.n.versions.count(), 1)                               # what it said before, in its History
        self.assertIn("=={green}until", self.page(reverse("work:read_book", args=[self.cat.pk]))["chapters"][0]["md"])

    def test_and_in_the_very_answer(self):
        self.assertTrue(self.mark(kind="exam", id=self.q2.pk, was="A join puts rows together.", now="A join ==puts rows together==.").json()["ok"])
        self.q1.refresh_from_db()
        self.q2.refresh_from_db()
        self.assertEqual(self.q2.answer, "A join ==puts rows together==.")
        self.assertNotIn("==", self.q1.answer)
        self.assertEqual(self.q2.versions.count(), 1)

    def test_only_highlights_can_change(self):
        body = self.n.body
        for was, now in (("rows", "columns"), ("rows", ""), ("", "x"), ("rows", "==rows== and more")):
            self.assertEqual(self.mark(kind="note", id=self.n.pk, was=was, now=now).status_code, 400)
        self.n.refresh_from_db()
        self.assertEqual(self.n.body, body)

    def test_a_text_changed_somewhere_else_is_left_as_it_is(self):
        r = self.mark(kind="note", id=self.n.pk, was="Words that were here", now="==Words== that were here")
        self.assertEqual((r.status_code, r.json()["gone"]), (409, True))
        self.n.refresh_from_db()
        self.assertNotIn("==", self.n.body)

    def test_nobody_elses(self):
        self.client.force_login(User.objects.create_superuser("other", "o@example.com", PW))
        self.assertEqual(self.mark(kind="note", id=self.n.pk, was="rows", now="==rows==").status_code, 404)
        self.assertEqual(self.mark(kind="exam", id=self.q2.pk, was="rows", now="==rows==").status_code, 404)
        self.assertEqual(self.client.get(reverse("work:highlights")).context["groups"], [])


class ExamChapterTests(Base):
    def test_each_answer_is_known_by_its_lines(self):
        ch = reading.exam_chapters(self.s)[0]
        lines = ch["md"].split("\n")
        got = [(a["id"], "\n".join(lines[a["from"]:a["to"]])) for a in ch["answers"]]
        self.assertEqual(got[:2], [(self.q1.pk, self.q1.answer), (self.q2.pk, self.q2.answer)])
        self.assertEqual(got[2][0], 0)                                             # (no answer yet: nothing to highlight)
        self.assertIn("In SQL", "\n".join(lines[:ch["answers"][1]["from"]]))       # the rest of a question isn't its answer

    def test_an_answers_own_headings_arent_sections(self):
        ch = reading.exam_chapters(self.s)[0]
        self.assertEqual([s["title"] for s in ch["sections"]], ["What is a key?", "What is a join?", "Not answered?"])
        self.assertEqual([(s["level"], s["n"]) for s in ch["sections"]], [(3, 0), (3, 1), (3, 2)])
        self.assertIn("## Primary", ch["md"])                                      # and it's shown as it was written

    def test_a_long_chapter_in_parts_keeps_its_answers(self):
        for i in range(6):
            self.ask(f"Long {i}?", f"## Head {i}\n\n" + "\n\n".join(f"Paragraph {i}-{k} " + "word " * 150 for k in range(6)), 10 + i, chapter="Long")
        chapters = [c for c in reading.exam_chapters(self.s) if c["title"] != "Keys"]
        self.assertGreater(len(chapters), 1)
        seen = {}
        for c in chapters:
            lines = c["md"].split("\n")
            for a in c["answers"]:
                piece = "\n".join(lines[a["from"]:a["to"]])
                answer = ExamNote.objects.get(pk=a["id"]).answer.strip()
                self.assertIn(piece, answer)
                seen[a["id"]] = seen.get(a["id"], 0) + len(piece.split())
        self.assertEqual(len(seen), 6)
        for pk, n in seen.items():
            self.assertEqual(n, len(ExamNote.objects.get(pk=pk).answer.split()))           # nothing of an answer is lost between parts

    def test_highlighting_doesnt_move_the_parts(self):
        body = "\n\n".join(f"## Part {i}\n\n" + "word " * 700 + f"\n\nKey sentence {i}." for i in range(8))
        before = [len(t.split("\n")) for _h, t in reading.split(body)]
        after = [len(t.split("\n")) for _h, t in reading.split(body.replace("Key sentence 3.", "=={blue}Key sentence 3.=="))]
        self.assertEqual(before, after)


class PageTests(Base):
    def setUp(self):
        super().setUp()
        Note.objects.filter(pk=self.n.pk).update(body="# Lazy\n\nNothing ==runs until you need== it.\n\nUse =={green}`select_related` to join==.")
        ExamNote.objects.filter(pk=self.q2.pk).update(answer="A join =={blue}puts rows together==.")
        self.url = reverse("work:highlights")

    def test_all_of_them_in_one_place(self):
        r = self.client.get(self.url)
        for text in ("runs until you need", "select_related to join", "puts rows together", "What is a join?", "3 highlights to read again today"):
            self.assertContains(r, text)
        self.assertContains(r, reverse("work:read_note", args=[self.n.pk]) + "?hl=1")
        self.assertContains(r, reverse("work:read_exam", args=[self.s.pk]) + f"?q={self.q2.pk}&amp;hl=0")

    def test_found_by_word_colour_and_kind(self):
        def got(**q):
            return [x["text"] for g in self.client.get(self.url, q).context["groups"] for x in g["rows"]]
        self.assertEqual(sorted(got(q="join")), ["puts rows together", "select_related to join"])         # (its words, or its question)
        self.assertEqual(got(color="green"), ["select_related to join"])
        self.assertEqual(got(kind="exam"), ["puts rows together"])
        self.assertEqual(got(q="nothing like it"), [])
        self.assertContains(self.client.get(self.url, {"q": "zzz"}), "No highlight matches.")

    def test_it_opens_where_it_is(self):
        self.assertEqual(self.page(reverse("work:read_note", args=[self.n.pk]) + "?hl=1")["at"], {"key": str(self.n.pk), "id": 0, "n": 1})
        at = self.page(reverse("work:read_exam", args=[self.s.pk]) + f"?q={self.q2.pk}&hl=0")["at"]
        self.assertEqual(at, {"key": "Keys", "id": self.q2.pk, "n": 0})
        self.assertIsNone(self.page(reverse("work:read_note", args=[self.n.pk]) + "?hl=9")["at"])

    def test_archived_and_templates_are_left_out(self):
        Note.objects.filter(pk=self.n.pk).update(is_archived=True)
        self.assertNotContains(self.client.get(self.url), "runs until you need")

    def test_downloaded_as_markdown(self):
        r = self.client.get(reverse("work:highlights_export"), {"kind": "note"})
        text = r.content.decode()
        self.assertIn("## ORM", text)
        self.assertIn("- `select_related` to join — *Lazy*", text)
        self.assertNotIn("puts rows", text)

    def test_nothing_yet_says_how(self):
        Note.objects.all().delete()
        ExamNote.objects.all().delete()
        self.assertContains(self.client.get(self.url), "Nothing highlighted yet")

    def test_one_a_day(self):
        import datetime as dt
        groups = highlights.everything(self.me)
        day = dt.date(2026, 12, 31)
        self.assertEqual(highlights.of_the_day(self.me, groups, day), highlights.of_the_day(self.me, groups, day))
        self.assertGreater(len({highlights.of_the_day(self.me, groups, day + dt.timedelta(days=i))["text"] for i in range(20)}), 1)

    def test_a_way_to_it_from_notes_exam_notes_and_the_menu(self):
        self.assertContains(self.client.get(reverse("work:notes")), f'href="{self.url}"')
        self.assertContains(self.client.get(reverse("work:exam")), f'href="{self.url}?kind=exam"')
        self.assertIn("work:highlights", [row[0] for _t, rows in nav.GROUPS for row in rows])


class PenTests(Base):
    def test_the_pen_is_where_you_read(self):
        for url in (reverse("work:read_note", args=[self.n.pk]), reverse("work:read_exam", args=[self.s.pk]), reverse("work:note", args=[self.n.pk]),
                    reverse("work:exam_overview", args=[self.s.pk]), reverse("work:exam_subject", args=[self.s.pk])):
            self.assertContains(self.client.get(url), "data-hl-pen", msg_prefix=url)


class PlainWordsTests(Base):
    def test_an_underscore_in_a_word_stays(self):
        self.n.body = "Use `select_related` and _this_ and ==work_mem==.\n- [ ] set max_connections"
        self.assertEqual([x["text"] for x in note_card_lines(self.n)], ["Use select_related and this and work_mem.", "set max_connections"])
        self.assertEqual(exam.plain("Use `select_related` and __this__"), "Use select_related and this")
