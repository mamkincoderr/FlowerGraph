"""Рисование кривых в картинку. Работает в потоке выборки, поэтому окно не ждёт данных."""

from dataclasses import dataclass, field

import numpy as np
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPolygonF

from core.recording import Recording, Window

PALE = 0.30                            # плотность огибающей под сглаженной линией
BODY = 0.55                            # плотность середины широкой огибающей: сквозь неё видны соседние кривые


@dataclass
class LaneSpec:
    """Дорожка: каналы с общей шкалой."""
    key: str
    cols: tuple
    y: int                             # верх и высота в пикселях картинки
    h: int
    lo: float = float('nan')
    hi: float = float('nan')
    auto: bool = True
    head: float = 0.0                  # доля высоты сверху под подписи каналов


@dataclass
class Frame:
    """Что нарисовать. Снимок состояния графика, в потоке выборки не меняется."""
    rec: Recording
    k0: int                            # номер первого столбца сетки времени, общей для всех картинок
    width: int
    height: int
    step: float                        # секунд в столбце
    v0: float                          # видимое окно: по нему подбирается шкала
    v1: float
    lanes: list
    a: np.ndarray
    b: np.ndarray
    colors: list
    smooth: float = 0.0
    rms: bool = False
    fit: bool = False                  # подогнать шкалу точно, а не держать прежнюю
    thick: float = 1.0                 # пикселей экрана в точке
    front: int = -1                    # канал поверх остальных

    @property
    def t0(self) -> float:
        return self.k0 * self.step

    @property
    def t1(self) -> float:
        return (self.k0 + self.width) * self.step


@dataclass
class Picture:
    frame: Frame
    image: QImage
    win: Window
    ranges: dict = field(default_factory=dict)       # шкалы дорожек, с которыми нарисовано
    buf: np.ndarray | None = None      # память картинки

    def curve(self, col: int):
        """Физические значения канала в точках показа: низ, верх."""
        return _physical(self.frame, self.win, self.win.cols.index(col), col)


def draw(f: Frame) -> Picture:
    cols = tuple(dict.fromkeys(c for lane in f.lanes for c in lane.cols))
    win = f.rec.window(cols, f.t0, f.t1, f.step, f.smooth)
    buf = np.zeros((max(1, f.height), max(1, f.width)), np.uint32)
    image = QImage(buf.data, buf.shape[1], buf.shape[0], buf.shape[1] * 4, QImage.Format.Format_ARGB32_Premultiplied)
    pic = Picture(f, image, win, buf=buf)
    if not win.t.size:
        pic.ranges = {lane.key: (lane.lo, lane.hi) for lane in f.lanes}
        return pic
    seen = (win.t >= f.v0) & (win.t <= f.v1)
    if not seen.any():
        seen[:] = True
    x = np.floor(win.t / f.step).astype(np.int64) - f.k0 if win.step else win.t / f.step - f.k0
    lines = []
    for lane in f.lanes:
        curves = [(c, _curve(f, win, win.cols.index(c), c)) for c in _order(lane.cols, f.front)]
        lo, hi = _scale(lane, curves, seen, f.fit)
        pic.ranges[lane.key] = (lo, hi)
        view = buf[max(0, lane.y):max(0, lane.y + lane.h)]
        if not view.size or not hi > lo:
            continue
        k = lane.h / (hi - lo)
        for c, (low, high, mid) in curves:
            if low is not None and win.step:
                _envelope(view, x, (hi - high) * k, (hi - low) * k, win.cuts, f.colors[c],
                          PALE if mid is not None else 1.0, max(2, round(1.8 * f.thick)))
            elif low is not None:
                pale = mid is not None
                if win.avg is not None and f.rec.parts[0].planes == 4 and not f.smooth:
                    _bars(view, x, (hi - high) * k, (hi - low) * k, f.colors[c])
                else:
                    lines.append((lane, x, (hi - low) * k, f.colors[c], pale))
            if mid is not None:
                lines.append((lane, x, (hi - mid) * k, f.colors[c], False))
    if lines:
        p = QPainter(image)
        for lane, px, y, color, pale in lines:
            p.setClipRect(0, lane.y, f.width, lane.h)
            _line(p, px, lane.y + y, win.cuts, color, pale, f.thick)
        p.end()
    return pic


def _order(cols, front):
    """Первый канал списка рисуется поверх следующих, выбранный — поверх всех."""
    out = list(cols)[::-1]
    if front in out:
        out.remove(front)
        out.append(front)
    return out


def _physical(f: Frame, win: Window, i: int, c: int):
    a, b = f.a[c], f.b[c]
    p, q = a * win.mn[i].astype(np.float64) + b, a * win.mx[i].astype(np.float64) + b
    return (p, q) if a >= 0 else (q, p)


def _curve(f: Frame, win: Window, i: int, c: int):
    """Низ и верх огибающей, сглаженная линия. Чего рисовать не надо — None."""
    if win.avg is None:
        return (*_physical(f, win, i, c), None)
    a, b = f.a[c], f.b[c]
    if f.rms and win.sq is not None:
        with np.errstate(invalid='ignore'):
            y = np.sqrt(np.maximum(a * a * win.sq[i] + 2 * a * b * win.avg[i] + b * b, 0.0))
        return None, None, y
    return (*_physical(f, win, i, c), a * win.avg[i].astype(np.float64) + b)


