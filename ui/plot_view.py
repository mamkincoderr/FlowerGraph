"""График: дорожки, оси, курсор, выделение, метки. Кривые рисует render.py в потоке выборки.

Пока новая картинка готовится, прежняя сдвигается и растягивается, поэтому график не пропадает.
"""

import math
import re
import time
from dataclasses import dataclass
from functools import partial

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QScrollBar, QSizePolicy, QWidget

from core import timefmt
from core.recording import Recording
from ui import render
from ui.theme import alpha, theme

GAP = 8                                # между дорожками
LEAST = 64                             # самая низкая дорожка
GRIP = 6                               # захват краёв мышью
MOVE = 4                               # с такого сдвига щелчок становится перетаскиванием
NAN = float('nan')


@dataclass
class Lane:
    """Дорожка графика: каналы с общей шкалой."""
    key: str
    cols: tuple
    unit: str = ''
    lo: float = NAN
    hi: float = NAN
    auto: bool = True
    weight: float = 1.0
    y: int = 0
    h: int = 0

    @property
    def ready(self) -> bool:
        return self.hi > self.lo


def _family(ch) -> str:
    """Каналы одной величины. Без единицы судим по началу имени: «U вход» и «U выход» вместе."""
    return 'u:' + ch.unit if ch.unit else 'n:' + (re.match(r'[^\W\d_]*', ch.name)[0] or ch.name)


def build_lanes(channels, mode: str, old: dict) -> list[Lane]:
    """mode: unit — вместе каналы с одной единицей, each — каждый отдельно, one — все на одной шкале,
    over — все на одном поле, у каждого своя шкала."""
    groups: dict = {}
    for i, ch in enumerate(channels):
        if ch.visible:
            key = {'unit': _family(ch), 'one': 'one'}.get(mode) or f'{mode[0]}:{ch.key or i}'
            groups.setdefault(key, []).append(i)
    lanes = []
    for key, cols in groups.items():
        units = {channels[i].unit for i in cols}
        lane = old.get(key) or Lane(key, ())
        lane.cols, lane.unit = tuple(cols), units.pop() if len(units) == 1 else ''
        lanes.append(lane)
    return lanes


