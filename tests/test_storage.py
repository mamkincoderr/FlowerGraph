"""Файл записи: сжатие, пирамида, окно для экрана, измерения, поиск, восстановление."""

import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import numpy as np

from core import columns, export, fgdfile, pyramid
from core.fgdfile import CACHE, CHUNK, Channel, FgdError, Part, PartWriter, recover
from core.recording import Recording, open_recording

ROOT = Path(__file__).resolve().parent.parent


def signal(n, rate=2850.0, seed=0, lost=0.0, t0=0.0):
    """Время и три канала: синус, целые с выбросами, почти постоянный."""
    rng = np.random.default_rng(seed)
    t = t0 + np.arange(n) / rate
    if lost:
        t = t0 + np.cumsum(np.where(rng.random(n) < lost, 3.0, 1.0)) / rate
    v = np.empty((3, n), np.float32)
    v[0] = 325 * np.sin(2 * np.pi * 50 * t) + rng.normal(0, 1, n)
    v[1] = rng.integers(-5, 6, n)
    v[1][rng.integers(0, n, max(1, n // 50000))] = 900
    v[2] = np.repeat(rng.integers(20, 40, n // 61 + 1), 61)[:n] / 10
    return t, v


def write(path, t, v, step=997, commit=7, finish=True, **kw):
    planes = v.shape[0] if v.ndim == 3 else 1
    w = PartWriter(path, [Channel(f'c{i}', f'CH{i + 1}') for i in range(v.shape[-2])],
                   {'recording_id': 'r', 'part': 1, 'start': 1.7e9}, planes=planes, durable=False, **kw)
    x = v if v.ndim == 3 else v[None]
    for k, i in enumerate(range(0, t.size, step)):
        w.append(t[i:i + step], x[:, :, i:i + step])
        if k % commit == 0:
            w.commit()
    if finish:
        w.finish()
    return w


class Dir(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self._open = []

    def tearDown(self):
        for r in self._open:
            r.close()
        self._tmp.cleanup()

    def open(self, path) -> Recording:
        r = open_recording(path)
        self._open.append(r)
        return r


class Columns(unittest.TestCase):
    def test_roundtrip(self):
        rng = np.random.default_rng(1)
        for x in (np.full(8192, 230.5), np.full(9, np.nan), rng.integers(-3000, 3000, 8192),
                  rng.integers(-30000, 30000, 8192) / 10, np.repeat(rng.normal(size=140), 61),
                  rng.normal(size=8192), np.where(rng.random(999) < .1, np.nan, 1.5), rng.random(5000) * 4e9,
                  [3.3], [1, 2], [1, np.inf, -np.inf, 2.5], np.repeat([1, 2], 32768)):
            x = np.asarray(x, np.float32)
            y = columns.decode(memoryview(columns.encode(x)), x.size)
            np.testing.assert_array_equal(x, y)

    def test_times(self):
        rng = np.random.default_rng(2)
        for t in (np.arange(8192) / 2850 + 3e5, np.cumsum(np.where(rng.random(8192) < .05, 7e-4, 3.5e-4)),
                  np.sort(rng.random(8192) * 100), np.array([5.0]), np.array([1.0, 2.0])):
            y = columns.decode_times(memoryview(columns.encode_times(t)), t.size)
            self.assertLess(np.abs(y - t).max(), 2e-7)


class Storage(Dir):
    def test_rows_survive(self):
        t, v = signal(3 * CHUNK + 1234, lost=0.01)
        write(self.dir / 'a.fgd', t, v)
        self.assertEqual([p.name for p in self.dir.iterdir()], ['a.fgd'])
        r = self.open(self.dir / 'a.fgd')
        self.assertEqual(r.rows, t.size)
        tt, vv = r.views()[0].read_rows(0, t.size, range(3))
        self.assertLess(np.abs(tt - t).max(), 2e-7)
        np.testing.assert_array_equal(vv[0], v)

    def test_pyramid_matches_rows(self):
        t, v = signal(2 * CHUNK * 8 + 777)
        write(self.dir / 'a.fgd', t, v)
        view = self.open(self.dir / 'a.fgd').views()[0]
        for level in range(4):
            size = pyramid.bin_rows(level)
            n = view.bins(level)
            self.assertEqual(n, t.size // size)
            if not n:
                continue
            tf, tl, b = view.read_bins(level, 0, n, range(3))
            w = v[:, :n * size].reshape(3, n, size).astype(np.float64)
            np.testing.assert_array_equal(b[pyramid.MIN], w.min(2))
            np.testing.assert_array_equal(b[pyramid.MAX], w.max(2))
            np.testing.assert_allclose(b[pyramid.MEAN], w.mean(2), atol=2e-4)
            np.testing.assert_allclose(b[pyramid.STD], w.std(2), rtol=1e-4, atol=1e-5)
            np.testing.assert_allclose(tf, t[:n * size:size], atol=2e-7)
            np.testing.assert_allclose(tl, t[size - 1:n * size:size], atol=2e-7)

    def test_live_view_equals_closed(self):
        t, v = signal(CHUNK * 9 + 321)
        w = write(self.dir / 'a.fgd', t, v, finish=False)
        live = Recording([w.part])
        a = live.window(range(3), 0, t[-1], t[-1] / 700)
        s = live.stats(range(3), 1.0001, 20.0001)
        w.finish()
        r = self.open(self.dir / 'a.fgd')
        b = r.window(range(3), 0, t[-1], t[-1] / 700)
        np.testing.assert_array_equal(a.mn, b.mn)
        np.testing.assert_array_equal(a.mx, b.mx)
        np.testing.assert_allclose(s.mean, r.stats(range(3), 1.0001, 20.0001).mean)
        self.assertFalse(live.parts[0].live)

    def test_recover_after_kill(self):
        code = textwrap.dedent('''
            import sys, os
            sys.path.insert(0, sys.argv[1])
            from tests.test_storage import signal
            from core.fgdfile import PartWriter, Channel
            t, v = signal(9 * 8192 + 500)
            w = PartWriter(sys.argv[2], [Channel(str(i), str(i)) for i in range(3)], {'recording_id': 'r', 'part': 1, 'start': 0})
            for i in range(0, t.size, 700):
                w.append(t[i:i+700], v[None, :, i:i+700]); w.commit()
            w.append(t[:5] + 1e3, v[None, :, :5])
            os._exit(9)
        ''')
        path = self.dir / 'k.fgd'
        subprocess.run([sys.executable, '-c', code, str(ROOT), str(path)], check=False, timeout=60)
        t, v = signal(9 * 8192 + 500)
        half = Part.open(path)                    # чтение незакрытого файла без его правки
        self.assertEqual(half.state.rows, t.size)
        half.close()
        self.assertEqual(recover(path), t.size)
        self.assertEqual([p.name for p in self.dir.iterdir()], ['k.fgd'])
        whole = self.dir / 'w.fgd'
        write(whole, t, v)
        a, b = self.open(path).views()[0], self.open(whole).views()[0]
        np.testing.assert_array_equal(a.read_rows(0, t.size, range(3))[1], b.read_rows(0, t.size, range(3))[1])
        for level in range(4):
            n = b.bins(level)
            np.testing.assert_array_equal(a.read_bins(level, 0, n, range(3))[2], b.read_bins(level, 0, n, range(3))[2])

    def test_only_one_program_closes_a_file(self):
        t, v = signal(CHUNK + 700)
        path = self.dir / 'a.fgd'
        write(path, t, v, finish=False, commit=1).abandon()
        late = PartWriter.resume(path)
        self.assertEqual([recover(path), recover(path)], [t.size, t.size])
        self.assertRaises(FgdError, late.finish)
        late.abandon()
        self.assertEqual(self.open(path).rows, t.size)

    def test_unsaved_rows_can_move(self):
        t, v = signal(CHUNK * 2 + 900)
        w = PartWriter(self.dir / 'a.fgd', [Channel(str(i)) for i in range(3)], {'recording_id': 'r'})
        w.append(t[:5000], v[None, :, :5000])
        w.commit()
        w.append(t[5000:], v[None, :, 5000:])
        rest = w.unsaved()
        self.assertEqual(sum(x[0].size for x in rest), t.size - 5000)
        np.testing.assert_array_equal(np.concatenate([x[1][0] for x in rest], axis=1), v[:, 5000:])
        w.abandon()

    def test_channels_and_marks_are_saved(self):
        t, v = signal(5000)
        write(self.dir / 'a.fgd', t, v)
        r = self.open(self.dir / 'a.fgd')
        r.channels[1].name, r.channels[1].unit, r.channels[1].a = 'Ток', 'А', 0.5
        r.save_channels()
        m = r.add_mark(1.0, 'пуск')
        r.change_mark(m, text='пуск мотора')
        r.change_mark(r.add_mark(1.2, 'лишняя'), delete=True)
        again = self.open(self.dir / 'a.fgd')
        self.assertEqual((again.channels[1].name, again.channels[1].unit, again.channels[1].a), ('Ток', 'А', 0.5))
        self.assertEqual([(m.t, m.text) for m in again.marks], [(1.0, 'пуск мотора')])


class Reading(Dir):
    def test_window_keeps_extremes(self):
        """Каждый выброс виден при любом масштабе, а потери пакетов не стирают линию."""
        for lost in (0.0, 0.2):
            t, v = signal(CHUNK * 20 + 11, lost=lost, seed=3)
            path = self.dir / f'{lost}.fgd'
            write(path, t, v, step=8000)
            r = self.open(path)
            for cols in (50, 700, 5000):
                step = t[-1] / cols
                w = r.window((0, 1), 0, t[-1], step)
                self.assertEqual(w.cuts.size, 0)
                self.assertTrue(np.isfinite(w.mn).all() and np.isfinite(w.mx).all())
                self.assertGreater(w.t.size, 0.95 * min(cols, t.size))
                self.assertEqual(w.mx[1].max(), 900)
                self.assertAlmostEqual(float(w.mn[0].min()), float(v[0].min()), places=3)

    def test_window_grid_is_stable(self):
        t, v = signal(CHUNK * 20)
        write(self.dir / 'a.fgd', t, v, step=8000)
        r = self.open(self.dir / 'a.fgd')
        a = r.window((0,), 5, 25, 0.02)
        b = r.window((0,), 5.013, 25.013, 0.02)
        same = np.intersect1d(a.t, b.t)
        self.assertGreater(same.size, 980)
        inner = same[3:-3]
        np.testing.assert_array_equal(a.mx[0][np.isin(a.t, inner)], b.mx[0][np.isin(b.t, inner)])

    def test_points_and_gap(self):
        t, v = signal(4000)
        t = np.where(np.arange(4000) < 2000, t, t + 60)
        write(self.dir / 'a.fgd', t, v)
        r = self.open(self.dir / 'a.fgd')
        near = r.window((0,), t[1990], t[2010], 0.001 / 8)
        self.assertEqual(near.step, 0.0)
        self.assertEqual(near.cuts.size, 1)
        self.assertEqual(near.t[near.cuts[0]], t[2000])
        far = r.window((0,), 0, t[-1], t[-1] / 100)
        self.assertEqual(far.cuts.size, 1)
        self.assertTrue(((far.t < 2) | (far.t > 59)).all())

    def test_stats_are_exact(self):
        t, v = signal(CHUNK * 70 + 4321, seed=5)
        write(self.dir / 'a.fgd', t, v, step=20000)
        r = self.open(self.dir / 'a.fgd')
        rng = np.random.default_rng(0)
        spans = [(0, t[-1]), (t[100], t[163]), (3.3, 3.31), *np.sort(rng.random((12, 2)) * t[-1], axis=1)]
        for a, b in spans:
            i, j = np.searchsorted(t, a, 'left'), np.searchsorted(t, b, 'right')
            s = r.stats(range(3), a, b)
            x = v[:, i:j].astype(np.float64)
            self.assertEqual(s.rows, j - i)
            np.testing.assert_allclose(s.mean, x.mean(1), rtol=1e-6, atol=1e-4)
            np.testing.assert_allclose(s.std, x.std(1), rtol=1e-6, atol=1e-5)
            np.testing.assert_array_equal(s.mn, x.min(1))
            np.testing.assert_array_equal(s.mx, x.max(1))
            np.testing.assert_array_equal(s.first, x[:, 0])
            np.testing.assert_array_equal(s.last, x[:, -1])

    def test_smooth_rms_of_sine_is_flat(self):
        rate = 2850.0
        t = np.arange(CHUNK * 12) / rate
        v = (325 * np.sin(2 * np.pi * 50 * t)).astype(np.float32)[None]
        write(self.dir / 'a.fgd', t, v, step=5000)
        r = self.open(self.dir / 'a.fgd')
        for step in (1 / 20000, 0.001, 0.005, 0.1):
            w = r.window((0,), 5, 5 + step * 900, step, smooth=max(0.02, 0.02))
            rms = np.sqrt(w.sq[0][20:-20])
            np.testing.assert_allclose(rms, 325 / np.sqrt(2), rtol=0.012 if step < 0.1 else 0.03)
            self.assertLess(np.abs(w.avg[0][20:-20]).max(), 6 if step < 0.1 else 30)

    def test_smooth_rms_is_flat_at_any_zoom(self):
        fs = 9973.0
        t = np.arange(int(fs * 120)) / fs
        write(self.dir / 'a.fgd', t, (325.27 * np.sin(2 * np.pi * 50 * t))[None].astype(np.float32), step=50000)
        rec = self.open(self.dir / 'a.fgd')
        for step in (0.05, 0.02, 0.0105, 0.004, 0.001, 0.0001):
            for width in (0.02, 0.1):
                w = rec.window((0,), 30, min(110, 30 + 1500 * step), step, width)
                rms = np.sqrt(w.sq[0])
                self.assertLess(np.abs(rms - 230).max(), 0.25, (step, width))

    def test_find(self):
        t, v = signal(CHUNK * 30 + 5, seed=7)
        write(self.dir / 'a.fgd', t, v, step=20000)
        r = self.open(self.dir / 'a.fgd')
        spikes = t[np.flatnonzero((v[1][1:] > 500) & (v[1][:-1] <= 500)) + 1]
        found, at = [], -1.0
        while (at := r.find(1, True, 500, at)) is not None:
            found.append(at)
        np.testing.assert_allclose(found, spikes, atol=1e-6)
        back, at = [], t[-1] + 1
        while (at := r.find(1, True, 500, at, forward=False)) is not None:
            back.append(at)
        np.testing.assert_allclose(back[::-1], spikes, atol=1e-6)
        self.assertIsNone(r.find(1, True, 1e6, 0))
        low = np.flatnonzero((v[0][1:] < -326) & (v[0][:-1] >= -326)) + 1
        self.assertAlmostEqual(r.find(0, False, -326, 10.0), float(t[low][t[low] > 10.0][0]), places=6)

    def test_frequency(self):
        t, v = signal(20000)
        write(self.dir / 'a.fgd', t, v)
        self.assertAlmostEqual(self.open(self.dir / 'a.fgd').frequency(0, 1, 3), 50, places=2)

    def test_values_at(self):
        t, v = signal(20000)
        write(self.dir / 'a.fgd', t, v)
        at, x = self.open(self.dir / 'a.fgd').values_at(t[12345] + 1e-5)
        self.assertAlmostEqual(at, t[12345], places=6)
        np.testing.assert_array_equal(x, v[:, 12345])

    def test_read_for_scripts(self):
        t, v = signal(20000)
        write(self.dir / 'a.fgd', t, v)
        r = self.open(self.dir / 'a.fgd')
        r.channels[1].a, r.channels[1].b = 0.5, 3.0
        at, y = r.read(t[100], t[9000], ['CH2', 0])
        np.testing.assert_allclose(at, t[100:9001], rtol=0, atol=1e-6)
        np.testing.assert_allclose(y, np.stack((v[1, 100:9001] * 0.5 + 3, v[0, 100:9001]), axis=1), rtol=1e-6)
        self.assertEqual(r.read()[1].shape, (20000, 3))
        self.assertEqual(r.read(-5, -1)[1].shape, (0, 3))

    def parts(self, t, v, n) -> Recording:
        """Та же запись, разрезанная на файлы по n отсчётов."""
        paths = [self.dir / f'x{i:07}.fgd' for i in range(0, t.size, n)]
        for i, path in zip(range(0, t.size, n), paths):
            write(path, t[i:i + n], v[:, i:i + n])
        r = Recording([Part.open(p) for p in paths])
        self._open.append(r)
        return r

    def test_whole_parts_are_remembered(self):
        """Итоги целых частей берутся из запаса и не отличаются ни от первого раза, ни от записи одним файлом."""
        t, v = signal(CHUNK * 9 + 777)
        write(self.dir / 'one.fgd', t, v)
        one, many = self.open(self.dir / 'one.fgd'), self.parts(t, v, CHUNK * 2 + 333)
        cols, span = (0, 2), (t[0], t[-1])
        for smooth in (0.0, 0.5):
            first = many.window(cols, *span, 0.05, smooth)
            want = [x.copy() for x in (first.t, first.mn, first.mx, *([first.avg, first.sq] if smooth else []))]
            for x in (first.mn, first.mx):
                x[:] = 0                         # показ вправе портить свои массивы
            with mock.patch.object(Part, 'fetch', side_effect=AssertionError('файл прочитан ещё раз')):
                again = many.window(cols, *span, 0.05, smooth)
            for a, b in zip(want, (again.t, again.mn, again.mx, again.avg, again.sq)):
                np.testing.assert_array_equal(a, b)
        a, b = one.stats(cols, *span), many.stats(cols, *span)
        c = many.stats(cols, *span)
        for name in ('mn', 'mx', 'mean', 'std', 'first', 'last'):
            np.testing.assert_allclose(getattr(a, name), getattr(b, name), rtol=1e-6, atol=1e-6)
            np.testing.assert_array_equal(getattr(b, name), getattr(c, name))
        for x in np.random.default_rng(3).uniform(*span, 50):
            self.assertAlmostEqual(one.values_at(x)[0], many.values_at(x)[0], 6)

    def test_unread_part_is_not_remembered(self):
        """Файл был недоступен: пустое место не должно остаться и после его возвращения."""
        t, v = signal(CHUNK * 2)
        r = self.parts(t, v, CHUNK)
        name = r.parts[1].path
        r.parts[1].close()
        name.rename(self.dir / 'away')
        self.assertTrue(np.isnan(r.window((0,), t[0], t[-1], 0.1).mn[0, -5:]).all())
        (self.dir / 'away').rename(name)
        r.parts[1].try_again()
        self.assertFalse(np.isnan(r.window((0,), t[0], t[-1], 0.1).mn).any())

    def test_cache_keeps_its_limit(self):
        cache = fgdfile.BlockCache(limit=1_000_000)
        for i in range(500):
            cache.put((1, i), fgdfile.Block(100, [np.zeros(100)], np.zeros((1, 25, 100), np.float32)))
            cache.get((1, 0))
        kept = [i for i in range(500) if cache.get((1, i))]
        self.assertTrue(80 <= len(kept) <= 100, len(kept))
        self.assertEqual((kept[0], kept[-1]), (0, 499))

    def test_only_a_few_files_stay_open(self):
        """Частей больше, чем разрешено держать открытыми, а читают их сразу несколько потоков."""
        n, count, half = 2000, 14, 0.5 / 2850
        t, v = signal(n * count)
        with mock.patch.object(fgdfile, 'OPEN_FILES', 3):
            r = self.parts(t, v, n)

            def check(seed):
                rng = np.random.default_rng(seed)
                for i in rng.integers(0, n * count - 500, 150):
                    CACHE.drop(r.parts[i // n].uid)
                    np.testing.assert_array_equal(r.read(t[i] - half, t[i + 400] - half, [0])[1][:, 0], v[0, i:i + 400])
            with ThreadPoolExecutor(6) as pool:
                list(pool.map(check, range(6)))
            r.read(t[0], t[1])
            self.assertLessEqual(sum(p._con is not None for p in r.parts), 3)

    def test_vanished_file_leaves_a_blank(self):
        t, v = signal(CHUNK * 4)
        write(self.dir / 'a.fgd', t, v)
        r = self.open(self.dir / 'a.fgd')
        part = r.parts[0]
        part.close()
        (self.dir / 'a.fgd').rename(self.dir / 'b.fgd')
        self.assertTrue(np.isnan(r.window((0,), 0, t[-1], t[-1] / 300).mn).all())
        self.assertEqual(r.absent, 'a.fgd')
        with self.assertRaises(FgdError):
            r.read()
        with self.assertRaises(FgdError):
            export.save_csv(r, self.dir / 'x.csv', [0], 0, 1, export.CsvOptions())
        self.assertEqual([p.name for p in self.dir.iterdir()], ['b.fgd'])
        (self.dir / 'b.fgd').rename(self.dir / 'a.fgd')
        part.try_again()
        np.testing.assert_array_equal(r.read(cols=[0])[1][:, 0], v[0])
        self.assertEqual(r.absent, '')

    def test_nan_does_not_spread(self):
        t, v = signal(CHUNK * 3)
        v[0, 1000:1040] = np.nan
        write(self.dir / 'a.fgd', t, v)
        r = self.open(self.dir / 'a.fgd')
        w = r.window((0,), 0, t[-1], t[-1] / 300)
        self.assertTrue(np.isfinite(w.mn).all())
        self.assertTrue(np.isfinite(r.stats((0,), 0, t[-1]).mean).all())


if __name__ == '__main__':
    unittest.main()
