"""Непрерывная запись: данные принимаются из любого потока, файл пишется в своём.

Приём не ждёт ни экран, ни диск. Каждую секунду принятое фиксируется в файле,
каждая часть закрывается отдельно, ошибка диска не останавливает приём.
"""

import logging
import platform
import shutil
import sqlite3
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path

import numpy as np

from core.fgdfile import EXT, FgdError, Mark, Part, PartWriter, _put_channels, _put_meta, reason
from core.places import BusyMark
from core.recording import Recording

log = logging.getLogger(__name__)

TICK = 0.04                            # как часто забирать принятое, с
COMMIT = 1.0                           # как часто фиксировать в файле, с
CHECK = 5.0                            # как часто проверять свободное место, с
RETRY = 5.0                            # через сколько снова пробовать отказавший диск, с
MEMORY = 1 << 30                       # предел накопления в памяти, если диск не пишет
CRASHES = 5                            # столько сбоев за минуту останавливают запись


@dataclass
class RecordOptions:
    folder: Path
    split: float = 3600.0              # длина части, с; 0 — не делить
    average: float = 0.0               # усреднение при записи, с; 0 — все отсчёты
    keep: int = 0                      # сколько последних частей хранить; 0 — все
    reserve: int = 500 << 20           # оставлять на диске, байт
    spare: Path | None = None          # куда писать, если основная папка недоступна


@dataclass
class RecordStatus:
    seconds: float = 0.0               # от начала записи
    rows: int = 0
    rate: float = 0.0
    size: int = 0
    free: int = 0
    left: float = float('inf')         # на сколько секунд хватит места
    parts: int = 0
    queued: int = 0                    # байт ждут записи
    lost: int = 0                      # отсчётов не поместилось в память
    error: str = ''


class Averager:
    """Сводит отсчёты в интервалы: минимум, максимум, среднее и СКО каждого."""

    def __init__(self, width: float):
        self.width = width
        self._key = None
        self._acc = None

    def add(self, t: np.ndarray, v: np.ndarray):
        """v — (каналы, отсчёты). Возвращает завершённые интервалы: время и (4, каналы, интервалы)."""
        k = np.floor(t / self.width + 1e-9).astype(np.int64)
        starts = np.flatnonzero(np.concatenate(([True], k[1:] != k[:-1])))
        counts = np.diff(np.append(starts, k.size))
        ok = np.isfinite(v)
        x = np.where(ok, v, 0.0).astype(np.float64)
        n = np.add.reduceat(ok.astype(np.float64), starts, axis=1)
        mean = np.add.reduceat(x, starts, axis=1) / np.maximum(n, 1)
        d = np.where(ok, x - np.repeat(mean, counts, axis=1), 0.0)
        m2 = np.add.reduceat(d * d, starts, axis=1)
        with np.errstate(invalid='ignore'):
            mn = np.fmin.reduceat(v, starts, axis=1).astype(np.float64)
            mx = np.fmax.reduceat(v, starts, axis=1).astype(np.float64)
        keys = k[starts]
        acc = [n, mean, m2, mn, mx]
        if self._key is not None:
            if self._key == keys[0]:
                first = self._merge(self._acc, [a[:, :1] for a in acc])
                for a, f in zip(acc, first):
                    a[:, :1] = f
            else:
                keys = np.concatenate(([self._key], keys))
                acc = [np.concatenate((o, a), axis=1) for o, a in zip(self._acc, acc)]
        self._key = keys[-1]
        self._acc = [a[:, -1:].copy() for a in acc]
        return self._out(keys[:-1], [a[:, :-1] for a in acc])

    def flush(self):
        """Последний, неполный интервал."""
        if self._key is None:
            return np.empty(0), None
        out = self._out(np.array([self._key]), self._acc)
        self._key = None
        return out

    @staticmethod
    def _merge(p, q):
        n = p[0] + q[0]
        share = q[0] / np.maximum(n, 1)
        d = q[1] - p[1]
        return [n, p[1] + d * share, p[2] + q[2] + d * d * p[0] * share, np.fmin(p[3], q[3]), np.fmax(p[4], q[4])]

    def _out(self, keys, acc):
        n, mean, m2, mn, mx = acc
        with np.errstate(invalid='ignore', divide='ignore'):
            std = np.sqrt(m2 / n)
        mean = np.where(n > 0, mean, np.nan)
        return (keys + 0.5) * self.width, np.stack((mn, mx, mean, std)).astype(np.float32)


