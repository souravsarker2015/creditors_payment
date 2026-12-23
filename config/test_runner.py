"""Test runner: every test starts in English.

Signing in or changing the language inside a test calls ``translation.activate``,
and Django never switches it back. The next test in the same process then gets
Bangla text, so the result depends on how the tests were split. Clearing the
language before each test keeps every test on its own.
"""
import unittest

from django.test.runner import DiscoverRunner, ParallelTestSuite, RemoteTestResult, RemoteTestRunner
from django.utils import translation


class _FreshLanguage:
    def startTest(self, test):
        translation.deactivate()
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
