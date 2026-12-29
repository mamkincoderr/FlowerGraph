"""Каналы одной таблицей: цвет, имя, единица, множитель и сдвиг. Справа — что показывает канал с такой калибровкой."""

import math

import numpy as np
from PySide6.QtCore import QPoint, QSize, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QMenu, QPushButton, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout)

from core import calib_file, timefmt
from core.fgdfile import reason
from core.i18n import get_lang, tr
from ui.measure_panel import spot
from ui.theme import theme
from ui.widgets import FieldPopup, align_heads, tell

UNITS = ('', 'В', 'мВ', 'мкВ', 'кВ', 'А', 'мА', 'мкА', 'Вт', 'кВт', 'В·А', 'Ом', 'кОм', 'МОм', 'Гц', 'кГц', 'МГц', '°C', 'К',
         'Па', 'кПа', 'МПа', 'бар', 'Н', 'Н·м', 'м/с', 'об/мин', 'рад', '°', '%', 'дБ', 'с', 'мс', 'мкс')
UNITS_EN = ('', 'V', 'mV', 'µV', 'kV', 'A', 'mA', 'µA', 'W', 'kW', 'VA', 'Ω', 'kΩ', 'MΩ', 'Hz', 'kHz', 'MHz', '°C', 'K',
            'Pa', 'kPa', 'MPa', 'bar', 'N', 'N·m', 'm/s', 'rpm', 'rad', '°', '%', 'dB', 's', 'ms', 'µs')
COLOR, NAME, UNIT, A, B, NOW = range(6)
KEY = Qt.ItemDataRole.UserRole


class _Unit(QStyledItemDelegate):
    """Единица: из списка или своя."""

    def createEditor(self, parent, option, index):
        box = QComboBox(parent)
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        box.addItems(UNITS_EN if get_lang() == 'en' else UNITS)
        box.setMaxVisibleItems(16)
        box.activated.connect(lambda _: self.commitData.emit(box))
        return box

    def setEditorData(self, editor, index):
        editor.setCurrentText(index.data() or '')

    def setModelData(self, editor, model, index):
        model.setData(index, editor.currentText().strip())


