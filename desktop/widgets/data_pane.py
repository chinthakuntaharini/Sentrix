"""
Data Pane Widget

Displays a live table of recent vehicle detections with search and export capabilities.
"""

import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
import uuid
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, 
                             QTableWidgetItem, QHeaderView, QPushButton, QLineEdit, 
                             QLabel, QFileDialog, QMessageBox, QAbstractItemView,
                             QDialog, QFormLayout, QComboBox, QMenu)
from PyQt6.QtCore import QEvent, QSize, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QFont


from desktop import icons, theme

logger = logging.getLogger(__name__)

COLUMNS = ["Timestamp", "Plate", "Type", "Color", "Make/Model", "Conf.", "Camera"]

# A vehicle whose plate is still being read keeps one row that shows how far it got.
PROGRESS_LABELS = {"scanning": "Scanning", "extracting": "Extracting", "verifying": "Verifying"}
NO_PLATE_TEXT = "Plate not visible"       # final: the vehicle left without a readable plate


def progress_label(detection: Dict[str, Any]) -> Optional[str]:
    return PROGRESS_LABELS.get(str(detection.get("result_status") or ""))


def detection_display_values(detection: Dict[str, Any]) -> Dict[str, Any]:
    """How one detection record is shown: shared by the table and the detail panel."""
    timestamp_str = detection.get('timestamp', '')
    if timestamp_str:
        try:
            dt = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
            timestamp_display = dt.strftime('%Y-%m-%d %H:%M:%S')
        except Exception:
            timestamp_display = timestamp_str[:19]  # Fallback
    else:
        timestamp_display = "Unknown"

    vehicle_type = detection.get('vehicle_type') or 'Unknown'
    color = detection.get('color')
    make_model = f"{detection.get('make', '') or ''} {detection.get('model', '') or ''}".strip() or "Unknown"
    # Use the higher of the plate and vehicle confidence
    confidence = max(detection.get('plate_confidence', 0) or 0, detection.get('vehicle_confidence', 0) or 0)
    return {
        "timestamp": timestamp_display,
        "progress": progress_label(detection),
        "plate": detection.get('plate_number') or detection.get('plate_candidate') or "",
        "type": str(vehicle_type).capitalize(),
        "color": color.capitalize() if color else 'Unknown',
        "make_model": make_model,
        "confidence": confidence,
        "confidence_text": f"{confidence:.2f}" if confidence > 0 else "--",
        "camera": str(detection.get('camera_source') or ''),
    }


