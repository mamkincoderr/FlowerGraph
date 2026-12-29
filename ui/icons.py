"""Значки: линии 24×24, цвет подставляется под тему."""

import weakref

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ui.theme import theme

_P = {
    'menu': '<path d="M4 7h16M4 12h16M4 17h16"/>',
    'more': '<path d="M12 5.5h.01M12 12h.01M12 18.5h.01" stroke-width="3.2"/>',
    'record': '<circle cx="12" cy="12" r="7" fill="COLOR"/>',
    'stop': '<rect x="6" y="6" width="12" height="12" rx="1.5" fill="COLOR"/>',
    'open': '<path d="M3 18.5V6a1.5 1.5 0 0 1 1.5-1.5H9l2 2.5h7.5A1.5 1.5 0 0 1 20 8.5V10M3 18.5 6 10h16l-3 8.5z"/>',
    'save': '<path d="M12 4v11m-4.5-4.5L12 15l4.5-4.5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>',
    'export': '<path d="M12 15V4M7.5 8.5 12 4l4.5 4.5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4"/>',
    'library': '<path d="M8.5 6H20M8.5 12H20M8.5 18H20M4 6h.01M4 12h.01M4 18h.01"/>',
    'settings': '<path d="M4 7h9m4.5 0H20M4 17h2.5m4.5 0h9"/><circle cx="15.2" cy="7" r="2.3"/><circle cx="8.8" cy="17" r="2.3"/>',
    'back': '<path d="M8.5 5 3.5 10l5 5M3.5 10h11a5 5 0 0 1 0 10H9"/>',
    'forward': '<path d="M15.5 5l5 5-5 5M20.5 10h-11a5 5 0 0 0 0 10H15"/>',
    'all': '<path d="M3 5v14M21 5v14M7 12h10M9.5 9 6.5 12l3 3M14.5 9l3 3-3 3"/>',
    'fit_y': '<path d="M5 3h14M5 21h14M12 7v10M9 9.5 12 6.5l3 3M9 14.5l3 3 3-3"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'minus': '<path d="M5 12h14"/>',
    'live': '<path d="M5 6l7 6-7 6zM12.5 6l7 6-7 6zM21 6v12" fill="COLOR"/>',
    'mark': '<path d="M6 21V4M6 4.5h11.5L14.5 8.5l3 4H6"/>',
    'measure': '<path d="M17 5H7l6 7-6 7h10"/>',
    'spectrum': '<path d="M4 20V9.5M8 20V4M12 20v-7M16 20v-4.5M20 20v-2.5"/>',
    'log': '<path d="M5.5 3.5v17M5.5 20.5h14M5.5 13h14M5.5 8.5h14M5.5 5.5h14"/>',
    'lanes': '<rect x="3.5" y="4" width="17" height="6.5" rx="1"/><rect x="3.5" y="13.5" width="17" height="6.5" rx="1"/>',
    'smooth': '<path d="M3 15c2.5 0 3-7 6-7s3 8 6 8 3.5-6 6-6"/>',
    'find': '<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5.5 5.5"/>',
    'picture': '<rect x="3.5" y="5" width="17" height="14" rx="1.5"/><path d="M4 16.5l5-5 4 4 3-3 4 4"/><circle cx="15.5" cy="9" r="1.2"/>',
    'copy': '<rect x="8.5" y="8.5" width="11.5" height="11.5" rx="1.5"/><path d="M15.5 8.5V5.5A1.5 1.5 0 0 0 14 4H5.5A1.5 1.5 0 0 0 4 5.5V14a1.5 1.5 0 0 0 1.5 1.5h3"/>',
    'close': '<path d="M6 6l12 12M18 6 6 18"/>',
    'left': '<path d="M14.5 6 8.5 12l6 6"/>',
    'right': '<path d="M9.5 6l6 6-6 6"/>',
    'down': '<path d="M6.5 9.5 12 15l5.5-5.5"/>',
    'up': '<path d="M6.5 14.5 12 9l5.5 5.5"/>',
    'warn': '<path d="M12 4 2.5 20h19zM12 10v4.5M12 17.3h.01"/>',
    'check': '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    'refresh': '<path d="M19.5 9A8 8 0 1 0 20 13M20 4v5h-5"/>',
    'folder': '<path d="M3.5 18V6.5A1.5 1.5 0 0 1 5 5h4.5l2 2.5H19A1.5 1.5 0 0 1 20.5 9v9a1.5 1.5 0 0 1-1.5 1.5H5A1.5 1.5 0 0 1 3.5 18z"/>',
    'edit': '<path d="M4 20l1-4.5L16 4.5l3.5 3.5L8.5 19zM13.5 7l3.5 3.5"/>',
    'trash': '<path d="M4.5 7h15M9.5 7V4.5h5V7M6.5 7l1 13h9l1-13M10.5 11v5.5M13.5 11v5.5"/>',
    'net': '<path d="M4.5 10a11 11 0 0 1 15 0M7.5 13.5a6.5 6.5 0 0 1 9 0M12 18h.01"/>',
    'port': '<path d="M8 3v5M16 3v5M6 8h12v4a6 6 0 0 1-12 0zM12 18v3"/>',
    'show': '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
    'hide': '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/><path d="M4 4l16 16"/>',
    'clock': '<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5.2l3.4 2"/>',
    'wave': '<path d="M3 12c1.5-5 3-7 4.5-7 4 0 5 14 9 14 1.5 0 3-2 4.5-7"/>',
}

_users: list = []


def pixmap(name: str, size: int, color: str = '', dpr: float = 1.0) -> QPixmap:
    color = color or theme.c.text
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{_P[name]}</svg>').replace('COLOR', color)
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, pm.width(), pm.height()))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str = '') -> QIcon:
    out = QIcon()
    for size in (20, 24, 32, 40, 48, 64):
        out.addPixmap(pixmap(name, size, color))
        out.addPixmap(pixmap(name, size, theme.c.axis), QIcon.Mode.Disabled)
    return out


def set_icon(widget, name: str, color: str = '', size: float = 22):
    """Поставить значок и обновлять его при смене темы. color — имя цвета темы или значение."""
    ref = weakref.ref(widget)
    _users[:] = [u for u in _users if u[0]() is not None and u[0]() is not widget]
    _users.append((ref, name, color, size))
    _paint(widget, name, color, size)


def _paint(widget, name, color, size):
    widget.setIcon(icon(name, getattr(theme.c, color, color) if color else ''))
    if hasattr(widget, 'setIconSize'):
        px = theme.px(size)
        widget.setIconSize(QSize(px, px))


def _repaint():
    alive = []
    for ref, name, color, size in _users:
        widget = ref()
        if widget is None:
            continue
        try:
            _paint(widget, name, color, size)
            alive.append((ref, name, color, size))
        except RuntimeError:           # виджет Qt уже удалён
            pass
    _users[:] = alive


theme.changed.connect(_repaint)
