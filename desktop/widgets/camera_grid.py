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
from PyQt6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPen,
                         QPixmap, QShortcut)
from PyQt6.QtWidgets import (QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton,
                             QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from multicam.camera_config import ROLE_LABELS, CameraRegistry
from multicam.timeutil import format_local

logger = logging.getLogger(__name__)

GRID_LAYOUTS = (2, 4, 6)                 # tiles per side -> 4, 16, 36 tiles
MAX_TILES = GRID_LAYOUTS[-1] ** 2
_REFRESH_MS = {2: 50, 4: 80, 6: 125}     # preview refresh per layout
_SINGLE_REFRESH_MS = 33

_STATUS_COLOURS = {
    "online": "#43a047", "connecting": "#f9a825", "reconnecting": "#f57c00",
    "offline": "#d32f2f", "stopped": "#757575", "disabled": "#757575", "unassigned": "#555555",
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
    """One camera view. Paints the latest frame, detection overlays and status."""

    clicked = pyqtSignal(int)
    context_requested = pyqtSignal(int, QPoint)

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.slot = index                       # global tile slot (index + page offset)
        self.camera_id: Optional[str] = None
        self.camera_name = ""
        self.overlay_mode = "boxes"
        self.show_overlays = True
        self.tz_name = ""
        self._pixmap: Optional[QPixmap] = None
        self._frame_size = (0, 0)
        self._seq = -1
        self._overlay: Optional[Dict[str, Any]] = None
        self._overlay_stamp = 0.0
        self._status: Dict[str, Any] = {"status": "unassigned"}
        self._status_key: tuple = ()
        self._pixmap_for_size = (0, 0)
        self.setMinimumSize(96, 60)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.DefaultContextMenu)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # -- content --------------------------------------------------------

    def set_camera(self, camera_id: Optional[str], name: str = "") -> None:
        if camera_id != self.camera_id:
            self._pixmap, self._seq, self._overlay = None, -1, None
        self.camera_id, self.camera_name = camera_id, name
        if camera_id is None:
            self._status = {"status": "unassigned"}
        self.setToolTip(name if camera_id else "Unassigned tile - right-click to assign a camera")
        self.update()

    def update_view(self, frame: Optional[np.ndarray], seq: int, overlay: Optional[Dict[str, Any]],
                    status: Dict[str, Any]) -> bool:
        """Take the newest data for this tile. Returns True when a new frame was shown."""
        new_frame = redraw = False
        size_key = (self.width(), self.height())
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
        target_w, target_h = max(1, int(self.width() * ratio)), max(1, int(self.height() * ratio))
        fh, fw = frame.shape[:2]
        scale = min(target_w / fw, target_h / fh)
        out_w, out_h = max(1, int(fw * scale)), max(1, int(fh * scale))
        # Downscale before converting: the tile never needs more pixels than it shows.
        interpolation = cv2.INTER_AREA if scale < 0.5 else cv2.INTER_LINEAR
        small = cv2.resize(frame, (out_w, out_h), interpolation=interpolation)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        image = QImage(rgb.data, out_w, out_h, out_w * 3, QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(ratio)
        self._pixmap = pixmap
        self._frame_size = (fw, fh)

    # -- painting -------------------------------------------------------

    def _image_rect(self) -> QRectF:
        if self._pixmap is None:
            return QRectF(self.rect())
        ratio = self._pixmap.devicePixelRatio()
        w, h = self._pixmap.width() / ratio, self._pixmap.height() / ratio
        return QRectF((self.width() - w) / 2.0, (self.height() - h) / 2.0, w, h)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1a1a1a"))
        status = self._status.get("status", "unassigned")
        compact = self.width() < 220

        if self._pixmap is not None:
            rect = self._image_rect()
            painter.drawPixmap(rect.topLeft(), self._pixmap)
            if self.show_overlays and self.overlay_mode != "off":
                self._paint_overlays(painter, rect, compact)
        else:
            self._paint_placeholder(painter, status, compact)

        if self.camera_id:
            self._paint_header(painter, status, compact)
            self._paint_footer(painter, status, compact)
        painter.setPen(QPen(QColor("#3a3a3a"), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)      # outline only, never fill over the video
        painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
        painter.end()

    def _paint_placeholder(self, painter: QPainter, status: str, compact: bool) -> None:
        painter.setPen(QColor("#999999"))
        painter.setFont(QFont("Segoe UI", 8 if compact else 11))
        if not self.camera_id:
            text = "Unassigned" if compact else "Unassigned\nRight-click to assign a camera"
        else:
            text = _STATUS_TEXT.get(status, "No video")
            message = self._status.get("message")
            if message and not compact:
                text += f"\n{message}"
        painter.drawText(self.rect().adjusted(6, 22, -6, -18),
                         Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)

    def _paint_header(self, painter: QPainter, status: str, compact: bool) -> None:
        height = 18 if compact else 22
        painter.fillRect(0, 0, self.width(), height, QColor(0, 0, 0, 170))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(_STATUS_COLOURS.get(status, "#757575")))
        painter.drawEllipse(6, height // 2 - 4, 8, 8)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        font = QFont("Segoe UI", 8 if compact else 9, QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff"))
        metrics = QFontMetrics(font)
        right_text = "" if compact else ROLE_LABELS.get(self._status.get("role", ""), "")
        if status != "online" and not compact:
            right_text = _STATUS_TEXT.get(status, right_text)
        right_w = metrics.horizontalAdvance(right_text) + 10 if right_text else 0
        name = metrics.elidedText(self.camera_name, Qt.TextElideMode.ElideRight,
                                  max(10, self.width() - 22 - right_w))
        painter.drawText(QRect(20, 0, self.width() - 22 - right_w, height),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name)
        if right_text:
            painter.setFont(QFont("Segoe UI", 8))
            painter.setPen(QColor("#cfcfcf"))
            painter.drawText(QRect(0, 0, self.width() - 6, height),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, right_text)

    def _paint_footer(self, painter: QPainter, status: str, compact: bool) -> None:
        last_frame = self._status.get("last_frame_time") or 0.0
        plate = self._status.get("last_plate") or ""
        if not last_frame and not plate:
            return
        height = 16 if compact else 20
        top = self.height() - height
        painter.fillRect(0, top, self.width(), height, QColor(0, 0, 0, 150))
        painter.setFont(QFont("Segoe UI", 7 if compact else 8))
        if last_frame:
            stamp = format_local(_epoch_iso(last_frame), self.tz_name, "%H:%M:%S")
            painter.setPen(QColor("#cfcfcf") if status == "online" else QColor("#ffb74d"))
            prefix = "" if status == "online" or compact else "last frame "
            painter.drawText(QRect(6, top, self.width() - 12, height),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, prefix + stamp)
        if plate:
            painter.setFont(QFont("Consolas", 7 if compact else 9, QFont.Weight.Bold))
            painter.setPen(_BOX_PLATE)
            painter.drawText(QRect(6, top, self.width() - 12, height),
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
        font = QFont("Segoe UI", 7 if compact else 9, QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        for item in overlay["items"]:
            x1, y1, x2, y2 = item["bbox"]
            box = QRectF(rect.left() + x1 * sx, rect.top() + y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy)
            if item.get("watchlist_hit"):
                colour = _BOX_WATCHLIST
            elif item.get("plate_reliable"):
                colour = _BOX_PLATE
            elif item.get("state") == "probable":
                colour = _BOX_PROBABLE
            else:
                colour = _BOX_VEHICLE
            painter.setPen(QPen(colour, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(box)
            if self.overlay_mode != "boxes":
                continue

            plate = item.get("plate") or ""
            if plate and not item.get("plate_reliable"):
                plate += " ?"                       # read, but not confirmed
            if compact:
                label = plate
            else:
                label = f"#{item['track_id']} {str(item.get('vehicle_type', '')).upper()}"
                if plate:
                    label += f" | {plate}"
            if not label:
                continue
            text_w, text_h = metrics.horizontalAdvance(label) + 8, metrics.height() + 2
            badge = QRectF(box.left(), max(rect.top(), box.top() - text_h), text_w, text_h)
            painter.fillRect(badge, QColor(colour.red() // 2, colour.green() // 2, colour.blue() // 2, 220))
            painter.setPen(QColor("#ffffff"))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    # -- interaction ----------------------------------------------------

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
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
    cameras_changed = pyqtSignal()                   # assignment / enable state changed from the grid

    def __init__(self, registry: CameraRegistry, settings: Optional[Dict[str, Any]] = None, parent=None):
        super().__init__(parent)
        self.registry = registry
        self.settings = settings or {}
        self.engine = None
        self.overlay_mode = self.settings.get("overlay_mode", "boxes")
        self.tz_name = self.settings.get("display_timezone", "")
        self._per_side = self._valid_layout(self.settings.get("multicam_grid_layout", 2))
        self._page = 0
        self._enlarged: Optional[str] = None
        self._tiles: List[CameraTile] = []
        self._current_fps = 0.0                       # read by the existing PerformanceWidget
        self._fps_frames = 0
        self._fps_started = time.time()
        self._banner: Optional[str] = None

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
        root.setContentsMargins(4, 4, 4, 4)
        root.setSpacing(4)

        bar = QHBoxLayout()
        bar.setSpacing(4)
        self.back_button = QPushButton("◀  Back to grid")
        self.back_button.setToolTip("Return to the camera grid (Esc)")
        self.back_button.clicked.connect(self.show_grid)
        self.back_button.setVisible(False)
        bar.addWidget(self.back_button)

        bar.addWidget(QLabel("Layout:"))
        self._layout_group = QButtonGroup(self)
        self._layout_group.setExclusive(True)
        self.layout_buttons: Dict[int, QPushButton] = {}
        for per_side in GRID_LAYOUTS:
            button = QPushButton(f"{per_side} × {per_side}")
            button.setCheckable(True)
            button.setToolTip(f"Show {per_side * per_side} camera tiles")
            button.setChecked(per_side == self._per_side)
            button.clicked.connect(lambda _checked, n=per_side: self.set_grid_layout(n))
            button.setStyleSheet(
                "QPushButton { padding: 4px 10px; } "
                "QPushButton:checked { background-color:#2980b9; color:white; font-weight:bold; "
                "border:none; border-radius:4px; }")
            self._layout_group.addButton(button)
            self.layout_buttons[per_side] = button
            bar.addWidget(button)

        self.prev_page_button = QPushButton("◀")
        self.next_page_button = QPushButton("▶")
        self.page_label = QLabel("")
        for button, step in ((self.prev_page_button, -1), (self.next_page_button, 1)):
            button.setFixedWidth(28)
            button.clicked.connect(lambda _checked, s=step: self._change_page(s))
        bar.addSpacing(8)
        bar.addWidget(self.prev_page_button)
        bar.addWidget(self.page_label)
        bar.addWidget(self.next_page_button)

        bar.addStretch()
        self.summary_label = QLabel("No cameras configured")
        self.summary_label.setFont(QFont("Segoe UI", 9))
        self.summary_label.setStyleSheet("color: #666666; padding: 2px;")
        bar.addWidget(self.summary_label)
        self.manage_button = QPushButton("Manage Cameras...")
        self.manage_button.clicked.connect(self.manage_cameras_requested.emit)
        bar.addWidget(self.manage_button)
        root.addLayout(bar)

        self.stack = QStackedWidget()
        self._grid_page = QWidget()
        self._grid_layout = QGridLayout(self._grid_page)
        self._grid_layout.setContentsMargins(0, 0, 0, 0)
        self._grid_layout.setSpacing(2)
        self.stack.addWidget(self._grid_page)

        self.single_tile = CameraTile(-1)
        self.single_tile.clicked.connect(lambda _i: self.show_grid())
        self.single_tile.context_requested.connect(self._show_context_menu)
        self.single_tile.setToolTip("Click to return to the grid")
        self.stack.addWidget(self.single_tile)
        root.addWidget(self.stack, 1)

        self.status_label = QLabel("")
        self.status_label.setFont(QFont("Segoe UI", 9))
        self.status_label.setStyleSheet("color: #666666; padding: 2px;")
        root.addWidget(self.status_label)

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
            if self._enlarged:
                self.show_grid()
            return
        self._per_side = per_side
        self._page = 0
        self._rebuild_grid()
        if self._enlarged:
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
        for index in range(self.tile_count):
            tile = CameraTile(index)
            tile.clicked.connect(self._on_tile_clicked)
            tile.context_requested.connect(self._show_context_menu)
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
            self._style_tile(tile, cam)

        multi = pages > 1 and self._enlarged is None
        for widget in (self.prev_page_button, self.next_page_button, self.page_label):
            widget.setVisible(multi)
        self.page_label.setText(f"Page {self._page + 1}/{pages}")

        if self._enlarged:
            cam = self.registry.get(self._enlarged)
            if cam is None or not cam.enabled:
                self.show_grid()
            else:
                self.single_tile.set_camera(cam.camera_id, cam.name)
                self._style_tile(self.single_tile, cam)
        self._refresh()

    def _style_tile(self, tile: CameraTile, cam) -> None:
        tile.overlay_mode = self.overlay_mode
        tile.tz_name = self.tz_name
        tile.show_overlays = bool(cam.show_overlays) if cam else True

    # -- enlarge / return -----------------------------------------------

    @property
    def enlarged_camera(self) -> Optional[str]:
        return self._enlarged

    def _on_tile_clicked(self, index: int) -> None:
        tile = self._tiles[index]
        if tile.camera_id:
            self.show_camera(tile.camera_id)

    def show_camera(self, camera_id: str) -> None:
        """Enlarge one camera. The grid layout is kept and restored by show_grid()."""
        cam = self.registry.get(camera_id)
        if cam is None:
            return
        self._enlarged = camera_id
        self.single_tile.set_camera(camera_id, cam.name)
        self._style_tile(self.single_tile, cam)
        self.stack.setCurrentWidget(self.single_tile)
        self.back_button.setVisible(True)
        for widget in (self.prev_page_button, self.next_page_button, self.page_label):
            widget.setVisible(False)
        self._timer.setInterval(_SINGLE_REFRESH_MS)
        if self.engine:
            self.engine.set_priority_camera(camera_id)
        self._refresh()

    def show_grid(self) -> None:
        """Return from the enlarged view to the previous grid layout."""
        self._enlarged = None
        self.stack.setCurrentWidget(self._grid_page)
        self.back_button.setVisible(False)
        self._timer.setInterval(_REFRESH_MS[self._per_side])
        if self.engine:
            self.engine.set_priority_camera(None)
        self.refresh_assignments()

    def _on_escape(self) -> None:
        if self._enlarged:
            self.show_grid()

    # -- context menu ---------------------------------------------------

    def _show_context_menu(self, index: int, global_pos: QPoint) -> None:
        tile = self.single_tile if index < 0 else self._tiles[index]
        cam = self.registry.get(tile.camera_id) if tile.camera_id else None
        menu = QMenu(self)

        if cam is not None:
            if index >= 0:
                menu.addAction("Enlarge", lambda: self.show_camera(cam.camera_id))
            else:
                menu.addAction("Back to grid", self.show_grid)
            menu.addAction("Camera settings...", lambda: self.camera_settings_requested.emit(cam.camera_id))
            toggle = "Disable camera" if cam.enabled else "Enable camera"
            menu.addAction(toggle, lambda: self._set_enabled(cam.camera_id, not cam.enabled))
            menu.addSeparator()

        if index >= 0:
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
        tiles = [self.single_tile] if self._enlarged else self._tiles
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
            except Exception as e:                      # one bad tile must not stop the wall
                logger.debug(f"Tile refresh error: {e}")
        self._update_summary(len([t for t in tiles if t.camera_id]))

    def _update_summary(self, visible: int) -> None:
        now = time.time()
        elapsed = now - self._fps_started
        if elapsed < 1.0:
            return
        self._current_fps = (self._fps_frames / elapsed) / max(1, visible)
        self._fps_frames, self._fps_started = 0, now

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
            if hidden > 0 and not self._enlarged:
                text += f"  ·  {hidden} more on other pages"
            self.summary_label.setText(text)
        if self._banner is None:
            self.status_label.setText(
                "Click a tile to enlarge it. Right-click a tile to assign a camera or open its settings."
                if not self._enlarged else "Click the picture, press Esc or use Back to grid to return.")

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
        style = {"red": "#d32f2f", "orange": "#f57c00", "green": "#388e3c"}.get(color, "#f57c00")
        self._banner = message
        self.status_label.setText(message)
        self.status_label.setStyleSheet(f"color: {style}; font-weight: bold; padding: 2px;")

    def clear_banner(self) -> None:
        self._banner = None
        self.status_label.setText("")
        self.status_label.setStyleSheet("color: #666666; padding: 2px;")

    def show_placeholder(self, _message: str = "") -> None:
        self.clear_banner()

    def get_performance_stats(self) -> Dict[str, Any]:
        return {"current_fps": self._current_fps, "widget_size": self.width(),
                "active_overlays": sum(1 for t in self._tiles if t.camera_id)}

    def shutdown(self) -> None:
        self._timer.stop()
        self.engine = None
