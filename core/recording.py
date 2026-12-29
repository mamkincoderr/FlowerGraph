"""Запись целиком: одна или несколько частей на общей шкале времени.

Всё чтение идёт по снимкам частей, поэтому безопасно во время записи и из любого потока.
"""

import re
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path

import numpy as np

from core import pyramid
from core.fgdfile import EXT, Channel, FgdError, Gap, Mark, Part, PartView, is_v2
from core.i18n import tr
from core.pyramid import BIN, MAX, MEAN, MIN, STD, STEP, bin_rows

_PART_NAME = re.compile(r'^(?P<base>.+?)(?:_(?P<n>\d{2,4}))?$')


@dataclass
class Window:
    """Данные для рисования одного промежутка времени."""
    cols: tuple = ()
    t0: float = 0.0
    t1: float = 0.0
    step: float = 0.0                  # ширина столбца; 0 — исходные отсчёты
    t: np.ndarray = field(default_factory=lambda: np.empty(0))
    mn: np.ndarray = field(default_factory=lambda: np.empty((0, 0), np.float32))
    mx: np.ndarray = field(default_factory=lambda: np.empty((0, 0), np.float32))
    cuts: np.ndarray = field(default_factory=lambda: np.empty(0, np.int64))   # перед этими точками линия рвётся
    avg: np.ndarray | None = None      # среднее в окне сглаживания
    sq: np.ndarray | None = None       # средний квадрат там же
    dt: float = 0.0                    # шаг отсчётов


@dataclass
class Stats:
    """Точные показатели промежутка, по одному числу на канал, в принятых единицах."""
    cols: tuple
    t0: float
    t1: float
    rows: int
    mn: np.ndarray
    mx: np.ndarray
    mean: np.ndarray
    std: np.ndarray
    first: np.ndarray
    last: np.ndarray


