"""
Performance Monitoring Widget

Shows real-time performance metrics for smooth operation monitoring.
"""

import logging
from typing import Optional, Dict
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QFont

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
        """Set up the performance monitoring UI."""
        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.setLayout(layout)
        
        # Title
        title_label = QLabel("Performance Monitor")
        title_label.setFont(QFont("Arial", 10, QFont.Weight.Bold))
        title_label.setStyleSheet("color: #333; padding: 2px;")
        layout.addWidget(title_label)
        
        # Video Performance Section
        video_layout = self._create_section_layout("Video Feed")
        layout.addLayout(video_layout)
        
        self.fps_label = QLabel("FPS: --")
        self.fps_bar = QProgressBar()
        self.fps_bar.setMaximum(60)
        self.fps_bar.setMinimum(0)
        self.fps_bar.setFixedHeight(15)
        
        video_layout.addWidget(self.fps_label)
        video_layout.addWidget(self.fps_bar)
        
        # Detection Performance Section
        detection_layout = self._create_section_layout("Detection Pipeline")
        layout.addLayout(detection_layout)
        
        self.processing_label = QLabel("Processing: --")
        self.processing_bar = QProgressBar()
        self.processing_bar.setMaximum(100)  # 100ms target
        self.processing_bar.setMinimum(0)
        self.processing_bar.setFixedHeight(15)
        
        self.cache_label = QLabel("Cache: --")
        
        detection_layout.addWidget(self.processing_label)
        detection_layout.addWidget(self.processing_bar)
        detection_layout.addWidget(self.cache_label)
        
        # System Resources Section
        system_layout = self._create_section_layout("System Resources")
        layout.addLayout(system_layout)
        
        self.memory_label = QLabel("Memory: --")
        self.queue_label = QLabel("Queue: --")
        
        system_layout.addWidget(self.memory_label)
        system_layout.addWidget(self.queue_label)
        
        # Status indicators
        self.status_label = QLabel("Status: Initializing...")
        self.status_label.setStyleSheet("color: #666; font-size: 9px; padding: 2px;")
        layout.addWidget(self.status_label)
        
        layout.addStretch()
    
    def _create_section_layout(self, title: str) -> QVBoxLayout:
        """Create a section layout with title."""
        section_layout = QVBoxLayout()
        section_layout.setSpacing(2)
        
        section_title = QLabel(title)
        section_title.setFont(QFont("Arial", 9, QFont.Weight.Bold))
        section_title.setStyleSheet("color: #555; padding: 1px;")
        section_layout.addWidget(section_title)
        
        return section_layout
    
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
                
                self.fps_label.setText(f"FPS: {fps:.1f}")
                self.fps_bar.setValue(int(fps))
                
                # Color coding for FPS
                if fps >= 25:
                    color = "#4CAF50"  # Green
                elif fps >= 15:
                    color = "#FF9800"  # Orange
                else:
                    color = "#F44336"  # Red
                
                self.fps_bar.setStyleSheet(f"""
                    QProgressBar::chunk {{ background-color: {color}; }}
                    QProgressBar {{ border: 1px solid #ccc; border-radius: 3px; }}
                """)
            else:
                self.fps_label.setText("FPS: No video")
                self.fps_bar.setValue(0)
        except Exception as e:
            logger.debug(f"Video metrics error: {e}")
    
    def _update_detection_metrics(self):
        """Update detection pipeline performance metrics."""
        try:
            if self.detection_thread and hasattr(self.detection_thread, 'get_performance_stats'):
                stats = self.detection_thread.get_performance_stats()
                
                # Processing time
                avg_time = stats.get('avg_processing_time', 0) * 1000  # Convert to ms
                self.processing_label.setText(f"Processing: {avg_time:.1f}ms")
                self.processing_bar.setValue(int(min(avg_time, 100)))
                
                # Color coding for processing time
                if avg_time <= 33:  # Good for 30fps
                    color = "#4CAF50"  # Green
                elif avg_time <= 66:  # Acceptable for 15fps
                    color = "#FF9800"  # Orange
                else:
                    color = "#F44336"  # Red
                
                self.processing_bar.setStyleSheet(f"""
                    QProgressBar::chunk {{ background-color: {color}; }}
                    QProgressBar {{ border: 1px solid #ccc; border-radius: 3px; }}
                """)
                
                # Cache efficiency
                cache_size = stats.get('cache_size', 0)
                tracked_vehicles = stats.get('tracked_vehicles', 0)
                self.cache_label.setText(f"Cache: {cache_size} OCR, {tracked_vehicles} vehicles")
                
            else:
                self.processing_label.setText("Processing: No detection")
                self.processing_bar.setValue(0)
                self.cache_label.setText("Cache: --")
        except Exception as e:
            logger.debug(f"Detection metrics error: {e}")
    
    def _update_system_metrics(self):
        """Update system resource metrics."""
        try:
            # Memory usage (simplified)
            import psutil
            memory_percent = psutil.virtual_memory().percent
            self.memory_label.setText(f"Memory: {memory_percent:.1f}%")
            
            # Queue status
            if (self.detection_thread and 
                hasattr(self.detection_thread, '_frame_queue')):
                queue_size = self.detection_thread._frame_queue.qsize()
                queue_max = self.detection_thread._QUEUE_MAXSIZE
                self.queue_label.setText(f"Queue: {queue_size}/{queue_max}")
            else:
                self.queue_label.setText("Queue: --")
                
        except ImportError:
            # psutil not available
            self.memory_label.setText("Memory: N/A")
            self.queue_label.setText("Queue: --")
        except Exception as e:
            logger.debug(f"System metrics error: {e}")
    
    def _update_status(self):
        """Update overall status."""
        try:
            status_parts = []
            
            # Check video feed
            if self.video_pane and hasattr(self.video_pane, '_current_fps'):
                fps = getattr(self.video_pane, '_current_fps', 0)
                if fps > 10:
                    status_parts.append("Video:  ")
                else:
                    status_parts.append("Video: [WARN]")
            else:
                status_parts.append("Video:  ")
            
            # Check detection
            if (self.detection_thread and 
                hasattr(self.detection_thread, '_is_running') and
                self.detection_thread._is_running):
                status_parts.append("Detection:  ")
            else:
                status_parts.append("Detection:  ")
            
            # Check capture
            if (self.capture_thread and 
                hasattr(self.capture_thread, '_is_running') and
                self.capture_thread._is_running):
                status_parts.append("Capture:  ")
            else:
                status_parts.append("Capture:  ")
            
            status_text = "Status: " + " | ".join(status_parts)
            self.status_label.setText(status_text)
            
        except Exception as e:
            self.status_label.setText("Status: Error")
            logger.debug(f"Status update error: {e}")
    
    def show_performance_alert(self, message: str, alert_type: str = "warning"):
        """Show a performance alert."""
        color_map = {
            "info": "#2196F3",
            "warning": "#FF9800", 
            "error": "#F44336",
            "success": "#4CAF50"
        }
        
        color = color_map.get(alert_type, "#FF9800")
        
        self.status_label.setText(f"[WARN]  {message}")
        self.status_label.setStyleSheet(f"color: {color}; font-weight: bold; padding: 2px;")
        
        # Reset after 5 seconds
        QTimer.singleShot(5000, lambda: self.status_label.setStyleSheet("color: #666; font-size: 9px; padding: 2px;"))
    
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