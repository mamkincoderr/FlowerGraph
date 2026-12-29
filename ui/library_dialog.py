"""Все записи папки: открыть, переименовать, убрать в корзину."""

from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLineEdit, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from core import library, timefmt
from core.fgdfile import reason
from core.i18n import count, tr
from ui.fetcher import Job
from ui.shell import show_in_folder, to_trash
from ui.theme import theme
from ui.widgets import FieldPopup, align_heads, ask, dim, tell

KEY = Qt.ItemDataRole.UserRole


class _Cell(QTableWidgetItem):
    """Ячейка, которая сортируется по числу, а не по тексту."""

    def __init__(self, text: str, order, right: bool = False):
        super().__init__(text)
        self.order = order
        self.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        if right:
            self.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def __lt__(self, other):
        return self.order < other.order


class LibraryDialog(QDialog):
    def __init__(self, folder: Path, release, parent=None):
        """release(пути) — окно отпускает файлы записи; False, если она ещё пишется."""
        super().__init__(parent)
        self.setWindowTitle(tr('Все записи'))
        self.resize(theme.px(1060), theme.px(640))
        self.path: Path | None = None
        self._folder, self._release = folder, release
        self._items: list = []
        self._job: Job | None = None
        self._search = QLineEdit()
        self._search.setPlaceholderText(tr('Найти по имени, источнику или каналу'))
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._filter)
        table = self._table = QTableWidget(0, 6)
        table.setHorizontalHeaderLabels([tr('Имя'), tr('Начало'), tr('Длительность'), tr('Размер'), tr('Каналы'), tr('Источник')])
        align_heads(table, (2, 3, 4))
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(theme.px(34))
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.itemSelectionChanged.connect(self._update)
        table.itemDoubleClicked.connect(lambda _: self._open())
        head = table.horizontalHeader()
        head.setHighlightSections(False)
        head.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSortIndicator(1, Qt.SortOrder.DescendingOrder)

        self._info = dim()
        self._buttons = {}
        row = QHBoxLayout()
        row.addWidget(self._info, 1)
        for name, text, func, key in (('folder', tr('Показать в папке'), self._show, None),
                                      ('rename', tr('Переименовать'), self._rename, 'F2'),
                                      ('trash', tr('В корзину'), self._trash, QKeySequence.StandardKey.Delete),
                                      ('open', tr('Открыть'), self._open, None)):
            b = self._buttons[name] = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(func)
            row.addWidget(b)
            if key:
                QShortcut(QKeySequence(key), table, func, context=Qt.ShortcutContext.WidgetShortcut)
        self._buttons['open'].setDefault(True)
        box = QVBoxLayout(self)
        m = theme.px(14)
        box.setContentsMargins(m, m, m, m)
        box.setSpacing(theme.px(12))
        box.addWidget(self._search)
        box.addWidget(table, 1)
        box.addLayout(row)
        self._update()
        self._scan()

    def _scan(self, select: str = ''):
        folder = self._folder
        self._info.setText(tr('Читаю папку…'))
        job = self._job = Job(lambda _: library.scan(folder) if folder.is_dir() else [], self)
        job.ready.connect(lambda items: self._fill(items, select))
        job.start()

    def _fill(self, items: list, select: str):
        self._items = items
        table = self._table
        table.setSortingEnabled(False)
        table.setRowCount(len(items))
        for r, it in enumerate(items):
            names = ', '.join(it.channels)
            cells = (_Cell(it.title, it.title.lower()),
                     _Cell(f'{timefmt.fmt_date(it.start)} {timefmt.fmt_clock(it.start, 1)}' if it.start else '', it.start),
                     _Cell(tr('идёт запись') if it.busy else timefmt.fmt_span(it.seconds) if it.seconds else '', it.seconds, True),
                     _Cell(timefmt.fmt_size(it.size), it.size, True), _Cell(str(len(it.channels) or ''), len(it.channels), True),
                     _Cell(it.source, it.source.lower()))
            for c, cell in enumerate(cells):
                cell.setData(KEY, it)
                cell.setToolTip(names if c == 4 else it.title if c == 0 else '')
                table.setItem(r, c, cell)
        table.setSortingEnabled(True)
        self._filter()
        rows = [r for r in range(table.rowCount()) if not table.isRowHidden(r)]
        found = [r for r in rows if table.item(r, 0).text() == select] or rows[:1]
        if found:
            table.selectRow(found[0])
            table.scrollToItem(table.item(found[0], 0))
        self._update()

    def _filter(self, *_):
        words = self._search.text().lower().split()
        for r in range(self._table.rowCount()):
            it = self._table.item(r, 0).data(KEY)
            text = f'{it.title} {it.source} {" ".join(it.channels)}'.lower()
            self._table.setRowHidden(r, not all(w in text for w in words))
        self._update()

    def _chosen(self) -> list:
        return [self._table.item(i.row(), 0).data(KEY) for i in self._table.selectionModel().selectedRows()
                if not self._table.isRowHidden(i.row())]

    def _update(self):
        n = len(self._chosen())
        for name, on in (('open', n == 1), ('rename', n == 1), ('folder', n == 1), ('trash', n > 0)):
            self._buttons[name].setEnabled(on)
        items = self._chosen() or self._items
        self._info.setText(f'{count(len(items), "запись|записи|записей", "recording|recordings")}, '
                           f'{timefmt.fmt_size(sum(i.size for i in items))}' if items else tr('Записей пока нет'))

    # -- действия ----------------------------------------------------------------

    def _open(self):
        chosen = self._chosen()
        if len(chosen) == 1:
            self.path = chosen[0].paths[0]
            self.accept()

    def _show(self):
        show_in_folder(self._chosen()[0].paths[0])

    def _busy(self, items) -> bool:
        """Запись, которая сейчас пишется, трогать нельзя."""
        for it in items:
            if it.busy or not self._release(it.paths):
                tell(self, tr('Запись {} ещё идёт').format(it.title))
                return True
        return False

    def _rename(self):
        chosen = self._chosen()
        if len(chosen) != 1 or self._busy(chosen):
            return
        item = chosen[0]

        def apply(text):
            name = text[0].strip()
            if name == item.title:
                return True
            try:
                library.rename(item, name)
            except ValueError:
                return False
            except OSError as e:
                tell(self, tr('Не удалось переименовать'), reason(e))
                return True
            self._scan(name)
        cell = next(c for c in self._table.selectedItems() if c.column() == 0)
        rect = self._table.visualItemRect(cell)
        FieldPopup(self, [(tr('Имя'), item.title)], apply, width=420).open_at(
            self._table.viewport().mapToGlobal(rect.bottomLeft() + QPoint(theme.px(140), 0)))

    def _trash(self):
        chosen = self._chosen()
        if not chosen:
            return
        what = chosen[0].title if len(chosen) == 1 else count(len(chosen), 'запись|записи|записей', 'recording|recordings')
        if ask(self, tr('Убрать в корзину: {}?').format(what), '', [tr('В корзину'), tr('Отмена')], default=1) or self._busy(chosen):
            return
        failed = [p for it in chosen for p in it.paths if p.exists() and not to_trash(p)]
        if failed:
            tell(self, tr('Не удалось убрать {}').format(failed[0].name))
        self._scan()

    def done(self, result):
        if self._job is not None:
            self._job.wait(5000)
        super().done(result)
