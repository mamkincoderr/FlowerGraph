"""Спектр выбранного канала на выделенном или видимом участке: основная частота, гармоники, КНИ."""

import math
import time
from functools import partial

import numpy as np
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QHBoxLayout, QToolButton, QVBoxLayout, QWidget

from core import timefmt
from core.i18n import tr
from core.spectrum import Spectrum, spectrum
from ui.icons import set_icon
from ui.theme import alpha, theme
from ui.widgets import Line

DEPTH = 1e6                            # больше шести порядков на логарифмической шкале не показывается
CLOSEST = 12                           # составляющих на экране при самом крупном масштабе
MOST = 50_000                          # строк в скопированной таблице
SMALL = str.maketrans('-0123456789', '⁻⁰¹²³⁴⁵⁶⁷⁸⁹')


class SpectrumPanel(QWidget):
    closed = Signal()

    def __init__(self, plot, fetcher, parent=None):
        super().__init__(parent)
        self._plot = plot
        self._fetcher = fetcher
        self._shown = None             # запись и канал, чей спектр на экране
        self._field = _Field()
        self._title = Line()
        self._log = QToolButton()
        self._log.setCheckable(True)
        self._log.setChecked(True)
        self._log.toggled.connect(self._field.set_log)
        self._copy = QToolButton()
        self._copy.clicked.connect(self.copy)
        self._close = QToolButton()
        self._close.clicked.connect(self.closed)
        top = QHBoxLayout()
        top.setContentsMargins(10, 4, 6, 4)
        top.addWidget(self._title, 1)
        for button, name in ((self._log, 'log'), (self._copy, 'copy'), (self._close, 'close')):
            set_icon(button, name, 'dim', 20)
            top.addWidget(button)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addLayout(top)
        box.addWidget(self._field, 1)

        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(150)
        self._later.timeout.connect(self._ask)
        plot.selectionChanged.connect(self._later.start)
        plot.viewChanged.connect(self._on_view)
        fetcher.ready.connect(self._on_ready)
        self.retranslate()

    def retranslate(self):
        self._log.setToolTip(tr('Логарифмическая шкала'))
        self._copy.setToolTip(tr('Скопировать таблицу'))
        self._close.setToolTip(tr('Закрыть'))
        self.refresh()

    def sizeHint(self) -> QSize:
        return QSize(theme.px(720), theme.px(290))

    @property
    def log(self) -> bool:
        return self._log.isChecked()

    @log.setter
    def log(self, on: bool):
        self._log.setChecked(on)

    # -- данные -----------------------------------------------------------------

    def _on_view(self):
        if self._plot.selection is None and not self._later.isActive():
            self._later.start()

    def refresh(self, *_):
        """Сменились канал, калибровка или запись."""
        self._later.start()

    def showEvent(self, _):
        self._ask()

    def _channel(self, rec) -> int:
        """Выбранный канал, а если он скрыт — первый видимый."""
        seen = [i for i, ch in enumerate(rec.channels) if ch.visible]
        return self._plot.current if self._plot.current in seen else seen[0] if seen else -1

    def _ask(self):
        rec = self._plot.recording
        if rec is None or not self.isVisible():
            return
        col = self._channel(rec)
        if col < 0:
            self._show(rec, col, None, 0.0)
            return
        t0, t1 = self._plot.selection or self._plot.view
        a, b = rec.span()
        t0, t1 = max(t0, a), min(t1, b)
        self._fetcher.ask('spectrum', partial(_timed, rec, col, t0, t1), (rec, col, t1 - t0))

    def _on_ready(self, kind, tag, result):
        if kind == 'spectrum' and tag[0] is self._plot.recording:
            found, cost = result or (None, 0.0)
            self._later.setInterval(max(150, round(4000 * cost)))      # на живой записи расчёт не занимает процессор целиком
            self._show(tag[0], tag[1], found, tag[2])

    def _show(self, rec, col: int, s: Spectrum | None, asked: float):
        same = self._shown == (id(rec), col)
        self._shown = (id(rec), col)
        if col < 0:
            self._title.setText('')
            self._field.set_data(None, '', QColor(), same)
            return
        ch = rec.channels[col]
        parts = [ch.name]
        if s is not None:
            # Длинный участок берётся не весь: об этом сказано.
            if s.seconds < 0.7 * asked:
                parts.append(tr('за {}').format(timefmt.fmt_span(s.seconds, 3)))
            if s.base:
                unit = f' {ch.unit}' if ch.unit else ''
                parts += [f'{timefmt.fmt_num(s.base, 4)} {tr("Гц")}', f'{timefmt.fmt_num(s.harmonics[0], 4)}{unit}']
                if s.harmonics.size > 1:
                    parts.append(f'{tr("КНИ")} {timefmt.fmt_num(round(100 * s.thd, 4), 3)} %')
        self._title.setText(' · '.join(parts))
        self._field.set_data(s, ch.unit, theme.channel(ch.color, col), same)

    def copy(self):
        """Гармоники, а если сигнал не повторяется — составляющие, видимые на экране. Вставляется в Excel по ячейкам."""
        s, unit = self._field.data, self._field.unit
        if s is None:
            return
        value = f'{tr("Значение")}, {unit}' if unit else tr('Значение')
        if s.base:
            heads = (tr('Гармоника'), f'{tr("Частота")}, {tr("Гц")}', value, '%')
            rows = [(str(i), i * s.base, x, 100 * x / s.harmonics[0]) for i, x in enumerate(s.harmonics, 1)]
        else:
            heads = (f'{tr("Частота")}, {tr("Гц")}', value)
            a, b = np.searchsorted(s.freq, self._field.view)
            rows = list(zip(s.freq[a:b][:MOST], s.rms[a:b][:MOST]))
        lines = ['\t'.join(heads)]
        for row in rows:
            lines.append('\t'.join(x if isinstance(x, str) else timefmt.fmt_num(x, 6, False).replace('−', '-') for x in row))
        QApplication.clipboard().setText('\n'.join(lines))


