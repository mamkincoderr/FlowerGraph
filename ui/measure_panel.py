"""Измерения участка: выделенного или видимого. Считаются по всем отсчётам, а не по точкам экрана."""

import math
from functools import partial

import numpy as np
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QHBoxLayout, QHeaderView, QLabel, QMenu, QTableView, QToolButton, QVBoxLayout,
                               QWidget)

from core import timefmt
from core.i18n import tr
from ui.icons import set_icon
from ui.theme import theme

FREQ_ROWS = 400_000                    # на более длинном участке частота не считается


def columns() -> list[str]:
    return [tr('Канал'), tr('Мин'), tr('Макс'), tr('Среднее'), 'RMS', tr('СКО'), tr('Размах'), tr('Частота'),
            tr('Начало'), tr('Конец'), 'Δ']


def _digits(row) -> int:
    """Знаков после запятой для всей строки: пять цифр у наибольшего значения и четыре у размаха."""
    peak, span = max(abs(row[0]), abs(row[1])), row[5]
    return min(max(timefmt.digits_for(peak, 5), timefmt.digits_for(span, 4)), timefmt.digits_for(peak, 7))


class _Model(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.channels: list = []
        self.cols: tuple = ()
        self.table = np.empty((0, 10))
        self.digits: list = []
        self.heads = columns()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.cols)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.heads)

    def headerData(self, i, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return self.heads[i]
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignLeft if i == 0 else Qt.AlignmentFlag.AlignRight)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        r, i = index.row(), index.column()
        if r >= len(self.cols):
            return None
        c = self.cols[r]
        ch = self.channels[c]
        if role == Qt.ItemDataRole.DisplayRole:
            if i == 0:
                return f'{ch.name}, {ch.unit}' if ch.unit else ch.name
            return self.text(r, i)
        if role == Qt.ItemDataRole.DecorationRole and i == 0:
            return spot(theme.channel(ch.color, c))
        if role == Qt.ItemDataRole.TextAlignmentRole and i:
            return Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight
        return None

    def text(self, r: int, i: int, group: bool = True) -> str:
        x = self.table[r, i - 1]
        if not math.isfinite(x):
            return '' if i == 7 else '—'
        if i == 7:
            return timefmt.fmt_rate(x) if group else timefmt.fmt_num(x, 6, False)
        n = self.digits[r]
        return timefmt.fmt_fixed(x, n) if group and n <= 9 else timefmt.fmt_num(x, 5 if group else 7, group)

    def fill(self, channels, cols, table):
        """Число каналов чаще всего прежнее: тогда меняются только числа, выделение строк остаётся."""
        same = self.cols == cols and self.channels is channels
        if not same:
            self.beginResetModel()
        self.channels, self.cols, self.table = channels, cols, table
        self.digits = [_digits(row) for row in table]
        if not same:
            self.endResetModel()
        elif cols:
            self.dataChanged.emit(self.index(0, 0), self.index(len(cols) - 1, len(self.heads) - 1))


def spot(color, size: float = 11) -> QIcon:
    """Кружок цвета канала."""
    d = theme.px(size)
    pm = QPixmap(d, d)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawEllipse(0, 0, d, d)
    p.end()
    out = QIcon(pm)
    out.addPixmap(pm, QIcon.Mode.Selected)       # в выбранной строке цвет тот же
    return out


