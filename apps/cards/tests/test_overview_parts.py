"""The cards overview comes in two parts: the open tab at once, the others right after (?part=rest)."""
from django.urls import reverse

from apps.cards.models import Card

from .test_care import Base

PANELS = tuple(f'id="panel-{t}"' for t in ("now", "use", "money", "spend", "year"))


class PartsTests(Base):
    def setUp(self):
        super().setUp()
        self.url = reverse("card_dashboard")
        self.entry("spend", "3000", 40)

    def html(self, query="", **more):
        r = self.client.get(self.url + query, **more)
        self.assertEqual(r.status_code, 200)
        return r.content.decode()

    def shown(self, html):
        return [p for p in PANELS if p in html]

    def test_first_only_the_open_tab(self):
        html = self.html()
        self.assertEqual(self.shown(html), [PANELS[0]])
        self.assertIn('id="cc-rest"', html)
        self.assertIn("part=rest", html)

    def test_another_tab_open(self):
        html = self.html("?tab=money")
        self.assertEqual(self.shown(html), [PANELS[0], PANELS[2]])        # "To do" is always there: its numbers are worked out for the top anyway
        self.assertIn("See all 1 card", html)
        self.assertEqual(self.shown(self.html("?tab=money&part=rest")), [p for p in PANELS[1:] if "money" not in p])

    def test_every_tab_opened_first(self):
        whole = self.html("?part=all")
        for tab in ("now", "use", "money", "spend", "year"):
            first, rest = self.html(f"?tab={tab}"), self.html(f"?tab={tab}&part=rest")
            self.assertEqual(sorted(self.shown(first) + self.shown(rest)), sorted(PANELS), tab)
            for words in ("See all 1 card", "All 1 record"):
                self.assertIn(words, whole)
                self.assertIn(words, first + rest, tab)

    def test_the_rest_has_the_others_and_nothing_twice(self):
        rest = self.html("?part=rest")
        self.assertEqual(self.shown(rest), list(PANELS[1:]))
        self.assertNotIn("<html", rest)
        self.assertNotIn("part%3Drest", rest)                       # links back go to the overview

    def test_all_at_once(self):
        for html in (self.html("?part=all"), self.html(HTTP_X_FT_WARM="1")):
            self.assertEqual(self.shown(html), list(PANELS))
            self.assertNotIn('hx-trigger="load', html.split('id="cc-rest"')[-1] if 'id="cc-rest"' in html else "")

    def test_an_odd_part_or_tab(self):
        self.assertEqual(self.shown(self.html("?part=x&tab=y")), [PANELS[0]])

    def test_no_cards_nothing_to_fetch(self):
        Card.objects.all().delete()
        self.assertEqual(self.html("?part=rest"), "")
        self.assertNotIn('id="cc-rest"', self.html())