# ---------------------------------------------------------------------------
# Шкала
# ---------------------------------------------------------------------------

def _scale(lane: LaneSpec, curves, seen, fit: bool):
    if not lane.auto:
        return lane.lo, lane.hi
    lo, hi = np.inf, -np.inf
    for _, curve in curves:
        for y in curve:                  # среднее за минуту бывает далеко от того, что видно на экране
            if y is None:
                continue
            y = y[seen]
            y = y[np.isfinite(y)]
            if y.size:
                lo, hi = min(lo, float(y.min())), max(hi, float(y.max()))
    return next_range(lane.lo, lane.hi, lo, hi, fit, lane.head)


def next_range(lo: float, hi: float, a: float, b: float, fit: bool = False, head: float = 0.0):
    """Шкала под данные [a, b]. Прежняя остаётся, пока данные помещаются и занимают её заметную часть."""
    if not (np.isfinite(a) and np.isfinite(b)):
        return (lo, hi) if hi > lo else (0.0, 1.0)
    least = max(abs(a), abs(b)) * 2e-5
    if b - a < least:
        # Ровная линия идёт посередине.
        half = max(abs(a) * 0.02, least, 1e-6) if a or b else 1.0
        a, b = a - half, b + half
    if not fit and hi > lo and lo <= a and b <= hi - 0.75 * head * (hi - lo) and b - a >= 0.45 * (hi - lo):
        return lo, hi
    pad = (b - a) * 0.07
    return a - pad, b + max(pad, (b - a + pad) * head / (1 - head))


# ---------------------------------------------------------------------------
# Пиксели
# ---------------------------------------------------------------------------

def _premul(color: int, k: float) -> int:
    r, g, b = color >> 16 & 255, color >> 8 & 255, color & 255
    return round(255 * k) << 24 | round(r * k) << 16 | round(g * k) << 8 | round(b * k)


def _spans(x, top, bot, *more):
    """Номера строк и столбцов всех пикселей отрезков [top, bot); more — свойства отрезков."""
    n = bot - top
    ok = n > 0
    top, n = top[ok], n[ok]
    first = np.repeat(top - np.concatenate(([0], np.cumsum(n)[:-1])), n) if n.size else np.empty(0, np.int64)
    return first + np.arange(first.size), *(np.repeat(v[ok], n) for v in (x, *more))


def _put(view, x, top, bot, color: int, k):
    """Закрасить вертикальные отрезки поверх нарисованного. k — плотность, общая или своя у каждого отрезка."""
    if np.ndim(k):
        i = np.rint(np.clip(k, 0, 1) * 32).astype(np.int64)
        paint = np.array([_premul(color, j / 32) for j in range(33)], np.uint32)[i]
        rows, cols, src, m = _spans(x, top, bot, paint, (256 - 8 * i).astype(np.uint32))
    else:
        rows, cols = _spans(x, top, bot)
        src, m = np.uint32(_premul(color, k)), np.uint32(round(256 * (1 - k)))
        if k >= 1.0:
            view[rows, cols] = src
            return
    if not rows.size:
        return
    d = view[rows, cols]
    low = ((d & np.uint32(0x00ff00ff)) * m >> np.uint32(8)) & np.uint32(0x00ff00ff)
    high = ((d >> np.uint32(8)) & np.uint32(0x00ff00ff)) * m & np.uint32(0xff00ff00)
    view[rows, cols] = low + high + src


def _envelope(view, x, y0, y1, cuts, color: int, k: float, thick: int):
    """Огибающая: столбец от максимума до минимума, соседние столбцы соединены."""
    h, w = view.shape
    if (np.diff(x) > 1).any():
        x, y0, y1, cuts = _fill_columns(x, y0, y1, cuts)
    ok = np.isfinite(y0) & np.isfinite(y1)
    with np.errstate(invalid='ignore'):
        top = np.where(ok, np.clip(np.rint(np.where(ok, y0, 0.0) - thick / 2), -1e6, 1e6), 0).astype(np.int64)
        bot = np.where(ok, np.clip(np.rint(np.where(ok, y1, 0.0) + thick / 2), -1e6, 1e6), 0).astype(np.int64)
    bot = np.maximum(bot, top + thick)
    link = ok[1:] & ok[:-1]
    if cuts.size:
        link[cuts - 1] = False
    t, b = top.copy(), bot.copy()
    t[1:] = np.where(link, np.minimum(top[1:], bot[:-1]), top[1:])
    b[1:] = np.where(link, np.maximum(bot[1:], top[:-1]), bot[1:])
    # Прозрачна только середина сплошной полосы: то, что закрыто и у обоих соседей. Крутой фронт остаётся чётким.
    i0, i1 = t.copy(), b.copy()
    for a, z in ((slice(1, None), slice(None, -1)), (slice(None, -1), slice(1, None))):
        i0[a] = np.maximum(i0[a], np.where(link, t[z], b[a]))
        i1[a] = np.minimum(i1[a], np.where(link, b[z], t[a]))
    ok &= (x >= 0) & (x < w)
    x, t, b, i0, i1 = (np.clip(v[ok], 0, None) if v is x else np.clip(v[ok], 0, h) for v in (x, t, b, i0, i1))
    i0, i1 = i0 + thick, i1 - thick
    i0, i1 = np.minimum(i0, b), np.maximum(np.minimum(i0, b), i1)
    # Чем уже полоса, тем она плотнее: без резкой границы полоса переменной ширины не идёт пятнами.
    body = BODY + (1 - BODY) * np.clip((14 * thick - (i1 - i0)) / (11 * thick), 0, 1)
    _put(view, x, t, i0, color, k)
    _put(view, x, i0, i1, color, k * body)
    _put(view, x, i1, b, color, k)


