"""Главное окно: команды, запись, открытые файлы."""

import copy
import logging
import math
import sqlite3
from functools import partial
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QPoint, QRect, QSize, Qt, QTimer, QTranslator
from PySide6.QtGui import QAction, QActionGroup, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMenu,
                               QStackedWidget, QSystemTrayIcon, QToolBar, QToolButton, QVBoxLayout, QWidget)

from core import legacy, library, timefmt
from core.config import config
from core.fgdfile import Damaged, FgdError, is_v2, reason
from core.i18n import count, get_lang, set_lang, system_lang, tr
from core.places import local_dir, recordings_dir
from core.recorder import RecordOptions
from core.recording import open_recording
from core.salvage import salvage
from ui.acquisition import KINDS, Acquisition, describe, stored
from ui.channel_panel import ChannelPanel
from ui.fetcher import Fetcher, Job
from ui.find_bar import FindBar
from ui.icons import set_icon
from ui.measure_panel import MeasurePanel
from ui.overview import Overview
from ui.plot_view import PlotView
from ui.shell import show_in_folder
from ui.spectrum_panel import SpectrumPanel
from ui.start_page import StartPage
from ui.theme import theme
from ui.widgets import Banner, FieldPopup, SideSplit, Spring, ask, dim, tell

log = logging.getLogger(__name__)

APP_NAME = 'FlowerGraph'
APP_VERSION = '0.8.0.0'