class Recording:
    def __init__(self, parts, title: str = ''):
        parts = list(parts)
        if not parts:
            raise FgdError('в записи нет частей')
        self.parts: tuple[Part, ...] = tuple(parts)
        self.channels: list[Channel] = parts[-1].channels
        stem = parts[0].path.stem
        single = len(parts) == 1 and parts[0].meta.get('part', 1) == 1
        self.title = title or (stem if single else _PART_NAME.match(stem)['base'])
        self.live = any(p.live for p in parts)
        self.source_path: Path | None = None       # исходный файл, если открыт переведённый старый
        self.broken: list[Path] = []               # части, которые не открылись
        self.writer = None                         # Recorder, пока запись идёт

    # -- общее ------------------------------------------------------------

    @property
    def meta(self) -> dict:
        return self.parts[0].meta

    @property
    def id(self) -> str:
        return self.meta.get('recording_id', '')

    @property
    def start(self) -> float:
        """Время суток нуля шкалы, секунды Unix."""
        return float(self.meta.get('start', 0.0))

    @property
    def averaged(self) -> float:
        """Интервал усреднения при записи, с; 0 — записаны все отсчёты."""
        return float(self.meta.get('average', 0.0)) if self.parts[0].planes == 4 else 0.0

    @property
    def path(self) -> Path:
        return self.source_path or self.parts[0].path

    @property
    def damaged(self) -> bool:
        """Встретились нечитаемые места: на графике там пусто."""
        return any(p.damaged for p in self.parts)

    @property
    def absent(self) -> str:
        """Файл, который сейчас не открывается: на графике там пусто."""
        return next((p.path.name for p in self.parts if p.absent), '')

    def views(self) -> list[PartView]:
        return [v for v in (p.view() for p in self.parts) if v.rows]

    def span(self) -> tuple[float, float]:
        views = self.views()
        return (views[0].t0, views[-1].t1) if views else (0.0, 0.0)

    @property
    def rows(self) -> int:
        return sum(p.state.rows for p in self.parts)

    @property
    def size(self) -> int:
        return sum(p.size for p in self.parts)

    @property
    def marks(self) -> list[Mark]:
        return sorted((m for p in self.parts for m in p.marks), key=lambda m: m.t)

    @property
    def gaps(self) -> list[Gap]:
        return [g for p in self.parts for g in p.gaps]

    def close(self):
        for p in self.parts:
            p.close()

    # -- правки -----------------------------------------------------------

    def save_channels(self):
        """Имена, единицы и калибровка хранятся в каждой части."""
        if self.writer is not None:
            self.writer.save_channels()
            return
        for p in self.parts:
            p.channels = self.channels
            p.save_channels()

    def add_mark(self, t: float, text: str = '') -> Mark:
        mark = Mark(t, text)
        if self.writer is not None:
            self.writer.add_mark(mark)
            return mark
        part = self._part_at(t)

        def change(con):
            mark.id = con.execute('INSERT INTO mark(t, kind, text) VALUES(?,?,?)',
                                  (mark.t, mark.kind, mark.text)).lastrowid
        part.edit(change)
        part.marks = sorted([*part.marks, mark], key=lambda m: m.t)
        return mark

    def change_mark(self, mark: Mark, *, t: float | None = None, text: str | None = None, delete: bool = False):
        part = next((p for p in self.parts if mark in p.marks), None)
        if t is not None:
            mark.t = t
        if text is not None:
            mark.text = text
        if part is None:                 # ещё ждёт записи и попадёт в файл уже такой
            return
        if delete:
            part.marks = [m for m in part.marks if m is not mark]
        else:
            part.marks = sorted(part.marks, key=lambda m: m.t)

        def change(con):
            if delete:
                con.execute('DELETE FROM mark WHERE id=?', (mark.id,))
            else:
                con.execute('UPDATE mark SET t=?, text=? WHERE id=?', (mark.t, mark.text, mark.id))
        if self.writer is not None and part.live:
            self.writer.edit(part, change)
        else:
            part.edit(change)

    def _part_at(self, t: float) -> Part:
        best = self.parts[0]
        for p in self.parts:
            if p.state.rows and p.view().t0 <= t:
                best = p
        return best

    # -- окно для экрана ----------------------------------------------------

    def window(self, cols, t0: float, t1: float, step: float, smooth: float = 0.0) -> Window:
        """Отсчёты или огибающая по столбцам шириной step на общей сетке времени.

        Сетка привязана к нулю шкалы, поэтому при сдвиге окна картинка не мерцает.
        """
        cols = tuple(cols)
        spans = []
        for view in self.views():
            if view.t1 < t0 or view.t0 > t1:
                continue
            a = max(0, view.row_at(t0) - 1)
            b = min(view.rows, view.row_at(t1, right=True) + 1)
            if b > a:
                spans.append((view, a, b))
        if not spans or not cols:
            return Window(cols, t0, t1, step, mn=np.empty((len(cols), 0), np.float32),
                          mx=np.empty((len(cols), 0), np.float32))
        total = sum(b - a for _, a, b in spans)
        dt = _spacing(spans)
        planes = spans[0][0].part.planes
        if total <= 2 * (t1 - t0) / step + 2:
            parts = [v.read_rows(a, b, cols) for v, a, b in spans]
            t = np.concatenate([p[0] for p in parts])
            v = np.concatenate([p[1] for p in parts], axis=2)
            cuts = np.flatnonzero(np.diff(t) > 4.5 * dt) + 1
            out = Window(cols, t0, t1, 0.0, t, v[MIN], v[MAX] if planes == 4 else v[MIN], cuts, dt=dt)
            if planes == 4:
                out.avg = v[MEAN]
        else:
            out, items, starts = self._columns(spans, cols, t0, t1, step, dt)
            if planes == 4 and not smooth:
                out.avg, out.sq = _column_means(items, starts)
        if smooth > 0:
            self._smooth(out, cols, t0, t1, smooth, dt)
        return out

    def _columns(self, spans, cols, t0, t1, step, dt):
        pieces = [_items(view, a, b, cols, step) for view, a, b in spans]
        tf, tl, v, w = (np.concatenate([p[i] for p in pieces], axis=-1) for i in range(4))
        k = np.floor((tf + tl) * 0.5 / step).astype(np.int64)
        starts = np.flatnonzero(np.concatenate(([True], k[1:] != k[:-1])))
        ends = np.append(starts[1:], k.size) - 1
        with np.errstate(invalid='ignore'):
            mn = np.fmin.reduceat(v[MIN], starts, axis=1)
            mx = np.fmax.reduceat(v[MAX], starts, axis=1)
        gap = tf[starts[1:]] - tl[ends[:-1]]
        cuts = np.flatnonzero(gap > max(4.5 * dt, 1.5 * step)) + 1
        return Window(cols, t0, t1, step, (k[starts] + 0.5) * step, mn, mx, cuts, dt=dt), (v, w), starts

    def _smooth(self, out: Window, cols, t0, t1, width, dt):
        """Среднее и средний квадрат вокруг каждой точки показа.

        Окно width режется точно по времени, а не по целым отсчётам. Если столбец экрана шире окна,
        берётся треугольное окно, кратное width: на прямоугольном RMS синуса заметно рябит.
        """
        wide = out.step >= width
        half = width * np.ceil(2 * out.step / width) if wide else width / 2
        parts = []
        lo, hi = min(t0, out.t[0]) - half, max(t1, out.t[-1]) + half
        for view in self.views():
            if view.t1 < lo or view.t0 > hi:
                continue
            a = max(0, view.row_at(lo) - 1)
            b = min(view.rows, view.row_at(hi, right=True) + 1)
            if b > a:
                parts.append(_items(view, a, b, cols, half / 16, fine=True))
        if not parts:
            return
        tf, tl, v, w = (np.concatenate([p[i] for p in parts], axis=-1) for i in range(4))
        knots = np.maximum.accumulate(np.column_stack((tf, tl + dt)).ravel())
        m1, m2 = _moments(v)
        ok = np.isfinite(m1)
        out.avg = np.empty((len(cols), out.t.size))
        out.sq = np.empty_like(out.avg)
        for k in range(len(cols)):
            sums = []
            for x in (np.where(ok[k], w, 0.0), np.where(ok[k], m1[k], 0.0) * w, np.where(ok[k], m2[k], 0.0) * w):
                total = np.concatenate(([0.0], np.cumsum(x)))
                y = np.column_stack((total[:-1], total[1:])).ravel()
                if wide:
                    twice = np.concatenate(([0.0], np.cumsum(np.diff(knots) * (y[1:] + y[:-1]) / 2)))
                    y = sum(q * (np.interp(at, knots, twice) + np.maximum(at - knots[-1], 0.0) * y[-1])
                            for q, at in ((1, out.t + half), (-2, out.t), (1, out.t - half)))
                else:
                    y = np.interp(out.t + half, knots, y) - np.interp(out.t - half, knots, y)
                sums.append(y)
            with np.errstate(invalid='ignore', divide='ignore'):
                out.avg[k] = sums[1] / sums[0]
                out.sq[k] = np.maximum(sums[2] / sums[0], 0.0)

    # -- измерения ----------------------------------------------------------

    def stats(self, cols, t0: float, t1: float) -> Stats | None:
        """Точный счёт по всем отсчётам промежутка: края по отсчётам, середина по пирамиде."""
        cols = tuple(cols)
        c = len(cols)
        total = _Sum(c)
        rows = 0
        first = last = None
        for view in self.views():
            a, b = view.row_at(t0), view.row_at(t1, right=True)
            if b <= a:
                continue
            rows += b - a
            first = first or (view, a)
            last = view, b - 1
            total.add(*view.whole(a, b, ('sum', cols), partial(_sum, view, a, b, cols)))
        if not rows:
            return None
        first, last = _center(*first, cols), _center(*last, cols)
        n, mean, m2, mn, mx = total.state()
        empty = n == 0
        with np.errstate(invalid='ignore', divide='ignore'):
            std = np.sqrt(m2 / n)
        for x in (mean, std, mn, mx):
            x[empty] = np.nan
        return Stats(cols, t0, t1, rows, mn, mx, mean, std, first, last)

    def frequency(self, col: int, t0: float, t1: float, max_rows: int = 4_000_000) -> float:
        """Частота по переходам через середину размаха; nan, если сигнал не повторяется."""
        crossings = []
        for view in self.views():
            a, b = view.row_at(t0), view.row_at(t1, right=True)
            if b - a < 4 or b - a > max_rows:
                continue
            t, v = view.read_rows(a, b, (col,))
            x = v[min(MEAN, len(v) - 1), 0]
            lo, hi = np.nanmin(x), np.nanmax(x)
            if not hi > lo:
                continue
            # Переход засчитывается только после ухода за обе границы, иначе шум даёт ложные.
            level, band = (lo + hi) / 2, (hi - lo) * 0.1
            side = np.where(x > level + band, 1, np.where(x < level - band, -1, 0))
            idx = np.flatnonzero(side)
            if idx.size < 2:
                continue
            s = side[idx]
            up = np.flatnonzero((s[1:] > 0) & (s[:-1] < 0))
            for j in up:
                i0, i1 = idx[j], idx[j + 1]
                seg = x[i0:i1 + 1]
                m = int(np.argmax(seg > level))
                p, q = i0 + max(m - 1, 0), i0 + m
                dy = float(x[q] - x[p])
                crossings.append(t[p] + (t[q] - t[p]) * ((level - x[p]) / dy if dy else 0.0))
        if len(crossings) < 2:
            return float('nan')
        periods = np.diff(crossings)
        if periods.size >= 4:
            # У шума промежутки разные: числа вместо частоты лучше не показывать.
            q1, mid, q3 = np.percentile(periods, (25, 50, 75))
            if q3 - q1 > 0.4 * mid:
                return float('nan')
        return (len(crossings) - 1) / (crossings[-1] - crossings[0])

    def values_at(self, t: float) -> tuple[float, np.ndarray] | None:
        """Ближайший отсчёт: его время и значения всех каналов."""
        best = None
        for view in self.views():
            i = view.row_at(t)
            for j in (i - 1, i):
                if 0 <= j < view.rows:
                    away = abs(view.time_near(j) - t)
                    if best is None or away < best[0]:
                        best = (away, view, j)
        if best is None:
            return None
        _, view, j = best
        return view.time(j), _center(view, j, range(len(self.channels)))

    def read(self, t0: float | None = None, t1: float | None = None, cols=None) -> tuple[np.ndarray, np.ndarray]:
        """Для своих скриптов: время в секундах и величины в единицах каналов, строка на отсчёт.

        cols — имена или номера каналов. Участок целиком ложится в память.
        """
        a, b = self.span()
        t0, t1 = a if t0 is None else t0, b if t1 is None else t1
        names = [c.name for c in self.channels]
        cols = [names.index(c) if isinstance(c, str) else c for c in (range(len(names)) if cols is None else cols)]
        ch = [self.channels[c] for c in cols]
        times, values = [np.empty(0)], [np.empty((0, len(cols)), np.float32)]
        for view in self.views():
            i, j = view.row_at(t0), view.row_at(t1, right=True)
            if j > i:
                t, v = view.read_rows(i, j, cols)
                if view.part.absent:
                    raise FgdError(f'{view.part.path}: ' + tr('нет доступа'))
                times.append(t)
                values.append((v[min(MEAN, len(v) - 1)].T * [c.a for c in ch] + [c.b for c in ch]).astype(np.float32))
        return np.concatenate(times), np.concatenate(values)

    # -- поиск событий --------------------------------------------------------

    def find(self, col: int, above: bool, level: float, t: float, forward: bool = True) -> float | None:
        """Следующий (или предыдущий) заход сигнала за уровень. Крупные корзины отсекают пустые часы."""
        views = self.views()
        if not views:
            return None
        order = views if forward else views[::-1]
        # Сигнал уже был по другую сторону уровня. В самом начале записи это не требуется.
        armed = forward and t < views[0].t0
        for view in order:
            if forward:
                if view.t1 < t:
                    continue
                row = view.row_at(t, right=True)
            else:
                if view.t0 > t:
                    continue
                row = view.row_at(t) - 1
            while 0 <= row < view.rows:
                if not armed:
                    row = _seek(view, col, not above, level, row, forward, strict=False)
                    if row is None:
                        break
                    armed = True
                hit = _seek(view, col, above, level, row, forward, strict=True)
                if hit is None:
                    break
                if forward:
                    return view.time(hit)
                # Назад показываем начало того же захода, а не его конец.
                begin = _seek(view, col, not above, level, hit, False, strict=False)
                return view.time(0 if begin is None else begin + 1)
        return None


