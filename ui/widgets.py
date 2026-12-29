"""Общие мелочи окна: полоса сообщений, всплывающие поля ввода, вопросы."""

from PySide6.QtCore import QEvent, QPoint, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton,
                               QSizePolicy, QSplitter, QToolButton, QWidget)

from core.i18n import tr
from ui.icons import pixmap, set_icon
from ui.theme import theme

RANK = {'bad': 3, 'warn': 2, 'busy': 1, 'info': 0}


class Line(QLabel):
    """Строка, которая в тесном месте укорачивается многоточием, а целиком видна в подсказке."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full = ''
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str):
        self._full = text
        self._fit()

    def text(self) -> str:
        return self._full

    def _fit(self):
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, self.width())
        super().setText(shown)
        self.setToolTip(self._full if shown != self._full else '')

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.FontChange:
            self._fit()


class Banner(QFrame):
    """Полоса над графиком. Сообщений может быть несколько, видно самое важное."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: dict = {}
        self._shown = None
        self._icon = QLabel()
        self._text = Line()
        self._bar = QProgressBar()
        self._bar.setTextVisible(False)
        self._bar.setRange(0, 1000)
        self._button = QPushButton()
        self._button.clicked.connect(self._act)
        self._close = QToolButton()
        self._close.clicked.connect(lambda: self.drop(self._shown))
        set_icon(self._close, 'close', 'dim', 18)
        row = QHBoxLayout(self)
        row.setSpacing(10)
        row.addWidget(self._icon)
        row.addWidget(self._text, 1)
        row.addWidget(self._bar)
        row.addWidget(self._button)
        row.addWidget(self._close)
        theme.changed.connect(self._restyle)
        self._restyle()
        self.hide()

    def _restyle(self):
        px = theme.px
        self.layout().setContentsMargins(px(12), px(5), px(6), px(5))
        self._bar.setFixedWidth(px(180))
        self._show()

    def say(self, key: str, text: str, kind: str = 'warn', button: str = '', action=None, closable: bool = True,
            progress: float | None = None):
        """kind: bad — ошибка, warn — внимание, busy — идёт работа, info — к сведению."""
        self._items.pop(key, None)
        self._items[key] = (text, kind, button, action, closable, progress)
        self._show()

    def drop(self, key):
        if self._items.pop(key, None) is not None:
            self._show()

    def has(self, key) -> bool:
        return key in self._items

    def _show(self):
        if not self._items:
            self._shown = None
            self.hide()
            return
        key = max(reversed(list(self._items)), key=lambda k: RANK[self._items[k][1]])
        self._shown = key
        text, kind, button, _, closable, progress = self._items[key]
        name, color = {'bad': ('warn', theme.c.bad), 'warn': ('warn', theme.c.warn),
                       'busy': ('refresh', theme.c.dim), 'info': ('check', theme.c.accent)}[kind]
        self._icon.setPixmap(pixmap(name, theme.px(20), color, self.devicePixelRatioF()))
        self._text.setText(text)
        self._bar.setVisible(progress is not None)
        self._bar.setValue(round((progress or 0) * 1000))
        self._button.setVisible(bool(button))
        self._button.setText(button)
        self._close.setVisible(closable)
        self.show()

    def _act(self):
        action = self._items.get(self._shown, (None,) * 4)[3]
        if action:
            action()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.c.surface))
        p.fillRect(0, self.height() - 1, self.width(), 1, QColor(theme.c.line))


