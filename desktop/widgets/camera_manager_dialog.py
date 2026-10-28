"""
Camera management dialogs.

- CameraManagerDialog: list of configured cameras with add / edit / remove /
  enable / disable and live connection status.
- CameraEditDialog: one camera's configuration (name, source, role, zone,
  processing settings, dashboard tile).
- ZoneEditorDialog: draw an entry/exit line or zone on a snapshot of the camera.

Stream passwords are entered in their own masked field and stored in the OS
keychain by the registry; they are never shown again or written to cameras.json.
"""

import logging
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, Qt, QTimer, pyqtSignal
from desktop import icons, theme
from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                             QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMessageBox, QPushButton, QSpinBox, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from multicam.camera_config import (ROLE_LABELS, ROLES, CameraConfig, CameraRegistry, is_url,
                                    split_credentials, validate_zone)

logger = logging.getLogger(__name__)

_STATUS_STYLE = {
    "online": ("Online", theme.SUCCESS), "connecting": ("Connecting", theme.WARNING),
    "reconnecting": ("Reconnecting", theme.WARNING), "offline": ("Offline", theme.DANGER),
    "disabled": ("Disabled", theme.TEXT_3), "stopped": ("Stopped", theme.TEXT_3),
    "unassigned": ("-", theme.TEXT_3),
}
_DIRECTIONS = [("any", "Either direction"),
               ("forward", "Forward: from the left of A\u2192B to its right"),
               ("reverse", "Reverse: from the right of A\u2192B to its left")]


def format_points(points: List[List[float]]) -> str:
    return "; ".join(f"{x:.3f},{y:.3f}" for x, y in points)


