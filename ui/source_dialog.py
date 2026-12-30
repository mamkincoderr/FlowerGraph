"""Выбор и настройка источника данных. «Проверить» показывает, идут ли данные, до начала записи."""

import copy
import re
from dataclasses import replace

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)
from serial.tools import list_ports

from core import timefmt
from core.config import config
from core.frames import Layout
from core.i18n import count, tr
from plugins import fg_net_source
from plugins.com_cobs_source import DATA_FORMATS
from plugins.virtual_generator import SAMPLE_RATES, WAVEFORM_KEYS, ChannelConfig, GeneratorConfig
from ui.acquisition import KINDS, Acquisition, stored
from ui.fetcher import Job
from ui.frame_view import FramePicture, FrameTape
from ui.icons import icon, set_icon
from ui.theme import theme
from ui.widgets import dim

SPEEDS = (9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1843200, 3686400, 7372800)
KEY = Qt.ItemDataRole.UserRole


class _Page(QWidget):
    """Настройки одного вида источника."""
    changed = Signal()

    def load(self, cfg):
        raise NotImplementedError

    def config(self):
        raise NotImplementedError

    def leave(self):
        pass


# ---------------------------------------------------------------------------
# Сеть
# ---------------------------------------------------------------------------

class _Devices(QListWidget):
    """Пока список пуст, на его месте написано почему."""
    hint = ''

    def explain(self, text: str):
        if text != self.hint:
            self.hint = text
            self.viewport().update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.count():
            m = theme.px(10)
            p = QPainter(self.viewport())
            p.setPen(theme.c.dim)
            p.drawText(self.viewport().rect().adjusted(m, 0, -m, 0),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.hint)


