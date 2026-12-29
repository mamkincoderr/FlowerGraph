"""Поиск места, где канал перешёл заданный уровень. Ищет по всей записи, а не только на экране."""

from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QToolButton, QWidget

from core import timefmt
from core.i18n import tr
from ui.icons import set_icon
from ui.theme import theme
from ui.widgets import dim


class FindBar(QWidget):
    def __init__(self, plot, fetcher, parent=None):
        super().__init__(parent)
        self._plot = plot
        self._fetcher = fetcher
        self._rec = None
        self._at = None                # последнее найденное место
        self._channel = QComboBox()
        self._channel.currentIndexChanged.connect(self._new_place)
        self._way = QComboBox()
        self._way.addItems(['', ''])
        self._way.currentIndexChanged.connect(self._new_place)
        self._level = QLineEdit()
        self._level.returnPressed.connect(lambda: self.step(True))
        self._level.textEdited.connect(self._new_place)
        self._unit = dim()
        self._answer = dim()
        self._prev, self._next, self._close = QToolButton(), QToolButton(), QToolButton()
        self._prev.clicked.connect(lambda: self.step(False))
        self._next.clicked.connect(lambda: self.step(True))
        self._close.clicked.connect(self.hide)
        set_icon(self._prev, 'left', 'dim', 20)
        set_icon(self._next, 'right', 'dim', 20)
        set_icon(self._close, 'close', 'dim', 18)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 5, 6, 5)
        row.setSpacing(8)
        for w in (self._channel, self._way, self._level, self._unit, self._prev, self._next, self._answer):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self._close)
        fetcher.ready.connect(self._on_ready)
        theme.changed.connect(self._restyle)
        self._restyle()
        self.hide()

    def retranslate(self):
        self._way.setItemText(0, tr('выше'))
        self._way.setItemText(1, tr('ниже'))
        self._level.setPlaceholderText(tr('Уровень'))
        self._prev.setToolTip(tr('Найти раньше') + ' (Shift+F3)')
        self._next.setToolTip(tr('Найти далее') + ' (F3)')
        self._close.setToolTip(tr('Закрыть'))

    def _restyle(self):
        self._level.setFixedWidth(theme.px(110))
        self._channel.setMinimumWidth(theme.px(170))

    def set_recording(self, rec):
        """Сменилась запись или свойства её каналов."""
        self._rec = rec
        self._at = None
        i = self._channel.currentIndex()
        self._channel.blockSignals(True)
        self._channel.clear()
        for ch in rec.channels if rec else []:
            self._channel.addItem(ch.name)
        self._channel.setCurrentIndex(i if 0 <= i < self._channel.count() else 0)
        self._channel.blockSignals(False)
        self._new_place()

    def _new_place(self, *_):
        self._at = None
        self._answer.setText('')
        self._level.setStyleSheet('')
        i = self._channel.currentIndex()
        self._unit.setText(self._rec.channels[i].unit if self._rec and 0 <= i < len(self._rec.channels) else '')

    def open(self):
        if self._plot.current >= 0:
            self._channel.setCurrentIndex(self._plot.current)
        self.show()
        self._level.setFocus()
        self._level.selectAll()

    def step(self, forward: bool):
        if self._rec is None:
            return
        if not self.isVisible() or not self._level.text().strip():
            self.open()
            return
        col = self._channel.currentIndex()
        ch = self._rec.channels[col]
        try:
            level = timefmt.parse_number(self._level.text())
        except ValueError:
            self._level.setStyleSheet(f'border-color: {theme.c.bad};')
            return
        above = self._way.currentIndex() == 0
        # Поиск идёт по принятым числам: уровень пересчитывается обратно, при отрицательном множителе сторона меняется.
        if not ch.a:
            return
        a, b = self._plot.view
        start = self._at if self._at is not None else (a if forward else b)
        self._answer.setText('…')
        self._fetcher.ask('find', partial(self._rec.find, col, above == (ch.a > 0), (level - ch.b) / ch.a, start, forward),
                          (self._rec, col))

    def _on_ready(self, kind, tag, t):
        if kind != 'find' or tag[0] is not self._rec:
            return
        if t is None:
            self._answer.setText(tr('больше нет') if self._at is not None else tr('не найдено'))
            return
        self._at = t
        self._answer.setText(self._plot.moment(t))
        self._plot.select(t, t)
        self._plot.go_to(t)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.hide()
            self._plot.setFocus()
        else:
            super().keyPressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.c.page))
        p.fillRect(0, self.height() - 1, self.width(), 1, QColor(theme.c.line))
