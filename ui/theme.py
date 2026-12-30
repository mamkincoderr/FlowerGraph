"""Цвета, шрифты и оформление. Всё, что рисуется вручную, берёт цвета отсюда."""

from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPalette
from PySide6.QtWidgets import QApplication

from core.places import local_dir

BASE_PT = 11.0                         # размер основного текста при масштабе 100 %
SCALES = (90, 100, 115, 130, 150, 175)
# Одни части Qt берут шрифт системы, мельче основного, другие при смене размера отстают на шаг:
# тем и другим размер задаётся отдельно.
OWN_FONT = ('QMenu', 'QMenuBar', 'QMessageBox', 'QTipLabel', 'QStatusBar', 'QPushButton', 'QCheckBox', 'QRadioButton',
            'QToolButton', 'QAbstractItemView', 'QListView', 'QHeaderView', 'QComboMenuItem', 'QComboLineEdit', 'QLabel',
            'QComboBox', 'QLineEdit', 'QAbstractSpinBox', 'QTextEdit', 'QGroupBox')


@dataclass(frozen=True)
class Colors:
    page: str                          # фон окна
    surface: str                       # фон графика и списков
    text: str
    dim: str                           # подписи осей, второстепенный текст
    grid: str
    axis: str
    line: str                          # разделители
    hover: str
    press: str
    accent: str                        # выбор и фокус
    on_accent: str
    channels: tuple                    # восемь различимых цветов в проверенном порядке
    good: str = '#0aac23'
    warn: str = '#fbb315'
    bad: str = '#dc3c3d'


LIGHT = Colors('#f5f3f1', '#ffffff', '#191919', '#666666', '#e7e7e7', '#c2c2c2', '#dedbd7', '#e9e6e2', '#dcd8d3',
               '#565d8c', '#ffffff',
               ('#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'))
DARK = Colors('#111113', '#191919', '#efefef', '#9c9c9c', '#303030', '#474747', '#2c2c30', '#26262a', '#34343a',
              '#a3aadb', '#15151a',
              ('#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'))


