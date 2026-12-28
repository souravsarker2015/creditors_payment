"""The web app gets its templates ready after it starts (core/warmup.py)."""
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from .. import warmup


class WarmUpTests(SimpleTestCase):
    def test_every_named_page_is_there_and_compiles(self):
        names = warmup.templates(Path(settings.BASE_DIR))
        self.assertGreater(len(names), 100)
        self.assertEqual(len(names), len(set(names)))
        with mock.patch.object(warmup.time, "sleep"), self.assertNoLogs("apps.core.warmup", "WARNING"):
            self.assertEqual(warmup.get_ready(), len(names))

    def test_a_missing_one_is_never_in_the_way(self):
        with mock.patch.object(warmup, "templates", return_value=["no/such.html", "base.html"]), self.assertLogs("apps.core.warmup", "WARNING"):
            self.assertEqual(warmup.get_ready(), 1)