class _NetPage(_Page):
    def __init__(self):
        super().__init__()
        self._base = fg_net_source.FgNetConfig()
        self._schema = fg_net_source.FgNetSchema.default()
        self._known = None             # схема, полученная от устройства
        self._foreign = False          # устройство не ответило, на экране сигналы не от него
        self._discovery = None
        self._jobs: set = set()
        self._asked = ''

        self._devices = _Devices()
        self._devices.setFixedHeight(theme.px(104))
        self._devices.itemClicked.connect(self._pick)
        self._address = QLineEdit()
        self._address.setPlaceholderText('192.168.1.100')
        self._address.textChanged.connect(self._on_address)
        self._search = QLineEdit()
        self._search.setClearButtonEnabled(True)
        self._search.setPlaceholderText(tr('Найти сигнал'))
        self._search.textChanged.connect(self._filter)
        self._none = QPushButton(tr('Снять все'))
        self._none.clicked.connect(lambda: self._check(set()))
        self._usual = QPushButton(tr('По умолчанию'))
        self._usual.clicked.connect(lambda: self._check(set(self._schema.default_channels())))
        for b in (self._none, self._usual):
            b.setAutoDefault(False)
        self._tree = QTreeWidget()
        self._tree.setHeaderHidden(True)
        self._tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._tree.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._tree.itemChanged.connect(self._on_check)
        self._chosen = dim()
        self._step = QSpinBox()
        self._step.setRange(1, 255)
        self._step.valueChanged.connect(self.changed)
        self._rate = QSpinBox()
        self._rate.setRange(50, 20000)
        self._rate.setSuffix(' ' + tr('Гц'))
        self._scale = QDoubleSpinBox()
        self._scale.setDecimals(4)
        self._scale.setRange(0.0001, 1000)
        for w in (self._rate, self._scale):
            w.valueChanged.connect(self.changed)

        top = QFormLayout()
        top.addRow(tr('Устройства'), self._devices)
        top.addRow(tr('Адрес'), self._address)
        row = QHBoxLayout()
        row.addWidget(self._search, 1)
        row.addWidget(self._usual)
        row.addWidget(self._none)
        self._form = QFormLayout()
        self._form.addRow(tr('Брать каждый N-й пакет'), self._step)
        self._form.addRow(tr('Частота осциллографа'), self._rate)
        self._form.addRow(tr('Множитель осциллографа'), self._scale)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(theme.px(8))
        box.addLayout(top)
        box.addLayout(row)
        box.addWidget(self._tree, 1)
        box.addWidget(self._chosen)
        box.addLayout(self._form)

        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(600)
        self._later.timeout.connect(self._ask_schema)
        self._look = QTimer(self)
        self._look.timeout.connect(self._refresh)
        self._beat = 0

    def load(self, cfg):
        self._base = cfg
        self._known = cfg.schema
        self._schema = cfg.make_schema()
        self._address.setText(cfg.device_ip)
        self._step.setValue(max(1, cfg.telemetry_decim))
        self._rate.setValue(cfg.scope_rate)
        self._scale.setValue(cfg.scope_scale)
        self._fill(set(cfg.selected()))

    def showEvent(self, _):
        if self._discovery is None:
            self._discovery = fg_net_source.FgNetDiscovery(self._base.discovery_group, self._base.discovery_port)
            self._discovery.start()
            self._discovery.send_request()
            self._devices.explain(tr('Ищу устройства…'))
            self._look.start(400)
            self._ask_schema()

    def leave(self):
        self._look.stop()
        if self._discovery is not None:
            self._discovery.stop()
            self._discovery = None
        for job in list(self._jobs):
            job.wait(6000)

    def _refresh(self):
        self._beat += 1
        if self._beat % 8 == 0:
            self._discovery.send_request()
        if self._foreign and self._beat % 25 == 0:
            self._ask_schema(1.0)
        if self._beat == 12:
            self._devices.explain(tr('Никто не отозвался. Впишите адрес или проверьте, разрешён ли FlowerGraph в брандмауэре'))
        found = sorted(self._discovery.devices.values(), key=lambda d: d['ip'])
        old = [self._devices.item(i).data(KEY)['ip'] for i in range(self._devices.count())]
        if old == [d['ip'] for d in found]:
            return
        self._devices.clear()
        for d in found:
            item = QListWidgetItem(icon('net', theme.c.dim), f'{d["ip"]}    {d.get("name", "")}')
            item.setData(KEY, d)
            self._devices.addItem(item)
            if d['ip'] == self._address.text().strip():
                item.setSelected(True)
        if len(found) == 1 and not self._address.text().strip():
            self._pick(self._devices.item(0))

    def _pick(self, item):
        d = item.data(KEY)
        item.setSelected(True)
        self._base = replace(self._base, device_id=d.get('device_id'))
        if d.get('max_sample_rate'):
            self._rate.setValue(int(d['max_sample_rate']))
        self._address.setText(d['ip'])

    def _on_address(self, _):
        self._foreign = False
        self._count()
        self._later.start()
        self.changed.emit()

    # -- сигналы ----------------------------------------------------------------

    def _ask_schema(self, timeout: float = 2.5):
        """Состав сигналов знает само устройство."""
        ip = self._address.text().strip()
        if not re.fullmatch(r'\d+(\.\d+){3}', ip) or ip == self._asked:
            return
        self._asked = ip
        port = self._base.control_port
        job = Job(lambda _: fg_net_source.fetch_schema(ip, port, timeout), self)
        self._jobs.add(job)
        job.ready.connect(lambda d: self._take_schema(ip, d))
        job.finished.connect(lambda: self._jobs.discard(job))
        job.start()

    def _take_schema(self, ip, d):
        if d is None:
            self._asked = ''
        if ip != self._address.text().strip():
            return
        self._foreign = d is None
        self._count()
        if d is not None and d != self._known:
            try:
                schema = fg_net_source.FgNetSchema(d)
            except (KeyError, ValueError, TypeError):
                return
            self._schema, self._known = schema, d
            keys = {k for _, rows in schema.groups() for k, _ in rows}
            self._fill((self._keys() & keys) or set(schema.default_channels()))
            self.changed.emit()

    def _fill(self, checked: set):
        self._tree.blockSignals(True)
        self._tree.clear()
        for title, rows in self._schema.groups():
            group = QTreeWidgetItem(self._tree, [title])
            group.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsAutoTristate)
            for key, label in rows:
                item = QTreeWidgetItem(group, [label])
                item.setData(0, KEY, key)
                item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Checked if key in checked else Qt.CheckState.Unchecked)
            group.setExpanded(any(key in checked for key, _ in rows))
        self._tree.blockSignals(False)
        self._filter()
        self._count()

    def _leaves(self):
        for i in range(self._tree.topLevelItemCount()):
            group = self._tree.topLevelItem(i)
            for j in range(group.childCount()):
                yield group.child(j)

    def _keys(self) -> set:
        return {i.data(0, KEY) for i in self._leaves() if i.checkState(0) == Qt.CheckState.Checked}

    def _check(self, keys: set):
        self._tree.blockSignals(True)
        for item in self._leaves():
            item.setCheckState(0, Qt.CheckState.Checked if item.data(0, KEY) in keys else Qt.CheckState.Unchecked)
        self._tree.blockSignals(False)
        self._tree.viewport().update()
        self._on_check()

    def _on_check(self, *_):
        self._count()
        self.changed.emit()

    def _count(self):
        keys = self._keys()
        text = tr('Выбрано') + ': ' + (count(len(keys), 'сигнал|сигнала|сигналов', 'signal|signals') if keys
                                       else tr('ничего, запишутся сигналы по умолчанию'))
        if self._foreign:
            text += '. ' + tr('Устройство не ответило, его сигналы могут быть другими')
        self._chosen.setText(text)
        scope = any(k.startswith('scope.') for k in keys)
        self._form.setRowVisible(self._rate, scope)
        self._form.setRowVisible(self._scale, scope)

    def _filter(self, *_):
        words = self._search.text().lower().split()
        for i in range(self._tree.topLevelItemCount()):
            group = self._tree.topLevelItem(i)
            seen = 0
            for j in range(group.childCount()):
                item = group.child(j)
                ok = all(w in f'{group.text(0)} {item.text(0)}'.lower() for w in words)
                item.setHidden(not ok)
                seen += ok
            group.setHidden(not seen)
            if words:
                group.setExpanded(True)

    def config(self):
        chosen = self._keys() or set(self._schema.default_channels())
        order = [k for _, rows in self._schema.groups() for k, _ in rows if k in chosen]
        return replace(self._base, device_ip=self._address.text().strip(), telemetry_decim=self._step.value(),
                       scope_rate=self._rate.value(), scope_scale=self._scale.value(), channels=order, schema=self._known)


