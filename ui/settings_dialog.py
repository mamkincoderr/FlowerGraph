"""Настройки записи и вида."""

from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
                               QToolButton, QVBoxLayout)

from core import timefmt
from core.config import config
from core.i18n import get_lang, tr
from core.places import recordings_dir
from ui.icons import set_icon
from ui.theme import SCALES, theme
from ui.widgets import dim

SPLIT = (900.0, 3600.0, 21600.0, 86400.0, 0.0)
AVERAGE = (0.0, 0.01, 0.1, 1.0, 10.0, 60.0)
KEEP = (0.0, 3600.0, 86400.0, 3 * 86400.0, 7 * 86400.0, 30 * 86400.0)


def _combo(items, value) -> QComboBox:
    box = QComboBox()
    for text, data in items:
        box.addItem(text, data)
    i = box.findData(value)
    if i < 0:
        box.addItem(str(value), value)
        i = box.count() - 1
    box.setCurrentIndex(i)
    return box


class SettingsDialog(QDialog):
    def __init__(self, recording: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Настройки'))
        self.setMinimumWidth(theme.px(620))
        self._folder = QLineEdit(str(config.get('record', 'folder') or recordings_dir()))
        pick = QToolButton()
        pick.setToolTip(tr('Выбрать папку'))
        set_icon(pick, 'folder', 'dim', 20)
        pick.clicked.connect(self._pick_folder)
        self._split = _combo([(timefmt.fmt_span(s) if s else tr('не делить'), s) for s in SPLIT],
                             config.get('record', 'split', default=3600.0))
        self._average = _combo([(timefmt.fmt_span(s) if s else tr('нет, писать все отсчёты'), s) for s in AVERAGE],
                               config.get('record', 'average', default=0.0))
        self._keep = _combo([(tr('последние {}').format(timefmt.fmt_span(s)) if s else tr('всё'), s) for s in KEEP],
                            config.get('record', 'keep', default=0.0))
        self._theme = _combo([(tr('Как в системе'), 'auto'), (tr('Светлая'), 'light'), (tr('Тёмная'), 'dark')],
                             config.get('ui', 'theme', default='auto'))
        self._scale = _combo([(f'{s} %', s / 100) for s in SCALES], config.get('ui', 'scale', default=1.0))
        self._language = _combo([('Русский', 'ru'), ('English', 'en')], get_lang())
        self._average.setToolTip(tr('В каждом интервале сохраняются среднее, минимум, максимум и СКО'))
        self._keep.setToolTip(tr('Более старые части текущей записи удаляются'))
        for w in (self._folder, pick, self._split, self._average, self._keep):
            w.setEnabled(not recording)

        row = QHBoxLayout()
        row.addWidget(self._folder, 1)
        row.addWidget(pick)
        form = QFormLayout()
        form.setVerticalSpacing(theme.px(10))
        form.setHorizontalSpacing(theme.px(16))
        form.addRow(tr('Папка записей'), row)
        form.addRow(tr('Новый файл каждые'), self._split)
        form.addRow(tr('Усреднять при записи'), self._average)
        form.addRow(tr('Хранить'), self._keep)
        if recording:
            form.addRow('', dim(tr('Во время записи эти настройки не меняются')))
        form.addRow(tr('Тема'), self._theme)
        form.addRow(tr('Размер текста'), self._scale)
        form.addRow('Язык / Language', self._language)
        buttons = QDialogButtonBox()
        buttons.addButton(tr('Готово'), QDialogButtonBox.ButtonRole.AcceptRole).setDefault(True)
        buttons.addButton(tr('Отмена'), QDialogButtonBox.ButtonRole.RejectRole).setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box = QVBoxLayout(self)
        m = theme.px(18)
        box.setContentsMargins(m, m, m, theme.px(14))
        box.setSpacing(theme.px(20))
        box.addLayout(form)
        box.addWidget(buttons)
        self._split.currentIndexChanged.connect(self._link)
        self._recording = recording
        self._link()

    def _link(self):
        """Удалять старое можно только целыми частями."""
        self._keep.setEnabled(not self._recording and bool(self._split.currentData()))

    def _pick_folder(self):
        name = QFileDialog.getExistingDirectory(self, tr('Папка записей'), self._folder.text())
        if name:
            self._folder.setText(str(Path(name)))

    def apply(self):
        folder = self._folder.text().strip()
        if folder and Path(folder) != recordings_dir():
            config.set('record', 'folder', value=folder)
        else:
            config.set('record', 'folder', value='')
        for name, box in (('split', self._split), ('average', self._average), ('keep', self._keep)):
            config.set('record', name, value=box.currentData())
        config.set('ui', 'theme', value=self._theme.currentData())
        config.set('ui', 'scale', value=self._scale.currentData())
        config.set('language', value=self._language.currentData())