def parse_points(text: str) -> List[List[float]]:
    """Parse 'x,y; x,y; ...' (fractions of the frame, 0-1). Raises ValueError when malformed."""
    points = []
    for chunk in text.replace("\n", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = chunk.split(",")
        if len(parts) != 2:
            raise ValueError(f"'{chunk}' is not an x,y pair")
        x, y = float(parts[0]), float(parts[1])
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("coordinates must be between 0 and 1")
        points.append([x, y])
    return points


# ----------------------------------------------------------------------
# Zone editor
# ----------------------------------------------------------------------

class _ZoneCanvas(QLabel):
    changed = pyqtSignal()

    def __init__(self, pixmap: QPixmap, zone_type: str, points: List[List[float]], parent=None):
        super().__init__(parent)
        self._pixmap = pixmap
        self.zone_type = zone_type
        self.points: List[List[float]] = [list(p) for p in points]
        self.setFixedSize(pixmap.size())
        self.setCursor(Qt.CursorShape.CrossCursor)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = min(1.0, max(0.0, event.position().x() / self.width()))
        y = min(1.0, max(0.0, event.position().y() / self.height()))
        if self.zone_type == "line" and len(self.points) >= 2:
            self.points = []                         # a third click starts a new line
        self.points.append([round(x, 4), round(y, 4)])
        self.changed.emit()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        pts = [QPointF(x * w, y * h) for x, y in self.points]
        painter.setPen(QPen(QColor("#ffeb3b"), 3))
        if self.zone_type == "line":
            if len(pts) == 2:
                painter.drawLine(pts[0], pts[1])
                # Mark the "forward" side: to the right of A -> B.
                dx, dy = pts[1].x() - pts[0].x(), pts[1].y() - pts[0].y()
                length = max(1.0, (dx * dx + dy * dy) ** 0.5)
                mid = QPointF((pts[0].x() + pts[1].x()) / 2, (pts[0].y() + pts[1].y()) / 2)
                tip = QPointF(mid.x() - dy / length * 40, mid.y() + dx / length * 40)
                painter.setPen(QPen(QColor("#4caf50"), 3))
                painter.drawLine(mid, tip)
                painter.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                painter.drawText(tip + QPointF(6, 4), "forward")
        elif len(pts) >= 2:
            painter.setBrush(QColor(255, 235, 59, 50))
            painter.drawPolygon(QPolygonF(pts))
        painter.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        for i, pt in enumerate(pts):
            painter.setPen(QPen(QColor("#000000"), 1))
            painter.setBrush(QColor("#ffeb3b"))
            painter.drawEllipse(pt, 5, 5)
            painter.setPen(QColor("#ffffff"))
            label = "AB"[i] if self.zone_type == "line" and i < 2 else str(i + 1)
            painter.drawText(pt + QPointF(8, -8), label)
        painter.end()


class ZoneEditorDialog(QDialog):
    """Click on a camera snapshot to place a crossing line (2 points) or a zone (3+ points)."""

    def __init__(self, frame: np.ndarray, zone_type: str, points: List[List[float]], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Draw entry / exit " + ("line" if zone_type == "line" else "zone"))
        self.setModal(True)
        layout = QVBoxLayout(self)
        hint = ("Click point A, then point B. Vehicles crossing the yellow line raise the event. "
                "The green marker shows the 'forward' side." if zone_type == "line"
                else "Click at least three corners. Vehicles moving into the shaded area raise the event.")
        layout.addWidget(QLabel(hint))

        fh, fw = frame.shape[:2]
        scale = min(900.0 / fw, 520.0 / fh, 1.0)
        shown = cv2.resize(frame, (max(1, int(fw * scale)), max(1, int(fh * scale))),
                           interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(shown, cv2.COLOR_BGR2RGB)
        image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.shape[1] * 3,
                       QImage.Format.Format_RGB888).copy()
        self.canvas = _ZoneCanvas(QPixmap.fromImage(image), zone_type, points)
        layout.addWidget(self.canvas, alignment=Qt.AlignmentFlag.AlignCenter)

        row = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.clicked.connect(self._clear)
        row.addWidget(clear)
        row.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        layout.addLayout(row)

    def _clear(self):
        self.canvas.points = []
        self.canvas.update()

    def _accept(self):
        needed = 2 if self.canvas.zone_type == "line" else 3
        if len(self.canvas.points) < needed:
            QMessageBox.warning(self, "Zone", f"Please place at least {needed} points.")
            return
        self.accept()

    @property
    def points(self) -> List[List[float]]:
        return self.canvas.points


# ----------------------------------------------------------------------
# Edit one camera
# ----------------------------------------------------------------------

class CameraEditDialog(QDialog):
    def __init__(self, registry: CameraRegistry, camera: Optional[CameraConfig] = None,
                 engine=None, default_interval_ms: int = 250, default_tile: Optional[int] = None,
                 parent=None):
        super().__init__(parent)
        self.registry = registry
        self.engine = engine
        self.camera = camera
        self.result_camera: Optional[CameraConfig] = None
        self._new_password: Optional[str] = None
        self.setWindowTitle("Edit Camera" if camera else "Add Camera")
        self.setMinimumWidth(560)
        self.setModal(True)
        self._build_ui()
        self._load(camera, default_interval_ms, default_tile)

    def _build_ui(self):
        root = QVBoxLayout(self)

        general = QGroupBox("Camera")
        form = QFormLayout(general)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Gate 1, Main Entrance, Parking Area")
        form.addRow("Name *:", self.name_edit)

        source_row = QHBoxLayout()
        self.source_edit = QLineEdit()
        self.source_edit.setPlaceholderText("0   |   rtsp://user@192.168.1.10:554/stream   |   C:\\video.mp4")
        browse = QPushButton("Browse...")
        browse.setToolTip("Choose a video file")
        browse.clicked.connect(self._browse)
        source_row.addWidget(self.source_edit)
        source_row.addWidget(browse)
        form.addRow("Source *:", source_row)

        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Stream password:", self.password_edit)

        self.location_edit = QLineEdit()
        self.location_edit.setPlaceholderText("Optional physical location or description")
        form.addRow("Location:", self.location_edit)

        self.role_combo = QComboBox()
        for role in ROLES:
            self.role_combo.addItem(ROLE_LABELS[role], role)
        self.role_combo.currentIndexChanged.connect(self._update_zone_hint)
        form.addRow("Role:", self.role_combo)

        self.enabled_check = QCheckBox("Camera enabled")
        form.addRow("", self.enabled_check)
        self.id_label = QLabel("")
        theme.set_tone(self.id_label, "muted")
        self.id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow("Camera ID:", self.id_label)
        root.addWidget(general)

        zone = QGroupBox("Entry / exit detection zone (optional)")
        zform = QFormLayout(zone)
        self.zone_type_combo = QComboBox()
        self.zone_type_combo.addItem("None", "")
        self.zone_type_combo.addItem("Crossing line (2 points)", "line")
        self.zone_type_combo.addItem("Zone polygon (3+ points)", "polygon")
        self.zone_type_combo.currentIndexChanged.connect(self._update_zone_hint)
        zform.addRow("Type:", self.zone_type_combo)

        points_row = QHBoxLayout()
        self.zone_points_edit = QLineEdit()
        self.zone_points_edit.setPlaceholderText("x,y; x,y   as fractions of the picture, e.g. 0.10,0.60; 0.90,0.60")
        self.draw_button = QPushButton("Draw on snapshot...")
        self.draw_button.clicked.connect(self._draw_zone)
        points_row.addWidget(self.zone_points_edit)
        points_row.addWidget(self.draw_button)
        zform.addRow("Points:", points_row)

        self.direction_combo = QComboBox()
        for value, label in _DIRECTIONS:
            self.direction_combo.addItem(label, value)
        zform.addRow("Direction:", self.direction_combo)
        self.zone_hint = QLabel("")
        self.zone_hint.setWordWrap(True)
        theme.set_tone(self.zone_hint, "muted")
        zform.addRow("", self.zone_hint)
        root.addWidget(zone)

        processing = QGroupBox("Processing")
        pform = QFormLayout(processing)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(50, 60000)
        self.interval_spin.setSingleStep(50)
        self.interval_spin.setSuffix(" ms")
        self.interval_spin.setToolTip("Minimum time between AI passes on this camera. "
                                      "Larger values free AI capacity for other cameras.")
        pform.addRow("AI interval:", self.interval_spin)
        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 60)
        self.fps_spin.setSuffix(" fps")
        pform.addRow("Capture / preview limit:", self.fps_spin)
        self.ocr_check = QCheckBox("Read number plates on this camera")
        pform.addRow("", self.ocr_check)
        self.overlay_check = QCheckBox("Show detection boxes on the tile")
        pform.addRow("", self.overlay_check)
        self.tile_spin = QSpinBox()
        self.tile_spin.setRange(0, 999)
        self.tile_spin.setSpecialValueText("Automatic")
        self.tile_spin.setToolTip("Dashboard tile number (1 = top-left). Automatic uses the first free tile.")
        pform.addRow("Dashboard tile:", self.tile_spin)
        root.addWidget(processing)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def _load(self, cam: Optional[CameraConfig], default_interval_ms: int, default_tile: Optional[int]):
        if cam is None:
            self.enabled_check.setChecked(True)
            self.ocr_check.setChecked(True)
            self.overlay_check.setChecked(True)
            self.interval_spin.setValue(default_interval_ms)
            self.fps_spin.setValue(15)
            self.tile_spin.setValue(0 if default_tile is None else default_tile + 1)
            self.id_label.setText("(assigned when saved)")
            self.password_edit.setPlaceholderText("Optional - stored in the OS keychain, never in the settings file")
        else:
            self.name_edit.setText(cam.name)
            self.source_edit.setText(cam.source)
            self.location_edit.setText(cam.location)
            self.role_combo.setCurrentIndex(max(0, self.role_combo.findData(cam.role)))
            self.enabled_check.setChecked(cam.enabled)
            self.ocr_check.setChecked(cam.ocr_enabled)
            self.overlay_check.setChecked(cam.show_overlays)
            self.interval_spin.setValue(cam.inference_interval_ms)
            self.fps_spin.setValue(cam.fps_limit)
            self.tile_spin.setValue(0 if cam.tile_index is None else cam.tile_index + 1)
            self.id_label.setText(cam.camera_id)
            has_password = bool(self.registry.secrets.get(cam.camera_id))
            self.password_edit.setPlaceholderText("(unchanged - a password is stored)" if has_password
                                                  else "Optional - stored in the OS keychain")
            if cam.zone:
                self.zone_type_combo.setCurrentIndex(max(0, self.zone_type_combo.findData(cam.zone["type"])))
                self.zone_points_edit.setText(format_points(cam.zone["points"]))
                self.direction_combo.setCurrentIndex(
                    max(0, self.direction_combo.findData(cam.zone.get("direction", "any"))))
        self._update_zone_hint()

    def _update_zone_hint(self):
        zone_type = self.zone_type_combo.currentData()
        role = self.role_combo.currentData()
        has_zone = bool(zone_type)
        self.zone_points_edit.setEnabled(has_zone)
        self.draw_button.setEnabled(has_zone)
        self.direction_combo.setEnabled(zone_type == "line")
        if not has_zone:
            if role in ("entry", "exit"):
                text = (f"No zone: every tracked vehicle on this camera is logged as a low-confidence "
                        f"{role} (based on the camera role only). Draw a line for reliable events.")
            elif role == "gate":
                text = "A gate camera needs a crossing line to tell entries from exits."
            else:
                text = "No zone: this camera records observations only, never entry or exit events."
        elif zone_type == "line":
            text = {"entry": "A vehicle crossing the line is logged as an entry.",
                    "exit": "A vehicle crossing the line is logged as an exit.",
                    "gate": "Crossing forward is an entry, crossing back is an exit "
                            "(choose Reverse to swap them)."}.get(role, "A vehicle crossing the line is logged as a zone crossing.")
        else:
            text = "A vehicle moving from outside the zone to inside it raises the event."
        self.zone_hint.setText(text)

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Video File", "",
                                              "Video Files (*.mp4 *.avi *.mov *.mkv);;All Files (*)")
        if path:
            self.source_edit.setText(path)

    def _draw_zone(self):
        frame = None
        if self.engine is not None and self.camera is not None:
            frame = self.engine.get_frame(self.camera.camera_id)[0]
        if frame is None:
            QMessageBox.information(
                self, "Draw zone",
                "No live picture is available for this camera yet.\n\n"
                "Save the camera, wait until it is online, then edit it again to draw the zone - "
                "or type the points as fractions of the picture (0 to 1).")
            return
        try:
            points = parse_points(self.zone_points_edit.text())
        except ValueError:
            points = []
        dialog = ZoneEditorDialog(frame, self.zone_type_combo.currentData(), points, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.zone_points_edit.setText(format_points(dialog.points))

    def _collect_zone(self) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        zone_type = self.zone_type_combo.currentData()
        if not zone_type:
            return None, None
        try:
            points = parse_points(self.zone_points_edit.text())
        except ValueError as e:
            return None, f"Zone points are not valid: {e}"
        zone = validate_zone({"type": zone_type, "points": points,
                              "direction": self.direction_combo.currentData()})
        if zone is None:
            needed = "exactly 2 points" if zone_type == "line" else "at least 3 points"
            return None, f"A {zone_type} needs {needed}."
        return zone, None

    def _on_save(self):
        name = self.name_edit.text().strip()
        source = self.source_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Camera", "Please give the camera a name.")
            return
        if not source:
            QMessageBox.warning(self, "Camera", "Please enter a camera source (index, URL or file).")
            return
        duplicate = next((c for c in self.registry.list() if c.name.lower() == name.lower()
                          and (self.camera is None or c.camera_id != self.camera.camera_id)), None)
        if duplicate is not None:
            QMessageBox.warning(self, "Camera", f"Another camera is already called '{duplicate.name}'. "
                                                "Names appear in the event log and history, so they must be unique.")
            return
        zone, error = self._collect_zone()
        if error:
            QMessageBox.warning(self, "Zone", error)
            return

        tile = self.tile_spin.value()
        values = dict(name=name, source=source, location=self.location_edit.text().strip(),
                      role=self.role_combo.currentData(), enabled=self.enabled_check.isChecked(),
                      zone=zone, inference_interval_ms=self.interval_spin.value(),
                      fps_limit=self.fps_spin.value(), ocr_enabled=self.ocr_check.isChecked(),
                      show_overlays=self.overlay_check.isChecked(),
                      tile_index=None if tile == 0 else tile - 1)
        password = self.password_edit.text()
        try:
            if self.camera is None:
                cam = self.registry.add(CameraConfig(**values))
            else:
                # Build a fresh object so the live configuration only changes once saving succeeds.
                cam = self.registry.update(CameraConfig(camera_id=self.camera.camera_id,
                                                        created_at=self.camera.created_at, **values))
            if password and is_url(cam.source):
                self.registry.set_password(cam.camera_id, password)
            if cam.tile_index is not None:
                self.registry.assign_tile(cam.camera_id, cam.tile_index)
        except Exception as e:
            logger.error(f"Could not save camera: {e}")
            QMessageBox.critical(self, "Camera", f"Could not save the camera:\n{e}")
            return
        self.result_camera = cam
        self.accept()


# ----------------------------------------------------------------------
# Camera list
# ----------------------------------------------------------------------

class CameraManagerDialog(QDialog):
    cameras_changed = pyqtSignal()

    def __init__(self, registry: CameraRegistry, engine=None, settings: Optional[Dict[str, Any]] = None,
                 parent=None):
        super().__init__(parent)
        self.registry = registry
        self.engine = engine
        self.settings = settings or {}
        self.setWindowTitle("Cameras")
        self.setMinimumSize(860, 460)
        self._build_ui()
        self.reload()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh_status)
        self._timer.start(1000)

    def _build_ui(self):
        root = QVBoxLayout(self)
        self.table = QTableWidget()
        self.table.setColumnCount(7)
        theme.style_table(self.table)
        self.table.setHorizontalHeaderLabels(["Name", "Role", "Source", "Location", "Status",
                                              "AI interval", "Zone"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        for col in (0, 1, 4, 5, 6):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(lambda _i: self.edit_selected())
        self.table.itemSelectionChanged.connect(self._update_buttons)
        root.addWidget(self.table)

        row = QHBoxLayout()
        self.detect_button = QPushButton("Auto-Detect...")
        self.detect_button.setIcon(icons.icon("search", theme.ACCENT, None))
        self.detect_button.setToolTip("Auto-detect connected cameras (Iriun Webcam, USB webcams) & assign to screens")
        self.detect_button.clicked.connect(self.open_auto_detect)
        self.add_button = QPushButton("Add Camera...")
        self.add_button.clicked.connect(lambda: self.add_camera())
        theme.set_variant(self.add_button, "primary")
        self.edit_button = QPushButton("Edit...")
        self.edit_button.clicked.connect(self.edit_selected)
        self.toggle_button = QPushButton("Disable")
        self.toggle_button.clicked.connect(self.toggle_selected)
        self.remove_button = QPushButton("Remove")
        self.remove_button.clicked.connect(self.remove_selected)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        for button in (self.detect_button, self.add_button, self.edit_button, self.toggle_button, self.remove_button):
            row.addWidget(button)
        row.addStretch()
        row.addWidget(close)
        root.addLayout(row)

        self.hint_label = QLabel("")
        self.hint_label.setWordWrap(True)
        theme.set_tone(self.hint_label, "muted")
        root.addWidget(self.hint_label)

    # -- data -----------------------------------------------------------

    def _selected(self) -> Optional[CameraConfig]:
        row = self.table.currentRow()
        if row < 0:
            return None
        item = self.table.item(row, 0)
        return self.registry.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def reload(self):
        selected = self._selected()
        cameras = self.registry.list()
        self.table.setRowCount(len(cameras))
        for row, cam in enumerate(cameras):
            zone = "-"
            if cam.zone:
                zone = "Line" if cam.zone["type"] == "line" else "Polygon"
                if cam.zone.get("direction", "any") != "any":
                    zone += f" ({cam.zone['direction']})"
            values = [cam.name, ROLE_LABELS.get(cam.role, cam.role), cam.display_source, cam.location,
                      "", f"{cam.inference_interval_ms} ms", zone]
            for col, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, cam.camera_id)
                    item.setToolTip(f"Camera ID: {cam.camera_id}")
                if not cam.enabled:
                    item.setForeground(QColor(theme.TEXT_3))
                self.table.setItem(row, col, item)
            if selected and cam.camera_id == selected.camera_id:
                self.table.selectRow(row)
        if cameras and self.table.currentRow() < 0:
            self.table.selectRow(0)
        self._refresh_status()
        self._update_buttons()
        self._update_hint()

    def _refresh_status(self):
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 0)
            status_item = self.table.item(row, 4)
            if not name_item or not status_item:
                continue
            cam = self.registry.get(name_item.data(Qt.ItemDataRole.UserRole))
            if cam is None:
                continue
            if self.engine is not None:
                info = self.engine.camera_status(cam.camera_id)
            else:
                info = {"status": "stopped" if cam.enabled else "disabled", "message": ""}
            label, colour = _STATUS_STYLE.get(info["status"], (info["status"], theme.TEXT_3))
            if info["status"] == "online" and info.get("fps"):
                label += f"  {info['fps']:.0f} fps"
            status_item.setText(label)
            status_item.setForeground(QColor(colour))
            status_item.setToolTip(info.get("message") or "")

    def _update_buttons(self):
        cam = self._selected()
        for button in (self.edit_button, self.toggle_button, self.remove_button):
            button.setEnabled(cam is not None)
        self.toggle_button.setText("Enable" if cam is not None and not cam.enabled else "Disable")

    def _update_hint(self):
        enabled = len(self.registry.enabled())
        text = (f"{enabled} of {len(self.registry.list())} camera(s) enabled. "
                "All cameras share one AI detector: adding cameras lowers each camera's AI rate, "
                "not the live preview.")
        if self.engine is not None:
            stats = self.engine.get_stats()
            recommended = stats.get("recommended_max_cameras", 0)
            if recommended:
                hardware = f"{stats.get('cpu_count', 0)} CPU cores, {'GPU' if stats.get('has_gpu') else 'no GPU'}"
                text += f" Rough estimate for this computer ({hardware}): about {recommended} streams."
                if enabled > recommended:
                    text += " More cameras are enabled than that - expect lower frame rates."
            if stats.get("memory_low"):
                text += " Free memory is low right now; close other applications before adding many cameras."
        self.hint_label.setText(text)

    def _apply(self):
        """Push registry changes to the running engine and tell the main window."""
        if self.engine is not None:
            try:
                self.engine.sync_cameras()
            except Exception as e:
                logger.error(f"Could not apply camera changes: {e}")
                QMessageBox.warning(self, "Cameras", f"The change was saved but could not be applied:\n{e}")
        self.reload()
        self.cameras_changed.emit()

    # -- actions --------------------------------------------------------

    def open_auto_detect(self):
        """Open auto-detect dialog to scan connected cameras and assign to screens."""
        from desktop.widgets.camera_detect_dialog import CameraDetectDialog
        dialog = CameraDetectDialog(self.registry, self.engine, self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply()

    def add_camera(self, default_tile: Optional[int] = None) -> Optional[CameraConfig]:
        dialog = CameraEditDialog(self.registry, None, self.engine,
                                  int(self.settings.get("multicam_default_interval_ms", 250)),
                                  default_tile, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply()
            return dialog.result_camera
        return None

    def edit_camera(self, camera_id: str) -> bool:
        cam = self.registry.get(camera_id)
        if cam is None:
            return False
        dialog = CameraEditDialog(self.registry, cam, self.engine, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply()
            return True
        return False

    def edit_selected(self):
        cam = self._selected()
        if cam is not None:
            self.edit_camera(cam.camera_id)

    def toggle_selected(self):
        cam = self._selected()
        if cam is not None:
            self.registry.set_enabled(cam.camera_id, not cam.enabled)
            self._apply()

    def remove_selected(self):
        cam = self._selected()
        if cam is None:
            return
        answer = QMessageBox.question(
            self, "Remove camera",
            f"Remove camera '{cam.name}'?\n\nIts recorded history and snapshots are kept.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.registry.remove(cam.camera_id)
            self._apply()

    def closeEvent(self, event):
        self._timer.stop()
        super().closeEvent(event)
