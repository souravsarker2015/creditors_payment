"""The same bar and "All" box on the farm and in productivity (business/core/nav.py, productivity/nav.py): what each role sees,
where there's a bar, and choosing what's in it."""
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.business.core.access import create_business
from apps.business.core.models import Dashboard, Membership, Role, UserDashboardAccess
from apps.business.core.nav import AREA as FARM
from apps.business.ponds.models import CultureCycle, Pond
from apps.productivity.nav import AREA as WORK

from ..search import PAGES

PW = "Str0ng-pass-123"
BAR = 'class="cnav"'
LIT = 'class="cnav-item is-active"'


def box(html):
    return html[html.index('id="cnav-box"'):html.index("</dialog>", html.index('id="cnav-box"'))]


class FarmTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", "owner@example.com", PW)
        self.farm = create_business(self.owner, "Demo Fish Farm", mon_kg=40)
        self.let_in(self.owner)
        self.pond = Pond.objects.create(business=self.farm, name="North pond")
        CultureCycle.objects.create(business=self.farm, pond=self.pond, name="Carp", start_date=timezone.localdate() - timedelta(days=40))
        self.client.force_login(self.owner)

    def let_in(self, user):
        UserDashboardAccess.objects.get_or_create(user=user, dashboard=Dashboard.objects.get(code="business"), defaults={"is_default": True})

    def worker(self, role=Role.DATA_ENTRY):
        u = User.objects.create_user(f"w-{role}".lower(), f"{role}@example.com".lower(), PW)
        Membership.objects.create(business=self.farm, user=u, role=role, added_by=self.owner)
        self.let_in(u)
        UserDashboardAccess.objects.filter(user=u).exclude(dashboard__code="business").delete()
        return u

    def listed(self, html):
        """The pages of the farm in the box, by their address."""
        inside = box(html)
        return [p for _t, pages in FARM.grouped() for p in pages if f'href="{p.url}"' in inside]

    def test_the_owner_has_every_page_and_every_page_opens(self):
        pages = self.listed(self.client.get(reverse("business:home")).content.decode())
        self.assertEqual(len(pages), sum(len(rows) for _t, rows in FARM.groups))
        for p in pages:
            with self.subTest(p.key):
                self.assertEqual(self.client.get(p.url).status_code, 200)

    def test_each_role_sees_only_what_it_can_open(self):
        for role in Role.values:
            if role == Role.OWNER:
                continue
            self.client.force_login(self.worker(role))
            pages = self.listed(self.client.get(reverse("business:ponds")).content.decode())
            self.assertGreater(len(pages), 10, role)
            shown = {p.key for p in pages}
            for p in pages:
                with self.subTest(role=role, page=p.key):
                    self.assertEqual(self.client.get(p.url).status_code, 200)
            for _t, rows in FARM.groups:                       # …and nothing they could open is kept from them
                for key, *_rest in rows:
                    if key not in shown:
                        with self.subTest(role=role, hidden=key):
                            self.assertNotEqual(self.client.get(FARM.page(key).url).status_code, 200)

    def test_a_chosen_page_the_role_lost_leaves_the_bar(self):
        w = self.worker()
        w.profile.page_bars = {"farm": ["business:ponds", "business:profit_loss", "business:audit_log", "business:sales"]}
        w.profile.save()
        self.client.force_login(w)
        html = self.client.get(reverse("business:ponds")).content.decode()
        nav = html[html.index(BAR):html.index("</nav>", html.index(BAR))]
        self.assertIn(f'href="{reverse("business:ponds")}"', nav)
        self.assertNotIn("audit", nav)

    def test_it_lights_up_where_you_are(self):
        for url, lit in ((reverse("business:home"), "business:home"), (reverse("business:ponds"), "business:ponds"),
                         (reverse("business:pond_detail", args=[self.pond.pk]), "business:ponds"), (reverse("business:sales"), "business:sales"),
                         (reverse("business:feed_plan"), "business:feed_stock")):
            with self.subTest(url):
                r = self.client.get(url)
                self.assertContains(r, LIT, count=1)
                self.assertContains(r, f'<a href="{reverse(lit)}" class="cnav-item is-active"')

    def test_no_bar_on_a_form_or_without_a_farm(self):
        for name in ("business:sale_add", "business:feed_usage_bulk", "business:water_check", "business:staff_work", "business:page_bar"):
            with self.subTest(name):
                r = self.client.get(reverse(name))
                self.assertEqual(r.status_code, 200)
                self.assertNotContains(r, BAR)
        nobody = User.objects.create_user("nobody", "nobody@example.com", PW)
        self.let_in(nobody)
        self.client.force_login(nobody)
        self.assertNotContains(self.client.get(reverse("business:home"), follow=True), BAR)

    def test_choosing_the_farms_bar(self):
        url = reverse("business:page_bar")
        self.assertContains(self.client.get(reverse("business:home")), f'href="{url}" class="cnav-own"')
        self.assertRedirects(self.client.post(url, {"page": ["business:prices", "business:ponds", "card_list"]}), reverse("business:home"))
        self.owner.profile.refresh_from_db()
        self.assertEqual(self.owner.profile.page_bars, {"farm": ["business:prices", "business:ponds"]})
        self.client.post(url, {"usual": "1"})
        self.owner.profile.refresh_from_db()
        self.assertEqual(self.owner.profile.page_bars, {})
        self.assertEqual(self.client.get(reverse("page_bar", args=["farm"])).status_code, 404)      # only under the farm's own address

    def test_a_worker_is_not_offered_what_they_cannot_open(self):
        self.client.force_login(self.worker())
        r = self.client.get(reverse("business:page_bar"))
        self.assertContains(r, "business:ponds")
        self.assertNotContains(r, "business:audit_log")
        r = self.client.get(reverse("business:page_bar"), HTTP_ACCEPT_LANGUAGE="bn")
        self.assertEqual(r.status_code, 200)

    def test_every_usual_short_and_covering_page_is_a_page(self):
        for area in (FARM, WORK):
            for key in (*area.usual, *area.short, *area.covers):
                self.assertIsNotNone(area.page(key), key)

    def test_the_search_still_knows_them(self):
        known = {row[1] for row in PAGES}
        for area in (FARM, WORK):
            for _t, rows in area.groups:
                for row in rows:
                    self.assertIn(row[0], known)


