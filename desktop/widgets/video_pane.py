"""
Video Pane Widget

Displays the live video feed with detection overlays.
"""

import logging
import time
import numpy as np
from typing import Optional
from PyQt6.QtWidgets import QWidget, QLabel, QVBoxLayout, QHBoxLayout
from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtGui import QImage, QPixmap, QFont, QPainter, QPen, QColor

logger = logging.getLogger(__name__)

class VideoPane(QWidget):
    """
    Widget for displaying the live video feed with detection annotations.
    """
    
    def __init__(self, parent=None):
        super().__init__(parent)

        self.current_frame = None
        self.fps_counter = 0
        self.overlay_mode = "boxes"

        # Real FPS tracking
        self._fps_timestamps: list = []

        self._setup_ui()
    
    def _setup_ui(self):
        """Set up the video pane UI."""
        layout = QVBoxLayout()
        self.setLayout(layout)

        # Main video display label
        self.video_label = QLabel()
        self.video_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_label.setStyleSheet("""
            QLabel {
                border: 2px solid #cccccc;
                border-radius: 8px;
                background-color: #f8f8f8;
                color: #666666;
                font-size: 16px;
            }
        """)
        self.video_label.setMinimumSize(640, 480)
        self.video_label.setScaledContents(False)

        layout.addWidget(self.video_label)

        # Status bar with FPS and connection info
        status_layout = QHBoxLayout()

        self.fps_label = QLabel("FPS: --")
        self.fps_label.setFont(QFont("Arial", 10))
        self.fps_label.setStyleSheet("color: #666666; padding: 2px;")

        self.status_label = QLabel("Status: Ready")
        self.status_label.setFont(QFont("Arial", 10))
        self.status_label.setStyleSheet("color: #666666; padding: 2px;")

        status_layout.addWidget(self.fps_label)
        status_layout.addStretch()
        status_layout.addWidget(self.status_label)

        layout.addLayout(status_layout)

        # Show placeholder after all widgets exist
        self.show_placeholder("No camera feed active")

        logger.debug("Video pane UI initialized")
    
    @pyqtSlot(object)
    def update_frame(self, annotated_frame: np.ndarray):
        """
        Update the video display with a new frame.
        
        Args:
            annotated_frame: BGR numpy array with detection overlays
        """
        try:
            if annotated_frame is None or annotated_frame.size == 0:
                logger.warning("Received empty frame")
                return
            
            # Convert BGR to RGB
            rgb_frame = annotated_frame[:, :, ::-1].copy()
            
            # Convert to QImage
            height, width, channels = rgb_frame.shape
            bytes_per_line = channels * width
            
            qt_image = QImage(
                rgb_frame.data,
                width,
                height,
                bytes_per_line,
                QImage.Format.Format_RGB888
            )
            
            # Scale to fit the widget while preserving aspect ratio
            pixmap = QPixmap.fromImage(qt_image)
            scaled_pixmap = pixmap.scaled(
                self.video_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            
            self.video_label.setPixmap(scaled_pixmap)
            self.current_frame = annotated_frame

            # Real FPS tracking — sliding 2-second window
            now = time.monotonic()
            self._fps_timestamps.append(now)
            self._fps_timestamps = [t for t in self._fps_timestamps if now - t <= 2.0]
            fps = len(self._fps_timestamps) / 2.0
            self.fps_label.setText(f"FPS: {fps:.1f}")
            
            logger.debug(f"Updated video frame: {width}x{height}")
            
        except Exception as e:
            logger.error(f"Error updating video frame: {e}", exc_info=True)
            self.show_placeholder("Error displaying frame")
    
    def show_placeholder(self, message: str = "No feed"):
        """
        Show a placeholder message when no video is active.
        
        Args:
            message: Message to display
        """
        try:
            self.video_label.clear()
            self.video_label.setText(f"📹\n\n{message}")
            self.fps_label.setText("FPS: --")
            logger.debug(f"Showing placeholder: {message}")
            
        except Exception as e:
            logger.error(f"Error showing placeholder: {e}")
    
    def set_overlay_mode(self, mode: str):
        """
        Set the detection overlay display mode.
        
        Args:
            mode: "boxes", "minimal", or "off"
        """
        if mode in ["boxes", "minimal", "off"]:
            self.overlay_mode = mode
            logger.info(f"Overlay mode set to: {mode}")
        else:
            logger.warning(f"Invalid overlay mode: {mode}")
    
    def show_banner(self, message: str, color: str = "orange"):
        """
        Show a temporary banner message overlaid on the video.
        
        Args:
            message: Banner message
            color: Banner color ("red", "orange", "yellow")
        """
        try:
            # For now, just update the status label
            # In a full implementation, this would draw over the video frame
            self.status_label.setText(f"⚠️ {message}")
            
            color_style = {
                "red": "color: #cc0000;",
                "orange": "color: #ff6600;",
                "yellow": "color: #ccaa00;"
            }.get(color, "color: #ff6600;")
            
            self.status_label.setStyleSheet(f"{color_style} padding: 2px; font-weight: bold;")
            
            logger.info(f"Banner shown: {message}")
            
        except Exception as e:
            logger.error(f"Error showing banner: {e}")
    
    def clear_banner(self):
        """Clear any displayed banner."""
        try:
            self.status_label.setText("Status: Active")
            self.status_label.setStyleSheet("color: #666666; padding: 2px;")
            
        except Exception as e:
            logger.error(f"Error clearing banner: {e}")