"""Рисование кривых: линия не пропадает, выбросы и фронты видны."""

import os
import unittest

import numpy as np

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtGui import QGuiApplication
    from ui import render
except ImportError:
    raise unittest.SkipTest('нужен PySide6')

from core.fgdfile import Channel, PartWriter
from tests.test_storage import Dir, write

H = 200


class Render(Dir):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def picture(self, rec, t0, t1, width=1000, cols=(0,), **kw):
        step = (t1 - t0) / width
        n = len(rec.channels)
        lane = render.LaneSpec('a', cols, 0, H, head=kw.pop('head', 0.0))
        frame = render.Frame(rec, round(t0 / step), width, H, step, t0, t1, [lane], np.ones(n), np.zeros(n),
                             [0xff0000] * n, fit=True, **kw)
        return render.draw(frame)

    def test_lost_packets_do_not_hide_the_curve(self):
        """Старая версия при потере пакета раз в 0,1 с переставала рисовать совсем."""
        rate = 10000
        t = np.arange(rate * 30) / rate
        v = np.sin(2 * np.pi * 50 * t)[None].astype(np.float32)
        keep = np.arange(t.size) % 1000 >= 20
        write(self.dir / 'a.fgd', t[keep], v[:, keep])
        for t0, t1 in ((0, 30), (5, 25), (10, 12)):
            pic = self.picture(self.open(self.dir / 'a.fgd'), t0, t1)
            seen = (pic.buf >> 24 > 0).any(axis=0).mean()
            self.assertGreater(seen, 0.9 if t1 - t0 < 5 else 0.99, (t0, t1))

    def test_single_spike_is_visible(self):
        t = np.arange(500_000) / 1000
        v = np.zeros((1, t.size), np.float32)
        v[0, 333_333] = 100
        write(self.dir / 'a.fgd', t, v)
        pic = self.picture(self.open(self.dir / 'a.fgd'), 0, 500)
        column = pic.buf[:, 666] >> 24
        self.assertGreater((column > 0).sum(), 0.8 * H)
        self.assertEqual(((pic.buf >> 24 > 0).sum(axis=0) > 0.5 * H).sum(), 1)

    def test_front_is_joined(self):
        t = np.arange(100_000) / 1000
        v = np.where(t < 50, 0, 1)[None].astype(np.float32)
        write(self.dir / 'a.fgd', t, v)
        for width in (1000, 997, 400):                # фронт внутри столбца и на границе столбцов
            pic = self.picture(self.open(self.dir / 'a.fgd'), 0, 100, width)
            tall = (pic.buf >> 24 > 0).sum(axis=0).max()
            self.assertGreater(tall, 0.8 * H, width)

    def test_real_gap_is_empty(self):
        t = np.arange(100_000) / 1000
        keep = (t < 40) | (t > 60)
        write(self.dir / 'a.fgd', t[keep], np.sin(t)[None, keep].astype(np.float32))
        pic = self.picture(self.open(self.dir / 'a.fgd'), 0, 100)
        seen = (pic.buf >> 24 > 0).any(axis=0)
        self.assertFalse(seen[405:595].any())
        self.assertTrue(seen[:399].all() and seen[601:].all())

    def test_smoothed_line_fits_the_scale(self):
        """На коротком участке среднее за 20 с далеко от самих отсчётов: на шкале видно и то и другое."""
        t = np.arange(40_000) / 1000
        write(self.dir / 'a.fgd', t, np.where(t < 20, -5, 1)[None].astype(np.float32))
        pic = self.picture(self.open(self.dir / 'a.fgd'), 21, 21.1, smooth=20.0)
        lo, hi = pic.ranges['a']
        self.assertTrue(lo < -1.4 and 1 < hi < 2, (lo, hi))
        strong, pale = pic.buf >> 24 > 200, (pic.buf >> 24 > 0) & (pic.buf >> 24 < 120)
        self.assertTrue(strong.any(axis=0).mean() > 0.99 and pale.any(axis=0).mean() > 0.99)

    def test_averaged_recording(self):
        w = PartWriter(self.dir / 'a.fgd', [Channel('a', 'a')], {'recording_id': 'r', 'part': 1, 'start': 0.0}, planes=4,
                       durable=False)
        t = np.arange(5000) * 0.1
        mean = np.sin(t / 10)
        w.append(t, np.stack([mean - 1, mean + 1, mean, np.full(t.size, 0.5)])[:, None].astype(np.float32))
        w.finish()
        for t1 in (500, 20):
            pic = self.picture(self.open(self.dir / 'a.fgd'), 0, t1)
            self.assertGreater((pic.buf >> 24 > 0).any(axis=0).mean(), 0.98)


class Scale(unittest.TestCase):
    def test_room_for_names(self):
        nan = float('nan')
        lo, hi = render.next_range(nan, nan, -1, 1, True, 0.25)
        self.assertGreaterEqual((hi - 1) / (hi - lo), 0.24)
        self.assertLess(lo, -1)
        # Данные ушли под подписи — шкала меняется, остались на месте — прежняя.
        self.assertEqual(render.next_range(lo, hi, -1, 1.02, False, 0.25), (lo, hi))
        self.assertGreater(render.next_range(lo, hi, -1, hi - 0.01, False, 0.25)[1], hi)

    def test_flat_and_empty(self):
        nan = float('nan')
        lo, hi = render.next_range(nan, nan, 5, 5)
        self.assertTrue(lo < 5 < hi)
        self.assertEqual(render.next_range(nan, nan, nan, nan), (0.0, 1.0))
        self.assertEqual(render.next_range(2, 3, nan, nan), (2, 3))


if __name__ == '__main__':
    unittest.main()
