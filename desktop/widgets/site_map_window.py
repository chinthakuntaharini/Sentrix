"""
Site Map window.

The site plan with its cameras on it, and what they saw:

* Map      upload a picture or screenshot of the site plan (PNG, JPEG, GIF, WebP)
* Points   click on the map to place a camera point, name it (Gate, Hostel, ...)
           and give it a camera: one already set up, a stream address, or one
           found by auto-detect on this computer
* Paths    connect points along the road (click a point, optionally click bends,
           click the other point) and enter the distance along that path
* Alarms   a vehicle seen at two points faster than the speed limit allows
           (time < distance / limit) is listed with its number plate
* History  every sighting by location: date, time, plate and place
* Replay   a vehicle's trips animated along the drawn paths

Everything is saved in ~/.Sentrix/site_map.json (see multicam/site_map.py), which
the web dashboard on this computer shows read-only.
"""

import logging
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGraphicsItem, QGraphicsPathItem,
                             QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPushButton,
                             QRadioButton, QSlider, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem,
                             QTabWidget, QVBoxLayout, QWidget)

from desktop import icons, theme
from multicam.site_map import MapError, parse_time
from multicam.timeutil import format_local

logger = logging.getLogger(__name__)

STREAM_SCHEMES = ("rtsp", "rtsps", "rtmp", "http", "https")
VIDEO_EXTENSIONS = (".mp4", ".avi", ".mov", ".mkv", ".wmv", ".flv", ".webm", ".m4v", ".ts")
REPLAY_SPEEDS = (("Whole trip in 20 s", 0.0), ("Real time", 1.0), ("10x", 10.0), ("60x", 60.0), ("300x", 300.0))


# =====================================================================
# Formatting
# =====================================================================

def format_distance(metres: Optional[float]) -> str:
    if metres is None:
        return "-"
    return f"{metres / 1000:.2f} km" if metres >= 1000 else f"{metres:.0f} m"


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "-"
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def check_source(source: str) -> Optional[str]:
    """None when the capture layer can open this source, else what is wrong with it."""
    source = source.strip()
    if not source:
        return "Enter a stream address."
    if source.isdigit():
        return None if int(source) <= 99 else "Webcam numbers go from 0 to 99."
    if "://" in source:
        try:
            parts = urlsplit(source)
        except ValueError:
            return "This is not a valid address."
        if parts.scheme.lower() not in STREAM_SCHEMES:
            return "Use an rtsp://, rtsps://, rtmp://, http:// or https:// address."
        if not parts.hostname:
            return "The address has no host name."
        return None
    path = Path(source)
    if path.suffix.lower() in VIDEO_EXTENSIONS and path.is_file():
        return None
    return "Enter a stream address (e.g. rtsp://user@192.168.1.20/stream) or a video file."


def unique_camera_name(registry, wanted: str) -> str:
    existing = {c.name.lower() for c in registry.list()}
    name, n = wanted, 2
    while name.lower() in existing:
        name, n = f"{wanted} ({n})", n + 1
    return name


# =====================================================================
# Map drawing
# =====================================================================

class MarkerItem(QGraphicsItem):
    """A dot with a caption, drawn at a constant size on screen whatever the zoom."""

    R = 9.0

    def __init__(self, text: str, fill: str, caption_above: bool = False, radius: float = R):
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.text, self.fill, self.above, self.radius = text, fill, caption_above, radius
        self.highlight = False
        self.font = theme.ui_font(8.5, bold=True)
        metrics = QFontMetricsF(self.font)
        width = metrics.horizontalAdvance(text) + 12 if text else 0
        height = metrics.height() + 4
        top = -self.radius - 4 - height if caption_above else self.radius + 4
        self.caption = QRectF(-width / 2, top, width, height)

    def set_highlight(self, on: bool) -> None:
        if on != self.highlight:
            self.highlight = on
            self.update()

    def boundingRect(self) -> QRectF:
        r = self.radius + 6
        return QRectF(-r, -r, 2 * r, 2 * r).united(self.caption).adjusted(-2, -2, 2, 2)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.highlight:
            painter.setPen(QPen(QColor(theme.ACCENT), 3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(0, 0), self.radius + 5, self.radius + 5)
        painter.setPen(QPen(QColor(theme.ON_ACCENT), 2))
        painter.setBrush(QBrush(QColor(self.fill)))
        painter.drawEllipse(QPointF(0, 0), self.radius, self.radius)
        if self.text:
            painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
            painter.setBrush(QBrush(QColor(17, 19, 21, 225)))
            painter.drawRoundedRect(self.caption, 3, 3)
            painter.setPen(QColor(theme.TEXT))
            painter.setFont(self.font)
            painter.drawText(self.caption, Qt.AlignmentFlag.AlignCenter, self.text)


class LabelItem(QGraphicsItem):
    """A small caption box (path distances), constant size on screen."""

    def __init__(self, text: str):
        super().__init__()
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.text = text
        self.font = theme.ui_font(8)
        metrics = QFontMetricsF(self.font)
        width, height = metrics.horizontalAdvance(text) + 10, metrics.height() + 2
        self.rect = QRectF(-width / 2, -height / 2, width, height)

    def boundingRect(self) -> QRectF:
        return self.rect.adjusted(-1, -1, 1, 1)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
        painter.setBrush(QBrush(QColor(theme.PANEL)))
        painter.drawRoundedRect(self.rect, 3, 3)
        painter.setPen(QColor(theme.TEXT_2))
        painter.setFont(self.font)
        painter.drawText(self.rect, Qt.AlignmentFlag.AlignCenter, self.text)


def _pen(colour: str, width: float, dashed: bool = False) -> QPen:
    pen = QPen(QColor(colour), width)
    pen.setCosmetic(True)                      # the same width on screen at every zoom
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    if dashed:
        pen.setStyle(Qt.PenStyle.DashLine)
    return pen


def _polyline_path(points: List[QPointF]) -> QPainterPath:
    path = QPainterPath()
    if points:
        path.moveTo(points[0])
        for point in points[1:]:
            path.lineTo(point)
    return path


def _segment_distance(p: QPointF, a: QPointF, b: QPointF) -> float:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length))
    return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))


def _length(points: List[QPointF]) -> float:
    return sum(math.hypot(b.x() - a.x(), b.y() - a.y()) for a, b in zip(points, points[1:]))


def _point_along(points: List[QPointF], fraction: float) -> Tuple[QPointF, List[QPointF]]:
    """The point `fraction` of the way along a polyline, and the polyline up to there."""
    if len(points) < 2:
        return (points[0] if points else QPointF()), list(points)
    target = _length(points) * max(0.0, min(1.0, fraction))
    done = [points[0]]
    for a, b in zip(points, points[1:]):
        step = math.hypot(b.x() - a.x(), b.y() - a.y())
        if step >= target and step > 0:
            t = target / step
            here = QPointF(a.x() + (b.x() - a.x()) * t, a.y() + (b.y() - a.y()) * t)
            return here, done + [here]
        target -= step
        done.append(b)
    return points[-1], done


