"""
Multi-camera monitoring grid.

Shows up to 36 live camera tiles in a 2x2, 4x4 or 6x6 layout, switchable at
runtime. Clicking a tile enlarges it; the enlarged camera also gets AI priority.

The grid only *previews*: on a timer it asks the engine for each visible
camera's latest frame and overlay data and paints them. No detection or OCR is
triggered from here, so switching to a 36-tile layout does not start 36
inference pipelines.
"""

import logging
import math
import time
from typing import Any, Dict, List, Optional

import cv2
import numpy as np
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPainterPath,
                         QPen, QPixmap, QShortcut)
from PyQt6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QSizePolicy, QStackedWidget, QToolTip, QVBoxLayout, QWidget)

from desktop import icons, theme
from multicam.camera_config import ROLE_LABELS, CameraRegistry
from multicam.timeutil import format_local

logger = logging.getLogger(__name__)

GRID_LAYOUTS = (2, 4, 6)                 # tiles per side -> 4, 16, 36 tiles
MAX_TILES = GRID_LAYOUTS[-1] ** 2
_REFRESH_MS = {2: 16, 4: 66, 6: 100}     # how often tiles look for a new frame, per layout (a tick without one is cheap)
# One enlarged camera: look for a new frame twice per video frame, so every frame of a
# 30 FPS source is shown (a tick with no new frame costs next to nothing).
_SINGLE_REFRESH_MS = 16
_WALL_GAP = 8                            # space between tiles and around the wall

_STATUS_COLOURS = {
    "online": theme.SUCCESS, "connecting": theme.WARNING, "reconnecting": theme.WARNING,
    "offline": theme.DANGER, "stopped": theme.TEXT_3, "disabled": theme.TEXT_3, "unassigned": theme.TEXT_3,
}
_STATUS_TEXT = {
    "connecting": "Connecting...", "reconnecting": "Reconnecting...", "offline": "Offline",
    "stopped": "Stopped", "disabled": "Disabled",
}
# Same scheme as the original single-camera view: red watchlist, green plate read, blue vehicle only.
_BOX_WATCHLIST = QColor(255, 0, 0)
_BOX_PLATE = QColor(115, 230, 0)
_BOX_VEHICLE = QColor(0, 175, 255)
_BOX_PROBABLE = QColor(255, 193, 7)