WIDTHS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 60, 300, 600, 1800, 3600, 21600, 86400)
SMOOTH = (0.0, 0.02, 0.1, 1.0, 10.0, 60.0)
SPARE = ('export', 'ahead', 'library', 'spectrum', 'find', 'mark', 'back', 'fit_y')    # уходят из узкой панели, по очереди
LONG = 600                             # дольше этого запись останавливается только после вопроса, с
LOW_DISK = 7200                        # предупредить, если места осталось на столько секунд
BAD_FILE = (FgdError, OSError, sqlite3.Error, ValueError)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        set_lang(config.get('language') or system_lang())
        theme.apply(config.get('ui', 'theme', default='auto'), config.get('ui', 'scale', default=1.0))
        self.setAcceptDrops(True)
        self._rec = None               # запись на экране
        self._live = None              # запись, которая пишется сейчас
        self._acq: Acquisition | None = None
        self._folder: Path | None = None                 # куда идёт запись, по сведениям пользователя
        self._mine: set = set()        # записи этого сеанса: их каналы настраивают источник
        self._closing: list = []       # закрыть, когда допишутся
        self._old = None               # старый файл: путь, его записи, номер
        self._convert = None
        self._cursor = None
        self._tray = None
        self._quit = False
        self._jobs: set = set()
        self._recent: list[Path] = []
        self._holes = False            # о нечитаемых местах уже сказано
        self._away = ''                # файл, о пропаже которого сказано
        self._qt_words = QTranslator(self)
        self._fetcher = Fetcher(self)
        self._fetcher.ready.connect(self._on_ready)
        self._build()
        self._restore()
        self.retranslate()
        self._home()

        self._fast = QTimer(self)
        self._fast.timeout.connect(self._tick)
        self._fast.start(33)
        self._slow = QTimer(self)
        self._slow.timeout.connect(self._refresh)
        self._slow.start(200)
        QTimer.singleShot(0, self._recover)

    # ------------------------------------------------------------------
    # Сборка
    # ------------------------------------------------------------------

    def _build(self):
        self._actions: dict[str, QAction] = {}
        self._plot = PlotView(self._fetcher)
        self._overview = Overview(self._plot, self._fetcher)
        self._channels = ChannelPanel()
        self._measure = MeasurePanel(self._plot, self._fetcher)
        self._spectrum = SpectrumPanel(self._plot, self._fetcher)
        self._low_parts = {'measure': self._measure, 'spectrum': self._spectrum}
        self._find = FindBar(self._plot, self._fetcher)
        self._banner = Banner()
        self._start = StartPage()

        # Буквы на русской раскладке Qt находит сама, знаки нет. Два сочетания на одну клавишу отменяют друг друга.
        a = self._action
        a('record', self._toggle_record, 'record', 'Ctrl+R')
        a('source', self._choose_source, 'port')
        a('open', self._open, 'open', QKeySequence.StandardKey.Open)
        a('export', self._export, 'export', 'Ctrl+E')
        a('save', partial(self._export, 'fgd'), 'save', QKeySequence.StandardKey.Save)
        a('library', self._library, 'library', 'Ctrl+L')
        a('settings', self._settings, 'settings', 'Ctrl+,', 'Ctrl+Б')
        a('back', self._plot.back, 'back', 'Backspace', 'Alt+Left', 'Ctrl+Z')
        a('ahead', self._plot.ahead, 'forward', 'Alt+Right', 'Ctrl+Y')
        a('all', self._plot.show_all, 'all', 'Ctrl+0')
        a('wider', partial(self._plot.zoom, 1.6), 'minus', '-', 'Shift+-')
        a('closer', partial(self._plot.zoom, 1 / 1.6), 'plus', '+', '=')
        a('live', self._plot.to_end, 'live', 'End')
        a('start', self._plot.to_start, '', 'Home')
        a('page_back', partial(self._plot.pan, -0.9), '', 'PgUp')
        a('page_ahead', partial(self._plot.pan, 0.9), '', 'PgDown')
        a('fit_y', self._plot.fit_y, 'fit_y', 'F', 'F5')
        a('taller', partial(self._stretch, 0.8), '', 'Ctrl++', 'Ctrl+=')
        a('lower', partial(self._stretch, 1.25), '', 'Ctrl+-')
        a('expand', self._plot.expand_selection, '', 'Space')
        a('unselect', self._plot.clear_selection, '', 'Escape')
        a('goto', self._goto, 'clock', 'Ctrl+G')
        a('mark', self._add_mark, 'mark', 'M')
        a('next_mark', partial(self._jump, True), '', 'Ctrl+Right')
        a('prev_mark', partial(self._jump, False), '', 'Ctrl+Left')
        a('measure', partial(self._toggle_low, 'measure'), 'measure', 'Ctrl+M', check=True)
        a('spectrum', partial(self._toggle_low, 'spectrum'), 'spectrum', 'Ctrl+Shift+F', check=True)
        a('find', self._find.open, 'find', 'Ctrl+F')
        a('find_next', partial(self._find.step, True), '', 'F3')
        a('find_prev', partial(self._find.step, False), '', 'Shift+F3')
        a('picture', self._copy_picture, 'picture', QKeySequence.StandardKey.Copy)
        a('clock', self._toggle_clock, '', 'Ctrl+T', check=True)
        a('panel', self._toggle_panel, '', 'Ctrl+B', check=True)
        a('channels', partial(self._edit_channel, -1), 'edit', 'Ctrl+K')
        a('next_block', partial(self._step_block, 1), '', 'Shift+PgDown')
        a('prev_block', partial(self._step_block, -1), '', 'Shift+PgUp')
        a('keys', self._keys, '', 'F1')
        a('quit', self._leave, '', 'Ctrl+Q')

        self._lanes_menu, self._lanes = self._choice(('unit', 'each', 'one', 'over'), self._set_lanes)
        self._smooth_menu, self._smooth = self._choice(SMOOTH, lambda _: self._set_smooth())
        self._smooth_menu.addSeparator()
        self._rms_menu, self._rms = self._choice((False, True), lambda _: self._set_smooth(), self._smooth_menu)
        self._recent_menu = QMenu(self)
        self._recent_menu.aboutToShow.connect(self._fill_recent)
        self._menu = QMenu(self)

        self._build_bar()
        self._build_status()

        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(self._find)
        column.addWidget(self._plot, 1)
        column.addWidget(self._overview)
        self._low = SideSplit(Qt.Orientation.Horizontal, self._measure, self._spectrum, 0.45)
        self._down = SideSplit(Qt.Orientation.Vertical, left, self._low)
        self._across = SideSplit(Qt.Orientation.Horizontal, self._down, self._channels)
        self._pages = QStackedWidget()
        self._pages.addWidget(self._start)
        self._pages.addWidget(self._across)
        middle = QWidget()
        box = QVBoxLayout(middle)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self._banner)
        box.addWidget(self._pages, 1)
        self.setCentralWidget(middle)

        self._plot.viewChanged.connect(self._on_view)
        self._plot.spanChanged.connect(self._on_view)
        self._plot.selectionChanged.connect(self._update_actions)
        self._plot.cursorMoved.connect(self._on_cursor)
        self._plot.channelPicked.connect(self._pick)
        self._plot.menuRequested.connect(self._plot_menu)
        self._plot.markClicked.connect(self._edit_mark)
        self._plot.markMoved.connect(self._move_mark)
        self._channels.visibilityChanged.connect(self._on_visibility)
        self._channels.currentChanged.connect(self._plot.set_current)
        self._channels.currentChanged.connect(self._spectrum.refresh)
        self._channels.editRequested.connect(self._edit_channel)
        self._measure.closed.connect(self._actions['measure'].trigger)
        self._spectrum.closed.connect(self._actions['spectrum'].trigger)
        self._start.recordClicked.connect(self._toggle_record)
        self._start.openClicked.connect(self._open)
        self._start.sourceClicked.connect(self._choose_source)
        self._start.libraryClicked.connect(self._library)
        self._start.cancelClicked.connect(self._stop)
        self._start.picked.connect(self.open_path)
        theme.changed.connect(self._restyle)

    def _action(self, name: str, func, icon: str = '', *keys, check: bool = False):
        act = QAction(self)
        act.setShortcuts([QKeySequence(k) for k in keys])
        act.setCheckable(check)
        act.triggered.connect(lambda *_: func())
        if icon:
            set_icon(act, icon)
        self.addAction(act)
        self._actions[name] = act

    def _choice(self, values, func, menu=None):
        """Меню, где выбран один вариант из нескольких."""
        menu = menu or QMenu(self)
        group = QActionGroup(self)
        for v in values:
            act = menu.addAction('')
            act.setCheckable(True)
            act.setData(v)
            group.addAction(act)
        group.actions()[0].setChecked(True)
        group.triggered.connect(lambda act: func(act.data()))
        return menu, group

    def _build_bar(self):
        bar = self._bar = QToolBar()
        bar.setMovable(False)
        bar.toggleViewAction().setEnabled(False)
        bar.setContextMenuPolicy(Qt.ContextMenuPolicy.PreventContextMenu)
        self.addToolBar(bar)
        act = self._actions
        self._menu_button = self._drop(self._menu, 'menu')
        self._record_button = QToolButton()
        self._record_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._record_button.clicked.connect(lambda: self._toggle_record())
        self._source_button = QToolButton()
        self._source_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._source_button.clicked.connect(lambda: self._choose_source())
        self._width = QComboBox()
        self._width.setEditable(True)
        self._width.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._width.setMaxVisibleItems(len(WIDTHS))
        self._width.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._width.activated.connect(lambda i: self._set_width(self._width.itemData(i)))
        self._width.lineEdit().returnPressed.connect(self._type_width)
        self._lanes_button = self._drop(self._lanes_menu, 'lanes')
        self._smooth_button = self._drop(self._smooth_menu, 'smooth')

        bar.addWidget(self._menu_button)
        bar.addWidget(self._record_button)
        bar.addWidget(self._source_button)
        bar.addSeparator()
        for name in ('open', 'export'):
            bar.addAction(act[name])
        bar.addSeparator()
        for name in ('back', 'ahead', 'all', 'wider'):
            bar.addAction(act[name])
        bar.addWidget(self._width)
        for name in ('closer', 'live'):
            bar.addAction(act[name])
        bar.addSeparator()
        bar.addAction(act['fit_y'])
        bar.addWidget(self._lanes_button)
        bar.addWidget(self._smooth_button)
        for name in ('measure', 'spectrum', 'mark', 'find'):
            bar.addAction(act[name])
        bar.addWidget(Spring())
        for name in ('library', 'settings'):
            bar.addAction(act[name])
        self._bar_order, self._spared = bar.actions(), ()

    @staticmethod
    def _drop(menu, icon) -> QToolButton:
        button = QToolButton()
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        set_icon(button, icon)
        return button

    def _build_status(self):
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self._block_box = QWidget()
        row = QHBoxLayout(self._block_box)
        row.setContentsMargins(0, 0, 0, 0)
        self._block_label = QLabel()
        for icon, name in (('left', 'prev_block'), ('right', 'next_block')):
            button = QToolButton()
            button.setDefaultAction(self._actions[name])
            set_icon(self._actions[name], icon, 'dim')
            row.addWidget(button)
        row.insertWidget(1, self._block_label)
        self._state_label, self._info_label, self._lost_label = QLabel(), dim(), QLabel()
        bar.addWidget(self._block_box)
        bar.addWidget(self._state_label)
        bar.addWidget(self._info_label, 1)
        bar.addPermanentWidget(self._lost_label)

    def _translate_qt(self):
        """Меню полей ввода и прочее, что подписывает сама Qt."""
        QApplication.removeTranslator(self._qt_words)
        if self._qt_words.load(f'qtbase_{get_lang()}', QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            QApplication.installTranslator(self._qt_words)

    def retranslate(self):
        self._translate_qt()
        names = {
            'record': tr('Начать запись'), 'source': tr('Источник данных…'), 'open': tr('Открыть…'),
            'export': tr('Экспорт…'), 'save': tr('Сохранить копию…'), 'library': tr('Все записи…'),
            'settings': tr('Настройки…'), 'back': tr('Прежний вид'), 'ahead': tr('Следующий вид'),
            'all': tr('Вся запись'), 'wider': tr('Отдалить'), 'closer': tr('Приблизить'), 'live': tr('К концу записи'),
            'start': tr('К началу'), 'page_back': tr('Страница назад'), 'page_ahead': tr('Страница вперёд'),
            'fit_y': tr('Вписать по высоте'), 'taller': tr('Растянуть по высоте'), 'lower': tr('Сжать по высоте'),
            'expand': tr('Раскрыть выделенное'), 'unselect': tr('Снять выделение'), 'goto': tr('Перейти ко времени…'),
            'mark': tr('Метка'), 'next_mark': tr('Следующая метка или разрыв'), 'prev_mark': tr('Предыдущая метка или разрыв'),
            'measure': tr('Измерения'), 'spectrum': tr('Спектр'), 'find': tr('Найти значение'), 'find_next': tr('Найти далее'),
            'find_prev': tr('Найти раньше'), 'picture': tr('Скопировать картинку'), 'clock': tr('Время суток'),
            'panel': tr('Список каналов'), 'channels': tr('Каналы: имена, единицы, калибровка…'),
            'next_block': tr('Следующая запись файла'), 'prev_block': tr('Предыдущая запись файла'),
            'keys': tr('Клавиши и мышь'), 'quit': tr('Выход'),
        }
        for name, text in names.items():
            act = self._actions[name]
            act.setText(text)
            key = act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            act.setToolTip(f'{text.rstrip("…")} ({key})' if key else text.rstrip('…'))
        for act, text in zip(self._lanes.actions(), (tr('По единицам измерения'), tr('Каждый канал отдельно'),
                                                     tr('Все на одной шкале'), tr('Все на одном поле, шкалы свои'))):
            act.setText(text)
        for act in self._smooth.actions():
            act.setText(timefmt.fmt_span(act.data()) if act.data() else tr('Без сглаживания'))
        for act, text in zip(self._rms.actions(), (tr('Среднее'), tr('Действующее (RMS)'))):
            act.setText(text)
        self._lanes_button.setToolTip(tr('Дорожки'))
        self._smooth_button.setToolTip(tr('Сглаживание на экране'))
        self._menu_button.setToolTip(tr('Меню'))
        self._width.setToolTip(tr('Ширина окна'))
        self._width.clear()
        for w in WIDTHS:
            self._width.addItem(timefmt.fmt_span(w), w)
        self._fill_menu()
        for part in (self._start, self._channels, self._measure, self._spectrum, self._find):
            part.retranslate()
        self._show_smooth()
        self._show_source()
        self._restyle()
        self._on_view()
        self._refresh()

    def _fill_menu(self):
        m, act = self._menu, self._actions
        m.clear()
        for menu, text in ((self._recent_menu, tr('Недавние')), (self._lanes_menu, tr('Дорожки')),
                           (self._smooth_menu, tr('Сглаживание на экране'))):
            menu.setTitle(text)
        for item in ('record', 'source', None, 'open', self._recent_menu, 'library', 'save', 'export', 'picture', None):
            self._put(m, item)
        view = m.addMenu(tr('Вид'))
        for item in ('back', 'ahead', None, 'all', 'start', 'live', 'closer', 'wider', 'expand', None, 'fit_y', 'taller',
                     'lower', None, self._lanes_menu, self._smooth_menu, 'clock', 'panel'):
            self._put(view, item)
        for item in ('goto', 'mark', 'prev_mark', 'next_mark', 'find', 'measure', 'spectrum', None, 'channels', 'settings',
                     'keys', None, 'quit'):
            self._put(m, item)
        m.addSeparator()
        m.addAction(f'{APP_NAME} {APP_VERSION}').setEnabled(False)

    def _put(self, menu, item):
        if item is None:
            menu.addSeparator()
        elif isinstance(item, QMenu):
            menu.addMenu(item)
        else:
            menu.addAction(self._actions[item])

    def _restyle(self):
        px = theme.px(22)
        self._bar.setIconSize(QSize(px, px))
        self._width.setFixedWidth(self._width.fontMetrics().horizontalAdvance('59 мин 59 с') + theme.px(44))
        set_icon(self._bar.findChild(QToolButton, 'qt_toolbar_ext_button'), 'more')
        self._fit_bar()
        self.statusBar().setStyleSheet(f'QStatusBar {{ border-top: 1px solid {theme.c.line}; }} '
                                       f'QStatusBar::item {{ border: none; }} '
                                       f'QStatusBar QLabel {{ padding: {theme.px(3)}px {theme.px(8)}px; }}')
        self._show_record()

    def _fit_bar(self):
        """В узком окне у источника остаётся только значок, потом уходят кнопки, которые есть и в меню."""
        bar, source, room = self._bar, self._source_button, self.width()
        one = bar.widgetForAction(self._actions['all']).sizeHint().width() + max(0, bar.layout().spacing())
        source.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        need = bar.sizeHint().width() + one * len(self._spared)
        if need > room:
            need -= source.sizeHint().width()
            source.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            need += source.sizeHint().width()
        spared = SPARE[:min(len(SPARE), max(0, math.ceil((need - room) / one)))]
        for name in set(self._spared) - set(spared):
            act, shown = self._actions[name], bar.actions()
            bar.insertAction(next(a for a in self._bar_order[self._bar_order.index(act):] if a in shown), act)
        for name in set(spared) - set(self._spared):
            bar.removeAction(self._actions[name])
        self._spared = spared

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_bar()

    # -- сохранение вида окна ---------------------------------------------------

    def _restore(self):
        ui = config.get('ui', default={})
        w = config.get('window', default={})
        self._place(QRect(w.get('x', 0), w.get('y', 0), w.get('width', 0), w.get('height', 0)))
        if w.get('maximized'):
            self.setWindowState(Qt.WindowState.WindowMaximized)
        self._across.size_kept = ui.get('panel_width') or 290
        self._down.size_kept = ui.get('table_height') or 0
        self._low.size_kept = ui.get('spectrum_width') or 0
        self._spectrum.log = ui.get('spectrum_log', True)
        self._channels.setVisible(ui.get('panel', True))
        for group, value in ((self._lanes, ui.get('lanes')), (self._smooth, ui.get('smooth')), (self._rms, ui.get('rms'))):
            for act in group.actions():
                if act.data() == value:
                    act.setChecked(True)
        self._plot.set_mode(self._lanes.checkedAction().data())
        self._plot.set_smooth(self._smooth.checkedAction().data(), self._rms.checkedAction().data())
        self._plot.set_clock(ui.get('clock', False))
        self._actions['clock'].setChecked(ui.get('clock', False))
        for name in self._low_parts:
            self._actions[name].setChecked(ui.get(name, False))
            self._toggle_low(name)
        self._actions['panel'].setChecked(ui.get('panel', True))

    def _place(self, r: QRect):
        """Прежнее место окна. Если того экрана больше нет или он меньше, окно всё равно видно целиком."""
        screen = r.width() and (QGuiApplication.screenAt(r.center()) or QGuiApplication.screenAt(r.topLeft()))
        room = (screen or QGuiApplication.primaryScreen()).availableGeometry().adjusted(0, 32, 0, 0)     # 32 — заголовок
        size = QSize(r.width() or 1400, r.height() or 860).boundedTo(room.size())
        if not screen:
            place = room.center() - QPoint(size.width() // 2, size.height() // 2)
        else:
            place = QPoint(min(max(r.x(), room.left()), room.right() + 1 - size.width()),
                           min(max(r.y(), room.top()), room.bottom() + 1 - size.height()))
        self.setGeometry(QRect(place, size))

    def _keep(self):
        r = self.normalGeometry()
        config.set('window', value={'x': r.x(), 'y': r.y(), 'width': r.width(), 'height': r.height(),
                                    'maximized': self.isMaximized()})
        smooth, rms = self._plot.smooth
        for name, value in (('panel_width', self._across.size_kept), ('table_height', self._down.size_kept),
                            ('lanes', self._plot.mode), ('smooth', smooth), ('rms', rms),
                            ('spectrum_width', self._low.size_kept), ('spectrum_log', self._spectrum.log),
                            *((name, self._actions[name].isChecked()) for name in ('clock', 'measure', 'spectrum', 'panel'))):
            config.set('ui', name, value=value)
        config.save()

    # ------------------------------------------------------------------
    # Что на экране
    # ------------------------------------------------------------------

    def _home(self):
        """Начальный экран."""
        self._show(None)
        self._start.home()
        self._pages.setCurrentWidget(self._start)
        self._scan()

    def _scan(self):
        """Обновить списки последних записей. Файлы на медленном диске окно не задерживают."""
        folder, names = self._records_folder(), config.get('recent_files', default=[])

        def done(result):
            items, self._recent = result
            self._start.set_recent(items)
        self._run(lambda _: (library.scan(folder, names), [p for p in map(Path, names) if p.exists()]), done)

    def _records_folder(self) -> Path:
        return Path(config.get('record', 'folder') or recordings_dir())

    def _spare_folder(self) -> Path:
        """Сюда запись уходит, если в свою папку писать не удаётся."""
        return recordings_dir() if self._records_folder() != recordings_dir() else local_dir('records')

    def _run(self, func, done=None, failed=None) -> Job:
        """Долгое дело в стороне от окна."""
        job = Job(func, self)
        self._jobs.add(job)
        if done:
            job.ready.connect(done)
        if failed:
            job.failed.connect(failed)
        job.finished.connect(lambda: self._jobs.discard(job))
        job.start()
        return job

    def _show(self, rec, width: float = 0.0):
        """Показать запись. Прежняя закрывается, если её никто не пишет."""
        old, self._rec = self._rec, rec
        self._cursor = None
        self._fetcher.drain()
        self._plot.set_recording(rec, width)
        self._overview.set_recording()
        self._channels.set_channels(rec.channels if rec else [])
        self._find.set_recording(rec)
        self._refresh_low()
        if old is not None and old is not rec and old is not self._live:
            self._closing.append(old)
        if rec is not None:
            from_start = self._pages.currentWidget() is self._start
            self._pages.setCurrentWidget(self._across)
            if from_start:
                self._plot.setFocus()            # стрелки работают сразу, без щелчка по графику
            self._low.place()
            self._down.place()
        self._update_actions()
        self._refresh()

    def _update_actions(self):
        on, act = self._rec is not None, self._actions
        for name in ('export', 'save', 'all', 'wider', 'closer', 'live', 'start', 'page_back', 'page_ahead', 'fit_y', 'taller',
                     'lower', 'goto', 'mark', 'next_mark', 'prev_mark', 'find', 'find_next', 'find_prev', 'picture', 'channels',
                     'measure', 'spectrum'):
            act[name].setEnabled(on)
        self._width.setEnabled(on)
        self._lanes_button.setEnabled(on)
        self._smooth_button.setEnabled(on)
        act['expand'].setEnabled(on and self._plot.selection is not None)
        act['unselect'].setEnabled(on and self._plot.selection is not None)
        act['back'].setEnabled(on and self._plot.can_back)
        act['ahead'].setEnabled(on and self._plot.can_ahead)
        blocks = self._old is not None and len(self._old[1]) > 1
        self._block_box.setVisible(blocks)
        if blocks:
            _, items, i = self._old
            self._block_label.setText(tr('запись {} из {}').format(i + 1, len(items)))
            act['prev_block'].setEnabled(i > 0)
            act['next_block'].setEnabled(i + 1 < len(items))
        else:
            act['prev_block'].setEnabled(False)
            act['next_block'].setEnabled(False)

    def _on_view(self):
        act = self._actions
        act['back'].setEnabled(self._plot.can_back)
        act['ahead'].setEnabled(self._plot.can_ahead)
        live = self._rec is not None and self._rec is self._live
        for name, on in (('live', self._plot.follow), ('all', self._plot.whole)):
            act[name].setCheckable(live)
            if live:
                act[name].setChecked(on)
        if not self._width.lineEdit().hasFocus():
            a, b = self._plot.view
            self._width.setEditText(timefmt.fmt_span(b - a, 3) if self._rec else '')
            self._width.lineEdit().setCursorPosition(0)

    # ------------------------------------------------------------------
    # Файлы
    # ------------------------------------------------------------------

    def _open(self):
        folder = config.get('ui', 'folder') or str(self._records_folder())
        name, _ = QFileDialog.getOpenFileName(self, tr('Открыть запись'), folder, tr('Записи') + ' (*.fgd *.pgc)')
        if name:
            config.set('ui', 'folder', value=str(Path(name).parent))
            self.open_path(Path(name))

    def open_path(self, path):
        path = Path(path)
        try:
            if path.suffix.lower() != '.pgc' and is_v2(path):
                rec = open_recording(path)
                self._leave_old()
                self._show(rec)
            else:
                blocks = legacy.read_blocks(path)
                if not blocks:
                    raise FgdError(tr('в файле нет записей'))
                self._leave_old()
                self._old = (path, blocks, 0)
                self._open_block()
        except Damaged as e:
            log.warning('повреждён %s: %s', path, e.__cause__)
            if ask(self, tr('Файл {} повреждён').format(path.name),
                   tr('Уцелевшие данные можно перенести в новый файл. Повреждённый останется рядом'),
                   [tr('Спасти данные'), tr('Отмена')]) == 0:
                self._salvage(path)
            return
        except BAD_FILE as e:
            log.warning('не открыт %s: %s', path, e)
            tell(self, tr('Не удалось открыть {}').format(path.name), reason(e))
            return
        config.add_recent_file(str(path))
        self._scan()
        self._return_offer()
        self._banner.drop('broken')
        if self._rec is not None and self._rec.broken:
            bad = self._rec.broken[0]
            self._banner.say('broken', tr('Часть записи повреждена: {}').format(bad.name), 'warn', tr('Спасти данные'),
                             lambda: self._salvage(bad))

    def _salvage(self, path: Path):
        """Перенести уцелевшее из повреждённого файла и открыть, что получилось."""
        def say(share=0.0):
            self._banner.say('broken', tr('Спасаю данные: {}').format(path.name), 'busy', closable=False, progress=share)

        def done(rows):
            self._banner.drop('broken')
            if rows:
                self.open_path(path)

        def failed(text):
            self._banner.drop('broken')
            tell(self, tr('Не удалось спасти данные из {}').format(path.name), text)
        say()
        self._run(lambda step: salvage(path, step), done, failed).progress.connect(say)

    def _open_block(self):
        path, blocks, i = self._old
        result = legacy.open_block(path, blocks[i])
        if isinstance(result, legacy.Converter):
            self._convert = result
            self._show(result.recording)
            self._busy(result)
        else:
            self._show(result)

    def _step_block(self, n: int):
        path, blocks, i = self._old
        self._stop_convert()
        self._old = (path, blocks, min(max(i + n, 0), len(blocks) - 1))
        try:
            self._open_block()
        except BAD_FILE as e:
            tell(self, tr('Не удалось открыть {}').format(path.name), reason(e))

    def _busy(self, job):
        self._banner.say('convert', tr('Читаю файл прежней версии'), 'busy', closable=False, progress=job.progress)

    def _stop_convert(self):
        """Оборвать перевод старого файла: его запись уходит с экрана."""
        job, self._convert = self._convert, None
        if job is None:
            return
        self._banner.drop('convert')
        if not job.done.is_set():
            if self._rec is job.recording:
                self._show(None)
            job.cancel()

    def _leave_old(self):
        self._stop_convert()
        self._old = None

    def _return_offer(self):
        """Идёт запись, а на экране другой файл."""
        if self._live is not None and self._rec is not self._live:
            self._banner.say('return', tr('На экране {}, запись продолжается').format(self._rec.title), 'info',
                             tr('Вернуться к записи'), self._return, closable=False)
        else:
            self._banner.drop('return')

    def _return(self):
        self._leave_old()
        self._show(self._live, config.get('ui', 'width', default=20.0))
        self._return_offer()

    def _fill_recent(self):
        menu = self._recent_menu
        menu.clear()
        for path in self._recent:
            menu.addAction(path.name, partial(self.open_path, path)).setToolTip(str(path))
        if menu.isEmpty():
            menu.addAction(tr('Пусто')).setEnabled(False)

    def _recover(self):
        """Дописать записи, оборванные сбоем, и убрать старые копии."""
        folders = self._records_folder(), self._spare_folder()

        def work(_):
            legacy.clean_cache()
            return [item for folder in folders if folder.is_dir() for item in library.recover_all(folder)]

        def done(items):
            if items:
                path = items[-1][0]
                self._banner.say('recover', tr('После сбоя восстановлена запись {}').format(path.stem), 'info', tr('Открыть'),
                                 lambda: (self._banner.drop('recover'), self.open_path(path)))
                self._scan()
        self._run(work, done)

    def dragEnterEvent(self, e):
        if any(Path(u.toLocalFile()).suffix.lower() in ('.fgd', '.pgc') for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        path = next(p for p in (Path(u.toLocalFile()) for u in e.mimeData().urls()) if p.suffix.lower() in ('.fgd', '.pgc'))
        QTimer.singleShot(0, lambda: self.open_path(path))

    # ------------------------------------------------------------------
    # Запись
    # ------------------------------------------------------------------

    def _source(self):
        """Выбранный источник: вид и настройки."""
        kind = config.get('source_type')
        return (kind, stored(kind)) if kind in KINDS else (None, None)

    def _show_source(self):
        kind, cfg = self._source()
        name = describe(kind, cfg) if kind else tr('Выбрать источник')
        icon = KINDS[kind].icon if kind else 'port'
        self._source_button.setText(' ' + name)
        self._source_button.setToolTip(f"{tr('Источник данных')}: {name}" if kind else tr('Источник данных'))
        set_icon(self._source_button, icon)
        self._fit_bar()
        self._start.set_source(name, icon)

    def _choose_source(self) -> bool:
        from ui.source_dialog import SourceDialog
        if self._acq is not None:
            return False
        dialog = SourceDialog(*self._source(), self)
        if not dialog.exec():
            return False
        kind, cfg = dialog.result_config()
        config.set('source_type', value=kind)
        config.set(KINDS[kind].store, value=cfg.to_dict())
        config.save()
        self._show_source()
        return True

    def _toggle_record(self):
        if self._acq is None:
            self.record()
        elif self._live is None or self._may_stop():
            self._stop()

    def _may_stop(self) -> bool:
        a, b = self._live.span()
        if b - a < LONG:
            return True
        return ask(self, tr('Остановить запись?'), tr('Она идёт {}').format(timefmt.fmt_span(b - a)),
                   [tr('Остановить'), tr('Продолжить')], default=1) == 0

    def record(self):
        """Начать запись с выбранного источника."""
        kind, cfg = self._source()
        if kind is None or (kind == 'fg_net' and not cfg.device_ip):
            if not self._choose_source():
                return
            kind, cfg = self._source()
        folder = self._folder = self._records_folder()
        split, keep = config.get('record', 'split', default=3600.0), config.get('record', 'keep', default=0.0)
        options = RecordOptions(folder, split=split, average=config.get('record', 'average', default=0.0),
                                keep=math.ceil(keep / split) + 1 if keep and split else 0, spare=self._spare_folder())
        self._leave_old()
        self._state = ('connect', '')
        self._port = getattr(cfg, 'data_port', None)
        prefs = copy.deepcopy(config.get('channels', default={}))
        acq = self._acq = Acquisition(kind, cfg, options, saved=prefs.get, info={'version': APP_VERSION}, parent=self)
        acq.started.connect(self._on_started)
        acq.state.connect(self._on_state)
        acq.finished.connect(self._on_finished)
        for key in ('lost', 'record', 'disk', 'folder'):
            self._banner.drop(key)
        self._show(None)
        self._start.wait(tr('Подключаюсь: {}').format(describe(kind, cfg)))
        self._pages.setCurrentWidget(self._start)
        self._show_record()
        acq.start()

    def _stop(self):
        if self._acq is not None:
            self._acq.stop()

    def _on_started(self, rec):
        if self.sender() is not self._acq:
            return
        shown = self._rec is self._live
        before, self._live = self._live, rec
        self._mine.add(rec.id)
        if before is None:
            self._remember_source()
        if shown:
            self._show(rec, config.get('ui', 'width', default=20.0))
        elif before is not None:
            self._closing.append(before)
        self._watch_folder()

    def _remember_source(self):
        """Свежая схема устройства остаётся в настройках, временный порт — нет."""
        saved = self._acq.cfg.to_dict()
        if self._port is not None:
            saved['data_port'] = self._port
        config.set(KINDS[self._acq.kind].store, value=saved)
        config.save()

    def _on_state(self, state: str, text: str):
        if self.sender() is not self._acq:
            return
        self._state = (state, text)
        name = describe(self._acq.kind, self._acq.cfg)
        if state == 'error':
            self._banner.say('record', text, 'bad')
        elif self._live is None:
            if state == 'connect':
                self._start.wait(tr('Подключаюсь: {}').format(name))
            elif state == 'wait':
                self._start.wait(tr('Жду данные: {}').format(name))
            elif state == 'lost':
                self._start.wait(f'{text}\n' + tr('Запись начнётся сама, когда пойдут данные'))
        elif state == 'lost':
            self._banner.say('lost', text + '. ' + tr('Запись продолжится сама'), 'warn', closable=False)
        elif state == 'run':
            self._banner.drop('lost')
        self._refresh()

    def _on_finished(self):
        acq = self.sender()
        if acq is not self._acq:
            return
        self._acq = None
        rec, self._live = self._live, None
        self._state = ('', '')
        self._banner.drop('lost')
        self._banner.drop('return')
        recorder = acq.recorder
        if recorder is not None and recorder.reason == 'disk':
            self._banner.say('disk', tr('Запись остановлена: на диске кончилось место'), 'bad')
        elif recorder is not None and recorder.reason == 'error':
            self._banner.say('record', tr('Запись остановлена из-за ошибки') + f': {recorder.status().error}', 'bad')
        acq.deleteLater()
        if rec is None or not rec.rows:
            if self._rec is rec:
                self._home()
        else:
            for path in {p.path.parent: p.path for p in reversed(rec.parts)}.values():       # по файлу из каждой папки
                config.add_recent_file(str(path))
            if self._rec is rec:
                self._plot.stop_follow()
                self._plot.tick()
                self._overview.refresh()
                self._refresh_low()
            else:
                self._closing.append(rec)
        self._show_record()
        self._on_view()
        self._refresh()
        self._scan()
        if self._quit:
            self.close()

    def _show_record(self):
        on = self._acq is not None
        button = self._record_button
        button.setText(' ' + (tr('Стоп') if on else tr('Запись')))
        button.setToolTip((tr('Остановить запись') if on else tr('Начать запись')) + ' (Ctrl+R)')
        set_icon(button, 'stop' if on else 'record', theme.c.bad)
        fm = button.fontMetrics()
        button.setMinimumWidth(max(fm.horizontalAdvance(t) for t in (tr('Стоп'), tr('Запись'))) + theme.px(46))
        self._actions['record'].setText(tr('Остановить запись') if on else tr('Начать запись'))
        set_icon(self._actions['record'], 'stop' if on else 'record', theme.c.bad)
        self._source_button.setEnabled(not on)
        self._actions['source'].setEnabled(not on)

    # ------------------------------------------------------------------
    # По таймеру
    # ------------------------------------------------------------------

    def _tick(self):
        rec = self._rec
        if rec is None:
            return
        job = self._convert
        if job is not None and rec is job.recording:
            self._plot.tick()
            self._overview.tick()
            if job.done.is_set():
                self._convert = None
                self._banner.drop('convert')
                self._plot.stop_follow()
                self._overview.refresh()
                self._refresh_low()
                if job.error:
                    self._banner.say('convert', tr('Файл прочитан не до конца') + f': {job.error}', 'bad')
        elif rec.live:
            self._plot.tick()
            self._overview.tick()

    def _refresh(self):
        """Состояние, значения каналов, свободное место."""
        for rec in [r for r in self._closing if not r.live]:
            self._closing.remove(rec)
            self._fetcher.drain()
            rec.close()
        if self._rec is not None and self._rec.damaged:
            if not self._holes:
                self._banner.say('holes', tr('Часть файла повреждена, на графике там пусто'), 'warn')
        else:
            self._banner.drop('holes')
        self._holes = self._rec is not None and self._rec.damaged
        self._watch_file()
        if self._convert is not None:
            self._busy(self._convert)
        self._show_values()
        status = self._acq.recorder.status() if self._acq and self._acq.recorder else None
        title, state, info, lost = '', '', [], ''
        rec = self._rec
        if self._acq is not None:
            flows = self._live is not None and self._state[0] != 'lost'
            state = tr('Запись', 'идёт') if flows else tr('Нет данных')
        if status and self._live is not None:
            state += f' {timefmt.fmt_time(status.seconds, 1)}'
            title = f'● {timefmt.fmt_time(status.seconds, 1)}'
            info = [timefmt.fmt_rate(status.rate) if self._state[0] != 'lost' else '', timefmt.fmt_size(status.size)]
            if status.left < 86400 * 365 and status.seconds > 15:
                info.append(tr('места на {}').format(timefmt.fmt_about(status.left)))
            self._watch_folder()
            self._watch_disk(status)
            missed = self._acq.lost
            if missed:
                lost = tr('потеряно') + ' ' + count(missed, 'пакет|пакета|пакетов', 'packet|packets')
            if status.lost:
                lost = tr('не записано') + ' ' + count(status.lost, 'отсчёт|отсчёта|отсчётов', 'sample|samples')
        elif rec is not None:
            a, b = rec.span()
            gaps = rec.gaps
            full = b - a - sum(g.t1 - g.t0 for g in gaps)
            title = state = rec.title
            info = [f'{timefmt.fmt_date(rec.start)} {timefmt.fmt_clock(rec.start, 1)}' if rec.start else '',
                    timefmt.fmt_span(b - a), timefmt.fmt_rate((rec.rows - 1 - len(gaps)) / full) if full > 0 else '',
                    timefmt.fmt_size(rec.size)]
        self._state_label.setText(state)
        self._info_label.setText(' · '.join(x for x in info if x))
        self._lost_label.setText(lost)
        self._lost_label.setVisible(bool(lost))
        self.setWindowTitle(f'{title} — {APP_NAME}' if title else APP_NAME)

    def _watch_file(self):
        """Вынули носитель или пропала сеть. Когда файл вернётся, график дорисуется сам."""
        away = self._rec.absent if self._rec is not None else ''
        if away:
            self._plot.redraw()
        if away == self._away:
            return
        self._away = away
        if away:
            self._banner.say('away', tr('Файл {} недоступен, на графике там пусто').format(away), 'warn')
        else:
            self._banner.drop('away')
            self._overview.refresh()
            self._refresh_low()

    def _watch_folder(self):
        """Папка отказала, и запись ушла в запасную: сказать, где её искать."""
        path = self._live.parts[-1].path.parent
        if path != self._folder:
            self._banner.say('folder', tr('Папка {} недоступна, запись идёт в {}').format(self._folder, path), 'warn')
            self._folder = path

    def _watch_disk(self, status):
        if status.error:
            self._banner.say('record', tr('Диск не принимает запись, данные копятся в памяти') + f': {status.error}', 'bad')
        elif self._banner.has('record') and self._state[0] != 'error':
            self._banner.drop('record')
        if status.left < LOW_DISK and status.seconds > 60:
            self._banner.say('disk', tr('Места на диске осталось на {}').format(timefmt.fmt_about(status.left)), 'warn')

    def _show_values(self):
        """Числа в списке каналов: под указателем, а без него — последние принятые."""
        rec = self._rec
        if rec is None or self._cursor is not None:
            return
        width, _ = self._plot.smooth
        if rec is not self._live:
            self._channels.set_values(None)
        elif width:
            self._channels.set_values(self._plot.values(self._plot.span[1]), self._digits(), physical=True)
        elif self._acq and self._acq.recorder and self._acq.recorder.recording is rec:
            self._channels.set_values(self._acq.recorder.last, self._digits())

    def _digits(self) -> dict:
        """Знаков после запятой столько, чтобы видеть тысячную долю шкалы."""
        return {c: timefmt.decimals((lane.hi - lane.lo) / 1000) for lane in self._plot.lanes if lane.ready for c in lane.cols}

    def _on_cursor(self, t):
        self._cursor = t
        rec = self._rec
        if t is None or rec is None:
            self._fetcher.forget('cursor')
            self._show_values()
        elif self._plot.smooth[0]:
            self._channels.set_values(self._plot.values(t), self._digits(), physical=True)
        else:
            self._fetcher.ask('cursor', partial(rec.values_at, t), rec)

    def _on_ready(self, kind, tag, result):
        if kind == 'cursor' and tag is self._rec and self._cursor is not None:
            self._channels.set_values(result[1] if result else None, self._digits())

    # ------------------------------------------------------------------
    # Вид
    # ------------------------------------------------------------------

    def _set_width(self, w):
        if w:
            self._plot.set_width(w)
            self._save_width()
        self._plot.setFocus()

    def _type_width(self):
        w = timefmt.parse_span(self._width.currentText())
        if w and w > 0:
            self._set_width(w)
        self._plot.setFocus()
        self._on_view()

    def _save_width(self):
        """С такой шириной окна начнётся следующая запись."""
        if self._rec is self._live:
            a, b = self._plot.view
            config.set('ui', 'width', value=round(min(max(b - a, 0.05), 3600.0), 6))

    def _set_lanes(self, mode: str):
        self._plot.set_mode(mode)

    def _set_smooth(self):
        self._plot.set_smooth(self._smooth.checkedAction().data(), self._rms.checkedAction().data())
        self._show_smooth()

    def _show_smooth(self):
        """Включённое сглаживание подписано: иначе его примут за сам сигнал."""
        width, rms = self._plot.smooth
        self._smooth_button.setText((' RMS ' if rms else ' ') + timefmt.fmt_span(width) if width else '')

    def _stretch(self, k: float):
        for lane in self._plot.lanes:
            if lane.ready:
                mid, half = (lane.lo + lane.hi) / 2, (lane.hi - lane.lo) / 2 * k
                self._plot.set_scale(lane, mid - half, mid + half)

    def _toggle_clock(self):
        on = self._actions['clock'].isChecked()
        self._plot.set_clock(on)
        self._overview.update()

    def _toggle_panel(self):
        self._channels.setVisible(self._actions['panel'].isChecked())

    def _toggle_low(self, name: str):
        """Таблица измерений и спектр стоят рядом под графиком."""
        self._low_parts[name].setVisible(self._actions[name].isChecked())
        self._low.setVisible(any(self._actions[n].isChecked() for n in self._low_parts))
        self._low.place()
        self._down.place()

    def _refresh_low(self):
        for part in self._low_parts.values():
            part.refresh()

    def _goto(self):
        clock = self._actions['clock'].isChecked()
        rec = self._rec
        a, b = self._plot.span

        def go(text):
            t = timefmt.parse_moment(text[0], rec.start, clock)
            if t is None or not a <= t <= b:
                return False
            near = rec.values_at(t)              # ближайший отсчёт: у него есть значения для таблицы
            t = near[0] if near else t
            self._plot.select(t, t)
            self._plot.go_to(t)

        hint = tr('Время, например 14:05') if clock else tr('Время, например 1:30:00')
        popup = FieldPopup(self, [(hint, '')], go, width=240)
        popup.open_at(self._plot.mapToGlobal(QPoint(self._plot.width() // 2, theme.px(20))))

    def _copy_picture(self):
        QApplication.clipboard().setImage(self._plot.image())

    def _plot_menu(self, point: QPoint, t: float, lane):
        menu = QMenu(self)
        if lane is not None:
            menu.addAction(tr('Пределы…'), lambda: self._limits(lane, point))
            menu.addAction(tr('Подобрать по данным'), lambda: self._plot.set_auto(lane)).setEnabled(not lane.auto)
        else:
            menu.addAction(tr('Метка здесь'), lambda: self._add_mark(t))
            if self._plot.selection:
                for name in ('expand', 'export', 'unselect'):
                    menu.addAction(self._actions[name])
            menu.addSeparator()
            for name in ('fit_y', 'all', 'clock', 'picture'):
                menu.addAction(self._actions[name])
        menu.exec(point)

    def _limits(self, lane, point):
        def apply(text):
            try:
                hi, lo = (timefmt.parse_number(x) for x in text)
            except ValueError:
                return False
            if not hi > lo:
                return False
            self._plot.set_scale(lane, lo, hi)
        FieldPopup(self, [(tr('Верх'), timefmt.fmt_num(lane.hi, 5, False)), (tr('Низ'), timefmt.fmt_num(lane.lo, 5, False))],
                   apply, width=110).open_at(point)

    # -- метки ------------------------------------------------------------------

    def _add_mark(self, t: float | None = None):
        rec = self._rec
        if t is None:
            a, b = self._plot.view
            t = rec.span()[1] if self._plot.follow else self._plot.cursor_time
            t = (a + b) / 2 if t is None else t
        mark = rec.add_mark(t)
        if not rec.live:
            self._plot.refresh_marks()
            self._overview.update()
        self._edit_mark(mark, self._plot.place_of(t))

    def _edit_mark(self, mark, point: QPoint):
        rec = self._rec

        def rename(text):
            if text[0].strip() != mark.text:
                self._change_mark(rec, mark, text=text[0].strip())
        popup = FieldPopup(self, [(tr('Подпись метки'), mark.text)], rename, keep=True,
                           delete=lambda: self._change_mark(rec, mark, delete=True))
        popup.open_at(point)

    def _move_mark(self, mark, t: float):
        self._change_mark(self._rec, mark, t=t)

    def _change_mark(self, rec, mark, **change):
        try:
            rec.change_mark(mark, **change)
        except BAD_FILE as e:
            tell(self, tr('Метка не сохранена'), reason(e))
        if rec is self._rec:
            self._plot.refresh_marks()
            self._overview.update()

    def _jump(self, forward: bool):
        """К соседней метке или разрыву связи."""
        a, b = self._plot.view
        mid, eps = (a + b) / 2, (b - a) * 1e-6
        points = sorted([m.t for m in self._rec.marks] + [g.t0 for g in self._rec.gaps])
        found = [t for t in points if (t > mid + eps if forward else t < mid - eps)]
        if found:
            self._plot.go_to(found[0] if forward else found[-1])

    # -- каналы -----------------------------------------------------------------

    def _pick(self, col: int):
        self._channels.set_current(col)
        self._plot.set_current(col)
        self._spectrum.refresh()

    def _on_visibility(self):
        self._save_channels()
        self._plot.refresh_channels()
        self._overview.refresh()
        self._refresh_low()

    def _edit_channel(self, col: int):
        from ui.channel_dialog import ChannelDialog
        rec = self._rec
        if rec is None:
            return
        end = rec.span()[1]
        span = self._plot.selection or ((end - 1, end) if rec is self._live else self._plot.view)
        dialog = ChannelDialog(rec, col if col >= 0 else self._plot.current, span, self)
        if not dialog.exec() or rec is not self._rec:
            return
        dialog.apply()
        self._save_channels()
        self._plot.refresh_channels()
        self._plot.fit_y()
        self._channels.refresh()
        self._find.set_recording(rec)
        self._overview.refresh()
        self._refresh_low()

    def _save_channels(self):
        """Свойства каналов хранятся в файле, а у своих записей ещё и для следующей записи с этого источника."""
        rec = self._rec
        try:
            rec.save_channels()
        except BAD_FILE as e:
            log.warning('каналы не сохранены: %s', e)
        name = (rec.meta.get('source') or {}).get('profile')
        if name and rec.id in self._mine:
            config.set('channels', name, value={
                c.key: {'name': c.name, 'unit': c.unit, 'a': c.a, 'b': c.b, 'color': c.color, 'visible': c.visible}
                for c in rec.channels})

    # ------------------------------------------------------------------
    # Диалоги
    # ------------------------------------------------------------------

    def _export(self, what: str = ''):
        from ui.export_dialog import ExportDialog
        if self._rec is not None:
            ExportDialog(self._rec, self._plot, what, self).exec()

    def _library(self):
        from ui.library_dialog import LibraryDialog
        dialog = LibraryDialog(self._records_folder(), self._release_paths, self)
        if dialog.exec() and dialog.path:
            self.open_path(dialog.path)
        self._scan()

    def _release_paths(self, paths) -> bool:
        """Файлы записи сейчас переименуют или удалят: отпустить их. False — запись идёт."""
        paths = {Path(p) for p in paths}
        if self._live is not None and paths & {p.path for p in self._live.parts}:
            return False
        if self._rec is not None and paths & {p.path for p in self._rec.parts}:
            self._leave_old()
            self._home()
        self._refresh()
        return True

    def _settings(self):
        from ui.settings_dialog import SettingsDialog
        dialog = SettingsDialog(self._acq is not None, self)
        if dialog.exec():
            dialog.apply()
            config.save()
            set_lang(config.get('language') or system_lang())
            theme.apply(config.get('ui', 'theme', default='auto'), config.get('ui', 'scale', default=1.0))
            self.retranslate()
            self._scan()

    def _keys(self):
        from ui.keys_dialog import KeysDialog
        KeysDialog(self).exec()

    def report_failure(self, log_path):
        """Действие сорвалось из-за ошибки в программе; подробности в журнале."""
        self._banner.say('failure', tr('Ошибка в программе. Запись это не прерывает'), 'bad', tr('Журнал') if log_path else '',
                         lambda: show_in_folder(log_path))

    # ------------------------------------------------------------------
    # Выход
    # ------------------------------------------------------------------

    def _leave(self):
        self.show()
        self.close()

    def closeEvent(self, e):
        app = QGuiApplication.instance()
        if self._acq is not None and not self._quit and not app.isSavingSession():
            answer = ask(self, tr('Идёт запись'), '', [tr('Остановить и выйти'), tr('Писать дальше в фоне'), tr('Отмена')])
            if answer == 0:
                self._quit = True
                self._acq.stop()
            elif answer == 1:
                self._to_tray()
            e.ignore()
            return
        self._fast.stop()
        self._slow.stop()
        self._keep()
        if self._acq is not None:
            self._acq.stop()
            self._acq.wait()
        self._stop_convert()
        for job in list(self._jobs):
            job.cancel()
            job.wait(5000)
        self._fetcher.stop()
        for rec in {id(r): r for r in (self._rec, *self._closing) if r is not None}.values():
            rec.close()
        if self._tray is not None:
            self._tray.hide()
        super().closeEvent(e)
        app.quit()

    @property
    def stuck(self) -> bool:
        """Фоновое дело не закончилось и после ожидания: например, пропал сетевой диск."""
        return any(job.isRunning() for job in self.findChildren(Job))

    def _to_tray(self):
        """Окно убрано, запись идёт. Без области уведомлений окно просто сворачивается."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.showMinimized()
            return
        if self._tray is None:
            self._tray = QSystemTrayIcon(self.windowIcon(), self)
            self._tray.activated.connect(lambda why: self._from_tray() if why != QSystemTrayIcon.ActivationReason.Context else None)
            menu = QMenu(self)
            menu.addAction(tr('Показать окно'), self._from_tray)
            menu.addAction(tr('Остановить запись'), lambda: (self._from_tray(), self._toggle_record()))
            self._tray.setContextMenu(menu)
            self.windowTitleChanged.connect(self._tray.setToolTip)
        self._tray.setToolTip(self.windowTitle())
        self._tray.show()
        self.hide()

    def _from_tray(self):
        self._tray.hide()
        self.showNormal() if not self.isMaximized() else self.showMaximized()
        self.activateWindow()
