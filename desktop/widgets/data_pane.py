"""
Data Pane Widget

Displays a live table of recent vehicle detections with search and export capabilities.
"""

import logging
from datetime import datetime
from typing import Dict, Any, List, Optional
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, 
                             QTableWidgetItem, QHeaderView, QPushButton, QLineEdit, 
                             QLabel, QFileDialog, QMessageBox, QAbstractItemView)
from PyQt6.QtCore import QEvent, QSize, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QFont

from desktop import icons, theme

logger = logging.getLogger(__name__)

COLUMNS = ["Timestamp", "Plate", "Type", "Color", "Make/Model", "Conf.", "Camera"]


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
        "plate": detection.get('plate_number') or "",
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

        self._setup_ui()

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

    @pyqtSlot(dict)
    def append_detection(self, detection: Dict[str, Any]):
        """
        Add a new detection to the table.
        
        Args:
            detection: Detection record dictionary
        """
        try:
            # Add to internal cache
            self.detections.insert(0, detection)  # Insert at beginning (most recent first)
            
            # Trim cache if too large
            if len(self.detections) > self.max_rows:
                self.detections = self.detections[:self.max_rows]
            
            # Refresh the displayed table
            self._update_table_display()
            
            # Update status
            self.status_label.setText(f"Total detections: {len(self.detections)}")
            
            logger.debug(f"Added detection to table: {detection.get('plate_number', 'No plate')}")
            
        except Exception as e:
            logger.error(f"Error adding detection to table: {e}", exc_info=True)
    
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
            self.table.setRowCount(len(filtered_detections))

            # Populate table rows
            for row, detection in enumerate(filtered_detections):
                self._populate_table_row(row, detection)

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

            # Plate number
            plate_number = values["plate"]
            if plate_number:
                plate_item = QTableWidgetItem(str(plate_number))
                plate_item.setFont(theme.mono_font(bold=True))
            else:
                plate_item = QTableWidgetItem("No plate")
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