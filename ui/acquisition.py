"""Приём данных: источник в своём потоке, запись сразу в файл, восстановление связи.

Плагины источников остаются как есть. Пачки забираются прямо из их очереди в потоке чтения,
поэтому занятое или свёрнутое окно на запись не влияет.
"""

import collections
import copy
import logging
import queue
import re
import socket
import threading
import time
import types
from dataclasses import dataclass

import numpy as np
import serial
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal, Slot

from core.config import config
from core.fgdfile import Channel, FgdError, reason
from core.i18n import tr
from core.recorder import Recorder
from core.system import Clock, full_speed, keep_awake
from core.timeline import Timeline
from plugins import com_ascii_source, com_cobs_source, com_mcobs_source, fg_net_source
from plugins.virtual_generator import GeneratorConfig, VirtualGenerator

log = logging.getLogger(__name__)

TICK = 100                             # мс, присмотр за связью
SILENCE = 3.0                          # столько тишины считается обрывом, с
RESTART = 5.0                          # столько ждать перед новым подключением по сети, с
SHOWN = 8                              # сколько каналов видно сразу, если их много
MANY = 16


@dataclass(frozen=True)
class Kind:
    title: str
    store: str                         # ключ в настройках
    icon: str
    source: type
    config: type


KINDS = {
    'fg_net': Kind('FG-NET', 'source_fgnet', 'net', fg_net_source.FgNetSource, fg_net_source.FgNetConfig),
    'com_ascii': Kind('ASCII', 'source_ascii', 'port', com_ascii_source.ComAsciiSource, com_ascii_source.ComAsciiConfig),
    'com_cobs': Kind('COBS', 'source_cobs', 'port', com_cobs_source.ComCobsSource, com_cobs_source.ComCobsConfig),
    'com_mcobs': Kind('mCOBS', 'source_mcobs', 'port', com_mcobs_source.ComMCobsSource, com_mcobs_source.ComMCobsConfig),
    'generator': Kind('Генератор', 'source_generator', 'wave', VirtualGenerator, GeneratorConfig),
}


# ---------------------------------------------------------------------------
# Запас в буферах системы
# ---------------------------------------------------------------------------

class _Port(serial.Serial):
    """Буфер порта на несколько секунд вместо долей секунды: короткая задержка программы не теряет байты."""

    def open(self):
        super().open()
        try:
            self.set_buffer_size(rx_size=1 << 18)
        except (AttributeError, OSError, serial.SerialException):
            pass


class _Socket(socket.socket):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.type == socket.SOCK_DGRAM:
            try:
                self.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
            except OSError:
                pass


def _patched(module, **changes):
    """Копия модуля с подменёнными именами: действует только там, куда её подставили."""
    out = types.ModuleType(module.__name__)
    out.__dict__.update(vars(module))
    out.__dict__.update(changes)
    return out


for _m in (com_ascii_source, com_cobs_source, com_mcobs_source):
    _m.serial = _patched(serial, Serial=_Port)
fg_net_source.socket = _patched(socket, socket=_Socket)


class _Outlet:
    """Стоит на месте очереди плагина: пачка уходит дальше в момент прихода."""

    def __init__(self, sink):
        self._sink = sink

    def put_nowait(self, item):
        try:
            self._sink(*item)
        except Exception:                # сбой на одной пачке не должен остановить чтение порта
            log.exception('пачка не принята')

    def get_nowait(self):
        raise queue.Empty

    def empty(self):
        return True

    def qsize(self):
        return 0


class Tap:
    """Кадры COM-порта такими, какими пришли, ещё до разбора: их показывает проверка источника."""

    def __init__(self):
        self.bodies = collections.deque(maxlen=32)
        self.tail = b''                          # последние байты, в которых нет конца кадра

    def attach(self, source):
        name = '_parse_line' if hasattr(source, '_parse_line') else '_parse_packet'
        parse, feed = getattr(source, name), source._process_buf

        def take(body):
            self.bodies.append(body)
            parse(body)

        def look(buf):
            feed(buf)
            self.tail = bytes(buf[-32:]) or self.tail

        setattr(source, name, take)
        source._process_buf = look


def free_port(port: int) -> int:
    """Порт UDP для приёма. Занятый другой программой делить нельзя: данные придут только одной."""
    for p in (port, *range(port + 10, port + 30)):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            if hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(('', p))
            return p
        except OSError:
            continue
        finally:
            s.close()
    return port


# ---------------------------------------------------------------------------
# Каналы
# ---------------------------------------------------------------------------

def stored(kind: str):
    """Настройки источника, сохранённые в прошлый раз."""
    k = KINDS[kind]
    saved = config.get(k.store)
    try:
        return k.config.from_dict(copy.deepcopy(saved)) if saved else k.config()
    except (TypeError, ValueError, AttributeError):
        return k.config()


