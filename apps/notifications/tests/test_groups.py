"""A calmer bell (notifications/groups.py): what's alike on one line, what needs you on top, red only then."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from ..groups import group
from ..models import Kind, Level, Notification


class GroupTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_user("bell", password="pw")
        self.client.force_login(self.me)
        self.n = 0

    def add(self, key, title="T", kind=Kind.DUE, level=Level.INFO, read=False, user=None):
        self.n += 1
        return Notification.objects.create(user=user or self.me, kind=kind, level=level, title=f"{title} {self.n}", key=key, url="/upcoming/",
                                           read_at=timezone.now() if read else None)

    def panel(self):
        return self.client.get(reverse("notifications_panel"))

    def rows(self):
        out = list(Notification.objects.all())
        for n in out:
            n.icon = "bell"
        return group(out)

    def test_alike_ones_are_one_line_the_rest_stay_alone(self):
        for i in range(4):
            self.add(f"late:/x/{i}/", level=Level.CRITICAL)
        self.add("budget-over:1:2026-12", kind=Kind.BUDGET)
        self.add("")
        self.add("")
        self.assertEqual(sorted(len(g.rows) for g in self.rows()), [1, 1, 1, 4])
        g = next(g for g in self.rows() if len(g.rows) == 4)
        self.assertEqual((g.title, g.level), ("4 are late", Level.CRITICAL))

    def test_card_and_farm_go_by_their_second_word(self):
        self.add("card:back:1:2026-12-01", kind=Kind.CARD)
        self.add("card:back:2:2026-12-01", kind=Kind.CARD)
        self.add("card:trial:9", kind=Kind.CARD)
        self.assertEqual([len(g.rows) for g in self.rows()], [1, 2])
        self.assertEqual(self.rows()[1].title, "Did 2 merchants give you the money?")

    def test_a_kind_without_its_own_words_says_the_first_and_how_many_more(self):
        self.add("points:1", "Points run out", kind=Kind.CARD)
        self.add("points:2", "Points run out", kind=Kind.CARD)
        self.assertEqual(self.rows()[0].title, "Points run out 2, and 1 more like it")

    def test_what_needs_you_is_on_top_of_the_drop_down(self):
        self.add("late:/x/1/", "Old and late", level=Level.CRITICAL)
        for i in range(12):
            self.add("", f"New {i}")
        self.add("", "Read", read=True)
        r = self.panel()
        self.assertEqual([name for name, _g in r.context["sections"]], ["Needs you", "New"])
        self.assertContains(r, "Old and late")
        self.assertEqual(sum(len(g) for _n, g in r.context["sections"]), 8)
        self.assertEqual(r.context["more"], 6)
        self.assertContains(r, 'data-bell-urgent="1"')

    def test_the_number_is_red_only_when_something_needs_you(self):
        self.add("", "Quiet")
        self.assertContains(self.client.get(reverse("notifications")), "data-bell-count data-calm")
        self.assertEqual(self.client.get(reverse("notifications_count")).json()["urgent"], 0)
        self.add("late:/x/1/", level=Level.CRITICAL)
        self.assertNotContains(self.client.get(reverse("notifications")), "data-bell-count data-calm")
        self.assertEqual(self.client.get(reverse("notifications_count")).json()["urgent"], 1)

    def test_the_page_has_the_urgent_ones_once_and_first(self):
        self.add("late:/x/1/", "Urgent one", level=Level.CRITICAL)
        self.add("late:/x/2/", "Urgent read", level=Level.CRITICAL, read=True)
        self.add("", "Plain one")
        text = self.client.get(reverse("notifications")).content.decode()
        self.assertEqual((text.count("Urgent one"), text.count("Urgent read"), text.count("Plain one")), (1, 1, 1))
        self.assertLess(text.index("Urgent one"), text.index("Plain one"))
        text = self.client.get(reverse("notifications"), {"show": "unread", "kind": "budget"}).content.decode()
        self.assertIn("Nothing here", text)

    def test_a_group_is_read_together_and_nobody_elses(self):
        mine = [self.add(f"late:/x/{i}/") for i in range(3)]
        rest = self.add("due:/x/9/")
        theirs = self.add("late:/x/1/", user=User.objects.create_user("else", password="pw"))
        self.client.post(reverse("notifications_read_all"), {"ids": ",".join(str(n.pk) for n in (*mine, theirs)) + ",x,"})
        self.assertEqual(set(Notification.objects.filter(read_at__isnull=True)), {rest, theirs})
