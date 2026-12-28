"""What's worked out once instead of on every page: fixed words, icons by a fixed name, parts that are the same for everyone."""
from django.contrib.auth.models import User
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from apps.core.fast_i18n import FixedTranslateNode
from apps.core.templatetags import ui


def draw(source, **context):
    return Template("{% load i18n %}" + source).render(Context(context))


class WordsTests(SimpleTestCase):
    def test_each_language_gets_its_own(self):
        t = Template('{% load i18n %}{% translate "Wallets" %}')
        for _again in range(2):
            with translation.override("en"):
                self.assertEqual(t.render(Context()), "Wallets")
            with translation.override("bn"):
                self.assertEqual(t.render(Context()), "ওয়ালেট")

    def test_as_context_filters_and_percent(self):
        with translation.override("bn"):
            self.assertEqual(draw('{% translate "Wallets" as w %}[{{ w }}]'), "[ওয়ালেট]")
            self.assertEqual(draw('{% translate "In use" context "list tab" %}'), translation.pgettext("list tab", "In use"))
        with translation.override("en"):
            self.assertEqual(draw("""{% translate "It's 5% \\"more\\""|escapejs %}"""), "It\\u0027s 5% \\u0022more\\u0022")
            self.assertEqual(draw('{% translate "a <b>" %}'), "a <b>")

    def test_what_comes_from_the_page_is_asked_each_time(self):
        t = Template("{% load i18n %}{% translate x %}{% translate 'Wallets'|default:y %}")
        self.assertFalse(any(isinstance(n, FixedTranslateNode) for n in t.nodelist))
        self.assertEqual([t.render(Context({"x": x, "y": ""})) for x in ("<1>", "2")], ["&lt;1&gt;Wallets", "2Wallets"])


class IconTests(SimpleTestCase):
    def test_a_fixed_name_draws_what_a_changing_one_does(self):
        for folder, name in (("", "check"), ("", "cards"), ("business/", "swap"), ("business/", "check"), ("", "no-such-icon")):
            fixed = draw('{%% include "%spartials/icon.html" with name="%s" %%}' % (folder, name))
            self.assertEqual(fixed, draw('{%% include "%spartials/icon.html" with name=n %%}' % folder, n=name), name)
        self.assertIn("<svg", draw('{% include "partials/icon.html" with name="check" %}'))


class KeptTests(TestCase):
    def test_nothing_of_the_page_gets_in(self):
        """Drawn with nothing but what's given: a person's name on the page can't end up in what the next one gets."""
        ui._kept.clear()
        one = draw('{% kept "partials/calculator.html" calc_user=1 %}', user="Rahim", calc_mon_kg=37, calc_user=9)
        self.assertIn('user: "1"', one)
        self.assertNotIn("37", one.split("i18n:")[0])
        self.assertIn('user: "2"', draw('{% kept "partials/calculator.html" calc_user=2 %}'))
        self.assertIs(ui.kept("partials/calculator.html", calc_user=1), ui.kept("partials/calculator.html", calc_user=1))
        with translation.override("bn"):
            self.assertNotEqual(ui.kept("partials/calculator.html", calc_user=1), one)

    def test_it_never_grows_without_end(self):
        for n in range(150):
            ui.kept("partials/clamp.html", n=n)
        self.assertLessEqual(len(ui._kept), 61)

    def test_the_menu_is_the_same_wherever_it_stands_and_fresh_for_each_page(self):
        self.client.force_login(User.objects.create_user("me", password="pw12345!"))
        for name, menu in (("wallet_list", "wallet_list"), ("creditor_list", "dashboard")):
            html = self.client.get(reverse(name)).content.decode()
            link = f'<a href="{reverse(menu)}" class="nav-link is-active"'
            self.assertEqual(html.count(link), 3, name)                       # the drawer, the side, the "More" sheet
            self.assertEqual(html.count('class="nav-link is-active"'), 3, name)

    def test_drawn_once_a_page(self):
        request = RequestFactory().get("/")
        context = Context({"request": request, "n": 1})
        first = ui.again(context, "partials/icon.html")
        request._drawn["partials/icon.html"] = "kept"
        self.assertEqual((first.strip(), ui.again(context, "partials/icon.html")), ("", "kept"))