def describe(kind: str, cfg) -> str:
    """Короткое имя источника."""
    if kind == 'generator':
        return tr('Генератор')
    if kind == 'fg_net':
        return cfg.device_ip or 'FG-NET'
    return f'{cfg.port} · {KINDS[kind].title}'


def profile(kind: str, cfg, width: int) -> str:
    """Под этим именем помнятся названия и калибровка каналов источника."""
    if kind == 'fg_net':
        return f'fg_net:{(cfg.schema or {}).get("profile", "")}'
    return 'generator' if kind == 'generator' else f'{kind}:{cfg.port}:{width}'


def _unit(schema, key: str) -> str:
    head, _, name = key.partition('.')
    if head == 'sys':
        return schema._sys_unit.get(name, '')
    if head == 'scope':
        i = int(name) - 1
        return schema._sc_unit[i] if i < len(schema._sc_unit) else ''
    return schema._dev_unit.get(name, '')


def _scaled(unit: str) -> tuple[float, str]:
    """Единица с множителем: «×0,1 В» — это 0,1 и «В»."""
    m = re.fullmatch(r'[×xх*]\s*(\d+(?:[.,]\d+)?)\s*(.*)', unit.strip())
    if not m or not float(m[1].replace(',', '.')):
        return 1.0, unit
    return float(m[1].replace(',', '.')), m[2]


def make_channels(kind: str, source, width: int, saved) -> list[Channel]:
    """saved(имя профиля) — сохранённые свойства каналов."""
    names = source.get_channel_names()
    if kind == 'fg_net':
        keys = list(source._sel)
        units = [_unit(source._schema, k) for k in keys]
    else:
        keys = [f'ch{i + 1}' for i in range(width)]
        units = [''] * width
    prefs = saved(profile(kind, source._config, width)) or {}
    out = []
    for i in range(width):
        a, unit = _scaled(units[i])
        ch = Channel(keys[i], names[i] if i < len(names) else keys[i], unit, a, visible=width <= MANY or i < SHOWN)
        for name, value in prefs.get(ch.key, {}).items():
            if hasattr(ch, name) and isinstance(value, (int, float, str)):
                setattr(ch, name, type(getattr(ch, name))(value))
        out.append(ch)
    return out


# ---------------------------------------------------------------------------
# Приём
# ---------------------------------------------------------------------------

