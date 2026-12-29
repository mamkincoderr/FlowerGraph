"""Разбор кадров COBS и пропуски в равномерном потоке."""

import unittest

import numpy as np

from core.timebase import mark_time_gaps
from plugins.cobs_codec import cobs_decode, crc16


class Cobs(unittest.TestCase):
    def test_decode(self):
        self.assertEqual(cobs_decode(bytes([0x02, 0x11, 0x02, 0x22])), bytes([0x11, 0x00, 0x22]))

    def test_crc16(self):
        self.assertEqual(crc16(b''), 0xFFFF)
        self.assertIsInstance(crc16(b'\x01\x02'), int)


class Gaps(unittest.TestCase):
    def test_marker_between_far_samples(self):
        t = np.array([0.0, 0.1, 0.4, 0.5])
        v = np.arange(8, dtype=np.float32).reshape(4, 2)
        t2, v2, last = mark_time_gaps(t, v, 10)
        np.testing.assert_allclose(t2, [0.0, 0.1, 0.25, 0.4, 0.5])
        self.assertTrue(np.isnan(v2[2]).all())
        np.testing.assert_array_equal(np.delete(v2, 2, axis=0), v)
        self.assertEqual(last, 0.5)

    def test_marker_between_packets(self):
        t2, v2, _ = mark_time_gaps(np.array([1.0, 1.1]), np.ones((2, 1), np.float32), 10, previous_time=0.5)
        np.testing.assert_allclose(t2, [0.75, 1.0, 1.1])
        self.assertTrue(np.isnan(v2[0, 0]))

    def test_even_stream_is_untouched(self):
        t, v = np.arange(5) / 10, np.ones((5, 1), np.float32)
        t2, v2, last = mark_time_gaps(t, v, 10, previous_time=-0.1)
        self.assertTrue(t2 is t and v2 is v and last == t[-1])
        self.assertEqual(mark_time_gaps(t[:0], v[:0], 10, 3.0)[2], 3.0)
        self.assertTrue(mark_time_gaps(t, v, 0)[0] is t)


if __name__ == '__main__':
    unittest.main()
