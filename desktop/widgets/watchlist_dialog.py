"""
Watchlist Dialog

CRUD management of vehicle watchlist entries.
"""

import logging
import re
from typing import Dict, Any

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QTableWidget, QTableWidgetItem, QHeaderView, QPushButton,
    QLineEdit, QLabel, QMessageBox, QAbstractItemView, QFrame,
    QGroupBox
)
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont

logger = logging.getLogger(__name__)

# Validation constants
_PLATE_RE = re.compile(r'^[A-Za-z0-9]{2,12}$')


class WatchlistDialog(QDialog):
    """Dialog for managing watchlist entries."""

    def __init__(self, db_manager, parent=None):
        super().__init__(parent)
        self.db_manager = db_manager
        self._setup_ui()
        self.load_entries()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self):
        self.setWindowTitle("Watchlist Management")
        self.setMinimumSize(700, 500)
        self.setModal(True)

        layout = QVBoxLayout(self)

        #    Entries table                                              
        table_group = QGroupBox("Watched Vehicles")
        table_layout = QVBoxLayout(table_group)

        self.table = QTableWidget()
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Plate", "Color", "Label", "Actions"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        table_layout.addWidget(self.table)
        layout.addWidget(table_group)

        #    Add entry form                                             
        form_group = QGroupBox("Add New Entry")
        form_layout = QFormLayout(form_group)

        self.plate_input = QLineEdit()
        self.plate_input.setPlaceholderText("Required -- 2 to 12 alphanumeric characters")
        self.plate_input.setMaxLength(12)
        form_layout.addRow("Plate Number *:", self.plate_input)

        self.color_input = QLineEdit()
        self.color_input.setPlaceholderText("Optional -- leave empty to match any colour")
        form_layout.addRow("Colour:", self.color_input)

        self.label_input = QLineEdit()
        self.label_input.setPlaceholderText("Required -- e.g. Dad's car (max 50 characters)")
        self.label_input.setMaxLength(50)
        form_layout.addRow("Label *:", self.label_input)

        btn_row = QHBoxLayout()
        add_btn = QPushButton("Add Entry")
        add_btn.setDefault(True)
        add_btn.clicked.connect(self._on_add_clicked)
        add_btn.setStyleSheet(
            "QPushButton { background-color:#3498db; color:white; border:none; "
            "border-radius:4px; padding:6px 16px; font-weight:bold; } "
            "QPushButton:hover { background-color:#2980b9; }"
        )
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self._clear_form)
        btn_row.addStretch()
        btn_row.addWidget(clear_btn)
        btn_row.addWidget(add_btn)
        form_layout.addRow("", btn_row)

        layout.addWidget(form_group)

        #    Status label                                               
        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color:#e74c3c; padding:4px;")
        layout.addWidget(self.status_label)

        #    Close button                                              
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignmentFlag.AlignRight)

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    def load_entries(self):
        """Fetch watchlist from DB and populate the table."""
        try:
            entries = self.db_manager.get_watchlist() if self.db_manager else []
            self.table.setRowCount(0)
            for entry in entries:
                self._insert_row(entry)
            self.status_label.clear()
            logger.debug(f"Loaded {len(entries)} watchlist entries")
        except Exception as e:
            logger.error(f"Error loading watchlist: {e}")
            self.status_label.setText(f"Error loading entries: {e}")

    def add_entry(self, plate: str, color: str, label: str):
        """Validate and save a new watchlist entry."""
        # Validate plate
        plate_clean = plate.strip().upper()
        if not _PLATE_RE.match(plate_clean):
            self._show_error(
                "Plate number must be 2-12 alphanumeric characters (letters and digits only).")
            return

        # Validate label
        label_clean = label.strip()
        if not label_clean:
            self._show_error("Label is required.")
            return
        if len(label_clean) > 50:
            self._show_error("Label must not exceed 50 characters.")
            return

        color_clean = color.strip()

        entry = {
            'plate_number': plate_clean,
            'color':        color_clean,
            'label':        label_clean,
        }

        try:
            self.db_manager.save_watchlist_entry(entry)
            self.load_entries()
            self._clear_form()
            self.status_label.setStyleSheet("color:#27ae60; padding:4px;")
            self.status_label.setText(f"Entry '{label_clean}' added successfully.")
            logger.info(f"Watchlist entry added: {plate_clean}")
        except Exception as e:
            logger.error(f"Error saving watchlist entry: {e}")
            self._show_error(f"Failed to save entry: {e}")

    def remove_entry(self, entry_id: str):
        """Delete a watchlist entry by ID."""
        try:
            self.db_manager.delete_watchlist_entry(entry_id)
            self.load_entries()
            self.status_label.setStyleSheet("color:#27ae60; padding:4px;")
            self.status_label.setText("Entry deleted.")
            logger.info(f"Watchlist entry deleted: {entry_id}")
        except Exception as e:
            logger.error(f"Error deleting watchlist entry: {e}")
            self._show_error(f"Failed to delete entry: {e}")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _insert_row(self, entry: Dict[str, Any]):
        """Insert one row into the table for the given entry dict."""
        row = self.table.rowCount()
        self.table.insertRow(row)

        def _item(text):
            it = QTableWidgetItem(str(text or ""))
            it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            return it

        self.table.setItem(row, 0, _item(entry.get('plate_number', '')))
        self.table.setItem(row, 1, _item(entry.get('color', '') or 'Any'))
        self.table.setItem(row, 2, _item(entry.get('label', '')))

        # Delete button in Actions column
        entry_id = entry.get('entry_id', '')
        del_btn = QPushButton("Delete")
        del_btn.setStyleSheet(
            "QPushButton { background-color:#e74c3c; color:white; border:none; "
            "border-radius:3px; padding:3px 10px; } "
            "QPushButton:hover { background-color:#c0392b; }"
        )
        del_btn.clicked.connect(lambda checked, eid=entry_id: self._on_delete_clicked(eid))
        self.table.setCellWidget(row, 3, del_btn)

    def _on_add_clicked(self):
        self.add_entry(
            self.plate_input.text(),
            self.color_input.text(),
            self.label_input.text(),
        )

    def _on_delete_clicked(self, entry_id: str):
        reply = QMessageBox.question(
            self, "Confirm Delete",
            "Are you sure you want to delete this watchlist entry?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.remove_entry(entry_id)

    def _clear_form(self):
        self.plate_input.clear()
        self.color_input.clear()
        self.label_input.clear()
        self.plate_input.setFocus()

    def _show_error(self, msg: str):
        self.status_label.setStyleSheet("color:#e74c3c; padding:4px;")
        self.status_label.setText(msg)
