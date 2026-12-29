"""Начальный экран: запись, открытие файла, последние записи. Он же ждёт первых данных."""

from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QStackedWidget, QStyle,
                               QStyledItemDelegate, QToolButton, QVBoxLayout, QWidget)

from core import timefmt
from core.i18n import tr
from ui.icons import set_icon
from ui.theme import theme
from ui.widgets import dim

WIDTH = 640
ROWS = 7
ITEM = Qt.ItemDataRole.UserRole


def describe(item) -> tuple[str, str]:
    """Название записи и сведения о ней для списка."""
    about = []
    if item.source:
        about.append(item.source)
    if item.seconds:
        about.append(timefmt.fmt_span(item.seconds))
    about.append(timefmt.fmt_size(item.size))
    return item.title, ' · '.join(about)


class _Row(QStyledItemDelegate):
    """Слева название, справа источник, длительность и размер."""

    def sizeHint(self, option, index):
        return QSize(theme.px(200), QFontMetrics(theme.font()).height() + theme.px(16))

    def paint(self, p: QPainter, option, index):
        c = theme.c
        r = option.rect
        if option.state & (QStyle.StateFlag.State_MouseOver | QStyle.StateFlag.State_Selected):
            p.fillRect(r, QColor(c.hover))
        title, about = describe(index.data(ITEM))
        fm = QFontMetrics(theme.font())
        pad = theme.px(12)
        w = min(fm.horizontalAdvance(about), r.width() * 6 // 10)
        p.setFont(theme.font())
        p.setPen(QColor(c.dim))
        p.drawText(QRect(r.right() - pad - w, r.top(), w, r.height()), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   fm.elidedText(about, Qt.TextElideMode.ElideRight, w))
        room = r.width() - w - 3 * pad
        p.setPen(QColor(c.text))
        p.drawText(QRect(r.left() + pad, r.top(), room, r.height()), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(title, Qt.TextElideMode.ElideMiddle, room))


class StartPage(QStackedWidget):
    recordClicked = Signal()
    openClicked = Signal()
    sourceClicked = Signal()
    libraryClicked = Signal()
    cancelClicked = Signal()
    picked = Signal(object)            # путь выбранной записи

    def __init__(self, parent=None):
        super().__init__(parent)
        self._home, self._wait = QWidget(), QWidget()
        self.addWidget(self._home)
        self.addWidget(self._wait)

        self._record = QPushButton()
        self._record.setDefault(True)
        self._record.clicked.connect(self.recordClicked)
        self._open = QPushButton()
        self._open.clicked.connect(self.openClicked)
        self._source = QToolButton()
        self._source.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._source.clicked.connect(self.sourceClicked)
        self._title = dim()
        self._all = QToolButton()
        self._all.clicked.connect(self.libraryClicked)
        self._list = QListWidget()
        self._list.setItemDelegate(_Row(self._list))
        self._list.setMouseTracking(True)
        self._list.setCursor(Qt.CursorShape.PointingHandCursor)
        self._list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.itemClicked.connect(self._pick)
        self._list.itemActivated.connect(self._pick)

        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addWidget(self._record)
        buttons.addWidget(self._open)
        source = QHBoxLayout()
        source.addWidget(self._source)
        source.addStretch(1)
        head = QHBoxLayout()
        head.addWidget(self._title, 1)
        head.addWidget(self._all)
        column = QVBoxLayout()
        column.addStretch(2)
        column.addLayout(buttons)
        column.addLayout(source)
        column.addSpacing(theme.px(20))
        column.addLayout(head)
        column.addWidget(self._list)
        column.addStretch(3)
        self._column = QWidget()
        self._column.setLayout(column)
        row = QHBoxLayout(self._home)
        row.addStretch(1)
        row.addWidget(self._column)
        row.addStretch(1)

        self._message = QLabel()
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.setWordWrap(True)
        self._cancel = QPushButton()
        self._cancel.clicked.connect(self.cancelClicked)
        wait = QVBoxLayout(self._wait)
        wait.addStretch(2)
        wait.addWidget(self._message)
        wait.addSpacing(theme.px(16))
        wait.addWidget(self._cancel, 0, Qt.AlignmentFlag.AlignHCenter)
        wait.addStretch(3)

        theme.changed.connect(self._restyle)
        self._restyle()
        self.retranslate()

    def retranslate(self):
        self._record.setText('  ' + tr('Начать запись'))
        self._open.setText('  ' + tr('Открыть файл'))
        self._source.setToolTip(tr('Источник данных'))
        self._title.setText(tr('Последние записи'))
        self._all.setText(tr('Все записи'))
        self._cancel.setText(tr('Отмена'))

    def _restyle(self):
        self._column.setFixedWidth(theme.px(WIDTH))
        for b in (self._record, self._open):
            b.setFont(theme.font(1.2))
            b.setMinimumHeight(theme.px(48))
        self._message.setFont(theme.font(1.35))
        set_icon(self._record, 'record', 'on_accent', 20)
        set_icon(self._open, 'open', '', 22)
        self._fit_list()

    def set_source(self, name: str, icon: str):
        self._source.setText('  ' + name)
        set_icon(self._source, icon, 'dim', 20)

    def set_recent(self, items):
        self._list.clear()
        for item in items[:ROWS]:
            row = QListWidgetItem()
            row.setData(ITEM, item)
            row.setToolTip(str(item.paths[0]))
            self._list.addItem(row)
        for w in (self._title, self._all, self._list):
            w.setVisible(bool(items))
        self._fit_list()

    def _fit_list(self):
        self._list.setFixedHeight(self._list.count() * (QFontMetrics(theme.font()).height() + theme.px(16)) + 2)

    def _pick(self, row):
        self.picked.emit(Path(row.data(ITEM).paths[0]))

    def home(self):
        self.setCurrentWidget(self._home)

    def wait(self, text: str):
        self._message.setText(text)
        self.setCurrentWidget(self._wait)
