"""A template tag left open ({% translate "…  with no %}) isn't an error to Django: it's printed on the page as it is."""
import re
from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

OPEN = re.compile(r"\{%\s*(?:end)?(?:translate|blocktranslate|url|if|elif|else|for|empty|include|with|static|block|extends|load|csrf_token)\b(?:(?!%\}).)*$", re.M)


class ClosedTagsTests(SimpleTestCase):
    def test_every_tag_is_closed_on_its_line(self):
        root = Path(settings.BASE_DIR)
        files = [*root.glob("apps/**/templates/**/*.html"), *root.glob("templates/**/*.html")]
        self.assertGreater(len(files), 300)
        bad = [f"{f.relative_to(root)}: {m.group(0)[:80]}" for f in files for m in OPEN.finditer(f.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def test_it_finds_one(self):
        self.assertTrue(OPEN.search('<p>{% translate "Save yours once;     </div>\n</header>'))
        self.assertFalse(OPEN.search('<p>{% translate "100% free" %}</p>'))
