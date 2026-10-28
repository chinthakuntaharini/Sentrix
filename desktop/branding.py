"""
Sentrix brand artwork.

    desktop/assets/sentrix_emblem.png   the round mark: crosshair ring, S and car (dark centre kept)
    desktop/assets/sentrix_logo.png     the full logo: mark, SENTRIX wordmark and tagline (for dark
                                        backgrounds only - the wordmark is white)
    sentrix_icon.ico (project root)     the mark as a multi-size Windows icon (window, taskbar, tray,
                                        desktop shortcut); rebuild it with create_icon.py
"""

import os

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication, QIcon, QPixmap

ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
EMBLEM_PATH = os.path.join(ASSETS_DIR, "sentrix_emblem.png")
LOGO_PATH = os.path.join(ASSETS_DIR, "sentrix_logo.png")
ICON_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sentrix_icon.ico")


def _ratio() -> float:
    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    return max(1.0, screen.devicePixelRatio() if screen is not None else 1.0)


def _scaled(path: str, width: int = 0, height: int = 0) -> QPixmap:
    """The artwork at a logical width or height, rendered for the screen's pixel density."""
    source = QPixmap(path)
    if source.isNull():
        return QPixmap()
    ratio = _ratio()
    if width:
        result = source.scaledToWidth(max(1, round(width * ratio)), Qt.TransformationMode.SmoothTransformation)
    else:
        result = source.scaledToHeight(max(1, round(height * ratio)), Qt.TransformationMode.SmoothTransformation)
    result.setDevicePixelRatio(ratio)
    return result


def emblem_pixmap(size: int) -> QPixmap:
    """The round mark, `size` logical pixels square (null if the artwork is missing)."""
    return _scaled(EMBLEM_PATH, height=size)


def logo_pixmap(width: int) -> QPixmap:
    """The full logo, `width` logical pixels wide (null if the artwork is missing)."""
    return _scaled(LOGO_PATH, width=width)


def app_icon() -> QIcon:
    """Window / taskbar / tray icon: the multi-size .ico, or the mark itself as a fallback."""
    icon = QIcon(ICON_PATH) if os.path.exists(ICON_PATH) else QIcon()
    return icon if not icon.isNull() else QIcon(EMBLEM_PATH)
