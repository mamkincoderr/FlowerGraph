"""Сжатие столбцов записи без потерь: вариант подбирается под данные каждого столбца."""

import struct
import zlib

import numpy as np

MAX_ROWS = 65536                       # длины серий хранятся в uint16

_CONST, _RUNS, _INT, _FLOAT, _RAW = range(5)
_SCALES = (1.0, 10.0, 100.0)           # целые, один и два знака после запятой
_T_LINES, _T_NANO = range(2)
_LINE = np.dtype([('i', '<u2'), ('t', '<f8'), ('d', '<f8')])


def encode(x: np.ndarray) -> bytes:
    x = np.ascontiguousarray(x, dtype='<f4')
    if x.size == 0:
        return b''
    if x.size > MAX_ROWS:
        raise ValueError('слишком длинный столбец')
    bits = x.view('<u4')
    edges = np.flatnonzero(bits[1:] != bits[:-1]) + 1
    if edges.size == 0:
        return bytes((_CONST,)) + x[:1].tobytes()
    if (edges.size + 1) * 4 < x.size:
        starts = np.concatenate(([0], edges))
        gaps = zlib.compress(_shuffle(np.diff(starts).astype('<u2')), 1)
        return struct.pack('<BHI', _RUNS, starts.size, len(gaps)) + gaps + _dense(x[starts])
    return _dense(x)


def decode(buf, n: int) -> np.ndarray:
    if n == 0:
        return np.empty(0, np.float32)
    kind = buf[0]
    if kind == _CONST:
        return np.full(n, np.frombuffer(buf, '<f4', 1, 1)[0], np.float32)
    if kind == _RUNS:
        _, runs, size = struct.unpack_from('<BHI', buf)
        lens = np.empty(runs, np.int64)
        lens[:-1] = _unshuffle(zlib.decompress(buf[7:7 + size]), '<u2')
        lens[-1] = n - lens[:-1].sum()
        return np.repeat(decode(buf[7 + size:], runs), lens)
    if kind == _INT:
        q = _unpack_ints(buf[2:], n)
        return (q / _SCALES[buf[1]]).astype(np.float32)
    if kind == _FLOAT:
        return _unshuffle(zlib.decompress(buf[1:]), '<f4')
    return np.frombuffer(buf, '<f4', n, 1).copy()


def _dense(x: np.ndarray) -> bytes:
    found = _integers(x)
    if found is not None:
        out = bytes((_INT, found[0])) + _pack_ints(found[1])
    else:
        out = bytes((_FLOAT,)) + zlib.compress(_shuffle(x), 1)
    return out if len(out) <= 4 * x.size else bytes((_RAW,)) + x.tobytes()


def _integers(x: np.ndarray):
    """Номер множителя и целые числа, если столбец представим ими точно."""
    if not np.abs(x).max() < 2.0 ** 31:
        return None
    head = x[:32]
    for i, scale in enumerate(_SCALES):
        if not np.array_equal((np.rint(head.astype(np.float64) * scale) / scale).astype(np.float32), head):
            continue
        q = np.rint(x.astype(np.float64) * scale)
        if np.array_equal((q / scale).astype(np.float32), x):
            return i, q.astype(np.int64)
    return None


def _pack_ints(q: np.ndarray) -> bytes:
    """Первое число и приращения: у плавных сигналов они занимают байт или два."""
    d = np.diff(q)
    z = (d << 1) ^ (d >> 63)
    top = int(z.max()) if z.size else 0
    width = 1 if top < 1 << 8 else 2 if top < 1 << 16 else 4 if top < 1 << 32 else 8
    return struct.pack('<Bq', width, int(q[0])) + zlib.compress(_shuffle(z.astype(f'<u{width}')), 1)


def _unpack_ints(buf, n: int) -> np.ndarray:
    width, first = struct.unpack_from('<Bq', buf)
    out = np.empty(n, np.int64)
    out[0] = first
    if n > 1:
        z = _unshuffle(zlib.decompress(buf[9:]), f'<u{width}').astype(np.int64)
        out[1:] = (z >> 1) ^ -(z & 1)
        np.cumsum(out, out=out)
    return out


