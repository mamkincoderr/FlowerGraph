"""Памятка: клавиши и мышь."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from core.i18n import tr
from ui.theme import theme


def _mouse() -> list:
    return [
        (tr('Колесо'), tr('масштаб времени к указателю')),
        (tr('Shift + колесо'), tr('сдвиг по времени')),
        (tr('Ctrl + колесо'), tr('масштаб величины')),
        (tr('Левая кнопка'), tr('выделить участок')),
        (tr('Правая кнопка'), tr('тянуть график; щелчок — меню')),
        (tr('Щелчок по кривой'), tr('выбрать канал')),
        (tr('Двойной щелчок'), tr('на графике — вписать по высоте, на выделенном — раскрыть, на оси времени — вся запись')),
        (tr('Ось величины'), tr('тянуть — сдвиг, колесо — масштаб, двойной щелчок — подобрать по данным')),
        (tr('Между дорожками'), tr('тянуть — высота, двойной щелчок — поровну')),
        (tr('Обзор внизу'), tr('тянуть рамку или её края')),
    ]


def _keys() -> list:
    return [
        ('← →', tr('сдвиг, с Shift — быстрее')),
        ('PgUp PgDn', tr('страница назад и вперёд')),
        ('Home End', tr('начало и конец записи')),
        ('+ −', tr('приблизить и отдалить')),
        ('Ctrl+0', tr('вся запись')),
        ('Backspace', tr('прежний вид')),
        ('F', tr('вписать по высоте')),
        ('↑ ↓', tr('сдвиг величины')),
        (tr('Пробел'), tr('раскрыть выделенное')),
        ('Ctrl+G', tr('перейти ко времени')),
        ('M', tr('поставить метку')),
        ('Ctrl+← Ctrl+→', tr('к соседней метке или разрыву')),
        ('Ctrl+F, F3', tr('найти значение, найти далее')),
        ('Ctrl+M', tr('измерения')),
        ('Ctrl+Shift+F', tr('спектр')),
        ('Ctrl+R', tr('начать или остановить запись')),
        ('Ctrl+S, Ctrl+E', tr('сохранить копию, экспорт')),
        ('Ctrl+C', tr('скопировать картинку')),
        ('Ctrl+T', tr('время суток на оси')),
    ]


class KeysDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Клавиши и мышь'))
        self.resize(theme.px(1000), theme.px(680))
        page = QWidget()
        row = QHBoxLayout(page)
        m = theme.px(18)
        row.setContentsMargins(m, m, m, m)
        row.setSpacing(theme.px(36))
        for rows in (_keys(), _mouse()):
            grid = QGridLayout()
            grid.setHorizontalSpacing(theme.px(18))
            grid.setVerticalSpacing(theme.px(10))
            for i, (key, text) in enumerate(rows):
                name = QLabel(key)
                name.setFont(theme.font(bold=True))
                about = QLabel(text)
                about.setWordWrap(True)
                grid.addWidget(name, i, 0, Qt.AlignmentFlag.AlignTop)
                grid.addWidget(about, i, 1)
            grid.setColumnStretch(1, 1)
            grid.setRowStretch(len(rows), 1)
            row.addLayout(grid, 1)
        area = QScrollArea()
        area.setWidget(page)
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(area)
