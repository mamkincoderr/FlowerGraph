"""Старые файлы, экспорт и список записей."""

import os
import sqlite3
import struct
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from core import export, legacy, library, places
from core.export import CsvOptions
from core.fgdfile import CHUNK, Block, Channel, Mark, PartWriter, _put_meta
from core.recorder import RecordOptions, Recorder
from core.recording import Recording
from tests.test_storage import Dir, signal, write


class Files(Dir):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {'LOCALAPPDATA': str(self.dir / 'local'), 'XDG_CACHE_HOME': str(self.dir / 'local')})
        env.start()
        self.addCleanup(env.stop)
        self.out = self.dir / 'out'
        self.out.mkdir()

    def recording(self, n=CHUNK * 2 + 77, **kw):
        t, v = signal(n)
        write(self.dir / 'a.fgd', t, v, **kw)
        r = self.open(self.dir / 'a.fgd')
        r.channels[1].name, r.channels[1].unit, r.channels[1].a, r.channels[1].b = 'Ток', 'А', -0.5, 2.0
        return t, v, r


def read_mat(path) -> dict:
    """Разбор .mat по описанию формата, без кода, который его пишет."""
    data = path.read_bytes()
    assert data[124:128] == b'\x00\x01IM' and len(data) % 8 == 0

    def items(block):
        at = 0
        while at < len(block):
            kind, size = struct.unpack_from('<2I', block, at)
            assert at + 8 + size <= len(block)
            yield kind, block[at + 8:at + 8 + size]
            at += 8 + -(-size // 8) * 8

    def array(body):
        parts = list(items(body))
        kind, shape = parts[0][1][0], struct.unpack('<2i', parts[1][1])
        if kind == 1:
            value = [array(b)[1] for _, b in parts[3:]]
            assert len(value) == shape[0] * shape[1]
        elif kind == 4:
            value = parts[3][1].decode({17: 'utf-16-le'}[parts[3][0]])
            assert len(value) == shape[1]
        else:
            value = np.frombuffer(parts[3][1], {9: '<f8', 7: '<f4'}[parts[3][0]]).reshape(shape, order='F')
        return parts[2][1].decode(), value
    return dict(array(b) for kind, b in items(data[128:]))


class Export(Files):
    def read(self, path, sep=';'):
        lines = path.read_text(encoding='utf-8-sig').splitlines()
        return lines[0], np.array([[float(x.replace(',', '.')) for x in s.split(sep)] for s in lines[1:]])

    def test_csv_all_rows(self):
        t, v, r = self.recording()
        files = export.save_csv(r, self.out / 'a.csv', (0, 1), 1.0001, 3.0001, CsvOptions())
        head, x = self.read(files[0])
        i, j = np.searchsorted(t, (1.0001, 3.0001))
        self.assertEqual(head, 'Время, с;CH1;Ток, А')
        self.assertEqual(len(x), j - i)
        np.testing.assert_allclose(x[:, 0], t[i:j], atol=1e-6)
        np.testing.assert_allclose(x[:, 1], v[0, i:j], rtol=1e-6)
        np.testing.assert_allclose(x[:, 2], -0.5 * v[1, i:j] + 2, rtol=1e-6)

    def test_matlab(self):
        t, v, r = self.recording()
        with mock.patch.object(export, 'STEP', 3000):          # участок собирается из нескольких заходов
            export.save_mat(r, self.out / 'a.mat', 1.0001, 3.0001, (0, 1))
        x = read_mat(self.out / 'a.mat')
        i, j = np.searchsorted(t, (1.0001, 3.0001))
        self.assertEqual((x['names'], x['units']), (['CH1', 'Ток'], [r.channels[0].unit, 'А']))
        self.assertEqual((x['t'].shape, x['y'].shape), ((j - i, 1), (j - i, 2)))
        np.testing.assert_allclose(x['t'][:, 0], t[i:j], atol=1e-9)
        np.testing.assert_allclose(x['y'][:, 0], v[0, i:j], rtol=1e-6)
        np.testing.assert_allclose(x['y'][:, 1], -0.5 * v[1, i:j] + 2, rtol=1e-6)
        self.assertRegex(x['start'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}$')
        with mock.patch.object(export, 'MAT_LIMIT', 1000), self.assertRaises(ValueError):
            export.save_mat(r, self.out / 'b.mat', 0, 9)
        self.assertEqual([p.name for p in self.out.iterdir()], ['a.mat'])

    def test_csv_average_split_and_clock(self):
        t, v, r = self.recording()
        opt = CsvOptions(',', '.', average=0.01, extremes=True, split=100)
        files = export.save_csv(r, self.out / 'a.csv', (0, 1), 0, 3, opt)
        self.assertEqual([f.name for f in files], ['a.csv', 'a_2.csv', 'a_3.csv', 'a_4.csv'])
        head, x = self.read(files[0], ',')
        self.assertEqual(x.shape, (100, 7))
        k = np.floor(t / 0.01 + 1e-9) == 5
        np.testing.assert_allclose(x[5, 1:4], [v[0, k].mean(), v[0, k].min(), v[0, k].max()], rtol=1e-4)
        self.assertTrue((x[:, 5] <= x[:, 6]).all())
        f = export.save_csv(r, self.out / 'b.csv', (0,), 0, 0.01, CsvOptions(time='clock'))[0]
        self.assertRegex(f.read_text(encoding='utf-8-sig').splitlines()[1], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3};')

    def test_cancel_leaves_nothing(self):
        _, _, r = self.recording()
        for save, args in ((export.save_csv, ((0,), 0, 9, CsvOptions())), (export.save_fgd, ()), (export.save_old_fgd, (0, 9))):
            with self.assertRaises(export.Cancelled):
                save(r, self.out / 'x.fgd', *args, progress=lambda p: False)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_previous_file_survives_a_failure(self):
        """Прерванный или неудавшийся экспорт не портит файл, который уже лежал под этим именем."""
        _, _, r = self.recording()
        old = self.out / 'x.csv'
        saves = ((export.save_csv, ((0,), 0, 9, CsvOptions(split=9000))), (export.save_fgd, ()),
                 (export.save_old_fgd, (0, 9)), (export.save_pgc, (0, 9)))
        for save, args in saves:
            old.write_text('прежнее', encoding='utf-8')
            for fault in (dict(progress=lambda p: False), None):
                with self.subTest(save=save.__name__, fault=bool(fault)):
                    if fault:
                        with self.assertRaises(export.Cancelled):
                            save(r, old, *args, **fault)
                    else:
                        with mock.patch('core.export.os.replace', side_effect=PermissionError), \
                                self.assertRaises(PermissionError):
                            save(r, old, *args)
                    self.assertEqual(old.read_text(encoding='utf-8'), 'прежнее')
                    self.assertEqual([f.name for f in self.out.iterdir()], ['x.csv'])
        self.assertEqual(export.save_csv(r, old, (0,), 0, 9, CsvOptions(split=9000)), [old, self.out / 'x_2.csv'])
        self.assertTrue(old.read_text(encoding='utf-8-sig').startswith('Время'))

    def test_fragment_and_merge(self):
        t, v = signal(60000)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.dir / 'r', split=5.0), start=100.0)
        rec.feed(t, v.T)
        rec.add_mark(Mark(12.0, 'тут'))
        rec.stop()
        self._open.append(rec.recording)
        whole = self.open(export.save_fgd(rec.recording, self.out / 'w.fgd'))
        self.assertEqual((whole.rows, len(whole.parts), whole.start), (60000, 1, 100.0))
        np.testing.assert_array_equal(whole.views()[0].read_rows(0, 60000, range(3))[1][0], v)
        part = self.open(export.save_fgd(rec.recording, self.out / 'p.fgd', 10.0001, 14.0001, cols=(2, 0)))
        i, j = np.searchsorted(t, (10.0001, 14.0001))
        np.testing.assert_array_equal(part.views()[0].read_rows(0, j, (0, 1))[1][0], v[[2, 0], i:j])
        self.assertEqual([(m.t, m.text) for m in part.marks], [(12.0, 'тут')])

    def test_old_fgd_roundtrip(self):
        t, v, r = self.recording()
        path = export.save_old_fgd(r, self.out / 'old.fgd', 0, t[-1])
        block, = legacy.read_blocks(path)
        self.assertEqual((block.rows, block.channels[1].name, block.channels[1].a), (t.size, 'Ток', -0.5))
        c = legacy.open_block(path, block)
        c.done.wait()
        self.assertEqual(c.error, '')
        self._open.append(c.recording)
        np.testing.assert_array_equal(c.recording.views()[0].read_rows(0, t.size, range(3))[1][0], v)
        self.assertEqual(c.recording.title, 'old')
        again = legacy.open_block(path, block)
        self.assertIsInstance(again, Recording)
        self._open.append(again)

    def test_pgc_roundtrip(self):
        t, v, r = self.recording(5000)
        path = export.save_pgc(r, self.out / 'x.pgc', 0, t[-1])
        c = legacy.open_block(path, legacy.read_blocks(path)[0])
        c.done.wait()
        self._open.append(c.recording)
        got = c.recording.views()[0].read_rows(0, 5000, range(3))[1][0]
        np.testing.assert_allclose(got[1], -0.5 * v[1] + 2, atol=0.02)

    def test_averaged_recording_to_csv(self):
        t, v = signal(30000)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.dir / 'r', average=0.1), start=0)
        rec.feed(t, v.T)
        rec.stop()
        self._open.append(rec.recording)
        f = export.save_csv(rec.recording, self.out / 'a.csv', (1,), 0, 99, CsvOptions(extremes=True))[0]
        head, x = self.read(f)
        self.assertEqual(head, 'Время, с;CH1 среднее;CH1 мин;CH1 макс')
        self.assertEqual(x[:, 3].max(), 900)


