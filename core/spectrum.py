"""Спектр участка: действующие значения составляющих, основная частота, гармоники и КНИ. Без Qt."""

from dataclasses import dataclass, field

import numpy as np

from core.pyramid import MEAN

MAX_ROWS = 1 << 20                     # с длинного участка берётся конец: 105 с при 10 кГц
MIN_ROWS = 32
ORDER = 40                             # до какой гармоники считается КНИ


@dataclass
class Spectrum:
    freq: np.ndarray                   # Гц, от первой составляющей
    rms: np.ndarray                    # действующее значение каждой, в единицах канала
    seconds: float                     # длина взятого участка
    base: float = 0.0                  # основная частота, Гц; 0 — сигнал не повторяется
    harmonics: np.ndarray = field(default_factory=lambda: np.empty(0))     # действующие значения, начиная с основной

    @property
    def thd(self) -> float:
        """Доля высших гармоник от основной."""
        h = self.harmonics
        return float(np.sqrt((h[1:] ** 2).sum()) / h[0]) if h.size > 1 else float('nan')


def spectrum(rec, col: int, t0: float, t1: float) -> Spectrum | None:
    """Спектр канала в физических единицах; None — отсчётов мало."""
    t, x = _read(rec, col, t0, t1)
    ch = rec.channels[col]
    return analyse(t, ch.a * x.astype(np.float64) + ch.b)


def analyse(t: np.ndarray, x: np.ndarray) -> Spectrum | None:
    even = _even(t, x)
    if even is None:
        return None
    x, fs = even
    x = x - x.mean()
    n = x.size
    s = _rms(x)
    k = int(np.argmax(s))
    if k < 3 or k > s.size - 3 or not s[k] > 0:
        return Spectrum(np.arange(1, s.size) * fs / n, s[1:], n / fs)
    # Точное место вершины между составляющими — по соседней, так устроено окно Ханна.
    side = 1 if s[k + 1] >= s[k - 1] else -1
    r = s[k + side] / s[k]
    base = (k + side * (2 * r - 1) / (r + 1)) * fs / n
    # Участок подрезается под целое число периодов: гармоники попадают точно в свои места, без растекания.
    m = int(n * base / fs + 1e-6)
    size = min(n, round(m * fs / base))
    x = x[n - size:]
    x = x - x.mean()
    s = _rms(x)
    half = max(1, round(m * 0.1))
    # Соседние места окна Ханна — та же составляющая, в сумме их энергия в 1,5 раза больше.
    bands = [s[h * m - half:h * m + half + 1] for h in range(1, ORDER + 1) if h * m + half < s.size]
    power = np.array([(b * b).sum() / 1.5 for b in bands])
    out = Spectrum(np.arange(1, s.size) * fs / size, s[1:], size / fs)
    if power.size and power.sum() > 0.5 * x.var():
        out.base, out.harmonics = m * fs / size, np.sqrt(power)
    return out


def _rms(x: np.ndarray) -> np.ndarray:
    """Действующие значения составляющих, окно Ханна."""
    w = 0.5 - 0.5 * np.cos(2 * np.pi / x.size * np.arange(x.size))
    return np.abs(np.fft.rfft(x * w)) * (2 ** 0.5 / w.sum())


def _read(rec, col: int, t0: float, t1: float):
    """Последние отсчёты участка."""
    out, left = [], MAX_ROWS
    for view in reversed(rec.views()):
        a, b = view.row_at(t0), view.row_at(t1, right=True)
        a = max(a, b - left)
        if b > a:
            t, v = view.read_rows(a, b, (col,))
            out.append((t, v[MEAN if v.shape[0] == 4 else 0, 0]))
            left -= b - a
        if left <= 0:
            break
    if not out:
        return np.empty(0), np.empty(0, np.float32)
    return np.concatenate([p[0] for p in out[::-1]]), np.concatenate([p[1] for p in out[::-1]])


def _even(t: np.ndarray, x: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Самый длинный участок без разрывов с ровным шагом: значения и частота отсчётов."""
    ok = np.isfinite(x)
    t, x = t[ok], x[ok]
    if t.size < MIN_ROWS:
        return None
    d = np.diff(t)
    step = float(np.median(d))
    edges = np.concatenate(([0], np.flatnonzero(d > 3.5 * step) + 1, [t.size]))
    i = int(np.argmax(np.diff(edges)))
    t, x = t[edges[i]:edges[i + 1]], x[edges[i]:edges[i + 1]]
    if t.size < MIN_ROWS or not t[-1] > t[0]:
        return None
    n = max(MIN_ROWS, round((t[-1] - t[0]) / step) + 1)
    return np.interp(np.linspace(t[0], t[-1], n), t, x), (n - 1) / (t[-1] - t[0])
