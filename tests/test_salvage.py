"""Повреждённые файлы: остальное видно, уцелевшее переносится в новый файл."""

import sqlite3
import unittest

import numpy as np

from core.fgdfile import CHUNK, Channel, Damaged, FgdError, Mark, Part, reason
from core.recorder import RecordOptions, Recorder
from core.recording import open_recording
from core.salvage import salvage
from tests.test_storage import Dir, signal, write


class Salvage(Dir):
    def cut(self, name, share):
        """Копия, оборванная на части файла."""
        path = self.dir / name
        data = path.read_bytes()
        path.write_bytes(data[:int(len(data) * share)])
        return path

    def test_cut_copy(self):
        t, v = signal(CHUNK * 60 + 100)
        write(self.dir / 'a.fgd', t, v)
        path = self.cut('a.fgd', 0.6)
        with self.assertRaises(Damaged):
            Part.open(path)
        shares = []
        rows = salvage(path, lambda p: shares.append(p) or True)
        self.assertGreater(rows, 0.45 * t.size)
        self.assertEqual(sorted(shares), shares)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ['a.fgd', 'a.fgd.bad'])
        r = self.open(path)
        self.assertEqual((r.rows, r.start, r.channels[1].name), (rows, 1.7e9, 'CH2'))
        tt, vv = r.views()[0].read_rows(0, rows, range(3))
        np.testing.assert_array_equal(vv[0], v[:, :rows])
        self.assertLess(np.abs(tt - t[:rows]).max(), 2e-7)
        self.assertFalse(r.damaged)

    def test_hole_inside(self):
        """Пропавший кусок на графике пуст, а при спасении становится разрывом."""
        t, v = signal(CHUNK * 20 + 5)
        write(self.dir / 'a.fgd', t, v)
        con = sqlite3.connect(self.dir / 'a.fgd')
        con.execute("UPDATE chunk SET data=x'00' WHERE id=7")
        con.execute("UPDATE lod SET data=zeroblob(100) WHERE id=0")
        con.execute('INSERT INTO gap VALUES(?,?,?)', (12 * CHUNK + 3, float(t[12 * CHUNK + 2]), float(t[12 * CHUNK + 3])))
        con.execute("INSERT INTO mark(t, kind, text) VALUES(9.0, 'mark', 'тут')")
        con.commit()
        con.close()
        r = self.open(self.dir / 'a.fgd')
        self.assertEqual(r.rows, t.size)
        near = r.window((0,), t[7 * CHUNK - 50], t[8 * CHUNK + 50], 0.0001)
        self.assertTrue(r.damaged)
        self.assertGreater(np.isfinite(near.mn[0]).sum(), 90)
        far = r.window((0,), 0, t[-1], t[-1] / 20)
        self.assertTrue(np.isfinite(far.mn[0][-3:]).all())
        r.close()
        self.assertEqual(salvage(self.dir / 'a.fgd'), t.size - CHUNK)
        r = self.open(self.dir / 'a.fgd')
        self.assertEqual([g.row for g in r.gaps], [7 * CHUNK, 11 * CHUNK + 3])
        self.assertAlmostEqual(r.gaps[0].t1, t[8 * CHUNK], places=6)
        self.assertEqual([m.text for m in r.marks], ['тут'])
        tt, vv = r.views()[0].read_rows(0, r.rows, range(3))
        np.testing.assert_array_equal(vv[0][:, 7 * CHUNK:], v[:, 8 * CHUNK:])

    def test_one_bad_channel(self):
        from core import columns
        t, v = signal(CHUNK * 3)
        write(self.dir / 'a.fgd', t, v)
        con = sqlite3.connect(self.dir / 'a.fgd')
        data = bytearray(con.execute('SELECT data FROM chunk WHERE id=1').fetchone()[0])
        ends = columns.Packed(bytes(data))._ends
        base = 4 + 4 * len(ends)
        data[base + ends[0] + 40:base + ends[0] + 60] = bytes(20)
        con.execute('UPDATE chunk SET data=? WHERE id=1', (bytes(data),))
        con.commit()
        con.close()
        r = self.open(self.dir / 'a.fgd')
        _, x = r.views()[0].read_rows(0, t.size, range(3))
        self.assertTrue(np.isnan(x[0, 0, CHUNK:2 * CHUNK]).all())
        np.testing.assert_array_equal(x[0, 1:], v[1:])
        np.testing.assert_array_equal(x[0, 0, 2 * CHUNK:], v[0, 2 * CHUNK:])
        self.assertTrue(r.damaged)

    def test_other_parts_stay_open(self):
        t, v = signal(CHUNK * 120)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.dir, split=60.0), start=1000.0)
        rec.feed(t, v.T)
        rec.stop()
        rec.recording.close()
        parts = sorted(p.path for p in rec.recording.parts)
        self.assertGreater(len(parts), 4)
        bad = self.cut(parts[2].name, 0.5)
        r = self.open(parts[0])
        self.assertEqual((len(r.parts), r.broken), (len(parts) - 1, [bad]))
        r.close()
        self.assertGreater(salvage(bad), 0)
        r = self.open(parts[0])
        self.assertEqual((len(r.parts), r.broken), (len(parts), []))

    def test_interrupted_and_hopeless(self):
        t, v = signal(CHUNK * 30)
        write(self.dir / 'a.fgd', t, v)
        path = self.cut('a.fgd', 0.7)
        self.assertEqual(salvage(path, lambda p: False), 0)
        self.assertEqual([p.name for p in self.dir.iterdir()], ['a.fgd'])
        self.cut('a.fgd', 0.05)
        self.assertRaises(FgdError, salvage, path)
        self.assertEqual([p.name for p in self.dir.iterdir()], ['a.fgd'])

    def test_unclosed_with_tail(self):
        t, v = signal(CHUNK * 2 + 3000)
        w = write(self.dir / 'a.fgd', t, v, finish=False, commit=1)
        w.add_mark(Mark(1.0, 'x'))
        w.append(t + 1000, v[None])
        w.commit()
        files = {p.name: p.read_bytes() for p in self.dir.iterdir() if p.suffix != '.fgd-shm'}
        w.finish()
        far = self.dir / 'copy'
        far.mkdir()
        for name, data in files.items():         # как после сбоя: журнал рядом с файлом
            (far / name).write_bytes(data)
        self.assertIn('a.fgd-wal', files)
        self.assertEqual(salvage(far / 'a.fgd'), 2 * t.size)
        self.assertEqual(sorted(p.name for p in far.iterdir()), ['a.fgd', 'a.fgd.bad', 'a.fgd.bad-wal'])
        r = self.open(far / 'a.fgd')
        self.assertEqual((r.parts[0].closed, [m.text for m in r.marks]), (True, ['x']))
        np.testing.assert_array_equal(r.views()[0].read_rows(t.size, 2 * t.size, range(3))[1][0], v)

    def test_reasons_are_plain(self):
        def fail(func):
            try:
                func()
            except Exception as e:
                return reason(e)
        (self.dir / 'x.fgd').write_bytes(b'junk')
        self.assertEqual(fail(lambda: open(self.dir / 'нет.fgd')), 'файл не найден')
        self.assertEqual(fail(lambda: open_recording(self.dir / 'x.fgd')), 'не запись FlowerGraph')
        self.assertEqual(reason(PermissionError(13, 'Permission denied')), 'нет доступа')
        self.assertEqual(reason(OSError(28, 'No space left on device')), 'на диске нет места')
        con = sqlite3.connect(self.dir / 'x.fgd')
        text = fail(lambda: con.execute('SELECT * FROM t'))
        con.close()
        self.assertEqual(text, 'файл повреждён')


if __name__ == '__main__':
    unittest.main()
