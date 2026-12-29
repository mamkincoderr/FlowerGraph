"""Непрерывная запись: части, усреднение, порядок времени, ошибки диска."""

import sqlite3
import time
import unittest
from unittest import mock

import numpy as np

from core import fgdfile, recorder
from core.fgdfile import CHUNK, Channel, FgdError, Mark, PartWriter, recover
from core.recorder import Averager, RecordOptions, Recorder
from core.recording import Recording, open_recording
from tests.test_storage import Dir, signal


def channels(n=3):
    return [Channel(f'c{i}', f'CH{i + 1}') for i in range(n)]


class AveragerTest(unittest.TestCase):
    def test_matches_direct(self):
        t, v = signal(50000, lost=0.05)
        for width, step in ((0.1, 7), (0.01, 311), (3.0, 5000)):
            a = Averager(width)
            out = [a.add(t[i:i + step], v[:, i:i + step]) for i in range(0, t.size, step)] + [a.flush()]
            tt = np.concatenate([o[0] for o in out])
            vv = np.concatenate([o[1] for o in out if o[1] is not None], axis=2)
            k = np.floor(t / width + 1e-9).astype(int)
            keys = np.unique(k)
            np.testing.assert_allclose(tt, (keys + 0.5) * width)
            for j in range(0, keys.size, max(1, keys.size // 40)):
                x = v[:, k == keys[j]].astype(np.float64)
                np.testing.assert_allclose(vv[0, :, j], x.min(1))
                np.testing.assert_allclose(vv[1, :, j], x.max(1))
                np.testing.assert_allclose(vv[2, :, j], x.mean(1), rtol=1e-5, atol=1e-3)
                np.testing.assert_allclose(vv[3, :, j], x.std(1), rtol=1e-5, atol=1e-3)


class RecorderTest(Dir):
    def record(self, t, v, step=400, **kw):
        r = Recorder(channels(), RecordOptions(self.dir, **kw), start=1.7e9)
        for i in range(0, t.size, step):
            r.feed(t[i:i + step], v[:, i:i + step].T)
        return r

    def check(self, r, t, v, start=0.0):
        """И на экране, и после открытия с диска — те же отсчёты, без потерь и повторов; все файлы закрыты."""
        self._open.append(r.recording)
        for rec in (r.recording, self.open(r.recording.parts[-1].path)):
            parts = [w.read_rows(0, w.rows, range(3)) for w in rec.views()]
            np.testing.assert_allclose(np.concatenate([p[0] for p in parts]), t, atol=1e-6)
            np.testing.assert_array_equal(np.concatenate([p[1][0] for p in parts], axis=1), v)
            self.assertFalse(rec.damaged or rec.absent)
        self.assertTrue(all(p.closed for p in rec.parts))
        self.assertEqual([p for p in self.dir.rglob('*') if p.is_file() and p.suffix != '.fgd'], [])
        return rec

    def test_parts_join_without_loss(self):
        t, v = signal(120000)
        r = self.record(t, v, split=10.0)
        r.add_mark(Mark(41.0, 'в конце'))
        r.stop()
        names = sorted(p.name for p in self.dir.iterdir())
        self.assertEqual(len(names), 5)
        self.assertTrue(names[1].endswith('_02.fgd'), names)
        rec = self.open(self.dir / names[3])          # открывается вся запись по любой части
        self.assertEqual((rec.rows, len(rec.parts)), (t.size, 5))
        got = np.concatenate([w.read_rows(0, w.rows, range(3))[1][0] for w in rec.views()], axis=1)
        np.testing.assert_array_equal(got, v)
        self.assertEqual([m.text for m in rec.marks], ['в конце'])
        s = rec.stats((0,), 5.0001, 38.0001)
        i, j = np.searchsorted(t, (5.0001, 38.0001))
        self.assertAlmostEqual(s.std[0], v[0, i:j].astype(float).std(), places=4)

    def test_keep_last_parts(self):
        t, v = signal(120000)
        r = self.record(t, v, split=10.0, keep=2)
        r.stop()
        self.assertEqual(len(list(self.dir.iterdir())), 2)
        self.assertAlmostEqual(r.recording.span()[1], t[-1], places=5)

    def test_part_deleted_while_being_read(self):
        """Старая часть удалилась, пока её рисуют: пустое место вместо ошибки."""
        t, v = signal(60000)
        r = self.record(t, v, split=10.0)
        r.stop()
        rec = r.recording
        views = rec.views()
        rec.parts[0].drop()
        rows, x = views[0].read_rows(0, 100, (0,))
        with mock.patch.object(Recording, 'views', lambda _: views):
            w = rec.window((0, 1), 0, t[-1], t[-1] / 500)
            s = rec.stats((0,), 0, t[-1])
        rec.close()
        self.assertTrue(np.isnan(x).all() and (np.diff(rows) > 0).all())
        left = float(v[0][t >= views[1].t0].max())
        self.assertAlmostEqual(float(np.nanmax(w.mx[0])), left, places=4)
        self.assertAlmostEqual(float(s.mx[0]), left, places=4)
        self.assertFalse(rec.damaged)

    def test_rate_with_short_history(self):
        """Удаление старых частей не занижает частоту и не укорачивает время записи."""
        r = Recorder(channels(), RecordOptions(self.dir, split=0.5, keep=2), start=0)
        for i in range(40):
            n = np.arange(100) + i * 100
            r.feed(n / 1000, np.zeros((100, 3), np.float32))
            time.sleep(0.1)
        status = r.status()
        r.stop()
        self.assertAlmostEqual(status.rate, 1000, delta=150)
        self.assertGreater(status.seconds, 3.5)

    def test_average(self):
        t, v = signal(30000)
        r = self.record(t, v, average=0.1)
        r.stop()
        rec = self.open(next(self.dir.iterdir()))
        self.assertEqual(rec.averaged, 0.1)
        self.assertEqual(rec.rows, int(t[-1] / 0.1) + 1)
        w = rec.window((0, 1), 0, t[-1], t[-1] / 40)
        self.assertEqual(w.mx[1].max(), v[1].max())
        self.assertAlmostEqual(rec.stats((0,), 0, 99).std[0], v[0].std(), delta=0.3)

    def test_time_only_grows(self):
        t, v = signal(3000)
        r = Recorder(channels(), RecordOptions(self.dir), start=0)
        r.feed(t[:1000] + 5, v[:, :1000].T)
        r.feed(t[1000:2000], v[:, 1000:2000].T)
        r.gap(5.3, 9)
        r.feed(t[2000:] + 9, v[:, 2000:].T)
        r.stop()
        rec = self.open(next(self.dir.iterdir()))
        tt, _ = rec.views()[0].read_rows(0, rec.rows, ())
        self.assertEqual(tt.size, 3000)
        self.assertTrue((np.diff(tt) > 0).all())
        self.assertEqual([(g.t0, g.t1) for g in rec.gaps], [(5.3, 9.0)])

    def test_disk_error_moves_rows_to_new_part(self):
        t, v = signal(60000)
        r = Recorder(channels(), RecordOptions(self.dir), start=0)
        r.feed(t[:20000], v[:, :20000].T)
        time.sleep(0.2)
        real = PartWriter.commit
        failed = []

        def broken(self, final=False, meta=None):
            if not failed:
                failed.append(1)
                raise sqlite3.OperationalError('disk I/O error')
            return real(self, final, meta)
        with mock.patch.object(PartWriter, 'commit', broken):
            r.feed(t[20000:40000], v[:, 20000:40000].T)
            time.sleep(1.4)
            r.feed(t[40000:], v[:, 40000:].T)
            r.stop()
        self.assertTrue(failed)
        self.assertEqual(len(self.check(r, t, v).parts), 2)

    def test_file_closed_by_another_program(self):
        """Другая программа закрыла файл посреди записи: дальше новый файл, без потерь, повторов и спрятанных отсчётов."""
        for first in (CHUNK + 900, CHUNK):       # с начатым куском и ровно на границе
            with self.subTest(first=first):
                t, v = signal(30000)
                r = Recorder(channels(), RecordOptions(self.dir / str(first)), start=0)
                r.feed(t[:first], v[:, :first].T)
                time.sleep(1.2)
                self.assertEqual(recover(r.recording.parts[0].path), first)
                with self.assertLogs('core.recorder', 'ERROR'):
                    for i in range(first, t.size, 3000):
                        r.feed(t[i:i + 3000], v[:, i:i + 3000].T)
                        time.sleep(0.2)
                    time.sleep(1.0)
                self.assertEqual(r.status().error, '')
                r.stop()
                rec = self.check(r, t, v)
                self.assertEqual([p.state.rows for p in rec.parts], [first, t.size - first])

    def test_first_commit_fails(self):
        t, v = signal(9000)
        real = PartWriter.commit
        with mock.patch.object(PartWriter, 'commit', autospec=True, side_effect=[OSError('нет диска'), None, None]) as commit:
            r = Recorder(channels(), RecordOptions(self.dir), start=0)
            r.feed(t[:3000], v[:, :3000].T)
            time.sleep(0.3)
            commit.side_effect = real
            r.feed(t[3000:], v[:, 3000:].T)
            r.stop()
        self.check(r, t, v)
        self.assertEqual(len(list(self.dir.iterdir())), 1)

    def test_marks_wait_for_the_disk(self):
        """Диск пропал на секунду: метки и разрывы этого времени остаются на своих местах."""
        t, v = signal(12000)
        real = PartWriter.commit
        away = []

        def commit(self, final=False, meta=None):
            if away:
                raise sqlite3.OperationalError('disk I/O error')
            return real(self, final, meta)
        with mock.patch.object(PartWriter, 'commit', commit), mock.patch.object(recorder, 'RETRY', 0.2):
            r = Recorder(channels(), RecordOptions(self.dir), start=0)
            r.feed(t[:3000], v[:, :3000].T)
            r.add_mark(Mark(0.5, 'до'))
            time.sleep(1.3)
            r.feed(t[3000:4000], v[:, 3000:4000].T)
            r.add_mark(Mark(1.5, 'не успела'))
            r.gap(t[3999], t[4000])
            r.feed(t[4000:5000], v[:, 4000:5000].T)
            away.append(1)
            time.sleep(1.2)
            r.feed(t[5000:8000], v[:, 5000:8000].T)
            mark = Mark(2.5)
            r.add_mark(mark)
            r.gap(t[7999], t[8000])
            r.feed(t[8000:], v[:, 8000:].T)
            time.sleep(0.3)
            self.assertTrue(r.status().error)
            self.assertEqual(r.recording.rows, 3000)          # видно то, что в файле, без повторов
            r.recording.change_mark(mark, text='без диска')
            away.clear()
            time.sleep(1.2)
            self.assertEqual(r.status().error, '')
            r.stop()
        rec = self.check(r, t, v)
        for x in (rec, r.recording):
            self.assertEqual([m.text for m in x.marks], ['до', 'не успела', 'без диска'])
            self.assertEqual([(p.state.rows, [g.row for g in p.gaps]) for p in x.parts], [(3000, []), (9000, [1000, 5000])])

    def test_crash_does_not_stop_recording(self):
        """Не хватило памяти на одну пачку: потеряна она одна, запись идёт дальше."""
        t, v = signal(9000)
        real = PartWriter.append
        r = Recorder(channels(), RecordOptions(self.dir), start=0)
        r.feed(t[:3000], v[:, :3000].T)
        time.sleep(1.2)
        with mock.patch.object(PartWriter, 'append', side_effect=MemoryError()), self.assertLogs('core.recorder', 'ERROR'):
            r.feed(t[3000:4000], v[:, 3000:4000].T)
            time.sleep(0.2)
        self.assertIs(PartWriter.append, real)
        r.feed(t[4000:], v[:, 4000:].T)
        time.sleep(0.2)
        self.assertFalse(r.done.is_set())
        r.stop()
        self.assertEqual((r.status().lost, r.reason), (1000, ''))
        left = np.r_[0:3000, 4000:9000]
        self.check(r, t[left], v[:, left])

    def test_endless_crash_stops_recording(self):
        t, v = signal(9000)
        r = Recorder(channels(), RecordOptions(self.dir), start=0)
        r.feed(t[:3000], v[:, :3000].T)
        time.sleep(1.2)
        with mock.patch.object(PartWriter, 'append', side_effect=ValueError('сбой')), self.assertLogs('core.recorder', 'ERROR'):
            for i in range(3000, 9000, 300):
                r.feed(t[i:i + 300], v[:, i:i + 300].T)
                time.sleep(0.06)
            self.assertTrue(r.done.wait(3))
        self.assertEqual((r.reason, r.status().error), ('error', 'сбой'))
        self.assertEqual(len(list(self.dir.iterdir())), 1)
        self.check(r, t[:3000], v[:, :3000])

    def test_edit_reaches_its_part(self):
        """Метку правят в тот миг, когда её часть уже закрылась."""
        t, v = signal(60000)
        r = self.record(t, v, split=10.0)
        time.sleep(0.3)
        first = r.recording.parts[0]
        r.edit(first, lambda con: con.execute("INSERT INTO mark(t, kind, text) VALUES(1, 'mark', 'сюда')"))
        r.stop()
        self.assertEqual([m.text for m in self.open(first.path).parts[0].marks], ['сюда'])

    def test_missing_folder_uses_spare(self):
        t, v = signal(9000)
        r = Recorder(channels(), RecordOptions(self.dir / 'a', spare=self.dir / 'b'), start=0)
        r.feed(t[:3000], v[:, :3000].T)
        time.sleep(1.2)
        real = PartWriter.__init__

        def init(self, path, *a, **k):
            if 'b' != path.parent.name:
                raise FgdError('папка пропала')
            real(self, path, *a, **k)
        with mock.patch.object(PartWriter, '__init__', init), \
                mock.patch.object(PartWriter, 'commit', side_effect=[OSError('нет диска'), None, None]):
            r.feed(t[3000:], v[:, 3000:].T)
            time.sleep(1.3)
        r.stop()
        self.assertEqual(r.recording.rows, t.size)
        self.assertEqual([p.path.name[19:] for p in r.recording.parts][1:], ['_02.fgd'])
        self._open.append(r.recording)

    def test_low_space_stops_cleanly(self):
        t, v = signal(5000)
        r = self.record(t, v, reserve=1 << 60)
        self.assertTrue(r.done.wait(3))
        self.assertEqual(r.reason, 'disk')
        self.assertTrue(all(p.closed for p in r.recording.parts if p.state.rows))

    def test_nothing_received_leaves_no_file(self):
        r = Recorder(channels(), RecordOptions(self.dir), start=0)
        r.stop()
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_status(self):
        t, v = signal(20000)
        r = self.record(t, v)
        time.sleep(1.3)
        s = r.status()
        self.assertEqual(s.rows, 20000)
        self.assertGreater(s.free, 0)
        self.assertEqual((s.lost, s.error), (0, ''))
        r.stop()


if __name__ == '__main__':
    unittest.main()