class DataPane(QWidget):
    """
    Widget for displaying and managing detection data in a table format.
    """

    detection_selected = pyqtSignal(object)      # the selected detection record, or None

    def __init__(self, db_manager=None, confidence_threshold: float = 0.5, parent=None):
        super().__init__(parent)

        self.db_manager = db_manager
        self.detections = []
        self.max_rows = 500
        self.current_filter = ""
        self.confidence_threshold = confidence_threshold
        self._row_records: Dict[int, Dict[str, Any]] = {}   # row key -> record (rows move when sorted)
        self._dots = 0

        self._setup_ui()
        self._progress_timer = QTimer(self)
        self._progress_timer.timeout.connect(self._animate_progress)
        self._progress_timer.start(450)

    def set_confidence_threshold(self, threshold: float):
        """Update the threshold used for yellow-row highlighting."""
        self.confidence_threshold = float(threshold)
        self._update_table_display()
    
    def _setup_ui(self):
        """Set up the data pane UI."""
        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(10)
        self.setLayout(layout)

        # One header row: the plate filter and the export action (the tab names the pane)
        header_layout = QHBoxLayout()
        header_layout.setSpacing(10)

        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Filter by plate number...")
        self.filter_input.setToolTip("Show only detections whose number plate contains this text")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.addAction(icons.icon("search", theme.TEXT_2, None, 16),
                                    QLineEdit.ActionPosition.LeadingPosition)
        self.filter_input.setMinimumWidth(140)
        self.filter_input.setFixedHeight(36)
        self.filter_input.textChanged.connect(self.filter_by_plate)
        header_layout.addWidget(self.filter_input, 1)

        self.export_button = QPushButton("Export CSV")
        self.export_button.setIcon(icons.icon("download", theme.TEXT, None))
        self.export_button.setIconSize(QSize(18, 18))
        self.export_button.setFixedHeight(36)
        self.export_button.clicked.connect(self._export_csv)
        self.export_button.setToolTip("Export all detection data to CSV file")
        header_layout.addWidget(self.export_button)

        self.add_button = QPushButton("Add Record")
        self.add_button.setIcon(icons.icon("plus", theme.PRIMARY, None))
        self.add_button.setIconSize(QSize(18, 18))
        self.add_button.setFixedHeight(36)
        self.add_button.clicked.connect(self._add_detection_dialog)
        self.add_button.setToolTip("Add a vehicle record (Passcode: 9933 required)")
        theme.set_variant(self.add_button, "primary")
        header_layout.addWidget(self.add_button)

        self.delete_button = QPushButton("Delete Record")
        self.delete_button.setIcon(icons.icon("trash", theme.DANGER, None))
        self.delete_button.setIconSize(QSize(18, 18))
        self.delete_button.setFixedHeight(36)
        self.delete_button.clicked.connect(self._delete_detection_dialog)
        self.delete_button.setToolTip("Delete selected vehicle record (Passcode: 9933 required)")
        header_layout.addWidget(self.delete_button)

        layout.addLayout(header_layout)

        # Main data table
        self.table = QTableWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeaderItem(5).setToolTip("Confidence")

        # Configure table properties
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSortingEnabled(True)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._show_context_menu)
        theme.style_table(self.table)
        self.table.horizontalHeader().setMinimumSectionSize(48)


        # Configure column widths
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)  # Timestamp
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)  # Plate
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)  # Type
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)  # Color
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)           # Make/Model shares spare room
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)  # Confidence
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)           # Camera takes the spare room

        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, 1)

        # Quiet empty state drawn over the (empty) table body; headers stay visible
        self._empty = QWidget(self.table.viewport())
        self._empty.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        empty_layout = QVBoxLayout(self._empty)
        empty_layout.setSpacing(6)
        empty_layout.addStretch(1)
        empty_icon = QLabel()
        empty_icon.setPixmap(icons.pixmap("car", theme.TEXT_3, 44))
        empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_icon)
        empty_layout.addSpacing(6)
        self._empty_title = QLabel("No detections yet")
        self._empty_title.setProperty("role", "empty-title")
        self._empty_text = QLabel("Detected vehicles will appear here\nin real time")
        self._empty_text.setProperty("role", "empty-text")
        for label in (self._empty_title, self._empty_text):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setWordWrap(True)
            empty_layout.addWidget(label)
        empty_layout.addStretch(1)
        self.table.viewport().installEventFilter(self)
        self._update_empty_state()

        # Status line
        self.status_label = QLabel("Ready - No detections yet")
        self.status_label.setProperty("tone", "muted")
        layout.addWidget(self.status_label)

        logger.debug("Data pane UI initialized")

    def eventFilter(self, watched, event):
        if watched is self.table.viewport() and event.type() == QEvent.Type.Resize:
            self._empty.setGeometry(self.table.viewport().rect())
        return super().eventFilter(watched, event)

    def _update_empty_state(self):
        empty = self.table.rowCount() == 0
        if empty:
            if self.current_filter and self.detections:
                self._empty_title.setText("No matching detections")
                self._empty_text.setText(f"No plate contains “{self.filter_input.text().strip()}”")
            else:
                self._empty_title.setText("No detections yet")
                self._empty_text.setText("Detected vehicles will appear here\nin real time")
            self._empty.setGeometry(self.table.viewport().rect())
        self._empty.setVisible(empty)

    # -- selection -------------------------------------------------------

    def selected_detection(self) -> Optional[Dict[str, Any]]:
        """The record behind the selected row (None when nothing is selected)."""
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows:
            return None
        item = self.table.item(rows[0].row(), 0)
        return self._row_records.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _on_selection_changed(self):
        self.detection_selected.emit(self.selected_detection())

    def _progress_text(self, label: str) -> str:
        return label + "." * (1 + self._dots % 3)

    def _animate_progress(self):
        """Advance the dots of rows still being read (no full table refresh)."""
        self._dots += 1
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            record = self._row_records.get(item.data(Qt.ItemDataRole.UserRole)) if item else None
            label = progress_label(record) if record else None
            plate_item = self.table.item(row, 1)
            # Only animate dots if there is no plate number yet
            if label and plate_item is not None and not (record and (record.get("plate_number") or record.get("plate_candidate"))):
                plate_item.setText(self._progress_text(label))

    def remove_detection(self, detection_id: Optional[str]):
        """Drop a row (a vehicle that turned out to be part of another row's vehicle)."""
        if not detection_id:
            return
        before = len(self.detections)
        self.detections = [d for d in self.detections if d.get("detection_id") != detection_id]
        if len(self.detections) != before:
            self._update_table_display()
            self.status_label.setText(f"Total detections: {len(self.detections)}")

    @pyqtSlot(dict)
    def append_detection(self, detection: Dict[str, Any]):
        """
        Add a detection to the table - one row per vehicle.

        A record whose detection_id is already in the table replaces that row in
        place (the engine re-sends a vehicle only when a later view settles its plate).

        Args:
            detection: Detection record dictionary
        """
        try:
            det_id = detection.get("detection_id")
            existing = next((i for i, d in enumerate(self.detections)
                             if det_id and d.get("detection_id") == det_id), None)
            # Only the affected row is touched. Rebuilding the whole table for every vehicle
            # and every progress update kept the GUI thread busy for longer the fuller the
            # table got, and the video and detection stalled with it.
            if existing is not None:
                # Same dict object, so a selected row stays selected.
                record = self.detections[existing]
                record.clear()
                record.update(detection)
                if not self._refresh_row(record):
                    self._update_table_display()
            else:
                self.detections.insert(0, detection)  # Insert at beginning (most recent first)
                dropped = self.detections[self.max_rows:]      # trim cache if too large
                del self.detections[self.max_rows:]
                if not self._insert_row(detection, dropped):
                    self._update_table_display()

            # Update status
            self.status_label.setText(f"Total detections: {len(self.detections)}")
            
            logger.debug(f"Added detection to table: {detection.get('plate_number', 'No plate')}")
            
        except Exception as e:
            logger.error(f"Error adding detection to table: {e}", exc_info=True)
    
    # -- single-row updates ----------------------------------------------

    def _row_of(self, record: Dict[str, Any]) -> int:
        """The table row showing `record` (-1 when it is not shown)."""
        key = id(record)
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == key:
                return row
        return -1

    def _edit_rows(self, change) -> None:
        """Run `change` with sorting paused (sorting while a row is filled moves it mid-way)."""
        self.table.blockSignals(True)
        sorting = self.table.isSortingEnabled()
        self.table.setSortingEnabled(False)
        # Content-sized columns are held while the cells change and measured once after.
        header = self.table.horizontalHeader()
        fitted = [c for c in range(self.table.columnCount())
                  if header.sectionResizeMode(c) == QHeaderView.ResizeMode.ResizeToContents]
        for column in fitted:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        try:
            change()
        finally:
            for column in fitted:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
            self.table.setSortingEnabled(sorting)
            self.table.blockSignals(False)

    def _refresh_row(self, record: Dict[str, Any]) -> bool:
        """Redraw one record's row in place. False when the table has to be rebuilt instead."""
        if self.current_filter:
            return False                    # the change may move the record in or out of the filter
        row = self._row_of(record)
        if row < 0:
            return False
        self._edit_rows(lambda: self._populate_table_row(row, record))
        return True

    def _insert_row(self, detection: Dict[str, Any], dropped: List[Dict[str, Any]]) -> bool:
        """Add the newest record's row and drop the rows of trimmed records. False: rebuild instead."""
        if self.current_filter:
            return False
        selected = self.selected_detection()

        def change() -> None:
            for old in dropped:
                row = self._row_of(old)
                if row >= 0:
                    self.table.removeRow(row)
                self._row_records.pop(id(old), None)
            self.table.insertRow(0)
            self._populate_table_row(0, detection)

        self._edit_rows(change)
        self._update_empty_state()
        if selected is not None and any(old is selected for old in dropped):
            self.detection_selected.emit(None)          # the selected record was trimmed away
        return True

    def _update_table_display(self):
        """Update the table display with filtered data."""
        try:
            # Filter detections based on current filter
            filtered_detections = self._get_filtered_detections()
            selected = self.selected_detection()

            # Refill with sorting paused (sorting while inserting scrambles rows), then re-sort
            # and keep the selection on the same record rather than the same row number.
            self.table.blockSignals(True)
            sorting = self.table.isSortingEnabled()
            self.table.setSortingEnabled(False)
            self.table.clearSelection()
            self._row_records = {}
            # Columns sized to their contents are re-measured on every cell that is set:
            # hold their widths while the rows are filled and measure once at the end.
            header = self.table.horizontalHeader()
            fitted = [c for c in range(self.table.columnCount())
                      if header.sectionResizeMode(c) == QHeaderView.ResizeMode.ResizeToContents]
            for column in fitted:
                header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            try:
                self.table.setRowCount(len(filtered_detections))

                # Populate table rows
                for row, detection in enumerate(filtered_detections):
                    self._populate_table_row(row, detection)
            finally:
                for column in fitted:
                    header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)

            self.table.setSortingEnabled(sorting)
            reselected = None
            if selected is not None:
                for row in range(self.table.rowCount()):
                    item = self.table.item(row, 0)
                    if item is not None and item.data(Qt.ItemDataRole.UserRole) == id(selected):
                        self.table.selectRow(row)
                        reselected = selected
                        break
            self.table.blockSignals(False)
            self._update_empty_state()
            if selected is not None and reselected is None:
                self.detection_selected.emit(None)      # the record left the view (filtered or trimmed)

        except Exception as e:
            self.table.blockSignals(False)
            logger.error(f"Error updating table display: {e}", exc_info=True)

    def _populate_table_row(self, row: int, detection: Dict[str, Any]):
        """Populate a single table row with detection data."""
        try:
            values = detection_display_values(detection)

            # Timestamp (also carries the record, so a selected row maps back to it after sorting)
            timestamp_item = QTableWidgetItem(values["timestamp"])
            timestamp_item.setData(Qt.ItemDataRole.UserRole, id(detection))
            self._row_records[id(detection)] = detection
            timestamp_item.setFlags(timestamp_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, timestamp_item)

            # Plate number - or how far reading it has got
            plate_number = values["plate"]
            if values["progress"] and not plate_number:
                plate_item = QTableWidgetItem(self._progress_text(values["progress"]))
                plate_item.setFont(QFont(plate_item.font().family(), plate_item.font().pointSize(), QFont.Weight.Normal, True))
                plate_item.setForeground(QColor(theme.ACCENT))
            elif plate_number:
                plate_item = QTableWidgetItem(str(plate_number))
                plate_item.setFont(theme.mono_font(bold=True))
                if values["progress"]:
                    plate_item.setForeground(QColor(theme.ACCENT))
            else:
                plate_item = QTableWidgetItem(NO_PLATE_TEXT)
                plate_item.setFont(QFont(plate_item.font().family(), plate_item.font().pointSize(), QFont.Weight.Normal, True))  # Italic
                plate_item.setForeground(QColor(theme.TEXT_3))
            
            plate_item.setFlags(plate_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, plate_item)
            
            # Vehicle type, colour, make/model
            for column, key in ((2, "type"), (3, "color"), (4, "make_model")):
                item = QTableWidgetItem(values[key])
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, column, item)

            # Confidence (the higher of plate and vehicle confidence)
            confidence = values["confidence"]
            confidence_item = QTableWidgetItem(values["confidence_text"])
            confidence_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            confidence_item.setFlags(confidence_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 5, confidence_item)

            # Camera (name of the camera the vehicle was seen on)
            camera_item = QTableWidgetItem(values["camera"])
            camera_item.setFlags(camera_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 6, camera_item)

            # Apply row styling based on detection properties
            self._apply_row_styling(row, detection, confidence)
            
        except Exception as e:
            logger.error(f"Error populating table row {row}: {e}", exc_info=True)
    
    def _apply_row_styling(self, row: int, detection: Dict[str, Any], confidence: float):
        """Apply color coding to table rows based on detection properties."""
        try:
            # Default background
            background_color = None
            
            # Check for watchlist hit
            if detection.get('watchlist_hit'):
                background_color = QColor(theme.ROW_DANGER)
            # Check for low confidence using configured threshold
            elif confidence > 0 and confidence < self.confidence_threshold:
                background_color = QColor(theme.ROW_WARNING)
            
            # Apply background color to all cells in the row
            if background_color:
                for col in range(self.table.columnCount()):
                    item = self.table.item(row, col)
                    if item:
                        item.setBackground(background_color)
            
        except Exception as e:
            logger.error(f"Error applying row styling: {e}")
    
    @pyqtSlot(str)
    def filter_by_plate(self, query: str):
        """
        Filter table rows by plate number.
        
        Args:
            query: Search query for plate number
        """
        try:
            self.current_filter = query.strip().lower()
            self._update_table_display()
            
            filtered_count = len(self._get_filtered_detections())
            if self.current_filter:
                self.status_label.setText(f"Showing {filtered_count} of {len(self.detections)} detections (filtered)")
            else:
                self.status_label.setText(f"Total detections: {len(self.detections)}")
            
            logger.debug(f"Applied plate filter: '{query}' -> {filtered_count} results")
            
        except Exception as e:
            logger.error(f"Error filtering by plate: {e}", exc_info=True)
    
    def _get_filtered_detections(self) -> List[Dict[str, Any]]:
        """Get detections filtered by current search query."""
        if not self.current_filter:
            return self.detections
        
        filtered = []
        for detection in self.detections:
            plate = detection.get('plate_number', '')
            if plate and self.current_filter in plate.lower():
                filtered.append(detection)
        
        return filtered
    
    def _export_csv(self):
        """Export detection data to CSV file."""
        try:
            if not self.db_manager:
                QMessageBox.warning(self, "Export Error", "Database manager not available for export")
                return
            
            # Open file dialog
            file_path, _ = QFileDialog.getSaveFileName(
                self,
                "Export Detections to CSV",
                f"sentrix_detections_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
                "CSV Files (*.csv);;All Files (*)"
            )
            
            if not file_path:
                return  # User cancelled
            
            # Call database manager export function
            success = self.db_manager.export_csv(file_path)
            
            if success:
                QMessageBox.information(
                    self, 
                    "Export Successful", 
                    f"Detection data exported successfully to:\n{file_path}"
                )
                logger.info(f"CSV export successful: {file_path}")
            else:
                QMessageBox.critical(
                    self,
                    "Export Error", 
                    "Failed to export detection data. Please check the logs for details."
                )
                logger.error(f"CSV export failed: {file_path}")
            
        except Exception as e:
            logger.error(f"Error during CSV export: {e}", exc_info=True)
            QMessageBox.critical(
                self,
                "Export Error", 
                f"An error occurred during export:\n{str(e)}"
            )
    
    def clear(self):
        """Clear all detection data from the table."""
        try:
            self.detections.clear()
            self.table.setRowCount(0)
            self._update_empty_state()
            self.status_label.setText("Ready - No detections yet")
            self.filter_input.clear()
            
            logger.info("Data pane cleared")
            
        except Exception as e:
            logger.error(f"Error clearing data pane: {e}", exc_info=True)

    def _show_context_menu(self, pos):
        """Show context menu on table item."""
        item = self.table.itemAt(pos)
        if not item:
            return
        menu = QMenu(self)
        del_action = menu.addAction(icons.icon("trash", theme.DANGER), "Delete Record (Passcode 9933)")
        del_action.triggered.connect(self._delete_detection_dialog)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _add_detection_dialog(self):
        """Dialog to manually add a vehicle detection record with passcode 9933 verification."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Add Vehicle Record")
        dialog.setMinimumWidth(380)
        dialog.setModal(True)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(12)

        info_lbl = QLabel("Enter record details. Security passcode 9933 is required to save.")
        info_lbl.setProperty("tone", "muted")
        layout.addWidget(info_lbl)

        form = QFormLayout()
        form.setSpacing(10)

        passcode_edit = QLineEdit()
        passcode_edit.setEchoMode(QLineEdit.EchoMode.Password)
        passcode_edit.setPlaceholderText("Enter passcode (9933)")
        form.addRow("Passcode *:", passcode_edit)

        plate_edit = QLineEdit()
        plate_edit.setPlaceholderText("e.g. TS09AB1234")
        form.addRow("Number Plate *:", plate_edit)

        type_combo = QComboBox()
        type_combo.addItems(["Car", "Truck", "Bus", "Motorcycle"])
        form.addRow("Vehicle Type:", type_combo)

        color_edit = QLineEdit()
        color_edit.setPlaceholderText("e.g. White, Black, Silver, Red")
        form.addRow("Color:", color_edit)

        make_model_edit = QLineEdit()
        make_model_edit.setPlaceholderText("e.g. Toyota Innova")
        form.addRow("Make / Model:", make_model_edit)

        camera_edit = QLineEdit()
        camera_edit.setText("Manual Entry")
        form.addRow("Camera Source:", camera_edit)

        layout.addLayout(form)

        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(dialog.reject)
        save_btn = QPushButton("Add Record")
        save_btn.setDefault(True)
        theme.set_variant(save_btn, "primary")

        def on_save():
            code = passcode_edit.text().strip()
            if code != "9933":
                QMessageBox.warning(dialog, "Access Denied", "Incorrect passcode! Must enter 9933.")
                passcode_edit.setFocus()
                return

            plate = plate_edit.text().strip().upper()
            if not plate:
                QMessageBox.warning(dialog, "Validation Error", "Please enter a valid number plate.")
                plate_edit.setFocus()
                return

            from datetime import datetime, timezone
            now_iso = datetime.now(timezone.utc).isoformat()

            make_model = make_model_edit.text().strip()
            parts = make_model.split(None, 1)
            make = parts[0] if parts else ""
            model = parts[1] if len(parts) > 1 else ""

            rec = {
                "detection_id": str(uuid.uuid4()),
                "plate_number": plate,
                "vehicle_type": type_combo.currentText().lower(),
                "color": color_edit.text().strip() or "Unknown",
                "make": make,
                "model": model,
                "camera_source": camera_edit.text().strip() or "Manual Entry",
                "plate_confidence": 0.95,
                "vehicle_confidence": 0.90,
                "timestamp": now_iso,
                "synced": "true" if (self.db_manager and self.db_manager.is_online()) else "false"
            }

            if self.db_manager:
                try:
                    self.db_manager.save_detection(rec)
                except Exception as e:
                    logger.error(f"Failed to save detection in DB: {e}")

            self.append_detection(rec)
            dialog.accept()
            QMessageBox.information(self, "Success", f"Vehicle record for {plate} added successfully.")

        save_btn.clicked.connect(on_save)
        button_layout.addWidget(cancel_btn)
        button_layout.addWidget(save_btn)
        layout.addLayout(button_layout)

        dialog.exec()

    def _delete_detection_dialog(self):
        """Dialog to delete the selected vehicle detection with passcode 9933 verification."""
        selected = self.selected_detection()
        if not selected:
            QMessageBox.information(self, "Select Record", "Please select a detection row from the table first to delete.")
            return

        plate = selected.get("plate_number") or "No plate"
        ts = selected.get("timestamp") or ""
        det_id = selected.get("detection_id") or ""

        dialog = QDialog(self)
        dialog.setWindowTitle("Delete Vehicle Record")
        dialog.setMinimumWidth(380)
        dialog.setModal(True)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(12)

        confirm_lbl = QLabel(f"Are you sure you want to delete this record?\n\nPlate: {plate}\nTime: {ts}")
        confirm_lbl.setWordWrap(True)
        layout.addWidget(confirm_lbl)

        warn_lbl = QLabel("Passcode 9933 is required to delete this record.")
        warn_lbl.setProperty("tone", "muted")
        layout.addWidget(warn_lbl)

        form = QFormLayout()
        passcode_edit = QLineEdit()
        passcode_edit.setEchoMode(QLineEdit.EchoMode.Password)
        passcode_edit.setPlaceholderText("Enter passcode (9933)")
        form.addRow("Passcode *:", passcode_edit)
        layout.addLayout(form)

        button_layout = QHBoxLayout()
        button_layout.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(dialog.reject)
        del_btn = QPushButton("Delete Record")
        theme.set_variant(del_btn, "danger")

        def on_delete():
            code = passcode_edit.text().strip()
            if code != "9933":
                QMessageBox.warning(dialog, "Access Denied", "Incorrect passcode! Must enter 9933.")
                passcode_edit.setFocus()
                return

            if self.db_manager:
                try:
                    self.db_manager.delete_detection(det_id, ts)
                except Exception as e:
                    logger.error(f"Failed to delete detection from DB: {e}")

            # Remove from local list
            self.detections = [d for d in self.detections if d is not selected and d.get("detection_id") != det_id]
            self._update_table_display()
            self.detection_selected.emit(None)
            dialog.accept()
            QMessageBox.information(self, "Record Deleted", f"Vehicle record {plate} deleted successfully.")

        del_btn.clicked.connect(on_delete)
        button_layout.addWidget(cancel_btn)
        button_layout.addWidget(del_btn)
        layout.addLayout(button_layout)

        dialog.exec()