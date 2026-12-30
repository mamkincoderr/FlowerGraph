"""Кадры COM-порта: рисунок состава, лента принятых кадров, подсказка по настройкам."""

import os
import struct
import time
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest('нужен PySide6')

from core.frames import CODES, Layout, crc_ok
from core.i18n import set_lang
from plugins import com_ascii_source, com_cobs_source, com_mcobs_source
from plugins.cobs_codec import crc16
from tests.test_acquisition import FakePort, cobs
from ui import acquisition, source_dialog
from ui.acquisition import KINDS
from ui.frame_view import LAST, SKIP, FramePicture, few


def layout(kind='com_cobs', **cfg) -> Layout:
    return Layout.of(kind, KINDS[kind].config.from_dict(cfg))


def body(i, *values, count=True, crc=True, fmt='h') -> bytes:
    raw = (bytes([i & 255]) if count else b'') + struct.pack(f'<{len(values)}{fmt}', *values)
    return cobs(raw + (struct.pack('<H', crc16(raw)) if crc else b''))[:-1]


class LayoutTests(unittest.TestCase):
    def test_same_as_plugins(self):
        """Размеры, типы и CRC для показа те же, по которым кадры разбирает приём."""
        self.assertEqual(list(CODES), com_cobs_source.DATA_FORMATS)
        self.assertEqual(CODES, com_cobs_source._STRUCT_FMT)
        raw = bytes(range(40))
        self.assertTrue(crc_ok(raw + struct.pack('<H', crc16(raw))))
        for kind, cfg in (('com_ascii', {}), ('com_cobs', dict(has_count=True, use_crc=True, data_format='int32')),
                          ('com_mcobs', dict(has_count=False, use_crc=True, batch_size=8))):
            source = KINDS[kind].source(KINDS[kind].config.from_dict(dict(baudrate=921600, n_channels=5, **cfg)))
            self.assertAlmostEqual(layout(kind, n_channels=5, **cfg).rate(5, 921600), source._rate_from_baud())

    def test_length_on_the_wire(self):
        for n in (1, 3, 16, 60, 64):
            lay = layout(has_count=True, use_crc=True, data_format='float32')
            self.assertGreaterEqual(lay.length(n), len(body(0, *[1.5] * n, fmt='f')) + 1)
        self.assertEqual(layout(has_count=True, use_crc=True).length(3), len(body(1, 7, 8, 9)) + 1)

    def test_fields(self):
        f = layout(has_count=True, use_crc=True).parse(body(17, 300, -5))
        self.assertEqual([c.text for c in f.cells], ['17', '300', '−5', '✓'])
        self.assertEqual([c.data for c in f.cells[:3]], [b'\x11', b'\x2c\x01', b'\xfb\xff'])
        self.assertEqual((f.channels, f.problem), (2, ''))
        f = layout('com_mcobs', batch_size=4, has_count=False, use_crc=False).parse(body(0, *range(8), count=False, crc=False))
        self.assertEqual([(c.field.sample, c.field.channel) for c in f.cells], [(s, c) for s in range(4) for c in range(2)])
        f = layout('com_ascii').parse(b'00300.0 -0012.5 ')
        self.assertEqual([c.text for c in f.cells], ['300,0', '−12,5'])

    def test_problems(self):
        lay = layout(has_count=True, use_crc=True, n_channels=2)
        good = body(1, 5, 6)
        broken = bytes([*good[:-1], good[-1] ^ 1])
        self.assertEqual(lay.parse(good).problem, '')
        self.assertEqual(lay.parse(broken).problem, 'CRC-16 не сходится')
        self.assertEqual(lay.parse(body(1, 5, 6, 7)).problem, 'Каналов в кадре: 3')
        self.assertEqual(lay.parse(body(1, 5, 6, count=False)).problem, 'Длина 6 не подходит под эти настройки')
        self.assertEqual(lay.parse(b'\x09\x01').problem, 'Не раскодируется COBS')
        self.assertEqual(layout('com_ascii').parse(b'00300.0 012').problem, 'Длина 11 не делится на 8')
        self.assertEqual(layout('com_ascii').parse(b'00x00.0 ').problem, 'Не число')

    def test_hint(self):
        """Подсказка появляется, только если снятый флажок противоречит всем кадрам."""
        both = [body(i, i * 7 % 900, 41) for i in range(20)]
        self.assertEqual(layout(has_count=False, use_crc=False).hint(both), 'В кадрах есть COUNT + CRC-16: включите')
        self.assertEqual(layout(has_count=True, use_crc=False).hint(both), 'В кадрах есть CRC-16: включите')
        self.assertEqual(layout(has_count=True, use_crc=True).hint(both), '')
        # Канал, растущий на единицу, на счётчик не похож: длина кадра без него сходится.
        ramp = [body(0, i, 5, count=False, crc=False) for i in range(20)]
        self.assertEqual(layout(has_count=False, use_crc=False).hint(ramp), '')


class PictureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        set_lang('ru')

    def test_few(self):
        self.assertEqual(few(4, 4), [0, 1, 2, 3])
        self.assertEqual(few(4, 3), [0, SKIP, 3])
        self.assertEqual(few(10, 4), [0, 1, 2, SKIP, 9])

    def test_everything_fits(self):
        """Кадр любого размера помещается в ширину окна, первый канал и концевые поля на месте."""
        picture = FramePicture()
        for kind, batches in (('com_ascii', [1]), ('com_cobs', [1]), ('com_mcobs', [1, 2, 4, 8, 64])):
            for batch in batches:
                for n in (0, 1, 2, 3, 5, 8, 16, 64):
                    for fmt in ('int16', 'float32'):
                        extra = {} if kind == 'com_ascii' else dict(has_count=True, use_crc=True, data_format=fmt)
                        if kind == 'com_mcobs':
                            extra['batch_size'] = batch
                        picture.show_layout(layout(kind, **extra), n, 460800)
                        blocks = picture._blocks(640)
                        with self.subTest(kind=kind, batch=batch, n=n, fmt=fmt):
                            self.assertLessEqual(sum(w + 3 for _, w in blocks) - 3, 640)
                            fields = [f for f, _ in blocks if f]
                            self.assertEqual(fields[-1].kind, 'end')
                            values = [f for f in fields if f.kind == 'value']
                            self.assertEqual((values[0].channel, values[0].sample), (0, 0))
                            if n == 0:
                                self.assertEqual(values[-1].channel, LAST)
        picture.resize(640, 120)
        self.assertFalse(picture.grab().isNull())


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        for module in (com_ascii_source, com_cobs_source, com_mcobs_source):
            self.addCleanup(setattr, module.serial, 'Serial', module.serial.Serial)
            module.serial.Serial = FakePort
        FakePort.began, FakePort.prefix, FakePort.rate = None, b'', 1000.0
        FakePort.silent = FakePort.gone = (0.0, 0.0)

    def run_test(self, kind, frame, seconds=1.2, **cfg):
        FakePort.frame = staticmethod(frame)
        dialog = source_dialog.SourceDialog(kind, KINDS[kind].config.from_dict(dict(port='COM9', **cfg)))
        self.addCleanup(dialog._leave)
        dialog.show()
        dialog._check.click()
        self.wait(seconds)
        return dialog, dialog._pages.currentWidget()

    def wait(self, seconds):
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()
            time.sleep(0.005)

    def test_frames_are_shown_and_stay(self):
        dialog, page = self.run_test('com_cobs', lambda i: body(i, i % 900, -7, 3) + b'\0', has_count=True, use_crc=True)
        self.assertIn('Данные идут: 3 канала', dialog._answer.text())
        self.assertIn('ошибок 0, потеряно 0', dialog._answer.text())
        self.assertEqual(page._picture._channels, 3)
        shown = page._tape.bodies
        self.assertEqual([page._tape._rows[-1].cells[i].text for i in (2, 3, 4)], ['−7', '3', '✓'])
        self.assertFalse(page._tape.grab().isNull())
        dialog._check.click()                    # проверка окончена, кадры остались
        self.wait(0.4)
        self.assertIsNone(dialog._test)
        self.assertEqual(page._tape.bodies, shown)
        # Другие настройки сразу раскладывают те же кадры по-новому.
        page._crc.setChecked(False)
        self.assertEqual(page._picture._channels, 4)
        page._has_count.setChecked(False)
        self.assertIn('не подходит', page._tape._rows[-1].problem)
        page._speed.setCurrentText('9600')
        self.assertEqual(page._tape.bodies, [])

    def test_hint_and_unreadable(self):
        dialog, _ = self.run_test('com_cobs', lambda i: body(i, i % 900, -7) + b'\0', has_count=False, use_crc=False)
        self.assertEqual(dialog._answer.text(), 'В кадрах есть COUNT + CRC-16: включите')
        dialog._leave()
        FakePort.began = None
        with mock.patch.object(acquisition, 'SILENCE', 0.6):
            dialog, page = self.run_test('com_ascii', lambda i: b'\x81\x42\x99')
        self.assertEqual(dialog._answer.text(), 'COM9: данные не разобрать, проверьте скорость и протокол')
        self.assertEqual(page._tape._rows[0].problem, 'Нет конца кадра 0x0D')

    def test_recording_is_not_tapped(self):
        """Перехват кадров есть только у проверки: на запись он не тратит ничего."""
        from core.recorder import RecordOptions
        from ui.acquisition import Acquisition
        cfg = KINDS['com_cobs'].config()
        self.assertIsNone(Acquisition('com_cobs', cfg, RecordOptions('.')).tap)
        self.assertIsNotNone(Acquisition('com_cobs', cfg).tap)


if __name__ == '__main__':
    unittest.main()
