"""Приём целиком: поддельный порт и поддельное сетевое устройство, обрывы связи, запись в файл."""

import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np
import serial

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    raise unittest.SkipTest('нужен PySide6')

from core.recorder import RecordOptions
from core.recording import open_recording
from plugins import com_ascii_source, com_cobs_source, com_mcobs_source, fg_net_source
from plugins.cobs_codec import crc16
from tests.test_fg_net import _MINI_SCHEMA
from ui import acquisition
from ui.acquisition import KINDS, Acquisition


def cobs(raw: bytes) -> bytes:
    out = bytearray()
    for block in raw.split(b'\0'):
        out += bytes([len(block) + 1]) + block
    return bytes(out) + b'\0'


class FakePort:
    """Порт, который выдаёт кадры с частотой rate. Умеет замолчать и пропасть из системы."""
    rate = 1000.0
    frame = None                       # номер → байты кадра
    prefix = b''                       # обрезанный кадр в начале
    silent = gone = (0.0, 0.0)         # от первого открытия, с
    began = None

    def __init__(self, **_):
        if FakePort.began is None:
            FakePort.began = time.perf_counter()
        if self.inside(self.gone):
            raise serial.SerialException("could not open port 'COM9': FileNotFoundError(2)")
        self.is_open = True
        self.buf = bytearray(self.prefix)
        FakePort.sent = int(self.now() * self.rate)      # пока порта не было, данные пропадали

    @staticmethod
    def now():
        return time.perf_counter() - FakePort.began

    def inside(self, span):
        return span[0] <= self.now() < span[1]

    @property
    def in_waiting(self):
        if self.inside(self.gone):
            raise serial.SerialException('ClearCommError failed')
        due = int(self.now() * self.rate)
        while FakePort.sent < due:
            if not self.inside(self.silent):
                self.buf += FakePort.frame(FakePort.sent)
            FakePort.sent += 1
        return len(self.buf)

    def read(self, n):
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out

    def close(self):
        self.is_open = False


class FakeDevice:
    """Устройство FG-NET на этом компьютере: схема и поток по команде START."""

    def __init__(self, rate=400.0):
        self.rate = rate
        self.schema = json.dumps(_MINI_SCHEMA).encode()
        self.server = socket.create_server(('127.0.0.1', 0))
        self.port = self.server.getsockname()[1]
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.dest = None
        self.alive = True
        self.dead = (0.0, 0.0)         # выключено, секунды от запуска
        self.drop = set()              # пакеты, потерянные в сети
        self.blocked = 0.0             # до этой секунды пакеты не пускает брандмауэр
        self.tail = b''                # лишнее в конце каждого пакета
        self.busy = False              # занято другим клиентом: соединение принимает, но молчит
        self.began = time.perf_counter()
        self.starts = 0
        self.clients = []
        threading.Thread(target=self.accept, daemon=True).start()
        threading.Thread(target=self.stream, daemon=True).start()

    def off(self):
        t = time.perf_counter() - self.began
        return self.dead[0] <= t < self.dead[1]

    def accept(self):
        while self.alive:
            try:
                s, _ = self.server.accept()
            except OSError:
                return
            if self.off():
                s.close()
                continue
            self.clients.append(s)
            if self.busy:
                continue
            threading.Thread(target=self.talk, args=(s,), daemon=True).start()

    def talk(self, s):
        try:
            while True:
                head = s.recv(3, socket.MSG_WAITALL)
                if len(head) < 3 or self.off():
                    break
                cmd, n = struct.unpack('<BH', head)
                body = s.recv(n, socket.MSG_WAITALL) if n else b''
                if cmd == 0x12:
                    s.sendall(struct.pack('<BH', 0x13, len(self.schema)) + self.schema)
                elif cmd == 0x20:
                    self.dest = ('127.0.0.1', struct.unpack_from('<IH', body)[1])
                    self.starts += 1
                elif cmd == 0x21:
                    self.dest = None
        except OSError:
            pass
        s.close()

    def stream(self):
        seq, t0 = 0, time.perf_counter()
        while self.alive:
            time.sleep(0.002)
            if self.off():
                for s in self.clients:
                    s.close()
                self.clients, self.dest = [], None
                seq, t0 = 0, time.perf_counter()
            while seq < (time.perf_counter() - t0) * self.rate:
                if self.dest and seq in self.drop:
                    self.drop.remove(seq)
                elif time.perf_counter() - self.began < self.blocked:
                    pass
                elif self.dest:
                    self.udp.sendto(self.packet(seq) + self.tail, self.dest)
                seq += 1

    @staticmethod
    def packet(seq):
        body = struct.pack('<fB', 12.5, 3) + struct.pack('<fB', 400.0, 1) + struct.pack('<fIB', float(seq), seq, 1) \
            + bytes(1) + struct.pack('<8h', *range(8))
        head = struct.pack(fg_net_source._HDR_FMT, fg_net_source._MAGIC, 1, fg_net_source.FGNET_TYPE_DATA, 0, 7, seq,
                           seq * 2500, 0, fg_net_source.FGNET_FMT_STRUCTURED_V1, 0, 0)
        raw = head + body
        return raw + struct.pack('<I', zlib.crc32(raw))

    def close(self):
        self.alive = False
        self.server.close()
        self.udp.close()


class AcquisitionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        for module in (com_ascii_source, com_cobs_source, com_mcobs_source):
            old = module.serial.Serial
            module.serial.Serial = FakePort
            self.addCleanup(setattr, module.serial, 'Serial', old)
        FakePort.began, FakePort.prefix, FakePort.rate = None, b'', 1000.0
        FakePort.silent = FakePort.gone = (0.0, 0.0)
        for name, value in (('SILENCE', 0.6), ('RESTART', 0.8)):
            self.addCleanup(setattr, acquisition, name, getattr(acquisition, name))
            setattr(acquisition, name, value)

    def record(self, kind, seconds, **cfg):
        """Записать seconds секунд; вернуть состояния и записи, открытые заново с диска."""
        config = KINDS[kind].config.from_dict(cfg)
        acq = Acquisition(kind, config, RecordOptions(Path(self.temp.name)))
        self.states, made = [], []
        acq.state.connect(lambda s, text: self.states.append((s, text)))
        acq.started.connect(made.append)
        acq.start()
        end = time.perf_counter() + seconds
        while time.perf_counter() < end:
            self.app.processEvents()
            time.sleep(0.01)
        acq.stop()
        self.assertTrue(acq.wait(8000), 'приём не остановился')
        self.app.processEvents()
        self.acq = acq
        out = []
        for rec in made:
            path = rec.path
            rec.close()
            if path.exists():
                out.append(open_recording(path))
                self.addCleanup(out[-1].close)
        return out

    def rows(self, rec):
        view = rec.views()[0]
        t, v = view.read_rows(0, view.rows, range(len(rec.channels)))
        return t, v[0]

    @staticmethod
    def ascii_frame(i):
        return b''.join(b'%07.1f ' % x for x in (i % 10000, 1, 2)) + b'\r'

    def test_ascii(self):
        """Первый кадр обрезан ровно на канал: раньше после этого не принималось ничего."""
        FakePort.frame = self.ascii_frame
        FakePort.prefix = self.ascii_frame(0)[8:]
        rec, = self.record('com_ascii', 3.5, port='COM9')
        t, v = self.rows(rec)
        self.assertEqual(len(rec.channels), 3)
        self.assertGreater(len(t), 1800)
        np.testing.assert_array_equal(np.diff(v[0]), 1)
        self.assertLess(np.abs(t - (v[0] - v[0][0]) / 1000).max(), 0.02)
        self.assertEqual(rec.gaps, [])
        self.assertEqual(self.acq.lost, 0)

    def test_port_lost_and_back(self):
        FakePort.frame = self.ascii_frame
        FakePort.gone = (1.5, 2.2)
        rec, = self.record('com_ascii', 5.0, port='COM9')
        t, v = self.rows(rec)
        self.assertLess(np.abs(t - (v[0] - v[0][0]) / 1000).max(), 0.03)
        self.assertEqual(len(rec.gaps), 1)
        self.assertIn('lost', [s for s, _ in self.states])
        self.assertEqual(self.states[-2][0], 'run')

    def test_reader_survives_failures(self):
        """Сбой на одной пачке не останавливает чтение, а умерший поток чтения запускается заново."""
        FakePort.frame = self.ascii_frame
        sink, parse = acquisition._Worker._sink, com_ascii_source.ComAsciiSource._process_buf
        began, done = time.perf_counter(), set()

        def once(name, after, real, error):
            def call(*args):
                if name not in done and time.perf_counter() - began > after:
                    done.add(name)
                    raise error
                return real(*args)
            return call
        hook = threading.excepthook
        self.addCleanup(setattr, threading, 'excepthook', hook)
        threading.excepthook = lambda e: None
        with mock.patch.object(acquisition._Worker, '_sink', once('sink', 1.5, sink, MemoryError())), \
                mock.patch.object(com_ascii_source.ComAsciiSource, '_process_buf', once('parse', 2.5, parse, TypeError())), \
                self.assertLogs('ui.acquisition', 'ERROR') as log:
            rec, = self.record('com_ascii', 6.0, port='COM9')
        t, v = self.rows(rec)
        self.assertEqual((done, len(log.records)), ({'sink', 'parse'}, 1))
        self.assertLess(np.abs(t - (v[0] - v[0][0]) / 1000).max(), 0.05)
        self.assertGreater(t[-1], 5.0)
        self.assertEqual(len(rec.gaps), 1)
        self.assertEqual(self.states[-2][0], 'run')

    def test_cobs_losses(self):
        """Потерянные пакеты посчитаны, остальные стоят на своих местах."""
        def frame(i):
            if i % 500 in (100, 101, 102):
                return b''
            raw = bytes([i & 255]) + struct.pack('<2h', i % 30000, -7)
            return cobs(raw + struct.pack('<H', crc16(raw)))
        FakePort.frame, FakePort.rate = frame, 2000.0
        rec, = self.record('com_cobs', 3.0, port='COM9')
        t, v = self.rows(rec)
        self.assertLess(np.abs(t - (v[0] - v[0][0]) / 2000).max(), 0.02)
        self.assertGreater(self.acq.lost, 20)
        self.assertEqual(self.acq.lost % 3, 0)

    def test_mcobs(self):
        def frame(i):
            raw = bytes([i & 255]) + struct.pack('<8h', *(x for k in range(4) for x in ((i * 4 + k) % 30000, 5)))
            return cobs(raw + struct.pack('<H', crc16(raw)))
        FakePort.frame = frame
        rec, = self.record('com_mcobs', 2.5, port='COM9', batch_size=4)
        t, v = self.rows(rec)
        np.testing.assert_array_equal(np.diff(v[0]), 1)
        self.assertLess(np.abs(t - (v[0] - v[0][0]) / 4000).max(), 0.02)

    def test_no_port(self):
        FakePort.frame = self.ascii_frame
        FakePort.gone = (0.0, 100.0)
        self.assertEqual(self.record('com_ascii', 1.0, port='COM9'), [])
        self.assertEqual(self.states[1], ('lost', 'COM9 отключён'))
        self.assertEqual(list(Path(self.temp.name).iterdir()), [])

    def test_network(self):
        """Устройство выключали: приём сам восстановился, запись одна, на месте обрыва разрыв."""
        dev = FakeDevice()
        self.addCleanup(dev.close)
        dev.drop = {500, 501}
        dev.dead = (2.0, 3.0)
        rec, = self.record('fg_net', 6.5, device_ip='127.0.0.1', control_port=dev.port, data_port=39551,
                           telemetry_decim=1, channels=['sys.U', 'dev2.V'])
        t, v = self.rows(rec)
        self.assertEqual([(c.name, c.unit) for c in rec.channels], [('U шины', 'В'), ('М2 Напряжение', 'В')])
        self.assertGreater(dev.starts, 1)
        self.assertEqual(len(rec.gaps), 1)
        self.assertGreater(rec.gaps[0].t1 - rec.gaps[0].t0, 0.9)
        self.assertEqual(self.acq.lost, 2)
        first = v[0][:600]
        self.assertLess(np.abs(t[:600] - (first - first[0]) / 400).max(), 0.1)
        self.assertEqual(self.states[-2][0], 'run')

    def test_device_absent(self):
        self.assertEqual(self.record('fg_net', 0.5, device_ip='127.0.0.1', control_port=1, data_port=39552), [])
        self.assertIn(('lost', '127.0.0.1 не отвечает'), self.states)

    def test_firewall(self):
        """Устройство соединилось, а пакеты не доходят: причина названа, не мигает, запись начинается сама."""
        dev = FakeDevice()
        self.addCleanup(dev.close)
        dev.blocked = 1.5
        rec, = self.record('fg_net', 3.5, device_ip='127.0.0.1', control_port=dev.port, data_port=39553,
                           telemetry_decim=1, channels=['sys.U'])
        self.assertGreater(dev.starts, 1)
        self.assertEqual([s for s, _ in self.states], ['connect', 'wait', 'lost', 'run', 'stop'])
        self.assertIn('на связи, но данные не приходят', self.states[2][1])
        self.assertGreater(rec.rows, 300)

    def test_busy(self):
        """Устройство обслуживает другого клиента: соединение есть, ответов нет."""
        dev = FakeDevice()
        self.addCleanup(dev.close)
        dev.busy = True
        self.assertEqual(self.record('fg_net', 4.0, device_ip='127.0.0.1', control_port=dev.port, data_port=39555), [])
        self.assertIn(('lost', '127.0.0.1 не отвечает, возможно, занят другой программой'), self.states)

    def test_unknown_format(self):
        """Пакеты доходят, но не той длины, что в схеме: брандмауэр ни при чём."""
        dev = FakeDevice()
        self.addCleanup(dev.close)
        dev.tail = bytes(2)
        self.assertEqual(self.record('fg_net', 1.5, device_ip='127.0.0.1', control_port=dev.port, data_port=39554), [])
        self.assertIn(('lost', '127.0.0.1: формат данных не распознан'), self.states)


if __name__ == '__main__':
    unittest.main()
