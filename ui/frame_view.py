"""Состав кадра COM-порта рисунком и лента принятых кадров с теми же цветами полей."""

from functools import cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QSizePolicy, QWidget

from core.frames import ASCII, Field, Layout
from core.i18n import count, tr
from core.timefmt import fmt_rate
from ui.theme import mix, text_width, theme

SAMPLES = ('00300.0 ', '-0012.5 ', '00049.9 ', '00230.1 ')
MOST = 16                              # больше блоков подряд на рисунке не бывает
SKIP, LAST = -1, -2                    # «…» и канал с ещё неизвестным номером


def tint(field: Field | None) -> tuple[QColor, QColor]:
    """Заливка и рамка поля. У каналов тот же цвет, что потом у их графиков."""
    c = theme.c
    if field is None or field.kind in ('code', 'end'):
        return mix(c.surface, c.dim, 0.14), mix(c.surface, c.dim, 0.45)
    color = c.accent if field.kind in ('count', 'crc') else theme.color(4 if field.channel == LAST else field.channel)
    return mix(c.surface, color, 0.34 if theme.dark else 0.20), mix(c.surface, color, 0.85)


def box(p: QPainter, r: QRectF, field: Field | None):
    fill, edge = tint(field)
    p.setPen(QPen(edge, 1))
    p.setBrush(fill)
    p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), theme.px(4), theme.px(4))


def few(n: int, k: int) -> list[int]:
    """Номера, из которых показаны не больше k: начало, пропуск, последний. Ради одного номера пропуска нет."""
    if n <= k:
        return list(range(n))
    k = max(1, min(k, n - 2))
    return [0, SKIP] if k == 1 else [*range(k - 1), SKIP, n - 1]


