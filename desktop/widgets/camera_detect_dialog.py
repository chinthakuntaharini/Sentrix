"""
Auto-Detect Connected Cameras Dialog.

Scans for connected physical webcams and virtual video devices (Iriun Webcam,
USB webcams, integrated laptop cameras) and enables simultaneous multi-camera
monitoring and screen (tile) assignment.
"""

import logging
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget
)

from desktop import icons, theme
from multicam.camera_config import ROLE_LABELS, ROLES, CameraConfig, CameraRegistry
from multicam.camera_discovery import detect_connected_cameras, match_with_registry

logger = logging.getLogger(__name__)


class _ScanWorker(QThread):
    finished = pyqtSignal(list)

    def __init__(self, max_probe: int = 6):
        super().__init__()
        self.max_probe = max_probe

    def run(self):
        try:
            results = detect_connected_cameras(max_probe=self.max_probe)
            self.finished.emit(results)
        except Exception as e:
            logger.error(f"Error during camera scan: {e}")
            self.finished.emit([])


class CameraDetectDialog(QDialog):
    """Dialog for auto-detecting connected cameras and assigning them to screens."""
    cameras_changed = pyqtSignal()

    def __init__(self, registry: CameraRegistry, engine=None, settings: Optional[Dict[str, Any]] = None,
                 parent=None):
        super().__init__(parent)
        self.registry = registry
        self.engine = engine
        self.settings = settings or {}
        self.setWindowTitle("Auto-Detect Connected Cameras")
        self.setMinimumSize(880, 520)

        self._detected_items: List[Dict[str, Any]] = []
        self._row_widgets: List[Dict[str, Any]] = []
        self._scan_thread: Optional[_ScanWorker] = None

        self._build_ui()
        self.start_scan()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(14)

        # Header section
        header_card = QFrame()
        header_card.setProperty("role", "card")
        header_layout = QHBoxLayout(header_card)
        header_layout.setContentsMargins(16, 12, 16, 12)
        header_layout.setSpacing(14)

        cam_icon = QLabel()
        cam_icon.setPixmap(icons.pixmap("camera", theme.ACCENT, 32))
        header_layout.addWidget(cam_icon, 0, Qt.AlignmentFlag.AlignVCenter)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)
        title = QLabel("Auto-Detect Connected Cameras & Assign to Screens")
        title.setProperty("role", "title")
        title.setFont(QFont(theme.FONT_FAMILY, 12, QFont.Weight.Bold))
        subtitle = QLabel("Detects all active webcams (Iriun Webcam, USB webcams, integrated cameras) "
                          "so you can stream them concurrently on the multi-camera grid.")
        subtitle.setProperty("tone", "muted")
        info_col.addWidget(title)
        info_col.addWidget(subtitle)
        header_layout.addLayout(info_col, 1)

        # Action bar under header
        self.scan_button = QPushButton("Scan for Cameras")
        self.scan_button.setIcon(icons.icon("refresh", theme.TEXT, None, 16))
        self.scan_button.setFixedHeight(34)
        self.scan_button.clicked.connect(self.start_scan)
        header_layout.addWidget(self.scan_button, 0, Qt.AlignmentFlag.AlignVCenter)

        root.addWidget(header_card)

        # Controls & Options Bar
        opts_bar = QHBoxLayout()
        opts_bar.setSpacing(12)

        self.auto_assign_toggle = QCheckBox("Auto-assign detected cameras to screens in order (Screen 1, Screen 2...)")
        self.auto_assign_toggle.setChecked(True)
        self.auto_assign_toggle.toggled.connect(self._on_toggle_auto_assign)
        opts_bar.addWidget(self.auto_assign_toggle)

        opts_bar.addStretch(1)

        self.quick_assign_btn = QPushButton("Auto-Assign Screens")
        self.quick_assign_btn.setFixedHeight(30)
        self.quick_assign_btn.setToolTip("Sequentially map detected cameras to Screen 1, Screen 2, etc.")
        self.quick_assign_btn.clicked.connect(self.auto_assign_sequential)
        opts_bar.addWidget(self.quick_assign_btn)

        root.addLayout(opts_bar)

        # Table of detected cameras
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        theme.style_table(self.table)
        self.table.setHorizontalHeaderLabels([
            "Use", "Camera Name", "Source Index", "Detected Stream", "Assign to Screen", "Role"
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self.table, 1)

        # Status and help text
        self.status_label = QLabel("Scanning for cameras...")
        self.status_label.setProperty("tone", "muted")
        root.addWidget(self.status_label)

        # Action Buttons
        button_row = QHBoxLayout()
        button_row.setSpacing(10)

        self.apply_button = QPushButton("Apply & Start Cameras")
        theme.set_variant(self.apply_button, "primary")
        self.apply_button.setFixedHeight(36)
        self.apply_button.clicked.connect(self.apply_and_start)

        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setFixedHeight(36)
        self.cancel_button.clicked.connect(self.reject)

        button_row.addStretch(1)
        button_row.addWidget(self.cancel_button)
        button_row.addWidget(self.apply_button)
        root.addLayout(button_row)

    # ------------------------------------------------------------------
    # Scanning logic
    # ------------------------------------------------------------------

    def start_scan(self):
        """Initiate background hardware probe."""
        self.scan_button.setEnabled(False)
        self.scan_button.setText("Scanning...")
        self.status_label.setText("Probing DirectShow video devices and virtual webcams...")
        self.table.setRowCount(0)
        self._row_widgets = []

        self._scan_thread = _ScanWorker(max_probe=6)
        self._scan_thread.finished.connect(self._on_scan_finished)
        self._scan_thread.start()

    def _on_scan_finished(self, raw_results: List[Dict[str, Any]]):
        self.scan_button.setEnabled(True)
        self.scan_button.setText("Scan for Cameras")

        matched = match_with_registry(raw_results, self.registry)
        self._detected_items = matched
        self._populate_table()

        count = len(matched)
        if count == 0:
            self.status_label.setText(
                "No connected webcams found. If using Iriun Webcam, make sure the Iriun app is running on your phone and PC."
            )
            self.status_label.setProperty("tone", "warning")
            self.apply_button.setEnabled(False)
        else:
            self.status_label.setText(
                f"Found {count} connected camera device(s). Check the cameras you want to activate and choose their screen tiles."
            )
            self.status_label.setProperty("tone", "success")
            self.apply_button.setEnabled(True)

    def _populate_table(self):
        self.table.setRowCount(len(self._detected_items))
        self._row_widgets = []

        for row, item in enumerate(self._detected_items):
            # Column 0: Checkbox
            use_check = QCheckBox()
            use_check.setChecked(True)
            use_check_container = QWidget()
            ch_layout = QHBoxLayout(use_check_container)
            ch_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
            ch_layout.setContentsMargins(0, 0, 0, 0)
            ch_layout.addWidget(use_check)
            self.table.setCellWidget(row, 0, use_check_container)

            # Column 1: Editable Camera Name
            name_edit = QLineEdit(item.get("configured_name") or item["name"])
            name_edit.setFixedHeight(28)
            self.table.setCellWidget(row, 1, name_edit)

            # Column 2: Source Index
            src_item = QTableWidgetItem(f"Device {item['index']}")
            src_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 2, src_item)

            # Column 3: Detected Stream info
            res_text = f"{item['width']}×{item['height']}" if item['width'] and item['height'] else "Available"
            status_text = f"Online • {res_text}" if item.get("active") else f"Ready • {res_text}"
            stream_item = QTableWidgetItem(status_text)
            stream_item.setForeground(QColor(theme.SUCCESS if item.get("active") else theme.WARNING))
            stream_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 3, stream_item)

            # Column 4: Screen / Tile Assignment Dropdown
            screen_combo = QComboBox()
            screen_combo.setFixedHeight(28)
            screen_combo.addItem("Automatic (Next Free)", None)
            for s in range(1, 17):
                screen_combo.addItem(f"Screen {s} (Tile {s})", s - 1)
            screen_combo.addItem("Do not assign", -1)

            # Set current tile if already registered
            current_tile = item.get("tile_index")
            if current_tile is not None and 0 <= current_tile < 16:
                screen_combo.setCurrentIndex(current_tile + 1)
            elif self.auto_assign_toggle.isChecked():
                screen_combo.setCurrentIndex(row + 1)  # Screen 1, Screen 2...
            else:
                screen_combo.setCurrentIndex(0)
            self.table.setCellWidget(row, 4, screen_combo)

            # Column 5: Role Dropdown
            role_combo = QComboBox()
            role_combo.setFixedHeight(28)
            for role_code in ROLES:
                role_combo.addItem(ROLE_LABELS[role_code], role_code)
            current_role = item.get("role", "observation")
            idx = role_combo.findData(current_role)
            if idx >= 0:
                role_combo.setCurrentIndex(idx)
            self.table.setCellWidget(row, 5, role_combo)

            self._row_widgets.append({
                "item": item,
                "use_check": use_check,
                "name_edit": name_edit,
                "screen_combo": screen_combo,
                "role_combo": role_combo
            })

    def _on_toggle_auto_assign(self, checked: bool):
        if checked:
            self.auto_assign_sequential()

    def auto_assign_sequential(self):
        """Sequentially assign Screen 1, Screen 2, Screen 3... to checked devices."""
        screen_idx = 1
        for row_data in self._row_widgets:
            if row_data["use_check"].isChecked():
                combo = row_data["screen_combo"]
                if screen_idx < combo.count():
                    combo.setCurrentIndex(screen_idx)
                    screen_idx += 1

    # ------------------------------------------------------------------
    # Applying settings
    # ------------------------------------------------------------------

    def apply_and_start(self):
        """Save detected and selected cameras into registry and start streaming."""
        configured_count = 0
        assigned_tiles = set()

        for row_data in self._row_widgets:
            if not row_data["use_check"].isChecked():
                continue

            item = row_data["item"]
            name = row_data["name_edit"].text().strip() or item["name"]
            source = str(item["source"])
            role = row_data["role_combo"].currentData() or "observation"
            tile_choice = row_data["screen_combo"].currentData()

            # Resolve tile collision
            tile_index = tile_choice
            if tile_index is not None and tile_index >= 0:
                if tile_index in assigned_tiles:
                    tile_index = None  # fallback to auto
                else:
                    assigned_tiles.add(tile_index)

            # Check if camera exists in registry by source
            existing_cam = next((c for c in self.registry.list() if str(c.source).strip() == source), None)

            if existing_cam is not None:
                # Update existing
                existing_cam.name = name
                existing_cam.enabled = True
                existing_cam.role = role
                if tile_index != -1:
                    existing_cam.tile_index = tile_index
                self.registry.update(existing_cam)
                if tile_index is not None and tile_index >= 0:
                    self.registry.assign_tile(existing_cam.camera_id, tile_index)
            else:
                # Add new
                new_cam = CameraConfig(
                    name=name,
                    source=source,
                    role=role,
                    enabled=True,
                    tile_index=tile_index if (tile_index is not None and tile_index >= 0) else None,
                    inference_interval_ms=int(self.settings.get("multicam_default_interval_ms", 250))
                )
                added = self.registry.add(new_cam)
                if tile_index is not None and tile_index >= 0:
                    self.registry.assign_tile(added.camera_id, tile_index)

            configured_count += 1

        if configured_count == 0:
            QMessageBox.information(self, "No Cameras Selected", "Please select at least one camera to enable.")
            return

        # Push updates to running engine
        if self.engine is not None:
            try:
                self.engine.sync_cameras()
                if not self.engine._is_running:
                    self.engine.start()
            except Exception as e:
                logger.error(f"Error syncing cameras after auto-detect: {e}")

        self.cameras_changed.emit()
        self.accept()
