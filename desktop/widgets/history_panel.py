"""
Vehicle History Panel

Search the persistent history by number plate (exact or partial), vehicle ID,
camera, type, colour, confidence and time range, then inspect one vehicle's
chronological timeline across the camera network with its evidence snapshots.

Identity confidence is always visible: a *confirmed* identity (reliable plate
match or a reviewed link) is shown differently from a *probable* (estimated)
association, and probable links can be confirmed or rejected here.
"""

import csv
import logging
import os
from typing import Any, Dict, List, Optional

from PyQt6.QtCore import QDateTime, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QDateTimeEdit, QDoubleSpinBox,
                             QFileDialog, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
                             QLineEdit, QMessageBox, QPushButton, QSplitter, QTableWidget,
                             QTableWidgetItem, QVBoxLayout, QWidget)

from desktop import theme
from multicam.camera_config import CameraRegistry
from multicam.plate_text import normalize_plate
from multicam.store import HistoryStore, STATE_CONFIRMED, STATE_PROBABLE, STATE_UNRESOLVED
from multicam.timeutil import format_local, local_to_utc_iso

logger = logging.getLogger(__name__)

_STATE_STYLE = {
    STATE_CONFIRMED: ("Confirmed", theme.SUCCESS),
    STATE_PROBABLE: ("Probable", theme.WARNING),
    STATE_UNRESOLVED: ("Unresolved", theme.TEXT_3),
}
_VEHICLE_TYPES = ["", "car", "motorcycle", "bus", "truck"]
_CONFIDENCE_FIELDS = [("Detection", "detection_confidence"), ("Plate OCR", "ocr_confidence"),
                      ("Association", "association_confidence")]


def _item(text: Any, colour: Optional[str] = None, bold: bool = False, data: Any = None) -> QTableWidgetItem:
    item = QTableWidgetItem("" if text is None else str(text))
    if colour:
        item.setForeground(QColor(colour))
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    if data is not None:
        item.setData(Qt.ItemDataRole.UserRole, data)
    return item


def _percent(value: Any) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return ""
    return f"{value:.0%}" if value > 0 else ""


def evidence_pixmap(store: HistoryStore, evidence_id: Optional[str]) -> QPixmap:
    """The stored evidence snapshot (a null pixmap when there is none or it was removed)."""
    evidence = None
    try:
        evidence = store.get_evidence(evidence_id)
    except Exception as e:
        logger.debug(f"Evidence lookup failed: {e}")
    return QPixmap(evidence["path"]) if evidence and os.path.exists(evidence["path"]) else QPixmap()


def missing_evidence_text(entry: Dict[str, Any]) -> str:
    return ("Snapshot no longer available\n(removed by the retention policy)"
            if entry.get("evidence_id") else "No snapshot for this entry")


def observation_detail_lines(store: HistoryStore, entry: Dict[str, Any]) -> List[str]:
    """OCR readings, make/model estimate and association evidence for one timeline entry."""
    lines = []
    if entry["kind"] == "observation":
        if entry.get("plate_raw"):
            lines.append(f"OCR read: '{entry['plate_raw']}' via {entry.get('ocr_engine') or 'OCR'}")
        try:
            reads = store.get_plate_reads(entry["observation_id"])
        except Exception:
            reads = []
        if reads:
            shown = ", ".join(f"{r['text_raw']} ({r['confidence']:.0%})" for r in reads[:6])
            lines.append(f"{len(reads)} reading(s): {shown}{' ...' if len(reads) > 6 else ''}")
        make_model = " ".join(x for x in (entry.get("make"), entry.get("model")) if x)
        if make_model:
            lines.append(f"Make/model estimate: {make_model}")
        evidence_info = entry.get("association_evidence")
        if isinstance(evidence_info, dict) and evidence_info:
            parts = [f"{k.replace('_', ' ')}: {v}" for k, v in evidence_info.items() if v not in (None, "")]
            lines.append("Association evidence - " + "; ".join(parts))
        lines.append(f"Observation {entry['observation_id']}")
    else:
        lines.append(entry.get("message") or "")
        details = entry.get("details")
        if isinstance(details, dict) and details.get("basis"):
            lines.append(f"Basis: {details['basis'].replace('_', ' ')}")
    return [line for line in lines if line]