class OldCalibration(Files):
    def test_cal_next_to_old_file(self):
        """Прежняя программа хранила калибровку рядом с файлом."""
        t, v, r = self.recording(3000)
        export.save_old_fgd(r, self.out / 'old.fgd', 0, 10, (0, 1))
        from core.calib_file import cal_path_for, save_calibration
        save_calibration(cal_path_for(self.out / 'old.fgd'), ['Ua', 'КПД'], ['В', '%'], [2.0, 0.1], [1.0, 0.0])
        block, = legacy.read_blocks(self.out / 'old.fgd')
        self.assertEqual([(c.name, c.unit, c.a, c.b) for c in block.channels], [('Ua', 'В', 2.0, 1.0), ('КПД', '%', 0.1, 0.0)])


class OldMarkers(Files):
    def test_empty_rows_become_gaps(self):
        from core.session import Block, ChannelInfo
        t = np.arange(20000) / 1000.0
        v = np.random.default_rng(0).normal(size=(20000, 2)).astype(np.float32)
        v[5000:5003] = np.nan
        block = legacy.OldBlock(0, 0.0, 20000, [Channel('a', 'a'), Channel('b', 'b')])
        with mock.patch.object(legacy, '_read', lambda *a: iter([(t, v)])):
            c = legacy.Converter(self.dir / 'x.fgd', block, self.out / 'c.fgd')
            c.done.wait()
        self._open.append(c.recording)
        self.assertEqual(c.recording.rows, 19997)
        self.assertTrue(np.isfinite(c.recording.window((0,), 0, 20, 0.05).mn).all())
        self.assertTrue(Block and ChannelInfo)


