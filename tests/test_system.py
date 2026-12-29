"""Журнал программы, которая работает сутками."""

import logging
import unittest
from unittest import mock

from core import system


class LogTest(unittest.TestCase):
    def test_repeats_are_limited(self):
        calm, got = system.Calm(), []

        def note(line, now):
            with mock.patch.object(system.time, 'monotonic', lambda: now):
                got.append(calm.filter(logging.LogRecord('x', logging.ERROR, '', line, 'текст', (), None)))
        for i in range(1000):
            note(10, i * 0.01)
        self.assertEqual(sum(got), 5)
        note(11, 10)
        note(10, 61)
        self.assertEqual(got[-2:], [True, True])


if __name__ == '__main__':
    unittest.main()
