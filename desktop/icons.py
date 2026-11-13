"""
Line icons for the desktop UI.

Small stroke icons drawn from inline SVG (24 x 24 grid) and rendered with QtSvg,
so they stay crisp at any scale and take the theme colours. No icon files or
extra packages are needed.

    icon("bell")                         -> QIcon, muted normally, amber when checked/selected
    pixmap("gear", theme.TEXT_2, 16)     -> QPixmap for custom painting
"""

from typing import Dict, Optional, Tuple

from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from desktop import theme

# Path data only; stroke styling is added by _svg().
_PATHS: Dict[str, str] = {
    "live": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9" r="1.6"/>'
            '<path d="M3 17l5-5 4 4 3-3 6 6"/>',
    "bell": '<path d="M6 9a6 6 0 0 1 12 0c0 6 2.5 8 2.5 8h-17S6 15 6 9z"/><path d="M10.3 20.5a2 2 0 0 0 3.4 0"/>',
    "clipboard": '<rect x="8.5" y="2.5" width="7" height="4" rx="1"/>'
                 '<path d="M15.5 4.5h2a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2h2"/>'
                 '<path d="M9 11.5h6M9 15.5h6"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/>',
    "cameras": '<rect x="3.5" y="3.5" width="17" height="17" rx="2"/><circle cx="12" cy="10.5" r="3"/>'
               '<path d="M8 17h8"/>',
    "tools": '<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.5-3.5a6 6 0 0 1-7.9 7.9l-6.9 6.9'
             'a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z"/>',
    "help": '<circle cx="12" cy="12" r="9"/><path d="M9.2 9.2a2.9 2.9 0 0 1 5.6 1c0 2-2.8 2.6-2.8 4"/>'
            '<path d="M12 17.2h.01"/>',
    "camera": '<path d="M14.5 4h-5L7.5 7H4.5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h15a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3z"/>'
              '<circle cx="12" cy="13" r="3.5"/>',
    "video": '<rect x="2.5" y="6.5" width="13" height="11" rx="2"/><path d="M15.5 10.5l6-3.5v10l-6-3.5z"/>',
    "video-fill": '<rect x="1.5" y="5.5" width="14" height="13" rx="2.5" fill="{c}" stroke="none"/>'
                  '<path d="M16.5 10.2l6-3.7v11l-6-3.7z" fill="{c}" stroke="none"/>',
    "gear": '<path d="M12.2 2h-.4a2 2 0 0 0-2 2v.2a2 2 0 0 1-1 1.7l-.4.3a2 2 0 0 1-2 0l-.2-.1a2 2 0 0 0-2.7.7'
            'l-.2.4a2 2 0 0 0 .7 2.7l.2.1a2 2 0 0 1 1 1.7v.5a2 2 0 0 1-1 1.7l-.2.1a2 2 0 0 0-.7 2.7l.2.4'
            'a2 2 0 0 0 2.7.7l.2-.1a2 2 0 0 1 2 0l.4.3a2 2 0 0 1 1 1.7v.2a2 2 0 0 0 2 2h.4a2 2 0 0 0 2-2v-.2'
            'a2 2 0 0 1 1-1.7l.4-.3a2 2 0 0 1 2 0l.2.1a2 2 0 0 0 2.7-.7l.2-.4a2 2 0 0 0-.7-2.7l-.2-.1'
            'a2 2 0 0 1-1-1.7v-.5a2 2 0 0 1 1-1.7l.2-.1a2 2 0 0 0 .7-2.7l-.2-.4a2 2 0 0 0-2.7-.7l-.2.1'
            'a2 2 0 0 1-2 0l-.4-.3a2 2 0 0 1-1-1.7V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/>',
    "expand": '<path d="M8 3.5H5.5a2 2 0 0 0-2 2V8M20.5 8V5.5a2 2 0 0 0-2-2H16M3.5 16v2.5a2 2 0 0 0 2 2H8'
              'M16 20.5h2.5a2 2 0 0 0 2-2V16"/>',
    "collapse": '<path d="M8 3.5V6a2 2 0 0 1-2 2H3.5M20.5 8H18a2 2 0 0 1-2-2V3.5M3.5 16H6a2 2 0 0 1 2 2v2.5'
                'M16 20.5V18a2 2 0 0 1 2-2h2.5"/>',
    "enlarge": '<path d="M14.5 3.5h6v6M9.5 20.5h-6v-6M20.5 3.5l-7 7M3.5 20.5l7-7"/>',
    "shrink": '<path d="M4 14h6v6M20 10h-6V4M14 10l6.5-6.5M3.5 20.5L10 14"/>',
    "car": '<path d="M5 11.5l1.6-4.3A2 2 0 0 1 8.5 6h7a2 2 0 0 1 1.9 1.2l1.6 4.3"/>'
           '<rect x="3" y="11.5" width="18" height="6" rx="1.5"/><path d="M5.5 17.5v2M18.5 17.5v2"/>'
           '<circle cx="7.5" cy="14.5" r="1"/><circle cx="16.5" cy="14.5" r="1"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20.5 20.5l-4.5-4.5"/>',
    "download": '<path d="M20.5 15v3.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V15"/><path d="M7.5 10.5l4.5 4.5 4.5-4.5"/>'
                '<path d="M12 15V3.5"/>',
    "image": '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/>'
             '<path d="M21 15l-5-5L5 21"/>',
    "map": '<path d="M9 4 3.5 6v14L9 18l6 2 5.5-2V4L15 6 9 4z"/><path d="M9 4v14M15 6v14"/>',
    "pulse": '<path d="M2.5 12h4l3-8 5 16 3-8h4"/>',
    "chip": '<rect x="6" y="6" width="12" height="12" rx="1.5"/><rect x="9.5" y="9.5" width="5" height="5"/>'
            '<path d="M9.5 2.5v3.5M14.5 2.5v3.5M9.5 18v3.5M14.5 18v3.5M2.5 9.5H6M2.5 14.5H6M18 9.5h3.5M18 14.5h3.5"/>',
    "database": '<ellipse cx="12" cy="5.5" rx="8" ry="3"/><path d="M4 5.5v13c0 1.7 3.6 3 8 3s8-1.3 8-3v-13"/>'
                '<path d="M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3"/>',
    "queue": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 9h10M7 13h10M7 17h6"/>',
    "back": '<path d="M19 12H5M11 18l-6-6 6-6"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "trash": '<path d="M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2M10 11v6M14 11v6"/>',
    "refresh": '<path d="M21.5 2v6h-6M21.34 15.57a9 9 0 1 1-2.51-8.57L21.5 8"/>',
}

