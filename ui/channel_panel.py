"""Список каналов: цвет, имя, значение под курсором или последнее принятое."""

import numpy as np
from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLineEdit, QListView, QMenu, QStyle, QStyledItemDelegate, QToolButton,
                               QVBoxLayout, QWidget)

from core import timefmt
from core.i18n import tr
from ui.icons import set_icon
from ui.theme import theme

SEARCH_FROM = 9                        # с такого числа каналов нужен поиск
COL = Qt.ItemDataRole.UserRole


class _Model(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.channels: list = []
        self.rows: list[int] = []      # номера каналов, прошедших поиск
        self.values = None
        self.physical = False          # значения уже в единицах канала
        self.decimals: dict = {}
        self.peaks: dict = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        c = self.rows[index.row()]
        if role == COL:
            return c
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return self.channels[c].name
        return None

    def reset(self, channels, text: str):
        self.beginResetModel()
        self.channels = channels
        self.peaks = {}
        words = text.lower().split()
        self.rows = [i for i, ch in enumerate(channels) if all(w in f'{ch.name} {ch.unit}'.lower() for w in words)]
        self.endResetModel()

    def value(self, c: int) -> str:
        if self.values is None or c >= len(self.values):
            return ''
        ch = self.channels[c]
        x = float(self.values[c])
        if not self.physical:
            x = ch.a * x + ch.b
        elif x != x:
            return ''
        n = self.decimals.get(c)
        if n is None and x == x:
            # Шкалы ещё нет: знаков по наибольшему значению, чтобы число не меняло вид.
            self.peaks[c] = max(self.peaks.get(c, 0.0), abs(x))
            n = timefmt.digits_for(self.peaks[c], 5)
        return timefmt.fmt_num(x) if n is None or n > 9 else timefmt.fmt_fixed(x, n)

    def touch(self):
        if self.rows:
            self.dataChanged.emit(self.index(0), self.index(len(self.rows) - 1), [Qt.ItemDataRole.DisplayRole])


class _Delegate(QStyledItemDelegate):
    """Строка списка. Полый кружок — канал скрыт."""

    def __init__(self, panel):
        super().__init__(panel)
        self._panel = panel

    def sizeHint(self, option, index):
        return QSize(theme.px(180), QFontMetrics(theme.font()).height() + theme.px(12))

    @staticmethod
    def spot(rect: QRect) -> QRect:
        """Место кружка, по которому щёлкают."""
        return QRect(rect.left(), rect.top(), theme.px(32), rect.height())

    def paint(self, p: QPainter, option, index):
        c = theme.c
        model = index.model()
        col = index.data(COL)
        ch = model.channels[col]
        r = option.rect
        p.save()
        if col == self._panel.current:
            p.fillRect(r, QColor(c.press))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            p.fillRect(r, QColor(c.hover))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = theme.channel(ch.color, col)
        d = theme.px(12)
        spot = QRectF(r.left() + theme.px(11), r.center().y() - d / 2 + 0.5, d, d)
        if ch.visible:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawEllipse(spot)
        else:
            pen = p.pen()
            pen.setColor(QColor(c.axis))
            pen.setWidthF(theme.px(2) * 0.8)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(spot.adjusted(1, 1, -1, -1))
        left = r.left() + theme.px(32)
        right = r.right() - theme.px(10)
        value, unit = model.value(col), ch.unit
        plain, bold = theme.font(), theme.font(bold=True)
        fm = QFontMetrics(plain)
        if value:
            if unit:
                w = max(fm.horizontalAdvance(unit), self._panel.unit_width)
                p.setFont(plain)
                p.setPen(QColor(c.dim))
                p.drawText(QRect(right - w, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter, unit)
            right -= self._panel.unit_width + theme.px(5) if self._panel.unit_width else 0
            w = QFontMetrics(bold).horizontalAdvance(value)
            p.setFont(bold)
            p.setPen(QColor(c.text if ch.visible else c.dim))
            p.drawText(QRect(right - w, r.top(), w + 2, r.height()), Qt.AlignmentFlag.AlignVCenter, value)
            right -= w + theme.px(8)
        p.setFont(plain)
        p.setPen(QColor(c.text if ch.visible else c.dim))
        name = fm.elidedText(ch.name, Qt.TextElideMode.ElideRight, right - left)
        p.drawText(QRect(left, r.top(), right - left, r.height()), Qt.AlignmentFlag.AlignVCenter, name)
        p.restore()


class _List(QListView):
    spotClicked = Signal(int)

    def __init__(self, panel):
        super().__init__(panel)
        self._pressed = -1

    def mousePressEvent(self, e):
        self._pressed = -1
        index = self.indexAt(e.position().toPoint())
        if index.isValid() and e.button() == Qt.MouseButton.LeftButton \
                and _Delegate.spot(self.visualRect(index)).contains(e.position().toPoint()):
            self._pressed = index.data(COL)
            self.spotClicked.emit(self._pressed)
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if self._pressed < 0:
            super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        index = self.indexAt(e.position().toPoint())
        if index.isValid() and _Delegate.spot(self.visualRect(index)).contains(e.position().toPoint()):
            self.spotClicked.emit(index.data(COL))
            return
        super().mouseDoubleClickEvent(e)


class ChannelPanel(QWidget):
    visibilityChanged = Signal()
    currentChanged = Signal(int)
    editRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.current = -1
        self.unit_width = 0
        self._model = _Model(self)
        self._list = _List(self)
        self._list.setModel(self._model)
        self._list.setItemDelegate(_Delegate(self))
        self._list.setMouseTracking(True)
        self._list.setUniformItemSizes(True)
        self._list.setSelectionMode(QListView.SelectionMode.NoSelection)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._list.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.clicked.connect(lambda i: self._pick(i.data(COL)))
        self._list.doubleClicked.connect(lambda i: self.editRequested.emit(i.data(COL)))
        self._list.spotClicked.connect(self._toggle)
        self._list.customContextMenuRequested.connect(self._menu)

        self._search = QLineEdit()
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(lambda _: self._reset())
        self._all = QToolButton()
        self._all.clicked.connect(self._toggle_all)
        self._edit = QToolButton()
        self._edit.clicked.connect(lambda: self.editRequested.emit(max(self.current, 0)))
        set_icon(self._edit, 'settings', 'dim', 20)
        top = QHBoxLayout()
        top.setContentsMargins(8, 6, 6, 6)
        top.setSpacing(4)
        top.addWidget(self._search, 1)
        top.addStretch(0)
        top.addWidget(self._all)
        top.addWidget(self._edit)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addLayout(top)
        box.addWidget(self._list, 1)
        self.retranslate()
        theme.changed.connect(self._restyle)

    def retranslate(self):
        self._search.setPlaceholderText(tr('Найти канал'))
        self._edit.setToolTip(tr('Имена, единицы, калибровка'))
        self._update_all()

    def _restyle(self):
        self._measure()
        self._list.doItemsLayout()

    def set_channels(self, channels):
        """channels — список записи; его свойства меняются здесь же."""
        self._model.values = None
        self._model.decimals = {}
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._search.setVisible(len(channels) >= SEARCH_FROM)
        self.current = -1
        self._model.channels = channels
        self._reset()

    def refresh(self):
        self._reset()

    def _reset(self):
        self._model.reset(self._model.channels, self._search.text())
        self._measure()
        self._update_all()

    def _measure(self):
        fm = QFontMetrics(theme.font())
        self.unit_width = max((fm.horizontalAdvance(c.unit) for c in self._model.channels), default=0)

    def set_values(self, values, decimals: dict | None = None, physical: bool = False):
        """Значения всех каналов: принятые или, если physical, уже пересчитанные. None — убрать."""
        if values is None and self._model.values is None:
            return
        self._model.physical = physical
        self._model.values = None if values is None else np.asarray(values, np.float64)
        if decimals is not None:
            self._model.decimals = decimals
        self._model.touch()

    def set_current(self, col: int):
        self.current = col
        self._list.viewport().update()
        if col in self._model.rows:
            self._list.scrollTo(self._model.index(self._model.rows.index(col)))

    # -- действия ----------------------------------------------------------------

    def _pick(self, col: int):
        self.set_current(-1 if col == self.current else col)
        self.currentChanged.emit(self.current)

    def _toggle(self, col: int):
        ch = self._model.channels[col]
        ch.visible = not ch.visible
        self._changed()

    def _show(self, cols, visible: bool):
        for c in cols:
            self._model.channels[c].visible = visible
        self._changed()

    def _toggle_all(self):
        rows = self._model.rows
        self._show(rows, not all(self._model.channels[c].visible for c in rows))

    def _changed(self):
        self._list.viewport().update()
        self._update_all()
        self.visibilityChanged.emit()

    def _update_all(self):
        rows = self._model.rows
        full = bool(rows) and all(self._model.channels[c].visible for c in rows)
        set_icon(self._all, 'hide' if full else 'show', 'dim', 20)
        self._all.setToolTip(tr('Скрыть все') if full else tr('Показать все'))
        self._all.setEnabled(bool(rows))

    def _menu(self, pos):
        index = self._list.indexAt(pos)
        if not index.isValid():
            return
        col = index.data(COL)
        menu = QMenu(self)
        menu.addAction(tr('Оставить только этот'), lambda: self._only(col))
        menu.addAction(tr('Показать все'), lambda: self._show(range(len(self._model.channels)), True))
        menu.addSeparator()
        menu.addAction(tr('Имя, единица, калибровка…'), lambda: self.editRequested.emit(col))
        menu.exec(self._list.viewport().mapToGlobal(pos))

    def _only(self, col: int):
        for i, ch in enumerate(self._model.channels):
            ch.visible = i == col
        self._changed()