# ---------------------------------------------------------------------------
# Вспомогательные вычисления
# ---------------------------------------------------------------------------

def _spacing(spans) -> float:
    """Обычный шаг отсчётов: по самому длинному участку, без влияния разрывов."""
    view, a, b = max(spans, key=lambda s: s[2] - s[1])
    if b - a < 2:
        return 0.0
    mid = (a + b) // 2
    lo, hi = max(a, mid - 512), min(b, mid + 512)
    t, _ = view.read_rows(lo, hi, ())
    return float(np.median(np.diff(t)))


def _as_bins(t, v):
    """Отсчёты в том же виде, что корзины: каждая из одного отсчёта."""
    if v.shape[0] == 1:
        v = np.stack((v[0], v[0], v[0], np.zeros_like(v[0])))
    return t, t, v


def _items(view: PartView, a: int, b: int, cols, step: float, fine: bool = False):
    """Отсчёты [a, b) корзинами не крупнее step секунд: начало, конец, показатели, вес.

    fine — между отсчётами и пирамидой ещё ступень по 8: точнее пирамиды и вчетверо быстрее отсчётов.
    """
    ta, tb = view.time_near(a), view.time_near(b - 1)
    per = (b - a) * step / (tb - ta) if tb > ta else 0.0
    level = -1
    while bin_rows(level + 1) <= per and view.bins(level + 1) > 0:
        level += 1
    collect = partial(_collect, view, a, b, cols, level, fine and per >= STEP)
    return collect() if level < 0 else view.whole(a, b, ('items', level, tuple(cols), fine), collect)


