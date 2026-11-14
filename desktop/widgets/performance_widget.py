"""
Performance Monitoring Widget

Shows real-time performance metrics for smooth operation monitoring.
"""

import logging
from typing import Optional, Dict
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QWidget, QVBoxLayout, QLabel, QProgressBar, QSizePolicy
from PyQt6.QtCore import Qt, QTimer

from desktop import icons, theme

logger = logging.getLogger(__name__)


class PerformanceWidget(QWidget):
    """
    Widget showing real-time performance metrics.
    
    Displays:
    - Video FPS and processing speed
    - Detection performance metrics
    - Memory and CPU usage indicators
    - OCR cache efficiency
    """
    
    def __init__(self, parent=None):
        super().__init__(parent)
        
        self.video_pane = None
        self.detection_thread = None
        self.capture_thread = None
        
        # Update timer
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.update_metrics)
        self.update_timer.start(1000)  # Update every second
        
        self._setup_ui()
    
    def _setup_ui(self):
        """One horizontal strip: icon, caption and value per metric, divided by hairlines."""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._strip = layout

        self.fps_label, _ = self._add_metric("video", "Video Feed")
        self.processing_label, _ = self._add_metric("gear", "Detection Pipeline")
        self.cache_label, _ = self._add_metric("database", "Cache")
        self.memory_label, self.memory_bar = self._add_metric("chip", "Memory Usage", meter_max=100)
        self.queue_label, self.queue_bar = self._add_metric("queue", "Processing Queue", meter_max=1)

        # Overall health: a state dot and the existing status summary
        health = QWidget()
        health.setMinimumWidth(130)
        health.setMaximumWidth(230)
        row = QHBoxLayout(health)
        row.setContentsMargins(16, 0, 12, 0)
        row.setSpacing(8)
        self.status_dot = QFrame()
        self.status_dot.setProperty("role", "dot")
        self.status_dot.setProperty("tone", "muted")
        self.status_dot.setFixedSize(8, 8)
        row.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self._status_tone = "muted"
        self.status_label = QLabel("Starting")
        self.status_label.setProperty("role", "caption")
        self.status_label.setWordWrap(True)
        self.status_label.setToolTip("Health of the video feed, detection pipeline and capture")
        row.addWidget(self.status_label, 1)
        self._add_block(health, stretch=1)

    def _add_block(self, widget: QWidget, stretch: int = 1) -> None:
        if self._strip.count():
            divider = QFrame()
            divider.setProperty("role", "vsep")
            divider.setFixedHeight(46)
            self._strip.addWidget(divider, 0, Qt.AlignmentFlag.AlignVCenter)
        self._strip.addWidget(widget, stretch)

    def _add_metric(self, icon_name: str, caption: str, meter_max: int = 0):
        """Icon beside caption-over-value; returns (value label, meter or None)."""
        block = QWidget()
        block.setMinimumWidth(96)
        row = QHBoxLayout(block)
        row.setContentsMargins(16, 0, 12, 0)
        row.setSpacing(12)
        glyph = QLabel()
        glyph.setPixmap(icons.pixmap(icon_name, theme.TEXT_2, 22))
        glyph.setFixedWidth(22)
        row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self._glyphs = getattr(self, "_glyphs", []) + [glyph]
        column = QVBoxLayout()
        column.setSpacing(3)
        column.addStretch(1)
        caption_label = QLabel(caption)
        caption_label.setProperty("role", "caption")
        value = QLabel("--")
        value.setProperty("role", "value")
        value.setMinimumWidth(40)
        column.addWidget(caption_label)
        column.addWidget(value)
        meter = None
        if meter_max:
            meter = QProgressBar()
            meter.setProperty("meter", True)
            meter.setRange(0, meter_max)
            meter.setValue(0)
            meter.setTextVisible(False)
            meter.setMaximumWidth(150)
            column.addWidget(meter)
        column.addStretch(1)
        row.addLayout(column, 1)
        self._add_block(block)
        return value, meter

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # On narrow windows the icons go first, so captions and values keep their room
        show = self.width() >= 900
        for glyph in getattr(self, "_glyphs", []):
            glyph.setVisible(show)

    @staticmethod
    def _set_level(meter: QProgressBar, level: str) -> None:
        if meter.property("level") != level:
            meter.setProperty("level", level)
            meter.style().unpolish(meter)
            meter.style().polish(meter)

    @staticmethod
    def _value_tone(label: QLabel, level: str) -> None:
        """Colour a value only when its state warrants it (normal text when fine)."""
        theme.set_tone(label, {"warn": "warning", "bad": "danger"}.get(level, ""))

    def connect_components(self, video_pane=None, detection_thread=None, capture_thread=None):
        """Connect to components for monitoring."""
        self.video_pane = video_pane
        self.detection_thread = detection_thread
        self.capture_thread = capture_thread
        
        logger.info("Performance monitor connected to components")
    
    def update_metrics(self):
        """Update all performance metrics."""
        try:
            # Update video performance
            self._update_video_metrics()
            
            # Update detection performance
            self._update_detection_metrics()
            
            # Update system metrics
            self._update_system_metrics()
            
            # Update status
            self._update_status()
            
        except Exception as e:
            logger.warning(f"Error updating performance metrics: {e}")
    
    def _update_video_metrics(self):
        """Update video feed performance metrics."""
        try:
            if self.video_pane:
                stats = getattr(self.video_pane, 'get_performance_stats', lambda: {})()
                fps = stats.get('current_fps', 0)

                self.fps_label.setText(f"{fps:.1f} FPS")

                # Same thresholds as before: 25+ good, 15+ acceptable, below that poor
                # (only flagged while some camera is actually on the wall)
                level = "good" if fps >= 25 else ("warn" if fps >= 15 else "bad")
                self._value_tone(self.fps_label, level if stats.get('active_overlays', 1) else "")
            else:
                self.fps_label.setText("No video")
                self._value_tone(self.fps_label, "")
        except Exception as e:
            logger.debug(f"Video metrics error: {e}")

    def _update_detection_metrics(self):
        """Update detection pipeline performance metrics."""
        try:
            if self.detection_thread and hasattr(self.detection_thread, 'get_performance_stats'):
                stats = self.detection_thread.get_performance_stats()

                # Processing time
                avg_time = stats.get('avg_processing_time', 0) * 1000  # Convert to ms
                self.processing_label.setText(f"{avg_time:.1f} ms")
                self.processing_label.setToolTip("Processing time per detection pass")

                # Same thresholds as before: 33 ms good (30 fps), 66 ms acceptable (15 fps)
                self._value_tone(self.processing_label,
                                 "good" if avg_time <= 33 else ("warn" if avg_time <= 66 else "bad"))

                # Cache efficiency
                cache_size = stats.get('cache_size', 0)
                tracked_vehicles = stats.get('tracked_vehicles', 0)
                self.cache_label.setText(f"{cache_size} OCR, {tracked_vehicles} vehicles")
                self.cache_label.setToolTip(f"{cache_size} cached OCR results, {tracked_vehicles} tracked vehicles")

            else:
                self.processing_label.setText("No detection")
                self._value_tone(self.processing_label, "")
                self.cache_label.setText("--")
        except Exception as e:
            logger.debug(f"Detection metrics error: {e}")

    def _update_system_metrics(self):
        """Update system resource metrics."""
        try:
            # Memory usage (simplified)
            import psutil
            memory_percent = psutil.virtual_memory().percent
            self.memory_label.setText(f"{memory_percent:.1f}%")
            self.memory_bar.setValue(int(round(memory_percent)))
            self._set_level(self.memory_bar, "bad" if memory_percent >= 90 else "")

            # Queue status
            if (self.detection_thread and
                hasattr(self.detection_thread, '_frame_queue')):
                queue_size = self.detection_thread._frame_queue.qsize()
                queue_max = self.detection_thread._QUEUE_MAXSIZE
                self.queue_label.setText(f"{queue_size} / {queue_max}")
                self.queue_bar.setRange(0, max(1, int(queue_max)))
                self.queue_bar.setValue(min(int(queue_size), max(1, int(queue_max))))
            else:
                self.queue_label.setText("--")
                self.queue_bar.setValue(0)

        except ImportError:
            # psutil not available
            self.memory_label.setText("N/A")
            self.memory_bar.setValue(0)
            self.queue_label.setText("--")
        except Exception as e:
            logger.debug(f"System metrics error: {e}")
    
    def _update_status(self):
        """Update overall status."""
        if getattr(self, "_alert_active", False):
            return                                   # an alert is on display; it clears itself
        try:
            parts = []
            tone = "muted"

            # Video feed: the same check as before (a warning at 10 FPS or less)
            if self.video_pane and hasattr(self.video_pane, '_current_fps'):
                fps = getattr(self.video_pane, '_current_fps', 0)
                if fps > 10:
                    parts.append("Video OK")
                else:
                    parts.append("Video below 10 FPS")
                    tone = "warning"
            else:
                parts.append("Video not connected")

            detecting = bool(self.detection_thread and getattr(self.detection_thread, '_is_running', False))
            parts.append("Detection running" if detecting else "Detection idle")
            capturing = bool(self.capture_thread and getattr(self.capture_thread, '_is_running', False))
            parts.append("Capture running" if capturing else "Capture idle")

            # Which processor the AI runs on - and a warning when a graphics card sits unused
            monitor = getattr(self.detection_thread, 'monitor', None)
            if monitor is not None and hasattr(monitor, 'ai_device'):
                if getattr(monitor, 'gpu_unused', False):
                    parts.append("AI on CPU - NVIDIA GPU not in use (run Install_Sentrix.bat)")
                    tone = "warning"
                else:
                    parts.append(f"AI on {monitor.ai_device}")

            self.status_label.setText("  \u00b7  ".join(parts))
            theme.set_tone(self.status_label, tone)
            theme.set_tone(self.status_dot, tone if tone != "muted" else ("success" if detecting else "muted"))

        except Exception as e:
            self.status_label.setText("Status unavailable")
            theme.set_tone(self.status_label, "danger")
            theme.set_tone(self.status_dot, "danger")
            logger.debug(f"Status update error: {e}")

    def show_performance_alert(self, message: str, alert_type: str = "warning"):
        """Show a performance alert for five seconds."""
        tone = {"info": "accent", "warning": "warning", "error": "danger", "success": "success"}.get(alert_type, "warning")
        self._alert_active = True
        self.status_label.setText(message)
        theme.set_tone(self.status_label, tone)
        theme.set_tone(self.status_dot, tone if tone in ("success", "warning", "danger") else "muted")

        def clear():
            self._alert_active = False
            self._update_status()
        QTimer.singleShot(5000, clear)

    def get_performance_summary(self) -> Dict:
        """Get current performance summary with enhanced metrics."""
        summary = {
            'video_fps': 0,
            'processing_time_ms': 0,
            'cache_efficiency': 0,
            'memory_usage_percent': 0,
            'queue_utilization': 0,
            'overall_status': 'unknown',
            'recommendations': []
        }
        
        try:
            if self.video_pane:
                stats = getattr(self.video_pane, 'get_performance_stats', lambda: {})()
                summary['video_fps'] = stats.get('current_fps', 0)
            
            if self.detection_thread and hasattr(self.detection_thread, 'get_performance_stats'):
                stats = self.detection_thread.get_performance_stats()
                summary['processing_time_ms'] = stats.get('avg_processing_time', 0) * 1000
                summary['cache_efficiency'] = stats.get('cache_size', 0)
            
            # Performance recommendations
            if summary['video_fps'] < 15:
                summary['recommendations'].append("Consider reducing video resolution")
            if summary['processing_time_ms'] > 100:
                summary['recommendations'].append("OCR processing may be bottleneck")
            
            # Overall status with enhanced criteria
            if summary['video_fps'] > 25 and summary['processing_time_ms'] < 33:
                summary['overall_status'] = 'excellent'
            elif summary['video_fps'] > 15 and summary['processing_time_ms'] < 66:
                summary['overall_status'] = 'good'
            elif summary['video_fps'] > 10 and summary['processing_time_ms'] < 100:
                summary['overall_status'] = 'fair'
            else:
                summary['overall_status'] = 'poor'
                
        except Exception as e:
            logger.warning(f"Error generating enhanced performance summary: {e}")
        
        return summary