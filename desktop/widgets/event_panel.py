"""
Event Panel

Chronological feed of what the multi-camera system noticed: vehicle
observations, recognised plates, cross-camera sightings and possible matches,
entry/exit events, low-confidence readings, camera health and errors.
Double-click an entry to open that vehicle's history.
"""

import logging
from collections import deque
from typing import Any, Deque, Dict, List, Optional

from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHBoxLayout, QHeaderView, QLabel,
                             QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from multicam.timeutil import format_local

logger = logging.getLogger(__name__)

EVENT_LABELS = {
    "vehicle_observed": "Vehicle observed",
    "plate_recognized": "Plate recognised",
    "plate_revised": "Plate reading changed",
    "low_confidence_plate": "Low-confidence plate",
    "entry": "ENTRY",
    "exit": "EXIT",
    "zone_crossing": "Zone crossing",
    "additional_camera": "Seen on another camera",
    "possible_match": "Possible match",
    "association_reviewed": "Match reviewed",
    "watchlist_hit": "WATCHLIST HIT",
    "camera_online": "Camera online",
    "camera_offline": "Camera offline",
    "camera_disconnected": "Camera disconnected",
    "processing_error": "Processing error",
    "storage_error": "Storage error",
}
_FILTERS = [("All events", None), ("Vehicles", "observation"), ("Plates", "plate"),
            ("Entry / exit", "movement"), ("Cross-camera", "association"), ("Alerts", "alert"),
            ("Cameras", "camera"), ("Errors", "system")]
_ROW_COLOURS = {
    "watchlist_hit": QColor(255, 200, 200),
    "entry": QColor(210, 235, 255), "exit": QColor(210, 235, 255), "zone_crossing": QColor(225, 240, 255),
    "possible_match": QColor(255, 248, 200), "low_confidence_plate": QColor(255, 255, 200),
    "plate_revised": QColor(255, 248, 200),
    "camera_offline": QColor(255, 224, 190), "camera_disconnected": QColor(255, 236, 205),
    "camera_online": QColor(220, 245, 220),
    "processing_error": QColor(255, 210, 210), "storage_error": QColor(255, 210, 210),
}


class EventPanel(QWidget):
    vehicle_requested = pyqtSignal(str)          # vehicle_id to open in the history view

    def __init__(self, tz_name: str = "", max_rows: int = 500, parent=None):
        super().__init__(parent)
        self.tz_name = tz_name
        self.max_rows = max_rows
        self._events: Deque[Dict[str, Any]] = deque(maxlen=max_rows)     # newest first
        self._category: Optional[str] = None
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        title = QLabel("Events")
        title.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        header.addWidget(title)
        header.addStretch()
        self.filter_combo = QComboBox()
        for label, category in _FILTERS:
            self.filter_combo.addItem(label, category)
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        header.addWidget(self.filter_combo)
        clear = QPushButton("Clear view")
        clear.setToolTip("Empty this list. Stored events are kept and remain searchable in History.")
        clear.clicked.connect(self.clear)
        header.addWidget(clear)
        layout.addLayout(header)

        self.table = QTableWidget()
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(["Time", "Camera", "Event", "Plate / Vehicle", "Details"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        header_view = self.table.horizontalHeader()
        for col in range(4):
            header_view.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        header_view.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.doubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

        self.status_label = QLabel("No events yet")
        self.status_label.setStyleSheet("color: #666666; padding: 4px;")
        layout.addWidget(self.status_label)

    # ------------------------------------------------------------------

    def set_timezone(self, tz_name: str) -> None:
        self.tz_name = tz_name or ""
        self._rebuild()

    def load_recent(self, store, limit: int = 200) -> None:
        """Fill the feed with the latest stored events (e.g. after a restart)."""
        try:
            events = store.list_events(limit=limit)
        except Exception as e:
            logger.warning(f"Could not load stored events: {e}")
            return
        self._events = deque(events, maxlen=self.max_rows)
        self._rebuild()

    @pyqtSlot(dict)
    def add_event(self, event: Dict[str, Any]) -> None:
        self._events.appendleft(event)
        if self._matches(event):
            self.table.insertRow(0)
            self._fill_row(0, event)
            while self.table.rowCount() > self.max_rows:
                self.table.removeRow(self.table.rowCount() - 1)
        self._update_status()

    def clear(self) -> None:
        self._events.clear()
        self.table.setRowCount(0)
        self._update_status()

    @property
    def events(self) -> List[Dict[str, Any]]:
        return list(self._events)

    # ------------------------------------------------------------------

    def _matches(self, event: Dict[str, Any]) -> bool:
        return self._category is None or event.get("category") == self._category

    def _on_filter_changed(self, _index: int) -> None:
        self._category = self.filter_combo.currentData()
        self._rebuild()

    def _rebuild(self) -> None:
        visible = [e for e in self._events if self._matches(e)]
        self.table.setRowCount(len(visible))
        for row, event in enumerate(visible):
            self._fill_row(row, event)
        self._update_status()

    def _fill_row(self, row: int, event: Dict[str, Any]) -> None:
        event_type = event.get("event_type", "")
        subject = event.get("plate_display") or ""
        vehicle_id = event.get("vehicle_id") or ""
        if not subject and vehicle_id:
            subject = vehicle_id
        confidence = event.get("confidence")
        details = event.get("message") or ""
        if confidence is not None and event.get("category") == "movement":
            details += f"  ({float(confidence):.0%})"
        values = [format_local(event.get("timestamp"), self.tz_name, "%Y-%m-%d %H:%M:%S"),
                  event.get("camera_name") or "-", EVENT_LABELS.get(event_type, event_type), subject, details]
        colour = _ROW_COLOURS.get(event_type)
        for col, value in enumerate(values):
            item = QTableWidgetItem(str(value))
            if col == 0:
                item.setData(Qt.ItemDataRole.UserRole, vehicle_id)
            if col == 2 and event_type in ("entry", "exit", "watchlist_hit"):
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            if colour is not None:
                item.setBackground(colour)
                item.setForeground(QColor("#202020"))
            item.setToolTip(details + ("\nDouble-click to open this vehicle's history" if vehicle_id else ""))
            self.table.setItem(row, col, item)

    def _on_double_click(self, index) -> None:
        item = self.table.item(index.row(), 0)
        vehicle_id = item.data(Qt.ItemDataRole.UserRole) if item else ""
        if vehicle_id:
            self.vehicle_requested.emit(vehicle_id)

    def _update_status(self) -> None:
        total, shown = len(self._events), self.table.rowCount()
        if not total:
            self.status_label.setText("No events yet")
        elif shown == total:
            self.status_label.setText(f"{total} event(s) - double-click one to open the vehicle history")
        else:
            self.status_label.setText(f"Showing {shown} of {total} event(s)")