def _fill_columns(x, y0, y1, cuts):
    """Дополнить пропущенные столбцы, если это не разрыв связи."""
    cut = np.zeros(x.size, bool)
    cut[cuts] = True
    step = np.diff(x, prepend=x[0] - 1)
    step[cut] = 1
    step = np.minimum(step, 10000)
    at = np.cumsum(step) - 1
    n = int(at[-1]) + 1
    full = np.empty(n, np.int64)
    full[at] = x
    y = np.arange(n)
    full = np.where(np.isin(y, at), full, 0)
    base = np.maximum.accumulate(np.where(np.isin(y, at), y, 0))
    full = full[base] + (y - base)
    return full, np.interp(y, at, y0), np.interp(y, at, y1), at[cuts]


def _bars(view, x, y0, y1, color: int):
    """Размах каждого интервала усреднённой записи полупрозрачным прямоугольником."""
    if x.size < 2:
        return
    h, w = view.shape
    edge = np.concatenate(([x[0] - (x[1] - x[0]) / 2], (x[1:] + x[:-1]) / 2, [x[-1] + (x[-1] - x[-2]) / 2]))
    col = np.arange(max(0, int(edge[0])), min(w, int(np.ceil(edge[-1]))))
    if not col.size:
        return
    i = np.clip(np.searchsorted(edge, col + 0.5, 'right') - 1, 0, x.size - 1)
    a, b = y0[i], y1[i]
    ok = np.isfinite(a) & np.isfinite(b)
    top = np.clip(np.rint(a[ok]), 0, h).astype(np.int64)
    bot = np.clip(np.rint(b[ok]), 0, h).astype(np.int64)
    _put(view, col[ok], top, bot, color, PALE)


def polygon(x, y) -> QPolygonF:
    """Точки в памяти Qt без поэлементной передачи."""
    poly = QPolygonF()
    poly.resize(x.size)
    if x.size:
        a = np.frombuffer(shiboken6.VoidPtr(poly.data(), x.size * 16, True), np.float64).reshape(-1, 2)
        a[:, 0], a[:, 1] = x, y
    return poly


def runs(ok, cuts):
    """Непрерывные участки: пары [начало, конец)."""
    begin = ok.copy()
    begin[1:] &= ~ok[:-1]
    if cuts.size:
        begin[cuts] = ok[cuts]
    a = np.flatnonzero(begin)
    if not a.size:
        return []
    stop = np.flatnonzero(~ok)
    nxt = np.append(a[1:], ok.size)
    i = np.searchsorted(stop, a)
    end = np.where(i < stop.size, stop[np.minimum(i, max(0, stop.size - 1))], ok.size) if stop.size else nxt
    return list(zip(a.tolist(), np.minimum(nxt, end).tolist()))


def _line(p: QPainter, x, y, cuts, color: int, pale: bool, thick: float):
    """Ломаная. Толщина набирается тонкими проходами: перо Qt толще пикселя в десятки раз медленнее."""
    q = QColor(color & 0xffffff)
    if pale:
        q.setAlphaF(PALE)
    y = np.clip(y, -30000, 30000)
    x = np.asarray(x, np.float64)
    parts = runs(np.isfinite(y), cuts)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    pen = QPen(q, 1)
    pen.setCosmetic(True)
    p.setPen(pen)
    half = 0.45 * thick
    n = 1 if pale else max(2, round(1.6 * thick) + (1 if thick > 1 else 0))
    shifts = [0.0] if n == 1 else [-half + 2 * half * i / (n - 1) for i in range(n)]
    lone = []
    for a, b in parts:
        if b - a == 1:
            lone.append(a)
            continue
        poly = polygon(x[a:b], y[a:b])
        for d in shifts:
            p.translate(0, d)
            p.drawPolyline(poly)
            p.translate(0, -d)
            if n > 1:
                p.translate(d, 0)
                p.drawPolyline(poly)
                p.translate(-d, 0)
    # Редкие отсчёты видны точками.
    dots = np.array(lone, np.int64)
    if x.size > 1 and (x[-1] - x[0]) / (x.size - 1) > 9 * thick:
        dots = np.flatnonzero(np.isfinite(y))
    if dots.size:
        pen = QPen(q, 5 * thick)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawPoints(polygon(x[dots], y[dots]))