class Recorder:
    """Одна запись. feed() вызывается источником, остальное происходит в своём потоке."""

    def __init__(self, channels, options: RecordOptions, *, start: float | None = None, info: dict | None = None):
        self.options = options
        self.channels = channels
        self.start = time.time() if start is None else start
        self.id = uuid.uuid4().hex
        self.meta = {'recording_id': self.id, 'start': self.start, 'average': options.average,
                     'host': platform.node(), **(info or {})}
        self.last = np.full(len(channels), np.nan, np.float32)      # последние принятые значения
        self.reason = ''               # почему запись закончилась сама
        self.done = threading.Event()
        self._averager = Averager(options.average) if options.average > 0 else None
        self._planes = 4 if self._averager else 1
        self._inbox: deque = deque()
        self._queued = 0
        self._lost = 0
        self._error = ''
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = False
        self._last_t = -np.inf
        self._written = 0              # отсчётов с начала записи, вместе с уже удалёнными
        self._free = 0
        self._speed = deque(maxlen=120)               # (время, байт в файлах) для прогноза
        self._ticks = deque(maxlen=60)                # (время, отсчётов) для частоты
        self._backlog = []             # пока писать некуда: отсчёты и правки по порядку
        self._held = 0                 # байт в нём
        self._left: list[Part] = []    # части, брошенные при отказе диска
        self._crashes = deque(maxlen=CRASHES)
        self._retry = 0.0
        self._base = self._free_name(options.folder)
        self._number = 0
        self._writer = self._new_part(options.folder)
        self.recording = Recording([self._writer.part], self._base)
        self.recording.channels = channels
        self.recording.writer = self
        self.recording.live = True
        self._busy = BusyMark(self.id)
        self._busy.take()
        self._check_disk()
        self._thread = threading.Thread(target=self._run, name='fgd-writer', daemon=True)
        self._thread.start()

    # -- снаружи, из любого потока --------------------------------------------

    def feed(self, t: np.ndarray, v: np.ndarray):
        """Отсчёты: время (n,) и значения (n, каналы)."""
        size = t.nbytes + v.nbytes
        with self._lock:
            if self._stopping:
                return
            if self._queued + size > MEMORY:
                self._lost += t.size
                return
            self._inbox.append((t, v))
            self._queued += size
        self.last = v[-1]

    def gap(self, t0: float, t1: float):
        """Отметить разрыв связи."""
        self.call(lambda: self._writer.add_gap(t0, t1))
        self.call(self._ticks.clear)             # частота — без простоя

    def call(self, action):
        """Выполнить в потоке записи, по порядку с данными."""
        with self._lock:
            self._inbox.append(action)

    def add_mark(self, mark: Mark):
        self.call(lambda: self._writer.add_mark(mark))

    def edit(self, part: Part, change):
        """Правка части. Пока очередь дойдёт до неё, часть уже может быть закрыта."""
        def run():
            if self._writer.part is part:
                self._writer.post(change)
            else:
                part.edit(change)
        self.call(run)

    def save_channels(self):
        def save():
            self._writer.post(lambda con: _put_channels(con, self.channels))
            for part in self.recording.parts:
                part.channels = self.channels
                if not part.live:
                    self._do(part.save_channels)
        self.call(save)

    def set_meta(self, **values):
        self.meta.update(values)
        self.call(lambda: self._writer.post(lambda con: _put_meta(con, values)))

    def status(self) -> RecordStatus:
        speed, ticks = list(self._speed), list(self._ticks)
        rate = left = 0.0
        if len(ticks) > 1 and ticks[-1][0] > ticks[0][0]:
            rate = (ticks[-1][1] - ticks[0][1]) / (ticks[-1][0] - ticks[0][0])
        if len(speed) > 1 and speed[-1][0] > speed[0][0]:
            left = (speed[-1][1] - speed[0][1]) / (speed[-1][0] - speed[0][0])
        room = max(0, self._free - self.options.reserve)
        return RecordStatus(self.recording.span()[1], self.recording.rows, rate, speed[-1][1] if speed else 0, self._free,
                            room / left if left > 0 else float('inf'), len(self.recording.parts),
                            self._queued, self._lost, self._error)

    def stop(self, wait: bool = True):
        with self._lock:
            self._stopping = True
        self._wake.set()
        if wait:
            self.done.wait()

    # -- поток записи -----------------------------------------------------------

    def _run(self):
        next_commit = next_check = time.monotonic()
        try:
            while True:
                self._wake.wait(TICK)
                stopping = self._stopping
                try:
                    self._drain()
                    now = time.monotonic()
                    if now >= next_commit or stopping:
                        self._commit()
                        next_commit = now + COMMIT
                    if now >= next_check:
                        self._check_disk()
                        next_check = now + CHECK
                except Exception as e:
                    self._crash(e)
                if stopping:
                    break
        except Exception as e:
            log.exception('поток записи остановлен')
            self.reason, self._error = 'error', reason(e)
        finally:
            self._finish()

    def _crash(self, error):
        """Неожиданный сбой, например не хватило памяти: запись продолжается в новой части."""
        now = time.monotonic()
        if len(self._crashes) == CRASHES and now - self._crashes[0] < 60:
            raise error
        log.error('сбой в потоке записи', exc_info=error)
        self._crashes.append(now)
        self._fail(error)

    def _drain(self):
        with self._lock:
            items, self._inbox = self._inbox, deque()
            self._queued = 0
        batch = []
        for item in items:
            if isinstance(item, tuple):
                batch.append(item)
                continue
            self._accept(batch)
            batch = []
            if self._writer is None:
                self._backlog.append(item)
            else:
                self._do(item)
        self._accept(batch)

    @staticmethod
    def _do(action):
        try:
            action()
        except (sqlite3.Error, OSError, FgdError) as e:
            log.warning('правка записи не выполнена: %s', e)

    def _accept(self, batch):
        if not batch:
            return
        try:
            self._take(batch)
        except Exception as e:
            self._lost += sum(t.size for t, _ in batch)
            self._crash(e)

    def _take(self, batch):
        t = batch[0][0] if len(batch) == 1 else np.concatenate([b[0] for b in batch])
        v = batch[0][1] if len(batch) == 1 else np.concatenate([b[1] for b in batch])
        # Шкала только растёт, даже если источник перезапустился или часы дрогнули.
        if t[0] <= self._last_t or (t.size > 1 and (np.diff(t) <= 0).any()):
            t = t + max(0.0, self._last_t - t[0] + 1e-6)
            t = np.maximum.accumulate(t) + np.arange(t.size) * 1e-9
        self._last_t = float(t[-1])
        v = v.T
        if self._averager:
            t, v = self._averager.add(t, v)
            if not t.size:
                return
        else:
            v = v[None]
        self._write(t, v)

    def _write(self, t, v):
        self._written += t.size
        if self._writer is None:
            self._hold(t, v)
            return
        end = self._part_start(t[0]) + self.options.split if self.options.split else np.inf
        while t.size and t[-1] >= end:
            i = int(np.searchsorted(t, end))
            if i:
                self._writer.append(t[:i], v[:, :, :i])
            t, v = t[i:], v[:, :, i:]
            self._roll()
            if self._writer is None:
                if t.size:
                    self._hold(t, v)
                return
            end += self.options.split
        if t.size:
            self._writer.append(t, v)

    def _hold(self, t, v):
        size = t.nbytes + v.nbytes
        if self._held + size > MEMORY:
            self._lost += t.size
            return
        self._backlog.append((t, v))
        self._held += size

    def _part_start(self, t: float) -> float:
        part = self._writer.part
        return part.view().t0 if part.state.rows else t

    def _commit(self):
        if self._writer is None:
            if time.monotonic() >= self._retry:
                self._reopen()
            return
        now = time.monotonic()
        self._ticks.append((now, self._written))
        try:
            if self._writer.dirty:
                self._writer.commit()
            self._error = ''
        except (sqlite3.Error, OSError, FgdError) as e:
            self._fail(e)

    def _new_part(self, folder: Path) -> PartWriter:
        number = self._number + 1
        while (path := Path(folder) / self._part_name(number)).exists():       # остался от неудачной попытки
            number += 1
        writer = PartWriter(path, self.channels, {**self.meta, 'part': number, 'created': time.time()}, planes=self._planes)
        self._number = number            # неудачная попытка номер не занимает, в именах файлов нет дыр
        return writer

    def _part_name(self, number: int) -> str:
        return (self._base if number == 1 else f'{self._base}_{number:02d}') + EXT

    def _roll(self):
        """Закрыть часть и начать следующую."""
        old = self._writer
        try:
            old.finish()
            self._writer = self._new_part(self.options.folder)
        except (sqlite3.Error, OSError, FgdError) as e:
            self._fail(e)
            return
        self.recording.parts = (*self.recording.parts, self._writer.part)
        while self.options.keep and len(self.recording.parts) > self.options.keep:
            first, *rest = self.recording.parts
            self.recording.parts = tuple(rest)
            first.drop()

    def _fail(self, error):
        """Диск не принял данные: переложить их в новую часть, при неудаче держать в памяти."""
        log.error('ошибка записи: %s', error)
        self._error = reason(error)
        writer, self._writer = self._writer, None
        if writer is not None and writer.part.live:
            rows, events = writer.unsaved(), writer.fresh
            saved = writer.abandon()
            self._backlog = [*rows, *(partial(self._repeat, e, saved) for e in events), *self._backlog]
            if saved:
                self._left.append(writer.part)
            else:
                writer.discard()
                self._number -= 1
        self._reopen()

    def _repeat(self, event, saved: int):
        """Метка или разрыв, не попавшие в брошенный файл."""
        if isinstance(event, Mark):
            self._writer.add_mark(event)
        else:
            self._writer.add_gap(event.t0, event.t1, event.row - saved)

    def _set_parts(self, parts):
        if parts:
            self.recording.parts = tuple(parts)

    def _reopen(self):
        for folder in (self.options.folder, self.options.spare):
            if folder is None:
                continue
            try:
                self._writer = self._new_part(folder)
                for item in self._backlog:
                    if callable(item):
                        self._do(item)
                    else:
                        self._writer.append(*item)
                self._writer.commit()
            except (sqlite3.Error, OSError, FgdError) as e:
                log.error('папка %s недоступна: %s', folder, e)
                self._error = reason(e)
                if self._writer is not None:         # данные ещё в памяти, файл с их куском не нужен
                    self._writer.discard()
                    self._writer = None
                    self._number -= 1
                continue
            self._backlog, self._held, self._error = [], 0, ''
            self._set_parts([p for p in self.recording.parts if p.state.rows] + [self._writer.part])
            return
        self._retry = time.monotonic() + RETRY

    def _check_disk(self):
        folder = self._writer.part.path.parent if self._writer else self.options.folder
        try:
            self._free = shutil.disk_usage(folder).free
        except OSError:
            return
        self._speed.append((time.monotonic(), self.recording.size if self._number else 0))
        if self._writer is not None:
            now = time.time()
            self._writer.post(lambda con: _put_meta(con, {'heartbeat': now}))
        if self._free < self.options.reserve and not self._stopping:
            self.reason = 'disk'
            with self._lock:
                self._stopping = True

    def _finish(self):
        try:
            if self._averager:
                t, v = self._averager.flush()
                if t.size:
                    self._write(t, v)
            if self._writer is None and self._backlog:
                self._reopen()
            if self._writer is not None:
                writer = self._writer
                try:
                    writer.finish({'reason': self.reason} if self.reason else None)
                except (sqlite3.Error, OSError, FgdError) as e:
                    self._fail(e)
                    if self._writer is not None:
                        self._writer.finish()
                self._set_parts([p for p in self.recording.parts if p.state.rows])
            for part in self._left:
                try:
                    if not part.gone:
                        part.mend()
                except (sqlite3.Error, OSError, FgdError) as e:
                    log.warning('%s не закрыт, восстановится при следующем запуске: %s', part.path, e)
        except Exception as e:
            log.exception('запись закрыта с ошибкой')
            self._error = reason(e)
        finally:
            self.recording.live = False
            self.recording.writer = None
            self._busy.free()
            self.done.set()

    def _free_name(self, folder: Path) -> str:
        """Имя по дате и времени начала, без совпадений с уже лежащими файлами."""
        base = datetime.fromtimestamp(self.start).strftime('%Y-%m-%d_%H-%M-%S')
        name, i = base, 1
        while (Path(folder) / f'{name}{EXT}').exists():
            i += 1
            name = f'{base}({i})'
        return name
