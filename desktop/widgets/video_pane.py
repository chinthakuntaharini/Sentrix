"""
Video Pane Widget

Displays the live video feed with real-time detection overlays.
Optimized for 30+ FPS smooth, lag-free performance via decoupled rendering.
"""

import logging
import time
from typing import Optional, List, Dict, Any
import numpy as np
import cv2
from PyQt6.QtWidgets import QWidget, QLabel, QVBoxLayout, QHBoxLayout
from PyQt6.QtCore import Qt, pyqtSlot, QTimer
from PyQt6.QtGui import QImage, QPixmap, QFont

logger = logging.getLogger(__name__)


class VideoPane(QWidget):
    """
    Widget for displaying live video feeds with high-framerate rendering and HUD overlays.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

        self.current_frame = None
        self.fps_counter = 0
        self.overlay_mode = "boxes"

        # Active detection overlay state (updated asynchronously by DetectionThread)
        self._active_detections: List[Dict[str, Any]] = []
        self._last_detection_receipt_time = 0.0

        # Performance optimizations
        self._last_widget_size = None
        self._scaled_pixmap_cache = None
        self._frame_cache_valid = False

        # Real FPS tracking with sliding window
        self._fps_timestamps: list = []
        self._last_fps_display_time = 0.0
        self._current_fps = 0.0

        # Throttled UI update timer
        self._update_timer = QTimer()
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._delayed_fps_update)
        self._pending_fps_update = False

        self._setup_ui()

    def _setup_ui(self):
        """Set up the video pane UI."""
        layout = QVBoxLayout()
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.setLayout(layout)

        # Main video display label
        self.video_label = QLabel()
        self.video_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_label.setStyleSheet("""
            QLabel {
                border: 1px solid #cccccc;
                border-radius: 4px;
                background-color: #1a1a1a;
                color: #888888;
                font-size: 14px;
            }
        """)
        self.video_label.setMinimumSize(640, 480)
        self.video_label.setScaledContents(False)
        self.video_label.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        layout.addWidget(self.video_label)

        # Compact status bar
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)

        self.fps_label = QLabel("FPS: --")
        self.fps_label.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        self.fps_label.setStyleSheet("color: #2e7d32; padding: 2px;")
        self.fps_label.setFixedWidth(80)

        self.status_label = QLabel("Status: Ready")
        self.status_label.setFont(QFont("Segoe UI", 9))
        self.status_label.setStyleSheet("color: #666666; padding: 2px;")

        status_layout.addWidget(self.fps_label)
        status_layout.addStretch()
        status_layout.addWidget(self.status_label)

        layout.addLayout(status_layout)
        self.show_placeholder("No camera feed active")

        logger.debug("VideoPane initialized for high FPS decoupled rendering")

    @pyqtSlot(list)
    def update_detections(self, detections: List[Dict[str, Any]]):
        """
        Asynchronously update active detection bounding boxes and recognized plates.
        """
        self._active_detections = detections
        self._last_detection_receipt_time = time.time()

    @pyqtSlot(object)
    def update_raw_frame(self, raw_frame: np.ndarray):
        """
        Render a live camera frame at 30+ FPS directly with overlaid detection HUD.
        """
        if raw_frame is None or raw_frame.size == 0:
            return

        try:
            # Render HUD overlay on frame if overlay mode is enabled
            now = time.time()
            if self.overlay_mode != 'off' and self._active_detections:
                # Keep detections active for 2.0s so moving vehicles remain highlighted smoothly
                valid_dets = [d for d in self._active_detections if (now - d.get('timestamp', now)) < 2.0]
                if valid_dets:
                    display_frame = self._draw_hud_overlays(raw_frame.copy(), valid_dets)
                else:
                    display_frame = raw_frame
            else:
                display_frame = raw_frame

            self._render_frame_to_label(display_frame)
            self._update_fps_counter()

        except Exception as e:
            logger.error(f"Error in update_raw_frame: {e}")

    @pyqtSlot(object)
    def update_frame(self, annotated_frame: np.ndarray):
        """Fallback method for direct annotated frame rendering."""
        if annotated_frame is None or annotated_frame.size == 0:
            return
        self._render_frame_to_label(annotated_frame)
        self._update_fps_counter()

    def _draw_hud_overlays(self, frame: np.ndarray, detections: List[Dict[str, Any]]) -> np.ndarray:
        """
        Draw anti-aliased, crisp HUD bounding boxes and badges on a frame.
        """
        fh, fw = frame.shape[:2]

        for det in detections:
            bbox = det.get('bbox')
            if not bbox or len(bbox) != 4:
                continue

            x1, y1, x2, y2 = [int(v) for v in bbox]
            x1 = max(0, min(fw - 1, x1))
            y1 = max(0, min(fh - 1, y1))
            x2 = max(x1 + 1, min(fw, x2))
            y2 = max(y1 + 1, min(fh, y2))

            vtype = det.get('vehicle_type', 'vehicle').upper()
            plate = det.get('plate_number')
            plate_conf = det.get('plate_confidence', 0.0)
            is_watchlist = det.get('watchlist_hit', False)

            # Color scheme: Red for watchlist alert, Neon Green matching reference video
            if is_watchlist:
                box_color = (0, 0, 255)       # Red (BGR)
                badge_bg = (0, 0, 180)
            else:
                box_color = (0, 255, 64)      # Vibrant Neon Green (BGR)
                badge_bg = (0, 140, 40)

            # Draw vehicle bounding box with corner accents
            cv2.rectangle(frame, (x1, y1), (x2, y2), box_color, 1, cv2.LINE_AA)

            # Corner accents (reticle style from reference video)
            corner_len = min(24, max(8, (x2 - x1) // 4, (y2 - y1) // 4))
            if corner_len > 4:
                # Top-Left
                cv2.line(frame, (x1, y1), (x1 + corner_len, y1), box_color, 3, cv2.LINE_AA)
                cv2.line(frame, (x1, y1), (x1, y1 + corner_len), box_color, 3, cv2.LINE_AA)
                # Top-Right
                cv2.line(frame, (x2, y1), (x2 - corner_len, y1), box_color, 3, cv2.LINE_AA)
                cv2.line(frame, (x2, y1), (x2, y1 + corner_len), box_color, 3, cv2.LINE_AA)
                # Bottom-Left
                cv2.line(frame, (x1, y2), (x1 + corner_len, y2), box_color, 3, cv2.LINE_AA)
                cv2.line(frame, (x1, y2), (x1, y2 - corner_len), box_color, 3, cv2.LINE_AA)
                # Bottom-Right
                cv2.line(frame, (x2, y2), (x2 - corner_len, y2), box_color, 3, cv2.LINE_AA)
                cv2.line(frame, (x2, y2), (x2, y2 - corner_len), box_color, 3, cv2.LINE_AA)

            # Floating License Plate Popup with Solid White Border
            plate_crop = det.get('plate_crop')
            if plate_crop is not None and isinstance(plate_crop, np.ndarray) and plate_crop.size > 0:
                pch, pcw = plate_crop.shape[:2]
                ar = pcw / max(1.0, float(pch))
                popup_w = min(max(100, int((x2 - x1) * 0.75)), 260)
                popup_h = max(28, min(80, int(popup_w / max(1.5, ar))))
                popup_x1 = max(4, min(fw - popup_w - 4, (x1 + x2) // 2 - popup_w // 2))
                popup_y1 = y1 - popup_h - 10
                if popup_y1 < 4:
                    popup_y1 = min(fh - popup_h - 4, y2 + 8)
                popup_x2 = popup_x1 + popup_w
                popup_y2 = popup_y1 + popup_h

                cv2.rectangle(frame, (popup_x1, popup_y1), (popup_x2, popup_y2), (255, 255, 255), 3, cv2.LINE_AA)
                try:
                    inner_w, inner_h = popup_x2 - popup_x1 - 6, popup_y2 - popup_y1 - 6
                    if inner_w > 0 and inner_h > 0:
                        scaled_crop = cv2.resize(plate_crop, (inner_w, inner_h), interpolation=cv2.INTER_LINEAR)
                        frame[popup_y1 + 3:popup_y2 - 3, popup_x1 + 3:popup_x2 - 3] = scaled_crop
                except Exception:
                    pass

            # Header badge text
            if self.overlay_mode == 'boxes':
                if plate:
                    conf_pct = int(plate_conf * 100) if plate_conf > 0 else 90
                    label_text = f" {vtype} | {plate} ({conf_pct}%) "
                else:
                    label_text = f" {vtype} "

                (tw, th), baseline = cv2.getTextSize(label_text, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 1)
                
                # Badge background above box
                badge_y1 = max(0, y1 - th - 8)
                badge_y2 = y1
                badge_x2 = min(fw, x1 + tw + 4)

                cv2.rectangle(frame, (x1, badge_y1), (badge_x2, badge_y2), (0, 0, 0), -1)
                cv2.rectangle(frame, (x1, badge_y1), (badge_x2, badge_y2), (255, 255, 255), 1, cv2.LINE_AA)

                # Text inside badge
                cv2.putText(
                    frame, label_text, (x1 + 2, y1 - 4),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA
                )

        return frame

    def _render_frame_to_label(self, frame: np.ndarray):
        """Convert numpy frame to QPixmap with zero-copy BGR888 and update video_label."""
        h, w, c = frame.shape
        current_size = self.video_label.size()
        bytes_per_line = c * w
        
        # Direct zero-copy BGR888 QImage construction
        qt_image = QImage(
            frame.data,
            w, h,
            bytes_per_line,
            QImage.Format.Format_BGR888
        )

        pixmap = QPixmap.fromImage(qt_image)
        if current_size.width() > 0 and current_size.height() > 0:
            scaled = pixmap.scaled(
                current_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation
            )
            self.video_label.setPixmap(scaled)
        else:
            self.video_label.setPixmap(pixmap)

        self.current_frame = frame

    def _update_fps_counter(self):
        """Update FPS counter with sliding window."""
        try:
            now = time.monotonic()
            self._fps_timestamps.append(now)
            cutoff = now - 1.5
            self._fps_timestamps = [t for t in self._fps_timestamps if t > cutoff]

            if self._fps_timestamps:
                self._current_fps = len(self._fps_timestamps) / 1.5

            if now - self._last_fps_display_time > 0.25 and not self._pending_fps_update:
                self._pending_fps_update = True
                self._update_timer.start(50)

        except Exception as e:
            logger.debug(f"FPS counter error: {e}")

    def _delayed_fps_update(self):
        """Update FPS display label."""
        try:
            self.fps_label.setText(f"FPS: {self._current_fps:.1f}")
            self._last_fps_display_time = time.monotonic()
            self._pending_fps_update = False
        except Exception:
            pass

    def resizeEvent(self, event):
        """Handle widget resize."""
        super().resizeEvent(event)
        self._frame_cache_valid = False

    def show_placeholder(self, message: str = "No feed"):
        """Show placeholder message when no video is playing."""
        try:
            self.video_label.clear()
            self.video_label.setText(f"\n\n{message}")
            self.video_label.setStyleSheet("""
                QLabel {
                    border: 1px solid #cccccc;
                    border-radius: 4px;
                    background-color: #1f1f1f;
                    color: #999999;
                    font-size: 14px;
                }
            """)
            self.fps_label.setText("FPS: --")
            self._active_detections = []
        except Exception as e:
            logger.error(f"Error showing placeholder: {e}")

    def set_overlay_mode(self, mode: str):
        """Set detection overlay mode: 'boxes', 'minimal', 'off'."""
        if mode in ["boxes", "minimal", "off"]:
            self.overlay_mode = mode
            logger.info(f"Overlay mode set to: {mode}")

    def show_banner(self, message: str, color: str = "orange"):
        """Show a status banner message."""
        try:
            color_style = {
                "red": "color: #d32f2f; font-weight: bold;",
                "orange": "color: #f57c00; font-weight: bold;",
                "green": "color: #388e3c; font-weight: bold;",
            }.get(color, "color: #f57c00; font-weight: bold;")
            self.status_label.setText(f"[WARN]  {message}")
            self.status_label.setStyleSheet(f"{color_style} padding: 2px;")
        except Exception:
            pass

    def clear_banner(self):
        """Clear status banner."""
        try:
            self.status_label.setText("Status: Active")
            self.status_label.setStyleSheet("color: #388e3c; padding: 2px; font-weight: bold;")
        except Exception:
            pass

    def get_performance_stats(self) -> dict:
        """Return performance statistics."""
        return {
            'current_fps': self._current_fps,
            'widget_size': self.video_label.size().width() if self.video_label else 0,
            'active_overlays': len(self._active_detections),
        }