class ChannelDialog(QDialog):
    def __init__(self, rec, col: int, span: tuple, parent=None):
        """span — участок, по которому считается показание: выделенное, видимое или последняя секунда."""
        super().__init__(parent)
        self.setWindowTitle(tr('Каналы'))
        self.resize(theme.px(820), theme.px(min(760, 210 + 36 * len(rec.channels))))
        self._rec = rec
        stats = rec.stats(tuple(range(len(rec.channels))), *span)
        self._mean = stats.mean if stats is not None else np.full(len(rec.channels), np.nan)
        table = self._table = QTableWidget(len(rec.channels), 6)
        table.setHorizontalHeaderLabels(['', tr('Имя'), tr('Единица'), tr('Множитель'), tr('Сдвиг'), tr('Показывает')])
        align_heads(table, (NOW,))
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(theme.px(36))
        table.setShowGrid(False)
        table.setIconSize(QSize(theme.px(16), theme.px(16)))
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers)
        table.setItemDelegateForColumn(UNIT, _Unit(table))
        head = table.horizontalHeader()
        head.setHighlightSections(False)
        head.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        head.setSectionResizeMode(NAME, QHeaderView.ResizeMode.Stretch)
        for i, w in ((COLOR, 44), (UNIT, 110), (A, 130), (B, 130), (NOW, 150)):
            head.resizeSection(i, theme.px(w))
        for i, ch in enumerate(rec.channels):
            color = QTableWidgetItem(spot(theme.channel(ch.color, i), 14), '')
            color.setData(KEY, ch.color)
            color.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            color.setToolTip(tr('Цвет'))
            now = QTableWidgetItem()
            now.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            now.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for j, item in ((COLOR, color), (NAME, QTableWidgetItem(ch.name)), (UNIT, QTableWidgetItem(ch.unit)),
                            (A, QTableWidgetItem(_text(ch.a))), (B, QTableWidgetItem(_text(ch.b))), (NOW, now)):
                table.setItem(i, j, item)
            self._show(i)
        table.itemChanged.connect(self._on_change)
        table.cellClicked.connect(self._on_click)
        table.selectRow(max(0, col))
        table.scrollToItem(table.item(max(0, col), NAME))

        tools = QHBoxLayout()
        self._points = self._button(tr('По двум точкам…'), self._two_points)
        for text, func in ((tr('Принять за ноль'), self._zero), (tr('Загрузить .cal…'), self._load), (tr('Сохранить .cal…'), self._save)):
            tools.addWidget(self._button(text, func))
        tools.insertWidget(0, self._points)
        tools.addStretch(1)
        buttons = QDialogButtonBox()
        buttons.addButton(tr('Готово'), QDialogButtonBox.ButtonRole.AcceptRole).setDefault(True)
        buttons.addButton(tr('Отмена'), QDialogButtonBox.ButtonRole.RejectRole).setAutoDefault(False)
        buttons.accepted.connect(self._finish)
        buttons.rejected.connect(self.reject)
        box = QVBoxLayout(self)
        m = theme.px(14)
        box.setContentsMargins(m, m, m, m)
        box.setSpacing(theme.px(12))
        box.addWidget(table, 1)
        box.addLayout(tools)
        box.addWidget(buttons)

    @staticmethod
    def _button(text, func) -> QPushButton:
        b = QPushButton(text)
        b.setAutoDefault(False)
        b.clicked.connect(func)
        return b

    # -- таблица ------------------------------------------------------------------

    def _number(self, row: int, col: int) -> float:
        try:
            x = timefmt.parse_number(self._table.item(row, col).text())
        except ValueError:
            return math.nan
        return x if math.isfinite(x) else math.nan

    def _set(self, row: int, a: float, b: float):
        self._table.item(row, A).setText(_text(a))
        self._table.item(row, B).setText(_text(b))

    def _now(self, row: int) -> float:
        return self._number(row, A) * float(self._mean[row]) + self._number(row, B)

    def _show(self, row: int):
        y, unit = self._now(row), self._table.item(row, UNIT).text()
        if abs(y) < 1e-8 * abs(self._number(row, B)):        # остаток от округления сдвига
            y = 0.0
        text = f'{timefmt.fmt_num(y)} {unit}'.strip() if math.isfinite(y) else '—'
        self._table.item(row, NOW).setText(text)

    def _on_change(self, item):
        if item.column() in (A, B):
            bad = not math.isfinite(self._number(item.row(), item.column())) or \
                (item.column() == A and self._number(item.row(), A) == 0)
            self._table.blockSignals(True)
            item.setForeground(QColor(theme.c.bad if bad else theme.c.text))
            self._table.blockSignals(False)
        if item.column() in (A, B, UNIT):
            self._table.blockSignals(True)
            self._show(item.row())
            self._table.blockSignals(False)

    def _on_click(self, row: int, col: int):
        if col != COLOR:
            return
        menu = QMenu(self)
        for i, value in enumerate(theme.c.channels):
            menu.addAction(spot(QColor(value), 16), '', lambda i=i: self._paint(row, f'#{i}'))
        menu.addSeparator()
        menu.addAction(tr('Другой…'), lambda: self._other_color(row))
        rect = self._table.visualItemRect(self._table.item(row, COLOR))
        menu.exec(self._table.viewport().mapToGlobal(rect.bottomLeft()))

    def _paint(self, row: int, stored: str):
        item = self._table.item(row, COLOR)
        item.setData(KEY, stored)
        item.setIcon(spot(theme.channel(stored, row), 14))

    def _other_color(self, row: int):
        now = theme.channel(self._table.item(row, COLOR).data(KEY), row)
        color = QColorDialog.getColor(now, self, tr('Цвет'))
        if color.isValid():
            self._paint(row, color.name())

    # -- калибровка -----------------------------------------------------------------

    def _zero(self):
        """Нынешнее показание станет нулём."""
        row = self._table.currentRow()
        if row >= 0 and math.isfinite(self._now(row)):
            self._set(row, self._number(row, A), self._number(row, B) - self._now(row))

    def _two_points(self):
        row = self._table.currentRow()
        a, b = self._number(row, A), self._number(row, B)
        if row < 0 or not math.isfinite(a * b) or a == 0:
            return

        def apply(text):
            try:
                shown1, true1, shown2, true2 = (timefmt.parse_number(x) for x in text)
            except ValueError:
                return False
            x1, x2 = (shown1 - b) / a, (shown2 - b) / a
            if x1 == x2 or true1 == true2:
                return False
            k = (true2 - true1) / (x2 - x1)
            self._set(row, k, true1 - k * x1)

        now = timefmt.fmt_num(self._now(row), 5, False) if math.isfinite(self._now(row)) else ''
        popup = FieldPopup(self, [(tr('Показывает') + ' 1', '0'), (tr('Должно быть') + ' 1', '0'),
                                  (tr('Показывает') + ' 2', now), (tr('Должно быть') + ' 2', now)], apply, width=120)
        popup.open_at(self._points.mapToGlobal(QPoint(0, -theme.px(190))))

    def _load(self):
        name, _ = QFileDialog.getOpenFileName(self, tr('Загрузить калибровку'), self._folder(), tr('Калибровка') + ' (*.cal)')
        if not name:
            return
        found = calib_file.load_calibration(name)
        if not found:
            tell(self, tr('В файле нет калибровки'))
            return
        for row, d in enumerate(found[:self._table.rowCount()]):
            self._table.item(row, NAME).setText(d['name'])
            self._table.item(row, UNIT).setText(d['unit'])
            self._set(row, d['coeff'], d['offset'])

    def _save(self):
        name, _ = QFileDialog.getSaveFileName(self, tr('Сохранить калибровку'), self._folder(self._rec.title + '.cal'),
                                              tr('Калибровка') + ' (*.cal)')
        if not name or not self._check():
            return
        rows = range(self._table.rowCount())
        text = lambda col: [self._table.item(r, col).text() for r in rows]
        try:
            calib_file.save_calibration(name, text(NAME), text(UNIT), [self._number(r, A) for r in rows],
                                        [self._number(r, B) for r in rows])
        except OSError as e:
            tell(self, tr('Файл не сохранён'), reason(e))

    def _folder(self, name: str = '') -> str:
        return str(self._rec.path.parent / name)

    # -- итог -------------------------------------------------------------------------

    def _check(self) -> bool:
        """Все числа верны; иначе показать первое неверное."""
        for row in range(self._table.rowCount()):
            for col in (A, B):
                x = self._number(row, col)
                if not math.isfinite(x) or (col == A and x == 0):
                    self._table.setCurrentCell(row, col)
                    self._table.editItem(self._table.item(row, col))
                    return False
        return True

    def _finish(self):
        self._table.setFocus()                   # закончить правку открытой ячейки
        if self._check():
            self.accept()

    def apply(self):
        for row, ch in enumerate(self._rec.channels):
            cell = lambda col: self._table.item(row, col).text().strip()
            ch.color = self._table.item(row, COLOR).data(KEY) or ''
            ch.name, ch.unit = cell(NAME) or ch.key or f'{row + 1}', cell(UNIT)
            ch.a, ch.b = self._number(row, A), self._number(row, B)


def _text(x: float) -> str:
    return timefmt.fmt_num(x, 9, False)
