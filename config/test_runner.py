"""Test runner: every test starts in English, with an empty cache.

Signing in or changing the language inside a test calls ``translation.activate``,
and Django never switches it back. The next test in the same process then gets
Bangla text, so the result depends on how the tests were split. The same goes
for the cache: limits (core/ratelimit.py) count in it, and the next test's
user often has the same id. Both are reset before each test.
"""
import unittest

from django.test.runner import DiscoverRunner, ParallelTestSuite, RemoteTestResult, RemoteTestRunner
from django.conf import settings
from django.core.cache import cache
from django.utils import translation


class _FreshLanguage:
    def startTest(self, test):
        translation.deactivate()
        if "locmem" in settings.CACHES.get("default", {}).get("BACKEND", "").lower():   # never a real cache
            cache.clear()
        super().startTest(test)


class _RemoteResult(_FreshLanguage, RemoteTestResult):
    pass


class _RemoteRunner(RemoteTestRunner):
    resultclass = _RemoteResult


class _ParallelSuite(ParallelTestSuite):
    runner_class = _RemoteRunner


class Runner(DiscoverRunner):
    parallel_test_suite = _ParallelSuite

    def get_resultclass(self):
        base = super().get_resultclass() or unittest.TextTestResult
        return type("FreshLanguage" + base.__name__, (_FreshLanguage, base), {})
