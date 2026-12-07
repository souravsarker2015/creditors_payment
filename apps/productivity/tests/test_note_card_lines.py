"""A note's card shows its lines with their shape: a heading bold, a list as a list. An empty "- " line
(a template's gap, like "Learnt today:\\n- ") used to leave a lone dot pressed against the next line."""
from types import SimpleNamespace

from django.test import SimpleTestCase

from ..templatetags.work import note_card_lines


def card(body, title="Daily"):
    return note_card_lines(SimpleNamespace(title=title, body=body))


class NoteCardLinesTests(SimpleTestCase):
    def test_a_list_keeps_its_bullets(self):
        rows = card("## Notes\n- milk\n- bread")
        self.assertEqual([(r["kind"], r["text"]) for r in rows], [("h", "Notes"), ("li", "milk"), ("li", "bread")])

    def test_an_empty_bullet_is_a_gap_not_a_dot(self):
        rows = card("## Notes\n- \n## Learnt today")
        self.assertEqual([r["kind"] for r in rows], ["h", "", "h"])
        self.assertNotIn("li", [r["kind"] for r in rows])

    def test_numbered_blanks_still_count_up(self):
        rows = card("## Top 3 today\n1. \n2. \n3. ")
        self.assertEqual([r["text"] for r in rows[1:]], ["1. ", "2. ", "3. "])


class CardTitleTests(SimpleTestCase):
    """A card says its title once, in words: a first heading that only repeats the title ("# 🏦 Loans" under
    "Loans") is left out, and an untitled note's title has no Markdown marks ("`hello`" showed its backticks)."""

    def test_a_heading_that_repeats_the_title_is_left_out(self):
        self.assertEqual([r["text"] for r in card("# 🏦 Loans — a guide\nfirst line", title="Loans – a guide")], ["first line"])

    def test_a_different_first_heading_stays(self):
        self.assertEqual([r["text"] for r in card("# Loans and more\nbody", title="Loans")], ["Loans and more", "body"])

    def test_an_untitled_note_goes_by_its_first_words_without_marks(self):
        from ..models import Note

        self.assertEqual(Note(title="", body="`hello`\nmore").display_title, "hello")
        self.assertEqual(Note(title="", body="```\ncode\n```").display_title, "code")         # a fence has no words
        self.assertEqual(Note(title="", body="- [ ] **Buy** milk").display_title, "Buy milk")
        self.assertEqual(Note(title="", body="[[Trip|Sylhet trip]] plans").display_title, "Sylhet trip plans")
        self.assertEqual(Note(title="", body="my_var stays").display_title, "my_var stays")
        self.assertEqual(Note(title="", body="").display_title, "Untitled note")

    def test_the_list_preview_does_not_repeat_the_title(self):
        from ..models import Note
        from ..templatetags.work import note_snippet

        self.assertEqual(note_snippet(Note(title="Loans", body="# 🏦 Loans\nWhat a loan is")), "What a loan is")
        self.assertEqual(note_snippet(Note(title="", body="`hello`\nsee [[Packing|the list]]")), "see the list")