class FramePicture(QWidget):
    """Кадр как он идёт по линии: слева направо, ширина блока растёт с числом байтов."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout: Layout | None = None
        self._channels = 0
        self._baud = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        theme.changed.connect(self.updateGeometry)

    def show_layout(self, layout: Layout, channels: int, baud: int):
        """channels — сколько каналов нашлось в кадрах; 0 — ещё неизвестно."""
        self._layout, self._channels, self._baud = layout, layout.channels or channels, baud
        self.setAccessibleName(self.caption())
        self.updateGeometry()
        self.update()

    def caption(self) -> str:
        lay, n = self._layout, self._channels
        about = tr('Канал: знак, 6 символов числа, пробел.') + ' ' if lay.text else ''
        if not n:
            each = lay.length(1) - lay.length(0)
            return about + tr('Кадр {} байт').format(f'{lay.length(0)} + {each} · n')
        return about + tr('{} в кадре, на {} бод до {}').format(count(lay.length(n), 'байт|байта|байт', 'byte|bytes'), self._baud,
                                                       fmt_rate(lay.rate(n, self._baud)))

    # -- размеры -------------------------------------------------------------------

    def _fonts(self):
        return theme.font(0.92, bold=True), theme.font(0.8)

    def _rows(self) -> tuple[float, float, float, float]:
        """Высоты: строка «отсчёт», блок, подпись с байтами, общая подпись."""
        name, small = self._fonts()
        a, b = QFontMetricsF(name).height(), QFontMetricsF(small).height()
        top = b + theme.px(6) if self._layout and self._layout.batch > 1 else 0.0
        return top, a + b + theme.px(12), b + theme.px(5), QFontMetricsF(theme.font()).height() + theme.px(8)

    def sizeHint(self):
        return QSize(theme.px(420), round(sum(self._rows())) + 1)

    minimumSizeHint = sizeHint

    def _texts(self, f: Field) -> tuple[str, str]:
        lay = self._layout
        if f.kind == 'code':
            return 'COBS', tr('код')
        if f.kind == 'count':
            return 'COUNT', 'uint8'
        if f.kind == 'crc':
            return 'CRC-16', 'uint16'
        if f.kind == 'end':
            return ('CR', '0x0D') if lay.text else ('0x00', tr('конец'))
        return ('CHn' if f.channel == LAST else f'CH{f.channel + 1}'), '' if lay.text else lay.fmt

    def _width(self, f: Field) -> float:
        name, small = self._fonts()
        a, b = self._texts(f)
        most = max(text_width(name, a), text_width(small, b)) + theme.px(14)
        return max(most, f.size * theme.px(13 if self._layout.text else 20))

    def _blocks(self, room: float) -> list:
        """Что помещается: [(поле или None вместо пропуска, ширина)]. Лучше тот набор, где больше блоков."""
        lay = self._layout
        gap = theme.px(3)
        dots = theme.px(20)
        apart = theme.px(8) if lay.batch > 1 else 0          # просвет между отсчётами пачки
        head = [] if lay.text else [Field('code', 1)]
        head += [Field('count', 1)] * lay.count
        tail = [Field('crc', 2)] * lay.crc + [Field('end', 1)]
        fixed = sum(self._width(f) + gap for f in head + tail)
        n = self._channels
        wide = cache(lambda c: self._width(Field('value', lay.size, c)))
        best = None
        for s in range(min(lay.batch, MOST), 0, -1):
            samples = few(lay.batch, s)
            for k in range(min(n, MOST) if n else 2, 0, -1):
                chans = few(n, k) if n else [*range(k), SKIP, LAST]
                real = [c for c in chans if c != SKIP]
                w = sum(wide(c) + gap for c in real) + (dots + gap) * (len(chans) - len(real))
                shown = sum(x != SKIP for x in samples)
                total = fixed + shown * (w + apart) + apart + (dots + gap) * (len(samples) - shown) - gap
                key = (total <= room, shown * len(real) if total <= room else -total, shown)
                if best is None or key > best[0]:
                    best = key, samples, chans
        _, samples, chans = best
        out = [(f, self._width(f)) for f in head]
        for s in samples:
            if s == SKIP:
                out.append((None, dots))
                continue
            if apart:
                out.append((None, apart - gap))
            for c in chans:
                out.append((None, dots) if c == SKIP else (Field('value', lay.size, c, s), wide(c)))
        return out + [(None, apart - gap)] * bool(apart) + [(f, self._width(f)) for f in tail]

    # -- рисунок ------------------------------------------------------------------------

    def paintEvent(self, _):
        if self._layout is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c, lay = theme.c, self._layout
        name, small = self._fonts()
        top, high, low, _ = self._rows()
        blocks = self._blocks(self.width())
        middle = Qt.AlignmentFlag.AlignCenter
        gap, x, groups = theme.px(3), 0.0, {}
        half = QFontMetricsF(name).height() + theme.px(6)
        for f, w in blocks:
            r = QRectF(x, top, w, high)
            x += w + gap
            if f is None:
                if w < theme.px(10):
                    continue
                p.setPen(QColor(c.dim))
                p.setFont(name)
                p.drawText(r, middle, '…')
                continue
            box(p, r, f)
            a, b = self._texts(f)
            p.setPen(QColor(c.text))
            p.setFont(name)
            p.drawText(QRectF(r.x(), r.y() + theme.px(2), w, half - theme.px(2)), middle, a)
            p.setFont(small)
            under = QRectF(r.x(), r.y() + half, w, high - half - theme.px(3))
            if lay.text and f.kind == 'value':
                self._letters(p, under, f)
            else:
                p.drawText(under, middle, b)
            p.setPen(QColor(c.dim))
            p.drawText(QRectF(r.x(), r.bottom() + theme.px(2), w, low), Qt.AlignmentFlag.AlignHCenter, f'{f.size} {tr("Б")}')
            if f.kind == 'value':
                a, b = groups.get(f.sample, (r.left(), r.right()))
                groups[f.sample] = (min(a, r.left()), max(b, r.right()))
        if lay.batch > 1:
            p.setFont(small)
            for s, (a, b) in groups.items():
                p.setPen(QPen(QColor(c.axis), 1))
                y = top - theme.px(4)
                p.drawPolyline([QPointF(a, y + 3), QPointF(a, y), QPointF(b, y), QPointF(b, y + 3)])
                p.setPen(QColor(c.dim))
                p.drawText(QRectF(a - 40, 0, b - a + 80, top - theme.px(5)), middle, tr('Отсчёт {}').format(s + 1))
        p.setFont(theme.font())
        p.setPen(QColor(c.dim))
        p.drawText(QRectF(0, top + high + low, self.width(), self.height()), Qt.AlignmentFlag.AlignLeft, self.caption())

    def _letters(self, p: QPainter, r: QRectF, f: Field):
        """Восемь символов канала: пробел в конце виден как знак."""
        text = SAMPLES[max(f.channel, 0) % len(SAMPLES)].replace(' ', '␣') if f.channel != LAST else '00001.0␣'
        step = (r.width() - theme.px(6)) / ASCII
        for i, ch in enumerate(text):
            p.setPen(QColor(theme.c.dim if ch == '␣' else theme.c.text))
            p.drawText(QRectF(r.x() + theme.px(3) + i * step, r.y(), step, r.height()), Qt.AlignmentFlag.AlignCenter, ch)


@cache
def hexed(b: int) -> str:
    return f'{b:02X}'


def letter(b: int) -> str:
    return '␣' if b == 32 else chr(b) if 32 < b < 127 else hexed(b)


class FrameTape(QAbstractScrollArea):
    """Последние кадры: байты каждого поля и под ними значение. Пока лента отмотана вверх, она стоит на месте."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._layout: Layout | None = None
        self._bodies: list = []
        self._tail = b''
        self._rows: list = []
        self._columns: list = []
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        theme.changed.connect(self._arrange)

    @property
    def held(self) -> bool:
        bar = self.verticalScrollBar()
        return bar.isVisible() and bar.value() < bar.maximum()

    def clear(self):
        self._bodies, self._tail = [], b''
        self._arrange()

    def show_frames(self, layout: Layout, bodies: list | None = None, tail: bytes = b''):
        """bodies=None — те же кадры при других настройках."""
        self._layout = layout
        if bodies is not None and not self.held:
            self._bodies, self._tail = bodies, tail
        self._arrange()

    @property
    def bodies(self) -> list:
        return self._bodies

    def sizeHint(self):
        return QSize(theme.px(420), theme.px(150))

    def minimumSizeHint(self):
        return QSize(theme.px(200), theme.px(90))

    # -- размещение -----------------------------------------------------------------------

    def _fonts(self):
        return theme.font(0.88), theme.font(0.88, bold=True)

    def _arrange(self):
        lay = self._layout
        frames = [lay.parse(b) for b in self._bodies] if lay else []
        if lay and not frames and self._tail:
            frames = [lay.raw(self._tail, tr('Нет конца кадра {}').format('0x0D' if lay.text else '0x00'))]
        self._rows = frames
        small, bold = self._fonts()
        self._byte = max(text_width(small, 'DD'), text_width(small, '00')) + theme.px(5)
        if lay and lay.text:
            self._byte = theme.px(13)
        widths: list = []
        for f in frames:
            if f.cells[0].field is None:
                continue
            for i, cell in enumerate(f.cells):
                w = max(len(cell.data) * self._byte + theme.px(4), text_width(bold, cell.text) + theme.px(4))
                if i == len(widths):
                    widths.append(max(w, text_width(small, self._name(cell.field)) + theme.px(4)))
                elif w > widths[i]:
                    widths[i] = w
        self._columns = widths
        self._scroll()
        self.viewport().update()

    @staticmethod
    def _name(f: Field) -> str:
        return {'count': 'COUNT', 'crc': 'CRC-16'}.get(f.kind, f'CH{f.channel + 1}')

    def _heights(self) -> tuple[float, float]:
        """Шапка и строка. Строк на экране целое число."""
        h = QFontMetricsF(self._fonts()[0]).height()
        head, row = h + theme.px(8) if self._columns else theme.px(4), 2 * h + theme.px(12)
        room = self.viewport().height() - head
        return head, room / max(1, room // row) if room > row else row

    def _scroll(self):
        view = self.viewport()
        gap = theme.px(6)
        raw = max((len(f.cells[0].data) * self._byte for f in self._rows if f.cells[0].field is None), default=0)
        wide = round(max(sum(w + gap for w in self._columns), raw)) + theme.px(20)
        across, down = self.horizontalScrollBar(), self.verticalScrollBar()
        across.setRange(0, max(0, wide - view.width()))
        across.setPageStep(view.width())
        across.setSingleStep(theme.px(30))
        head, row = self._heights()
        end = down.value() >= down.maximum()
        room = view.height() - head
        down.setRange(0, max(0, round(row * len(self._rows) - room)))
        down.setPageStep(max(1, round(room)))
        down.setSingleStep(round(row))
        if end:
            down.setValue(down.maximum())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._layout:
            self._scroll()

    # -- рисование ----------------------------------------------------------------------------

    def paintEvent(self, _):
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = theme.c
        view = self.viewport().rect()
        p.fillRect(view, QColor(c.surface))
        if not self._rows:
            return
        small, bold = self._fonts()
        head, row = self._heights()
        left, gap = theme.px(10) - self.horizontalScrollBar().value(), theme.px(6)
        y = head - self.verticalScrollBar().value()
        for f in self._rows:
            if y + row > head and y < view.height():
                self._draw(p, f, left, y, small, bold, view.width())
            y += row
        if not self._columns:
            return
        p.fillRect(QRectF(0, 0, view.width(), head), QColor(c.surface))
        p.setPen(QPen(QColor(c.line), 1))
        p.drawLine(0, round(head) - 1, view.width(), round(head) - 1)
        p.setFont(small)
        p.setPen(QColor(c.dim))
        cells = max((f.cells for f in self._rows if f.cells[0].field), key=len, default=[])
        x = left
        for cell, w in zip(cells, self._columns):
            p.drawText(QRectF(x, 0, w, head), Qt.AlignmentFlag.AlignCenter, self._name(cell.field))
            x += w + gap

    def _draw(self, p, frame, left, y, small, bold, right):
        c, h, b = theme.c, QFontMetricsF(small).height(), self._byte
        middle, x = Qt.AlignmentFlag.AlignCenter, left
        show = letter if self._layout.text else hexed
        for i, cell in enumerate(frame.cells):
            w = len(cell.data) * b if cell.field is None else self._columns[i]
            if x + w > 0 and x < right:
                r = QRectF(x, y + theme.px(4), w, h + theme.px(2))
                box(p, r, cell.field)
                p.setFont(small)
                p.setPen(QColor(c.text))
                start = x + (w - len(cell.data) * b) / 2
                for j, byte in enumerate(cell.data):
                    at = start + j * b
                    if at + b > 0 and at < right:
                        p.drawText(QRectF(at, r.y(), b, r.height()), middle, show(byte))
                p.setFont(bold)
                p.setPen(QColor(c.text if cell.good else c.bad))
                p.drawText(QRectF(x, r.bottom(), w, h + theme.px(3)), middle, cell.text)
            x += w + theme.px(6)
        if frame.problem:
            p.setFont(small)
            p.setPen(QColor(c.bad))
            under = frame.cells[0].field is None
            place = QRectF(left, y + h + theme.px(6), 2000, h + theme.px(3)) if under else \
                QRectF(x + theme.px(6), y + theme.px(4), 2000, h + theme.px(2))
            p.drawText(place, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, frame.problem)
