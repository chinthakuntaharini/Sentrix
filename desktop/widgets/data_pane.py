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
from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtGui import QColor, QFont

logger = logging.getLogger(__name__)

class DataPane(QWidget):
    """
    Widget for displaying and managing detection data in a table format.
    """
    
    def __init__(self, db_manager=None, confidence_threshold: float = 0.5, parent=None):
        super().__init__(parent)

        self.db_manager = db_manager
        self.detections = []
        self.max_rows = 500
        self.current_filter = ""
        self.confidence_threshold = confidence_threshold

        self._setup_ui()

    def set_confidence_threshold(self, threshold: float):
        """Update the threshold used for yellow-row highlighting."""
        self.confidence_threshold = float(threshold)
        self._update_table_display()
    
    def _setup_ui(self):
        """Set up the data pane UI."""
        layout = QVBoxLayout()
        self.setLayout(layout)
        
        # Header with title and controls
        header_layout = QHBoxLayout()
        
        title_label = QLabel("Recent Detections")
        title_label.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        header_layout.addWidget(title_label)
        
        header_layout.addStretch()
        
        # Export button
        self.export_button = QPushButton("Export CSV")
        self.export_button.clicked.connect(self._export_csv)
        self.export_button.setToolTip("Export all detection data to CSV file")
        header_layout.addWidget(self.export_button)
        
        layout.addLayout(header_layout)
        
        # Search/filter bar
        filter_layout = QHBoxLayout()
        
        filter_label = QLabel("Filter by plate:")
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText("Enter plate number to filter...")
        self.filter_input.textChanged.connect(self.filter_by_plate)
        
        filter_layout.addWidget(filter_label)
        filter_layout.addWidget(self.filter_input)
        
        layout.addLayout(filter_layout)
        
        # Main data table
        self.table = QTableWidget()
        self.table.setColumnCount(7)
        self.table.setHorizontalHeaderLabels([
            "Timestamp", "Plate", "Type", "Color", "Make/Model", "Confidence", "Camera"
        ])
        
        # Configure table properties
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        
        # Configure column widths
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)  # Timestamp
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)  # Plate
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)  # Type
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)  # Color
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)           # Make/Model
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)  # Confidence
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)  # Camera
        
        layout.addWidget(self.table)
        
        # Status bar
        self.status_label = QLabel("Ready - No detections yet")
        self.status_label.setStyleSheet("color: #666666; padding: 4px;")
        layout.addWidget(self.status_label)
        
        logger.debug("Data pane UI initialized")
    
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
            
            # Update table row count
            self.table.setRowCount(len(filtered_detections))
            
            # Populate table rows
            for row, detection in enumerate(filtered_detections):
                self._populate_table_row(row, detection)
            
        except Exception as e:
            logger.error(f"Error updating table display: {e}", exc_info=True)
    
    def _populate_table_row(self, row: int, detection: Dict[str, Any]):
        """Populate a single table row with detection data."""
        try:
            # Timestamp
            timestamp_str = detection.get('timestamp', '')
            if timestamp_str:
                try:
                    dt = datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                    timestamp_display = dt.strftime('%Y-%m-%d %H:%M:%S')
                except:
                    timestamp_display = timestamp_str[:19]  # Fallback
            else:
                timestamp_display = "Unknown"
            
            timestamp_item = QTableWidgetItem(timestamp_display)
            timestamp_item.setFlags(timestamp_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, timestamp_item)
            
            # Plate number
            plate_number = detection.get('plate_number')
            if plate_number:
                plate_item = QTableWidgetItem(str(plate_number))
            else:
                plate_item = QTableWidgetItem("No plate")
                plate_item.setFont(QFont(plate_item.font().family(), plate_item.font().pointSize(), QFont.Weight.Normal, True))  # Italic
                plate_item.setForeground(QColor("#888888"))
            
            plate_item.setFlags(plate_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, plate_item)
            
            # Vehicle type
            vehicle_type = detection.get('vehicle_type', 'Unknown')
            type_item = QTableWidgetItem(vehicle_type.capitalize())
            type_item.setFlags(type_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 2, type_item)
            
            # Color
            color = detection.get('color', 'Unknown')
            color_text = color.capitalize() if color else 'Unknown'
            color_item = QTableWidgetItem(color_text)
            color_item.setFlags(color_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 3, color_item)
            
            # Make/Model
            make = detection.get('make', '')
            model = detection.get('model', '')
            make_model = f"{make} {model}".strip() or "Unknown"
            make_model_item = QTableWidgetItem(make_model)
            make_model_item.setFlags(make_model_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 4, make_model_item)
            
            # Confidence
            plate_confidence = detection.get('plate_confidence', 0)
            vehicle_confidence = detection.get('vehicle_confidence', 0)
            
            # Use higher confidence value
            confidence = max(plate_confidence, vehicle_confidence)
            confidence_str = f"{confidence:.2f}" if confidence > 0 else "--"
            confidence_item = QTableWidgetItem(confidence_str)
            confidence_item.setFlags(confidence_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 5, confidence_item)

            # Camera (name of the camera the vehicle was seen on)
            camera_item = QTableWidgetItem(str(detection.get('camera_source') or ''))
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
                background_color = QColor(255, 200, 200)  # Light red
            # Check for low confidence using configured threshold
            elif confidence > 0 and confidence < self.confidence_threshold:
                background_color = QColor(255, 255, 200)  # Light yellow
            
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
            self.status_label.setText("Ready - No detections yet")
            self.filter_input.clear()
            
            logger.info("Data pane cleared")
            
        except Exception as e:
            logger.error(f"Error clearing data pane: {e}", exc_info=True)