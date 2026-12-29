"""Экспорт записи или её участка. Идёт в стороне от окна: запись и график не останавливаются."""

import math
import re
from functools import partial
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QProgressBar, QPushButton,
                               QVBoxLayout)

from core import export, timefmt
from core.config import config
from core.i18n import count, tr
from ui.fetcher import Job
from ui.shell import show_in_folder
from ui.theme import theme
from ui.widgets import ask, dim, tell

AVERAGE = (0.0, 0.001, 0.01, 0.1, 1.0, 10.0, 60.0)
PGC_ROWS = 40_000_000                  # PowerGraph держит файл в памяти целиком


class ExportDialog(QDialog):
    def __init__(self, rec, plot, what: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Экспорт'))
        self.setMinimumWidth(theme.px(600))
        self._rec, self._plot = rec, plot
        self._job: Job | None = None
        self._done: list = []
        saved = config.get('export', default={})
        a, b = rec.span()
        v0, v1 = plot.view
        spans = [(tr('Вся запись'), (a, b)), (tr('На экране'), (max(a, v0), min(b, v1)))]
        if plot.selection and plot.selection[1] > plot.selection[0]:
            spans.insert(0, (tr('Выделенное'), plot.selection))
        shown = [i for i, c in enumerate(rec.channels) if c.visible]

        self._what = self._combo([('FlowerGraph (.fgd)', 'fgd'), ('CSV', 'csv'), ('MATLAB (.mat)', 'mat'),
                                  (tr('FlowerGraph 0.7 и старше (.fgd)'), 'old'), ('PowerGraph (.pgc)', 'pgc'),
                                  (tr('Картинка (.png)'), 'png')], what or saved.get('what', 'csv'))
        self._span = self._combo([(f'{name}: {timefmt.fmt_span(t1 - t0)}', (t0, t1)) for name, (t0, t1) in spans])
        self._cols = self._combo([(f'{name}: {len(c)}', c) for name, c in (
            (tr('Все'), list(range(len(rec.channels)))), (tr('Видимые'), shown)) if c], None)
        self._separator = self._combo([(tr('точка с запятой'), ';'), (tr('запятая'), ','), (tr('табуляция'), '\t')],
                                      saved.get('separator', ';'))
        self._decimal = self._combo([(tr('запятая'), ','), (tr('точка'), '.')], saved.get('decimal', ','))
        self._time = self._combo([(tr('секунды от начала'), 's'), (tr('миллисекунды от начала'), 'ms'), (tr('дата и время'), 'clock')],
                                 saved.get('time', 's'))
        self._average = self._combo([(timefmt.fmt_span(x) if x else tr('нет'), x) for x in AVERAGE], saved.get('average', 0.0))
        self._extremes = QCheckBox(tr('ещё минимум и максимум интервала'))
        self._extremes.setChecked(saved.get('extremes', False))
        self._split = QCheckBox(tr('делить на файлы по размеру листа Excel'))
        self._split.setChecked(saved.get('split', True))
        self._info = dim()
        self._info.setWordWrap(True)
        self._bar = QProgressBar()
        self._bar.setRange(0, 1000)
        self._bar.setTextVisible(False)
        self._bar.hide()

        form = self._form = QFormLayout()
        form.setVerticalSpacing(theme.px(10))
        form.setHorizontalSpacing(theme.px(16))
        for label, w in ((tr('Формат'), self._what), (tr('Участок'), self._span), (tr('Каналы'), self._cols),
                         (tr('Разделитель'), self._separator), (tr('Дробная часть'), self._decimal), (tr('Время'), self._time),
                         (tr('Усреднить'), self._average), ('', self._extremes), ('', self._split)):
            form.addRow(label, w)
        self._save = QPushButton(tr('Сохранить…'))
        self._save.setDefault(True)
        self._save.clicked.connect(self._start)
        self._folder = QPushButton(tr('Показать в папке'))
        self._folder.setAutoDefault(False)
        self._folder.clicked.connect(lambda: show_in_folder(self._done[0]))
        self._folder.hide()
        self._cancel = QPushButton(tr('Закрыть'))
        self._cancel.setAutoDefault(False)
        self._cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(self._folder)
        row.addStretch(1)
        row.addWidget(self._save)
        row.addWidget(self._cancel)
        box = QVBoxLayout(self)
        m = theme.px(18)
        box.setContentsMargins(m, m, m, theme.px(14))
        box.setSpacing(theme.px(14))
        box.addLayout(form)
        box.addWidget(self._info)
        box.addWidget(self._bar)
        box.addStretch(1)
        box.addLayout(row)
        for w in (self._what, self._span, self._cols, self._average):
            w.currentIndexChanged.connect(self._update)
        for w in (self._extremes, self._split):
            w.toggled.connect(self._update)
        self._update()

    @staticmethod
    def _combo(items, value=None) -> QComboBox:
        box = QComboBox()
        for text, data in items:
            box.addItem(text, data)
        for i in range(box.count()):
            if value is not None and box.itemData(i) == value:
                box.setCurrentIndex(i)
        return box

    def _update(self):
        """Показать только нужное выбранному формату и оценить размер."""
        what = self._what.currentData()
        csv = what == 'csv'
        for w in (self._separator, self._decimal, self._time, self._average):
            self._form.setRowVisible(w, csv)
        self._form.setRowVisible(self._extremes, csv and (self._average.currentData() > 0 or self._rec.averaged > 0))
        for w in (self._span, self._cols):
            self._form.setRowVisible(w, what != 'png')
        rows = self._rows()
        self._form.setRowVisible(self._split, csv and rows > export.EXCEL_ROWS)
        self._info.setVisible(what != 'png')
        if what != 'png':
            text = count(rows, 'строка|строки|строк', 'row|rows') if rows < 1000 else \
                timefmt.fmt_num(rows, 12) + ' ' + count(rows, 'строка|строки|строк', 'row|rows').split(' ', 1)[1]
            self._info.setText(f'{text}, ≈ {timefmt.fmt_size(self._size(rows))}')
        most = {'pgc': PGC_ROWS, 'mat': export.MAT_LIMIT // max(8, 4 * len(self._cols.currentData()))}.get(what, rows)
        self._save.setEnabled(0 < rows <= most)
        if rows > most:
            self._info.setText(tr('Участок слишком велик: {}. Выделите меньший').format(timefmt.fmt_size(self._size(rows))))
        self.adjustSize()

    def _rows(self) -> int:
        t0, t1 = self._span.currentData()
        rows = export.count_rows(self._rec, t0, t1)
        average = self._average.currentData() if self._what.currentData() == 'csv' else 0
        return min(rows, int((t1 - t0) / average) + 1) if average else rows

    def _size(self, rows: int) -> float:
        n = len(self._cols.currentData())
        what = self._what.currentData()
        if what == 'csv':
            extra = 3 if self._extremes.isChecked() and self._form.isRowVisible(self._extremes) else 1
            return rows * (11 + 8.5 * n * extra)
        if what in ('pgc', 'mat'):
            return rows * (2 * n if what == 'pgc' else 8 + 4 * n)
        share = rows * n / max(1, self._rec.rows * len(self._rec.channels))
        return self._rec.size * share * (2.5 if what == 'old' else 1)

    # -- сохранение ------------------------------------------------------------------

    def _start(self):
        if self._job is not None:
            self._job.cancel()
            return
        what = self._what.currentData()
        suffix, kind = {'csv': ('.csv', 'CSV (*.csv *.txt)'), 'png': ('.png', 'PNG (*.png)'), 'mat': ('.mat', 'MATLAB (*.mat)'),
                        'pgc': ('.pgc', 'PowerGraph (*.pgc)')}.get(what, ('.fgd', 'FlowerGraph (*.fgd)'))
        t0, t1 = self._span.currentData()
        a, b = self._rec.span()
        name = re.sub(r'[\\/:*?"<>|]', '_', self._rec.title)
        if what in ('fgd', 'old') or t0 > a or t1 < b:
            name += tr('_копия') if t0 <= a and t1 >= b else tr('_участок')
        folder = config.get('export', 'folder') or str(self._rec.path.parent)
        target, _ = QFileDialog.getSaveFileName(self, tr('Сохранить'), str(Path(folder) / (name + suffix)), kind)
        if not target:
            return
        asked = target = Path(target)
        if target.suffix.lower() not in ((suffix, '.txt') if what == 'csv' else (suffix,)):
            target = target.with_name(target.name + suffix)
        if target in {p.path for p in self._rec.parts}:
            tell(self, tr('Этот файл сейчас открыт, выберите другое имя'))
            return
        # Про само имя уже спросила система, про дописанное и про следующие файлы таблицы она не знает.
        parts = math.ceil(self._rows() / export.EXCEL_ROWS) if what == 'csv' and self._split.isChecked() else 1
        there = [f.name for f in (export.part_name(target, i) for i in range(parts))
                 if f != asked and f.exists()]
        if there and ask(self, tr('Файл {} уже есть').format(there[0]), '', [tr('Заменить'), tr('Отмена')], 1):
            return
        self._keep(target)
        if what == 'png':
            ok = self._plot.image(2.0).save(str(target))
            self._finish([target]) if ok else self._fail(tr('Не удалось записать файл'))
            return
        cols = self._cols.currentData()
        if what == 'csv':
            options = export.CsvOptions(self._separator.currentData(), self._decimal.currentData(), self._time.currentData(),
                                        average=self._average.currentData(), extremes=self._extremes.isChecked(),
                                        split=export.EXCEL_ROWS if self._split.isChecked() else 0)
            work = partial(export.save_csv, self._rec, target, cols, t0, t1, options)
        else:
            work = {'fgd': partial(export.save_fgd, self._rec, target, t0, t1, cols),
                    'old': partial(export.save_old_fgd, self._rec, target, t0, t1, cols),
                    'mat': partial(export.save_mat, self._rec, target, t0, t1, cols),
                    'pgc': partial(export.save_pgc, self._rec, target, t0, t1, cols)}[what]
        job = self._job = Job(lambda step: work(progress=step), self)
        job.progress.connect(lambda x: self._bar.setValue(round(x * 1000)))
        job.ready.connect(lambda files: self._finish(files if isinstance(files, list) else [files]))
        job.failed.connect(self._fail)
        self._bar.setValue(0)
        self._bar.show()
        self._folder.hide()
        self._save.setText(tr('Прервать'))
        self._lock(False)
        job.start()

    def _lock(self, on: bool):
        for i in range(self._form.rowCount()):
            self._form.itemAt(i, QFormLayout.ItemRole.FieldRole).widget().setEnabled(on)

    def _keep(self, target: Path):
        for name, value in (('what', self._what.currentData()), ('separator', self._separator.currentData()),
                            ('decimal', self._decimal.currentData()), ('time', self._time.currentData()),
                            ('average', self._average.currentData()), ('extremes', self._extremes.isChecked()),
                            ('split', self._split.isChecked()), ('folder', str(target.parent))):
            config.set('export', name, value=value)

    def _reset(self):
        self._job = None
        self._bar.hide()
        self._save.setText(tr('Сохранить…'))
        self._lock(True)

    def _finish(self, files: list):
        self._reset()
        self._done = files
        size = sum(f.stat().st_size for f in files)
        names = files[0].name if len(files) == 1 else f'{files[0].name} … {files[-1].name}'
        self._info.setText(f'{tr("Готово")}: {names}, {timefmt.fmt_size(size)}')
        self._info.show()
        self._folder.show()

    def _fail(self, text: str):
        cancelled = self._job is not None and self._job.cancelled
        self._reset()
        self._info.setText(tr('Прервано') if cancelled else tr('Не сохранено') + f': {text}')
        self._info.show()

    def reject(self):
        if self._job is not None:
            self._job.cancel()
            self._job.wait(10000)
        super().reject()
