"""
Selected detection panel.

Sits under the detections table and shows the record selected there:

    Preview   the stored evidence snapshot beside the record's fields
    Details   identity, track and OCR information for the same record

Everything shown comes from the detection record itself and the existing
history store (evidence snapshot, plate readings) - the same sources the
History tab uses. Nothing is captured or stored here.
"""

import logging
import os
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
                             QStackedLayout, QTabWidget, QVBoxLayout, QWidget)

from desktop import icons, theme
from desktop.widgets.data_pane import detection_display_values
from desktop.widgets.history_panel import evidence_pixmap, missing_evidence_text, observation_detail_lines

logger = logging.getLogger(__name__)

_PREVIEW_FIELDS: List[Tuple[str, str]] = [
    ("Plate", "plate"), ("Type", "type"), ("Color", "color"), ("Make/Model", "make_model"),
    ("Confidence", "confidence_text"), ("Camera", "camera"), ("Timestamp", "timestamp"),
]
_ASSOCIATION_LABELS = {"confirmed": "Confirmed", "probable": "Probable (estimated)", "unresolved": "Unresolved"}
_EMPTY = "—"


class _SnapshotView(QLabel):
    """Shows a pixmap scaled to fit, re-scaling when resized."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source = QPixmap()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(120, 90)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)

    def set_source(self, pixmap: QPixmap) -> None:
        self._source = pixmap
        self._rescale()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._source.isNull():
            self.setPixmap(QPixmap())
            return
        self.setPixmap(self._source.scaled(self.size() - QSize(8, 8), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))


class DetectionDetailPanel(QFrame):
    """Preview and details of the detection selected in the table above."""

    # observation id, plate display, plate normalised, confidence, method (from a worker thread)
    plate_recovered = pyqtSignal(str, str, str, float, str)

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self.store = store
        self._record: Optional[Dict[str, Any]] = None
        self._recovery_tried: Set[str] = set()
        self.plate_recovered.connect(self._on_plate_recovered)
        self.setProperty("role", "card")
        self._build_ui()
        self.show_detection(None)

    # -- construction ---------------------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)
        self.tabs = QTabWidget()
        self.tabs.setProperty("role", "sub-tabs")
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setIconSize(QSize(18, 18))
        self.tabs.addTab(self._build_preview(), icons.icon("image"), "Preview")
        self.tabs.addTab(self._build_details(), icons.icon("clipboard"), "Details")
        root.addWidget(self.tabs)

    def _build_preview(self) -> QWidget:
        page = QWidget()
        layout = QHBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(16)

        # Snapshot box: an empty-state message until a record with evidence is selected
        box = QFrame()
        box.setProperty("role", "preview-box")
        box.setMinimumWidth(160)
        self._preview_stack = QStackedLayout(box)
        empty = QWidget()
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch(1)
        self._preview_icon = QLabel()
        self._preview_icon.setPixmap(icons.pixmap("image", theme.TEXT_3, 34))
        self._preview_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self._preview_icon)
        empty_layout.addSpacing(6)
        self._preview_message = QLabel()
        self._preview_message.setProperty("role", "empty-text")
        self._preview_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._preview_message.setWordWrap(True)
        empty_layout.addWidget(self._preview_message)
        empty_layout.addStretch(1)
        self._preview_stack.addWidget(empty)
        self.snapshot = _SnapshotView()
        self._preview_stack.addWidget(self.snapshot)
        layout.addWidget(box, 3)

        divider = QFrame()
        divider.setProperty("role", "vsep")
        layout.addWidget(divider)

        # Field list: label / value rows with hairline separators
        fields = QWidget()
        fields.setMinimumWidth(190)
        grid = QGridLayout(fields)
        grid.setContentsMargins(4, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(0)
        self.preview_values: Dict[str, QLabel] = {}
        for i, (caption, key) in enumerate(_PREVIEW_FIELDS):
            name = QLabel(caption)
            name.setProperty("role", "field")
            value = QLabel(_EMPTY)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setMinimumWidth(0)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            name.setMinimumHeight(26)
            grid.addWidget(name, i * 2, 0)
            grid.addWidget(value, i * 2, 1)
            if i < len(_PREVIEW_FIELDS) - 1:
                line = QFrame()
                line.setProperty("role", "separator")
                grid.addWidget(line, i * 2 + 1, 0, 1, 2)
            self.preview_values[key] = value
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(_PREVIEW_FIELDS) * 2, 1)
        layout.addWidget(fields, 2)
        return page

    def _build_details(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(6)
        self.detail_values: Dict[str, QLabel] = {}
        for i, (caption, key) in enumerate((("Vehicle ID", "vehicle_id"), ("Track", "track"),
                                            ("Plate reading", "plate_reading"), ("OCR method", "ocr_method"),
                                            ("Identity", "association"), ("Watchlist", "watchlist"))):
            name = QLabel(caption)
            name.setProperty("role", "field")
            value = QLabel(_EMPTY)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(name, i, 0)
            grid.addWidget(value, i, 1)
            self.detail_values[key] = value
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        self.detail_text = QLabel("")
        self.detail_text.setWordWrap(True)
        self.detail_text.setProperty("tone", "muted")
        self.detail_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail_text)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    # -- content --------------------------------------------------------

    def set_store(self, store) -> None:
        self.store = store

    @property
    def record(self) -> Optional[Dict[str, Any]]:
        return self._record

    def show_detection(self, record: Optional[Dict[str, Any]]) -> None:
        """Show one detection record (None clears the panel back to its empty state)."""
        self._record = record
        if record is None:
            for label in list(self.preview_values.values()) + list(self.detail_values.values()):
                label.setText(_EMPTY)
                label.setFont(theme.ui_font())
                theme.set_tone(label, "")
            self.detail_text.setText("")
            self._show_message("Select a detection\nfrom the list to view preview")
            return

        observation = self._observation(record)
        values = detection_display_values(record)

        # 1. Check if history database observation already has the settled plate
        if (not values.get("plate") or values.get("plate") in ("No plate", "Plate not visible")) and observation:
            if observation.get("plate_display"):
                values["plate"] = observation["plate_display"]
                record["plate_number"] = observation["plate_display"]
                record["plate_confidence"] = observation.get("ocr_confidence", 0.0)
                record["ocr_method"] = observation.get("ocr_engine", "")

        # 2. On-demand recovery: a record without a plate whose evidence snapshot exists gets
        # one more look at that snapshot in the background; the panel refreshes if it finds one.
        if (not values.get("plate") or values.get("plate") in ("No plate", "Plate not visible")) and observation:
            evidence_id = observation.get("evidence_id")
            evidence_path = None
            if self.store and evidence_id:
                try:
                    ev_row = self.store.get_evidence(evidence_id)
                    if ev_row and ev_row.get("path") and os.path.exists(ev_row["path"]):
                        evidence_path = ev_row["path"]
                except Exception:
                    pass
            if not evidence_path and record.get("evidence_path") and os.path.exists(record["evidence_path"]):
                evidence_path = record["evidence_path"]

            if evidence_path and os.path.exists(evidence_path):
                self._recover_plate_async(str(observation["observation_id"]), evidence_path)

        for key, label in self.preview_values.items():
            text = values.get(key) or ""
            label.setText(text or _EMPTY)
            label.setToolTip(text)
        plate = self.preview_values["plate"]
        plate.setFont(theme.mono_font(bold=True) if values.get("plate") else theme.ui_font())
        if not values.get("plate"):
            plate.setText("No plate")
        theme.set_tone(plate, "" if values.get("plate") else "muted")

        self._show_snapshot(record, observation)
        self._show_details(record, observation)

    def _recover_plate_async(self, observation_id: str, evidence_path: str) -> None:
        """One more look at the stored snapshot of a record without a plate.

        Reading takes a second or more, so it runs on a worker thread - never on the
        GUI thread, where it would freeze the window on every click - and once per record.
        """
        if observation_id in self._recovery_tried:
            return
        self._recovery_tried.add(observation_id)

        def work() -> None:
            try:
                import cv2
                from ocr.multi_path_plate_extractor import get_multi_path_extractor
                img = cv2.imread(evidence_path)
                if img is None or getattr(img, "size", 0) == 0:
                    return
                p_disp, p_norm, p_conf, p_method = get_multi_path_extractor().extract(img)
                if p_disp and p_norm and p_conf >= 0.40:
                    self.plate_recovered.emit(observation_id, p_disp, p_norm, float(p_conf), str(p_method))
            except Exception as e:
                logger.debug(f"On-demand plate recovery failed: {e}")

        threading.Thread(target=work, name="SentrixPlateRecovery", daemon=True).start()

    def _on_plate_recovered(self, observation_id: str, display: str, norm: str, confidence: float,
                            method: str) -> None:
        """Store a recovered plate and show it if its record is still the one selected (GUI thread)."""
        try:
            if self.store:
                self.store.update_observation(
                    observation_id, plate_raw=norm, plate_norm=norm, plate_display=display,
                    ocr_confidence=confidence, ocr_engine=f"multi_path_{method}",
                    plate_reliable=1 if confidence >= 0.60 else 0, plate_verification="snapshot")
        except Exception as e:
            logger.debug(f"Could not store the recovered plate: {e}")
            return
        if self._record is not None and str(self._record.get("detection_id")) == observation_id:
            self.show_detection(self._record)

    def _observation(self, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        observation_id = record.get("detection_id")
        if self.store is None or not observation_id:
            return None
        try:
            return self.store.get_observation(observation_id)
        except Exception as e:
            logger.debug(f"Observation lookup failed: {e}")
            return None

    def _show_message(self, text: str) -> None:
        self.snapshot.set_source(QPixmap())
        self._preview_message.setText(text)
        self._preview_stack.setCurrentIndex(0)

    def _show_snapshot(self, record: Dict[str, Any], observation: Optional[Dict[str, Any]]) -> None:
        if observation is None:
            self._show_message("No snapshot for this detection")
            return
        pixmap = evidence_pixmap(self.store, observation.get("evidence_id"))
        if pixmap.isNull():
            self._show_message(missing_evidence_text(observation))
            return
        self.snapshot.set_source(pixmap)
        self._preview_stack.setCurrentIndex(1)

    def _show_details(self, record: Dict[str, Any], observation: Optional[Dict[str, Any]]) -> None:
        from desktop.widgets.data_pane import NO_PLATE_TEXT, progress_label
        candidate = record.get("plate_candidate")
        progress = progress_label(record)
        reading = (f"{progress}… (plate still being read)" if progress else
                   record.get("plate_number") or (f"{candidate} (not confirmed)" if candidate else NO_PLATE_TEXT))
        association = record.get("association_state") or ""
        track = record.get("track_id")
        texts = {
            "vehicle_id": record.get("vehicle_id") or "",
            "track": f"#{track}" if track not in (None, "") else "",
            "plate_reading": reading,
            "ocr_method": "" if record.get("ocr_method") in (None, "none") else str(record.get("ocr_method")),
            "association": _ASSOCIATION_LABELS.get(association, association.capitalize()),
            "watchlist": "Watchlist hit" if record.get("watchlist_hit") else "No",
        }
        for key, label in self.detail_values.items():
            label.setText(texts.get(key) or _EMPTY)
        theme.set_tone(self.detail_values["watchlist"], "danger" if record.get("watchlist_hit") else "")
        lines: List[str] = []
        if observation is not None and self.store is not None:
            lines = observation_detail_lines(self.store, {**observation, "kind": "observation"})
        self.detail_text.setText("\n".join(lines))
