"""
Main Application Window

The primary interface for the Sentrix desktop application featuring:
- Two-pane layout: live video feed (left) and detections table (right)
- Menu bar for camera source selection and settings
- System tray integration for watchlist notifications
"""

import logging
from typing import Optional, Dict, Any
from PyQt6.QtWidgets import (QMainWindow, QWidget, QHBoxLayout, QMenuBar, 
                             QMenu, QMessageBox, QSystemTrayIcon, QStatusBar,
                             QLabel, QSplitter, QInputDialog, QFileDialog)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QAction, QIcon, QPixmap

from desktop.settings import AppSettings

logger = logging.getLogger(__name__)

class MainWindow(QMainWindow):
    """
    Main application window with two-pane layout and system integration.
    """
    
    # Signals
    feed_start_requested = pyqtSignal(str)  # source
    feed_stop_requested = pyqtSignal()
    
    def __init__(self, auth_tokens: Dict[str, Any], settings: AppSettings, db_manager, parent=None):
        super().__init__(parent)
        
        self.auth_tokens = auth_tokens
        self.settings = settings
        self.db_manager = db_manager
        
        # Thread references
        self.capture_thread = None
        self.detection_thread = None
        
        # UI components
        self.video_pane = None
        self.data_pane = None
        self.system_tray = None
        
        self._setup_ui()
        self._setup_system_tray()
        self._setup_menu_bar()
        self._setup_status_bar()
        
        logger.info("Main window initialized")
    
    def _setup_ui(self):
        """Set up the main UI layout."""
        self.setWindowTitle("Sentrix Vehicle Surveillance")
        self.setMinimumSize(1200, 800)
        self.resize(1600, 1000)
        
        # Central widget with splitter layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        
        layout = QHBoxLayout(central_widget)
        layout.setContentsMargins(5, 5, 5, 5)
        
        # Create splitter for two-pane layout
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)
        
        # Left pane - Video feed (placeholder)
        self.video_pane = self._create_video_pane()
        splitter.addWidget(self.video_pane)
        
        # Right pane - Data table (placeholder)
        self.data_pane = self._create_data_pane()
        splitter.addWidget(self.data_pane)
        
        # Set initial splitter ratio (60% video, 40% data)
        splitter.setStretchFactor(0, 60)
        splitter.setStretchFactor(1, 40)
        splitter.setSizes([960, 640])  # Based on 1600px width
    
    def _create_video_pane(self) -> QWidget:
        """Create the video pane placeholder."""
        try:
            from desktop.widgets.video_pane import VideoPane
            return VideoPane()
        except ImportError:
            # Placeholder widget
            placeholder = QLabel("Video Feed\n\n[Video pane implementation coming soon]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setStyleSheet("""
                QLabel {
                    border: 2px solid gray;
                    border-radius: 10px;
                    background-color: #f0f0f0;
                    font-size: 16px;
                    color: #666;
                }
            """)
            return placeholder
    
    def _create_data_pane(self) -> QWidget:
        """Create the data pane placeholder."""
        try:
            from desktop.widgets.data_pane import DataPane
            return DataPane(self.db_manager)
        except ImportError:
            # Placeholder widget
            placeholder = QLabel("Detection Data Table\n\n[Data pane implementation coming soon]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setStyleSheet("""
                QLabel {
                    border: 2px solid gray;
                    border-radius: 10px;
                    background-color: #f8f8f8;
                    font-size: 16px;
                    color: #666;
                }
            """)
            return placeholder
    
    def _setup_system_tray(self):
        """Set up system tray icon for notifications."""
        if not QSystemTrayIcon.isSystemTrayAvailable():
            logger.warning("System tray not available")
            return
        
        self.system_tray = QSystemTrayIcon(self)
        
        # Use a simple icon (in a real implementation, we'd use a proper icon file)
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.GlobalColor.blue)
        icon = QIcon(pixmap)
        self.system_tray.setIcon(icon)
        
        self.system_tray.setToolTip("Sentrix Vehicle Surveillance")
        self.system_tray.show()
    
    def _setup_menu_bar(self):
        """Set up the application menu bar."""
        menubar = self.menuBar()
        
        # File menu
        file_menu = menubar.addMenu("File")
        
        # Source submenu
        source_menu = file_menu.addMenu("Camera Source")
        
        webcam_action = QAction("Webcam...", self)
        webcam_action.triggered.connect(self._select_webcam)
        source_menu.addAction(webcam_action)
        
        rtsp_action = QAction("RTSP Stream...", self)
        rtsp_action.triggered.connect(self._select_rtsp)
        source_menu.addAction(rtsp_action)
        
        file_action = QAction("Video File...", self)
        file_action.triggered.connect(self._select_video_file)
        source_menu.addAction(file_action)
        
        file_menu.addSeparator()
        
        stop_action = QAction("Stop Feed", self)
        stop_action.triggered.connect(self.stop_feed)
        file_menu.addAction(stop_action)
        
        file_menu.addSeparator()
        
        exit_action = QAction("Exit", self)
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)
        
        # Tools menu
        tools_menu = menubar.addMenu("Tools")
        
        watchlist_action = QAction("Watchlist...", self)
        watchlist_action.triggered.connect(self._open_watchlist)
        tools_menu.addAction(watchlist_action)
        
        settings_action = QAction("Settings...", self)
        settings_action.triggered.connect(self._open_settings)
        tools_menu.addAction(settings_action)
        
        # Help menu
        help_menu = menubar.addMenu("Help")
        
        about_action = QAction("About", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)
    
    def _setup_status_bar(self):
        """Set up the status bar."""
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        
        # Connection status indicator
        self.connection_status = QLabel("●")
        if self.auth_tokens.get('offline'):
            self.connection_status.setText("● Offline mode - no sync")
            self.connection_status.setStyleSheet("color: orange;")
        else:
            self.connection_status.setText("● Online")
            self.connection_status.setStyleSheet("color: green;")
        
        self.status_bar.addPermanentWidget(self.connection_status)
        
        # Default status message
        self.status_bar.showMessage("Ready - Select a camera source from File menu")
    
    def _select_webcam(self):
        """Open dialog to select webcam index."""
        index, ok = QInputDialog.getInt(
            self, 
            "Select Webcam", 
            "Webcam Index (0 for default camera):",
            0, 0, 10, 1
        )
        if ok:
            self.start_feed(str(index))
    
    def _select_rtsp(self):
        """Open dialog to enter RTSP URL."""
        url, ok = QInputDialog.getText(
            self,
            "RTSP Stream",
            "Enter RTSP URL:",
            text="rtsp://"
        )
        if ok and url.strip():
            self.start_feed(url.strip())
    
    def _select_video_file(self):
        """Open file dialog to select video file."""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Video File",
            "",
            "Video Files (*.mp4 *.avi *.mov *.mkv);;All Files (*)"
        )
        if file_path:
            self.start_feed(file_path)
    
    def _open_watchlist(self):
        """Open the watchlist management dialog."""
        try:
            from desktop.widgets.watchlist_dialog import WatchlistDialog
            dialog = WatchlistDialog(self.db_manager, self)
            dialog.exec()
        except ImportError:
            QMessageBox.information(self, "Watchlist", "Watchlist dialog not yet implemented")
    
    def _open_settings(self):
        """Open the settings dialog."""
        try:
            from desktop.widgets.settings_dialog import SettingsDialog
            dialog = SettingsDialog(self.settings, self.db_manager, self)
            if dialog.exec() == SettingsDialog.DialogCode.Accepted:
                # Settings were saved, we might need to apply some changes
                pass
        except ImportError:
            QMessageBox.information(self, "Settings", "Settings dialog not yet implemented")
    
    def _show_about(self):
        """Show about dialog."""
        about_text = """
        <h2>Sentrix Vehicle Surveillance</h2>
        <p>Version 2.0.0</p>
        <p>AI-powered vehicle detection and license plate recognition system.</p>
        <p>Built with PyQt6, YOLOv8, and AWS services.</p>
        """
        QMessageBox.about(self, "About Sentrix", about_text)
    
    def start_feed(self, source: str):
        """
        Start the camera feed and detection pipeline.
        
        Args:
            source: Camera source (webcam index, RTSP URL, or file path)
        """
        try:
            logger.info(f"Starting feed with source: {source}")
            
            # Stop any existing feed
            self.stop_feed()
            
            # In the full implementation, we would create and start capture and detection threads
            # For now, just update the status
            self.status_bar.showMessage(f"Feed started: {source} (placeholder)")
            
            # TODO: Create and start CaptureThread and DetectionThread
            # self.capture_thread = CaptureThread(source, self.settings['fps_limit'])
            # self.detection_thread = DetectionThread(...)
            # Connect signals and start threads
            
        except Exception as e:
            logger.error(f"Error starting feed: {e}")
            QMessageBox.critical(self, "Error", f"Failed to start feed:\n{str(e)}")
    
    def stop_feed(self):
        """Stop the camera feed and detection pipeline."""
        try:
            logger.info("Stopping feed")
            
            # TODO: Stop threads if they exist
            # if self.capture_thread:
            #     self.capture_thread.stop()
            # if self.detection_thread:
            #     self.detection_thread.stop()
            
            self.status_bar.showMessage("Feed stopped")
            
        except Exception as e:
            logger.error(f"Error stopping feed: {e}")
    
    def on_watchlist_hit(self, alert: Dict[str, Any]):
        """
        Handle watchlist hit notification.
        
        Args:
            alert: Alert data dict
        """
        if self.system_tray:
            title = f"Watchlist Alert: {alert.get('label', 'Unknown')}"
            message = alert.get('message', 'Vehicle detected')
            self.system_tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Warning, 5000)
        
        logger.info(f"Watchlist hit: {alert}")
    
    def on_sync_status_changed(self, online: bool):
        """
        Handle connectivity status change.
        
        Args:
            online: True if online, False if offline
        """
        if online:
            self.connection_status.setText("● Online")
            self.connection_status.setStyleSheet("color: green;")
        else:
            self.connection_status.setText("● Offline")
            self.connection_status.setStyleSheet("color: red;")
    
    def closeEvent(self, event):
        """Handle window close event."""
        try:
            # Stop all threads and release resources
            self.stop_feed()
            
            # Hide system tray
            if self.system_tray:
                self.system_tray.hide()
            
            logger.info("Main window closed")
            event.accept()
            
        except Exception as e:
            logger.error(f"Error during close: {e}")
            event.accept()  # Close anyway