class Theme(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.mode = 'auto'             # auto, light, dark
        self.scale = 1.0
        self.c = LIGHT
        self._watching = False

    @property
    def dark(self) -> bool:
        return self.c is DARK

    def apply(self, mode: str | None = None, scale: float | None = None):
        app = QApplication.instance()
        if mode is not None:
            self.mode = mode
        if scale is not None:
            self.scale = scale
        hints = app.styleHints()
        if not self._watching:
            self._watching = True
            hints.colorSchemeChanged.connect(lambda *_: self.apply() if self.mode == 'auto' else None)
        dark = self.mode == 'dark' or (self.mode == 'auto' and hints.colorScheme() == Qt.ColorScheme.Dark)
        self.c = DARK if dark else LIGHT
        app.setStyle('Fusion')
        app.setPalette(self._palette())
        app.setStyleSheet(self._style())
        # Шрифты последними: смена стиля возвращает им размер системы.
        app.setFont(self.font())
        for name in OWN_FONT:
            app.setFont(self.font(), name)
        self.changed.emit()

    def font(self, size: float = 1.0, bold: bool = False) -> QFont:
        """size — доля от основного размера."""
        f = QFont('Segoe UI')
        f.setStyleHint(QFont.StyleHint.SansSerif)
        f.setPointSizeF(BASE_PT * self.scale * size)
        if bold:
            f.setWeight(QFont.Weight.DemiBold)
        return f

    def px(self, value: float) -> int:
        """Размер в пикселях, растущий вместе с текстом."""
        return round(value * self.scale)

    def color(self, i: int) -> str:
        """Цвет канала по номеру. После восьми цвета повторяются: различать помогают дорожки и подписи."""
        return self.c.channels[i % len(self.c.channels)]

    def channel(self, stored: str, i: int) -> QColor:
        """Цвет из записи; «#3» — третий цвет палитры, поэтому он меняется вместе с темой."""
        if stored.startswith('#') and len(stored) <= 3 and stored[1:].isdigit():
            return QColor(self.color(int(stored[1:])))
        return QColor(stored) if stored else QColor(self.color(i))

    # -- внутреннее ---------------------------------------------------------

    def _palette(self) -> QPalette:
        c = self.c
        p = QPalette()
        role = QPalette.ColorRole
        for r, v in ((role.Window, c.page), (role.WindowText, c.text), (role.Base, c.surface), (role.Text, c.text),
                     (role.AlternateBase, c.page), (role.Button, c.page), (role.ButtonText, c.text),
                     (role.ToolTipBase, c.surface), (role.ToolTipText, c.text), (role.PlaceholderText, c.dim),
                     (role.Highlight, c.accent), (role.HighlightedText, c.on_accent), (role.Link, c.accent),
                     (role.Mid, c.line), (role.Dark, c.axis), (role.Light, c.surface), (role.Midlight, c.hover)):
            p.setColor(r, QColor(v))
        for r in (role.WindowText, role.Text, role.ButtonText):
            p.setColor(QPalette.ColorGroup.Disabled, r, QColor(c.axis))
        return p

    def _image(self, name: str, color: str) -> str:
        """Файл со значком нужного цвета и размера: стиль Qt берёт картинки только из файлов."""
        from ui.icons import pixmap
        size = self.px(16)
        path = local_dir('theme') / f'{name}_{color[1:]}_{size}.png'
        if not path.exists():
            pixmap(name, size, color).save(str(path))
        return path.as_posix()

    def _style(self) -> str:
        c, px = self.c, self.px
        line = px(24)
        up, down, small = self._image('up', c.dim), self._image('down', c.dim), px(16)
        check, part = self._image('check', c.on_accent), self._image('minus', c.on_accent)
        return f"""
QToolTip {{ background: {c.surface}; color: {c.text}; border: 1px solid {c.axis}; padding: {px(4)}px {px(7)}px; }}
QToolBar {{ background: {c.page}; border: none; border-bottom: 1px solid {c.line}; spacing: {px(2)}px;
    padding: {px(4)}px {px(6)}px; }}
QToolBar::separator {{ background: {c.line}; width: 1px; margin: {px(6)}px {px(6)}px; }}
QToolButton {{ border: none; border-radius: {px(6)}px; padding: {px(5)}px {px(7)}px; color: {c.text}; }}
QToolButton:hover {{ background: {c.hover}; }}
QToolButton:pressed, QToolButton:open {{ background: {c.press}; }}
QToolButton:checked {{ background: {c.press}; }}
QToolButton:disabled {{ color: {c.axis}; }}
QToolButton::menu-indicator {{ image: none; }}
#qt_toolbar_ext_button {{ padding: 0; }}
QPushButton {{ background: {c.surface}; border: 1px solid {c.axis}; border-radius: {px(6)}px;
    padding: {px(6)}px {px(16)}px; color: {c.text}; min-height: {px(20)}px; }}
QPushButton:hover {{ background: {c.hover}; }}
QPushButton:pressed {{ background: {c.press}; }}
QPushButton:checked {{ background: {c.press}; }}
QPushButton:default {{ background: {c.accent}; border-color: {c.accent}; color: {c.on_accent}; }}
QPushButton:default:hover {{ background: {c.accent}; border-color: {c.text}; }}
QPushButton:disabled {{ color: {c.axis}; background: {c.page}; border-color: {c.line}; }}
QPushButton:focus {{ border-color: {c.accent}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: {c.surface}; border: 1px solid {c.axis};
    border-radius: {px(5)}px; padding: {px(4)}px {px(7)}px; min-height: {px(20)}px; color: {c.text};
    selection-background-color: {c.accent}; selection-color: {c.on_accent}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {c.accent}; }}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{ color: {c.dim}; background: {c.page}; }}
QComboBox::drop-down {{ border: none; width: {line}px; }}
QComboBox::down-arrow {{ image: url("{down}"); width: {small}px; height: {small}px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; background: transparent; width: {line}px;
    subcontrol-origin: border; }}
QSpinBox::up-button {{ subcontrol-position: top right; margin-top: 2px; }}
QSpinBox::down-button {{ subcontrol-position: bottom right; margin-bottom: 2px; }}
QSpinBox::up-arrow {{ image: url("{up}"); width: {px(13)}px; height: {px(13)}px; }}
QSpinBox::down-arrow {{ image: url("{down}"); width: {px(13)}px; height: {px(13)}px; }}
QCheckBox::indicator, QTreeView::indicator {{ width: {small}px; height: {small}px; border: 1px solid {c.dim};
    border-radius: {px(4)}px; background: {c.surface}; }}
QCheckBox::indicator:hover, QTreeView::indicator:hover {{ border-color: {c.text}; }}
QCheckBox::indicator:checked, QTreeView::indicator:checked {{ background: {c.accent}; border-color: {c.accent};
    image: url("{check}"); }}
QTreeView::indicator:indeterminate {{ background: {c.accent}; border-color: {c.accent}; image: url("{part}"); }}
QCheckBox::indicator:disabled {{ border-color: {c.axis}; background: {c.page}; }}
QCheckBox {{ spacing: {px(8)}px; }}
QComboBox QAbstractItemView {{ background: {c.surface}; border: 1px solid {c.axis}; outline: none;
    selection-background-color: {c.press}; selection-color: {c.text}; }}
QComboBox QAbstractItemView::item {{ min-height: {px(26)}px; padding: 0 {px(6)}px; }}
QMenu {{ background: {c.surface}; border: 1px solid {c.axis}; padding: {px(4)}px; }}
QMenu::item {{ padding: {px(6)}px {px(26)}px {px(6)}px {px(12)}px; border-radius: {px(4)}px; }}
QMenu::item:selected {{ background: {c.hover}; }}
QMenu::item:disabled {{ color: {c.dim}; }}
QMenu::separator {{ height: 1px; background: {c.line}; margin: {px(4)}px {px(8)}px; }}
QMenu::icon {{ padding-left: {px(8)}px; }}
QHeaderView::section {{ background: {c.page}; color: {c.dim}; border: none; border-bottom: 1px solid {c.line};
    padding: {px(5)}px {px(8)}px; }}
QTableView, QTreeView, QListView {{ background: {c.surface}; border: none; outline: none; gridline-color: {c.line};
    selection-background-color: {c.press}; selection-color: {c.text}; }}
QTableView::item, QTreeView::item, QListView::item {{ padding: {px(4)}px {px(6)}px; }}
QTableCornerButton::section {{ background: {c.page}; border: none; }}
QSplitter::handle {{ background: {c.line}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QAbstractScrollArea::corner {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: {px(12)}px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: {px(12)}px; margin: 0; }}
QScrollBar::handle {{ background: {c.axis}; border-radius: {px(4)}px; margin: 2px; }}
QScrollBar::handle:vertical {{ min-height: {px(30)}px; }}
QScrollBar::handle:horizontal {{ min-width: {px(30)}px; }}
QScrollBar::handle:hover {{ background: {c.dim}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: none;
    width: 0; height: 0; }}
QProgressBar {{ background: {c.hover}; border: none; border-radius: {px(3)}px; height: {px(6)}px; }}
QProgressBar::chunk {{ background: {c.accent}; border-radius: {px(3)}px; }}
QLabel[dim="true"] {{ color: {c.dim}; }}
QLabel[bad="true"] {{ color: {c.bad}; }}
QDialog {{ background: {c.page}; }}
"""


theme = Theme()


def text_width(font: QFont, text: str) -> float:
    return QFontMetricsF(font).horizontalAdvance(text)


def mix(a: str | QColor, b: str | QColor, k: float) -> QColor:
    """Цвет между a и b: k = 0 — a, k = 1 — b."""
    a, b = QColor(a), QColor(b)
    return QColor(*(round(x + (y - x) * k) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))


def alpha(color: str | QColor, a: float) -> QColor:
    q = QColor(color)
    q.setAlphaF(a)
    return q