class _Worker(QObject):
    started = Signal(object)
    state = Signal(str, str)
    finished = Signal()

    def __init__(self, kind, cfg, options, saved, info):
        super().__init__()
        self.kind, self.cfg = kind, cfg
        self.options, self.saved, self.info = options, saved, info
        self.recorder: Recorder | None = None
        self.source = None
        self.channels: list[Channel] = []
        self.last: np.ndarray | None = None      # последняя строка, пока файла нет
        self.lost = self.errors = 0              # пакетов за всё время
        self._clock = Clock()
        self._lock = threading.Lock()
        self._early: list = []
        self._old: list = []
        self._width = 0
        self._line: Timeline | None = None
        self._count = None
        self._arrived = self._opened = 0.0
        self._retry, self._delay = 0.0, 1.0
        self._reason = ''
        self._now = ('', '')
        self._linked = False                     # устройство в сети приняло подключение
        self._answered = False                   # и ответило: оно не занято другим клиентом
        self._seen: dict = {}
        self._over = False
        self.tap = Tap() if options is None and kind.startswith('com') else None

    @property
    def rate(self) -> float:
        if self.kind == 'generator':
            return self.cfg.sample_rate
        return self._line.rate if self._line else 0.0

    # -- поток приёма ---------------------------------------------------------------

    @Slot()
    def run(self):
        keep_awake(True)
        full_speed(True)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(TICK)
        self._open()

    def _open(self):
        self._say('connect')
        kind = KINDS[self.kind]
        if self.kind == 'fg_net':
            self.cfg.data_port = free_port(self.cfg.data_port)
        source = kind.source(self.cfg)
        source._queue = _Outlet(self._sink)
        source.set_error_callback(self._on_error)
        if self.tap is not None:
            self.tap.attach(source)
        self._reason = ''
        self._seen = {}
        self._count = self._counter(source)
        self.source = source                     # данные могут прийти ещё до возврата из start()
        self._opened = self._clock()
        schema = getattr(self.cfg, 'schema', None)
        try:
            ok = source.start()
        except Exception as e:
            log.exception('источник не запущен')
            ok, self._reason = False, str(e)
        self._opened = self._clock()
        self._linked = ok
        self._answered = getattr(self.cfg, 'schema', None) is not schema
        if ok:
            self._say('run' if self._arrived >= self._opened - 1 and self._arrived else 'wait')
            return
        self.source = None
        self._later()

    def _later(self):
        self._say('lost', self._explain())
        self._retry = self._clock() + self._delay
        self._delay = min(self._delay * 2, 15.0)

    def _counter(self, source):
        """Сколько отсчётов насчитал источник вместе с потерянными."""
        if self.kind == 'generator':
            return None
        if self.kind == 'fg_net':
            return lambda n: source._samp_count + source._pkt_lost * n
        return lambda n: source._sample_count

    @Slot()
    def halt(self):
        if self._over:
            return
        self._over = True
        self._timer.stop()
        self._say('stop')
        if self.source is not None:
            self.source.stop()
            self._tally()
        if self._line is not None:
            self._line.finish(self._clock())
        self._close_old()
        if self.recorder is None and self._early and self.options:
            self._create()
        if self.recorder is not None:
            self.recorder.stop()
        full_speed(False)
        keep_awake(False)
        self.finished.emit()

    def _tick(self):
        now = self._clock()
        if self._line is not None:
            self._line.poll(now)
        self._close_old()
        if self.options and self.recorder is None and self._early and not self._create():
            self.halt()
            return
        if self.recorder is not None and self.recorder.done.is_set():
            self.halt()                          # кончилось место на диске или запись не смогла продолжаться
            return
        self._watch(now)

    # -- поток чтения порта -------------------------------------------------------------

    def _sink(self, t, v):
        if v.shape[1] != self._width:
            self._resize(v.shape[1])
        self._arrived = now = self._clock()
        if self._count is None:
            self._deliver(t, v)
        else:
            self._line.add(v, self._count(len(v)), now)

    def _resize(self, width: int):
        """Каналов стало другое число: прежняя запись закрывается, начинается новая."""
        with self._lock:
            self._width = width
            if self.recorder is not None:
                self._old.append(self.recorder)
                self.recorder = None
            self._early = []
        self._line = Timeline(self._deliver, self._break)

    def _deliver(self, t, v):
        with self._lock:
            if self.recorder is not None:
                self.recorder.feed(t, v)
            elif self.options:
                self._early.append((t, v))
            self.last = v[-1]

    def _break(self, t0, t1):
        with self._lock:
            if self.recorder is not None:
                self.recorder.gap(t0, t1)
            elif self.options:
                self._early.append((t0, t1))

    # -- запись -----------------------------------------------------------------------------

    def _create(self) -> bool:
        width, source = self._width, self.source
        if source is None:
            return True
        self.channels = make_channels(self.kind, source, width, self.saved)
        line = self._line
        begin = time.time() - (self._clock() - line.zero) if line.zero is not None else time.time() - self._early[0][0][-1]
        info = {'source': {'name': describe(self.kind, self.cfg), 'kind': self.kind,
                           'profile': profile(self.kind, self.cfg, width)}, **self.info}
        recorder = None
        for folder in dict.fromkeys((self.options.folder, self.options.spare)):
            if folder is None:
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                self.options.folder = folder
                recorder = Recorder(self.channels, self.options, start=begin, info=info)
                break
            except (OSError, FgdError) as e:
                log.error('запись в %s не создана: %s', folder, e)
                self._reason = reason(e)
        if recorder is None:
            self._say('error', tr('В папку записей не удаётся писать') + f': {self._reason}')
            return False
        with self._lock:
            if self._width != width:
                self._old.append(recorder)
                return True
            for item in self._early:
                if isinstance(item[0], float):
                    recorder.gap(*item)
                else:
                    recorder.feed(*item)
            self._early = []
            self.recorder = recorder
        self.started.emit(recorder.recording)
        return True

    def _close_old(self):
        with self._lock:
            old, self._old = self._old, []
        for recorder in old:
            recorder.stop()

    # -- связь ----------------------------------------------------------------------------------

    def _watch(self, now):
        source = self.source
        if source is None:
            if now >= self._retry:
                self._open()
            return
        self._tally()
        got = self._arrived > self._opened
        control = getattr(source, '_control', None)
        if got or (control is not None and control.last_status):
            self._answered = True
        silent = now - max(self._arrived, self._opened)
        patience = max(SILENCE, 5 * self._line._usual if self._line else 0.0)
        if got and silent < patience:
            self._delay = 1.0
            self._reason = ''
            self._say('run')
            return
        thread = source._thread
        if thread is None or not thread.is_alive() or (self.kind == 'fg_net' and silent > max(RESTART, patience)):
            source.stop()
            self.source = None
            self._later()
            return
        if self.kind.startswith('com'):
            self._redetect(source)
        if silent >= patience or (self.kind.startswith('com') and source._port is None):
            self._say('lost', self._explain())
        elif not got:
            self._say('wait')

    def _redetect(self, source):
        """Число каналов определено по обрезанному кадру, и все следующие отброшены: определить заново."""
        if self.cfg.n_channels or not source._n_ch_detected:
            return
        ok, bad = source._pkt_ok, self._bad(source)
        if ok == self._seen.get('at', (0, 0))[0] and bad > self._seen.get('at', (0, 0))[1] + 5:
            if hasattr(source, '_batch_detected'):
                source._batch_detected = 0
            source._n_ch_detected = 0
        self._seen['at'] = (ok, bad)

    @staticmethod
    def _bad(source) -> int:
        return sum(getattr(source, name, 0) for name in ('_pkt_err', '_pkt_err_cobs', '_pkt_err_crc'))

    def _tally(self):
        """Потери и ошибки накапливаются через переподключения. Скачок счётчика — перезапуск платы, а не потеря."""
        for name, now in (('lost', getattr(self.source, '_pkt_lost', 0)), ('errors', self._bad(self.source))):
            step = now - self._seen.get(name, 0)
            if 0 < step < 1_000_000:
                setattr(self, name, getattr(self, name) + step)
            self._seen[name] = now

    def _on_error(self, text: str):
        if 'потеряно' not in text:
            self._reason = text
            log.warning(text)

    def _explain(self) -> str:
        """Почему нет данных."""
        why = self._reason
        if self.kind == 'fg_net':
            if not self.cfg.device_ip:
                return tr('Устройство не выбрано')
            if self._linked and not self._answered:
                return tr('{} не отвечает, возможно, занят другой программой').format(self.cfg.device_ip)
            if self._linked and not self._arrived:
                if self.errors:
                    return tr('{}: формат данных не распознан').format(self.cfg.device_ip)
                return (tr('{} на связи, но данные не приходят').format(self.cfg.device_ip) + '\n'
                        + tr('Проверьте, разрешён ли FlowerGraph в брандмауэре'))
            return tr('{} не отвечает').format(self.cfg.device_ip)
        port = getattr(self.cfg, 'port', '')
        if 'PermissionError' in why or 'Access is denied' in why:
            return tr('{} занят другой программой').format(port)
        if self.source is None or self.source._port is None:
            return tr('{} отключён').format(port)
        if self._bad(self.source) > 20 * (self.source._pkt_ok + 1):
            return tr('{}: данные не разобрать, проверьте скорость и протокол').format(port)
        return tr('{} молчит').format(port)

    def _say(self, state: str, text: str = ''):
        if self._now[0] == 'lost' and state in ('connect', 'wait'):
            return                               # новая попытка не стирает причину с экрана
        if (state, text) != self._now:
            self._now = (state, text)
            self.state.emit(state, text)