class WorkTests(TestCase):
    def setUp(self):
        self.me = User.objects.create_superuser("me", "me@example.com", PW)
        self.client.force_login(self.me)

    def test_every_page_in_the_box_opens_and_has_a_name(self):
        self.assertEqual(sum(len(p) for _t, p in WORK.grouped()), sum(len(rows) for _t, rows in WORK.groups))
        inside = box(self.client.get(reverse("work:tasks")).content.decode())
        for _t, pages in WORK.grouped():
            for p in pages:
                with self.subTest(p.key):
                    self.assertIn(f'href="{p.url}"', inside)
                    self.assertEqual(self.client.get(p.url).status_code, 200)

    def test_where_there_is_a_bar(self):
        for name in ("work:tasks", "work:notes", "work:calendar", "work:today"):
            with self.subTest(name):
                r = self.client.get(reverse(name))
                self.assertContains(r, LIT, count=1)
                self.assertContains(r, f'<a href="{reverse(name)}" class="cnav-item is-active"')
        for name in ("work:focus", "work:page_bar", "work:task_new", "home"):
            with self.subTest(name):
                self.assertNotContains(self.client.get(reverse(name)), BAR)

    def test_choosing_it(self):
        url = reverse("work:page_bar")
        self.client.post(url, {"page": ["work:habits", "work:tasks", "business:ponds"]})
        self.me.profile.refresh_from_db()
        self.assertEqual(self.me.profile.page_bars, {"work": ["work:habits", "work:tasks"]})
        self.assertEqual(self.client.get(reverse("page_bar", args=["work"])).status_code, 404)

    def test_somebody_without_productivity_gets_nothing(self):
        self.client.force_login(User.objects.create_user("plain", "plain@example.com", PW))
        self.assertNotEqual(self.client.get(reverse("work:page_bar")).status_code, 200)
