"""
Main Application Window

The primary interface for the Sentrix desktop application featuring:
- Two-pane layout: live video feed (left) and detections table (right)
- Menu bar for camera source selection and settings
- System tray integration for watchlist notifications
"""

import logging
from typing import Optional, Dict, Any, Union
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

        # Raw-feed mode (detection disabled when model unavailable)
        self._raw_feed_mode = False
        
        # Offline mode - show detections in UI only
        self._offline_mode = (db_manager is None)
        self._offline_detections = []  # Store detections when offline
        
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
        
        # Create splitter for main layout (three-pane: video, data, performance)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)
        
        # Left pane - Video feed
        self.video_pane = self._create_video_pane()
        splitter.addWidget(self.video_pane)
        
        # Right side - nested splitter for data and performance
        right_splitter = QSplitter(Qt.Orientation.Vertical)
        
        # Data pane (top right)
        self.data_pane = self._create_data_pane()
        right_splitter.addWidget(self.data_pane)
        
        # Performance pane (bottom right)
        self.performance_pane = self._create_performance_pane()
        right_splitter.addWidget(self.performance_pane)
        
        # Set right splitter ratios (70% data, 30% performance)
        right_splitter.setStretchFactor(0, 70)
        right_splitter.setStretchFactor(1, 30)
        right_splitter.setSizes([560, 240])  # Based on 800px height
        
        splitter.addWidget(right_splitter)
        
        # Set main splitter ratio (65% video, 35% right panel)
        splitter.setStretchFactor(0, 65)
        splitter.setStretchFactor(1, 35)
        splitter.setSizes([1040, 560])  # Based on 1600px width
    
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
        """Create the data pane."""
        try:
            from desktop.widgets.data_pane import DataPane
            return DataPane(
                self.db_manager,
                confidence_threshold=self.settings.get('confidence_threshold', 0.5)
            )
        except ImportError:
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
    
    def _create_performance_pane(self) -> QWidget:
        """Create the performance monitoring pane."""
        try:
            from desktop.widgets.performance_widget import PerformanceWidget
            return PerformanceWidget()
        except ImportError:
            # Placeholder widget
            placeholder = QLabel("Performance Monitor\n\n[Performance monitoring implementation]")
            placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
            placeholder.setStyleSheet("""
                QLabel {
                    border: 1px solid #ccc;
                    border-radius: 5px;
                    background-color: #f9f9f9;
                    font-size: 12px;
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
        
        # OCR status indicator
        self.ocr_status = QLabel("OCR: Initializing...")
        self.ocr_status.setStyleSheet("color: blue; margin-left: 10px;")
        
        self.status_bar.addPermanentWidget(self.connection_status)
        self.status_bar.addPermanentWidget(self.ocr_status)
        
        # Default status message
        self.status_bar.showMessage("Ready - Select a camera source from File menu")
    
    def _select_webcam(self):
        """Open dialog to select webcam index."""
        index, ok = QInputDialog.getInt(
            self,
            "Select Webcam",
            "Webcam Index (0=default, 3=Iriun):",
            3, 0, 10, 1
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
        """Open the settings dialog and apply changed settings live."""
        try:
            from desktop.widgets.settings_dialog import SettingsDialog
            dialog = SettingsDialog(self.settings, self.db_manager, self)
            if dialog.exec() == SettingsDialog.DialogCode.Accepted:
                from desktop.settings import load_settings
                self.settings = load_settings()
                self._apply_settings_live()
        except ImportError:
            QMessageBox.information(self, "Settings", "Settings dialog not yet implemented")

    def _apply_settings_live(self):
        """Push updated settings to running threads and UI widgets without restarting feed."""
        # Confidence threshold → DataPane row colouring
        if hasattr(self, 'data_pane') and self.data_pane and hasattr(self.data_pane, 'set_confidence_threshold'):
            self.data_pane.set_confidence_threshold(
                self.settings.get('confidence_threshold', 0.5))

        # Overlay mode → VideoPane
        if hasattr(self, 'video_pane') and self.video_pane:
            self.video_pane.set_overlay_mode(self.settings.get('overlay_mode', 'boxes'))

        # OCR credentials → OCR Reader
        if hasattr(self, '_ocr_reader') and self._ocr_reader:
            try:
                from ocr.google_vision_ocr import GoogleVisionOCR
                from ocr.azure_ocr import AzureOCR
                
                # Update Google Vision
                gv_creds_path = self.settings.get('google_vision_credentials', '')
                gv_api_key = self.settings.get('google_vision_api_key', '')
                self._ocr_reader.google_vision_ocr = GoogleVisionOCR(gv_creds_path, gv_api_key)
                
                # Update Azure OCR
                azure_api_key = self.settings.get('azure_vision_api_key', '')
                azure_endpoint = self.settings.get('azure_vision_endpoint', '')
                self._ocr_reader.azure_ocr = AzureOCR(azure_api_key, azure_endpoint)
                
                # Update status indicator based on best available OCR
                if hasattr(self._ocr_reader, 'azure_ocr') and self._ocr_reader.azure_ocr.is_available:
                    logger.info("Azure OCR credentials updated")
                    self.ocr_status.setText("OCR: Azure (97% accuracy)")
                    self.ocr_status.setStyleSheet("color: gold; margin-left: 10px; font-weight: bold;")
                elif hasattr(self._ocr_reader, 'ocrspace_ocr') and self._ocr_reader.ocrspace_ocr.is_available:
                    logger.info("OCR.Space credentials updated")
                    self.ocr_status.setText("OCR: OCR.Space (94% accuracy)")
                    self.ocr_status.setStyleSheet("color: purple; margin-left: 10px; font-weight: bold;")
                elif hasattr(self._ocr_reader, 'google_vision_ocr') and self._ocr_reader.google_vision_ocr.is_available:
                    logger.info("Google Vision OCR credentials updated")
                    self.ocr_status.setText("OCR: Google Vision (95% accuracy)")
                    self.ocr_status.setStyleSheet("color: green; margin-left: 10px; font-weight: bold;")
                elif hasattr(self._ocr_reader, 'huggingface_ocr') and self._ocr_reader.huggingface_ocr and self._ocr_reader.huggingface_ocr.is_available:
                    self.ocr_status.setText("OCR: Hugging Face (96% accuracy)")
                    self.ocr_status.setStyleSheet("color: orange; margin-left: 10px; font-weight: bold;")
                elif hasattr(self._ocr_reader, 'paddle_ocr') and self._ocr_reader.paddle_ocr and self._ocr_reader.paddle_ocr.is_available:
                    self.ocr_status.setText("OCR: PaddleOCR (95% accuracy)")
                    self.ocr_status.setStyleSheet("color: blue; margin-left: 10px; font-weight: bold;")
                else:
                    self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                    self.ocr_status.setStyleSheet("color: orange; margin-left: 10px;")
            except Exception as e:
                logger.warning(f"OCR update failed: {e}")
                self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                self.ocr_status.setStyleSheet("color: orange; margin-left: 10px;")

        # DetectionThread settings (overlay mode, OCR, colour, make/model flags)
        if self.detection_thread and self.detection_thread.isRunning():
            self.detection_thread.settings = self.settings

        # CaptureThread FPS limit — requires restart to take effect; notify user
        if self.capture_thread and self.capture_thread.isRunning():
            new_fps = self.settings.get('fps_limit', 30)
            if new_fps != self.capture_thread.fps_limit:
                self.status_bar.showMessage(
                    f"FPS limit changed to {new_fps} — restart feed to apply", 4000)

        logger.info("Live settings applied")
    
    def _show_about(self):
        """Show about dialog."""
        about_text = """
        <h2>Sentrix Vehicle Surveillance</h2>
        <p>Version 2.0.0</p>
        <p>AI-powered vehicle detection and license plate recognition system.</p>
        <p>Built with PyQt6, YOLOv8, and AWS services.</p>
        """
        QMessageBox.about(self, "About Sentrix", about_text)
    
    def _init_pipeline_components(self):
        """
        Use pre-loaded pipeline components from SentrixApp if available,
        otherwise import them now (fallback).
        Components are pre-loaded in the main thread by SentrixApp._preload_pipeline()
        to avoid WinError 1114 DLL init failures when first importing torch/easyocr
        from a QThread context.
        """
        # Try to get pre-loaded instances from SentrixApp
        app_instance = None
        try:
            from PyQt6.QtWidgets import QApplication
            from desktop.app import SentrixApp
            for obj in QApplication.instance().children():
                if isinstance(obj, SentrixApp):
                    app_instance = obj
                    break
        except Exception:
            pass

        # ── VehicleDetector ───────────────────────────────────────────
        if app_instance and getattr(app_instance, '_preloaded_vehicle_detector', None):
            self._vehicle_detector = app_instance._preloaded_vehicle_detector
            logger.info("Using pre-loaded VehicleDetector")
        else:
            try:
                from detection.vehicle_detector import VehicleDetector
                self._vehicle_detector = VehicleDetector(
                    confidence_threshold=self.settings.get('confidence_threshold', 0.5))
            except Exception as e:
                logger.warning(f"VehicleDetector unavailable: {e}")
                self._vehicle_detector = self._attempt_model_download()

        # ── PlateDetector ─────────────────────────────────────────────
        try:
            from detection.plate_detector import PlateDetector
            self._plate_detector = PlateDetector()
        except Exception as e:
            logger.warning(f"PlateDetector unavailable: {e}")
            self._plate_detector = None

        # ── OCR ───────────────────────────────────────────────────────
        if app_instance and getattr(app_instance, '_preloaded_ocr_reader', None) is not None:
            self._ocr_reader = app_instance._preloaded_ocr_reader
            logger.info("Using pre-loaded OCRReader")
        else:
            try:
                from ocr.easyocr_reader import OCRReader
                from ocr.google_vision_ocr import GoogleVisionOCR
                
                self._ocr_reader = OCRReader() if self.settings.get('ocr_enabled', True) else None
                
                # Add OCR services as attributes to the EasyOCR reader
                if self._ocr_reader:
                    # Google Vision OCR
                    gv_creds_path = self.settings.get('google_vision_credentials', '')
                    gv_api_key = self.settings.get('google_vision_api_key', '')
                    self._ocr_reader.google_vision_ocr = GoogleVisionOCR(gv_creds_path, gv_api_key)
                    
                    # Azure OCR
                    azure_api_key = self.settings.get('azure_vision_api_key', '')
                    azure_endpoint = self.settings.get('azure_vision_endpoint', '')
                    from ocr.azure_ocr import AzureOCR
                    self._ocr_reader.azure_ocr = AzureOCR(azure_api_key, azure_endpoint)
                    
                    # OCR.Space API
                    ocrspace_api_key = self.settings.get('ocrspace_api_key', '')
                    from ocr.ocrspace_ocr import OCRSpaceOCR
                    self._ocr_reader.ocrspace_ocr = OCRSpaceOCR(ocrspace_api_key)
                    
                    # Hugging Face OCR
                    if self.settings.get('huggingface_ocr_enabled', True):
                        from ocr.huggingface_ocr import HuggingFaceOCR
                        self._ocr_reader.huggingface_ocr = HuggingFaceOCR()
                    else:
                        self._ocr_reader.huggingface_ocr = None
                    
                    # PaddleOCR
                    if self.settings.get('paddle_ocr_enabled', True):
                        from ocr.paddle_ocr import PaddleOCR_Reader
                        self._ocr_reader.paddle_ocr = PaddleOCR_Reader()
                    else:
                        self._ocr_reader.paddle_ocr = None
                    
                    # Update status indicator based on best available OCR
                    if self._ocr_reader.azure_ocr.is_available:
                        logger.info("Azure OCR initialized successfully")
                        self.ocr_status.setText("OCR: Azure (97% accuracy)")
                        self.ocr_status.setStyleSheet("color: gold; margin-left: 10px; font-weight: bold;")
                    elif self._ocr_reader.ocrspace_ocr.is_available:
                        logger.info("OCR.Space initialized successfully")
                        self.ocr_status.setText("OCR: OCR.Space (94% accuracy)")
                        self.ocr_status.setStyleSheet("color: purple; margin-left: 10px; font-weight: bold;")
                    elif self._ocr_reader.google_vision_ocr.is_available:
                        logger.info("Google Vision OCR initialized successfully")
                        self.ocr_status.setText("OCR: Google Vision (95% accuracy)")
                        self.ocr_status.setStyleSheet("color: green; margin-left: 10px; font-weight: bold;")
                    elif hasattr(self._ocr_reader, 'huggingface_ocr') and self._ocr_reader.huggingface_ocr and self._ocr_reader.huggingface_ocr.is_available:
                        logger.info("Hugging Face OCR initialized successfully")
                        self.ocr_status.setText("OCR: Hugging Face (96% accuracy)")
                        self.ocr_status.setStyleSheet("color: orange; margin-left: 10px; font-weight: bold;")
                    elif hasattr(self._ocr_reader, 'paddle_ocr') and self._ocr_reader.paddle_ocr and self._ocr_reader.paddle_ocr.is_available:
                        logger.info("PaddleOCR initialized successfully")
                        self.ocr_status.setText("OCR: PaddleOCR (95% accuracy)")
                        self.ocr_status.setStyleSheet("color: blue; margin-left: 10px; font-weight: bold;")
                    else:
                        logger.info("Using EasyOCR only")
                        self.ocr_status.setText("OCR: EasyOCR (83% accuracy)")
                        self.ocr_status.setStyleSheet("color: orange; margin-left: 10px;")
                        
            except Exception as e:
                logger.warning(f"OCRReader unavailable: {e}")
                self._ocr_reader = None
                self.ocr_status.setText("OCR: Unavailable")
                self.ocr_status.setStyleSheet("color: red; margin-left: 10px;")

        # ── Color classifier ──────────────────────────────────────────
        try:
            from classification.color_classifier import ColorClassifier
            self._color_classifier = ColorClassifier()
        except Exception as e:
            logger.warning(f"ColorClassifier unavailable: {e}")
            self._color_classifier = None

        # ── Make/model classifier ─────────────────────────────────────
        try:
            from classification.make_model_classifier import MakeModelClassifier
            self._make_model_classifier = MakeModelClassifier()
        except Exception as e:
            logger.warning(f"MakeModelClassifier unavailable: {e}")
            self._make_model_classifier = None

        # ── AlertEngine ───────────────────────────────────────────────
        try:
            from alerts.alert_engine import AlertEngine
            self._alert_engine = AlertEngine()
        except Exception as e:
            logger.warning(f"AlertEngine unavailable: {e}")
            self._alert_engine = None

        # Show raw feed banner if model is unavailable (Req 11.8)
        if self._vehicle_detector is None:
            self._raw_feed_mode = True
            if hasattr(self, 'video_pane') and self.video_pane:
                self.video_pane.show_banner(
                    "Raw feed mode — detection disabled (model unavailable)", "orange")

    def _attempt_model_download(self):
        """
        Try to auto-download yolov8n.pt via Ultralytics.
        Shows a progress dialog during download (Req 11.7).
        Returns a VehicleDetector on success, None on failure (Req 11.8).
        """
        try:
            from PyQt6.QtWidgets import QProgressDialog
            from PyQt6.QtCore import Qt

            progress = QProgressDialog(
                "YOLOv8 model not found.\nDownloading yolov8n.pt…",
                "Cancel", 0, 0, self
            )
            progress.setWindowTitle("Downloading Model")
            progress.setWindowModality(Qt.WindowModality.ApplicationModal)
            progress.setMinimumDuration(0)
            progress.setValue(0)
            progress.show()

            # Process events so the dialog renders before blocking download
            from PyQt6.QtWidgets import QApplication
            QApplication.processEvents()

            try:
                from ultralytics import YOLO
                YOLO('yolov8n.pt')   # triggers auto-download
                progress.close()

                from detection.vehicle_detector import VehicleDetector
                return VehicleDetector(
                    confidence_threshold=self.settings.get('confidence_threshold', 0.5))
            except Exception as dl_err:
                progress.close()
                logger.error(f"Model download failed: {dl_err}")
                QMessageBox.warning(
                    self, "Model Download Failed",
                    f"Could not download YOLOv8 model:\n{dl_err}\n\n"
                    "The app will run in raw feed mode (no detection)."
                )
                return None

        except Exception as e:
            logger.error(f"_attempt_model_download error: {e}")
            return None

    def start_feed(self, source: str):
        """Start the camera feed and detection pipeline."""
        try:
            logger.info(f"Starting feed from: {source}")
            self.stop_feed()

            # Lazy-init pipeline on first use
            if not hasattr(self, '_vehicle_detector'):
                self._init_pipeline_components()

            # ── CaptureThread ──────────────────────────────────────────
            from desktop.threads.capture_thread import CaptureThread
            cap_source: Any = source
            try:
                cap_source = int(source)          # webcam index
            except (ValueError, TypeError):
                pass                              # keep as string (RTSP / file)

            self.capture_thread = CaptureThread(
                cap_source, fps_limit=self.settings.get('fps_limit', 30))

            # ── DetectionThread ────────────────────────────────────────
            from desktop.threads.detection_thread import DetectionThread
            self.detection_thread = DetectionThread(
                db_manager            = self.db_manager,
                alert_engine          = getattr(self, '_alert_engine', None),
                vehicle_detector      = getattr(self, '_vehicle_detector', None),
                plate_detector        = getattr(self, '_plate_detector', None),
                ocr_reader            = getattr(self, '_ocr_reader', None),
                color_classifier      = getattr(self, '_color_classifier', None),
                make_model_classifier = getattr(self, '_make_model_classifier', None),
                settings              = self.settings,
            )
            self.detection_thread.camera_source = str(source)

            # ── Wire signals ───────────────────────────────────────────
            # Capture → Detection
            self.capture_thread.frame_ready.connect(
                self.detection_thread.enqueue_frame, Qt.ConnectionType.QueuedConnection)

            # Detection → UI
            self.detection_thread.annotated_frame_ready.connect(
                self.video_pane.update_frame, Qt.ConnectionType.QueuedConnection)
            self.detection_thread.detection_saved.connect(
                self.data_pane.append_detection, Qt.ConnectionType.QueuedConnection)
            self.detection_thread.watchlist_hit.connect(
                self.on_watchlist_hit, Qt.ConnectionType.QueuedConnection)
            self.detection_thread.pipeline_error.connect(
                lambda msg: logger.error(f"Pipeline error: {msg}"),
                Qt.ConnectionType.QueuedConnection)

            # Capture errors → banner
            self.capture_thread.error_occurred.connect(
                self._on_capture_error, Qt.ConnectionType.QueuedConnection)

            # ── Start threads ──────────────────────────────────────────
            self.detection_thread.start()
            self.capture_thread.start()

            # ── Connect performance monitoring ──────────────────────────
            if hasattr(self.performance_pane, 'connect_components'):
                self.performance_pane.connect_components(
                    video_pane=self.video_pane,
                    detection_thread=self.detection_thread,
                    capture_thread=self.capture_thread
                )
                logger.info("Performance monitoring connected")

            self.status_bar.showMessage(f"Feed active: {source}")
            logger.info("Feed started successfully")

        except Exception as e:
            logger.error(f"Error starting feed: {e}", exc_info=True)
            QMessageBox.critical(self, "Error", f"Failed to start feed:\n{str(e)}")

    def stop_feed(self):
        """Stop the camera feed and detection pipeline cleanly."""
        try:
            if self.capture_thread:
                self.capture_thread.stop()
                self.capture_thread = None

            if self.detection_thread:
                self.detection_thread.stop()
                self.detection_thread = None

            if hasattr(self, 'video_pane') and self.video_pane:
                self.video_pane.show_placeholder("No feed")

            self.status_bar.showMessage("Feed stopped")
            logger.info("Feed stopped")

        except Exception as e:
            logger.error(f"Error stopping feed: {e}")

    def _on_capture_error(self, message: str):
        """Handle capture thread errors — show banner or error dialog."""
        if not message:
            # Empty string = error cleared (reconnected)
            if hasattr(self, 'video_pane'):
                self.video_pane.clear_banner()
            return

        logger.warning(f"Capture error: {message}")

        if hasattr(self, 'video_pane'):
            self.video_pane.show_banner(message, color="red")

        # If all reconnects failed (message contains "after 3 attempts"), stop and prompt
        if "after 3 attempts" in message or "could not be restored" in message.lower():
            self.stop_feed()
            QMessageBox.warning(
                self, "Camera Lost",
                "The camera feed could not be restored after 3 attempts.\n"
                "Please select a new source from File → Camera Source."
            )
    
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