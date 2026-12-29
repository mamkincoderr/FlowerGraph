"""Время, числа и их разбор."""

import math
import unittest

from core import timefmt as f
from core.i18n import set_lang


class Numbers(unittest.TestCase):
    def tearDown(self):
        set_lang('ru')

    def test_numbers(self):
        self.assertEqual([f.fmt_num(x) for x in (230.1399, 0.012341, 0, -1.5, 1e-9, math.nan)],
                         ['230,14', '0,012341', '0', '−1,5', '1,0000e-09', '—'])
        self.assertEqual(f.fmt_num(1234567, 9).replace('\u202f', ' '), '1 234 567')
        self.assertEqual([f.fmt_fixed(x, 2) for x in (-0.001, -0.126, 12)], ['0,00', '−0,13', '12,00'])
        set_lang('en')
        self.assertEqual(f.fmt_num(230.1399), '230.14')

    def test_digits(self):
        self.assertEqual([f.digits_for(x, 5) for x in (325.1, 0.79, 0.0227, 12345, 1e7, 0, math.nan)], [2, 5, 6, 0, 0, 0, 0])
        self.assertEqual([f.decimals(x) for x in (0.5, 0.01, 1, 20)], [1, 2, 0, 0])

    def test_parse(self):
        self.assertEqual([f.parse_number(x) for x in ('1,5', '−3', '12 345', '1e-3')], [1.5, -3.0, 12345.0, 1e-3])
        self.assertRaises(ValueError, f.parse_number, 'abc')
        for text, want in (('90', 90), ('1:30', 90), ('1:00:05', 3605), ('5 мин', 300), ('1 ч 20 мин', 4800),
                           ('250 мс', 0.25), ('2,5s', 2.5), ('3 сут', 259200), ('', None), ('5 попугаев', None), ('1:x', None)):
            got = f.parse_span(text)
            self.assertTrue(got == want or abs(got - want) < 1e-12, (text, got))

    def test_spans(self):
        self.assertEqual([f.fmt_span(x) for x in (12e-6, 0.0025, 2.5, 59.9999, 200, 18720, 273600)],
                         ['12 мкс', '2,5 мс', '2,5 с', '1 мин', '3 мин 20 с', '5 ч 12 мин', '3 сут 4 ч'])
        self.assertEqual([f.fmt_about(x) for x in (97.4 * 86400, 5.3 * 3600, 2400, 20)], ['97 сут', '5 ч', '40 мин', '20 с'])

    def test_axis(self):
        self.assertEqual([f.nice_step(x) for x in (0.03, 1, 1.1, 60)], [0.05, 1, 2, 100])
        self.assertEqual([f.nice_time_step(x) for x in (3, 11, 40, 700, 5000, 90000)], [5, 15, 60, 900, 7200, 172800])
        self.assertEqual(f.fmt_time(3725.5, 0.1), '1:02:05,5')
        self.assertEqual(f.fmt_time(59.99, 1), '1:00')
        ticks = f.ticks(0.1, 1.0, 0.2)
        self.assertEqual([round(x, 6) for x in ticks], [0.2, 0.4, 0.6, 0.8, 1.0])

    def test_time_of_day(self):
        import time
        start = time.mktime((2026, 12, 29, 23, 50, 0, 0, 0, -1))
        self.assertAlmostEqual(f.parse_moment('23:55', start, True), 300)
        self.assertAlmostEqual(f.parse_moment('0:10', start, True), 1200)          # уже следующие сутки
        self.assertAlmostEqual(f.parse_moment('30.12 0:10:30', start, True), 1230)
        self.assertIsNone(f.parse_moment('25:10', start, True))
        self.assertAlmostEqual(f.parse_moment('1:30', start, False), 90)
        self.assertEqual(f.fmt_clock(start + 61.25, 0.01), '23:51:01,25')


if __name__ == '__main__':
    unittest.main()
