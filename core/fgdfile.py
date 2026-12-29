"""Файл записи .fgd: SQLite с кусками по 8192 отсчёта, пирамидой для показа и метками.

Запись идёт короткими транзакциями: при сбое питания или падении программы
теряется не больше последней секунды. Один файл — одна часть записи.
"""

import errno
import itertools
import json
import logging
import os
import sqlite3
import struct
import sys
import threading
import time
import zlib
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import quote

import numpy as np

from core import columns, pyramid
from core.i18n import tr
from core.pyramid import BIN, BLOCK, STEP, bin_rows

log = logging.getLogger(__name__)

EXT = '.fgd'
APP_ID = 0x46474432                    # «FGD2» в заголовке SQLite
VERSION = 2
CHUNK = 8192
RETRY = 5.0                            # через сколько секунд снова пробовать пропавший файл
OPEN_FILES = 32                        # столько файлов открыто сразу: частей у долгой записи бывают сотни

_SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE channel(idx INTEGER PRIMARY KEY, key TEXT NOT NULL, name TEXT NOT NULL, unit TEXT NOT NULL,
                     a REAL NOT NULL, b REAL NOT NULL, color TEXT NOT NULL, visible INTEGER NOT NULL);
CREATE TABLE chunk(id INTEGER PRIMARY KEY, rows INTEGER NOT NULL, t0 REAL NOT NULL, t1 REAL NOT NULL, data BLOB NOT NULL);
CREATE TABLE tail(id INTEGER PRIMARY KEY, rows INTEGER NOT NULL, data BLOB NOT NULL);
CREATE TABLE lod(id INTEGER PRIMARY KEY, bins INTEGER NOT NULL, data BLOB NOT NULL);
CREATE TABLE gap(row INTEGER PRIMARY KEY, t0 REAL NOT NULL, t1 REAL NOT NULL);
CREATE TABLE mark(id INTEGER PRIMARY KEY, t REAL NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL);
"""


class FgdError(Exception):
    """Файл не удалось прочитать или записать."""


class Damaged(FgdError):
    """Файл наш, но повреждён. Уцелевшее достаёт core.salvage."""


BAD_DATA = (zlib.error, struct.error, ValueError, IndexError, TypeError)


def is_damage(e: BaseException) -> bool:
    """Повреждено само содержимое, а не доступ к файлу."""
    return isinstance(e, (Damaged, *BAD_DATA)) or getattr(e, 'sqlite_errorcode', 0) & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def reason(e: BaseException) -> str:
    """Причина ошибки простыми словами. Подробности — в журнале."""
    code = getattr(e, 'sqlite_errorcode', 0) & 0xFF
    if isinstance(e, FileNotFoundError):
        return tr('файл не найден')
    if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or getattr(e, 'winerror', 0) in (32, 33):
        return tr('файл занят другой программой')
    if code in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN) or isinstance(e, PermissionError):
        return tr('нет доступа')
    if code == sqlite3.SQLITE_FULL or getattr(e, 'errno', 0) == errno.ENOSPC:
        return tr('на диске нет места')
    if code == sqlite3.SQLITE_IOERR:
        return tr('диск не отвечает')
    if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
        return tr('файл повреждён')
    return str(e) or type(e).__name__


@dataclass
class Channel:
    key: str = ''
    name: str = ''
    unit: str = ''
    a: float = 1.0                     # физическая величина = a · принятое + b
    b: float = 0.0
    color: str = ''
    visible: bool = True

    def copy(self) -> 'Channel':
        return replace(self)


@dataclass
class Mark:
    t: float
    text: str = ''
    kind: str = 'mark'
    id: int = 0


@dataclass
class Gap:
    row: int
    t0: float
    t1: float


# ---------------------------------------------------------------------------
# Блоки столбцов и общий запас распакованных
# ---------------------------------------------------------------------------

class Block:
    """Столбцы одной длины. Прочитанные из файла распаковываются по мере обращения."""

    __slots__ = ('n', 'bad', 'absent', '_times', '_arr', '_packed', '_channels', '_done')

    def __init__(self, n, times=None, arr=None, packed=None, n_times=1, channels=0):
        self.n = n
        self.bad = False               # не все столбцы читаются; на месте пропавших NaN
        self.absent = False            # файл сейчас недоступен, это пустое место вместо него
        self._times = times if times is not None else [None] * n_times
        self._arr = arr
        self._packed = packed
        self._channels = channels
        self._done = {}

    def time(self, i: int = 0) -> np.ndarray:
        t = self._times[i]
        if t is None:
            t = self._times[i] = columns.decode_times(self._packed[i], self.n)
        return t[:self.n]

    def col(self, q: int, c: int) -> np.ndarray:
        if self._arr is not None:
            return self._arr[q, c, :self.n]
        x = self._done.get((q, c))
        if x is None:
            try:
                x = columns.decode(self._packed[len(self._times) + q * self._channels + c], self.n)
                if x.size != self.n:
                    raise ValueError(x.size)
            except BAD_DATA:
                x = np.full(self.n, np.nan, np.float32)
                self.bad = True
            self._done[q, c] = x
        return x

    @property
    def size(self) -> int:
        if self._arr is not None:
            return self._arr.nbytes + 8 * self.n
        return self._packed.size + 4 * self.n * len(self._done) + 16 * self.n

    @property
    def full(self) -> int:
        """Размер, когда распакованы все столбцы."""
        return self.size if self._arr is not None else self._packed.size + 4 * self.n * len(self._packed) + 16 * self.n

    def encode(self) -> bytes:
        parts = [columns.encode_times(self.time(i)) for i in range(len(self._times))]
        q, c, _ = self._arr.shape
        parts += [columns.encode(self._arr[i, j, :self.n]) for i in range(q) for j in range(c)]
        return columns.pack(parts)


class Ready(tuple):
    """Готовый итог по целой части: массивы, которые дорого собирать заново."""

    @property
    def size(self) -> int:
        return sum(x.nbytes for x in self)

    full = size


class BlockCache:
    """Распакованные блоки и итоги всех открытых файлов; давно не нужные вытесняются."""

    def __init__(self, limit: int = 256 << 20):
        self.limit = limit
        self._items: OrderedDict = OrderedDict()
        self._lock = threading.Lock()
        self._most = 0                 # больше этого блоки занимать не могут

    def get(self, key):
        with self._lock:
            block = self._items.get(key)
            if block is not None:
                self._items.move_to_end(key)
            return block

    def put(self, key, block):
        with self._lock:
            self._items[key] = block
            self._items.move_to_end(key)
            self._most += block.full
            if self._most <= self.limit:
                return
            # Точный счёт обходит все блоки, поэтому место освобождается с запасом.
            total = sum(b.size for b in self._items.values())
            while total > self.limit * 7 // 8 and len(self._items) > 1:
                _, old = self._items.popitem(last=False)
                total -= old.size
            self._most = total

    def drop(self, owner):
        with self._lock:
            for key in [k for k in self._items if k[0] == owner]:
                del self._items[key]


CACHE = BlockCache()
_uids = itertools.count(1)              # id() не годится: Python выдаёт его повторно


# ---------------------------------------------------------------------------
# Подключение к файлу
# ---------------------------------------------------------------------------

def is_v2(path) -> bool:
    """Новый формат узнаётся по заголовку SQLite с нашей подписью."""
    try:
        with open(path, 'rb') as f:
            head = f.read(72)
    except OSError:
        return False
    return head[:16] == b'SQLite format 3\0' and int.from_bytes(head[68:72], 'big') == APP_ID


def is_remote(path) -> bool:
    """Сетевой диск: общая память журнала WAL там не работает."""
    p = str(Path(path).absolute())
    if sys.platform != 'win32':
        return False
    if p.startswith('\\\\'):
        return True
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(p[:3]) == 4


def _uri(path, args: str) -> str:
    p = str(Path(path).absolute()).replace('\\', '/')
    return 'file:' + quote(p if p.startswith('/') else '/' + p, safe='/:') + '?' + args


def _connect_read(path) -> sqlite3.Connection:
    """Только чтение. С защищённого носителя файл читается без вспомогательных файлов."""
    error = None
    for args in ('mode=ro', 'mode=ro&immutable=1'):
        con = None
        try:
            con = sqlite3.connect(_uri(path, args), uri=True, isolation_level=None,
                                  check_same_thread=False, timeout=5)
            con.execute('PRAGMA cache_size=-512')
            con.execute('SELECT count(*) FROM meta').fetchone()
            return con
        except sqlite3.Error as e:
            error = e
            if con is not None:
                con.close()
    raise (Damaged if is_damage(error) else FgdError)(reason(error)) from error


def _connect_write(path, durable: bool = True) -> sqlite3.Connection:
    con = sqlite3.connect(_uri(path, 'mode=rwc'), uri=True, isolation_level=None,
                          check_same_thread=False, timeout=5)
    con.execute('PRAGMA synchronous=' + ('FULL' if durable else 'OFF'))
    con.execute('PRAGMA cache_size=-2048')
    return con


def _close_clean(con):
    """Закрыть подключение так, чтобы остался один .fgd без журнала рядом."""
    try:
        con.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()
        con.execute('PRAGMA journal_mode=DELETE').fetchone()
    except sqlite3.Error:
        pass                           # закрытие последнего подключения само приберёт журнал
    con.close()


class _Transaction:
    def __init__(self, con):
        self._con = con

    def __enter__(self):
        self._con.execute('BEGIN IMMEDIATE')
        return self._con

    def __exit__(self, kind, *_):
        if kind is None:
            try:
                self._con.execute('COMMIT')
                return
            except sqlite3.Error:
                self._rollback()
                raise
        self._rollback()

    def _rollback(self):
        try:
            self._con.execute('ROLLBACK')
        except sqlite3.Error:
            pass


def _put_meta(con, values: dict):
    con.executemany('INSERT OR REPLACE INTO meta VALUES(?,?)',
                    [(k, json.dumps(v, ensure_ascii=False)) for k, v in values.items()])


def _put_channels(con, channels):
    con.execute('DELETE FROM channel')
    con.executemany('INSERT INTO channel VALUES(?,?,?,?,?,?,?,?)',
                    [(i, c.key, c.name, c.unit, c.a, c.b, c.color, int(c.visible))
                     for i, c in enumerate(channels)])


# ---------------------------------------------------------------------------
# Чтение
# ---------------------------------------------------------------------------

class _State:
    """Снимок файла на один момент. При записи подменяется целиком, поэтому читается без блокировок."""

    __slots__ = ('rows', 'n', 't0', 't1', 'open', 'ready', 'levels', 'ready_bins')

    def __init__(self, rows, n, t0, t1, open_=None, ready=None, levels=(), ready_bins=None):
        self.rows = rows               # всего отсчётов
        self.n = n                     # целых кусков
        self.t0 = t0                   # начало и конец каждого куска
        self.t1 = t1
        self.open = open_              # незавершённый кусок в памяти
        self.ready = ready or {}       # готовые куски, ещё не попавшие в файл
        self.levels = levels           # открытые блоки пирамиды: (номер, Block)
        self.ready_bins = ready_bins or {}


class _Opened:
    """Открытые файлы частей. Лишние закрываются, начиная с тех, что давно не читали."""

    def __init__(self):
        self._parts = OrderedDict()
        self._lock = threading.Lock()

    def use(self, part):
        with self._lock:
            self._parts[part.uid] = part
            self._parts.move_to_end(part.uid)
            extra = list(itertools.islice(self._parts.values(), max(0, len(self._parts) - OPEN_FILES)))
        for old in extra:
            if old._lock.acquire(blocking=False):        # занятый читают прямо сейчас
                try:
                    old.release()
                finally:
                    old._lock.release()

    def forget(self, part):
        with self._lock:
            self._parts.pop(part.uid, None)


_opened = _Opened()


class Part:
    """Один файл записи."""

    def __init__(self, path, *, planes=1, channels=(), meta=None):
        self.uid = next(_uids)
        self.path = Path(path)
        self.planes = planes           # 1 — отсчёты, 4 — мин/макс/среднее/СКО за интервал
        self.channels = list(channels)
        self.meta = dict(meta or {})
        self.marks: list[Mark] = []
        self.gaps: list[Gap] = []
        self.state = _State(0, 0, np.empty(0), np.empty(0))
        self.live = False
        self.damaged = False           # часть данных не читается, на графике там пусто
        self.gone = False              # файл удалён по сроку хранения
        self.missed = 0                # сколько раз вместо блока показано пустое место: файл был недоступен
        self.absent = False            # файл не открывается: вынули носитель, пропала сеть
        self._retry = 0.0
        self._size = None
        self._lock = threading.RLock()
        self._con = None

    @classmethod
    def open(cls, path) -> 'Part':
        if not is_v2(path):
            raise FgdError(tr('не запись FlowerGraph'))
        part = cls(path)
        try:
            with part._lock:
                part._load()
        except (sqlite3.Error, *BAD_DATA) as e:
            part.release()
            raise Damaged(tr('файл повреждён')) if is_damage(e) else FgdError(reason(e)) from e
        return part

    def _load(self):
        con = self._db()
        version = con.execute('PRAGMA user_version').fetchone()[0]
        if version > VERSION:
            raise FgdError(tr('файл новее программы, нужна версия поновее'))
        self.meta = {k: json.loads(v) for k, v in con.execute('SELECT key, value FROM meta')}
        self.planes = 4 if self.meta.get('kind') == 'avg' else 1
        self.channels = [Channel(k, n, u, a, b, color, bool(vis)) for k, n, u, a, b, color, vis in con.execute(
            'SELECT key, name, unit, a, b, color, visible FROM channel ORDER BY idx')]
        self.reload_events()
        rows = con.execute('SELECT rows, t0, t1 FROM chunk ORDER BY id').fetchall()
        t0 = np.array([r[1] for r in rows], np.float64)
        t1 = np.array([r[2] for r in rows], np.float64)
        self.state = _State(sum(r[0] for r in rows), len(rows), t0, t1)
        if not self.meta.get('closed'):
            tail = _Tail(self)
            tail.restore()
            self.state = tail.state()

    def reload_events(self):
        with self._lock:
            con = self._db()
            self.marks = [Mark(t, text, kind, i) for i, t, kind, text in con.execute(
                'SELECT id, t, kind, text FROM mark ORDER BY t')]
            self.gaps = [Gap(*g) for g in con.execute('SELECT row, t0, t1 FROM gap ORDER BY row')]

    def _db(self) -> sqlite3.Connection:
        """Подключение для чтения. Брать под замком части: без него файл могут закрыть."""
        if self._con is None:
            self._con = _connect_read(self.path)
        _opened.use(self)
        return self._con

    def fetch(self, table: str, i: int):
        """Блок из файла или None. Подключение общее, поэтому под замком."""
        count, times, n_times = ('rows', 1, 1) if table == 'chunk' else ('bins', 2, 2)
        with self._lock:
            if self.gone:
                return None
            if self.absent and time.monotonic() < self._retry:
                raise FgdError(tr('нет доступа'))
            try:
                row = self._db().execute(f'SELECT {count}, data FROM {table} WHERE id=?', (i,)).fetchone()
            except (sqlite3.Error, FgdError) as e:
                if not is_damage(e):
                    self._lose(e)
                raise
            self.absent = False
        if row is None:
            return None
        return Block(row[0], packed=columns.Packed(row[1]), n_times=n_times, channels=len(self.channels))

    def _lose(self, error):
        if not self.absent:
            log.warning('%s недоступен: %s', self.path, error)
        self.release()
        self.absent, self._retry = True, time.monotonic() + RETRY

    def try_again(self):
        """Пропавший файл попробовать сразу, не выжидая."""
        self._retry = 0.0

    def view(self) -> 'PartView':
        return PartView(self, self.state)

    def release(self):
        """Отпустить файл: закрыть подключение и забыть распакованное."""
        with self._lock:
            _opened.forget(self)
            if self._con is not None:
                self._con.close()
                self._con = None

    def close(self):
        self.release()
        CACHE.drop(self.uid)

    def drop(self):
        """Удалить файл части. Кто ещё читает её снимок, получит пустое место."""
        with self._lock:
            self.gone = True
            self.close()
        delete_file(self.path)

    def edit(self, change):
        """Правка закрытого файла короткой транзакцией: change(con)."""
        with self._lock:
            self.release()
            con = _connect_write(self.path)
            try:
                with _Transaction(con):
                    change(con)
            finally:
                con.close()

    def save_channels(self):
        self.edit(lambda con: _put_channels(con, self.channels))

    def mend(self):
        """Закрыть файл, брошенный при отказе диска."""
        with self._lock:
            self.release()
            recover(self.path)
            self._size = None

    @property
    def size(self) -> int:
        """Байт на диске. У готовой части он не меняется, и диск, который мог пропасть, не опрашивается."""
        if self._size is None or self.live:
            total = 0
            for path in (self.path, Path(str(self.path) + '-wal')):
                try:
                    total += path.stat().st_size
                except OSError:
                    pass
            self._size = total
        return self._size

    @property
    def closed(self) -> bool:
        return bool(self.meta.get('closed'))


class PartView:
    """Чтение по снимку: число отсчётов не меняется, даже если запись продолжается."""

    __slots__ = ('part', 's')

    def __init__(self, part: Part, state: _State):
        self.part = part
        self.s = state

    @property
    def rows(self) -> int:
        return self.s.rows

    @property
    def t0(self) -> float:
        s = self.s
        return float(s.t0[0]) if s.n else float(s.open.time()[0]) if s.rows else 0.0

    @property
    def t1(self) -> float:
        s = self.s
        if s.open is not None and s.open.n:
            return float(s.open.time()[-1])
        return float(s.t1[s.n - 1]) if s.n else 0.0

    def chunk(self, i: int) -> Block:
        s = self.s
        if i >= s.n:
            return s.open
        block = s.ready.get(i)
        if block is not None:
            return block
        key = (self.part.uid, 'c', i)
        block = CACHE.get(key)
        if block is None:
            block = self._load('chunk', i, np.arange(i * CHUNK, min((i + 1) * CHUNK, s.rows)), 1)
            if not block.absent:
                CACHE.put(key, block)
        return block

    def bins(self, level: int) -> int:
        """Сколько полных корзин на уровне."""
        return self.s.rows // bin_rows(level)

    def lod(self, level: int, i: int) -> Block:
        s = self.s
        if level < len(s.levels) and s.levels[level][0] == i:
            return s.levels[level][1]
        key = (level << 40) | i
        block = s.ready_bins.get(key)
        if block is not None:
            return block
        cached = (self.part.uid, 'l', key)
        block = CACHE.get(cached)
        if block is None:
            size = bin_rows(level)
            block = self._load('lod', key, np.arange(i * BLOCK, min((i + 1) * BLOCK, self.bins(level))) * size, size)
            if not block.absent:
                CACHE.put(cached, block)
        return block

    def _load(self, table: str, i: int, rows: np.ndarray, size: int) -> Block:
        """Блок из файла: точки начинаются с отсчётов rows, в каждой size отсчётов.
        Вместо повреждённого или недоступного — пустой, чтобы остальная запись была видна."""
        part, absent = self.part, False
        try:
            block = part.fetch(table, i)
            if block is None or block.n < rows.size:
                raise ValueError(i)
            ends = block.time(0)[0], block.time(0 if size == 1 else 1)[-1]
            if size == 1 and np.abs(self._about(rows[[0, -1]]) - ends).max() > 1e-3:
                raise ValueError(i)
            return block
        except (sqlite3.Error, FgdError, *BAD_DATA) as e:
            absent = not is_damage(e)
            if not absent and not part.gone:
                log.warning('%s: не читается %s %s: %s', part.path, table, i, e)
                part.damaged = True
        times = [self._about(rows)] if size == 1 else [self._about(rows), self._about(rows + size - 1)]
        block = Block(rows.size, times, np.full((part.planes if size == 1 else 4, len(part.channels), rows.size), np.nan, np.float32))
        block.absent = absent
        part.missed += absent
        return block

    def _about(self, rows: np.ndarray) -> np.ndarray:
        """Примерное время отсчётов: по началу и концу их кусков."""
        s = self.s
        k = np.minimum(rows // CHUNK, s.n - 1)
        last = np.maximum(np.minimum(CHUNK, s.rows - k * CHUNK) - 1, 1)
        return s.t0[k] + (s.t1[k] - s.t0[k]) * np.minimum((rows - k * CHUNK) / last, 1.0)

    def row_at(self, t: float, right: bool = False) -> int:
        """Номер первого отсчёта не раньше t (right — позже t)."""
        s = self.s
        if not s.rows:
            return 0
        side = 'right' if right else 'left'
        i = int(np.searchsorted(s.t1[:s.n], t, side))
        if i * CHUNK >= s.rows:
            return s.rows
        if i < s.n and t < s.t0[i] - 1e-6:       # до начала куска: читать его незачем
            return i * CHUNK
        return min(s.rows, i * CHUNK + int(np.searchsorted(self.chunk(i).time(), t, side)))

    def time_near(self, row: int) -> float:
        """Время отсчёта с точностью до 0,1 мкс. Начало и конец каждого куска известны и без чтения файла."""
        s = self.s
        i, k = divmod(row, CHUNK)
        if i < s.n and k == 0:
            return float(s.t0[i])
        if i < s.n and row + 1 == min((i + 1) * CHUNK, s.rows):
            return float(s.t1[i])
        return self.time(row)

    def time(self, row: int) -> float:
        return float(self.chunk(row // CHUNK).time()[row % CHUNK])

    def whole(self, a: int, b: int, name, func) -> tuple:
        """Итог func() по отсчётам [a, b). Для целой готовой части запоминается: частей бывают сотни."""
        part = self.part
        if part.live or a > 0 or b < self.rows:
            return func()
        key = (part.uid, name, self.rows)
        out = CACHE.get(key)
        if out is None:
            missed = part.missed
            out = Ready(func())
            if part.missed == missed:
                CACHE.put(key, out)
        return out

    def read_rows(self, a: int, b: int, cols) -> tuple[np.ndarray, np.ndarray]:
        """Отсчёты [a, b): время и значения (1 или 4, каналы, отсчёты)."""
        cols = list(cols)
        a, b = max(0, a), min(b, self.s.rows)
        n = max(0, b - a)
        t = np.empty(n, np.float64)
        v = np.empty((self.part.planes, len(cols), n), np.float32)
        while a < b:
            i = a // CHUNK
            lo = a - i * CHUNK
            hi = min(b - i * CHUNK, CHUNK)
            at = n - (b - a)
            block = self.chunk(i)
            t[at:at + hi - lo] = block.time()[lo:hi]
            for q in range(self.part.planes):
                for k, c in enumerate(cols):
                    v[q, k, at:at + hi - lo] = block.col(q, c)[lo:hi]
            self.part.damaged |= block.bad
            a += hi - lo
        return t, v

    def read_bins(self, level: int, a: int, b: int, cols) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Корзины [a, b) уровня: начало, конец и (4, каналы, корзины)."""
        cols = list(cols)
        a, b = max(0, a), min(b, self.bins(level))
        n = max(0, b - a)
        tf = np.empty(n, np.float64)
        tl = np.empty(n, np.float64)
        v = np.empty((4, len(cols), n), np.float32)
        while a < b:
            i = a // BLOCK
            lo = a - i * BLOCK
            hi = min(b - i * BLOCK, BLOCK)
            at = n - (b - a)
            block = self.lod(level, i)
            tf[at:at + hi - lo] = block.time(0)[lo:hi]
            tl[at:at + hi - lo] = block.time(1)[lo:hi]
            for q in range(4):
                for k, c in enumerate(cols):
                    v[q, k, at:at + hi - lo] = block.col(q, c)[lo:hi]
            self.part.damaged |= block.bad
            a += hi - lo
        return tf, tl, v