class PlotView(QWidget):
    viewChanged = Signal()             # сдвиг или масштаб
    spanChanged = Signal()             # выросла запись
    selectionChanged = Signal()
    cursorMoved = Signal(object)       # время под указателем или None
    channelPicked = Signal(int)
    menuRequested = Signal(QPoint, object, object)     # место на экране, время, дорожка (если над осью)
    markClicked = Signal(object, QPoint)
    markMoved = Signal(object, float)
    layoutChanged = Signal()           # сменилась ширина оси величин

    def __init__(self, fetcher, parent=None):
        super().__init__(parent)
        self._fetcher = fetcher
        fetcher.ready.connect(self._on_ready)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._scroll = QScrollBar(Qt.Orientation.Vertical, self)
        self._scroll.setCursor(Qt.CursorShape.ArrowCursor)
        self._scroll.valueChanged.connect(self._on_scroll)
        self._scroll.hide()

        self._rec: Recording | None = None
        self._marks: list = []
        self._lanes: list[Lane] = []
        self._scales: dict = {}        # дорожки, которые уже были: шкала и высота помнятся
        self._mode = 'unit'
        self._smooth = 0.0
        self._rms = False
        self._clock = False
        self.legend = False            # подписи каналов на единственной дорожке
        self.current = -1              # выбранный канал

        self._t0, self._w = 0.0, 10.0
        self._follow = False           # окно едет за концом записи
        self._whole = False            # видна вся растущая запись
        self._span = (0.0, 0.0)
        self._back: list = []
        self._ahead: list = []
        self._last_change = 0.0
        self._anim = None

        self._axis_w = 60
        self._pic: render.Picture | None = None
        self._specs: dict = {}
        self._scene: QPixmap | None = None
        self._stamps: list = []        # места подписей времени
        self._fit = True
        self._asked = 0.0
        self._cost = 0.02

        self._sel: tuple | None = None
        self._mouse: QPointF | None = None
        self._drag = None

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(12)
        self._anim_timer.timeout.connect(self._animate)
        theme.changed.connect(self._restyle)

    # ------------------------------------------------------------------
    # Запись и вид
    # ------------------------------------------------------------------

    @property
    def recording(self) -> Recording | None:
        return self._rec

    def set_recording(self, rec: Recording | None, width: float = 0.0):
        """width > 0 — следить за концом записи окном такой ширины, иначе показать всю запись."""
        self._fetcher.forget('plot')
        self._rec, self._pic, self._sel = rec, None, None
        self._back, self._ahead, self._anim = [], [], None
        self._scales = {}
        self._lanes = []
        self._drag = None
        self.current = -1
        self._span = rec.span() if rec else (0.0, 0.0)
        self._marks = rec.marks if rec else []
        a, b = self._span
        self._follow = width > 0
        self._whole = rec is not None and rec.live and not self._follow
        self._w = width or max(b - a, 1e-3)
        self._t0 = max(a, b - self._w) if self._follow else a
        self._fit = True
        self.refresh_channels()
        self.viewChanged.emit()
        self.selectionChanged.emit()

    def refresh_channels(self):
        """Сменились видимость, единицы, калибровка или цвета каналов."""
        if self._rec is None:
            self._lanes = []
        else:
            self._lanes = build_lanes(self._rec.channels, self._mode, self._scales)
            self._scales.update({lane.key: lane for lane in self._lanes})
        self._arrange()
        self._ask()

    def redraw(self):
        """Вид прежний, а данные могли измениться."""
        self._ask()

    def set_mode(self, mode: str):
        self._mode = mode
        self._fit = True
        self.refresh_channels()

    def set_smooth(self, width: float, rms: bool):
        self._smooth, self._rms, self._fit = width, rms, True
        self._ask()

    def set_clock(self, clock: bool):
        self._clock = clock
        self._refresh()

    def set_current(self, col: int):
        if col != self.current:
            self.current = col
            self._ask()
            self._refresh()

    @property
    def view(self) -> tuple[float, float]:
        return self._t0, self._t0 + self._w

    @property
    def follow(self) -> bool:
        return self._follow

    @property
    def whole(self) -> bool:
        """Растущая запись видна целиком."""
        return self._whole

    @property
    def span(self) -> tuple[float, float]:
        return self._span

    @property
    def axis_width(self) -> int:
        return self._axis_w

    @property
    def field_width(self) -> int:
        return self._field().width()

    @property
    def selection(self) -> tuple | None:
        return self._sel

    @property
    def cursor_time(self) -> float | None:
        if self._mouse is None or self._rec is None or not self._field().contains(self._mouse.toPoint()):
            return None
        return self._time(self._mouse.x())

    @property
    def lanes(self) -> list[Lane]:
        return self._lanes

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def smooth(self) -> tuple[float, bool]:
        return self._smooth, self._rms

    def values(self, t: float) -> np.ndarray:
        """Сглаженные значения каналов, как на графике; скрытые — NaN."""
        out = np.full(len(self._rec.channels), np.nan)
        for lane in self._lanes:
            for col in lane.cols:
                v = self._value(col, t)
                if v is not None:
                    out[col] = (v[0] + v[1]) / 2
        return out

    def place_of(self, t: float) -> QPoint:
        """Точка экрана над моментом t, у верхнего края графика."""
        field = self._field()
        return self.mapToGlobal(QPoint(round(min(max(self._x(t), field.left()), field.right())), field.top()))

    def tick(self):
        """Запись растёт: сдвинуть окно за её концом или дорисовать хвост."""
        if self._rec is None:
            return
        if sum(len(p.marks) for p in self._rec.parts) != len(self._marks):
            self.refresh_marks()
        span = self._rec.span()
        if span == self._span:
            return
        if self._whole and span[1] > self._t0 + self._w and self._drag is None and self._anim is None:
            # Растёт ступенями: при постоянной смене масштаба кривая бы рябила.
            self._span = span
            self._set_view(span[0], max((span[1] - span[0]) * 1.05, 1e-3))
            self.spanChanged.emit()
            return
        seen = self._span[1] <= self._t0 + self._w
        now = time.perf_counter()
        if (self._follow or seen) and self.isVisible() and self._drag is None and self._anim is None:
            # Чаще, чем меняется картинка, рисовать незачем; рисование занимает не больше трети времени.
            if now - self._asked < max(0.03, 3 * self._cost, min(1.0, self._w / max(1, self.field_width))):
                return
            self._span = span
            self._ask()
        self._span = span
        self.spanChanged.emit()

    # ------------------------------------------------------------------
    # Навигация
    # ------------------------------------------------------------------

    def _limits(self, w: float) -> tuple[float, float]:
        """Самое шире и уже окно."""
        a, b = self._span
        dt = self._pic.win.dt if self._pic and self._pic.win.dt else 1e-6
        live = self._rec.live
        return max(8 * dt, 1e-7), max((b - a) * 1.02, w if live else 0.0, 60.0 if live else 1e-3)

    def _place(self, t0: float, w: float) -> tuple[float, float]:
        """Удержать окно на записи, с небольшим выходом за края."""
        a, b = self._span
        least, most = self._limits(w)
        if not least <= w <= most:
            w2 = min(max(w, least), most)
            t0 += (w - w2) / 2
            w = w2
        if self._follow:
            return max(a, b - w), w
        if w >= b - a:
            return a if self._rec.live else a - (w - (b - a)) / 2, w
        slack = 0.04 * w
        return min(max(t0, a - slack), b + slack - w), w

    def _set_view(self, t0: float, w: float, follow: bool | None = None):
        if follow is not None:
            self._follow = follow
        self._t0, self._w = self._place(t0, w)
        self._ask()
        self._refresh()
        self.viewChanged.emit()

    def _state(self):
        return self._t0, self._w, self._follow

    def _remember(self, series: bool = False):
        """Запомнить вид для возврата. Серия мелких сдвигов подряд — один шаг."""
        now = time.monotonic()
        self._whole = False
        if not series or now - self._last_change > 0.8:
            if not self._back or self._back[-1] != self._state():
                self._back = [*self._back[-99:], self._state()]
            self._ahead = []
        self._last_change = now

    def go(self, t0: float, t1: float, follow: bool = False, remember: bool = True):
        """Перейти к участку с короткой анимацией, чтобы было видно, откуда и куда."""
        if self._rec is None:
            return
        if remember:
            self._remember()
        self._follow, self._whole = follow, False
        w = max(t1 - t0, 1e-9)
        target = self._place(t0, w)
        if not self.isVisible() or follow:
            self._anim = None
            self._set_view(*target)
            return
        self._anim = (time.perf_counter(), (self._t0, self._w), target)
        self._anim_timer.start()

    def _animate(self):
        if self._anim is None:
            self._anim_timer.stop()
            return
        began, (t0, w0), (t1, w1) = self._anim
        k = min(1.0, (time.perf_counter() - began) / 0.18)
        e = 1 - (1 - k) ** 3
        if k >= 1:
            self._anim = None
            self._anim_timer.stop()
            self._set_view(t1, w1)
            return
        w = math.exp(math.log(w0) + (math.log(w1) - math.log(w0)) * e)
        # Неподвижная точка перехода вместо середины: масштаб и сдвиг идут по прямой.
        s = (w - w0) / (w1 - w0) if abs(w1 - w0) > 1e-9 * w0 else e
        self._t0, self._w = t0 + (t1 - t0) * s, w
        self._ask()
        self._refresh()
        self.viewChanged.emit()

    def back(self):
        if self._back:
            self._ahead.append(self._state())
            t0, w, follow = self._back.pop()
            self.go(t0, t0 + w, follow, remember=False)

    def ahead(self):
        if self._ahead:
            self._back.append(self._state())
            t0, w, follow = self._ahead.pop()
            self.go(t0, t0 + w, follow, remember=False)

    @property
    def can_back(self) -> bool:
        return bool(self._back)

    @property
    def can_ahead(self) -> bool:
        return bool(self._ahead)

    def show_all(self):
        """Вся запись; пока она идёт, окно растёт вместе с ней."""
        a, b = self._span
        self.go(a, b)
        self._whole = self._rec is not None and self._rec.live
        self.viewChanged.emit()

    def set_width(self, w: float):
        """Ширина окна; середина или конец остаётся на месте."""
        self._remember()
        if self._anim:                 # переход ещё не закончился: считать от его цели
            self._t0, self._w = self._anim[2]
            self._anim = None
        t = self._t0 + self._w / 2
        self._set_view(t - w / 2, w)

    def zoom(self, k: float, at: float | None = None):
        """k < 1 — приблизить. Время at остаётся под указателем."""
        if self._rec is None:
            return
        self._anim = None
        self._remember(series=True)
        t = self._t0 + self._w / 2 if at is None else at
        least, most = self._limits(self._w)
        w = min(max(self._w * k, least), max(most, self._w if k < 1 else most))
        self._set_view(t - (t - self._t0) * (w / self._w), w)

    def pan(self, share: float):
        """Сдвиг на долю окна; при слежении влево — остановка на истории."""
        a, b = self._span
        if self._rec is None or (self._follow and self._w >= b - a):
            return
        self._anim = None
        self._remember(series=True)
        t0 = self._t0 + share * self._w
        self._set_view(t0, self._w, follow=share > 0 and (self._follow or self._reached(t0)))

    def _reached(self, t0: float) -> bool:
        """Окно догнало конец растущей записи: дальше следить за ним."""
        return self._rec.live and t0 + self._w >= self._span[1]

    def stop_follow(self):
        """Запись закончилась, вид остаётся на месте."""
        self._follow = False
        if self._whole:
            self._whole = False
            a, b = self._span = self._rec.span()
            self._set_view(a, max(b - a, 1e-3))
        self._ask()

    def to_start(self):
        a, _ = self._span
        self.go(a, a + self._w)

    def to_end(self):
        """К концу записи; пока она идёт — следить за ним."""
        _, b = self._span
        self.go(b - self._w, b, follow=bool(self._rec and self._rec.live))

    def go_to(self, t: float):
        """Показать момент посередине, масштаб прежний."""
        self.go(t - self._w / 2, t + self._w / 2)

    def begin_look(self):
        self._anim = None
        self._remember()

    def look(self, t0: float, w: float):
        """Показать участок сразу: рамку обзора тянут мышью."""
        self._set_view(t0, w, follow=False)

    def end_look(self):
        if self._reached(self._t0):
            self._set_view(self._t0, self._w, follow=True)

    # -- величины ---------------------------------------------------------

    def fit_y(self):
        """Все шкалы — автоматически и по данным на экране."""
        for lane in self._lanes:
            lane.auto = True
        self._fit = True
        self._ask()

    def set_scale(self, lane: Lane, lo: float, hi: float):
        if hi > lo and math.isfinite(hi - lo):
            lane.lo, lane.hi, lane.auto = lo, hi, False
            self._ask()
            self._refresh()

    def set_auto(self, lane: Lane):
        lane.auto = True
        self._fit = True
        self._ask()

    def shift_y(self, share: float):
        """Сдвиг шкалы дорожки под указателем (или дорожки выбранного канала)."""
        lane = self._lane_at(self._mouse.y() if self._mouse else -1) or self._current_lane()
        if lane and lane.ready:
            d = share * (lane.hi - lane.lo)
            self.set_scale(lane, lane.lo + d, lane.hi + d)

    # -- выделение ----------------------------------------------------------

    def select(self, a: float, b: float):
        self._sel = (min(a, b), max(a, b))
        self.update()
        self.selectionChanged.emit()

    def clear_selection(self):
        if self._sel is not None:
            self._sel = None
            self.update()
            self.selectionChanged.emit()

    def expand_selection(self):
        if self._sel and self._sel[1] > self._sel[0]:
            a, b = self._sel
            self.go(a, b)

    def refresh_marks(self):
        self._marks = self._rec.marks if self._rec else []
        self._arrange()
        self._ask()

    # ------------------------------------------------------------------
    # Раскладка
    # ------------------------------------------------------------------

    def _bottom(self) -> int:
        return QFontMetrics(theme.font()).height() + theme.px(12)

    def _strip(self) -> int:
        """Высота полосы с флажками меток."""
        return QFontMetrics(theme.font(0.92)).height() + theme.px(6) if self._marks else 0

    def _field(self) -> QRect:
        """Поле кривых без осей."""
        top = theme.px(6) + self._strip()
        right = self._scroll.width() if self._scroll.isVisibleTo(self) else theme.px(10)
        return QRect(self._axis_w, top, max(40, self.width() - self._axis_w - right),
                     max(40, self.height() - top - self._bottom()))

    def _arrange(self):
        """Высоты дорожек по весам. Если не помещаются — прокрутка."""
        if not self._lanes:
            self._scroll.hide()
            self._refresh()
            return
        over = self._mode == 'over'
        lanes = self._lanes[:1] if over else self._lanes
        n = len(lanes)
        gap = theme.px(GAP)
        field = self._field()
        least = theme.px(LEAST)
        need = n * least + (n - 1) * gap
        self._scroll.setVisible(need > field.height())
        field = self._field()
        room = max(need, field.height()) - (n - 1) * gap
        total = sum(lane.weight for lane in lanes)
        spare = room - n * least
        self._scroll.setGeometry(self.width() - theme.px(13), field.top(), theme.px(13), field.height())
        self._scroll.setRange(0, max(0, need - field.height()))
        self._scroll.setPageStep(field.height())
        self._scroll.setSingleStep(least)
        y = 0
        for i, lane in enumerate(lanes):
            lane.h = room - y if i == n - 1 and not i else round(least + spare * lane.weight / total)
            lane.y = field.top() + y + i * gap - self._scroll.value()
            y += lane.h
        if over:
            for lane in self._lanes:
                lane.y, lane.h = lanes[0].y, lanes[0].h
        self._refresh()

    def _seen_lanes(self) -> list[Lane]:
        field = self._field()
        return [lane for lane in self._lanes if lane.y + lane.h > field.top() and lane.y < field.bottom()]

    def _lane_at(self, y: float) -> Lane | None:
        if self._mode == 'over':
            return self._current_lane()
        return next((lane for lane in self._lanes if lane.y <= y < lane.y + lane.h), None)

    def _current_lane(self) -> Lane | None:
        """Дорожка выбранного канала; если не выбран — первая."""
        return next((lane for lane in self._lanes if self.current in lane.cols), self._lanes[0] if self._lanes else None)

    def _x(self, t: float) -> float:
        field = self._field()
        return field.left() + (t - self._t0) / self._w * field.width()

    def _time(self, x: float) -> float:
        field = self._field()
        return self._t0 + (x - field.left()) / field.width() * self._w

    def _y(self, lane: Lane, v: float) -> float:
        return lane.y + (lane.hi - v) / (lane.hi - lane.lo) * lane.h

    def resizeEvent(self, _):
        self._arrange()
        self._ask()
        self.layoutChanged.emit()

    def showEvent(self, _):
        self._ask()

    def _on_scroll(self):
        self._arrange()
        self._ask()

    def _restyle(self):
        self._arrange()
        self._ask()

    def _refresh(self):
        self._scene = None
        self.update()

    # ------------------------------------------------------------------
    # Запрос и приём картинки
    # ------------------------------------------------------------------

    def _ask(self):
        rec = self._rec
        lanes = self._seen_lanes()
        if rec is None or not lanes or self.width() < 50:
            return
        dpr = self.devicePixelRatioF()
        field = self._field()
        n = max(1, round(field.width() * dpr))
        a, b = self._span
        t0 = max(a, b - self._w) if self._follow and self._anim is None else self._t0
        step = self._w / n
        side = 0 if self._follow else n // 2     # запас по краям, чтобы сдвиг сразу показывал данные
        top = lanes[0].y
        if self._mode == 'over':
            # Первый канал поверх следующих, выбранный поверх всех.
            lanes = sorted(lanes[::-1], key=lambda lane: self.current in lane.cols)
        head = QFontMetrics(theme.font()).height() + theme.px(5) if self._named() else 0
        specs = [render.LaneSpec(lane.key, lane.cols, round((lane.y - top) * dpr), round(lane.h * dpr),
                                 lane.lo, lane.hi, lane.auto, min(0.4, head / lane.h)) for lane in lanes]
        frame = render.Frame(
            rec, math.floor(t0 / step) - side, n + 2 * side + 1, max(s.y + s.h for s in specs), step, t0, t0 + self._w,
            specs, np.array([c.a for c in rec.channels]), np.array([c.b for c in rec.channels]),
            [theme.channel(c.color, i).rgb() & 0xffffff for i, c in enumerate(rec.channels)],
            self._smooth, self._rms, self._fit, dpr, self.current)
        self._asked = time.perf_counter()
        self._fetcher.ask('plot', partial(_timed, frame), rec)

    def _on_ready(self, kind: str, tag, result):
        if kind != 'plot' or tag is not self._rec or result is None:
            return
        pic, cost = result
        self._cost += 0.3 * (cost - self._cost)
        self._pic = pic
        self._specs = {s.key: s for s in pic.frame.lanes}
        if pic.frame.fit:
            self._fit = False
        for lane in self._lanes:
            if lane.auto and lane.key in pic.ranges:
                lane.lo, lane.hi = pic.ranges[lane.key]
        if self._follow and self._anim is None:
            a, b = self._span
            self._t0 = pic.frame.v0 if abs(pic.frame.v1 - pic.frame.v0 - self._w) < 1e-9 * self._w \
                else max(a, b - self._w)
            self.viewChanged.emit()
        self._measure_axis()
        self._refresh()

    def _measure_axis(self):
        """Ширина оси величин. Меняется ступенями, чтобы поле не дёргалось при живой записи."""
        fm = QFontMetrics(theme.font())
        # Слева от полосы обзора стоит длительность записи, ей нужно то же место.
        need = max(theme.px(44), fm.horizontalAdvance(timefmt.fmt_time(self._span[1] - self._span[0], 1)) + theme.px(12))
        for lane in [self._current_lane()] if self._mode == 'over' else self._seen_lanes():
            for _, text in self._value_ticks(lane):
                need = max(need, fm.horizontalAdvance(text) + theme.px(16))
        need = math.ceil(need / theme.px(8)) * theme.px(8)
        if need > self._axis_w or need < self._axis_w - 3 * theme.px(8):
            self._axis_w = need
            self._arrange()
            self._ask()
            self.layoutChanged.emit()

    # ------------------------------------------------------------------
    # Деления осей
    # ------------------------------------------------------------------

    def _value_ticks(self, lane: Lane) -> list[tuple[float, str]]:
        if not lane.ready or not lane.h:
            return []
        fm = QFontMetrics(theme.font())
        # Подписи не слипаются, делений на дорожке не больше девяти, а на низкой — хотя бы три, если влезают.
        line, room = fm.height() / lane.h, lane.hi - lane.lo
        step = timefmt.nice_step(room * max(1.15 * line, min(1.9 * line, 0.28), 0.11))
        if len(timefmt.ticks(lane.lo, lane.hi, step)) < 3:
            step = timefmt.nice_step(room * max(1.4 * line, 0.11))
        out = [(v, timefmt.fmt_tick(v, step)) for v in timefmt.ticks(lane.lo, lane.hi, step)]
        # Единица — только у верхнего видимого деления.
        if out and lane.unit:
            half = fm.height() / 2
            top = [i for i, (v, _) in enumerate(out) if self._y(lane, v) - half >= lane.y - theme.px(GAP) // 2]
            i = top[-1] if top else len(out) - 1
            out[i] = (out[i][0], f'{out[i][1]} {lane.unit}')
        return out

    def _time_ticks(self) -> tuple[list[float], float, bool]:
        field = self._field()
        fm = QFontMetrics(theme.font())
        t1 = self._t0 + self._w
        hours = max(abs(self._t0), abs(t1)) >= 3600
        step = timefmt.nice_time_step(self._w / 12)
        for _ in range(12):
            label = self._moment(t1, step, hours)
            if fm.horizontalAdvance(label) * 1.45 <= step / self._w * field.width():
                break
            step = timefmt.nice_time_step(step * 1.01)
        if self._clock and step >= 60:
            return timefmt.day_ticks(self._rec.start, self._t0, t1, step), step, hours
        shift = 0.0
        if self._clock:
            shift = self._rec.start % 60
        return [t - shift for t in timefmt.ticks(self._t0 + shift, t1 + shift, step)], step, hours

    def _moment(self, t: float, step: float, hours: bool = False) -> str:
        if self._clock and self._rec:
            return timefmt.fmt_clock(self._rec.start + t, step)
        return timefmt.fmt_time(t, step, hours)

    def moment(self, t: float, step: float = 0.0) -> str:
        """Время для подписи; без step — с точностью до пикселя экрана."""
        return self._moment(t, step or min(1.0, timefmt.nice_step(self._w / max(1, self.field_width))),
                            max(map(abs, self._span)) >= 3600)

    # ------------------------------------------------------------------
    # Рисование
    # ------------------------------------------------------------------

    def paintEvent(self, _):
        dpr = self.devicePixelRatioF()
        if self._scene is None or self._scene.size() != self.size() * dpr:
            self._scene = QPixmap(self.size() * dpr)
            self._scene.setDevicePixelRatio(dpr)
            p = QPainter(self._scene)
            self._paint_scene(p)
            p.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._scene)
        if self._rec is not None:
            self._paint_selection(p)
            self._paint_cursor(p)
        p.end()

    def image(self, scale: float = 1.0) -> QImage:
        """Картинка графика без курсора — для буфера обмена и файла."""
        img = QImage(self.size() * self.devicePixelRatioF() * scale, QImage.Format.Format_RGB32)
        img.setDevicePixelRatio(self.devicePixelRatioF() * scale)
        p = QPainter(img)
        self._paint_scene(p)
        self._paint_selection(p)
        p.end()
        return img

    def _paint_scene(self, p: QPainter):
        c = theme.c
        field = self._field()
        p.fillRect(self.rect(), QColor(c.page))
        p.setFont(theme.font())
        if self._rec is None:
            return
        fm = QFontMetrics(theme.font())
        over = self._mode == 'over'
        lanes = self._seen_lanes()
        rows = [self._current_lane()] if over and lanes else lanes
        clip = field.adjusted(0, 0, 1, 1)
        times, step, hours = self._time_ticks()

        p.setClipRect(QRect(0, field.top() - theme.px(4), self.width(), field.height() + theme.px(8)))
        for lane in rows:
            r = QRect(field.left(), lane.y, field.width(), lane.h)
            p.fillRect(r, QColor(c.surface))
            p.setPen(QColor(c.grid))
            for t in times:
                x = round(self._x(t))
                p.drawLine(x, r.top(), x, r.bottom())
            for v, text in self._value_ticks(lane):
                y = round(self._y(lane, v))
                p.setPen(QColor(c.grid))
                p.drawLine(r.left(), y, r.right(), y)
                box = QRect(0, y - fm.height() // 2, field.left() - theme.px(8), fm.height())
                if box.top() >= r.top() - theme.px(GAP) // 2 and box.bottom() <= r.bottom() + theme.px(GAP) // 2:
                    p.setPen(QColor(c.dim if lane.auto else c.text))
                    p.drawText(box, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        p.setClipRect(clip)
        self._paint_gaps(p, rows)
        self._paint_curves(p, lanes, field)
        p.setClipRect(clip)
        for lane in rows:
            self._paint_legend(p, lane, over)
        p.setClipping(False)
        if self._scroll.isVisibleTo(self):
            p.fillRect(0, field.bottom() + 1, self.width(), self.height(), QColor(c.page))
            p.fillRect(0, 0, self.width(), field.top(), QColor(c.page))
        self._paint_marks(p, field)

        # Ось времени
        y = field.bottom() + 1
        p.setPen(QColor(c.axis))
        p.drawLine(field.left(), y, field.right(), y)
        self._stamps = []
        for t in times:
            x = round(self._x(t))
            if not field.left() <= x <= field.right():
                continue
            text = self._moment(t, step, hours)
            w = fm.horizontalAdvance(text)
            p.setPen(QColor(c.axis))
            p.drawLine(x, y, x, y + theme.px(4))
            left = min(max(x - w / 2, 2), self.width() - w - 2)
            p.setPen(QColor(c.dim))
            p.drawText(QPointF(left, y + theme.px(6) + fm.ascent()), text)
            self._stamps.append(QRectF(left - 1, y + theme.px(5), w + 2, fm.height() + 2))
        if self._clock:
            p.drawText(QRect(0, y + theme.px(6), field.left() - theme.px(10), fm.height()),
                       Qt.AlignmentFlag.AlignLeft, ' ' + timefmt.fmt_date(self._rec.start + self._t0, year=False))

    def _paint_curves(self, p, lanes, field):
        pic = self._pic
        if pic is None:
            return
        f = pic.frame
        dpr = self.devicePixelRatioF()
        step = self._w / max(1, round(field.width() * dpr))
        same = abs(f.step / step - 1) < 1e-9
        if same:
            x, w = field.left() + round((f.t0 - self._t0) / step) / dpr, f.width / dpr
        else:
            x, w = self._x(f.t0), f.step * f.width / self._w * field.width()
        # Прежняя картинка в новом масштабе: без сглаживания из неё выпадали бы тонкие столбцы.
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, not same)
        for lane in lanes[:1] if self._mode == 'over' else lanes:
            spec, scale = self._specs.get(lane.key), pic.ranges.get(lane.key)
            if spec is None or not lane.ready or not scale or not scale[1] > scale[0]:
                continue
            k = lane.h / (lane.hi - lane.lo)
            y, h = lane.y + (lane.hi - scale[1]) * k, (scale[1] - scale[0]) * k
            if abs(h - lane.h) < 0.01 and abs(y - lane.y) < 0.01 and abs(spec.h / dpr - lane.h) < 0.6 \
                    or self._mode == 'over':
                y, h = lane.y, spec.h / dpr
            p.setClipRect(QRect(field.left(), lane.y, field.width(), lane.h) & field)
            p.drawImage(QRectF(x, y, w, h), pic.image, QRectF(0, spec.y, f.width, spec.h))

    def _named(self) -> bool:
        """Нужны ли подписи каналов на дорожках: у единственного канала имя видно в списке."""
        return self.legend or len(self._lanes) > 1 or any(len(lane.cols) > 1 for lane in self._lanes)

    def _paint_legend(self, p, lane: Lane, over: bool):
        if not self._named():
            return
        fm = QFontMetrics(theme.font())
        field = self._field()
        cols = [self.current] if over and self.current in lane.cols else list(lane.cols)
        pad, dash = theme.px(8), theme.px(12)
        x, y = field.left() + pad, lane.y + theme.px(4)
        room = field.width() * 0.7
        shown = []
        for i, c in enumerate(cols):
            name = self._rec.channels[c].name
            w = dash + theme.px(5) + fm.horizontalAdvance(name) + theme.px(14)
            if x + w > field.left() + room and shown:
                shown.append((x, -1, f'+{len(cols) - i}'))
                x += fm.horizontalAdvance(f'+{len(cols) - i}') + pad
                break
            shown.append((x, c, name))
            x += w
        p.fillRect(QRectF(field.left() + pad / 2, y, x - field.left() - pad, fm.height()), alpha(theme.c.surface, 0.8))
        for x, c, name in shown:
            if c >= 0:
                p.fillRect(QRectF(x, y + fm.height() / 2 - theme.px(1.5), dash, theme.px(3)),
                           theme.channel(self._rec.channels[c].color, c))
                x += dash + theme.px(5)
            p.setPen(QColor(theme.c.text))
            p.drawText(QPointF(x, y + fm.ascent()), name)

    def _paint_gaps(self, p, lanes):
        """Нет связи: серая полоса; узкая видна жёлтой чертой сверху."""
        t1 = self._t0 + self._w
        for g in self._rec.gaps:
            if g.t1 < self._t0 or g.t0 > t1:
                continue
            a, b = self._x(g.t0), self._x(g.t1)
            for lane in lanes:
                p.fillRect(QRectF(a, lane.y, max(b - a, 1), lane.h), QColor(theme.c.hover))
            if b - a < 12:
                p.fillRect(QRectF((a + b) / 2 - theme.px(2), lanes[0].y, theme.px(4), theme.px(7)), QColor(theme.c.warn))

    def _mark_boxes(self, field) -> list:
        """Флажки меток над графиком: (метка, x, прямоугольник, текст). Тесно стоящие укорачиваются."""
        fm = QFontMetrics(theme.font(0.92))
        t1 = self._t0 + self._w
        seen = [(m, self._x(m.t)) for m in self._marks if self._t0 <= m.t <= t1]
        h, short, pad = self._strip() - theme.px(3), theme.px(9), theme.px(12)
        out, busy = [], 0.0
        for i, (m, x) in enumerate(seen):
            room = (seen[i + 1][1] if i + 1 < len(seen) else field.right() + 1) - x - 2
            text = m.text.splitlines()[0] if m.text else ''
            w = fm.horizontalAdvance(text) + pad if text else short
            left = x
            if w > room and x - busy > w:
                left = x - w                 # у правого края флажок смотрит влево
            elif w > room:
                w = room if text and room > theme.px(40) else min(short, max(3.0, room))
                text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(w - pad)) if w > short else ''
            busy = max(busy, left + w)
            out.append((m, x, QRectF(left, field.top() - h - theme.px(2), w, h), text))
        return out

    def _paint_marks(self, p, field):
        c = theme.c
        p.setFont(theme.font(0.92))
        for _, x, box, text in self._mark_boxes(field):
            p.setPen(QPen(QColor(c.accent), 1))
            p.drawLine(QPointF(x, box.top()), QPointF(x, field.bottom()))
            p.fillRect(box, QColor(c.accent))
            p.setPen(QColor(c.on_accent))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.setFont(theme.font())

    def _sel_tag(self) -> tuple[QRectF, str] | None:
        """Ярлык длительности над выделением; за него выделение двигается."""
        if self._sel is None:
            return None
        field = self._field()
        a, b = (min(max(self._x(t), field.left()), field.right()) for t in self._sel)
        dt = self._sel[1] - self._sel[0]
        if dt <= 0 or b <= a:
            return None
        text = timefmt.fmt_span(dt)
        if dt < 60:
            text += f' · {timefmt.fmt_rate(1 / dt)}'
        fm = QFontMetrics(theme.font())
        w, h = fm.horizontalAdvance(text) + theme.px(14), fm.height() + theme.px(4)
        x = min(max((a + b) / 2 - w / 2, field.left()), field.right() - w)
        return QRectF(x, field.bottom() - h - theme.px(4), w, h), text

    def _paint_selection(self, p: QPainter):
        if self._sel is None:
            return
        c = theme.c
        field = self._field()
        a, b = (self._x(t) for t in self._sel)
        if b < field.left() or a > field.right():
            return
        p.setClipRect(field)
        p.fillRect(QRectF(a, field.top(), b - a, field.height()), alpha(c.accent, 0.16 if theme.dark else 0.11))
        p.setPen(QPen(QColor(c.accent), 1))
        for x in (a, b):
            p.drawLine(QPointF(x, field.top()), QPointF(x, field.bottom()))
        tag = self._sel_tag()
        if tag:
            box, text = tag
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c.accent))
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.drawRoundedRect(box, theme.px(4), theme.px(4))
            p.setPen(QColor(c.on_accent))
            p.setFont(theme.font())
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.setClipping(False)

    def _value(self, col: int, t: float) -> tuple[float, float, float] | None:
        """Нарисованные низ и верх канала возле момента t и место на экране."""
        pic = self._pic
        if pic is None or col not in pic.win.cols or not pic.win.t.size:
            return None
        win, f = pic.win, pic.frame
        i = int(np.searchsorted(win.t, t))
        i = min((j for j in (i - 1, i) if 0 <= j < win.t.size), key=lambda j: abs(win.t[j] - t))
        if abs(win.t[i] - t) > max(4.5 * win.dt, 2 * win.step):
            return None
        k = win.cols.index(col)
        a, b = f.a[col], f.b[col]
        x = self._x(t if win.step else win.t[i])
        if win.avg is not None:
            m = float(win.avg[k, i])
            y = math.sqrt(max(0.0, a * a * float(win.sq[k, i]) + 2 * a * b * m + b * b)) \
                if f.rms and win.sq is not None else a * m + b
            return (y, y, x) if math.isfinite(y) else None
        p, q = a * float(win.mn[k, i]) + b, a * float(win.mx[k, i]) + b
        return (min(p, q), max(p, q), x) if math.isfinite(p) and math.isfinite(q) else None

    def _nearest(self, pos: QPointF) -> tuple | None:
        """Ближайшая к указателю кривая: канал, дорожка, значения, расстояние."""
        t = self._time(pos.x())
        lanes = self._lanes if self._mode == 'over' else [self._lane_at(pos.y())]
        best = None
        for lane in lanes:
            if lane is None or not lane.ready:
                continue
            for c in lane.cols:
                v = self._value(c, t)
                if v is None:
                    continue
                top, bot = self._y(lane, v[1]), self._y(lane, v[0])
                d = 0.0 if top <= pos.y() <= bot else min(abs(pos.y() - top), abs(pos.y() - bot))
                if best is None or d < best[3] or (d == best[3] and c == self.current):
                    best = (c, lane, v, d)
        return best

    def _paint_cursor(self, p: QPainter):
        t = self.cursor_time
        if t is None or (self._drag and self._drag['kind'] == 'pan'):
            return
        c = theme.c
        field = self._field()
        x = self._mouse.x()
        fm = QFontMetrics(theme.font())
        p.setFont(theme.font())
        p.setPen(QPen(QColor(c.dim), 1))
        p.drawLine(QPointF(x, field.top()), QPointF(x, field.bottom()))
        text = self.moment(t)
        w = fm.horizontalAdvance(text) + theme.px(12)
        box = QRectF(min(max(x - w / 2, 0), self.width() - w), field.bottom() + theme.px(3), w, fm.height() + theme.px(4))
        for stamp in self._stamps:
            if stamp.intersects(box):
                p.fillRect(stamp, QColor(c.page))
        p.fillRect(box, QColor(c.text))
        p.setPen(QColor(c.surface))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setClipRect(field)
        for lane in self._seen_lanes():
            if not lane.ready or len(lane.cols) > 12:
                continue
            for col in lane.cols:
                v = self._value(col, t)
                if v is None or (v[1] - v[0]) / (lane.hi - lane.lo) * lane.h > theme.px(8):
                    continue
                p.setPen(QPen(QColor(c.surface), 2))
                p.setBrush(theme.channel(self._rec.channels[col].color, col))
                p.drawEllipse(QPointF(v[2], self._y(lane, (v[0] + v[1]) / 2)), theme.px(4.5), theme.px(4.5))
        near = self._nearest(self._mouse) if self._drag is None else None
        if near:
            col, lane, v, _ = near
            ch = self._rec.channels[col]
            wide = (v[1] - v[0]) / (lane.hi - lane.lo) * lane.h > theme.px(8)
            value = f'{timefmt.fmt_num(v[0])} … {timefmt.fmt_num(v[1])}' if wide else timefmt.fmt_num((v[0] + v[1]) / 2)
            value += f' {ch.unit}' if ch.unit else ''
            name = ch.name if len(lane.cols) > 1 or self._mode == 'over' else ''
            self._paint_tip(p, field, col, value, name, fm)
        p.setClipping(False)

    def _paint_tip(self, p, field, col, value, name, fm):
        """Значение и имя ближайшей кривой возле указателя."""
        c = theme.c
        bold = theme.font(bold=True)
        w1 = QFontMetrics(bold).horizontalAdvance(value)
        w = theme.px(18) + w1 + (theme.px(8) + fm.horizontalAdvance(name) if name else 0) + theme.px(10)
        h = fm.height() + theme.px(8)
        x, y = self._mouse.x() + theme.px(14), self._mouse.y() - h - theme.px(10)
        if x + w > field.right():
            x = self._mouse.x() - w - theme.px(14)
        y = max(y, field.top() + theme.px(2))
        box = QRectF(x, y, w, h)
        p.setPen(QPen(QColor(c.axis), 1))
        p.setBrush(QColor(c.surface))
        p.drawRoundedRect(box, theme.px(5), theme.px(5))
        p.fillRect(QRectF(x + theme.px(7), y + theme.px(6), theme.px(4), h - theme.px(12)),
                   theme.channel(self._rec.channels[col].color, col))
        base = y + theme.px(4) + fm.ascent()
        p.setFont(bold)
        p.setPen(QColor(c.text))
        p.drawText(QPointF(x + theme.px(18), base), value)
        if name:
            p.setFont(theme.font())
            p.setPen(QColor(c.dim))
            p.drawText(QPointF(x + theme.px(26) + w1, base), name)

    # ------------------------------------------------------------------
    # Мышь
    # ------------------------------------------------------------------

    def _hit(self, pos: QPointF) -> tuple:
        """Что под указателем: (вид, объект)."""
        field = self._field()
        x, y = pos.x(), pos.y()
        if y > field.bottom():
            return 'time', None
        if x < field.left():
            lane = self._lane_at(y)
            return ('value', lane) if lane else ('', None)
        if self._sel:
            tag = self._sel_tag()
            if tag and tag[0].contains(pos):
                return 'sel', None
            for i in (1, 0):
                if abs(x - self._x(self._sel[i])) <= theme.px(GRIP):
                    return 'edge', i
        for m, _, box, _ in self._mark_boxes(field):
            if box.contains(pos):
                return 'mark', m
        if self._mode != 'over':
            for up, down in zip(self._lanes, self._lanes[1:]):
                if up.y + up.h - 1 <= y <= down.y + 1:
                    return 'split', (up, down)
        if self._sel and self._sel[0] < self._time(x) < self._sel[1]:
            return 'inside', None
        return 'field', None

    def mousePressEvent(self, e):
        if self._rec is None:
            return
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = e.position()
        kind, obj = self._hit(pos)
        self._anim = None
        base = {'x': pos.x(), 'y': pos.y(), 't0': self._t0, 'moved': False, 'obj': obj, 'button': e.button(), 'hit': kind}
        if e.button() in (Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
            lane = self._lane_at(pos.y())
            self._drag = {**base, 'kind': 'pan', 'lane': lane, 'scale': (lane.lo, lane.hi) if lane else None}
        elif e.button() == Qt.MouseButton.LeftButton:
            if kind == 'time':
                self._drag = {**base, 'kind': 'pan', 'lane': None}
            elif kind == 'value' and obj.ready:
                self._drag = {**base, 'kind': 'value', 'scale': (obj.lo, obj.hi)}
            elif kind in ('edge', 'sel'):
                self._drag = {**base, 'kind': kind, 'sel': self._sel}
            elif kind == 'mark':
                self._drag = {**base, 'kind': 'mark', 't': obj.t}
            elif kind == 'split':
                self._drag = {**base, 'kind': 'split', 'h': (obj[0].h, obj[1].h)}
            elif kind in ('field', 'inside'):
                self._drag = {**base, 'kind': 'select', 'from': self._snap(pos.x())}
        elif e.button() == Qt.MouseButton.BackButton:
            self.back()
        elif e.button() == Qt.MouseButton.ForwardButton:
            self.ahead()

    def _snap(self, x: float) -> float:
        """Время под указателем; когда видны отдельные отсчёты — ближайший из них."""
        t = self._time(x)
        win = self._pic.win if self._pic else None
        if win is None or win.step or not win.t.size:
            return t
        i = int(np.searchsorted(win.t, t))
        near = min((win.t[j] for j in (i - 1, i) if 0 <= j < win.t.size), key=lambda v: abs(v - t))
        return float(near) if abs(self._x(near) - x) <= theme.px(8) else t

    def mouseMoveEvent(self, e):
        pos = e.position()
        self._mouse = pos
        d = self._drag
        if d is None:
            self._hover(pos)
            return
        dx, dy = pos.x() - d['x'], pos.y() - d['y']
        if not d['moved'] and math.hypot(dx, dy) < MOVE:
            return
        field = self._field()
        if not d['moved']:
            d['moved'] = True
            if d['kind'] == 'pan':
                self._remember()
        kind = d['kind']
        if kind == 'pan':
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            lane = d.get('lane')
            if lane and not lane.auto and d['scale'][1] > d['scale'][0]:
                k = dy / lane.h * (d['scale'][1] - d['scale'][0])
                lane.lo, lane.hi = d['scale'][0] + k, d['scale'][1] + k
            self._set_view(d['t0'] - dx / field.width() * self._w, self._w, follow=False)
        elif kind == 'value':
            lane = d['obj']
            k = dy / lane.h * (d['scale'][1] - d['scale'][0])
            self.set_scale(lane, d['scale'][0] + k, d['scale'][1] + k)
        elif kind == 'select':
            self.select(d['from'], self._snap(pos.x()))
        elif kind == 'edge':
            self.select(d['sel'][1 - d['obj']], self._snap(pos.x()))
        elif kind == 'sel':
            shift = dx / field.width() * self._w
            self.select(d['sel'][0] + shift, d['sel'][1] + shift)
        elif kind == 'mark':
            d['obj'].t = d['t'] + dx / field.width() * self._w
            self._refresh()
        elif kind == 'split':
            self._resize_lanes(*d['obj'], *d['h'], dy)
        self.cursorMoved.emit(self.cursor_time)
        self.update()

    def _resize_lanes(self, up: Lane, down: Lane, h1: int, h2: int, dy: float):
        least = theme.px(LEAST)
        dy = min(max(dy, least - h1), h2 - least)
        n = len(self._lanes)
        spare = sum(lane.h for lane in self._lanes) - n * least
        if spare <= 0:
            return
        total = sum(lane.weight for lane in self._lanes)
        up.weight = max(1e-3, (h1 + dy - least) / spare * total)
        down.weight = max(1e-3, (h2 - dy - least) / spare * total)
        self._arrange()
        self._ask()

    def _hover(self, pos):
        kind, _ = self._hit(pos) if self._rec else ('', None)
        shape = {'edge': Qt.CursorShape.SizeHorCursor, 'sel': Qt.CursorShape.SizeAllCursor, 'time': Qt.CursorShape.OpenHandCursor,
                 'value': Qt.CursorShape.SizeVerCursor, 'split': Qt.CursorShape.SplitVCursor,
                 'mark': Qt.CursorShape.PointingHandCursor}.get(kind, Qt.CursorShape.CrossCursor if kind else Qt.CursorShape.ArrowCursor)
        self.setCursor(shape)
        self.cursorMoved.emit(self.cursor_time)
        self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        if d is None:
            return
        if not d['moved']:
            point = e.globalPosition().toPoint()
            if d['button'] == Qt.MouseButton.RightButton:
                lane = d['obj'] if d['hit'] == 'value' else None
                self.menuRequested.emit(point, self._time(d['x']), lane)
            elif d['kind'] == 'mark':
                self.markClicked.emit(d['obj'], point)
            elif d['kind'] == 'select':
                if d['hit'] == 'field':
                    self.clear_selection()
                near = self._nearest(e.position())
                if near and near[3] <= theme.px(12):
                    self.channelPicked.emit(near[0])
        elif d['kind'] == 'mark':
            self.markMoved.emit(d['obj'], d['obj'].t)
        elif d['kind'] == 'pan' and self._t0 > d['t0'] and self._reached(self._t0):
            self._set_view(self._t0, self._w, follow=True)
        elif d['kind'] in ('select', 'edge', 'sel'):
            self.selectionChanged.emit()
        self._hover(e.position())

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._rec is None:
            self.mousePressEvent(e)
            return
        kind, obj = self._hit(e.position())
        if kind == 'value':
            self.set_auto(obj)
        elif kind == 'time':
            self.show_all()
        elif kind == 'split':
            for lane in self._lanes:
                lane.weight = 1.0
            self._arrange()
            self._ask()
        elif kind in ('inside', 'sel'):
            self.expand_selection()
        elif kind == 'field':
            self.fit_y()

    def wheelEvent(self, e):
        if self._rec is None:
            return
        dx, dy = e.angleDelta().x() / 120, e.angleDelta().y() / 120
        pos, mods = e.position(), e.modifiers()
        field = self._field()
        if dx and abs(dx) > abs(dy):
            self.pan(-dx * 0.12)
        elif mods & Qt.KeyboardModifier.ControlModifier or pos.x() < field.left():
            lane = self._lane_at(pos.y())
            if lane and lane.ready:
                v = lane.hi - (pos.y() - lane.y) / lane.h * (lane.hi - lane.lo)
                k = 0.8 ** dy
                self.set_scale(lane, v - (v - lane.lo) * k, v + (lane.hi - v) * k)
        elif mods & Qt.KeyboardModifier.ShiftModifier:
            self.pan(-dy * 0.15)
        else:
            self.zoom(0.8 ** dy, min(max(self._time(pos.x()), self._t0), self._t0 + self._w))
        self._mouse = pos
        e.accept()

    def leaveEvent(self, _):
        self._mouse = None
        self.cursorMoved.emit(None)
        self.update()

    def keyPressEvent(self, e):
        key, fast = e.key(), bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if e.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            super().keyPressEvent(e)
        elif key == Qt.Key.Key_Left:
            self.pan(-0.5 if fast else -0.1)
        elif key == Qt.Key.Key_Right:
            self.pan(0.5 if fast else 0.1)
        elif key == Qt.Key.Key_Up:
            self.shift_y(-0.1)
        elif key == Qt.Key.Key_Down:
            self.shift_y(0.1)
        else:
            super().keyPressEvent(e)


def _timed(frame):
    began = time.perf_counter()
    return render.draw(frame), time.perf_counter() - began