class MapCanvas(QGraphicsView):
    """The map picture with points, paths, the path being drawn and the replayed vehicle."""

    point_clicked = pyqtSignal(str)
    point_moved = pyqtSignal(str, float, float)       # point id, x and y as fractions of the picture
    map_clicked = pyqtSignal(float, float)
    path_clicked = pyqtSignal(str)
    path_drawn = pyqtSignal(str, str, list)            # from point, to point, bends [[x, y], ...]
    draft_changed = pyqtSignal(str)                    # hint for the status line ("" when idle)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor(theme.VIDEO_BG)))
        self.setMouseTracking(True)
        self.pixmap_item: Optional[QGraphicsPixmapItem] = None
        self.size_w, self.size_h = 1.0, 1.0
        self.mode = "select"
        self.data: Dict[str, Any] = {"points": [], "paths": []}
        self.markers: Dict[str, MarkerItem] = {}
        self.lines: Dict[str, Tuple[List[QPointF], QGraphicsPathItem]] = {}
        self._overlay: List[QGraphicsItem] = []
        self._replay: List[QGraphicsItem] = []
        self._draft: Optional[Dict[str, Any]] = None
        self._draft_item: Optional[QGraphicsPathItem] = None
        self._press: Optional[Dict[str, Any]] = None
        self._fitted = False
        self.point_fill: Callable[[Dict[str, Any]], str] = lambda point: theme.ACCENT
        self.set_mode("select")

    # -- content -----------------------------------------------------------

    def set_picture(self, pixmap: Optional[QPixmap]) -> None:
        scene = self.scene()
        self._overlay, self._replay, self.markers, self.lines = [], [], {}, {}
        self._draft_item = None
        scene.clear()
        self.pixmap_item = None
        if pixmap is None or pixmap.isNull():
            return
        self.pixmap_item = scene.addPixmap(pixmap)
        self.pixmap_item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.size_w, self.size_h = float(pixmap.width()), float(pixmap.height())
        scene.setSceneRect(QRectF(-200, -200, self.size_w + 400, self.size_h + 400))
        self._fitted = False
        self.set_map(self.data)
        QTimer.singleShot(0, self.fit)

    def fit(self) -> None:
        if self.pixmap_item is not None:
            self.fitInView(self.pixmap_item, Qt.AspectRatioMode.KeepAspectRatio)
            self._fitted = True

    def to_scene(self, x: float, y: float) -> QPointF:
        return QPointF(x * self.size_w, y * self.size_h)

    def to_fraction(self, point: QPointF) -> Tuple[float, float]:
        return (round(max(0.0, min(1.0, point.x() / self.size_w)), 5),
                round(max(0.0, min(1.0, point.y() / self.size_h)), 5))

    def path_points(self, path: Dict[str, Any], start: Optional[str] = None) -> List[QPointF]:
        """The drawn line of a path in scene coordinates, from `start` (one of its ends) onwards."""
        points = {p["point_id"]: p for p in self.data["points"]}
        a, b = points.get(path["from"]), points.get(path["to"])
        if a is None or b is None:
            return []
        line = [self.to_scene(a["x"], a["y"])] + [self.to_scene(x, y) for x, y in path.get("waypoints") or []] + \
            [self.to_scene(b["x"], b["y"])]
        return line[::-1] if start == path["to"] else line

    def set_map(self, data: Dict[str, Any]) -> None:
        self.data = data
        scene = self.scene()
        for item in self._overlay:
            scene.removeItem(item)
        self._overlay, self.markers, self.lines = [], {}, {}
        if self.pixmap_item is None:
            return
        for path in data["paths"]:
            line = self.path_points(path)
            if len(line) < 2:
                continue
            item = scene.addPath(_polyline_path(line), _pen(theme.TEXT_2, 4))
            item.setZValue(2)
            self.lines[path["path_id"]] = (line, item)
            self._overlay.append(item)
            middle, _ = _point_along(line, 0.5)
            label = LabelItem(format_distance(path["distance_m"]))
            label.setPos(middle)
            label.setZValue(7)                  # readable above a replayed route
            scene.addItem(label)
            self._overlay.append(label)
        for point in data["points"]:
            marker = MarkerItem(point["name"], self.point_fill(point))
            marker.setPos(self.to_scene(point["x"], point["y"]))
            marker.setZValue(10)
            scene.addItem(marker)
            self.markers[point["point_id"]] = marker
            self._overlay.append(marker)

    def select_point(self, point_id: Optional[str]) -> None:
        for pid, marker in self.markers.items():
            marker.set_highlight(pid == point_id)

    # -- replay layer ---------------------------------------------------------

    def clear_replay(self) -> None:
        for item in self._replay:
            self.scene().removeItem(item)
        self._replay = []

    def show_replay(self, routes: List[Tuple[List[QPointF], str, bool]], trail: List[QPointF],
                    vehicle: Optional[QPointF], caption: str, colour: str) -> None:
        """routes: (line, colour, dashed) drawn under the vehicle; trail: the way it came so far."""
        self.clear_replay()
        scene = self.scene()
        for line, line_colour, dashed in routes:
            item = scene.addPath(_polyline_path(line), _pen(line_colour, 6, dashed))
            item.setOpacity(0.55)
            item.setZValue(4)
            self._replay.append(item)
        if len(trail) >= 2:
            item = scene.addPath(_polyline_path(trail), _pen(colour, 4))
            item.setZValue(5)
            self._replay.append(item)
        if vehicle is not None:
            marker = MarkerItem(caption, colour, caption_above=True, radius=8)
            marker.setPos(vehicle)
            marker.setZValue(20)
            scene.addItem(marker)
            self._replay.append(marker)

    # -- tools and mouse ----------------------------------------------------------

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self.cancel_draft()
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag if mode == "select"
                         else QGraphicsView.DragMode.NoDrag)
        self.viewport().setCursor(Qt.CursorShape.OpenHandCursor if mode == "select" else Qt.CursorShape.CrossCursor)

    def cancel_draft(self) -> None:
        if self._draft_item is not None:
            self.scene().removeItem(self._draft_item)
        self._draft, self._draft_item = None, None
        self.draft_changed.emit("")

    def _inside(self, scene_point: QPointF) -> bool:
        return self.pixmap_item is not None and 0 <= scene_point.x() <= self.size_w and 0 <= scene_point.y() <= self.size_h

    def point_at(self, view_pos) -> Optional[str]:
        best, best_distance = None, 14.0
        for pid, marker in self.markers.items():
            here = self.mapFromScene(marker.pos())
            distance = math.hypot(here.x() - view_pos.x(), here.y() - view_pos.y())
            if distance < best_distance:
                best, best_distance = pid, distance
        return best

    def path_at(self, view_pos) -> Optional[str]:
        point = QPointF(view_pos)
        for path_id, (line, _item) in self.lines.items():
            mapped = [QPointF(self.mapFromScene(p)) for p in line]
            if any(_segment_distance(point, a, b) <= 7 for a, b in zip(mapped, mapped[1:])):
                return path_id
        return None

    def _update_draft(self, cursor: Optional[QPointF] = None) -> None:
        if self._draft is None:
            return
        start = self.markers[self._draft["from"]].pos()
        line = [start] + [self.to_scene(x, y) for x, y in self._draft["waypoints"]] + ([cursor] if cursor else [])
        if self._draft_item is None:
            self._draft_item = self.scene().addPath(QPainterPath(), _pen(theme.ACCENT, 3, dashed=True))
            self._draft_item.setZValue(6)
        self._draft_item.setPath(_polyline_path(line))

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        scene_point = self.mapToScene(pos)
        if event.button() == Qt.MouseButton.RightButton:
            self.cancel_draft()
            return
        if event.button() != Qt.MouseButton.LeftButton or self.pixmap_item is None:
            super().mousePressEvent(event)
            return
        pid = self.point_at(pos)
        if self.mode == "path":
            if pid and self._draft is None:
                self._draft = {"from": pid, "waypoints": []}
                self._update_draft(scene_point)
                self.draft_changed.emit("Click where the road bends, then click the point it leads to. "
                                        "Right-click or Esc cancels.")
            elif pid and pid != self._draft["from"]:
                start, bends = self._draft["from"], list(self._draft["waypoints"])
                self.cancel_draft()
                self.path_drawn.emit(start, pid, bends)
            elif self._draft is not None and not pid and self._inside(scene_point):
                self._draft["waypoints"].append(list(self.to_fraction(scene_point)))
                self._update_draft(scene_point)
            return
        if self.mode == "point":
            if pid:
                self.point_clicked.emit(pid)
            elif self._inside(scene_point):
                self.map_clicked.emit(*self.to_fraction(scene_point))
            return
        # select: drag a point to move it, click a point or path to edit it, drag elsewhere to pan
        if pid:
            self._press = {"point": pid, "pos": pos, "moved": False}
            return
        path_id = self.path_at(pos)
        self._press = {"path": path_id, "pos": pos, "moved": False} if path_id else None
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._draft is not None:
            self._update_draft(self.mapToScene(pos))
        press = self._press
        if press is not None:
            if (pos - press["pos"]).manhattanLength() > 4:
                press["moved"] = True
            if press.get("point") and press["moved"]:
                scene_point = self.mapToScene(pos)
                x, y = self.to_fraction(scene_point)
                self.markers[press["point"]].setPos(self.to_scene(x, y))
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        press, self._press = self._press, None
        if press is not None and press.get("point"):
            if press["moved"]:
                x, y = self.to_fraction(self.markers[press["point"]].pos())
                self.point_moved.emit(press["point"], x, y)
            else:
                self.point_clicked.emit(press["point"])
            return
        super().mouseReleaseEvent(event)
        if press is not None and press.get("path") and not press["moved"]:
            self.path_clicked.emit(press["path"])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self._draft is not None:
            self.cancel_draft()
            return
        super().keyPressEvent(event)

    def wheelEvent(self, event):
        if self.pixmap_item is None:
            return
        factor = 1.15 ** (event.angleDelta().y() / 120)
        scale = self.transform().m11() * factor
        if 0.05 <= scale <= 20:
            self.scale(factor, factor)