class MeasurePanel(QWidget):
    closed = Signal()

    def __init__(self, plot, fetcher, parent=None):
        super().__init__(parent)
        self._plot = plot
        self._fetcher = fetcher
        self._range = None
        self._model = _Model(self)
        self._table = QTableView()
        self._table.setModel(self._model)
        self._table.setShowGrid(False)
        self._table.verticalHeader().hide()
        self._table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self._table.setHorizontalScrollMode(QTableView.ScrollMode.ScrollPerPixel)
        self._table.setWordWrap(False)
        self._table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._table.customContextMenuRequested.connect(self._menu)
        head = self._table.horizontalHeader()
        head.setHighlightSections(False)
        head.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        copy = QShortcut(QKeySequence.StandardKey.Copy, self._table)
        copy.setContext(Qt.ShortcutContext.WidgetShortcut)
        copy.activated.connect(self.copy)

        self._title = QLabel()
        self._copy = QToolButton()
        self._copy.clicked.connect(self.copy)
        set_icon(self._copy, 'copy', 'dim', 20)
        self._close = QToolButton()
        self._close.clicked.connect(self.closed)
        set_icon(self._close, 'close', 'dim', 20)
        top = QHBoxLayout()
        top.setContentsMargins(10, 4, 6, 4)
        top.addWidget(self._title, 1)
        top.addWidget(self._copy)
        top.addWidget(self._close)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addLayout(top)
        box.addWidget(self._table, 1)

        # Пока окно двигают, считать незачем: ждём паузы.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(150)
        self._later.timeout.connect(self._ask)
        plot.selectionChanged.connect(self._later.start)
        plot.viewChanged.connect(self._on_view)
        fetcher.ready.connect(self._on_ready)
        theme.changed.connect(self._restyle)
        self._restyle()
        self.retranslate()

    def retranslate(self):
        self._model.heads = columns()
        self._model.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(self._model.heads) - 1)
        self._copy.setToolTip(tr('Скопировать таблицу'))
        self._close.setToolTip(tr('Закрыть'))
        self._restyle()
        self._show_title()

    def _restyle(self):
        fm = QFontMetrics(theme.font())
        self._table.verticalHeader().setDefaultSectionSize(fm.height() + theme.px(9))
        self._table.horizontalHeader().setMinimumSectionSize(
            max(fm.horizontalAdvance(x) for x in ('−0,001234', *columns()[1:])) + theme.px(22))

    def sizeHint(self) -> QSize:
        """Высота по числу каналов, но не больше восьми строк."""
        rec = self._plot.recording
        rows = sum(c.visible for c in rec.channels) if rec else 1
        head = self._table.horizontalHeader().sizeHint().height()
        return QSize(600, self._copy.sizeHint().height() + 8 + head + 4
                     + min(max(rows, 1), 8) * self._table.verticalHeader().defaultSectionSize())

    def showEvent(self, _):
        self._ask()

    def _on_view(self):
        if self._plot.selection is None and not self._later.isActive():
            self._later.start()

    def refresh(self):
        """Сменились каналы, калибровка или запись."""
        self._later.start()

    def _ask(self):
        rec = self._plot.recording
        if rec is None or not self.isVisible():
            return
        t0, t1 = self._plot.selection or self._plot.view
        a, b = rec.span()
        cols = tuple(i for i, ch in enumerate(rec.channels) if ch.visible)
        self._range = (self._plot.selection is not None, max(t0, a), min(t1, b))
        self._show_title()
        self._fetcher.ask('measure', partial(rec.stats, cols, t0, t1), (rec, cols, t0, t1))

    def _show_title(self):
        if self._range is None:
            self._title.setText('')
            return
        chosen, t0, t1 = self._range
        if t0 == t1 and chosen:
            rec = self._plot.recording
            a, b = rec.span()
            self._title.setText(f'{tr("Момент")}: {self._plot.moment(t0, min(1.0, (b - a) / max(1, rec.rows)))}')
            return
        what = tr('Выделено') if chosen else tr('На экране')
        self._title.setText(f'{what}: {timefmt.fmt_span(max(0.0, t1 - t0))}')

    def _on_ready(self, kind, tag, result):
        if kind == 'measure':
            rec, cols, t0, t1 = tag
            if rec is not self._plot.recording:
                return
            table = np.full((len(cols), 10), np.nan)
            if result is not None:
                a = np.array([rec.channels[c].a for c in cols])
                b = np.array([rec.channels[c].b for c in cols])
                lo, hi = a * result.mn + b, a * result.mx + b
                mean, std = a * result.mean + b, np.abs(a) * result.std
                first, last = a * result.first + b, a * result.last + b
                table[:, 0], table[:, 1] = np.fmin(lo, hi), np.fmax(lo, hi)
                table[:, 2], table[:, 3], table[:, 4] = mean, np.sqrt(mean * mean + std * std), std
                table[:, 5] = table[:, 1] - table[:, 0]
                table[:, 7], table[:, 8], table[:, 9] = first, last, last - first
                # Прежняя частота остаётся на экране, пока считается новая.
                if self._model.cols == cols and result.rows <= FREQ_ROWS:
                    table[:, 6] = self._model.table[:, 6]
            self._model.fill(rec.channels, cols, table)
            if result is not None and result.rows <= FREQ_ROWS and cols:
                self._next(0, tag)
        elif kind == 'freq':
            i, asked = tag
            rec, cols, t0, t1 = asked
            if rec is self._plot.recording and self._model.cols == cols and i < len(cols):
                self._model.table[i, 6] = np.nan if result is None else result
                at = self._model.index(i, 7)
                self._model.dataChanged.emit(at, at)
                if i + 1 < len(cols):
                    self._next(i + 1, asked)

    def _next(self, i: int, asked):
        """По одному каналу за раз: график в это время не ждёт."""
        rec, cols, t0, t1 = asked
        self._fetcher.ask('freq', partial(rec.frequency, cols[i], t0, t1, FREQ_ROWS), (i, asked))

    # -- копирование ---------------------------------------------------------------

    def copy(self):
        """Таблица с табуляциями: вставляется в Excel по ячейкам."""
        m = self._model
        chosen = sorted({i.row() for i in self._table.selectionModel().selectedRows()}) or range(m.rowCount())
        heads = list(m.heads)
        heads[0:1] = [heads[0], tr('Единица')]
        lines = ['\t'.join(heads)]
        for r in chosen:
            ch = m.channels[m.cols[r]]
            lines.append('\t'.join([ch.name, ch.unit] + [m.text(r, i, False).replace('—', '').replace('−', '-')
                                                         for i in range(1, len(m.heads))]))
        QApplication.clipboard().setText('\n'.join(lines))

    def _menu(self, pos):
        menu = QMenu(self)
        menu.addAction(tr('Скопировать'), self.copy)
        menu.exec(self._table.viewport().mapToGlobal(pos))