class CameraTile(QWidget):
    """One camera view: a header strip (status, name, controls) above the live picture."""

    clicked = pyqtSignal(int)
    context_requested = pyqtSignal(int, QPoint)
    settings_clicked = pyqtSignal(int, QPoint)      # gear in the header
    enlarge_clicked = pyqtSignal(int)               # fill the camera area / back to the grid
    fullscreen_clicked = pyqtSignal(int)            # this camera on the whole screen / leave it

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.slot = index                       # global tile slot (index + page offset)
        self.camera_id: Optional[str] = None
        self.camera_name = ""
        self.overlay_mode = "boxes"
        self.show_overlays = True
        self.tz_name = ""
        self.selected = False                   # the tile the operator last worked with
        self.fullscreen_view = False            # the enlarged tile is filling the whole screen
        self._pixmap: Optional[QPixmap] = None
        self._frame_size = (0, 0)
        self._seq = -1
        self._overlay: Optional[Dict[str, Any]] = None
        self._overlay_stamp = 0.0
        self._status: Dict[str, Any] = {"status": "unassigned"}
        self._status_key: tuple = ()
        self._pixmap_for_size = (0, 0)
        self._hover_control: Optional[str] = None
        self._crop_cache: Dict[int, QImage] = {}
        self.setMinimumSize(96, 60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    # -- content --------------------------------------------------------

    def set_camera(self, camera_id: Optional[str], name: str = "") -> None:
        if camera_id != self.camera_id:
            self._pixmap, self._seq, self._overlay = None, -1, None
        self.camera_id, self.camera_name = camera_id, name
        if camera_id is None:
            self._status = {"status": "unassigned"}
        self.setToolTip(name if camera_id else "Unassigned tile - right-click to assign a camera")
        self.update()

    def set_selected(self, selected: bool) -> None:
        if selected != self.selected:
            self.selected = selected
            self.update()

    def update_view(self, frame: Optional[np.ndarray], seq: int, overlay: Optional[Dict[str, Any]],
                    status: Dict[str, Any]) -> bool:
        """Take the newest data for this tile. Returns True when a new frame was shown."""
        new_frame = redraw = False
        body = self._body_rect()
        size_key = (body.width(), body.height())
        if frame is not None and (seq != self._seq or size_key != self._pixmap_for_size):
            new_frame = seq != self._seq
            redraw = True
            self._seq = seq
            self._set_frame(frame)
            self._pixmap_for_size = size_key
        elif frame is None and self._pixmap is not None and status.get("status") != "online":
            self._pixmap = None                   # stream gone: do not keep showing a stale picture
            redraw = True

        overlay_stamp = overlay.get("timestamp", 0.0) if overlay else 0.0
        status_key = (status.get("status"), status.get("message"), status.get("last_plate"),
                      int(status.get("last_frame_time") or 0), status.get("name"))
        changed = redraw or overlay_stamp != self._overlay_stamp or status_key != self._status_key
        self._overlay, self._overlay_stamp = overlay, overlay_stamp
        self._status, self._status_key = status, status_key
        if changed:
            self.update()
        return new_frame

    def _set_frame(self, frame: np.ndarray) -> None:
        ratio = self.devicePixelRatioF()
        body = self._body_rect()
        target_w, target_h = max(1, int(body.width() * ratio)), max(1, int(body.height() * ratio))
        fh, fw = frame.shape[:2]
        scale = min(target_w / fw, target_h / fh)
        out_w, out_h = max(1, int(fw * scale)), max(1, int(fh * scale))
        interpolation = cv2.INTER_LINEAR
        small = cv2.resize(frame, (out_w, out_h), interpolation=interpolation)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        image = QImage(rgb.data, out_w, out_h, out_w * 3, QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self._pixmap = pixmap
        self._frame_size = (fw, fh)

    # -- geometry -------------------------------------------------------

    def _header_height(self) -> int:
        if self.height() >= 240 and self.width() >= 280:
            return 34
        return 28 if self.height() >= 140 and self.width() >= 180 else 22

    def _compact(self) -> bool:
        return self.width() < 220 or self.height() < 150

    def _body_rect(self) -> QRect:
        header = self._header_height()
        return QRect(1, header + 1, max(1, self.width() - 2), max(1, self.height() - header - 2))

    # Header buttons from the right edge inwards, and the tile width each one needs to be shown
    _CONTROL_MIN_WIDTH = {"fullscreen": 90, "enlarge": 110, "settings": 140}

    def _controls(self) -> List[str]:
        """Full screen, enlarge, settings - right to left. A full-screen camera needs no enlarge button."""
        order = ["fullscreen", "settings"] if self.fullscreen_view else ["fullscreen", "enlarge", "settings"]
        return [c for c in order if self.width() >= self._CONTROL_MIN_WIDTH[c]]

    def _control_rects(self) -> Dict[str, QRect]:
        header = self._header_height()
        size = 16 if header >= 34 else 14 if header >= 28 else 12
        pad = 12 if header >= 34 else 8
        gap = 14 if header >= 34 else 10 if header >= 28 else 8
        top = (header - size) // 2
        rects: Dict[str, QRect] = {}
        x = self.width() - pad - size
        for control in self._controls():
            rects[control] = QRect(x, top, size, size)
            x -= size + gap
        return rects

    def _control_at(self, pos: QPoint) -> Optional[str]:
        for name, rect in self._control_rects().items():
            if rect.adjusted(-4, -5, 4, 5).contains(pos):
                return name
        return None

    def _control_glyph(self, control: str) -> str:
        if control == "settings":
            return "gear"
        if control == "enlarge":
            return "shrink" if self.index < 0 else "enlarge"
        return "collapse" if self.fullscreen_view else "expand"

    def _control_tip(self, control: str) -> str:
        if control == "settings":
            return "Camera settings" if self.camera_id else "Assign a camera to this tile"
        if control == "enlarge":
            return "Back to the grid (Esc)" if self.index < 0 else "Enlarge in the camera area"
        return "Exit full screen (Esc)" if self.fullscreen_view else "Full screen"

    def event(self, event):
        # Header icons explain themselves
        if event.type() == QEvent.Type.ToolTip:
            control = self._control_at(event.pos())
            if control:
                QToolTip.showText(event.globalPos(), self._control_tip(control), self,
                                  self._control_rects()[control].adjusted(-4, -5, 4, 5))
                return True
        return super().event(event)

    # -- painting -------------------------------------------------------

    def _image_rect(self) -> QRectF:
        body = QRectF(self._body_rect())
        if self._pixmap is None:
            return body
        ratio = self._pixmap.devicePixelRatio()
        w, h = self._pixmap.width() / ratio, self._pixmap.height() / ratio
        return QRectF(body.left() + (body.width() - w) / 2.0, body.top() + (body.height() - h) / 2.0, w, h)

    def paintEvent(self, _event):
        painter = QPainter(self)
        status = self._status.get("status", "unassigned")
        compact = self._compact()
        header = self._header_height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0), 3, 3)

        # Wall colour in the rounded corners, then the tile surface and its header strip
        painter.fillRect(self.rect(), QColor(theme.PANEL))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillPath(shape, QColor(theme.VIDEO_BG))
        painter.save()
        painter.setClipPath(shape)
        painter.fillRect(QRect(0, 0, self.width(), header), QColor(theme.TILE_HEADER))
        painter.restore()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setPen(QColor(theme.BORDER_SUBTLE))
        painter.drawLine(1, header, self.width() - 2, header)

        painter.save()
        painter.setClipRect(self._body_rect())
        if self._pixmap is not None:
            rect = self._image_rect()
            painter.drawPixmap(rect.topLeft(), self._pixmap)
            if self.show_overlays and self.overlay_mode != "off":
                self._paint_overlays(painter, rect, compact)
        else:
            self._paint_placeholder(painter, status, compact)
        if self.camera_id:
            self._paint_footer(painter, status, compact)
        painter.restore()

        self._paint_header(painter, status, header)

        # Frame: amber for the selected tile (or keyboard focus), lighter while hovered
        if self.selected or self.hasFocus():
            colour = theme.ACCENT
        elif self.underMouse():
            colour = theme.BORDER_STRONG
        else:
            colour = theme.BORDER
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(colour), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)  # outline only, never fill over the video
        painter.drawPath(shape)
        painter.end()

    def enterEvent(self, event):
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_control = None
        self.update()
        super().leaveEvent(event)

    def _paint_placeholder(self, painter: QPainter, status: str, compact: bool) -> None:
        body = self._body_rect()
        if not self.camera_id:
            # Quiet empty tile: a camera glyph and the assignment hint
            glyph_w = 22 if compact else 40
            glyph_h = int(glyph_w * 0.75)
            text_h = 0 if body.height() < 64 else (16 if compact else 66)
            top = body.center().y() - (glyph_h + text_h) // 2
            glyph = icons.pixmap("video-fill", theme.BORDER_STRONG, glyph_w, self.devicePixelRatioF())
            painter.drawPixmap(body.center().x() - glyph_w // 2, top - (glyph_w - glyph_h) // 2, glyph)
            if not text_h:
                return
            y = top + glyph_h + 6
            if compact:
                painter.setFont(theme.ui_font(7.5))
                painter.setPen(QColor(theme.TEXT_3))
                painter.drawText(QRect(body.left(), y, body.width(), 14), Qt.AlignmentFlag.AlignHCenter,
                                 "No camera")
                return
            painter.setFont(theme.ui_font(10))
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(QRect(body.left(), y + 8, body.width(), 20), Qt.AlignmentFlag.AlignHCenter,
                             "No camera assigned")
            painter.setFont(theme.ui_font(9))
            painter.setPen(QColor(theme.TEXT_3))
            painter.drawText(QRect(body.left() + 8, y + 32, body.width() - 16, 40), Qt.AlignmentFlag.AlignHCenter,
                             "Right-click to assign a camera\nor open settings")
            return

        problem = status in ("offline", "reconnecting")
        area = body.adjusted(8, 8, -8, -8)
        painter.setPen(QColor(theme.DANGER if status == "offline" else
                              theme.WARNING if problem or status == "connecting" else theme.TEXT_2))
        painter.setFont(theme.ui_font(8 if compact else 10, bold=True))
        text = _STATUS_TEXT.get(status, "No video")
        message = self._status.get("message")
        if not message or compact:
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, text)
            return
        painter.drawText(QRect(area.left(), area.center().y() - 22, area.width(), 20),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, text)
        painter.setFont(theme.ui_font(8.5))
        painter.setPen(QColor(theme.TEXT_2))
        painter.drawText(QRect(area.left(), area.center().y() + 2, area.width(), area.height() // 2),
                         Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
                         message)

    def _paint_header(self, painter: QPainter, status: str, height: int) -> None:
        large = height >= 34
        pad = 12 if large else 8
        dot = 8 if large else 6
        controls = self._control_rects()
        right_limit = min([r.left() for r in controls.values()] + [self.width()]) - 8

        # Status dot: hollow ring for an empty tile, filled with the camera's real state otherwise
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        colour = QColor(_STATUS_COLOURS.get(status, theme.TEXT_3))
        dot_rect = QRectF(pad, height / 2.0 - dot / 2.0, dot, dot)
        if self.camera_id:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
        else:
            painter.setPen(QPen(colour, 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            dot_rect.adjust(0.7, 0.7, -0.7, -0.7)
        painter.drawEllipse(dot_rect)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # "Name | state" - the state part is dropped first when the tile is narrow
        x = pad + dot + (10 if large else 6)
        name_font = theme.ui_font(9.5 if large else 8.5 if height >= 28 else 7.5, weight=QFont.Weight.Medium)
        state_font = theme.ui_font(8.5 if large else 7.5)
        name = self.camera_name if self.camera_id else f"Camera {self.slot + 1}"
        if self.camera_id:
            role = ROLE_LABELS.get(self._status.get("role", ""), "") if status == "online" else ""
            state = role or _STATUS_TEXT.get(status, "Online" if status == "online" else "")
        else:
            state = "Unassigned"
        name_metrics, state_metrics = QFontMetrics(name_font), QFontMetrics(state_font)
        state_w = state_metrics.horizontalAdvance(state) + 21 if state else 0
        available = right_limit - x
        if name_metrics.horizontalAdvance(name) + state_w > available:
            state_w = 0
        name = name_metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(10, available - state_w))
        name_w = name_metrics.horizontalAdvance(name)
        painter.setFont(name_font)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(QRect(x, 0, name_w + 2, height),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        if state_w:
            sep_x = x + name_w + 10
            painter.setPen(QColor(theme.BORDER_STRONG))
            painter.drawLine(sep_x, height // 2 - 6, sep_x, height // 2 + 6)
            painter.setFont(state_font)
            problem = status in ("offline", "reconnecting", "connecting")
            painter.setPen(QColor(_STATUS_COLOURS.get(status, theme.TEXT_2) if problem else theme.TEXT_3))
            painter.drawText(QRect(sep_x + 10, 0, state_w, height),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, state)

        # Header controls: all usable on every tile (an empty tile enlarges to its assignment hint)
        ratio = self.devicePixelRatioF()
        for control, rect in controls.items():
            colour = theme.ACCENT if self._hover_control == control else theme.TEXT_2
            painter.drawPixmap(rect.topLeft(), icons.pixmap(self._control_glyph(control), colour, rect.width(), ratio))

    def _paint_footer(self, painter: QPainter, status: str, compact: bool) -> None:
        last_frame = self._status.get("last_frame_time") or 0.0
        plate = self._status.get("last_plate") or ""
        if not last_frame and not plate:
            return
        body = self._body_rect()
        height = 16 if compact else 22
        top = body.bottom() + 1 - height
        painter.fillRect(body.left(), top, body.width(), height, QColor(14, 16, 18, 190))
        painter.setFont(theme.mono_font(7 if compact else 8))
        if last_frame:
            stamp = format_local(_epoch_iso(last_frame), self.tz_name, "%H:%M:%S")
            painter.setPen(QColor(theme.TEXT_2) if status == "online" else QColor(theme.WARNING))
            prefix = "" if status == "online" or compact else "last frame "
            painter.drawText(QRect(body.left() + 8, top, body.width() - 16, height),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, prefix + stamp)
        if plate:
            painter.setFont(theme.mono_font(7 if compact else 9, bold=True))
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(QRect(body.left() + 8, top, body.width() - 16, height),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, plate)

    def _paint_overlays(self, painter: QPainter, rect: QRectF, compact: bool) -> None:
        overlay = self._overlay
        if not overlay or not overlay.get("items"):
            return
        if time.time() - overlay.get("timestamp", 0.0) > 2.5:
            return                                  # boxes this old no longer match the picture
        fw, fh = overlay.get("frame_size", self._frame_size)
        if not fw or not fh:
            return
        sx, sy = rect.width() / fw, rect.height() / fh
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = theme.ui_font(7 if compact else 9, bold=True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        for item in overlay["items"]:
            x1, y1, x2, y2 = item["bbox"]
            box = QRectF(rect.left() + x1 * sx, rect.top() + y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
            if item.get("watchlist_hit"):
                colour = _BOX_WATCHLIST
            elif item.get("state") == "probable":
                colour = _BOX_PROBABLE
            else:
                colour = QColor(0, 255, 64)       # Vibrant neon green matching reference video

            # 1. Subtle full bounding box outline
            painter.setPen(QPen(QColor(colour.red(), colour.green(), colour.blue(), 120), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box)

            # 2. Bright neon corner accents (reticle style from reference video)
            corner_len = max(6.0, min(24.0, min(box.width(), box.height()) * 0.22))
            pen_thick = 2 if compact else 3
            painter.setPen(QPen(colour, pen_thick))
            # Top-left
            painter.drawLine(QPointF(box.left(), box.top()), QPointF(box.left() + corner_len, box.top()))
            painter.drawLine(QPointF(box.left(), box.top()), QPointF(box.left(), box.top() + corner_len))
            # Top-right
            painter.drawLine(QPointF(box.right(), box.top()), QPointF(box.right() - corner_len, box.top()))
            painter.drawLine(QPointF(box.right(), box.top()), QPointF(box.right(), box.top() + corner_len))
            # Bottom-left
            painter.drawLine(QPointF(box.left(), box.bottom()), QPointF(box.left() + corner_len, box.bottom()))
            painter.drawLine(QPointF(box.left(), box.bottom()), QPointF(box.left(), box.bottom() - corner_len))
            # Bottom-right
            painter.drawLine(QPointF(box.right(), box.bottom()), QPointF(box.right() - corner_len, box.bottom()))
            painter.drawLine(QPointF(box.right(), box.bottom()), QPointF(box.right(), box.bottom() - corner_len))

            if self.overlay_mode != "boxes":
                continue

            plate = item.get("plate") or ""
            if plate and not item.get("plate_reliable"):
                plate += " ?"                       # read, but not confirmed

            if compact:
                label = plate
                if label:
                    text_w, text_h = metrics.horizontalAdvance(label) + 8, metrics.height() + 2
                    badge = QRectF(box.left(), max(rect.top(), box.top() - text_h), text_w, text_h)
                    painter.fillRect(badge, QColor(colour.red() // 2, colour.green() // 2, colour.blue() // 2, 220))
                    painter.setPen(QColor("#ffffff"))
                    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
                continue

            plate_crop = item.get("plate_crop")
            # 3. Floating Popup Plate Crop with Solid White Border directly above vehicle
            if plate_crop is not None and isinstance(plate_crop, np.ndarray) and plate_crop.size > 0:
                pch, pcw = plate_crop.shape[:2]
                ar = pcw / max(1.0, float(pch))
                popup_w = min(max(100.0, box.width() * 0.75), 260.0 if not compact else 150.0)
                popup_h = max(28.0, min(80.0, popup_w / max(1.5, ar)))

                popup_x = box.center().x() - popup_w / 2.0
                popup_y = box.top() - popup_h - 10.0
                # Clamp within visible tile body
                popup_x = max(rect.left() + 2.0, min(rect.right() - popup_w - 2.0, popup_x))
                if popup_y < rect.top() + 2.0:
                    popup_y = min(rect.bottom() - popup_h - 2.0, box.bottom() + 8.0)

                popup_rect = QRectF(popup_x, popup_y, popup_w, popup_h)

                # Solid white rectangular border with dark background
                painter.setPen(QPen(QColor(255, 255, 255), 3))
                painter.setBrush(QColor(10, 10, 10, 240))
                painter.drawRect(popup_rect)

                # Draw plate crop image inside white border (cached for zero-copy UI painting)
                try:
                    crop_key = id(plate_crop)
                    plate_qimg = self._crop_cache.get(crop_key)
                    if plate_qimg is None or plate_qimg.width() != pcw or plate_qimg.height() != pch:
                        rgb_crop = cv2.cvtColor(plate_crop, cv2.COLOR_BGR2RGB)
                        plate_qimg = QImage(rgb_crop.data, pcw, pch, pcw * 3, QImage.Format.Format_RGB888).copy()
                        if len(self._crop_cache) > 40:
                            self._crop_cache.clear()
                        self._crop_cache[crop_key] = plate_qimg
                    inner_rect = popup_rect.adjusted(2, 2, -2, -2)
                    painter.drawImage(inner_rect.toRect(), plate_qimg)
                except Exception as img_err:
                    logger.debug(f"Error drawing plate crop: {img_err}")

                # If plate text is detected, show clean text badge alongside the popup
                if plate:
                    text_w, text_h = metrics.horizontalAdvance(plate) + 12, metrics.height() + 4
                    badge_x = popup_rect.center().x() - text_w / 2.0
                    badge_x = max(rect.left() + 2.0, min(rect.right() - text_w - 2.0, badge_x))
                    
                    # Position above or below popup depending on available space
                    if popup_rect.bottom() + text_h + 4.0 <= rect.bottom():
                        badge_y = popup_rect.bottom() + 2.0
                    else:
                        badge_y = max(rect.top() + 2.0, popup_rect.top() - text_h - 2.0)
                    
                    badge = QRectF(badge_x, badge_y, text_w, text_h)
                    painter.fillRect(badge, QColor(10, 10, 10, 235))
                    painter.setPen(QPen(QColor(255, 255, 255), 1))
                    painter.drawRect(badge)
                    painter.setPen(QColor(0, 255, 64) if item.get("plate_reliable") else QColor(255, 255, 255))
                    painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, plate)

            elif plate:
                # If plate text is available without crop, draw a crisp white-bordered plate box
                text_w, text_h = metrics.horizontalAdvance(plate) + 16, metrics.height() + 10
                popup_w, popup_h = max(90.0, float(text_w)), max(30.0, float(text_h))
                popup_x = max(rect.left() + 2.0, min(rect.right() - popup_w - 2.0, box.center().x() - popup_w / 2.0))
                popup_y = box.top() - popup_h - 10.0
                if popup_y < rect.top() + 2.0:
                    popup_y = min(rect.bottom() - popup_h - 2.0, box.bottom() + 8.0)
                popup_rect = QRectF(popup_x, popup_y, popup_w, popup_h)
                painter.setPen(QPen(QColor(255, 255, 255), 3))
                painter.setBrush(QColor(10, 10, 10, 240))
                painter.drawRect(popup_rect)
                painter.setPen(QColor(255, 255, 255))
                painter.drawText(popup_rect, Qt.AlignmentFlag.AlignCenter, plate)

            # Compact vehicle identifier tag on top-left of the box (e.g. #3 CAR)
            if not compact:
                tag = f"#{item['track_id']} {str(item.get('vehicle_type', '')).upper()}"
                tag_w, tag_h = metrics.horizontalAdvance(tag) + 6, metrics.height()
                tag_rect = QRectF(box.left(), box.top() - tag_h - 2, tag_w, tag_h)
                if tag_rect.top() >= rect.top():
                    painter.fillRect(tag_rect, QColor(0, 0, 0, 180))
                    painter.setPen(QColor(220, 220, 220))
                    painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    # -- interaction ----------------------------------------------------

    def mouseMoveEvent(self, event):
        control = self._control_at(event.position().toPoint())
        if control != self._hover_control:
            self._hover_control = control
            self.update()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(pos):
            control = self._control_at(pos)
            if control == "settings":
                rect = self._control_rects()["settings"]
                self.settings_clicked.emit(self.index, self.mapToGlobal(rect.bottomLeft()))
            elif control == "enlarge":
                self.enlarge_clicked.emit(self.index)
            elif control == "fullscreen":
                self.fullscreen_clicked.emit(self.index)
            else:
                self.clicked.emit(self.index)
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        self.context_requested.emit(self.index, event.globalPos())


def _epoch_iso(epoch: float) -> str:
    from multicam.timeutil import utc_iso
    return utc_iso(epoch)


class CameraGridWidget(QWidget):
    """Configurable camera wall with a single-camera enlarged view."""

    layout_changed = pyqtSignal(int)                 # tiles per side
    camera_settings_requested = pyqtSignal(str)      # camera_id
    add_camera_requested = pyqtSignal(int)           # tile slot
    manage_cameras_requested = pyqtSignal()
    detect_cameras_requested = pyqtSignal()
    cameras_changed = pyqtSignal()                   # assignment / enable state changed from the grid
    fullscreen_toggled = pyqtSignal(bool)            # camera wall full screen on/off (the host window applies it)
    camera_fullscreen_toggled = pyqtSignal(bool)     # one camera alone on the whole screen on/off

    def __init__(self, registry: CameraRegistry, settings: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.settings = settings or {}
        self.engine = None
        self.overlay_mode = self.settings.get("overlay_mode", "boxes")
        self.tz_name = self.settings.get("display_timezone", "")
        self._per_side = self._valid_layout(self.settings.get("multicam_grid_layout", 2))
        self._page = 0
        self._enlarged: Optional[str] = None          # camera filling the camera area
        self._enlarged_slot: Optional[int] = None     # ...or an empty tile position filling it
        self._camera_fullscreen = False               # the enlarged view is on the whole screen
        self._return_to_single = False                # leaving that full screen keeps the enlarged view
        self._selected_slot = 0                       # amber-framed tile
        self._tiles: List[CameraTile] = []
        self._current_fps = 0.0                       # read by the existing PerformanceWidget
        self._fps_frames = 0
        self._fps_tiles: set = set()                  # tiles that showed a frame in this window
        self._fps_started = time.time()
        self._banner: Optional[str] = None
        self._fullscreen = False                      # set by the host window via set_fullscreen()

        self._build_ui()
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.WindowShortcut)
        self._escape.activated.connect(self._on_escape)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._rebuild_grid()
        self._timer.start(_REFRESH_MS[self._per_side])

    @staticmethod
    def _valid_layout(value: Any) -> int:
        try:
            value = int(value)
        except (TypeError, ValueError):
            return GRID_LAYOUTS[0]
        return value if value in GRID_LAYOUTS else GRID_LAYOUTS[0]

    # -- construction ---------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self._root_layout = root

        # Toolbar: back / layout selector / camera management on the left, live summary on the right.
        # The main window lifts this row into its full-width toolbar (see take_toolbar()).
        self.toolbar = QWidget()
        bar = QHBoxLayout(self.toolbar)
        bar.setContentsMargins(12, 8, 12, 8)
        bar.setSpacing(0)
        self._toolbar_layout = bar

        self.back_button = QPushButton("Back to grid")
        self.back_button.setIcon(icons.icon("back", theme.TEXT, None))
        self.back_button.setToolTip("Return to the camera grid (Esc)")
        self.back_button.setFixedHeight(34)
        self.back_button.clicked.connect(self.show_grid)
        self.back_button.setVisible(False)
        bar.addWidget(self.back_button)
        self._back_gap = QWidget()
        self._back_gap.setFixedWidth(14)
        self._back_gap.setVisible(False)
        bar.addWidget(self._back_gap)

        layout_label = QLabel("Camera Layout")
        layout_label.setFont(theme.ui_font(9.5))
        bar.addWidget(layout_label)
        bar.addSpacing(18)
        self._layout_group = QButtonGroup(self)
        self._layout_group.setExclusive(True)
        self.layout_buttons: Dict[int, QPushButton] = {}
        for position, per_side in enumerate(GRID_LAYOUTS):
            button = QPushButton(f"{per_side} × {per_side}")
            button.setCheckable(True)
            button.setToolTip(f"Show {per_side * per_side} camera tiles")
            button.setChecked(per_side == self._per_side)
            button.clicked.connect(lambda _checked, n=per_side: self.set_grid_layout(n))
            button.setProperty("variant", "segment")
            button.setFixedHeight(34)
            button.setMinimumWidth(66)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self._layout_group.addButton(button)
            self.layout_buttons[per_side] = button
            if position:
                bar.addSpacing(8)
            bar.addWidget(button)

        bar.addSpacing(14)
        divider = QFrame()
        divider.setProperty("role", "vsep")
        divider.setFixedHeight(30)
        bar.addWidget(divider)
        bar.addSpacing(14)
        self.detect_button = QPushButton("Auto-Detect")
        self.detect_button.setIcon(icons.icon("search", theme.ACCENT, None))
        self.detect_button.setIconSize(QSize(18, 18))
        self.detect_button.setFixedHeight(34)
        self.detect_button.setToolTip("Auto-detect connected cameras (Iriun Webcam, USB webcams) & assign to screens")
        self.detect_button.clicked.connect(self.detect_cameras_requested.emit)
        bar.addWidget(self.detect_button)
        bar.addSpacing(8)
        self.manage_button = QPushButton("Manage Cameras")
        self.manage_button.setIcon(icons.icon("camera", theme.TEXT, None))
        self.manage_button.setIconSize(QSize(18, 18))
        self.manage_button.setFixedHeight(34)
        self.manage_button.setToolTip("Add, edit, remove, enable or disable cameras")
        self.manage_button.clicked.connect(self.manage_cameras_requested.emit)
        bar.addWidget(self.manage_button)
        bar.addSpacing(8)
        self.fullscreen_button = QPushButton()
        self.fullscreen_button.setIconSize(QSize(16, 16))
        self.fullscreen_button.setFixedHeight(34)
        self.fullscreen_button.clicked.connect(lambda: self.fullscreen_toggled.emit(not self._fullscreen))
        bar.addWidget(self.fullscreen_button)
        self._show_fullscreen_state()

        self.prev_page_button = QPushButton("‹")
        self.next_page_button = QPushButton("›")
        self.prev_page_button.setToolTip("Previous page of cameras")
        self.next_page_button.setToolTip("Next page of cameras")
        self.page_label = QLabel("")
        self.page_label.setProperty("tone", "muted")
        self.page_label.setContentsMargins(8, 0, 8, 0)
        for button, step in ((self.prev_page_button, -1), (self.next_page_button, 1)):
            button.setFixedSize(32, 34)
            button.clicked.connect(lambda _checked, s=step: self._change_page(s))
        bar.addSpacing(14)
        bar.addWidget(self.prev_page_button)
        bar.addWidget(self.page_label)
        bar.addWidget(self.next_page_button)

        bar.addSpacing(16)
        self.summary_label = QLabel("No cameras configured")
        self.summary_label.setProperty("tone", "muted")
        self.summary_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.summary_label.setMinimumWidth(0)
        self.summary_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.summary_label, 1)
        root.addWidget(self.toolbar)

        # Operational notices (e.g. history database unavailable). Hidden unless there is one.
        self.banner_label = QLabel("")
        self.banner_label.setProperty("role", "banner")
        self.banner_label.setContentsMargins(12, 8, 12, 0)
        self.banner_label.setWordWrap(True)
        self.banner_label.setVisible(False)
        root.addWidget(self.banner_label)

        # The camera wall: separate framed tiles on the panel surface.
        self.stack = QStackedWidget()
        self.stack.setObjectName("cameraWall")
        self.stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.stack.setStyleSheet(f"#cameraWall {{ background: {theme.PANEL}; border: none; }}")
        self.stack.setContentsMargins(_WALL_GAP, _WALL_GAP, _WALL_GAP, _WALL_GAP)
        self._grid_page = QWidget()
        self._grid_layout = QGridLayout(self._grid_page)
        self._grid_layout.setContentsMargins(0, 0, 0, 0)
        self._grid_layout.setSpacing(_WALL_GAP)
        self.stack.addWidget(self._grid_page)

        self.single_tile = CameraTile(-1)
        self.single_tile.clicked.connect(lambda _i: self.step_back())
        self.single_tile.context_requested.connect(self._show_context_menu)
        self.single_tile.settings_clicked.connect(self._on_tile_settings)
        self.single_tile.enlarge_clicked.connect(lambda _i: self.show_grid())
        self.single_tile.fullscreen_clicked.connect(self._on_tile_fullscreen)
        self.single_tile.setToolTip("Click to return to the grid")
        self.stack.addWidget(self.single_tile)
        root.addWidget(self.stack, 1)

        # Usage hint; the tiles themselves carry the same guidance, so it stays out of the way.
        self.status_label = QLabel("")
        self.status_label.setProperty("tone", "muted")
        self.status_label.setVisible(False)

    def take_toolbar(self) -> QWidget:
        """Detach the layout/camera toolbar so a host window can place it elsewhere."""
        self._root_layout.removeWidget(self.toolbar)
        self.toolbar.setParent(None)
        self._toolbar_layout.setContentsMargins(0, 0, 0, 0)
        return self.toolbar

    def bind_engine(self, engine) -> None:
        """Attach the running engine; until then every tile shows its idle state."""
        self.engine = engine
        self.refresh_assignments()

    # -- layout ---------------------------------------------------------

    @property
    def grid_layout(self) -> int:
        return self._per_side

    @property
    def tile_count(self) -> int:
        return self._per_side * self._per_side

    @property
    def tiles(self) -> List[CameraTile]:
        return list(self._tiles)

    def set_grid_layout(self, per_side: int) -> None:
        """Switch between 2x2, 4x4 and 6x6 without restarting anything."""
        per_side = self._valid_layout(per_side)
        self.layout_buttons[per_side].setChecked(True)
        if per_side == self._per_side and self._tiles:
            if self.is_enlarged:
                self.show_grid()
            return
        self._per_side = per_side
        self._page = 0
        self._rebuild_grid()
        if self.is_enlarged:
            self.show_grid()
        else:
            self._timer.setInterval(_REFRESH_MS[per_side])
        self.layout_changed.emit(per_side)

    def _rebuild_grid(self) -> None:
        for tile in self._tiles:
            self._grid_layout.removeWidget(tile)
            tile.setParent(None)
            tile.deleteLater()
        self._tiles = []
        # Clear stretch left over from a larger layout so rows/columns stay equal.
        for i in range(GRID_LAYOUTS[-1]):
            stretch = 1 if i < self._per_side else 0
            self._grid_layout.setRowStretch(i, stretch)
            self._grid_layout.setColumnStretch(i, stretch)
        spacing = _WALL_GAP if self._per_side <= 2 else 6 if self._per_side <= 4 else 4
        self._grid_layout.setSpacing(spacing)
        for index in range(self.tile_count):
            tile = CameraTile(index)
            tile.clicked.connect(self._on_tile_clicked)
            tile.context_requested.connect(self._show_context_menu)
            tile.settings_clicked.connect(self._on_tile_settings)
            tile.enlarge_clicked.connect(self._on_tile_enlarge)
            tile.fullscreen_clicked.connect(self._on_tile_fullscreen)
            self._grid_layout.addWidget(tile, index // self._per_side, index % self._per_side)
            self._tiles.append(tile)
        self.refresh_assignments()

    def _page_count(self) -> int:
        cameras = self.registry.list()
        highest = max([c.tile_index for c in cameras if c.tile_index is not None] + [-1])
        needed = max(len(cameras), highest + 1, 1)
        return max(1, math.ceil(needed / self.tile_count))

    def _change_page(self, step: int) -> None:
        pages = self._page_count()
        self._page = (self._page + step) % pages
        self.refresh_assignments()

    def refresh_assignments(self) -> None:
        """Re-read which camera sits on which tile (after cameras were added, edited or moved)."""
        pages = self._page_count()
        self._page = min(self._page, pages - 1)
        layout = self.registry.tile_layout(pages * self.tile_count)
        offset = self._page * self.tile_count
        for tile in self._tiles:
            tile.slot = offset + tile.index
            camera_id = layout.get(tile.slot)
            cam = self.registry.get(camera_id) if camera_id else None
            tile.set_camera(cam.camera_id if cam else None, cam.name if cam else "")
            tile.set_selected(tile.slot == self._selected_slot)
            self._style_tile(tile, cam)

        multi = pages > 1 and not self.is_enlarged
        for widget in (self.prev_page_button, self.next_page_button, self.page_label):
            widget.setVisible(multi)
        self.page_label.setText(f"Page {self._page + 1} of {pages}")

        if self._enlarged:
            cam = self.registry.get(self._enlarged)
            if cam is None or not cam.enabled:
                self.show_grid()
            else:
                self.single_tile.set_camera(cam.camera_id, cam.name)
                self._style_tile(self.single_tile, cam)
        elif self._enlarged_slot is not None and layout.get(self._enlarged_slot):
            # A camera was just assigned to the enlarged empty tile: show it live (same rule as
            # above - a disabled camera is not shown enlarged)
            cam = self.registry.get(layout[self._enlarged_slot])
            if cam is not None and cam.enabled:
                self.show_camera(cam.camera_id)
            else:
                self.show_grid()
            return
        self._refresh()

    def _style_tile(self, tile: CameraTile, cam) -> None:
        tile.overlay_mode = self.overlay_mode
        tile.tz_name = self.tz_name
        tile.show_overlays = bool(cam.show_overlays) if cam else True

    # -- selection ------------------------------------------------------

    @property
    def selected_slot(self) -> int:
        return self._selected_slot

    def select_slot(self, slot: int) -> None:
        """Mark one tile as the one being worked with (amber frame)."""
        self._selected_slot = slot
        for tile in self._tiles:
            tile.set_selected(tile.slot == slot)

    # -- enlarge / return -----------------------------------------------

    @property
    def enlarged_camera(self) -> Optional[str]:
        return self._enlarged

    @property
    def is_enlarged(self) -> bool:
        """One tile (a camera, or an empty tile position) fills the camera area."""
        return self._enlarged is not None or self._enlarged_slot is not None

    @property
    def camera_fullscreen(self) -> bool:
        """The enlarged tile is alone on the whole screen."""
        return self._camera_fullscreen

    def _on_tile_clicked(self, index: int) -> None:
        tile = self._tiles[index]
        if tile.camera_id:
            self.select_slot(tile.slot)
            self.show_camera(tile.camera_id)

    def _on_tile_enlarge(self, index: int) -> None:
        """Header enlarge icon: this tile fills the camera area (works on empty tiles too)."""
        tile = self._tiles[index]
        self.select_slot(tile.slot)
        self.show_slot(tile.slot)

    def _on_tile_fullscreen(self, index: int) -> None:
        """Header full-screen icon: this tile alone on the whole screen, or back from there."""
        if index < 0:
            if self._camera_fullscreen:
                self.leave_camera_fullscreen()
            else:
                self._enter_camera_fullscreen(return_to_single=True)
            return
        tile = self._tiles[index]
        self.select_slot(tile.slot)
        self.show_slot(tile.slot)
        self._enter_camera_fullscreen(return_to_single=False)

    def _on_tile_settings(self, index: int, global_pos: QPoint) -> None:
        """Header gear: the camera's settings, or the assignment menu for an empty tile."""
        tile = self.single_tile if index < 0 else self._tiles[index]
        if index >= 0:
            self.select_slot(tile.slot)
        if tile.camera_id:
            self.camera_settings_requested.emit(tile.camera_id)
        else:
            self._show_context_menu(index, global_pos)

    def _slot_of(self, camera_id: str) -> int:
        layout = self.registry.tile_layout(self._page_count() * self.tile_count)
        return next((slot for slot, cid in layout.items() if cid == camera_id), -1)

    def show_camera(self, camera_id: str) -> None:
        """Enlarge one camera. The grid layout is kept and restored by show_grid()."""
        cam = self.registry.get(camera_id)
        if cam is None:
            return
        self._enlarged = camera_id
        self._enlarged_slot = None
        self.single_tile.slot = self._slot_of(camera_id)
        self.single_tile.set_camera(camera_id, cam.name)
        self._style_tile(self.single_tile, cam)
        self._show_single_view()
        if self.engine:
            self.engine.set_priority_camera(camera_id)
        self._refresh()

    def show_slot(self, slot: int) -> None:
        """Enlarge one tile position: its camera, or the empty tile with its assignment hint."""
        camera_id = self.registry.tile_layout(self._page_count() * self.tile_count).get(slot)
        cam = self.registry.get(camera_id) if camera_id else None
        if cam is not None:
            self.show_camera(cam.camera_id)
            return
        self._enlarged = None
        self._enlarged_slot = slot
        self.single_tile.slot = slot
        self.single_tile.set_camera(None)
        self._style_tile(self.single_tile, None)
        self._show_single_view()
        if self.engine:
            self.engine.set_priority_camera(None)
        self._refresh()

    def _show_single_view(self) -> None:
        self.stack.setCurrentWidget(self.single_tile)
        self.back_button.setVisible(True)
        self._back_gap.setVisible(True)
        for widget in (self.prev_page_button, self.next_page_button, self.page_label):
            widget.setVisible(False)
        self._timer.setInterval(_SINGLE_REFRESH_MS)

    def show_grid(self) -> None:
        """Return from the enlarged view (and a full-screen camera) to the previous grid layout."""
        self._end_camera_fullscreen()
        returning, returning_slot = self._enlarged, self._enlarged_slot
        self._enlarged = None
        self._enlarged_slot = None
        self.stack.setCurrentWidget(self._grid_page)
        self.back_button.setVisible(False)
        self._back_gap.setVisible(False)
        self._timer.setInterval(_REFRESH_MS[self._per_side])
        if self.engine:
            self.engine.set_priority_camera(None)
        self.refresh_assignments()
        # Keep the tile that was just enlarged marked, so the operator sees where it sits
        if returning_slot is not None:
            self.select_slot(returning_slot)
        for tile in self._tiles:
            if returning and tile.camera_id == returning:
                self.select_slot(tile.slot)
                break

    def step_back(self) -> None:
        """One step back: full-screen camera -> where it came from; enlarged -> grid;
        camera wall full screen -> normal window."""
        if self._camera_fullscreen:
            self.leave_camera_fullscreen()
        elif self.is_enlarged:
            self.show_grid()
        elif self._fullscreen:
            self.fullscreen_toggled.emit(False)

    def _on_escape(self) -> None:
        self.step_back()

    # -- one camera on the whole screen ---------------------------------

    def _enter_camera_fullscreen(self, return_to_single: bool) -> None:
        if self._camera_fullscreen or not self.is_enlarged:
            return
        self._camera_fullscreen = True
        self._return_to_single = return_to_single
        self.single_tile.fullscreen_view = True
        self.single_tile.update()
        self.stack.setContentsMargins(0, 0, 0, 0)          # the picture runs to the screen edges
        self.camera_fullscreen_toggled.emit(True)

    def _end_camera_fullscreen(self) -> None:
        """Drop the whole-screen state (the view itself is left as it is)."""
        if not self._camera_fullscreen:
            return
        self._camera_fullscreen = False
        self.single_tile.fullscreen_view = False
        self.single_tile.update()
        self.stack.setContentsMargins(_WALL_GAP, _WALL_GAP, _WALL_GAP, _WALL_GAP)
        self.camera_fullscreen_toggled.emit(False)

    def leave_camera_fullscreen(self) -> None:
        """Back to where the full-screen camera was opened from (the enlarged view or the grid)."""
        if not self._camera_fullscreen:
            return
        back_to_single = self._return_to_single
        self._end_camera_fullscreen()
        if not back_to_single:
            self.show_grid()

    # -- full screen ----------------------------------------------------

    @property
    def fullscreen(self) -> bool:
        return self._fullscreen

    def set_fullscreen(self, active: bool) -> None:
        """Reflect the host window's full-screen state (toolbar button, Esc behaviour)."""
        self._fullscreen = bool(active)
        self._show_fullscreen_state()

    def _show_fullscreen_state(self) -> None:
        button = self.fullscreen_button
        if self._fullscreen:
            button.setText("Exit full screen")
            button.setIcon(icons.icon("collapse", theme.TEXT, None))
            button.setToolTip("Leave full screen (Esc or F11)")
        else:
            button.setText("Full screen")
            button.setIcon(icons.icon("expand", theme.TEXT, None))
            button.setToolTip("Show the camera wall on the whole screen (F11)")

    # -- context menu ---------------------------------------------------

    def _show_context_menu(self, index: int, global_pos: QPoint) -> None:
        tile = self.single_tile if index < 0 else self._tiles[index]
        if index >= 0:
            self.select_slot(tile.slot)
        cam = self.registry.get(tile.camera_id) if tile.camera_id else None
        menu = QMenu(self)

        if index < 0:
            menu.addAction("Back to grid", self.show_grid)
            menu.addAction("Exit full screen" if self._camera_fullscreen else "Full screen",
                           lambda: self._on_tile_fullscreen(-1))
        elif cam is not None:
            menu.addAction("Enlarge", lambda: self.show_camera(cam.camera_id))
            menu.addAction("Full screen", lambda: self._on_tile_fullscreen(index))
        if cam is not None:
            menu.addAction("Camera settings...", lambda: self.camera_settings_requested.emit(cam.camera_id))
            toggle = "Disable camera" if cam.enabled else "Enable camera"
            menu.addAction(toggle, lambda: self._set_enabled(cam.camera_id, not cam.enabled))
        if not menu.isEmpty():
            menu.addSeparator()

        # An empty tile can be filled from the grid, or while it is enlarged
        if index >= 0 or (cam is None and self._enlarged_slot is not None):
            assign = menu.addMenu("Assign camera to this tile")
            cameras = self.registry.list()
            if not cameras:
                assign.addAction("(no cameras configured)").setEnabled(False)
            for other in cameras:
                action = QAction(other.name + ("" if other.enabled else "  (disabled)"), assign)
                action.setCheckable(True)
                action.setChecked(other.camera_id == tile.camera_id)
                action.triggered.connect(lambda _checked, cid=other.camera_id, slot=tile.slot:
                                         self._assign(cid, slot))
                assign.addAction(action)
            menu.addAction("Auto-detect & assign to screens...", self.detect_cameras_requested.emit)
            menu.addAction("Add camera...", lambda: self.add_camera_requested.emit(tile.slot))
        menu.addAction("Manage cameras...", self.manage_cameras_requested.emit)
        menu.exec(global_pos)

    def _assign(self, camera_id: str, slot: int) -> None:
        self.registry.assign_tile(camera_id, slot)
        self.refresh_assignments()
        self.cameras_changed.emit()

    def _set_enabled(self, camera_id: str, enabled: bool) -> None:
        self.registry.set_enabled(camera_id, enabled)
        if self.engine:
            self.engine.sync_cameras()
        self.refresh_assignments()
        self.cameras_changed.emit()

    # -- periodic preview refresh ---------------------------------------

    def _refresh(self) -> None:
        engine = self.engine
        tiles = [self.single_tile] if self.is_enlarged else self._tiles
        for tile in tiles:
            if not tile.camera_id:
                continue
            if engine is None:
                cam = self.registry.get(tile.camera_id)
                tile.update_view(None, -1, None, {"status": "stopped", "name": tile.camera_name,
                                                  "role": cam.role if cam else ""})
                continue
            try:
                frame, seq, _ts = engine.get_frame(tile.camera_id)
                status = engine.camera_status(tile.camera_id)
                if tile.update_view(frame, seq, engine.get_overlays(tile.camera_id), status):
                    self._fps_frames += 1
                    self._fps_tiles.add(tile.index if hasattr(tile, "index") else id(tile))
            except Exception as e:                      # one bad tile must not stop the wall
                logger.debug(f"Tile refresh error: {e}")
        self._update_summary(len([t for t in tiles if t.camera_id]))

    def _update_summary(self, visible: int) -> None:
        now = time.time()
        elapsed = now - self._fps_started
        if elapsed < 1.0:
            return
        # Average over the tiles that are showing video: tiles of offline or disabled
        # cameras have no frames to show and would make a smooth feed look like a slow one.
        self._current_fps = (self._fps_frames / elapsed) / max(1, len(self._fps_tiles))
        self._fps_frames, self._fps_started = 0, now
        self._fps_tiles = set()

        total = len(self.registry.list())
        if self.engine is None:
            self.summary_label.setText(f"{total} camera(s) configured" if total else "No cameras configured")
        else:
            stats = self.engine.get_stats()
            text = (f"{stats['cameras_online']}/{stats['cameras_enabled']} online  ·  "
                    f"AI {stats['ai_fps_total']:.1f} passes/s")
            if stats["load_factor"] > 1.05:
                text += "  ·  throttled (system load)"
            hidden = total - visible
            if hidden > 0 and not self.is_enlarged:
                text += f"  ·  {hidden} more on other pages"
            self.summary_label.setText(text)
        hint = ("Click a tile to enlarge it. Right-click a tile to assign a camera or open its settings."
                if not self.is_enlarged else "Click the picture, press Esc or use Back to grid to return.")
        self.status_label.setText(hint)
        self.summary_label.setToolTip(hint)

    # -- compatibility with the single-camera VideoPane -----------------

    def set_overlay_mode(self, mode: str) -> None:
        if mode in ("boxes", "minimal", "off"):
            self.overlay_mode = mode
            for tile in self._tiles + [self.single_tile]:
                tile.overlay_mode = mode
                tile.update()

    def set_timezone(self, tz_name: str) -> None:
        self.tz_name = tz_name or ""
        for tile in self._tiles + [self.single_tile]:
            tile.tz_name = self.tz_name
            tile.update()

    def show_banner(self, message: str, color: str = "orange") -> None:
        """A persistent operational notice above the camera wall (stays until cleared)."""
        self._banner = message
        self.banner_label.setText(message)
        theme.set_tone(self.banner_label, {"red": "danger", "orange": "warning", "green": "success"}.get(color, "warning"))
        self.banner_label.setVisible(True)

    def clear_banner(self) -> None:
        self._banner = None
        self.banner_label.setText("")
        self.banner_label.setVisible(False)

    def show_placeholder(self, _message: str = "") -> None:
        self.clear_banner()

    def get_performance_stats(self) -> Dict[str, Any]:
        return {"current_fps": self._current_fps, "widget_size": self.width(),
                "active_overlays": sum(1 for t in self._tiles if t.camera_id)}

    def shutdown(self) -> None:
        self._timer.stop()
        self.engine = None
