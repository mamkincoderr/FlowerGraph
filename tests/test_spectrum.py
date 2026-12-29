"""Спектр: частота, действующие значения, КНИ."""

import unittest

import numpy as np

from core.spectrum import analyse, spectrum
from tests.test_storage import Dir, write


def mains(fs, seconds, f=50.0, parts=((1, 230.0), (3, 11.5), (5, 6.9)), noise=0.0, dc=0.0):
    t = np.arange(round(fs * seconds)) / fs
    x = sum(rms * 2 ** 0.5 * np.sin(2 * np.pi * h * f * t + h) for h, rms in parts) + dc
    return t, x + noise * np.random.default_rng(1).normal(size=t.size)


class SpectrumTest(Dir):
    def test_mains(self):
        """Длина участка не кратна периоду, частота не круглая, есть шум и постоянная составляющая."""
        for fs, seconds, f in ((10000, 0.1, 50.0), (10000, 0.2, 49.87), (10000, 1.37, 50.13), (704, 20, 49.95), (10000, 60, 50.02)):
            with self.subTest(fs=fs, seconds=seconds):
                s = analyse(*mains(fs, seconds, f, noise=0.5, dc=12))
                self.assertAlmostEqual(s.base, f, delta=max(0.004, 0.05 / seconds / 5))
                self.assertAlmostEqual(s.harmonics[0], 230, delta=0.7)
                self.assertAlmostEqual(s.harmonics[2], 11.5, delta=0.25)
                self.assertAlmostEqual(s.harmonics[4], 6.9, delta=0.25)
                self.assertAlmostEqual(s.thd, np.hypot(11.5, 6.9) / 230, delta=0.002)
                k = int(np.argmax(s.rms))
                self.assertAlmostEqual(s.freq[k], f, delta=2 / seconds)
                self.assertAlmostEqual(s.rms[k], 230, delta=2.3)          # вершина на графике — то же значение

    def test_square_wave(self):
        t = np.arange(20000) / 10000
        s = analyse(t, np.where((t * 50.03) % 1 < 0.5, 1.0, -1.0))
        self.assertAlmostEqual(s.harmonics[0], 2 * 2 ** 0.5 / np.pi, delta=0.005)
        self.assertAlmostEqual(s.harmonics[2] / s.harmonics[0], 1 / 3, delta=0.01)
        self.assertAlmostEqual(s.thd, 0.47, delta=0.02)

    def test_no_period(self):
        """Шум, ступенька и постоянная величина: спектр есть, основной частоты нет."""
        t = np.arange(8000) / 1000
        rng = np.random.default_rng(2)
        for x in (rng.normal(size=t.size), np.where(t < 4, 0.0, 1.0), np.full(t.size, 5.0)):
            s = analyse(t, x)
            self.assertEqual(s.base, 0)
            self.assertFalse(s.harmonics.size)
            self.assertTrue(np.isfinite(s.rms).all())
        self.assertIsNone(analyse(t[:10], t[:10]))
        self.assertIsNone(analyse(t, np.full(t.size, np.nan)))

    def test_gap_and_lost(self):
        """Разрыв не портит спектр: берётся длинный участок, одиночные пропуски заполняются."""
        t, x = mains(10000, 4)
        x[5000:5003] = np.nan
        t = np.where(t > 1.5, t + 0.777, t)
        s = analyse(t, x)
        self.assertAlmostEqual(s.seconds, 2.5, delta=0.03)
        self.assertAlmostEqual(s.harmonics[0], 230, delta=0.5)
        self.assertAlmostEqual(s.thd, np.hypot(11.5, 6.9) / 230, delta=0.002)

    def test_recording(self):
        """Канал записи: калибровка и участок, проходящий через две части."""
        t, x = mains(10000, 4)
        v = np.stack((x, x)).astype(np.float32)
        write(self.dir / 'a.fgd', t[:20000], v[:, :20000])
        r = self.open(self.dir / 'a.fgd')
        r.channels[1].a, r.channels[1].b = -0.5, 3.0
        s = spectrum(r, 1, 0.5, 1.5)
        self.assertAlmostEqual(s.harmonics[0], 115, delta=0.3)
        self.assertAlmostEqual(s.seconds, 1.0, delta=0.03)
        self.assertIsNone(spectrum(r, 1, 100, 200))


if __name__ == '__main__':
    unittest.main()