def _collect(view: PartView, a: int, b: int, cols, level: int, fine: bool):
    out = []
    while level >= 0:
        size = bin_rows(level)
        i, j = a // size, b // size
        if j > i:
            tf, tl, v = view.read_bins(level, i, j, cols)
            if j - i > 2:
                # Корзина поверх разрыва связи относится к его началу.
                usual = float(np.median(tl - tf))
                tl = np.where(tl - tf > 3 * usual, tf + usual, tl)
            out.append((tf, tl, v, np.full(tf.size, float(size))))
            a = j * size
        level -= 1
    if b > a:
        t, v = view.read_rows(a, b, cols)
        n = t.size // STEP * STEP
        if fine and n:
            m = _pinch(v[0, :, :n]) if v.shape[0] == 1 else pyramid.merge(v[:, :, :n], STEP)
            out.append((t[:n:STEP], t[STEP - 1:n:STEP], m, np.full(n // STEP, float(STEP))))
            t, v = t[n:], v[:, :, n:]
        tf, tl, v = _as_bins(t, v)
        out.append((tf, tl, v, np.ones(tf.size)))
    return tuple(np.concatenate([p[i] for p in out], axis=-1) for i in range(4))


def _pinch(v):
    """Среднее и СКО по 8 отсчётов. Счёт от первого отсчёта восьмёрки, поэтому хватает float32."""
    w = v.reshape(v.shape[0], -1, STEP)
    first = w[:, :, 0]
    d = w - first[:, :, None]
    mean = d.mean(axis=2)
    out = np.empty((4, *first.shape), np.float32)
    out[MEAN] = first + mean
    out[STD] = np.sqrt(np.maximum(np.einsum('ijk,ijk->ij', d, d) / STEP - mean * mean, 0.0))
    out[MIN] = out[MAX] = out[MEAN]
    return out


def _moments(v):
    m1 = v[MEAN].astype(np.float64)
    return m1, v[STD].astype(np.float64) ** 2 + m1 * m1


def _column_means(items, starts):
    """Среднее и средний квадрат каждого столбца экрана."""
    v, w = items
    m1, m2 = _moments(v)
    ok = np.isfinite(m1)
    with np.errstate(invalid='ignore', divide='ignore'):
        n = np.add.reduceat(np.where(ok, w, 0.0), starts, axis=1)
        return (np.add.reduceat(np.where(ok, m1, 0.0) * w, starts, axis=1) / n,
                np.add.reduceat(np.where(ok, m2, 0.0) * w, starts, axis=1) / n)


def _cover(view: PartView, a: int, b: int, cols):
    """Покрыть отсчёты [a, b) без остатка: наборы (показатели, вес корзины)."""
    def rows(lo, hi):
        for i in range(lo, hi, 1 << 18):
            yield _as_bins(*view.read_rows(i, min(hi, i + (1 << 18)), cols))[2], 1

    def bins(level, lo, hi):
        """Корзины [lo, hi) уровня, по возможности крупнее."""
        up_lo, up_hi = -(-lo // STEP), hi // STEP
        if up_hi > up_lo:
            if up_lo * STEP > lo:
                yield view.read_bins(level, lo, up_lo * STEP, cols)[2], bin_rows(level)
            yield from bins(level + 1, up_lo, up_hi)
            if hi > up_hi * STEP:
                yield view.read_bins(level, up_hi * STEP, hi, cols)[2], bin_rows(level)
        elif hi > lo:
            yield view.read_bins(level, lo, hi, cols)[2], bin_rows(level)

    lo, hi = -(-a // BIN), b // BIN
    if hi <= lo:
        yield from rows(a, b)
        return
    yield from rows(a, lo * BIN)
    yield from bins(0, lo, hi)
    yield from rows(hi * BIN, b)


class _Sum:
    """Число отсчётов, среднее, сумма квадратов отклонений и пределы по каналам. Наборы складываются без потери точности."""

    def __init__(self, c: int):
        self.n, self.mean, self.m2 = np.zeros(c), np.zeros(c), np.zeros(c)
        self.mn, self.mx = np.full(c, np.inf), np.full(c, -np.inf)

    def add(self, n, mean, m2, mn, mx):
        both = self.n + n
        with np.errstate(invalid='ignore', divide='ignore'):
            share = np.where(both > 0, n / both, 0.0)
        delta = np.where(n > 0, mean - self.mean, 0.0)
        self.m2 += m2 + delta * delta * self.n * share
        self.mean += delta * share
        self.n = both
        self.mn, self.mx = np.fmin(self.mn, mn), np.fmax(self.mx, mx)

    def state(self) -> tuple:
        return self.n, self.mean, self.m2, self.mn, self.mx


def _sum(view: PartView, a: int, b: int, cols) -> tuple:
    out = _Sum(len(cols))
    for v, w in _cover(view, a, b, cols):
        mean, m2, n = _group(v, w)
        out.add(n, mean, m2, _fold(np.fmin, v[MIN]), _fold(np.fmax, v[MAX]))
    return out.state()


def _group(v, w: int):
    """Среднее, сумма квадратов отклонений и число отсчётов набора, отдельно по каналам."""
    m = v[MEAN].astype(np.float64)
    ok = np.isfinite(m)
    n = ok.sum(axis=1).astype(np.float64)
    m = np.where(ok, m, 0.0)
    with np.errstate(invalid='ignore', divide='ignore'):
        mean = np.where(n > 0, m.sum(axis=1) / n, 0.0)
    d = np.where(ok, m - mean[:, None], 0.0)
    s = np.where(ok, v[STD], 0.0).astype(np.float64)
    return mean, w * (np.einsum('ij,ij->i', d, d) + np.einsum('ij,ij->i', s, s)), n * w


def _fold(f, x):
    return f.reduce(x.astype(np.float64), axis=1) if x.shape[1] else np.full(x.shape[0], np.nan)


def _center(view: PartView, row: int, cols) -> np.ndarray:
    v = view.read_rows(row, row + 1, cols)[1]
    return v[MEAN if v.shape[0] == 4 else 0, :, 0].astype(np.float64)


def _seek(view: PartView, col: int, above: bool, level: float, row: int, forward: bool, strict: bool):
    """Ближайший от row отсчёт, где сигнал выше (ниже) уровня, или None."""
    def hits(v):
        if above:
            return v[MAX if v.shape[0] == 4 else 0, 0] > level if strict else v[MAX if v.shape[0] == 4 else 0, 0] >= level
        return v[MIN if v.shape[0] == 4 else 0, 0] < level if strict else v[MIN if v.shape[0] == 4 else 0, 0] <= level

    def in_rows(a, b):
        ok = np.flatnonzero(hits(view.read_rows(a, b, (col,))[1]))
        return None if not ok.size else a + int(ok[0] if forward else ok[-1])

    def in_bins(lv, a, b):
        """Отсчёт внутри корзин [a, b) уровня lv."""
        ok = np.flatnonzero(hits(view.read_bins(lv, a, b, (col,))[2]))
        for i in (ok if forward else ok[::-1]):
            i = a + int(i)
            r = in_rows(i * BIN, (i + 1) * BIN) if lv == 0 else in_bins(lv - 1, i * STEP, (i + 1) * STEP)
            if r is not None:
                return r
        return None

    rows = view.rows
    if forward:
        a = row
        lv = -1
        while a < rows:
            # Подниматься на уровень выше, как только позиция попала на границу его корзины.
            while a % bin_rows(lv + 1) == 0 and a // bin_rows(lv + 1) < view.bins(lv + 1):
                lv += 1
            while lv >= 0 and a // bin_rows(lv) >= view.bins(lv):
                lv -= 1
            if lv < 0:
                b = min(rows, (a // BIN + 1) * BIN)
                r = in_rows(a, b)
            else:
                size = bin_rows(lv)
                i = a // size
                j = min(view.bins(lv), (i // STEP + 1) * STEP)
                r = in_bins(lv, i, j)
                b = j * size
            if r is not None:
                return r
            a = b
        return None
    b = row + 1
    while b > 0:
        lv = -1
        while b % bin_rows(lv + 1) == 0 and b // bin_rows(lv + 1) <= view.bins(lv + 1):
            lv += 1
        if lv < 0:
            a = (b - 1) // BIN * BIN
            r = in_rows(a, b)
        else:
            size = bin_rows(lv)
            j = b // size
            i = (j - 1) // STEP * STEP
            r = in_bins(lv, i, j)
            a = i * size
        if r is not None:
            return r
        b = a
    return None


# ---------------------------------------------------------------------------
# Открытие
# ---------------------------------------------------------------------------

def siblings(path) -> list[Path]:
    """Части той же записи рядом с файлом, по порядку."""
    path = Path(path)
    base = _PART_NAME.match(path.stem)['base']
    found = []
    for p in path.parent.glob(f'*{EXT}'):
        m = _PART_NAME.match(p.stem)
        if m['base'] == base and is_v2(p):
            found.append((int(m['n'] or 1), p))
    return [p for _, p in sorted(found)] or [path]


def open_recording(path) -> Recording:
    """Открыть запись по любой её части."""
    first = Part.open(path)
    rid = first.meta.get('recording_id')
    parts, broken = [first], []
    for p in siblings(path):
        if p == first.path or not rid:
            continue
        try:
            other = Part.open(p)
        except (FgdError, OSError):
            broken.append(p)
            continue
        # Тот же номер части — копия файла, а не продолжение записи.
        if other.meta.get('recording_id') == rid and other.meta.get('part') not in [q.meta.get('part') for q in parts]:
            parts.append(other)
        else:
            other.close()
    parts.sort(key=lambda p: p.meta.get('part', 1))
    rec = Recording(parts)
    rec.broken = broken
    return rec