# ---------------------------------------------------------------------------
# Порт
# ---------------------------------------------------------------------------

class _Ports(QComboBox):
    """Список портов, обновляется при каждом раскрытии."""

    def __init__(self):
        super().__init__()
        self.setEditable(True)
        self.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.refresh()

    def refresh(self):
        now = self.currentText()
        self.clear()
        for p in sorted(list_ports.comports(), key=lambda p: (len(p.device), p.device)):
            about = re.sub(r'\s*\(COM\d+\)', '', p.description or '')
            self.addItem(p.device)
            self.setItemData(self.count() - 1, about, Qt.ItemDataRole.ToolTipRole)
        self.setCurrentText(now)

    def showPopup(self):
        self.refresh()
        super().showPopup()


class _PortPage(_Page):
    def __init__(self, kind: str):
        super().__init__()
        self._kind = kind
        self._base = None
        self._port = _Ports()
        self._port.currentTextChanged.connect(self.changed)
        self._speed = QComboBox()
        self._speed.setEditable(True)
        self._speed.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._speed.addItems([str(s) for s in SPEEDS])
        self._speed.setMaxVisibleItems(len(SPEEDS))
        self._speed.currentTextChanged.connect(self.changed)
        self._channels = QSpinBox()
        self._channels.setRange(0, 64)
        self._channels.setSpecialValueText(tr('Авто'))
        self._channels.valueChanged.connect(self.changed)
        self._format = QComboBox()
        self._format.addItems(DATA_FORMATS)
        self._format.currentIndexChanged.connect(self.changed)
        self._batch = QSpinBox()
        self._batch.setRange(1, 64)
        self._batch.valueChanged.connect(self.changed)
        self._has_count = QCheckBox(tr('Счётчик пакетов (COUNT)'))
        self._crc = QCheckBox('CRC-16')
        for w in (self._has_count, self._crc):
            w.toggled.connect(self.changed)
        fields = [(tr('Порт'), self._port), (tr('Скорость, бод'), self._speed), (tr('Каналов'), self._channels)]
        if kind != 'com_ascii':
            fields.append((tr('Тип чисел'), self._format))
        if kind == 'com_mcobs':
            fields.append((tr('Отсчётов в пачке'), self._batch))
        grid = QGridLayout()
        grid.setHorizontalSpacing(theme.px(12))
        grid.setVerticalSpacing(theme.px(10))
        for i, (name, w) in enumerate(fields):
            grid.addWidget(QLabel(name), i // 2, i % 2 * 2)
            grid.addWidget(w, i // 2, i % 2 * 2 + 1)
            grid.setColumnStretch(i % 2 * 2 + 1, 1)
        self._picture = FramePicture()
        self._tape = FrameTape()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(theme.px(14))
        box.addLayout(grid)
        if kind != 'com_ascii':
            flags = QHBoxLayout()
            flags.setSpacing(theme.px(24))
            flags.addWidget(self._has_count)
            flags.addWidget(self._crc)
            flags.addStretch(1)
            box.addLayout(flags)
        box.addWidget(self._picture)
        box.addWidget(self._tape, 1)
        self._tape.hide()
        box.addStretch(0)
        self.changed.connect(self._refresh)
        for signal in (self._port.currentTextChanged, self._speed.currentTextChanged):
            signal.connect(self._forget)

    def _forget(self):
        self._tape.clear()
        self._tape.hide()

    def _refresh(self):
        """Уже принятые кадры сразу раскладываются по новым настройкам."""
        if self._base is None:
            return
        cfg = self.config()
        layout = Layout.of(self._kind, cfg)
        self._tape.show_frames(layout)
        self._picture.show_layout(layout, layout.found(self._tape.bodies), cfg.baudrate)

    def show_frames(self, bodies: list, tail: bytes) -> str:
        """Кадры идущей проверки. Ответ — подсказка, если настройки с ними расходятся."""
        cfg = self.config()
        layout = Layout.of(self._kind, cfg)
        self._tape.show_frames(layout, bodies, tail)
        if bodies or tail:
            self._tape.show()
        self._picture.show_layout(layout, layout.found(bodies), cfg.baudrate)
        return layout.hint(bodies)

    def load(self, cfg):
        self._base = cfg
        self._port.setCurrentText(cfg.port)
        self._speed.setCurrentText(str(cfg.baudrate))
        self._channels.setValue(cfg.n_channels)
        if self._kind != 'com_ascii':
            self._format.setCurrentText(cfg.data_format)
            self._has_count.setChecked(cfg.has_count)
            self._crc.setChecked(cfg.use_crc)
        if self._kind == 'com_mcobs':
            self._batch.setValue(cfg.batch_size)
        self._refresh()

    def config(self):
        try:
            speed = int(timefmt.parse_number(self._speed.currentText()))
        except ValueError:
            speed = self._base.baudrate
        cfg = replace(self._base, port=self._port.currentText().strip(), baudrate=speed, n_channels=self._channels.value())
        if self._kind != 'com_ascii':
            cfg = replace(cfg, data_format=self._format.currentText(), has_count=self._has_count.isChecked(),
                          use_crc=self._crc.isChecked())
        if self._kind == 'com_mcobs':
            cfg = replace(cfg, batch_size=self._batch.value())
        return cfg


# ---------------------------------------------------------------------------
# Генератор
# ---------------------------------------------------------------------------

class _WavePage(_Page):
    def __init__(self):
        super().__init__()
        self._waves: list[ChannelConfig] = []
        self._count = QSpinBox()
        self._count.setRange(1, 64)
        self._count.valueChanged.connect(self._resize)
        self._rate = QComboBox()
        for r in SAMPLE_RATES:
            self._rate.addItem(timefmt.fmt_rate(r), r)
        self._rate.currentIndexChanged.connect(self.changed)
        self._table = QTableWidget(0, 4)
        self._table.setHorizontalHeaderLabels([tr('Форма'), tr('Амплитуда'), tr('Частота, Гц'), tr('Шум')])
        self._table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._table.verticalHeader().setDefaultSectionSize(theme.px(38))
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._table.setShowGrid(False)
        form = QFormLayout()
        form.addRow(tr('Каналов'), self._count)
        form.addRow(tr('Частота'), self._rate)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.addLayout(form)
        box.addWidget(self._table, 1)

    def load(self, cfg):
        self._waves = copy.deepcopy(cfg.channels)
        self._count.blockSignals(True)
        self._count.setValue(cfg.n_channels)
        self._count.blockSignals(False)
        i = self._rate.findData(cfg.sample_rate)
        if i < 0:
            self._rate.addItem(timefmt.fmt_rate(cfg.sample_rate), cfg.sample_rate)
            i = self._rate.count() - 1
        self._rate.setCurrentIndex(i)
        self._resize()

    def _resize(self, *_):
        n = self._count.value()
        if self._table.rowCount():
            self._waves[:self._table.rowCount()] = self._read()
        while len(self._waves) < n:
            self._waves.append(ChannelConfig(frequency=50.0 / (1 + len(self._waves) % 8)))
        self._table.setRowCount(0)
        self._table.setRowCount(n)
        names = (tr('Синус'), tr('Меандр'), tr('Пила'), tr('Шум'), tr('Постоянный'))
        for i, w in enumerate(self._waves[:n]):
            self._table.setVerticalHeaderItem(i, QTableWidgetItem(str(i + 1)))
            shape = QComboBox()
            shape.addItems(names)
            shape.setCurrentIndex(WAVEFORM_KEYS.index(w.waveform) if w.waveform in WAVEFORM_KEYS else 0)
            shape.currentIndexChanged.connect(self.changed)
            self._table.setCellWidget(i, 0, shape)
            for j, (value, least) in enumerate(((w.amplitude, -1e6), (w.frequency, 0.001), (w.noise_std, 0.0)), 1):
                spin = QDoubleSpinBox()
                spin.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
                spin.setDecimals(3)
                spin.setRange(least, 1e6)
                spin.setValue(value)
                spin.valueChanged.connect(self.changed)
                self._table.setCellWidget(i, j, spin)
        self.changed.emit()

    def _read(self) -> list:
        cell = self._table.cellWidget
        return [ChannelConfig(WAVEFORM_KEYS[cell(i, 0).currentIndex()], *(cell(i, j).value() for j in (1, 2, 3)))
                for i in range(self._table.rowCount())]

    def config(self):
        return GeneratorConfig(self._count.value(), self._rate.currentData(), self._read())


# ---------------------------------------------------------------------------
# Окно
# ---------------------------------------------------------------------------

class SourceDialog(QDialog):
    def __init__(self, kind, cfg, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr('Источник данных'))
        room = self.screen().availableSize()
        self.resize(min(theme.px(860), room.width()), min(theme.px(680), room.height() - theme.px(40)))
        self._test: Acquisition | None = None
        self._old: list = []
        self._kinds = QListWidget()
        self._kinds.setFixedWidth(theme.px(170))
        self._kinds.setIconSize(QSize(theme.px(22), theme.px(22)))
        self._pages = QStackedWidget()
        for name, k in KINDS.items():
            item = QListWidgetItem(icon(k.icon), tr(k.title))
            item.setSizeHint(QSize(10, theme.px(44)))
            item.setData(KEY, name)
            self._kinds.addItem(item)
            page = {'fg_net': _NetPage, 'generator': _WavePage}.get(name, lambda n=name: _PortPage(n))()
            self._pages.addWidget(page)
            page.load(cfg if name == kind and cfg is not None else stored(name))
            page.changed.connect(self._drop_test)
        self._kinds.currentRowChanged.connect(self._pages.setCurrentIndex)
        self._kinds.currentRowChanged.connect(self._drop_test)
        self._kinds.setCurrentRow(list(KINDS).index(kind) if kind in KINDS else 0)

        self._answer = QLabel()
        self._answer.setWordWrap(True)
        self._answer.setMinimumHeight(theme.px(46))
        self._answer.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self._check = QPushButton(tr('Проверить'))
        self._check.setAutoDefault(False)
        self._check.clicked.connect(self._start_test)
        buttons = QDialogButtonBox()
        done = buttons.addButton(tr('Готово'), QDialogButtonBox.ButtonRole.AcceptRole)
        done.setDefault(True)
        buttons.addButton(tr('Отмена'), QDialogButtonBox.ButtonRole.RejectRole).setAutoDefault(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        middle = QHBoxLayout()
        middle.setSpacing(theme.px(16))
        middle.addWidget(self._kinds)
        middle.addWidget(self._pages, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self._check)
        bottom.addWidget(self._answer, 1)
        bottom.addWidget(buttons)
        box = QVBoxLayout(self)
        m = theme.px(14)
        box.setContentsMargins(m, m, m, m)
        box.setSpacing(theme.px(12))
        box.addLayout(middle, 1)
        box.addLayout(bottom)
        self._watch = QTimer(self)
        self._watch.timeout.connect(self._show_test)
        self.finished.connect(self._leave)

    def result_config(self):
        return self._kinds.currentItem().data(KEY), self._pages.currentWidget().config()

    # -- проверка ----------------------------------------------------------------

    def _start_test(self):
        if self._test is not None:
            self._drop_test()
            return
        kind, cfg = self.result_config()
        self._state = ('connect', '')
        test = self._test = Acquisition(kind, cfg, saved=(config.get('channels', default={})).get, parent=self)
        test.state.connect(lambda s, text: setattr(self, '_state', (s, text)) if test is self._test else None)
        self._check.setText(tr('Прекратить'))
        self._answer.setText(tr('Подключаюсь…'))
        test.start()
        self._watch.start(300)

    def _show_test(self):
        state, text = self._state
        seen, hint = self._test.peek(), ''
        tap = self._test.tap
        if tap is not None:
            hint = self._pages.currentWidget().show_frames(list(tap.bodies), tap.tail)
            if state == 'lost' and tap.tail and not tap.bodies:      # порт не молчит, но конца кадра в байтах нет
                hint = tr('{}: данные не разобрать, проверьте скорость и протокол').format(self._test.cfg.port)
        if hint:
            self._answer.setText(hint)
        elif state in ('lost', 'error') and text:
            self._answer.setText(text)
        elif seen is None:
            self._answer.setText(tr('Жду данные…'))
        else:
            channels, values, rate = seen
            head = count(len(channels), 'канал|канала|каналов', 'channel|channels')
            if tap is not None:
                some = tr('Принято {}, ошибок {}, потеряно {}').format(
                    *(timefmt.fmt_num(x, 12) for x in (self._test.taken, self._test.errors, self._test.lost)))
            else:
                some = ', '.join(f'{c.name} {timefmt.fmt_num(c.a * float(v) + c.b, 4)}{" " + c.unit if c.unit else ""}'
                                 for c, v in list(zip(channels, values))[:4])
            speed = f', {timefmt.fmt_rate(rate)}' if rate else ''
            self._answer.setText(f'{tr("Данные идут")}: {head}{speed}\n{some}')

    def _drop_test(self, *_):
        """Настройки изменились или проверка больше не нужна."""
        test, self._test = self._test, None
        if test is None:
            return
        self._watch.stop()
        test.stop()
        self._old.append(test)
        self._check.setText(tr('Проверить'))
        self._answer.setText('')

    def _leave(self):
        self._drop_test()
        for test in self._old:
            test.wait(8000)
        for i in range(self._pages.count()):
            self._pages.widget(i).leave()