class FieldPopup(QFrame):
    """Поля ввода прямо у места щелчка. Enter — принять, Esc — оставить как было."""
    closed = Signal()

    def __init__(self, parent, fields, accept, *, keep: bool = False, delete=None, width: int = 210):
        """accept(список строк) возвращает False, если введено неверно. keep — принять и при щелчке мимо."""
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setObjectName('popup')
        self.setStyleSheet(f'#popup {{ background: {theme.c.surface}; border: 1px solid {theme.c.axis}; }}')
        self._accept, self._keep, self._over = accept, keep, False
        grid = QGridLayout(self)
        m = theme.px(8)
        grid.setContentsMargins(m, m, m, m)
        self._edits = []
        for i, (label, text) in enumerate(fields):
            edit = QLineEdit(text)
            edit.setMinimumWidth(theme.px(width))
            edit.returnPressed.connect(self._enter)
            edit.textEdited.connect(lambda _, e=edit: _mark_bad(e, False))
            edit.installEventFilter(self)
            if label and len(fields) > 1:
                grid.addWidget(QLabel(label), i, 0)
            elif label:
                edit.setPlaceholderText(label)
            grid.addWidget(edit, i, 1)
            self._edits.append(edit)
        if delete:
            trash = QToolButton()
            trash.setToolTip(tr('Удалить'))
            set_icon(trash, 'trash', 'dim', 20)
            trash.clicked.connect(lambda: (self._finish(), delete()))
            grid.addWidget(trash, 0, 2)
        self._edits[0].selectAll()

    def open_at(self, point: QPoint):
        """Рядом с указателем, но целиком на экране."""
        self.adjustSize()
        screen = (QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()).availableGeometry()
        x = min(max(point.x() - self.width() // 3, screen.left()), screen.right() - self.width())
        y = min(point.y() + theme.px(10), screen.bottom() - self.height())
        self.move(x, y)
        self.show()
        self._edits[0].setFocus()

    def _finish(self):
        self._over = True
        self.close()

    def _enter(self):
        if self._accept([e.text() for e in self._edits]) is False:
            for e in self._edits:
                _mark_bad(e, True)
            return
        self._finish()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self._finish()
            return True
        return super().eventFilter(obj, event)

    def closeEvent(self, e):
        if not self._over and self._keep:
            self._over = True
            self._accept([x.text() for x in self._edits])
        self.closed.emit()
        super().closeEvent(e)


def _mark_bad(edit: QLineEdit, bad: bool):
    edit.setStyleSheet(f'border-color: {theme.c.bad};' if bad else '')


def ask(parent, text: str, detail: str, buttons: list, default: int = 0) -> int:
    """Вопрос с готовыми ответами. Возвращает номер ответа, закрытие окна — последний."""
    box = QMessageBox(parent)
    box.setWindowTitle('FlowerGraph')
    box.setText(text)
    box.setInformativeText(detail)
    made = [box.addButton(b, QMessageBox.ButtonRole.RejectRole if i == len(buttons) - 1 else QMessageBox.ButtonRole.AcceptRole)
            for i, b in enumerate(buttons)]
    box.setDefaultButton(made[default])
    box.setEscapeButton(made[-1])
    box.exec()
    return made.index(box.clickedButton()) if box.clickedButton() in made else len(buttons) - 1


def tell(parent, text: str, detail: str = ''):
    box = QMessageBox(parent)
    box.setWindowTitle('FlowerGraph')
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(text)
    box.setInformativeText(detail[:1].upper() + detail[1:])
    box.exec()


def dim(text: str = '') -> QLabel:
    """Второстепенная подпись."""
    label = QLabel(text)
    label.setProperty('dim', True)
    return label


def align_heads(table, right=()):
    """Заголовки столбцов над своими значениями: числа справа, остальное слева."""
    for i in range(table.columnCount()):
        side = Qt.AlignmentFlag.AlignRight if i in right else Qt.AlignmentFlag.AlignLeft
        table.horizontalHeaderItem(i).setTextAlignment(side | Qt.AlignmentFlag.AlignVCenter)


class SideSplit(QSplitter):
    """Главная часть и боковая. Размер боковой при растягивании окна прежний, его меняет только пользователь."""

    def __init__(self, orientation, main: QWidget, side: QWidget, share: float = 0.38):
        super().__init__(orientation)
        self.size_kept = 0.0           # размер боковой части при масштабе 100 %; 0 — по содержимому
        self._side = side
        self._share = share            # больше этой доли боковая сама не занимает
        self.addWidget(main)
        self.addWidget(side)
        self.setCollapsible(0, False)
        self.setCollapsible(1, False)
        self.splitterMoved.connect(self._keep)
        theme.changed.connect(self.place)

    def _keep(self):
        self.size_kept = round(self.sizes()[1] / theme.scale, 1)

    def place(self):
        across = self.orientation() == Qt.Orientation.Horizontal
        total = (self.width() if across else self.height()) - self.handleWidth()
        hint = self._side.sizeHint()
        if self.size_kept:
            size = min(round(self.size_kept * theme.scale), total // 2)
        else:
            size = min(hint.width() if across else hint.height(), round(total * self._share))
        self.setSizes([total - size, size])

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.place()


class Spring(QWidget):
    """Пустое место, отодвигающее остальное к краю панели."""

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