def _power(k: int) -> str:
    """0,001; 10; 10⁻⁶."""
    return timefmt.fmt_num(10.0 ** k, 3) if -5 <= k <= 5 else '10' + str(k).translate(SMALL)


def _timed(*request):
    began = time.perf_counter()
    return spectrum(*request), time.perf_counter() - began


def _peaks(s: Spectrum) -> list[tuple[int, float]]:
    """Гармоники, стоящие на кривой отдельным пиком: номер и высота, от крупных к мелким."""
    if not s.base:
        return []
    m = round(s.base / float(s.freq[0]))       # периодов в участке: через столько составляющих стоят гармоники
    half, out = max(1, round(m * 0.1)), []
    for h in range(1, s.harmonics.size + 1):
        i = h * m - 1
        top = float(s.rms[i - half:i + half + 1].max())
        # На коротком участке между гармониками пусто не бывает: там сравнение с основной.
        around = float(np.median(s.rms[i - m // 2:i + m // 2 + 1])) if m >= 8 else 0.002 * float(s.harmonics[0])
        if h == 1 or top > 5 * around:
            out.append((h, top))
    return sorted(out, key=lambda q: -q[1])


class _Field(QWidget):
    """Поле спектра. Колесо — масштаб у указателя, тянуть — сдвиг, двойной щелчок — все частоты."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: Spectrum | None = None
        self.unit = ''
        self._color = QColor()
        self._log = True
        self._view = None              # показанные частоты; None — все
        self._peak = self._floor = 0.0
        self._peaks: list = []         # номера заметных гармоник и высота их пиков
        self._mouse = None
        self._drag = None
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        theme.changed.connect(self._restyle)
        self._restyle()

    def _restyle(self):
        self.setMinimumSize(theme.px(260), theme.px(150))
        self.update()

    def set_data(self, data, unit: str, color: QColor, same: bool):
        """same — канал прежний, и масштаб по частоте остаётся."""
        if not same:
            self._view = None
        self.data, self.unit, self._color = data, unit, color
        self._peak = float(data.rms.max()) if data is not None else 0.0
        self._floor = float(np.median(data.rms)) if data is not None else 0.0
        self._peaks = _peaks(data) if data is not None else []
        self.update()

    def set_log(self, on: bool):
        self._log = on
        self.update()

    # -- шкалы --------------------------------------------------------------------

    @property
    def _top(self) -> float:
        return float(self.data.freq[-1])

    @property
    def view(self) -> tuple[float, float]:
        """Показанные частоты, Гц."""
        if self._view is None:
            return 0.0, self._top
        w = min(self._view[1] - self._view[0], self._top)
        a = min(max(self._view[0], 0.0), self._top - w)
        return a, a + w

    def _limits(self) -> tuple[float, float]:
        """Пределы шкалы значений по всему спектру: при сдвиге по частоте она стоит на месте."""
        peak = self._peak
        if not peak > 0:
            return (0.01, 1.0) if self._log else (0.0, 1.0)
        line = QFontMetrics(theme.font()).height()
        used = 1 - min(0.4, (line + theme.px(6)) / self._high(line))       # сверху место для номера гармоники
        if not self._log:
            return 0.0, peak / used
        lo = min(max(self._floor / 3, peak / DEPTH), peak / 100)
        return lo, lo * (peak / lo) ** (1 / used)

    def _high(self, line: int) -> int:
        return max(20, self.height() - theme.px(3) - line - theme.px(9))

    def _box(self) -> QRect:
        fm = QFontMetrics(theme.font())
        left = 0
        if self.data is not None:
            left = max((fm.horizontalAdvance(text) for _, text in self._value_ticks(self._limits(), fm)), default=0)
        left = math.ceil((left + theme.px(18)) / theme.px(8)) * theme.px(8)
        return QRect(left, theme.px(3), max(20, self.width() - left - theme.px(14)), self._high(fm.height()))

    def _value_ticks(self, limits, fm) -> list[tuple[float, str]]:
        """Деления и подписи; единица — у верхнего."""
        lo, hi = limits
        most = max(2, int(self._high(fm.height()) / (1.5 * fm.height())))
        if self._log:
            a, b = math.ceil(math.log10(lo) - 1e-9), math.floor(math.log10(hi) + 1e-9)
            step = max(1, math.ceil((b - a + 1) / most))
            out = [(10.0 ** k, _power(k)) for k in range(b, a - 1, -step)][::-1]
        else:
            step = timefmt.nice_step((hi - lo) / min(most, 7))
            out = [(v, timefmt.fmt_tick(v, step)) for v in timefmt.ticks(lo, hi, step)]
        if out and self.unit:
            out[-1] = (out[-1][0], f'{out[-1][1]} {self.unit}')
        return out

    def _freq_ticks(self, box: QRect, fm) -> list[tuple[float, str]]:
        a, b = self.view
        k, unit = (1e3, tr('кГц')) if b >= 1e4 else (1.0, tr('Гц'))
        step = timefmt.nice_step((b - a) / k / 12)
        for _ in range(8):
            wide = max(fm.horizontalAdvance(timefmt.fmt_tick(v, step)) for v in (a / k, b / k)) + theme.px(26)
            if wide <= step * k / (b - a) * box.width():
                break
            step = timefmt.nice_step(step * 1.01)
        out = [(v * k, timefmt.fmt_tick(v, step)) for v in timefmt.ticks(a / k, b / k, step)]
        # Единица — у последней подписи, которая помещается целиком.
        for i in range(len(out) - 1, -1, -1):
            f, text = out[i][0], f'{out[i][1]} {unit}'
            x = box.left() + (f - a) / (b - a) * box.width()
            if x + fm.horizontalAdvance(text) / 2 <= self.width() - theme.px(3):
                out[i] = (f, text)
                break
            out[i] = (f, '')
        return out

    def _y(self, box: QRect, limits, v):
        lo, hi = limits
        if self._log:
            v = np.log10(np.maximum(v, lo) / lo) / math.log10(hi / lo)
        else:
            v = (v - lo) / (hi - lo)
        return box.bottom() + 1 - v * box.height()

    # -- рисование ------------------------------------------------------------------

    def paintEvent(self, _):
        c = theme.c
        p = QPainter(self)
        p.setFont(theme.font())
        p.fillRect(self.rect(), QColor(c.page))
        box = self._box()
        p.fillRect(box, QColor(c.surface))
        if self.data is None:
            p.setPen(QColor(c.dim))
            p.drawText(box, Qt.AlignmentFlag.AlignCenter, tr('Мало отсчётов'))
            return
        fm = QFontMetrics(theme.font())
        limits = self._limits()
        a, b = self.view
        k = box.width() / (b - a)
        for f, text in self._freq_ticks(box, fm):
            x = round(box.left() + (f - a) * k)
            p.setPen(QColor(c.grid))
            p.drawLine(x, box.top(), x, box.bottom())
            p.setPen(QColor(c.dim))
            p.drawText(max(x - fm.horizontalAdvance(text) // 2, 0), box.bottom() + theme.px(4) + fm.ascent(), text)
        for v, text in self._value_ticks(limits, fm):
            y = round(float(self._y(box, limits, v)))
            p.setPen(QColor(c.grid))
            p.drawLine(box.left(), y, box.right(), y)
            p.setPen(QColor(c.dim))
            top = min(max(y - fm.height() // 2, 0), box.bottom() - fm.height() // 2)
            p.drawText(QRect(0, top, box.left() - theme.px(8), fm.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        p.setPen(QColor(c.axis))
        p.drawLine(box.left(), box.bottom() + 1, box.right(), box.bottom() + 1)

        p.setClipRect(box)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        self._paint_curve(p, box, limits, a, k)
        self._paint_harmonics(p, box, limits, a, k)
        self._paint_cursor(p, box, limits, a, k, fm)

    def _paint_curve(self, p, box, limits, a, k):
        """Там, где на точку экрана приходится много составляющих, показана наибольшая."""
        freq, rms = self.data.freq, self.data.rms
        df = float(freq[0])
        i0, i1 = max(0, int(a / df) - 2), min(rms.size, int((a + box.width() / k) / df) + 2)
        step = max(1, int((i1 - i0) / (2 * box.width())))
        i0 -= i0 % step
        x, y = freq[i0:i1:step], rms[i0:i1]
        if step > 1:
            y = np.maximum.reduceat(y, np.arange(0, y.size, step))
            x = x + df * (step - 1) / 2
        px, py = box.left() + (x - a) * k, self._y(box, limits, y)
        line = QPolygonF([QPointF(*q) for q in zip(px.tolist(), py.tolist())])
        area = QPolygonF(line)
        area.append(QPointF(px[-1], box.bottom() + 1))
        area.append(QPointF(px[0], box.bottom() + 1))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(alpha(self._color, 0.16))
        p.drawPolygon(area)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(self._color, 1.5 * theme.scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawPolyline(line)

    def _paint_harmonics(self, p, box, limits, a, k):
        """Номера гармоник. Начиная с крупных, чтобы тесно стоящие мелкие уступали место."""
        font = theme.font(0.92)
        fm = QFontMetrics(font)
        least = limits[0] if self._log else 0.02 * limits[1]
        taken = []
        p.setFont(font)
        for h, v in self._peaks:
            x = box.left() + (h * self.data.base - a) * k
            if v < least:
                break
            text = str(h)
            w = fm.horizontalAdvance(text)
            if not box.left() <= x <= box.right():
                continue
            x = min(max(x, box.left() + w / 2 + theme.px(3)), box.right() - w / 2)
            if any(abs(x - x1) < (w + w1) / 2 + theme.px(5) for x1, w1 in taken):
                continue
            taken.append((x, w))
            y = max(float(self._y(box, limits, v)) - theme.px(5), box.top() + fm.ascent())
            p.setPen(QColor(theme.c.text))
            p.drawText(QPointF(x - w / 2, y), text)

    def _near(self, box, a, k) -> tuple[float, float, int] | None:
        """Наибольшая составляющая у указателя: частота, значение, номер гармоники."""
        if self._mouse is None or self._drag is not None or not box.contains(self._mouse.toPoint()):
            return None
        s = self.data
        df, f, half = float(s.freq[0]), a + (self._mouse.x() - box.left()) / k, theme.px(6) / k
        if s.base:
            h = round(f / s.base)
            if 1 <= h <= s.harmonics.size and abs(f - h * s.base) <= max(half, df):
                return h * s.base, float(s.harmonics[h - 1]), h
        i0 = min(max(0, int((f - half) / df) - 1), s.rms.size - 1)
        i1 = min(s.rms.size, max(i0 + 1, int((f + half) / df)))
        i = i0 + int(np.argmax(s.rms[i0:i1]))
        return float(s.freq[i]), float(s.rms[i]), 0

    def _paint_cursor(self, p, box, limits, a, k, fm):
        near = self._near(box, a, k)
        if near is None:
            return
        c = theme.c
        f, v, h = near
        x, y = box.left() + (f - a) * k, float(self._y(box, limits, v))
        p.setPen(QPen(QColor(c.dim), 1))
        p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
        p.setPen(QPen(QColor(c.surface), 2))
        p.setBrush(self._color)
        p.drawEllipse(QPointF(x, y), theme.px(4.5), theme.px(4.5))
        value = timefmt.fmt_num(v, 4) + (f' {self.unit}' if self.unit else '')
        about = timefmt.fmt_rate(f)
        if h:
            about += ' · ' + tr('гармоника {}').format(h)
            if h > 1:
                about += f' · {timefmt.fmt_num(round(100 * v / self.data.harmonics[0], 4), 3)} %'
        bold = theme.font(bold=True)
        w1 = QFontMetrics(bold).horizontalAdvance(value)
        w, high = w1 + fm.horizontalAdvance(about) + theme.px(28), fm.height() + theme.px(8)
        left = x + theme.px(12) if x + theme.px(12) + w <= box.right() else x - theme.px(12) - w
        tip = QRectF(max(left, box.left()), min(max(self._mouse.y() - high - theme.px(10), box.top() + 2), box.bottom() - high),
                     w, high)
        p.setPen(QPen(QColor(c.axis), 1))
        p.setBrush(QColor(c.surface))
        p.drawRoundedRect(tip, theme.px(5), theme.px(5))
        base = tip.top() + theme.px(4) + fm.ascent()
        p.setFont(bold)
        p.setPen(QColor(c.text))
        p.drawText(QPointF(tip.left() + theme.px(10), base), value)
        p.setFont(theme.font())
        p.setPen(QColor(c.dim))
        p.drawText(QPointF(tip.left() + theme.px(18) + w1, base), about)

    # -- мышь ---------------------------------------------------------------------------

    def wheelEvent(self, e):
        n = (e.angleDelta().y() or e.angleDelta().x()) / 120
        e.accept()
        if not n or self.data is None:
            return
        a, b = self.view
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._look(a - 0.1 * n * (b - a), b - a)
            return
        box = self._box()
        share = min(max((e.position().x() - box.left()) / box.width(), 0.0), 1.0)
        w = min(max((b - a) * 0.8 ** n, CLOSEST * float(self.data.freq[0])), self._top)
        self._look(a + share * (b - a - w), w)

    def _look(self, a: float, w: float):
        self._view = None if w >= self._top * (1 - 1e-9) else (a, a + w)
        if self._view:
            self._view = self.view     # у края не копится невидимый сдвиг
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.data is not None:
            self._drag = (e.position().x(), *self.view)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        self._mouse = e.position()
        if self._drag and self.data is not None:
            x, a, b = self._drag
            self._look(a - (e.position().x() - x) * (b - a) / self._box().width(), b - a)
        self.update()

    def mouseReleaseEvent(self, _):
        self._drag = None
        self.unsetCursor()
        self.update()

    def mouseDoubleClickEvent(self, _):
        self._view = None
        self.update()

    def leaveEvent(self, _):
        self._mouse = None
        self.update()