class Acquisition(QObject):
    """Один сеанс приёма. Без options данные только показываются, файл не пишется."""

    started = Signal(object)                     # Recording: файл создан, данные идут
    state = Signal(str, str)                     # connect, wait, run, lost, error, stop; пояснение
    finished = Signal()
    _halt = Signal()

    def __init__(self, kind: str, cfg, options=None, saved=lambda name: None, info=None, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.reason = ''
        self._thread = QThread()
        self._thread.setObjectName('acquisition')
        self._worker = _Worker(kind, cfg, options, saved, info or {})
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.started.connect(self.started)
        self._worker.state.connect(self.state)
        self._worker.finished.connect(self._thread.quit, Qt.ConnectionType.DirectConnection)
        self._thread.finished.connect(self.finished)
        self._halt.connect(self._worker.halt)

    def start(self):
        self._thread.start(QThread.Priority.HighPriority)

    def stop(self):
        self._halt.emit()

    def wait(self, ms: int = 30000) -> bool:
        return self._thread.wait(ms)

    @property
    def running(self) -> bool:
        return self._thread.isRunning()

    @property
    def cfg(self):
        return self._worker.cfg

    @property
    def recorder(self) -> Recorder | None:
        return self._worker.recorder

    @property
    def lost(self) -> int:
        return self._worker.lost

    @property
    def errors(self) -> int:
        return self._worker.errors

    @property
    def tap(self) -> Tap | None:
        return self._worker.tap

    @property
    def taken(self) -> int:
        """Кадров принято без ошибок с последнего подключения."""
        return getattr(self._worker.source, '_pkt_ok', 0)

    def peek(self):
        """Для проверки источника: каналы, последние значения, частота."""
        w = self._worker
        if w.last is None or w.source is None:
            return None
        return make_channels(w.kind, w.source, w._width, w.saved), w.last, w.rate