_cache: Dict[Tuple, QPixmap] = {}


def _svg(name: str, colour: str, stroke: float) -> bytes:
    body = _PATHS[name].replace("{c}", colour)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{colour}" '
            f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{body}</svg>').encode()


def _ratio() -> float:
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    return max(1.0, screen.devicePixelRatio() if screen is not None else 1.0)


def pixmap(name: str, colour: str = theme.TEXT_2, size: int = 18, ratio: Optional[float] = None,
           stroke: float = 1.75) -> QPixmap:
    """The named icon as a pixmap of `size` logical pixels."""
    ratio = ratio or _ratio()
    key = (name, colour, size, round(ratio, 2), stroke)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    device = max(1, int(round(size * ratio)))
    pix = QPixmap(device, device)
    pix.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(_svg(name, colour, stroke)))
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    renderer.render(painter, QRectF(0, 0, device, device))
    painter.end()
    pix.setDevicePixelRatio(ratio)
    _cache[key] = pix
    return pix


def icon(name: str, colour: str = theme.TEXT_2, active: Optional[str] = theme.ACCENT, size: int = 18) -> QIcon:
    """A QIcon: `colour` normally, `active` when the button is checked or the tab is selected."""
    result = QIcon()
    for ratio in (1.0, 2.0):
        result.addPixmap(pixmap(name, colour, size, ratio), QIcon.Mode.Normal, QIcon.State.Off)
        result.addPixmap(pixmap(name, theme.TEXT_3, size, ratio), QIcon.Mode.Disabled, QIcon.State.Off)
        if active:
            result.addPixmap(pixmap(name, active, size, ratio), QIcon.Mode.Normal, QIcon.State.On)
            result.addPixmap(pixmap(name, active, size, ratio), QIcon.Mode.Active, QIcon.State.On)
            result.addPixmap(pixmap(name, active, size, ratio), QIcon.Mode.Selected, QIcon.State.On)
    return result
