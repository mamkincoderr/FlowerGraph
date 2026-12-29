"""Обзор всей записи под графиком: первые дорожки в сжатом виде. Рамка показывает видимый участок и двигает его."""

import math
import time
from functools import partial

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from core import timefmt
from ui import render
from ui.theme import alpha, theme

HEIGHT = 58
MOST = 4                               # дорожек, больше на такой высоте не разобрать
GRIP = 6
NARROW = 10                            # меньше рамку мышью не поймать


class Overview(QWidget):
    def __init__(self, plot, fetcher, parent=None):
        super().__init__(parent)
        self._plot = plot
        self._fetcher = fetcher
        self._pic: render.Picture | None = None
        self._cost = 0.02
        self._asked = 0.0
        self._drag = None
        self._mouse = None
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        fetcher.ready.connect(self._on_ready)
        plot.viewChanged.connect(self.update)
        plot.selectionChanged.connect(self.update)
        plot.layoutChanged.connect(self.refresh)
        theme.changed.connect(self._restyle)
        self._restyle()

    def _restyle(self):
        self.setFixedHeight(theme.px(HEIGHT))
        self.refresh()

    def set_recording(self):
        self._pic = None
        self._drag = None
        self.refresh()

    def tick(self):
        """Запись растёт: перерисовать раз в секунду, а долгую — реже."""
        if time.perf_counter() - self._asked > max(1.0, 20 * self._cost):
            self.refresh()

    def _field(self) -> QRect:
        left = self._plot.axis_width
        return QRect(left, 0, max(40, self._plot.field_width), self.height() - theme.px(4))

    def refresh(self):
        rec = self._plot.recording
        self.update()
        if rec is None or not self.isVisible():
            return
        dpr = self.devicePixelRatioF()
        field = self._field()
        n, h = round(field.width() * dpr), round(field.height() * dpr)
        a, b = rec.span()
        step = max(b - a, 1e-6) / n
        if rec.live:
            # Масштаб меняется ступенями: картинка не дрожит, пока запись растёт.
            step = 1.2 ** math.ceil(math.log(step, 1.2))
        shown = self._plot.lanes[:MOST]
        each = h // max(1, len(shown))
        lanes = [render.LaneSpec(lane.key, lane.cols, i * each, each - 1) for i, lane in enumerate(shown)]
        frame = render.Frame(
            rec, math.floor(a / step), n, h, step, a, b, lanes,
            np.array([c.a for c in rec.channels]), np.array([c.b for c in rec.channels]),
            [theme.channel(c.color, i).rgb() & 0xffffff for i, c in enumerate(rec.channels)], fit=True, thick=dpr)
        self._asked = time.perf_counter()
        self._fetcher.ask('overview', partial(_timed, frame), rec)

    def _on_ready(self, kind, tag, result):
        if kind == 'overview' and tag is self._plot.recording and result is not None:
            self._pic, self._cost = result
            self.update()

    def resizeEvent(self, _):
        self.refresh()

    def showEvent(self, _):
        self.refresh()

    # -- время и место --------------------------------------------------------

    def _scale(self) -> tuple[float, float]:
        """Время левого края и секунд в пикселе."""
        field = self._field()
        if self._pic is None:
            a, b = self._plot.span
            return a, max(b - a, 1e-6) / field.width()
        f = self._pic.frame
        return f.t0, f.step * f.width / field.width()

    def _x(self, t: float) -> float:
        a, k = self._scale()
        return self._field().left() + (t - a) / k

    def _time(self, x: float) -> float:
        a, k = self._scale()
        return a + (x - self._field().left()) * k

    def _frame(self) -> tuple[float, float]:
        """Края рамки. Узкая рамка расширяется, чтобы её было видно."""
        field = self._field()
        v0, v1 = self._plot.view
        x0, x1 = self._x(v0), self._x(v1)
        least = theme.px(NARROW)
        if x1 - x0 < least:
            mid = min(max((x0 + x1) / 2, field.left() + least / 2), field.right() + 1 - least / 2)
            x0, x1 = mid - least / 2, mid + least / 2
        return max(x0, field.left()), min(x1, field.right() + 1)

    # -- рисование ------------------------------------------------------------

    def paintEvent(self, _):
        c = theme.c
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(c.page))
        rec = self._plot.recording
        if rec is None:
            return
        field = self._field()
        p.fillRect(field, QColor(c.surface))
        p.setClipRect(field)
        if self._pic is not None:
            p.drawImage(QRectF(field), self._pic.image)
        for g in rec.gaps:
            x0, x1 = self._x(g.t0), self._x(g.t1)
            p.fillRect(QRectF(x0, 0, max(x1 - x0, 1), field.height()), QColor(c.hover))
            p.fillRect(QRectF(x0, 0, max(x1 - x0, theme.px(2)), theme.px(4)), QColor(c.warn))
        sel = self._plot.selection
        if sel:
            x0, x1 = self._x(sel[0]), self._x(sel[1])
            p.fillRect(QRectF(x0, 0, max(x1 - x0, 1), field.height()), alpha(c.accent, 0.25))
        p.setPen(QPen(QColor(c.accent), 1))
        for m in rec.marks:
            x = self._x(m.t)
            p.drawLine(QPointF(x, 0), QPointF(x, field.height()))
        x0, x1 = self._frame()
        shade = alpha(c.page, 0.62)
        p.fillRect(QRectF(field.left(), 0, x0 - field.left(), field.height()), shade)
        p.fillRect(QRectF(x1, 0, field.right() + 1 - x1, field.height()), shade)
        p.setPen(QPen(QColor(c.dim), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(x0 + 0.5, 0.5, x1 - x0 - 1, field.height() - 1))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c.dim))
        grip = QRectF(0, field.height() / 2 - theme.px(8), theme.px(4), theme.px(16))
        if x1 - x0 > theme.px(NARROW) + 1:
            for x in (x0, x1 - grip.width()):
                p.drawRect(grip.translated(x, 0))
        p.setClipping(False)

        # Слева — сколько всего записано.
        fm = QFontMetrics(theme.font())
        a, b = self._plot.span
        p.setFont(theme.font())
        p.setPen(QColor(c.dim))
        p.drawText(QRect(0, 0, field.left() - theme.px(8), field.height()),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, timefmt.fmt_time(b - a, 1))
        if self._mouse is not None and self._drag is None and field.contains(self._mouse.toPoint()):
            text = self._plot.moment(self._time(self._mouse.x()), 1.0)
            w = fm.horizontalAdvance(text) + theme.px(12)
            x = min(max(self._mouse.x() - w / 2, field.left()), field.right() - w)
            box = QRectF(x, field.height() - fm.height() - theme.px(4), w, fm.height() + theme.px(4))
            p.fillRect(box, QColor(c.text))
            p.setPen(QColor(c.surface))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)

    # -- мышь -------------------------------------------------------------------

    def _hit(self, x: float) -> str:
        x0, x1 = self._frame()
        grip = theme.px(GRIP)
        if x1 - x0 > 3 * grip:
            if abs(x - x0) <= grip:
                return 'left'
            if abs(x - x1) <= grip:
                return 'right'
        return 'in' if x0 <= x <= x1 else 'out'

    def mousePressEvent(self, e):
        if self._plot.recording is None or e.button() != Qt.MouseButton.LeftButton:
            return
        x = e.position().x()
        kind = self._hit(x)
        self._plot.begin_look()
        v0, v1 = self._plot.view
        if kind == 'out':
            # Щелчок мимо рамки переносит её под указатель, дальше она тянется.
            t = self._time(x)
            self._plot.look(t - (v1 - v0) / 2, v1 - v0)
            v0, v1 = self._plot.view
            kind = 'in'
        self._drag = (kind, x, v0, v1)

    def mouseMoveEvent(self, e):
        x = e.position().x()
        self._mouse = e.position()
        if self._drag is None:
            shape = {'left': Qt.CursorShape.SizeHorCursor, 'right': Qt.CursorShape.SizeHorCursor,
                     'in': Qt.CursorShape.OpenHandCursor}.get(self._hit(x), Qt.CursorShape.PointingHandCursor)
            self.setCursor(shape)
            self.update()
            return
        kind, x0, v0, v1 = self._drag
        dt = (x - x0) * self._scale()[1]
        if kind == 'in':
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._plot.look(v0 + dt, v1 - v0)
        elif kind == 'left':
            t0 = min(v0 + dt, v1 - 1e-6)
            self._plot.look(t0, v1 - t0)
        else:
            t1 = max(v1 + dt, v0 + 1e-6)
            self._plot.look(v0, t1 - v0)

    def mouseReleaseEvent(self, _):
        if self._drag:
            self._drag = None
            self._plot.end_look()
        self.update()

    def mouseDoubleClickEvent(self, _):
        self._plot.show_all()

    def leaveEvent(self, _):
        self._mouse = None
        self.update()

    def wheelEvent(self, e):
        n = e.angleDelta().y() / 120
        if n and self._plot.recording is not None:
            self._plot.zoom(0.8 ** n)
        e.accept()


def _timed(frame):
    began = time.perf_counter()
    return render.draw(frame), time.perf_counter() - began