def _shuffle(a: np.ndarray) -> bytes:
    """Одинаковые разряды рядом: zlib находит больше повторов."""
    return a.view(np.uint8).reshape(-1, a.itemsize).T.tobytes()


def _unshuffle(data: bytes, dtype: str) -> np.ndarray:
    dt = np.dtype(dtype)
    return np.frombuffer(data, np.uint8).reshape(dt.itemsize, -1).T.copy().view(dt).ravel()


# ---------------------------------------------------------------------------
# Время: отсчёты почти всегда идут с постоянным шагом
# ---------------------------------------------------------------------------

def encode_times(t: np.ndarray) -> bytes:
    t = np.ascontiguousarray(t, np.float64)
    if t.size == 0:
        return b''
    lines = _lines(t, max(8, t.size // 64))
    if lines is not None:
        return struct.pack('<BH', _T_LINES, len(lines)) + np.array(lines, _LINE).tobytes()
    q = np.rint(t * 1e9).astype(np.int64)
    return struct.pack('<Bq', _T_NANO, int(q[0])) + _pack_ints(np.diff(q))


def decode_times(buf, n: int) -> np.ndarray:
    if n == 0:
        return np.empty(0, np.float64)
    if buf[0] == _T_LINES:
        lines = np.frombuffer(buf, _LINE, struct.unpack_from('<H', buf, 1)[0], 3)
        out = np.empty(n, np.float64)
        ends = lines['i'][1:].tolist() + [n]
        for (i, t0, dt), end in zip(lines.tolist(), ends):
            out[i:end] = t0 + dt * np.arange(end - i)
        return out
    q = np.empty(n, np.int64)
    q[0] = struct.unpack_from('<q', buf, 1)[0]
    q[1:] = _unpack_ints(buf[9:], n - 1)
    np.cumsum(q, out=q)
    return q * 1e-9


def _lines(t: np.ndarray, limit: int):
    """Отрезки постоянного шага (начало, время, шаг) или None, если их слишком много."""
    n = t.size
    ramp = np.arange(n, dtype=np.float64)
    out = []
    i = 0
    while i < n:
        if len(out) >= limit:
            return None
        rest = n - i
        if rest == 1:
            out.append((i, t[i], 0.0))
            break
        # Шаг по дальней точке точнее: ошибка округления не копится вдоль отрезка.
        for w in (1024, 128, 16, 1):
            if w >= rest and w > 1:
                continue
            dt = (t[i + w] - t[i]) / w
            tol = max(1e-9, min(1e-7, abs(dt) * 1e-3))
            if w == 1 or np.abs(t[i] + dt * ramp[:w + 1] - t[i:i + w + 1]).max() <= tol:
                break
        bad = np.flatnonzero(np.abs(t[i] + dt * ramp[:rest] - t[i:]) > tol)
        out.append((i, t[i], dt))
        i += int(bad[0]) if bad.size else rest
    return out


# ---------------------------------------------------------------------------
# Несколько столбцов в одном поле файла
# ---------------------------------------------------------------------------

def pack(parts: list[bytes]) -> bytes:
    ends = np.cumsum([len(p) for p in parts], dtype='<u4')
    return b''.join([struct.pack('<I', len(parts)), ends.tobytes(), *parts])


class Packed:
    """Доступ к столбцам по номеру без разбора соседних."""

    __slots__ = ('_data', '_ends', '_base', 'size')

    def __init__(self, blob: bytes):
        n = struct.unpack_from('<I', blob)[0]
        self._data = memoryview(blob)
        self._ends = np.frombuffer(blob, '<u4', n, 4).tolist()
        self._base = 4 + 4 * n
        self.size = len(blob)

    def __len__(self) -> int:
        return len(self._ends)

    def __getitem__(self, i: int):
        start = self._ends[i - 1] if i else 0
        return self._data[self._base + start:self._base + self._ends[i]]