# ---------------------------------------------------------------------------
# Запись
# ---------------------------------------------------------------------------

class _Level:
    """Открытый блок одного уровня пирамиды."""

    __slots__ = ('index', 'n', 'tf', 'tl', 'b')

    def __init__(self, channels: int, index: int = 0):
        self.index = index
        self.n = 0
        self.tf = np.empty(BLOCK, np.float64)
        self.tl = np.empty(BLOCK, np.float64)
        self.b = np.empty((4, channels, BLOCK), np.float32)

    def block(self) -> Block:
        return Block(self.n, [self.tf, self.tl], self.b)


class _Tail:
    """Незавершённые кусок и корзины в памяти. Уже записанные ячейки не меняются,
    поэтому читатель получает их без копирования."""

    def __init__(self, part: Part):
        self.part = part
        self.channels = len(part.channels)
        self.rows = 0
        self.index = 0                 # номер открытого куска
        self.t0 = np.empty(64)
        self.t1 = np.empty(64)
        self.ready: dict[int, Block] = {}
        self.ready_bins: dict[int, Block] = {}
        self.levels: list[_Level] = []
        self._new_chunk()

    def _new_chunk(self):
        self.n = 0
        self.t = np.empty(CHUNK, np.float64)
        self.v = np.empty((self.part.planes, self.channels, CHUNK), np.float32)

    def state(self) -> _State:
        return _State(self.rows, self.index, self.t0, self.t1, Block(self.n, [self.t], self.v),
                      dict(self.ready), tuple((lv.index, lv.block()) for lv in self.levels),
                      dict(self.ready_bins))

    def append(self, t: np.ndarray, v: np.ndarray):
        """v — (1 или 4, каналы, отсчёты)."""
        i = 0
        while i < t.size:
            a = self.n
            m = min(CHUNK - a, t.size - i)
            self.t[a:a + m] = t[i:i + m]
            self.v[:, :, a:a + m] = v[:, :, i:i + m]
            self.n += m
            self.rows += m
            i += m
            lo, hi = a // BIN, self.n // BIN
            if hi > lo:
                self._add_bins(0, self.t[lo * BIN:hi * BIN:BIN], self.t[lo * BIN + BIN - 1:hi * BIN:BIN],
                               self._reduce(self.v[:, :, lo * BIN:hi * BIN]))
            if self.n == CHUNK:
                self._seal()

    def _reduce(self, v):
        return pyramid.from_rows(v[0]) if self.part.planes == 1 else pyramid.merge(v, BIN)

    def _seal(self):
        if self.index == self.t0.size:
            self.t0 = np.concatenate((self.t0, np.empty(self.t0.size)))
            self.t1 = np.concatenate((self.t1, np.empty(self.t1.size)))
        self.t0[self.index] = self.t[0]
        self.t1[self.index] = self.t[-1]
        self.ready[self.index] = Block(CHUNK, [self.t], self.v)
        self.index += 1
        self._new_chunk()

    def _add_bins(self, level: int, tf, tl, b):
        if level == len(self.levels):
            self.levels.append(_Level(self.channels))
        lv = self.levels[level]
        while tf.size:
            a = lv.n
            m = min(BLOCK - a, tf.size)
            lv.tf[a:a + m] = tf[:m]
            lv.tl[a:a + m] = tl[:m]
            lv.b[:, :, a:a + m] = b[:, :, :m]
            lv.n += m
            lo, hi = a // STEP * STEP, lv.n // STEP * STEP
            if hi > lo:
                self._add_bins(level + 1, lv.tf[lo:hi:STEP], lv.tl[lo + STEP - 1:hi:STEP],
                               pyramid.merge(lv.b[:, :, lo:hi]))
            if lv.n == BLOCK:
                self.ready_bins[level << 40 | lv.index] = lv.block()
                lv = self.levels[level] = _Level(self.channels, lv.index + 1)
            tf, tl, b = tf[m:], tl[m:], b[:, :, m:]

    def restore(self):
        """Продолжить с того места, где файл остался незакрытым."""
        part = self.part
        s = part.state
        self.index = s.n
        self.rows = s.n * CHUNK
        size = max(64, 1 << int(s.n).bit_length())
        self.t0, self.t1 = np.empty(size), np.empty(size)
        self.t0[:s.n], self.t1[:s.n] = s.t0, s.t1
        cols = range(self.channels)
        level = 0
        while self.rows >= bin_rows(level):
            total = self.rows // bin_rows(level)
            lv = _Level(self.channels, total // BLOCK)
            lv.n = total % BLOCK
            self.levels.append(lv)
            if lv.n:
                first = lv.index * BLOCK
                view = PartView(part, self.state())
                if level == 0:
                    t, v = view.read_rows(first * BIN, total * BIN, cols)
                    tf, tl, b = t[::BIN], t[BIN - 1::BIN], self._reduce(v)
                else:
                    lo, hi, v = view.read_bins(level - 1, first * STEP, total * STEP, cols)
                    tf, tl, b = lo[::STEP], hi[STEP - 1::STEP], pyramid.merge(v)
                lv.tf[:lv.n], lv.tl[:lv.n], lv.b[:, :, :lv.n] = tf, tl, b
            level += 1
        with part._lock:
            tail = part._db().execute('SELECT rows, data FROM tail ORDER BY id').fetchall()
        for rows, data in tail:
            block = Block(rows, packed=columns.Packed(data), channels=self.channels)
            v = np.stack([np.stack([block.col(q, c) for c in cols]) for q in range(part.planes)])
            self.append(block.time(), v)


class PartWriter:
    """Пишет один файл. Вызывается из одного потока; читать self.part можно из любого."""

    def __init__(self, path, channels, meta: dict, *, planes: int = 1, durable: bool = True):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise FgdError(tr('файл уже есть'))
        meta = {'app': 'FlowerGraph', 'kind': 'avg' if planes == 4 else 'raw', 'closed': False, **meta}
        self.part = Part(path, planes=planes, channels=channels, meta=meta)
        self._con = _connect_write(path, durable)
        try:
            self._con.execute('PRAGMA page_size=8192')
            self._con.execute(f'PRAGMA application_id={APP_ID}')
            self._con.execute(f'PRAGMA user_version={VERSION}')
            self._journal()
            with _Transaction(self._con):
                for sql in _SCHEMA.split(';'):
                    if sql.strip():
                        self._con.execute(sql)
                _put_meta(self._con, meta)
                _put_channels(self._con, channels)
        except BaseException:
            self._con.close()
            _try_delete(path)
            raise
        self._tail = _Tail(self.part)
        self._start()

    @classmethod
    def resume(cls, path) -> 'PartWriter':
        """Открыть незакрытый файл, чтобы дописать и закрыть его."""
        self = cls.__new__(cls)
        self.part = Part.open(path)
        self._tail = _Tail(self.part)
        rows, n = self.part.state.n * CHUNK, self.part.state.n
        self.part.state = _State(rows, n, self.part.state.t0[:n], self.part.state.t1[:n])
        self._tail.restore()
        self.part.release()
        self._con = _connect_write(path)
        self._journal()
        self._start()
        self._saved = self._tail.n
        return self

    def _start(self):
        self._saved = 0                # сколько отсчётов открытого куска уже в файле
        self.fresh: list = []          # метки и разрывы, которых в файле ещё нет
        self._edits = []
        self._lock = threading.Lock()
        self.part.live = True
        self.part.state = self._kept = self._tail.state()      # _kept — то, что уже в файле

    def _journal(self):
        mode = 'TRUNCATE' if is_remote(self.part.path) else 'WAL'
        self._con.execute(f'PRAGMA journal_mode={mode}').fetchone()
        self._con.execute('PRAGMA wal_autocheckpoint=512')

    @property
    def rows(self) -> int:
        return self._tail.rows

    @property
    def dirty(self) -> bool:
        t = self._tail
        return bool(t.ready or self._edits or t.n > self._saved)

    def append(self, t: np.ndarray, v: np.ndarray):
        self._tail.append(t, v)
        self.part.state = self._tail.state()

    def post(self, change):
        """Правка из любого потока: попадёт в ближайшую фиксацию."""
        with self._lock:
            self._edits.append(change)

    def add_mark(self, mark: Mark):
        def change(con):
            mark.id = con.execute('INSERT INTO mark(t, kind, text) VALUES(?,?,?)',
                                  (mark.t, mark.kind, mark.text)).lastrowid
        self.part.marks = sorted([*self.part.marks, mark], key=lambda m: m.t)
        self.fresh.append(mark)
        self.post(change)

    def add_gap(self, t0: float, t1: float, row: int | None = None):
        """row — первый отсчёт после разрыва; без него — следующий принятый."""
        gap = Gap(self.rows if row is None else row, t0, t1)
        self.part.gaps = [*self.part.gaps, gap]
        self.fresh.append(gap)
        self.post(lambda con: con.execute('INSERT OR REPLACE INTO gap VALUES(?,?,?)', (gap.row, t0, t1)))

    def commit(self, final: bool = False, meta: dict | None = None):
        """Зафиксировать всё принятое. При ошибке данные остаются в памяти."""
        tail = self._tail
        with self._lock:
            edits, self._edits = self._edits, []
        try:
            with _Transaction(self._con) as con:
                closed, kept = con.execute("SELECT (SELECT value FROM meta WHERE key='closed'), total(rows) FROM tail").fetchone()
                if closed != 'false' or kept != self._saved:
                    raise FgdError(tr('файл изменила другая программа'))
                for i, block in tail.ready.items():
                    con.execute('INSERT INTO chunk VALUES(?,?,?,?,?)',
                                (i, block.n, float(block.time()[0]), float(block.time()[-1]), block.encode()))
                saved = 0 if tail.ready else self._saved
                if tail.ready or final:
                    con.execute('DELETE FROM tail')
                if final and tail.n:
                    last = Block(tail.n, [tail.t], tail.v)
                    con.execute('INSERT INTO chunk VALUES(?,?,?,?,?)',
                                (tail.index, tail.n, float(tail.t[0]), float(tail.t[tail.n - 1]), last.encode()))
                elif tail.n > saved:
                    piece = Block(tail.n - saved, [tail.t[saved:tail.n]], tail.v[:, :, saved:tail.n])
                    con.execute('INSERT INTO tail(rows, data) VALUES(?,?)', (piece.n, piece.encode()))
                bins = dict(tail.ready_bins)
                if final:
                    bins |= {lvl << 40 | lv.index: lv.block() for lvl, lv in enumerate(tail.levels) if lv.n}
                for key, block in bins.items():
                    con.execute('INSERT INTO lod VALUES(?,?,?)', (key, block.n, block.encode()))
                for change in edits:
                    change(con)
                if meta or final:
                    _put_meta(con, {**(meta or {}), **({'closed': True} if final else {})})
        except BaseException:
            with self._lock:
                self._edits = edits + self._edits
            raise
        owner = self.part.uid
        for i, block in tail.ready.items():
            CACHE.put((owner, 'c', i), block)
        for key, block in tail.ready_bins.items():
            CACHE.put((owner, 'l', key), block)
        tail.ready = {}
        tail.ready_bins = {}
        self.fresh = []
        self._saved = tail.n
        self.part.state = self._kept = tail.state()

    def unsaved(self):
        """Отсчёты, которых ещё нет в файле, — чтобы переложить их в другой."""
        tail = self._tail
        out = [(b.time().copy(), b._arr[:, :, :b.n].copy()) for _, b in sorted(tail.ready.items())]
        start = 0 if tail.ready else self._saved
        if out and self._saved:
            out[0] = (out[0][0][self._saved:], out[0][1][:, :, self._saved:])
        if tail.n > start:
            out.append((tail.t[start:tail.n].copy(), tail.v[:, :, start:tail.n].copy()))
        return out

    def finish(self, meta: dict | None = None):
        """Закрыть файл начисто: один .fgd без журнала рядом."""
        part = self.part
        if not self.rows:
            self.discard()
            return
        self.commit(final=True, meta=meta)
        part.meta.update(meta or {}, closed=True)
        with part._lock:
            part.release()
            _close_clean(self._con)
            tail = self._tail
            n = tail.index + (1 if tail.n else 0)
            t0, t1 = tail.t0[:tail.index].tolist(), tail.t1[:tail.index].tolist()
            if tail.n:
                t0.append(float(tail.t[0]))
                t1.append(float(tail.t[tail.n - 1]))
            part.state = _State(tail.rows, n, np.array(t0), np.array(t1))
            part.live = False
            part._size = None

    def abandon(self) -> int:
        """Бросить файл как есть. В части остаётся то, что в него попало; возвращает число отсчётов."""
        part, lost = self.part, {id(e) for e in self.fresh}
        part.state = self._kept
        part.marks = [m for m in part.marks if id(m) not in lost]
        part.gaps = [g for g in part.gaps if id(g) not in lost]
        part.live = False
        part.release()
        try:
            self._con.close()
        except sqlite3.Error:
            pass
        return part.state.rows

    def discard(self):
        """Удалить пустой файл."""
        self.abandon()
        CACHE.drop(self.part.uid)
        _try_delete(self.part.path)


def side_files(path) -> list[Path]:
    return [Path(str(path) + s) for s in ('-wal', '-shm', '-journal')]


def delete_file(path):
    for p in [*side_files(path), Path(path)]:
        for _ in range(10):
            try:
                os.remove(p)
                break
            except FileNotFoundError:
                break
            except PermissionError:
                time.sleep(0.05)


def _try_delete(path):
    """Ненужный файл. Если диск уже не отвечает, он просто останется."""
    try:
        delete_file(path)
    except OSError as e:
        log.info('%s не удалён: %s', path, e)


def recover(path) -> int:
    """Закрыть файл, оставшийся после сбоя. Возвращает число отсчётов."""
    part = Part.open(path)
    part.close()
    if part.closed:                    # успела другая программа
        _close_clean(_connect_write(path))
        return part.state.rows
    writer = PartWriter.resume(path)
    rows = writer.rows
    try:
        writer.finish({'recovered': True})
    except BaseException:
        writer.abandon()
        raise
    return rows
