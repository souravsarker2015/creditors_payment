"""Test runner: every test starts in English, with an empty cache, and passwords are hashed the quick way.

Signing in or changing the language inside a test calls ``translation.activate``,
and Django never switches it back. The next test in the same process then gets
Bangla text, so the result depends on how the tests were split. The same goes
for the cache: limits (core/ratelimit.py) count in it, and the next test's
user often has the same id. Both are reset before each test.

The real password hasher is slow on purpose. Tests make thousands of users, and hashing took 90% of their time, so here MD5 stands in for it
(as Django's own docs advise). The real one stays in the list: a test that needs it can name it. Only in tests, never on the site.
"""
import unittest

from django.test.runner import DiscoverRunner, ParallelTestSuite, RemoteTestResult, RemoteTestRunner
from django.conf import settings
from django.core.cache import cache
from django.test.utils import override_settings
from django.utils import translation

QUICK = "django.contrib.auth.hashers.MD5PasswordHasher"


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

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        self._hashers = override_settings(PASSWORD_HASHERS=[QUICK, *settings.PASSWORD_HASHERS])
        self._hashers.enable()

    def teardown_test_environment(self, **kwargs):
        self._hashers.disable()
        super().teardown_test_environment(**kwargs)

    def get_resultclass(self):
        base = super().get_resultclass() or unittest.TextTestResult
        return type("FreshLanguage" + base.__name__, (_FreshLanguage, base), {})