class Library(Files):
    def test_scan_and_recover(self):
        t, v = signal(9000)
        w = PartWriter(self.out / 'broken.fgd', [Channel(str(i), f'CH{i}') for i in range(3)],
                       {'recording_id': 'b', 'part': 1, 'start': 500.0})
        w.append(t, v[None])
        w.commit()
        w.abandon()
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.out, split=1.0), start=1000.0)
        rec.feed(t, v.T)
        rec.stop()
        self._open.append(rec.recording)
        live = Recorder([Channel('x', 'x')], RecordOptions(self.out), start=2000.0)
        live.feed(t[:10], v[:1, :10].T)
        time.sleep(0.2)
        items = library.scan(self.out)
        self.assertEqual([(i.start, len(i.paths), i.closed, i.busy) for i in items],
                         [(2000.0, 1, False, True), (1000.0, 4, True, False), (500.0, 1, False, False)])
        self.assertAlmostEqual(items[1].seconds, t[-1], places=4)
        done = library.recover_all(self.out)
        self.assertEqual([(p.name, n) for p, n in done], [('broken.fgd', 9000)])
        live.stop()
        self._open.append(live.recording)
        self.assertTrue(all(i.closed for i in library.scan(self.out)))

    def test_live_recording_of_another_user(self):
        """Меток чужого пользователя не видно, но идущая запись отмечается и в самом файле."""
        t, v = signal(20000)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.out), start=1000.0)
        rec.feed(t[:9000], v[:, :9000].T)
        time.sleep(1.2)
        other = str(self.dir / 'other')
        with mock.patch.dict(os.environ, {'LOCALAPPDATA': other, 'XDG_CACHE_HOME': other}):
            self.assertEqual(library.recover_all(self.out), [])
            self.assertTrue(library.scan(self.out)[0].busy)
        rec.feed(t[9000:], v[:, 9000:].T)
        rec.stop()
        self._open.append(rec.recording)
        self.assertEqual([p.state.rows for p in rec.recording.parts], [20000])

    def test_quick_restart_after_a_crash(self):
        """Программа упала и сразу запущена снова: список записей не мешает восстановлению."""
        t, v = signal(3000)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.out), start=1000.0)
        rec.feed(t, v.T)
        time.sleep(1.2)
        rec._writer.abandon()                    # как при сбое: файл не закрыт, метка осталась, но свободна
        rec._writer = None
        rec._busy._file.close()
        self.assertFalse(library.scan(self.out)[0].busy)
        self.assertEqual([n for _, n in library.recover_all(self.out)], [3000])
        self.assertEqual(list(places.local_dir('busy').iterdir()), [])
        rec.stop()

    def test_closed_file_with_a_tail(self):
        """Так 0.8.0.0 оставляла файл, который посреди записи закрыла другая программа: конец в нём не показывался."""
        t, v = signal(CHUNK + 5000)
        path, a = self.out / 'a.fgd', CHUNK + 300
        write(path, t[:a], v[:, :a])
        con = sqlite3.connect(path)
        for i in range(a, t.size, 100):
            con.execute('INSERT INTO tail(rows, data) VALUES(?,?)', (100, Block(100, [t[i:i + 100]], v[None, :, i:i + 100]).encode()))
        con.commit()
        con.close()
        live = write(self.out / 'a_02.fgd', t + 100, v, finish=False)
        live.post(lambda con: _put_meta(con, {'heartbeat': time.time()}))
        live.commit()
        self.assertEqual(library.recover_all(self.out), [])          # запись ещё идёт, её части не трогаются
        live.finish()
        self.assertEqual([(p.name, n) for p, n in library.recover_all(self.out)], [('a.fgd', t.size)])
        view = self.open(path).views()[0]
        np.testing.assert_array_equal(view.read_rows(0, t.size, range(3))[1][0], v)
        self.assertEqual(library.recover_all(self.out), [])

    def test_scan_takes_files_from_elsewhere(self):
        t, v = signal(3000)
        write(self.dir / 'far.fgd', t, v)
        write(self.out / 'near.fgd', t, v)
        (self.dir / 'bad.fgd').write_bytes(b'junk')
        items = library.scan(self.out, [self.dir / 'far.fgd', self.out / 'near.fgd', self.dir / 'bad.fgd',
                                        self.dir / 'absent.fgd'])
        self.assertEqual({p.name for i in items for p in i.paths} >= {'far.fgd', 'near.fgd'}, True)
        self.assertEqual(sum(len(i.paths) for i in items), 2)

    def test_unfinished_export_is_not_a_recording(self):
        """Экспорт в папку записей из другого окна: чужой недописанный файл не трогаем и не показываем."""
        t, v = signal(100)
        write(self.dir / '~1a2b3c4d_a.fgd', t, v, finish=False).abandon()
        self.assertEqual(library.scan(self.dir), [])
        self.assertEqual(library.recover_all(self.dir), [])

    def test_copies_are_separate(self):
        """Копия файла в той же папке — отдельная запись, а не вторая часть."""
        t, v = signal(3000)
        for name in ('Тест.fgd', 'Тест - копия.fgd', 'Тест_02.fgd'):
            write(self.out / name, t, v)
        items = library.scan(self.out)
        self.assertEqual(sorted(i.title for i in items), ['Тест', 'Тест - копия', 'Тест_02'])
        self.assertEqual([len(i.paths) for i in items], [1, 1, 1])
        self.assertEqual([self.open(self.out / n).rows for n in ('Тест.fgd', 'Тест_02.fgd')], [3000, 3000])

    def test_rename_moves_every_part(self):
        t, v = signal(9000)
        rec = Recorder([Channel(str(i), f'CH{i}') for i in range(3)], RecordOptions(self.out, split=1.0), start=1000.0)
        rec.feed(t, v.T)
        rec.stop()
        rec.recording.close()
        item, = library.scan(self.out)
        for name in ('', 'a/b', 'точка.', 'a:b'):
            self.assertRaises(ValueError, library.rename, item, name)
        library.rename(item, 'Пуск насоса')
        self.assertEqual(sorted(p.name for p in self.out.glob('*.fgd')),
                         ['Пуск насоса.fgd', 'Пуск насоса_02.fgd', 'Пуск насоса_03.fgd', 'Пуск насоса_04.fgd'])
        item, = library.scan(self.out)
        self.assertEqual((item.title, len(item.paths)), ('Пуск насоса', 4))
        write(self.out / 'Занято_02.fgd', t, v)
        self.assertRaises(ValueError, library.rename, item, 'Занято')
        self.assertEqual(self.open(item.paths[0]).rows, 9000)

    def test_places(self):
        self.assertTrue(places.recordings_dir().name == 'FlowerGraph')
        self.assertIsNone(places.BusyMark('нет такой').busy())


if __name__ == '__main__':
    unittest.main()
