"""
Video Pane Widget

Displays the live video feed with detection overlays.
Optimized for smooth, lag-free performance.
"""

import logging
import time
import numpy as np
from typing import Optional
from PyQt6.QtWidgets import QWidget, QLabel, QVBoxLayout, QHBoxLayout
from PyQt6.QtCore import Qt, pyqtSlot, QTimer
from PyQt6.QtGui import QImage, QPixmap, QFont, QPainter, QPen, QColor

logger = logging.getLogger(__name__)

class VideoPane(QWidget):
    """
    Widget for displaying the live video feed with detection annotations.
    
    Performance Optimizations:
    - Efficient frame scaling with caching
    - Reduced UI update frequency
    - Optimized QImage creation
    - Smart FPS calculation
    """
    
    def __init__(self, parent=None):
        super().__init__(parent)

        self.current_frame = None
        self.fps_counter = 0
        self.overlay_mode = "boxes"

        # Performance optimization - cache scaled sizes and improve efficiency
        self._last_widget_size = None
        self._scaled_pixmap_cache = None
        self._frame_cache_valid = False
        self._frame_update_counter = 0

        # Real FPS tracking with efficient sliding window
        self._fps_timestamps: list = []
        self._last_fps_display_time = 0
        self._current_fps = 0.0
        
        # UI update throttling to prevent lag
        self._update_timer = QTimer()
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._delayed_fps_update)
        self._pending_fps_update = False

        self._setup_ui()
    
    def _setup_ui(self):
        """Set up the video pane UI with optimizations."""
        layout = QVBoxLayout()
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)
        self.setLayout(layout)

        # Main video display label - optimized settings
        self.video_label = QLabel()
        self.video_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_label.setStyleSheet("""
            QLabel {
                border: 1px solid #cccccc;
                border-radius: 4px;
                background-color: #f8f8f8;
                color: #666666;
                font-size: 14px;
            }
        """)
        self.video_label.setMinimumSize(640, 480)
        self.video_label.setScaledContents(False)
        
        # Enable smooth pixmap transformations
        self.video_label.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

        layout.addWidget(self.video_label)

        # Compact status bar
        status_layout = QHBoxLayout()
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(8)

        self.fps_label = QLabel("FPS: --")
        self.fps_label.setFont(QFont("Arial", 9, QFont.Weight.Bold))
        self.fps_label.setStyleSheet("color: #2e7d32; padding: 2px;")
        self.fps_label.setFixedWidth(70)

        self.status_label = QLabel("Status: Ready")
        self.status_label.setFont(QFont("Arial", 9))
        self.status_label.setStyleSheet("color: #666666; padding: 2px;")

        status_layout.addWidget(self.fps_label)
        status_layout.addStretch()
        status_layout.addWidget(self.status_label)

        layout.addLayout(status_layout)

        # Show placeholder after all widgets exist
        self.show_placeholder("No camera feed active")

        logger.debug("Optimized video pane UI initialized")
    
    @pyqtSlot(object)
    def update_frame(self, annotated_frame: np.ndarray):
        """
        Update the video display with a new frame.
        
        Performance optimizations:
        - Efficient BGR->RGB conversion
        - Smart scaling with caching
        - Reduced memory allocations
        """
        try:
            if annotated_frame is None or annotated_frame.size == 0:
                return
            
            # Fast BGR to RGB conversion using array slicing
            height, width, channels = annotated_frame.shape
            if channels == 3:
                rgb_frame = annotated_frame[:, :, ::-1]  # BGR->RGB
            else:
                rgb_frame = annotated_frame
            
            # Check if we need to rescale (cache optimization)
            current_size = self.video_label.size()
            if (self._last_widget_size != current_size or 
                not self._frame_cache_valid):
                
                # Create QImage efficiently
                bytes_per_line = channels * width
                qt_image = QImage(
                    rgb_frame.data.tobytes(),
                    width,
                    height,
                    bytes_per_line,
                    QImage.Format.Format_RGB888
                )
                
                # Scale with high-quality but fast transformation
                pixmap = QPixmap.fromImage(qt_image)
                
                # Smart scaling - only if necessary
                if (pixmap.width() != current_size.width() or 
                    pixmap.height() != current_size.height()):
                    
                    self._scaled_pixmap_cache = pixmap.scaled(
                        current_size,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.FastTransformation  # Faster than SmoothTransformation
                    )
                else:
                    self._scaled_pixmap_cache = pixmap
                
                self._last_widget_size = current_size
                self._frame_cache_valid = True
                
            else:
                # Use cached scaling parameters, just update image data
                bytes_per_line = channels * width  
                qt_image = QImage(
                    rgb_frame.data.tobytes(),
                    width,
                    height,
                    bytes_per_line,
                    QImage.Format.Format_RGB888
                )
                
                pixmap = QPixmap.fromImage(qt_image)
                self._scaled_pixmap_cache = pixmap.scaled(
                    current_size,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation
                )
            
            # Update display
            self.video_label.setPixmap(self._scaled_pixmap_cache)
            self.current_frame = annotated_frame

            # Efficient FPS calculation with throttled updates
            self._update_fps_counter()
            
        except Exception as e:
            logger.error(f"Error updating video frame: {e}")
            self.show_placeholder("Error displaying frame")
    
    def _update_fps_counter(self):
        """Efficiently update FPS counter with throttling."""
        try:
            now = time.monotonic()
            
            # Add timestamp and clean old ones (efficient sliding window)
            self._fps_timestamps.append(now)
            cutoff_time = now - 2.0
            
            # Use list comprehension for speed
            self._fps_timestamps = [t for t in self._fps_timestamps if t > cutoff_time]
            
            # Calculate FPS
            fps = len(self._fps_timestamps) / 2.0
            self._current_fps = fps
            
            # Throttle UI updates to prevent lag (update max once per 200ms)
            if (now - self._last_fps_display_time > 0.2 and 
                not self._pending_fps_update):
                self._pending_fps_update = True
                self._update_timer.start(50)  # Small delay for batching
                
        except Exception as e:
            logger.warning(f"FPS counter error: {e}")
    
    def _delayed_fps_update(self):
        """Update FPS display with batching to reduce UI lag."""
        try:
            self.fps_label.setText(f"FPS: {self._current_fps:.1f}")
            self._last_fps_display_time = time.monotonic()
            self._pending_fps_update = False
        except Exception as e:
            logger.warning(f"FPS display error: {e}")
    
    def resizeEvent(self, event):
        """Handle resize events efficiently."""
        super().resizeEvent(event)
        # Invalidate cache when widget is resized
        self._frame_cache_valid = False
        self._scaled_pixmap_cache = None
    
    def show_placeholder(self, message: str = "No feed"):
        """Show a placeholder message when no video is active."""
        try:
            self.video_label.clear()
            if "initializing" in message.lower() or "loading" in message.lower():
                # Show loading animation for initialization
                self.video_label.setText(f"🔄\n\n{message}\n\nPlease wait...")
                self.video_label.setStyleSheet("""
                    QLabel {
                        border: 2px solid #4CAF50;
                        border-radius: 8px;
                        background-color: #f8fff8;
                        color: #2e7d32;
                        font-size: 14px;
                        font-weight: bold;
                    }
                """)
            elif "error" in message.lower():
                # Show error state
                self.video_label.setText(f"❌\n\n{message}")
                self.video_label.setStyleSheet("""
                    QLabel {
                        border: 2px solid #f44336;
                        border-radius: 8px;
                        background-color: #fff8f8;
                        color: #d32f2f;
                        font-size: 14px;
                        font-weight: bold;
                    }
                """)
            else:
                # Default placeholder
                self.video_label.setText(f"📹\n\n{message}")
                self.video_label.setStyleSheet("""
                    QLabel {
                        border: 1px solid #cccccc;
                        border-radius: 4px;
                        background-color: #f8f8f8;
                        color: #666666;
                        font-size: 14px;
                    }
                """)
            self.fps_label.setText("FPS: --")
            self._frame_cache_valid = False
            
        except Exception as e:
            logger.error(f"Error showing placeholder: {e}")

    def show_initialization_progress(self, step: str, progress: int, total: int):
        """Show initialization progress to user."""
        try:
            progress_bar = "█" * int((progress / total) * 20) + "░" * (20 - int((progress / total) * 20))
            self.show_placeholder(f"System Initializing...\n\n{step}\n\n[{progress_bar}] {progress}/{total}")
        except Exception as e:
            logger.error(f"Error showing initialization progress: {e}")

    def show_system_status(self, status: str, status_type: str = "info"):
        """Show system status messages."""
        try:
            icons = {
                "info": "ℹ️",
                "success": "✅", 
                "warning": "⚠️",
                "error": "❌",
                "loading": "🔄"
            }
            
            colors = {
                "info": "#2196F3",
                "success": "#4CAF50",
                "warning": "#FF9800", 
                "error": "#F44336",
                "loading": "#9C27B0"
            }
            
            icon = icons.get(status_type, "ℹ️")
            color = colors.get(status_type, "#666666")
            
            self.status_label.setText(f"{icon} {status}")
            self.status_label.setStyleSheet(f"color: {color}; font-weight: bold; padding: 2px;")
            
        except Exception as e:
            logger.error(f"Error showing system status: {e}")
    
    def set_overlay_mode(self, mode: str):
        """Set the detection overlay display mode."""
        if mode in ["boxes", "minimal", "off"]:
            self.overlay_mode = mode
            logger.info(f"Overlay mode set to: {mode}")
        else:
            logger.warning(f"Invalid overlay mode: {mode}")
    
    def show_banner(self, message: str, color: str = "orange"):
        """Show a temporary banner message."""
        try:
            self.status_label.setText(f"⚠️ {message}")
            
            color_style = {
                "red": "color: #d32f2f; font-weight: bold;",
                "orange": "color: #f57c00; font-weight: bold;", 
                "green": "color: #388e3c; font-weight: bold;",
                "yellow": "color: #f9a825; font-weight: bold;"
            }.get(color, "color: #f57c00; font-weight: bold;")
            
            self.status_label.setStyleSheet(f"{color_style} padding: 2px;")
            
        except Exception as e:
            logger.error(f"Error showing banner: {e}")
    
    def clear_banner(self):
        """Clear any displayed banner."""
        try:
            self.status_label.setText("Status: Active")
            self.status_label.setStyleSheet("color: #388e3c; padding: 2px; font-weight: bold;")
            
        except Exception as e:
            logger.error(f"Error clearing banner: {e}")
    
    def get_performance_stats(self) -> dict:
        """Get current performance statistics."""
        return {
            'current_fps': self._current_fps,
            'cache_valid': self._frame_cache_valid,
            'widget_size': self.video_label.size().width() if self.video_label else 0,
            'timestamps_count': len(self._fps_timestamps)
        }