class HistoryPanel(QWidget):
    identities_changed = pyqtSignal()       # a probable match was confirmed or rejected

    def __init__(self, store: HistoryStore, registry: CameraRegistry, engine=None, tz_name: str = "",
                 can_review: bool = True, reviewer: str = "", parent=None):
        super().__init__(parent)
        self.store = store
        self.registry = registry
        self.engine = engine
        self.tz_name = tz_name
        self.can_review = can_review
        self.reviewer = reviewer
        self._vehicle_id: Optional[str] = None
        self._timeline: List[Dict[str, Any]] = []
        self._build_ui()
        self.refresh_cameras()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 8)
        root.setSpacing(8)

        filters = QGridLayout()
        filters.setHorizontalSpacing(8)
        filters.setVerticalSpacing(6)

        self.plate_edit = QLineEdit()
        self.plate_edit.setPlaceholderText("Number plate, e.g. TS09AB1234 or part of it")
        self.plate_edit.returnPressed.connect(self.search)
        self.exact_check = QCheckBox("Exact")
        self.exact_check.setToolTip("Match the whole plate instead of any part of it")
        filters.addWidget(QLabel("Plate:"), 0, 0)
        filters.addWidget(self.plate_edit, 0, 1, 1, 2)
        filters.addWidget(self.exact_check, 0, 3)

        self.vehicle_edit = QLineEdit()
        self.vehicle_edit.setPlaceholderText("veh_...")
        self.vehicle_edit.returnPressed.connect(self.search)
        filters.addWidget(QLabel("Vehicle ID:"), 1, 0)
        filters.addWidget(self.vehicle_edit, 1, 1)
        self.camera_combo = QComboBox()
        filters.addWidget(QLabel("Camera:"), 1, 2)
        filters.addWidget(self.camera_combo, 1, 3)

        self.type_combo = QComboBox()
        for vtype in _VEHICLE_TYPES:
            self.type_combo.addItem(vtype.capitalize() if vtype else "Any type", vtype)
        self.color_edit = QLineEdit()
        self.color_edit.setPlaceholderText("Any colour")
        self.color_edit.returnPressed.connect(self.search)
        filters.addWidget(QLabel("Type:"), 2, 0)
        filters.addWidget(self.type_combo, 2, 1)
        filters.addWidget(QLabel("Colour:"), 2, 2)
        filters.addWidget(self.color_edit, 2, 3)

        self.confidence_combo = QComboBox()
        for label, field in _CONFIDENCE_FIELDS:
            self.confidence_combo.addItem(f"{label} confidence at least", field)
        self.confidence_spin = QDoubleSpinBox()
        self.confidence_spin.setRange(0.0, 1.0)
        self.confidence_spin.setSingleStep(0.05)
        self.confidence_spin.setDecimals(2)
        filters.addWidget(self.confidence_combo, 3, 0, 1, 2)
        filters.addWidget(self.confidence_spin, 3, 2)

        now = QDateTime.currentDateTime()
        self.from_check = QCheckBox("From:")
        self.from_edit = QDateTimeEdit(now.addDays(-1))
        self.to_check = QCheckBox("To:")
        self.to_edit = QDateTimeEdit(now)
        for check, edit in ((self.from_check, self.from_edit), (self.to_check, self.to_edit)):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("yyyy-MM-dd HH:mm")
            edit.setEnabled(False)
            check.toggled.connect(edit.setEnabled)
        filters.addWidget(self.from_check, 4, 0)
        filters.addWidget(self.from_edit, 4, 1)
        filters.addWidget(self.to_check, 4, 2)
        filters.addWidget(self.to_edit, 4, 3)
        filters.setColumnStretch(1, 1)
        filters.setColumnStretch(3, 1)
        root.addLayout(filters)

        buttons = QHBoxLayout()
        self.search_button = QPushButton("Search")
        self.search_button.setDefault(True)
        self.search_button.clicked.connect(self.search)
        self.search_button.setProperty("variant", "primary")
        reset = QPushButton("Reset")
        reset.clicked.connect(self.reset_filters)
        self.result_label = QLabel("Enter a plate and press Search, or search with no filters for recent vehicles.")
        self.result_label.setProperty("tone", "muted")
        self.result_label.setWordWrap(True)
        buttons.addWidget(self.search_button)
        buttons.addWidget(reset)
        buttons.addWidget(self.result_label, 1)
        root.addLayout(buttons)

        splitter = QSplitter(Qt.Orientation.Vertical)

        self.results = QTableWidget()
        self.results.setColumnCount(8)
        self.results.setHorizontalHeaderLabels(["Plate", "Identity", "Vehicle ID", "Type", "Colour",
                                                "First seen", "Last seen", "Cameras"])
        self._configure_table(self.results, stretch_col=7)
        self.results.itemSelectionChanged.connect(self._on_vehicle_selected)
        splitter.addWidget(self.results)

        detail = QWidget()
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        self.summary_label = QLabel("")
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextFormat(Qt.TextFormat.RichText)
        detail_layout.addWidget(self.summary_label)

        body = QHBoxLayout()
        self.timeline = QTableWidget()
        self.timeline.setColumnCount(8)
        self.timeline.setHorizontalHeaderLabels(["Time", "Camera", "Event", "Plate", "OCR", "Detection",
                                                 "Association", "Track"])
        self._configure_table(self.timeline, stretch_col=2)
        self.timeline.itemSelectionChanged.connect(self._on_timeline_selected)
        body.addWidget(self.timeline, 3)

        side = QVBoxLayout()
        self.snapshot_label = QLabel("Select a timeline row\nto see its evidence snapshot")
        self.snapshot_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.snapshot_label.setMinimumSize(220, 150)
        self.snapshot_label.setProperty("role", "snapshot")
        side.addWidget(self.snapshot_label, 1)
        self.detail_label = QLabel("")
        self.detail_label.setWordWrap(True)
        self.detail_label.setProperty("tone", "muted")
        self.detail_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        side.addWidget(self.detail_label)
        body.addLayout(side, 1)
        detail_layout.addLayout(body, 1)

        self.matches_group = QGroupBox("Probable cross-camera matches (estimated - not confirmed)")
        matches_layout = QVBoxLayout(self.matches_group)
        self.matches = QTableWidget()
        self.matches.setColumnCount(4)
        self.matches.setHorizontalHeaderLabels(["Other vehicle", "Confidence", "Evidence", "Suggested"])
        self._configure_table(self.matches, stretch_col=2)
        self.matches.setMaximumHeight(110)
        self.matches.itemSelectionChanged.connect(self._update_review_buttons)
        matches_layout.addWidget(self.matches)
        review_row = QHBoxLayout()
        self.view_match_button = QPushButton("View other vehicle")
        self.view_match_button.clicked.connect(self._view_match)
        self.confirm_button = QPushButton("Confirm: same vehicle")
        self.confirm_button.setToolTip("Merge the two identities into one. This is recorded with your user name.")
        self.confirm_button.clicked.connect(lambda: self._review(True))
        self.reject_button = QPushButton("Reject: different vehicles")
        self.reject_button.clicked.connect(lambda: self._review(False))
        for button in (self.view_match_button, self.confirm_button, self.reject_button):
            review_row.addWidget(button)
        review_row.addStretch()
        self.export_button = QPushButton("Export timeline CSV")
        self.export_button.clicked.connect(self._export_csv)
        review_row.addWidget(self.export_button)
        matches_layout.addLayout(review_row)
        detail_layout.addWidget(self.matches_group)

        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)
        self._update_review_buttons()
        self.export_button.setEnabled(False)

    @staticmethod
    def _configure_table(table: QTableWidget, stretch_col: int) -> None:
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(28)
        header = table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        theme.style_table(table)
        for col in range(table.columnCount()):
            mode = QHeaderView.ResizeMode.Stretch if col == stretch_col else QHeaderView.ResizeMode.ResizeToContents
            header.setSectionResizeMode(col, mode)

    # ------------------------------------------------------------------
    # Filters
    # ------------------------------------------------------------------

    def set_timezone(self, tz_name: str) -> None:
        self.tz_name = tz_name or ""

    def set_engine(self, engine) -> None:
        self.engine = engine

    def refresh_cameras(self) -> None:
        """Rebuild the camera filter (call when cameras are added, renamed or removed)."""
        current = self.camera_combo.currentData()
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem("All cameras", "")
        for cam in self.registry.list():
            self.camera_combo.addItem(cam.name, cam.camera_id)
        index = self.camera_combo.findData(current)
        self.camera_combo.setCurrentIndex(index if index >= 0 else 0)
        self.camera_combo.blockSignals(False)

    def reset_filters(self) -> None:
        self.plate_edit.clear()
        self.vehicle_edit.clear()
        self.color_edit.clear()
        self.exact_check.setChecked(False)
        self.camera_combo.setCurrentIndex(0)
        self.type_combo.setCurrentIndex(0)
        self.confidence_spin.setValue(0.0)
        self.from_check.setChecked(False)
        self.to_check.setChecked(False)

    def _filters(self) -> Dict[str, Any]:
        camera_id = self.camera_combo.currentData()
        filters: Dict[str, Any] = {
            "plate": self.plate_edit.text().strip(),
            "exact": self.exact_check.isChecked(),
            "vehicle_id": self.vehicle_edit.text().strip(),
            "camera_ids": [camera_id] if camera_id else None,
            "vehicle_type": self.type_combo.currentData() or "",
            "color": self.color_edit.text().strip(),
            "min_confidence": self.confidence_spin.value(),
            "confidence_field": self.confidence_combo.currentData(),
        }
        # The date pickers show the display timezone; storage is UTC.
        if self.from_check.isChecked():
            filters["date_from"] = local_to_utc_iso(self.from_edit.dateTime().toPyDateTime(), self.tz_name)
        if self.to_check.isChecked():
            filters["date_to"] = local_to_utc_iso(self.to_edit.dateTime().toPyDateTime(), self.tz_name)
        return filters

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self) -> List[Dict[str, Any]]:
        try:
            vehicles = self.store.search_vehicles(**self._filters())
        except Exception as e:
            logger.error(f"History search failed: {e}")
            self.result_label.setText(f"Search failed: {e}")
            return []
        self._show_results(vehicles)
        return vehicles

    def search_plate(self, plate: str, exact: bool = False) -> List[Dict[str, Any]]:
        self.reset_filters()
        self.plate_edit.setText(plate)
        self.exact_check.setChecked(exact)
        return self.search()

    def show_vehicle(self, vehicle_id: str) -> None:
        """Open one vehicle directly (e.g. from the event feed)."""
        resolved = self.store.resolve_vehicle_id(vehicle_id)
        self.reset_filters()
        self.vehicle_edit.setText(resolved)
        self.search()

    def _show_results(self, vehicles: List[Dict[str, Any]]) -> None:
        previous = self._vehicle_id
        self.results.blockSignals(True)
        self.results.setRowCount(len(vehicles))
        select_row = 0 if vehicles else -1
        for row, vehicle in enumerate(vehicles):
            state = vehicle.get("identity_state") or STATE_UNRESOLVED
            label, colour = _STATE_STYLE.get(state, (state, theme.TEXT_3))
            plate = vehicle.get("plate_display") or ""
            values = [
                _item(plate or "No plate", None if plate else theme.TEXT_3, bold=bool(plate),
                      data=vehicle["vehicle_id"]),
                _item(label, colour, bold=True),
                _item(vehicle["vehicle_id"]),
                _item((vehicle.get("vehicle_type") or "").capitalize()),
                _item((vehicle.get("color") or "").capitalize()),
                _item(format_local(vehicle.get("first_seen"), self.tz_name)),
                _item(format_local(vehicle.get("last_seen"), self.tz_name)),
                _item((vehicle.get("cameras") or "").replace(",", ", ")),
            ]
            for col, item in enumerate(values):
                self.results.setItem(row, col, item)
            if vehicle["vehicle_id"] == previous:
                select_row = row
        self.results.blockSignals(False)

        count = len(vehicles)
        self.result_label.setText(f"{count} vehicle(s) found" if count else "No vehicles match these filters")
        if select_row >= 0:
            self.results.selectRow(select_row)
            self._on_vehicle_selected()
        else:
            self._clear_detail()

    # ------------------------------------------------------------------
    # Detail
    # ------------------------------------------------------------------

    def _clear_detail(self) -> None:
        self._vehicle_id = None
        self._timeline = []
        self.timeline.setRowCount(0)
        self.matches.setRowCount(0)
        self.summary_label.setText("")
        self.detail_label.setText("")
        self.snapshot_label.setPixmap(QPixmap())
        self.snapshot_label.setText("Select a timeline row\nto see its evidence snapshot")
        self.export_button.setEnabled(False)
        self._update_review_buttons()

    def _on_vehicle_selected(self) -> None:
        row = self.results.currentRow()
        item = self.results.item(row, 0) if row >= 0 else None
        if item is None:
            self._clear_detail()
            return
        self._load_vehicle(item.data(Qt.ItemDataRole.UserRole))

    def _load_vehicle(self, vehicle_id: str) -> None:
        try:
            vehicle = self.store.get_vehicle(vehicle_id)
            timeline = self.store.vehicle_timeline(vehicle_id)
            links = self.store.associations_for(vehicle_id, [STATE_PROBABLE])
        except Exception as e:
            logger.error(f"Could not load vehicle history: {e}")
            self.result_label.setText(f"Could not load history: {e}")
            return
        if not vehicle:
            self._clear_detail()
            return
        self._vehicle_id = vehicle["vehicle_id"]
        self._timeline = timeline
        self.export_button.setEnabled(bool(timeline))

        state = vehicle.get("identity_state") or STATE_UNRESOLVED
        label, colour = _STATE_STYLE.get(state, (state, theme.TEXT_3))
        plate = vehicle.get("plate_display") or "no readable plate"
        observations = [r for r in timeline if r["kind"] == "observation"]
        cameras = []
        for obs in observations:
            if obs.get("camera_name") and obs["camera_name"] not in cameras:
                cameras.append(obs["camera_name"])
        explanation = {
            STATE_CONFIRMED: "identity anchored to a reliable plate reading",
            STATE_UNRESOLVED: "no reliable plate - identity rests on this visual track only",
        }.get(state, "")
        self.summary_label.setText(
            f"<b style='font-size:13px'>{plate}</b> &nbsp; "
            f"<span style='color:{colour}'><b>{label}</b></span> "
            f"<span style='color:{theme.TEXT_3}'>({explanation})</span><br>"
            f"Vehicle ID {vehicle['vehicle_id']} &nbsp;|&nbsp; "
            f"{(vehicle.get('vehicle_type') or 'vehicle').capitalize()}"
            f"{', ' + vehicle['color'] if vehicle.get('color') else ''}"
            f"{' - ' + ' '.join(x for x in (vehicle.get('make'), vehicle.get('model')) if x) + ' (estimate)' if vehicle.get('make') else ''}"
            f" &nbsp;|&nbsp; {len(observations)} observation(s) on {len(cameras)} camera(s)<br>"
            f"First seen {format_local(vehicle.get('first_seen'), self.tz_name)} &nbsp;|&nbsp; "
            f"Last seen {format_local(vehicle.get('last_seen'), self.tz_name)}"
            f"{'<br>Observed camera sequence: ' + ' &rarr; '.join(cameras) if len(cameras) > 1 else ''}")

        self.timeline.blockSignals(True)
        self.timeline.setRowCount(len(timeline))
        for row, entry in enumerate(timeline):
            is_obs = entry["kind"] == "observation"
            association, assoc_colour = "", None
            if is_obs:
                a_label, assoc_colour = _STATE_STYLE.get(entry.get("association_state") or STATE_UNRESOLVED,
                                                         ("", None))
                association = f"{a_label} {_percent(entry.get('association_confidence'))}".strip()
            plate_text = entry.get("plate_display") or ""
            if is_obs and plate_text and not entry.get("plate_reliable"):
                plate_text += " ?"                          # read, but not reliable
            values = [
                _item(format_local(entry.get("timestamp"), self.tz_name), data=row),
                _item(entry.get("camera_name") or entry.get("camera_id") or ""),
                _item(entry["event"] + ("" if is_obs else f"  ({_percent(entry.get('confidence'))})"),
                      bold=not is_obs, colour=None if is_obs else theme.ACCENT),
                _item(plate_text),
                _item(_percent(entry.get("ocr_confidence")) if is_obs else ""),
                _item(_percent(entry.get("detection_confidence")) if is_obs else ""),
                _item(association, assoc_colour, bold=True),
                _item(f"#{entry['local_track_id']}" if is_obs and entry.get("local_track_id") else ""),
            ]
            for col, item in enumerate(values):
                self.timeline.setItem(row, col, item)
        self.timeline.blockSignals(False)
        if timeline:
            self.timeline.selectRow(0)
            self._on_timeline_selected()

        self._show_matches(links)

    def _on_timeline_selected(self) -> None:
        row = self.timeline.currentRow()
        if row < 0 or row >= len(self._timeline):
            return
        entry = self._timeline[row]
        pixmap = evidence_pixmap(self.store, entry.get("evidence_id"))
        if not pixmap.isNull():
            self.snapshot_label.setPixmap(pixmap.scaled(self.snapshot_label.size(),
                                                        Qt.AspectRatioMode.KeepAspectRatio,
                                                        Qt.TransformationMode.SmoothTransformation))
        else:
            self.snapshot_label.setPixmap(QPixmap())
            self.snapshot_label.setText(missing_evidence_text(entry))

        self.detail_label.setText("\n".join(observation_detail_lines(self.store, entry)))

    # ------------------------------------------------------------------
    # Probable matches (review)
    # ------------------------------------------------------------------

    def _show_matches(self, links: List[Dict[str, Any]]) -> None:
        self.matches.setRowCount(len(links))
        for row, link in enumerate(links):
            other = link["candidate_vehicle_id"] if link["vehicle_id"] == self._vehicle_id else link["vehicle_id"]
            other = self.store.resolve_vehicle_id(other)
            other_row = self.store.get_vehicle(other) or {}
            description = other_row.get("plate_display") or other
            evidence = link.get("evidence") if isinstance(link.get("evidence"), dict) else {}
            parts = []
            if evidence.get("plate_match"):
                parts.append(f"plate {evidence['plate_match']}")
            if evidence.get("appearance_similarity") is not None:
                parts.append(f"appearance {float(evidence['appearance_similarity']):.2f}")
            if evidence.get("colour_match"):
                parts.append("same colour")
            if evidence.get("vehicle_type_match"):
                parts.append("same type")
            if evidence.get("seconds_since_candidate") is not None:
                parts.append(f"{float(evidence['seconds_since_candidate']):.0f} s apart")
            if evidence.get("conflict"):
                parts.append(f"CONFLICT: {evidence['conflict'].replace('_', ' ')}")
            values = [_item(description, data={"association_id": link["association_id"], "other": other}),
                      _item(_percent(link.get("confidence")), theme.WARNING, bold=True),
                      _item(", ".join(parts) or "-"),
                      _item(format_local(link.get("created_at"), self.tz_name))]
            for col, item in enumerate(values):
                self.matches.setItem(row, col, item)
        self.matches_group.setVisible(bool(links))
        if links:
            self.matches.selectRow(0)
        self._update_review_buttons()

    def _selected_match(self) -> Optional[Dict[str, Any]]:
        row = self.matches.currentRow()
        item = self.matches.item(row, 0) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_review_buttons(self) -> None:
        match = self._selected_match()
        self.view_match_button.setEnabled(match is not None)
        self.confirm_button.setEnabled(match is not None and self.can_review)
        self.reject_button.setEnabled(match is not None and self.can_review)
        if not self.can_review:
            self.confirm_button.setToolTip("Reviewing matches requires a signed-in user")

    def _view_match(self) -> None:
        match = self._selected_match()
        if match:
            self.show_vehicle(match["other"])

    def _review(self, accept: bool) -> None:
        match = self._selected_match()
        if not match or not self.can_review:
            return
        if accept:
            answer = QMessageBox.question(
                self, "Confirm match",
                "Treat these two records as the same vehicle?\n\n"
                "Their histories will be merged into one identity.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        try:
            if self.engine is not None:
                target = self.engine.review_association(match["association_id"], accept)
            else:
                target = self.store.review_association(match["association_id"], accept, self.reviewer)
        except Exception as e:
            logger.error(f"Review failed: {e}")
            QMessageBox.critical(self, "Review", f"Could not save the review:\n{e}")
            return
        self.identities_changed.emit()
        self.show_vehicle(target or self._vehicle_id)

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _export_csv(self) -> None:
        if not self._timeline:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export vehicle timeline",
                                              f"sentrix_history_{self._vehicle_id}.csv", "CSV Files (*.csv)")
        if not path:
            return
        fields = ["timestamp_utc", "timestamp_local", "camera_name", "camera_id", "event", "vehicle_id",
                  "local_track_id", "plate_display", "plate_norm", "vehicle_type", "color", "make", "model",
                  "detection_confidence", "ocr_confidence", "association_state", "association_confidence",
                  "confidence", "observation_id", "evidence_path"]
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
                writer.writeheader()
                for entry in self._timeline:
                    evidence = self.store.get_evidence(entry.get("evidence_id"))
                    writer.writerow({**entry, "timestamp_utc": entry.get("timestamp"),
                                     "timestamp_local": format_local(entry.get("timestamp"), self.tz_name),
                                     "evidence_path": evidence["path"] if evidence else ""})
            QMessageBox.information(self, "Export", f"Timeline exported to:\n{path}")
        except OSError as e:
            QMessageBox.critical(self, "Export", f"Could not write the file:\n{e}")