# =====================================================================
# Dialogs
# =====================================================================

class PointDialog(QDialog):
    """Name a camera point and choose the camera that watches it."""

    def __init__(self, registry, point: Optional[Dict[str, Any]], taken_names: List[str], parent=None):
        super().__init__(parent)
        self.registry, self.point = registry, point
        self.taken = {n.lower() for n in taken_names}
        self._scan = None
        self.devices: List[Dict[str, Any]] = []
        self.setWindowTitle("Edit camera point" if point else "New camera point")
        self.setMinimumWidth(520)

        root = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(point["name"] if point else "")
        self.name_edit.setMaxLength(40)
        self.name_edit.setPlaceholderText("e.g. Gate, Hostel, Sports ground")
        form.addRow("Location name:", self.name_edit)
        root.addLayout(form)

        title = QLabel("Camera watching this point")
        title.setProperty("role", "section")
        root.addWidget(title)

        self.mode_group = QButtonGroup(self)
        self.radio_keep = QRadioButton()
        self.radio_none = QRadioButton("No camera yet")
        self.radio_existing = QRadioButton("A camera that is already set up")
        self.radio_url = QRadioButton("A new camera from a stream address (URL)")
        self.radio_detect = QRadioButton("A camera connected to this computer (auto-detect)")

        current = None
        if point and point.get("camera_id"):
            cam = registry.get(point["camera_id"])
            current = cam.name if cam else (point.get("camera_name") or "removed camera")
            self.radio_keep.setText(f"Keep the current camera: {current}")
            root.addWidget(self.radio_keep)
            self.mode_group.addButton(self.radio_keep)
        for radio in (self.radio_none, self.radio_existing):
            root.addWidget(radio)
            self.mode_group.addButton(radio)

        self.existing_combo = QComboBox()
        for cam in registry.list():
            source = cam.display_source if hasattr(cam, "display_source") else cam.source
            self.existing_combo.addItem(f"{cam.name}  ({'webcam ' + source if source.isdigit() else source})",
                                        cam.camera_id)
        if not self.existing_combo.count():
            self.existing_combo.addItem("No cameras are set up yet", None)
            self.radio_existing.setEnabled(False)
        root.addWidget(self._indent(self.existing_combo))

        root.addWidget(self.radio_url)
        self.mode_group.addButton(self.radio_url)
        url_box = QWidget()
        url_form = QFormLayout(url_box)
        url_form.setContentsMargins(24, 0, 0, 0)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("rtsp://user@192.168.1.20:554/stream1")
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_edit.setPlaceholderText("Only for streams that need one (kept in the system keychain)")
        url_form.addRow("Address:", self.url_edit)
        url_form.addRow("Password:", self.password_edit)
        root.addWidget(url_box)

        root.addWidget(self.radio_detect)
        self.mode_group.addButton(self.radio_detect)
        detect_row = QHBoxLayout()
        detect_row.setContentsMargins(24, 0, 0, 0)
        self.detect_button = QPushButton("Detect cameras")
        self.detect_button.setIcon(icons.icon("search"))
        self.detect_button.clicked.connect(self._start_scan)
        self.device_combo = QComboBox()
        self.device_combo.setMinimumWidth(260)
        self.device_combo.addItem("Press Detect cameras", None)
        detect_row.addWidget(self.detect_button)
        detect_row.addWidget(self.device_combo, 1)
        root.addLayout(detect_row)
        self.detect_status = QLabel("")
        self.detect_status.setProperty("role", "caption")
        root.addWidget(self._indent(self.detect_status))

        self.error_label = QLabel("")
        self.error_label.setWordWrap(True)
        theme.set_tone(self.error_label, "danger")
        self.error_label.hide()
        root.addWidget(self.error_label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        theme.set_variant(buttons.button(QDialogButtonBox.StandardButton.Save), "primary")
        root.addWidget(buttons)

        (self.radio_keep if current else self.radio_none).setChecked(True)
        self.existing_combo.activated.connect(lambda _i: self.radio_existing.setChecked(True))
        self.url_edit.textEdited.connect(lambda _t: self.radio_url.setChecked(True))
        self.device_combo.activated.connect(lambda _i: self.radio_detect.setChecked(True))
        self.name_edit.setFocus()

    @staticmethod
    def _indent(widget: QWidget) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(24, 0, 0, 0)
        row.addWidget(widget, 1)
        return box

    def _start_scan(self) -> None:
        from desktop.widgets.camera_detect_dialog import _ScanWorker
        self.radio_detect.setChecked(True)
        self.detect_button.setEnabled(False)
        self.detect_status.setText("Looking for cameras connected to this computer...")
        self._scan = _ScanWorker(max_probe=6)
        self._scan.finished.connect(self._scan_done)
        self._scan.start()

    def _scan_done(self, devices: List[Dict[str, Any]]) -> None:
        from multicam.camera_discovery import match_with_registry
        self.detect_button.setEnabled(True)
        self.devices = match_with_registry(devices, self.registry)
        self.device_combo.clear()
        for device in self.devices:
            size = f"{device['width']}x{device['height']}" if device.get("width") else "size unknown"
            known = f" - already set up as {device['configured_name']}" if device.get("already_registered") else ""
            self.device_combo.addItem(f"{device['name']} (webcam {device['source']}, {size}){known}", device)
        if not self.devices:
            self.device_combo.addItem("No camera found", None)
        self.detect_status.setText(f"{len(self.devices)} camera(s) found." if self.devices else
                                   "No camera answered. Check that it is plugged in (or Iriun is running) and try again.")

    def _fail(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def _accept(self) -> None:
        name = " ".join(self.name_edit.text().split())
        if not name:
            return self._fail("Give this point a name, e.g. Gate or Hostel.")
        if name.lower() in self.taken:
            return self._fail("Another point already has this name.")
        if self.radio_existing.isChecked() and not self.existing_combo.currentData():
            return self._fail("Choose one of the cameras.")
        if self.radio_url.isChecked():
            problem = check_source(self.url_edit.text())
            if problem:
                return self._fail(problem)
        if self.radio_detect.isChecked() and not self.device_combo.currentData():
            return self._fail("Detect the cameras first and choose one.")
        self.accept()

    def result_values(self) -> Dict[str, Any]:
        values: Dict[str, Any] = {"name": " ".join(self.name_edit.text().split())}
        if self.radio_keep.isChecked():
            values["camera"] = ("keep",)
        elif self.radio_none.isChecked():
            values["camera"] = ("none",)
        elif self.radio_existing.isChecked():
            values["camera"] = ("existing", self.existing_combo.currentData())
        elif self.radio_url.isChecked():
            values["camera"] = ("source", self.url_edit.text().strip(), self.password_edit.text())
        else:
            values["camera"] = ("device", self.device_combo.currentData())
        return values

    def done(self, result: int) -> None:
        if self._scan is not None and self._scan.isRunning():
            self._scan.wait(8000)
        self.password_edit.clear()
        super().done(result)


class PathDialog(QDialog):
    """The distance along a path between two points (and the shortest time the limit allows)."""

    DELETE = 2

    def __init__(self, title: str, distance_m: Optional[float], limit_kmh: float,
                 suggested_m: Optional[float], can_delete: bool, parent=None):
        super().__init__(parent)
        self.limit = limit_kmh
        self.setWindowTitle("Path distance")
        self.setMinimumWidth(440)
        root = QVBoxLayout(self)
        heading = QLabel(title)
        heading.setProperty("role", "title")
        root.addWidget(heading)

        row = QHBoxLayout()
        self.value = QDoubleSpinBox()
        self.value.setDecimals(3)
        self.value.setRange(0.001, 1_000_000)
        self.unit = QComboBox()
        self.unit.addItem("metres", 1.0)
        self.unit.addItem("kilometres", 1000.0)
        initial = distance_m or suggested_m or 100.0
        if initial >= 1000:
            self.unit.setCurrentIndex(1)
        self.value.setValue(initial / self.unit.currentData())
        row.addWidget(QLabel("Distance along this path:"))
        row.addWidget(self.value, 1)
        row.addWidget(self.unit)
        root.addLayout(row)

        if suggested_m and not distance_m:
            hint = QLabel(f"Suggested from the scale of your other paths: about {format_distance(suggested_m)}. "
                          "Check it and correct it if needed.")
            hint.setWordWrap(True)
            hint.setProperty("role", "caption")
            root.addWidget(hint)

        self.info = QLabel("")
        self.info.setWordWrap(True)
        theme.set_tone(self.info, "muted")
        root.addWidget(self.info)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        theme.set_variant(buttons.button(QDialogButtonBox.StandardButton.Save), "primary")
        if can_delete:
            remove = buttons.addButton("Remove path", QDialogButtonBox.ButtonRole.DestructiveRole)
            theme.set_variant(remove, "danger")
            remove.clicked.connect(lambda: self.done(self.DELETE))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self.unit.currentIndexChanged.connect(self._unit_changed)
        self.value.valueChanged.connect(self._explain)
        self._unit_factor = self.unit.currentData()
        self._explain()

    def _unit_changed(self) -> None:
        metres = self.value.value() * self._unit_factor
        self._unit_factor = self.unit.currentData()
        self.value.setValue(metres / self._unit_factor)

    def distance_m(self) -> float:
        return round(self.value.value() * self.unit.currentData(), 1)

    def _explain(self) -> None:
        seconds = self.distance_m() / (self.limit / 3.6)
        self.info.setText(f"At the speed limit of {self.limit:g} km/h a vehicle needs at least "
                          f"{format_duration(seconds)} for this path. A vehicle that is seen at both ends "
                          f"sooner raises a speed alarm.")


# =====================================================================
# The window
# =====================================================================

def _item(text: Any, data: Any = None, tone: Optional[str] = None, bold: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(str(text))
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if data is not None:
        item.setData(Qt.ItemDataRole.UserRole, data)
    if tone:
        item.setForeground(QColor(theme.TONES[tone]))
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    return item


def _table(headers: List[str]) -> QTableWidget:
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setAlternatingRowColors(True)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    theme.style_table(table, 28)
    return table


class SiteMapWindow(QMainWindow):
    cameras_changed = pyqtSignal()          # cameras were created here: the engine should pick them up

    def __init__(self, store, monitor, registry, settings: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.store, self.monitor, self.registry, self.settings = store, monitor, registry, settings
        self.data: Dict[str, Any] = store.load()
        self._image_file: Optional[str] = None
        self._selected_point: Optional[str] = None
        self.replay: Optional[Dict[str, Any]] = None
        self.setWindowTitle("Sentrix - Site Map")
        self.resize(1440, 900)
        self._build()
        self.monitor.analysis_changed.connect(self._on_analysis)
        self.reload()
        self._on_analysis()

    # ------------------------------------------------------------------ layout

    @property
    def tz(self) -> str:
        return str(self.settings.get("display_timezone", "") or "")

    def _card(self, layout) -> QFrame:
        frame = QFrame()
        frame.setProperty("role", "card")
        frame.setLayout(layout)
        return frame

    def _build(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(10, 8, 10, 10)
        root.setSpacing(8)

        # -- toolbar
        bar = QHBoxLayout()
        bar.setContentsMargins(12, 8, 12, 8)
        self.upload_button = QPushButton("Upload map...")
        self.upload_button.setIcon(icons.icon("image"))
        self.upload_button.clicked.connect(self._upload)
        bar.addWidget(self.upload_button)
        bar.addSpacing(12)
        self.mode_buttons: Dict[str, QPushButton] = {}
        group = QButtonGroup(self)
        for key, text, tip in (("select", "Select && move", "Click a point or path to edit it, drag a point to move it"),
                               ("point", "Add camera point", "Click on the map where a camera is"),
                               ("path", "Draw path", "Click a point, the bends of the road, then the other point")):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setToolTip(tip)
            theme.set_variant(button, "segment")
            button.clicked.connect(lambda _c, k=key: self._set_mode(k))
            group.addButton(button)
            self.mode_buttons[key] = button
            bar.addWidget(button)
        self.mode_buttons["select"].setChecked(True)
        fit = QPushButton("Fit")
        fit.setToolTip("Show the whole map")
        fit.clicked.connect(lambda: self.canvas.fit())
        bar.addSpacing(8)
        bar.addWidget(fit)
        bar.addSpacing(12)
        self.hint = QLabel("")
        self.hint.setProperty("role", "caption")
        bar.addWidget(self.hint, 1)
        bar.addWidget(QLabel("Speed limit:"))
        self.limit_spin = QDoubleSpinBox()
        self.limit_spin.setRange(1, 300)
        self.limit_spin.setDecimals(0)
        self.limit_spin.setSuffix(" km/h")
        self.limit_spin.setToolTip("A vehicle that covers a path faster than this raises a speed alarm "
                                   "(also under Tools > Settings > Multi-Camera)")
        self.limit_spin.editingFinished.connect(self._save_limit)
        bar.addWidget(self.limit_spin)
        bar.addSpacing(12)
        self.demo_check = QCheckBox("Sample vehicles")
        self.demo_check.setToolTip("Show made-up vehicles driving along your paths to try the map out. "
                                   "They never raise real alarms.")
        self.demo_check.toggled.connect(self.monitor.set_demo)
        bar.addWidget(self.demo_check)
        root.addWidget(self._card(bar))

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("workspace")
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)

        # -- left: the map (or how to start) above the replay controls
        left = QWidget()
        left_col = QVBoxLayout(left)
        left_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(8)
        self.stack = QStackedWidget()
        empty = QWidget()
        empty_col = QVBoxLayout(empty)
        empty_col.addStretch(1)
        for text, role in (("No map yet", "empty-title"),
                           ("Upload a picture or screenshot of the site plan. Then place the cameras on it, "
                            "connect them with paths and enter the distances.", "empty-text")):
            label = QLabel(text)
            label.setProperty("role", role)
            label.setWordWrap(True)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_col.addWidget(label)
        start = QPushButton("Upload map...")
        theme.set_variant(start, "primary")
        start.clicked.connect(self._upload)
        empty_col.addWidget(start, 0, Qt.AlignmentFlag.AlignCenter)
        empty_col.addStretch(1)
        self.stack.addWidget(empty)
        self.canvas = MapCanvas()
        self.canvas.point_fill = self._point_fill
        self.canvas.map_clicked.connect(self._add_point)
        self.canvas.point_clicked.connect(self._point_clicked)
        self.canvas.point_moved.connect(self._move_point)
        self.canvas.path_drawn.connect(self._add_path)
        self.canvas.path_clicked.connect(self._edit_path)
        self.canvas.draft_changed.connect(lambda text: self.hint.setText(text or self._mode_hint()))
        self.stack.addWidget(self.canvas)
        stack_box = QVBoxLayout()
        stack_box.setContentsMargins(1, 1, 1, 1)
        stack_box.addWidget(self.stack)
        left_col.addWidget(self._card(stack_box), 1)
        left_col.addWidget(self._build_replay())
        splitter.addWidget(left)

        # -- right: alarms, history by location, vehicles, points, paths
        self.tabs = QTabWidget()
        self.tabs.setProperty("role", "sub-tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._build_alarms(), icons.icon("bell"), "Alarms")
        self.tabs.addTab(self._build_history(), icons.icon("clock"), "History by location")
        self.tabs.addTab(self._build_vehicles(), icons.icon("car"), "Vehicles")
        self.tabs.addTab(self._build_points(), icons.icon("camera"), "Points")
        self.tabs.addTab(self._build_paths(), icons.icon("pulse"), "Paths")
        tabs_box = QVBoxLayout()
        tabs_box.setContentsMargins(1, 1, 1, 1)
        tabs_box.addWidget(self.tabs)
        tabs_card = self._card(tabs_box)
        tabs_card.setMinimumWidth(600)
        splitter.addWidget(tabs_card)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([840, 600])
        self.hint.setText(self._mode_hint())

    def _panel(self) -> Tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        col = QVBoxLayout(page)
        col.setContentsMargins(10, 10, 10, 10)
        col.setSpacing(8)
        return page, col

    def _build_alarms(self) -> QWidget:
        page, col = self._panel()
        top = QHBoxLayout()
        self.alarm_summary = QLabel("")
        top.addWidget(self.alarm_summary, 1)
        self.show_acked = QCheckBox("Show acknowledged")
        self.show_acked.toggled.connect(self._fill_alarms)
        top.addWidget(self.show_acked)
        col.addLayout(top)
        self.alarm_table = _table(["Time", "Plate", "From - To", "Distance", "Took", "Speed"])
        self.alarm_table.doubleClicked.connect(lambda _i: self._replay_alarm())
        col.addWidget(self.alarm_table, 1)
        buttons = QHBoxLayout()
        replay = QPushButton("Replay journey")
        replay.clicked.connect(self._replay_alarm)
        self.ack_button = QPushButton("Acknowledge")
        self.ack_button.clicked.connect(lambda: self._acknowledge(False))
        self.ack_all_button = QPushButton("Acknowledge all")
        self.ack_all_button.clicked.connect(lambda: self._acknowledge(True))
        buttons.addWidget(replay)
        buttons.addStretch(1)
        buttons.addWidget(self.ack_button)
        buttons.addWidget(self.ack_all_button)
        col.addLayout(buttons)
        return page

    def _build_history(self) -> QWidget:
        page, col = self._panel()
        filters = QHBoxLayout()
        self.location_combo = QComboBox()
        self.location_combo.setMinimumWidth(180)
        self.location_combo.currentIndexChanged.connect(self._location_changed)
        self.history_plate = QLineEdit()
        self.history_plate.setPlaceholderText("Number plate")
        self.history_plate.setClearButtonEnabled(True)
        self.history_plate.textChanged.connect(lambda _t: self._fill_history())
        filters.addWidget(QLabel("Location:"))
        filters.addWidget(self.location_combo, 1)
        filters.addWidget(self.history_plate, 1)
        col.addLayout(filters)
        self.history_summary = QLabel("")
        self.history_summary.setProperty("role", "caption")
        col.addWidget(self.history_summary)
        self.history_table = _table(["Date", "Time", "Plate", "Location", "Camera"])
        self.history_table.doubleClicked.connect(self._history_replay)
        self.history_table.setToolTip("Double-click a sighting to replay that vehicle's journey")
        col.addWidget(self.history_table, 1)
        return page

    def _build_vehicles(self) -> QWidget:
        page, col = self._panel()
        self.vehicle_search = QLineEdit()
        self.vehicle_search.setPlaceholderText("Find a number plate")
        self.vehicle_search.setClearButtonEnabled(True)
        self.vehicle_search.textChanged.connect(lambda _t: self._fill_vehicles())
        col.addWidget(self.vehicle_search)
        self.vehicle_table = _table(["Plate", "Sightings", "Locations", "Last seen", "Over limit"])
        self.vehicle_table.doubleClicked.connect(self._vehicle_replay)
        self.vehicle_table.setToolTip("Double-click a vehicle to replay its journey on the map")
        col.addWidget(self.vehicle_table, 1)
        return page

    def _build_points(self) -> QWidget:
        page, col = self._panel()
        self.point_table = _table(["Location", "Camera"])
        self.point_table.doubleClicked.connect(lambda _i: self._edit_selected_point())
        self.point_table.itemSelectionChanged.connect(self._point_row_selected)
        col.addWidget(self.point_table, 1)
        buttons = QHBoxLayout()
        edit = QPushButton("Edit...")
        edit.clicked.connect(self._edit_selected_point)
        remove = QPushButton("Remove")
        theme.set_variant(remove, "danger")
        remove.clicked.connect(self._remove_selected_point)
        buttons.addStretch(1)
        buttons.addWidget(edit)
        buttons.addWidget(remove)
        col.addLayout(buttons)
        return page

    def _build_paths(self) -> QWidget:
        page, col = self._panel()
        self.path_table = _table(["From", "To", "Distance", "Shortest time at limit"])
        self.path_table.doubleClicked.connect(lambda _i: self._edit_selected_path())
        col.addWidget(self.path_table, 1)
        buttons = QHBoxLayout()
        edit = QPushButton("Edit...")
        edit.clicked.connect(self._edit_selected_path)
        remove = QPushButton("Remove")
        theme.set_variant(remove, "danger")
        remove.clicked.connect(self._remove_selected_path)
        buttons.addStretch(1)
        buttons.addWidget(edit)
        buttons.addWidget(remove)
        col.addLayout(buttons)
        return page

    def _build_replay(self) -> QWidget:
        col = QVBoxLayout()
        col.setContentsMargins(12, 8, 12, 8)
        col.setSpacing(6)
        head = QHBoxLayout()
        title = QLabel("Journey replay")
        title.setProperty("role", "section")
        head.addWidget(title)
        self.replay_plate = QLabel("Choose a vehicle (Vehicles tab, an alarm or a sighting)")
        self.replay_plate.setProperty("role", "caption")
        head.addWidget(self.replay_plate)
        self.trip_combo = QComboBox()
        self.trip_combo.setMinimumWidth(240)
        self.trip_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.trip_combo.currentIndexChanged.connect(self._trip_changed)
        head.addWidget(self.trip_combo)
        head.addStretch(1)
        self.replay_clock = QLabel("")
        self.replay_clock.setProperty("role", "value")
        head.addWidget(self.replay_clock)
        col.addLayout(head)

        controls = QHBoxLayout()
        self.play_button = QPushButton("Play")
        self.play_button.clicked.connect(self._toggle_play)
        restart = QPushButton("Restart")
        restart.clicked.connect(lambda: self._seek(0.0, keep_playing=True))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.sliderMoved.connect(self._slider_moved)
        self.speed_combo = QComboBox()
        for text, value in REPLAY_SPEEDS:
            self.speed_combo.addItem(text, value)
        controls.addWidget(self.play_button)
        controls.addWidget(restart)
        controls.addWidget(self.slider, 1)
        controls.addWidget(self.speed_combo)
        col.addLayout(controls)

        self.hop_list = QListWidget()
        self.hop_list.setFixedHeight(96)
        col.addWidget(self.hop_list)
        self._replay_timer = QTimer(self)
        self._replay_timer.setInterval(40)
        self._replay_timer.timeout.connect(self._replay_tick)
        self._set_replay_enabled(False)
        return self._card(col)

    # ------------------------------------------------------------------ data

    def reload(self) -> None:
        """Read the stored map again and redraw everything that depends on it."""
        self.data = self.store.load()
        image = self.data.get("image")
        found = self.store.image_file()
        if found and image and image["file"] != self._image_file:
            self.canvas.data = self.data
            self.canvas.set_picture(QPixmap(str(found[0])))
            self._image_file = image["file"]
            self.replay = None
        elif not found:
            self.canvas.set_picture(None)
            self._image_file = None
        self.canvas.set_map(self.data)
        self.canvas.select_point(self._selected_point)
        self.stack.setCurrentIndex(1 if found else 0)
        self.upload_button.setText("Replace map..." if found else "Upload map...")
        for button in self.mode_buttons.values():
            button.setEnabled(bool(found))
        self.limit_spin.blockSignals(True)
        self.limit_spin.setValue(float(self.data["settings"]["speed_limit_kmh"]))
        self.limit_spin.blockSignals(False)
        self._fill_points()
        self._fill_paths()
        self._fill_locations()
        if self.replay is not None:
            self._build_segments()
            self._replay_draw()

    def _changed(self) -> None:
        self.reload()
        self.monitor.refresh()

    def _on_analysis(self) -> None:
        if self.monitor.map.get("revision") != self.data.get("revision"):
            self.reload()
        self._fill_alarms()
        self._fill_history()
        self._fill_vehicles()
        self._fill_locations()
        demo = self.monitor.demo
        self.ack_button.setEnabled(not demo)
        self.ack_all_button.setEnabled(not demo)
        if self.replay is not None:
            journey = self.monitor.journey(self.replay["plate"])
            if journey is None:
                self._clear_replay()

    def _point_fill(self, point: Dict[str, Any]) -> str:
        if not point.get("camera_id"):
            return theme.TEXT_3
        return theme.ACCENT if self.registry.get(point["camera_id"]) is not None else theme.DANGER

    def _show_error(self, error: Exception) -> None:
        if isinstance(error, MapError):
            text = error.message
            if error.fields:
                text += "\n\n" + "\n".join(error.fields.values())
        else:
            text = str(error)
        QMessageBox.warning(self, "Site map", text)

    def _when(self, iso: Optional[str], fmt: str = "%d %b %Y %H:%M:%S") -> str:
        return format_local(iso, self.tz, fmt) if iso else "-"

    # ------------------------------------------------------------------ map editing

    def _mode_hint(self) -> str:
        if self.stack.currentIndex() == 0:
            return ""
        return {"select": "Drag the map to move around, scroll to zoom. Click a point or a path to edit it.",
                "point": "Click on the map where a camera is.",
                "path": "Click the point a path starts at."}[self.canvas.mode]

    def _set_mode(self, mode: str) -> None:
        self.canvas.set_mode(mode)
        self.mode_buttons[mode].setChecked(True)
        self.hint.setText(self._mode_hint())

    def _upload(self) -> None:
        if self.data.get("image") and QMessageBox.question(
                self, "Replace map",
                "Replace the map picture? The points keep their place relative to the picture, "
                "so use a picture of the same area and move them if needed.") != QMessageBox.StandardButton.Yes:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Map picture", "", "Pictures (*.png *.jpg *.jpeg *.gif *.webp)")
        if not path:
            return
        try:
            payload = Path(path).read_bytes()
            if QPixmap(path).isNull():
                raise MapError("This picture could not be opened.")
            self.store.set_image(payload)
        except (OSError, MapError) as e:
            self._show_error(e)
            return
        self._changed()
        if not self.data["points"]:
            self._set_mode("point")

    def _taken_names(self, except_id: Optional[str] = None) -> List[str]:
        return [p["name"] for p in self.data["points"] if p["point_id"] != except_id]

    def _camera_for(self, values: Dict[str, Any], point_name: str) -> Tuple[Optional[Dict[str, Any]], bool]:
        """The camera fields for the store from the dialog's choice, creating a camera when asked."""
        from multicam.camera_config import CameraConfig
        choice = values["camera"]
        if choice[0] == "keep":
            return None, False
        if choice[0] == "none":
            return {"camera_id": None, "camera_name": ""}, False
        if choice[0] == "existing":
            cam = self.registry.get(choice[1])
            return {"camera_id": cam.camera_id, "camera_name": cam.name}, False
        if choice[0] == "device" and choice[1].get("already_registered"):
            cam = self.registry.get(choice[1]["camera_id"])
            return {"camera_id": cam.camera_id, "camera_name": cam.name}, False
        source = choice[1] if choice[0] == "source" else choice[1]["source"]
        cam = self.registry.add(CameraConfig(
            name=unique_camera_name(self.registry, point_name), source=source, location=point_name,
            inference_interval_ms=int(self.settings.get("multicam_default_interval_ms", 250))))
        if choice[0] == "source" and choice[2]:
            self.registry.set_password(cam.camera_id, choice[2])
        return {"camera_id": cam.camera_id, "camera_name": cam.name}, True

    def _add_point(self, x: float, y: float) -> None:
        dialog = PointDialog(self.registry, None, self._taken_names(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.result_values()
        try:
            camera, created = self._camera_for(values, values["name"])
            point = self.store.add_point({"name": values["name"], "x": x, "y": y, **(camera or {})})
        except Exception as e:
            self._show_error(e)
            return
        self._selected_point = point["point_id"]
        if created:
            self.cameras_changed.emit()
        self._changed()

    def _point_clicked(self, point_id: str) -> None:
        self._select_point(point_id)
        self._edit_point(point_id)

    def _edit_point(self, point_id: str) -> None:
        point = next((p for p in self.data["points"] if p["point_id"] == point_id), None)
        if point is None:
            return
        dialog = PointDialog(self.registry, point, self._taken_names(point_id), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        values = dialog.result_values()
        try:
            camera, created = self._camera_for(values, values["name"])
            self.store.update_point(point_id, {"name": values["name"], **(camera or {})})
        except Exception as e:
            self._show_error(e)
            return
        if created:
            self.cameras_changed.emit()
        self._changed()

    def _move_point(self, point_id: str, x: float, y: float) -> None:
        try:
            self.store.update_point(point_id, {"x": x, "y": y})
        except MapError as e:
            self._show_error(e)
        self._changed()

    def _remove_point(self, point_id: str) -> None:
        point = next((p for p in self.data["points"] if p["point_id"] == point_id), None)
        if point is None:
            return
        paths = sum(1 for p in self.data["paths"] if point_id in (p["from"], p["to"]))
        message = f"Remove the point “{point['name']}”"
        message += f" and the {paths} path(s) that end there?" if paths else "?"
        message += " Its camera stays set up, and what it recorded is kept."
        if QMessageBox.question(self, "Remove point", message) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.delete_point(point_id)
        except MapError as e:
            self._show_error(e)
        if self._selected_point == point_id:
            self._selected_point = None
        self._changed()

    def _suggest_distance(self, line: List[QPointF]) -> Optional[float]:
        """Metres for a drawn line, from the scale of the paths whose distance is known."""
        metres = pixels = 0.0
        for path in self.data["paths"]:
            drawn = _length(self.canvas.path_points(path))
            if drawn > 0:
                metres += path["distance_m"]
                pixels += drawn
        if pixels <= 0:
            return None
        return round(_length(line) * metres / pixels, 0)

    def _names(self) -> Dict[str, str]:
        return {p["point_id"]: p["name"] for p in self.data["points"]}

    def _add_path(self, start: str, end: str, waypoints: list) -> None:
        names = self._names()
        if any({p["from"], p["to"]} == {start, end} for p in self.data["paths"]):
            QMessageBox.information(self, "Draw path", f"{names[start]} and {names[end]} are already connected. "
                                                       "Click that path (Select & move) to change it.")
            return
        line = self.canvas.path_points({"from": start, "to": end, "waypoints": waypoints})
        dialog = PathDialog(f"{names[start]}  ↔  {names[end]}", None, self.limit_spin.value(),
                            self._suggest_distance(line), False, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.store.add_path({"from": start, "to": end, "waypoints": waypoints, "distance_m": dialog.distance_m()})
        except MapError as e:
            self._show_error(e)
            return
        self._changed()

    def _edit_path(self, path_id: str) -> None:
        path = next((p for p in self.data["paths"] if p["path_id"] == path_id), None)
        if path is None:
            return
        names = self._names()
        dialog = PathDialog(f"{names.get(path['from'], '?')}  ↔  {names.get(path['to'], '?')}",
                            path["distance_m"], self.limit_spin.value(), None, True, self)
        result = dialog.exec()
        try:
            if result == PathDialog.DELETE:
                self.store.delete_path(path_id)
            elif result == QDialog.DialogCode.Accepted:
                self.store.update_path(path_id, {"distance_m": dialog.distance_m()})
            else:
                return
        except MapError as e:
            self._show_error(e)
        self._changed()

    def _save_limit(self) -> None:
        value = self.limit_spin.value()
        if abs(value - float(self.data["settings"]["speed_limit_kmh"])) < 1e-6:
            return
        try:
            self.store.update_settings({"speed_limit_kmh": value})
        except MapError as e:
            self._show_error(e)
        self._changed()

    # ------------------------------------------------------------------ lists

    def _fill_points(self) -> None:
        table = self.point_table
        table.setRowCount(0)
        for point in self.data["points"]:
            row = table.rowCount()
            table.insertRow(row)
            if point.get("camera_id"):
                cam = self.registry.get(point["camera_id"])
                camera = _item(cam.name, tone=None) if cam else _item(
                    f"{point.get('camera_name') or 'Camera'} (removed)", tone="danger")
            else:
                camera = _item("No camera yet", tone="muted")
            table.setItem(row, 0, _item(point["name"], point["point_id"], bold=True))
            table.setItem(row, 1, camera)
            if point["point_id"] == self._selected_point:
                table.selectRow(row)

    def _fill_paths(self) -> None:
        names = self._names()
        limit = float(self.data["settings"]["speed_limit_kmh"])
        table = self.path_table
        table.setRowCount(0)
        for path in self.data["paths"]:
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, _item(names.get(path["from"], "?"), path["path_id"]))
            table.setItem(row, 1, _item(names.get(path["to"], "?")))
            table.setItem(row, 2, _item(format_distance(path["distance_m"])))
            table.setItem(row, 3, _item(format_duration(path["distance_m"] / (limit / 3.6))))

    def _fill_alarms(self) -> None:
        alarms = self.monitor.analysis["alarms"]
        open_count = sum(1 for a in alarms if not a["acknowledged"])
        shown = alarms if self.show_acked.isChecked() else [a for a in alarms if not a["acknowledged"]]
        limit = self.monitor.analysis.get("limit") or self.data["settings"]["speed_limit_kmh"]
        if self.monitor.demo:
            self.alarm_summary.setText(f"Sample vehicles: {len(alarms)} over the {limit:g} km/h limit")
            theme.set_tone(self.alarm_summary, "warning")
        else:
            self.alarm_summary.setText(f"{open_count} alarm(s) to acknowledge · limit {limit:g} km/h"
                                       if open_count else f"No open speed alarms · limit {limit:g} km/h")
            theme.set_tone(self.alarm_summary, "danger" if open_count else "success")
        table = self.alarm_table
        table.setRowCount(0)
        for alarm in shown[:500]:
            row = table.rowCount()
            table.insertRow(row)
            tone = None if alarm["acknowledged"] else "danger"
            table.setItem(row, 0, _item(self._when(alarm["arrived"]), alarm))
            table.setItem(row, 1, _item(alarm["plate"], bold=True, tone=tone))
            table.setItem(row, 2, _item(f"{alarm['from_name']} → {alarm['to_name']}"))
            table.setItem(row, 3, _item(format_distance(alarm["distance_m"])))
            table.setItem(row, 4, _item(f"{format_duration(alarm['seconds'])} "
                                        f"(min {format_duration(alarm['min_seconds'])})"))
            table.setItem(row, 5, _item(f"{alarm['speed_kmh']:g} km/h", tone=tone, bold=True))

    def _fill_locations(self) -> None:
        combo = self.location_combo
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        combo.addItem("All locations", None)
        for point in self.data["points"]:
            combo.addItem(point["name"], point["point_id"])
        index = combo.findData(self._selected_point if self._selected_point else current)
        combo.setCurrentIndex(max(0, index))
        combo.blockSignals(False)

    def _fill_history(self) -> None:
        point_id = self.location_combo.currentData()
        wanted = "".join(ch for ch in self.history_plate.text().upper() if ch.isalnum())
        items = [s for s in reversed(self.monitor.analysis["sightings"])
                 if (not point_id or s["point_id"] == point_id) and (not wanted or wanted in s["plate_norm"])]
        place = self.location_combo.currentText() if point_id else "all locations"
        vehicles = len({s["plate_norm"] for s in items})
        text = f"{len(items)} sighting(s) of {vehicles} vehicle(s) at {place}"
        if items:
            text += f" · last {self._when(items[0]['time'].isoformat())}"
        if self.monitor.demo:
            text += " · sample vehicles"
        self.history_summary.setText(text)
        table = self.history_table
        table.setRowCount(0)
        for s in items[:500]:
            row = table.rowCount()
            table.insertRow(row)
            stamp = s["time"].isoformat()
            table.setItem(row, 0, _item(self._when(stamp, "%d %b %Y"), s["plate_norm"]))
            table.setItem(row, 1, _item(self._when(stamp, "%H:%M:%S")))
            table.setItem(row, 2, _item(s["plate"], bold=True))
            table.setItem(row, 3, _item(s["point_name"]))
            table.setItem(row, 4, _item(s["camera_name"] or "-", tone="muted"))

    def _fill_vehicles(self) -> None:
        wanted = "".join(ch for ch in self.vehicle_search.text().upper() if ch.isalnum())
        journeys = sorted(self.monitor.analysis["journeys"].values(), key=lambda j: j["last_seen"], reverse=True)
        table = self.vehicle_table
        table.setRowCount(0)
        for journey in journeys:
            if wanted and wanted not in journey["plate_norm"]:
                continue
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, _item(journey["plate"], journey["plate_norm"], bold=True))
            table.setItem(row, 1, _item(journey["sightings"]))
            table.setItem(row, 2, _item(", ".join(journey["points"])))
            table.setItem(row, 3, _item(self._when(journey["last_seen"])))
            over = journey["overspeed"]
            table.setItem(row, 4, _item(f"{over} time(s)" if over else "No", tone="danger" if over else "muted"))

    # ------------------------------------------------------------------ list actions

    @staticmethod
    def _selected(table: QTableWidget) -> Any:
        row = table.currentRow()
        item = table.item(row, 0) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _select_point(self, point_id: Optional[str]) -> None:
        self._selected_point = point_id
        self.canvas.select_point(point_id)
        index = self.location_combo.findData(point_id)
        if point_id and index >= 0:
            self.location_combo.setCurrentIndex(index)

    def _point_row_selected(self) -> None:
        point_id = self._selected(self.point_table)
        if point_id:
            self._select_point(point_id)

    def _location_changed(self) -> None:
        self._selected_point = self.location_combo.currentData()
        self.canvas.select_point(self._selected_point)
        self._fill_history()

    def _edit_selected_point(self) -> None:
        point_id = self._selected(self.point_table)
        if point_id:
            self._edit_point(point_id)

    def _remove_selected_point(self) -> None:
        point_id = self._selected(self.point_table)
        if point_id:
            self._remove_point(point_id)

    def _edit_selected_path(self) -> None:
        path_id = self._selected(self.path_table)
        if path_id:
            self._edit_path(path_id)

    def _remove_selected_path(self) -> None:
        path_id = self._selected(self.path_table)
        if path_id and QMessageBox.question(self, "Remove path", "Remove this path?") == QMessageBox.StandardButton.Yes:
            try:
                self.store.delete_path(path_id)
            except MapError as e:
                self._show_error(e)
            self._changed()

    def _acknowledge(self, everything: bool) -> None:
        if everything:
            ids = [a["alarm_id"] for a in self.monitor.open_alarms()]
        else:
            rows = {index.row() for index in self.alarm_table.selectedIndexes()}
            ids = [self.alarm_table.item(r, 0).data(Qt.ItemDataRole.UserRole)["alarm_id"] for r in rows]
        if ids:
            self.monitor.acknowledge(ids)

    def _replay_alarm(self) -> None:
        alarm = self._selected(self.alarm_table)
        if alarm:
            self.show_journey(alarm["plate_norm"], alarm["trip_index"], alarm["departed"])

    def _history_replay(self, index) -> None:
        item = self.history_table.item(index.row(), 0)
        if item:
            self.show_journey(item.data(Qt.ItemDataRole.UserRole))

    def _vehicle_replay(self, index) -> None:
        item = self.vehicle_table.item(index.row(), 0)
        if item:
            self.show_journey(item.data(Qt.ItemDataRole.UserRole))

    # ------------------------------------------------------------------ replay

    def show_journey(self, plate_norm: str, trip_index: Optional[int] = None, at: Optional[str] = None) -> None:
        """Load a vehicle's trips into the replay (the newest, or the one asked for) and start playing."""
        journey = self.monitor.journey(plate_norm)
        if journey is None or not journey["trips"]:
            return
        self.replay = {"plate": plate_norm, "journey": journey, "trip": None, "t": 0.0, "playing": False}
        self.replay_plate.setText(journey["plate"] + ("  (sample)" if journey["is_demo"] else ""))
        theme.set_tone(self.replay_plate, "danger" if journey["overspeed"] else "")
        self.trip_combo.blockSignals(True)
        self.trip_combo.clear()
        for index, trip in enumerate(journey["trips"]):
            places = " → ".join(s["point_name"] for s in trip["stops"])
            warn = "  (over the limit)" if trip["overspeed"] else ""
            self.trip_combo.addItem(f"{self._when(trip['start'], '%d %b %H:%M')}  {places}{warn}", index)
        chosen = trip_index if trip_index is not None and trip_index < len(journey["trips"]) else len(journey["trips"]) - 1
        self.trip_combo.setCurrentIndex(chosen)
        self.trip_combo.blockSignals(False)
        self._set_replay_enabled(True)
        self._trip_changed()
        if at:
            start = parse_time(self.replay["trip"]["start"])
            moment = parse_time(at)
            if start and moment:
                self._seek(max(0.0, (moment - start).total_seconds() - 5), keep_playing=True)
        self._play(True)

    def _set_replay_enabled(self, on: bool) -> None:
        for widget in (self.play_button, self.slider, self.trip_combo, self.speed_combo):
            widget.setEnabled(on)

    def _clear_replay(self) -> None:
        self._play(False)
        self.replay = None
        self.canvas.clear_replay()
        self.hop_list.clear()
        self.trip_combo.clear()
        self.replay_clock.setText("")
        self.replay_plate.setText("Choose a vehicle (Vehicles tab, an alarm or a sighting)")
        theme.set_tone(self.replay_plate, "")
        self._set_replay_enabled(False)

    def _trip_changed(self) -> None:
        if self.replay is None or self.trip_combo.currentIndex() < 0:
            return
        self.replay["trip"] = self.replay["journey"]["trips"][self.trip_combo.currentIndex()]
        self.replay["t"] = 0.0
        self._build_segments()
        self.hop_list.clear()
        trip = self.replay["trip"]
        for hop in trip["hops"]:
            text = (f"{self._when(hop['departed'], '%H:%M:%S')}  {hop['from_name']} → {hop['to_name']}  "
                    f"{self._when(hop['arrived'], '%H:%M:%S')}   ")
            if hop["status"] == "no_path":
                text += f"{format_duration(hop['seconds'])} · no path drawn between these points"
            else:
                text += f"{format_distance(hop['distance_m'])} in {format_duration(hop['seconds'])}"
                if hop["speed_kmh"] is not None:
                    text += f" · {hop['speed_kmh']:g} km/h"
                if hop["overspeed"]:
                    text += f"  OVER THE {hop['limit_kmh']:g} km/h LIMIT"
            item = QListWidgetItem(text)
            if hop["overspeed"]:
                item.setForeground(QColor(theme.DANGER))
            self.hop_list.addItem(item)
        if not trip["hops"]:
            self.hop_list.addItem(f"Seen only at {trip['stops'][0]['point_name']} on this trip.")
        self._replay_draw()

    def _build_segments(self) -> None:
        """The trip as a timeline of stops (standing at a point) and hops (driving a route)."""
        replay = self.replay
        trip = replay["trip"]
        start = parse_time(trip["start"])
        points = {p["point_id"]: p for p in self.data["points"]}
        paths = {p["path_id"]: p for p in self.data["paths"]}

        def at(point_id: str) -> Optional[QPointF]:
            point = points.get(point_id)
            return self.canvas.to_scene(point["x"], point["y"]) if point else None

        def offset(iso: str) -> float:
            return (parse_time(iso) - start).total_seconds()

        segments = []
        for index, stop in enumerate(trip["stops"]):
            here = at(stop["point_id"])
            if here is not None:
                segments.append({"kind": "stop", "t0": offset(stop["arrived"]), "t1": offset(stop["departed"]),
                                 "at": here, "hop": None})
            if index < len(trip["hops"]):
                hop = trip["hops"][index]
                line: List[QPointF] = []
                chain = hop["route_points"]
                for k, path_id in enumerate(hop["route_paths"]):
                    path = paths.get(path_id)
                    piece = self.canvas.path_points(path, start=chain[k]) if path else []
                    line += piece if not line else piece[1:]
                dashed = not line
                if not line:
                    ends = [at(hop["from_point"]), at(hop["to_point"])]
                    line = [p for p in ends if p is not None]
                segments.append({"kind": "hop", "t0": offset(hop["departed"]), "t1": offset(hop["arrived"]),
                                 "line": line, "dashed": dashed, "hop": hop, "index": index})
        replay["segments"] = segments
        replay["duration"] = max([s["t1"] for s in segments] + [0.0])
        replay["start"] = start

    def _replay_draw(self) -> None:
        replay = self.replay
        if replay is None or not replay.get("segments"):
            return
        t = replay["t"]
        routes, trail, vehicle, current = [], [], None, None
        for segment in replay["segments"]:
            if segment["kind"] == "hop":
                colour = theme.DANGER if segment["hop"]["overspeed"] else theme.ACCENT
                routes.append((segment["line"], colour, segment["dashed"]))
            if t < segment["t0"]:
                continue
            if segment["kind"] == "stop":
                vehicle = segment["at"]
                if not trail:
                    trail = [vehicle]
                if t <= segment["t1"]:
                    current = None
                continue
            span = segment["t1"] - segment["t0"]
            fraction = 1.0 if span <= 0 else (t - segment["t0"]) / span
            vehicle, done = _point_along(segment["line"], fraction)
            trail = trail + done[1:] if trail else done
            if fraction < 1.0:
                current = segment
        hop = current["hop"] if current else None
        colour = theme.DANGER if hop and hop["overspeed"] else theme.ACCENT
        caption = replay["journey"]["plate"]
        if hop and hop["speed_kmh"] is not None:
            caption += f"  {hop['speed_kmh']:g} km/h"
        self.canvas.show_replay(routes, trail, vehicle, caption, colour)
        moment = replay["start"] + timedelta(seconds=t)
        self.replay_clock.setText(format_local(moment.isoformat(), self.tz, "%d %b %Y  %H:%M:%S"))
        if current is not None and current["index"] < self.hop_list.count():
            self.hop_list.setCurrentRow(current["index"])
        if not self.slider.isSliderDown():
            duration = replay["duration"]
            self.slider.setValue(int(1000 * t / duration) if duration > 0 else 1000)

    def _rate(self) -> float:
        rate = self.speed_combo.currentData()
        if not rate:                                       # the whole trip in about 20 seconds
            rate = max(1.0, self.replay["duration"] / 20.0) if self.replay else 1.0
        return rate

    def _replay_tick(self) -> None:
        replay = self.replay
        if replay is None:
            self._play(False)
            return
        replay["t"] = min(replay["duration"], replay["t"] + 0.04 * self._rate())
        self._replay_draw()
        if replay["t"] >= replay["duration"]:
            self._play(False)

    def _play(self, on: bool) -> None:
        if on and self.replay is not None:
            if self.replay["t"] >= self.replay.get("duration", 0):
                self.replay["t"] = 0.0
            self._replay_timer.start()
        else:
            self._replay_timer.stop()
        self.play_button.setText("Pause" if self._replay_timer.isActive() else "Play")

    def _toggle_play(self) -> None:
        self._play(not self._replay_timer.isActive())

    def _seek(self, seconds: float, keep_playing: bool = False) -> None:
        if self.replay is None:
            return
        self.replay["t"] = max(0.0, min(self.replay.get("duration", 0.0), seconds))
        if not keep_playing:
            self._play(False)
        self._replay_draw()

    def _slider_moved(self, value: int) -> None:
        if self.replay is not None:
            self._seek(self.replay["duration"] * value / 1000.0)

    def closeEvent(self, event):
        self._play(False)
        super().closeEvent(event)
