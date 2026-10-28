"""
Sentrix Desktop Application Bootstrap

Main application class that coordinates authentication, database setup,
and UI initialization.
"""

import logging
import os
import sys
from typing import Optional
from PyQt6.QtWidgets import QApplication, QMessageBox, QProgressDialog
from PyQt6.QtCore import QObject, QTimer, pyqtSignal, Qt

from desktop.settings import load_settings, AppSettings
from desktop.auth.login_window import LoginWindow

logger = logging.getLogger(__name__)


class SentrixApp(QObject):
    """
    Main application coordinator.

    Bootstrap sequence:
    1. Load settings
    2. Show login window
    3. Init database (with retry if Local is down)
    4. Show main window + start SyncChecker
    """

    session_expired = pyqtSignal()

    def __init__(self, qt_app: QApplication):
        super().__init__()
        self.qt_app = qt_app
        
        # Set application icon
        try:
            from PyQt6.QtGui import QIcon
            icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "sentrix_icon.ico")
            if os.path.exists(icon_path):
                self.qt_app.setWindowIcon(QIcon(icon_path))
        except Exception:
            pass

        self.settings: AppSettings = load_settings()
        self.auth_tokens: Optional[dict] = None

        self.db_manager = None
        self.main_window = None
        self.login_window = None
        self.sync_checker = None

        # DynamoDB Local retry timer (Req 11.3)
        self._db_retry_timer: Optional[QTimer] = None
        
        # Offline mode flag
        self._offline_mode = False

        self._show_login()

    # ------------------------------------------------------------------
    # Login
    # ------------------------------------------------------------------

    def _show_login(self):
        """Show the login window."""
        try:
            from desktop.auth.login_window import LoginWindow
            self.login_window = LoginWindow(self.settings)
            self.login_window.login_successful.connect(self._on_login_successful)
            self.login_window.show()
        except ImportError as e:
            logger.error(f"Failed to import LoginWindow: {e}")
            self._show_error("Failed to load authentication components")
            sys.exit(1)

    def _on_login_successful(self, auth_tokens: dict):
        """Handle successful login."""
        logger.info(f"Login successful for user: {auth_tokens.get('username', 'unknown')}")
        self.auth_tokens = auth_tokens

        if self.login_window:
            self.login_window.hide()

        try:
            self._initialize_database()
            self._show_main_window()
        except Exception as e:
            logger.error(f"Failed to initialize application: {e}", exc_info=True)
            self._show_error(f"Failed to initialize application:\n{e}")
            sys.exit(1)

    # ------------------------------------------------------------------
    # Database
    # ------------------------------------------------------------------

    def _initialize_database(self):
        """Init DynamoDB manager and ensure tables."""
        
        # Check for offline mode override
        if os.environ.get('SENTRIX_OFFLINE_MODE') == '1':
            logger.info("SENTRIX_OFFLINE_MODE detected - running in offline mode")
            self.db_manager = None
            self._offline_mode = True
            return
            
        try:
            from database.dynamodb_manager import DynamoDBManager
            self.db_manager = DynamoDBManager(
                region=self.settings.get('aws_region', 'us-east-1'),
                local_endpoint=f"http://localhost:{self.settings.get('dynamodb_local_port', 8000)}",
                aws_access_key_id=self.settings.get('aws_access_key_id', ''),
                aws_secret_access_key=self.settings.get('aws_secret_access_key', ''),
                aws_session_token=self.settings.get('aws_session_token', ''),
                database_mode=self.settings.get('database_mode', 'cloud'),
                detections_table=self.settings.get('aws_dynamodb_detections_table', 'Sentrix-detections'),
                watchlist_table=self.settings.get('aws_dynamodb_watchlist_table', 'Sentrix-watchlist'),
                alerts_table=self.settings.get('aws_dynamodb_alerts_table', 'Sentrix-alerts'),
                vehicles_table=self.settings.get('aws_dynamodb_vehicles_table', 'sentrix-vehicles'),
                observations_table=self.settings.get('aws_dynamodb_observations_table', 'Sentrix-observations'),
                events_table=self.settings.get('aws_dynamodb_events_table', 'Sentrix-events'),
                s3_bucket=self.settings.get('aws_s3_bucket', '')
            )
            # Wire token auto-refresh
            self.db_manager.set_token_refresh_callback(self._refresh_tokens)
            logger.info("DynamoDB manager initialized")
            self._try_ensure_tables()
        except ImportError:
            logger.warning("DynamoDB manager not available")
            self.db_manager = None

    def _refresh_tokens(self):
        """
        Token refresh callback passed to DynamoDBManager.
        Uses LoginWindow.refresh_session() to get new tokens.
        Returns AuthTokens dict on success, None on failure.
        """
        if not self.login_window or not self.auth_tokens:
            return None
        refresh_token = self.auth_tokens.get('refresh_token')
        if not refresh_token:
            return None
        new_tokens = self.login_window.refresh_session(refresh_token)
        if new_tokens:
            self.auth_tokens = new_tokens
            logger.info("Tokens auto-refreshed successfully")
        return new_tokens

    def _try_ensure_tables(self):
        """Try to verify or create tables."""
        if not self.db_manager:
            return
        try:
            self.db_manager.ensure_tables_exist()
            logger.info("Database tables verified/created")
            if self._db_retry_timer and self._db_retry_timer.isActive():
                self._db_retry_timer.stop()
        except Exception as e:
            logger.warning(f"ensure_tables_exist notice: {e}")
            db_mode = self.settings.get('database_mode', 'cloud')
            if db_mode == 'local' and not (self._db_retry_timer and self._db_retry_timer.isActive()):
                reply = QMessageBox.question(
                    None,
                    "Database Connection Failed",
                    "Could not connect to DynamoDB Local.\n\n"
                    "Choose an option:\n\n"
                    "* YES: Continue in OFFLINE MODE (detections shown in UI only)\n"
                    "* NO: Keep trying to connect to local database\n\n"
                    f"To fix: start DynamoDB Local on port "
                    f"{self.settings.get('dynamodb_local_port', 8000)}.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes
                )
                
                if reply == QMessageBox.StandardButton.Yes:
                    logger.info("User selected OFFLINE MODE")
                    self.db_manager = None
                    self._offline_mode = True
                else:
                    self._db_retry_timer = QTimer(self)
                    self._db_retry_timer.setInterval(30_000)
                    self._db_retry_timer.timeout.connect(self._try_ensure_tables)
                    self._db_retry_timer.start()

    # ------------------------------------------------------------------
    # Main window
    # ------------------------------------------------------------------

    def _show_main_window(self):
        """Create main window, wire SyncChecker, show."""
        # Enhanced initialization process with comprehensive error handling
        try:
            from desktop.main_window import MainWindow
            from desktop.sync_checker import SyncChecker

            # Pre-warm the AI pipeline before creating MainWindow with enhanced error handling
            # This loads torch/ultralytics/easyocr in the main thread
            # where the DLL context is stable (avoids WinError 1114)
            initialization_success = self._preload_pipeline_with_fallback()

            self.main_window = MainWindow(
                auth_tokens=self.auth_tokens,
                settings=self.settings,
                db_manager=self.db_manager,
                preloaded=self   # reuse the components loaded above instead of loading them twice
            )

            # Wire session expiry from LoginWindow
            if self.login_window:
                self.login_window.session_expired.connect(self._on_session_expired)

            # SyncChecker (only if database is available)
            if self.db_manager:
                self.sync_checker = SyncChecker(
                    self.db_manager,
                    interval_seconds=self.settings.get('sync_interval_seconds', 60)
                )
                self.sync_checker.status_changed.connect(
                    self.main_window.on_sync_status_changed)
                self.sync_checker.start()
            else:
                logger.info("Offline mode: skipping sync checker initialization")

            self.main_window.show()
            logger.info("Main window displayed")

        except ImportError as e:
            logger.warning(f"Could not import MainWindow: {e}")
            self._show_info("Application initialised. Main window coming soon.")

    def _preload_pipeline(self):
        """
        Pre-import torch, ultralytics, and easyocr in the main Qt thread.
        Enhanced with better progress feedback and error handling.
        This prevents WinError 1114 (DLL init failure) that occurs when
        these libraries are first imported from a QThread.
        """
        from PyQt6.QtWidgets import QProgressDialog, QApplication
        from PyQt6.QtCore import Qt, QTimer

        steps = [
            ("Loading AI engine...", self._try_import_torch),
            ("Loading vehicle detector...", self._try_import_yolo),
            ("Loading OCR engines...", self._try_import_easyocr),
            ("Loading classifiers...", self._try_import_classifiers),
            ("Loading alert system...", self._try_import_alerts),
            ("Finalizing initialization...", self._finalize_init),
        ]

        # Enhanced progress dialog with better styling
        progress = QProgressDialog()
        progress.setWindowTitle("Sentrix - Starting up")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(450)
        progress.setMaximumHeight(150)
        progress.setCancelButton(None)  # Disable cancel button
        progress.setRange(0, len(steps))
        progress.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint)
        
        
        progress.show()
        
        # Process each step with error handling and user feedback
        for i, (label, fn) in enumerate(steps):
            progress.setLabelText(f"{label}\n\nPlease wait, this may take a moment...")
            progress.setValue(i)
            
            # Process events to keep UI responsive
            QApplication.processEvents()
            
            try:
                # Add small delay and animation effect
                timer = QTimer()
                timer.setSingleShot(True)
                timer.timeout.connect(lambda: None)
                timer.start(200)  # Small pause for user to see progress
                
                # Keep UI responsive during delay
                while timer.isActive():
                    QApplication.processEvents()
                
                # Execute the initialization step
                fn()
                
            except Exception as e:
                logger.error(f"Error in initialization step '{label}': {e}")
                # Continue with other steps even if one fails
                continue

        progress.setLabelText(" Sentrix initialized successfully!\n\nStarting application...")
        progress.setValue(len(steps))
        QApplication.processEvents()
        
        # Small delay to show completion message
        completion_timer = QTimer()
        completion_timer.setSingleShot(True)
        completion_timer.timeout.connect(progress.close)
        completion_timer.start(1000)
        
        # Keep UI responsive during final delay
        while completion_timer.isActive():
            QApplication.processEvents()

    def _try_import_torch(self):
        try:
            import torch  # noqa: F401
            logger.info(f"[OK] torch pre-loaded: {torch.__version__}")
        except Exception as e:
            logger.warning(f"[ERR] torch pre-load failed: {e}")

    def _try_import_yolo(self):
        try:
            from ultralytics import YOLO  # noqa: F401
            # Touch the model so it downloads/loads now rather than on first frame
            from detection.vehicle_detector import VehicleDetector
            self._preloaded_vehicle_detector = VehicleDetector(
                confidence_threshold=self.settings.get('confidence_threshold', 0.5))
            logger.info("[OK] YOLOv8 pre-loaded successfully")
        except Exception as e:
            logger.warning(f"[ERR] YOLOv8 pre-load failed: {e}")
            self._preloaded_vehicle_detector = None

    def _try_import_easyocr(self):
        try:
            from ocr.easyocr_reader import OCRReader
            
            if self.settings.get('ocr_enabled', True):
                self._preloaded_ocr_reader = OCRReader()
                
                # Add all OCR services as attributes
                available_ocr = []
                
                # 1. Google Vision OCR
                try:
                    gv_creds_path = self.settings.get('google_vision_credentials', '')
                    gv_api_key = self.settings.get('google_vision_api_key', '')
                    from ocr.google_vision_ocr import GoogleVisionOCR
                    self._preloaded_ocr_reader.google_vision_ocr = GoogleVisionOCR(gv_creds_path, gv_api_key)
                    if self._preloaded_ocr_reader.google_vision_ocr.is_available:
                        available_ocr.append("Google Vision")
                except Exception as e:
                    logger.warning(f"Google Vision OCR initialization failed: {e}")
                
                # 2. Azure OCR
                try:
                    azure_api_key = self.settings.get('azure_vision_api_key', '')
                    azure_endpoint = self.settings.get('azure_vision_endpoint', '')
                    from ocr.azure_ocr import AzureOCR
                    self._preloaded_ocr_reader.azure_ocr = AzureOCR(azure_api_key, azure_endpoint)
                    if self._preloaded_ocr_reader.azure_ocr.is_available:
                        available_ocr.append("Azure OCR")
                except Exception as e:
                    logger.warning(f"Azure OCR initialization failed: {e}")
                
                # 3. OCR.Space API
                try:
                    ocrspace_api_key = self.settings.get('ocrspace_api_key', '')
                    from ocr.ocrspace_ocr import OCRSpaceOCR
                    self._preloaded_ocr_reader.ocrspace_ocr = OCRSpaceOCR(ocrspace_api_key)
                    if self._preloaded_ocr_reader.ocrspace_ocr.is_available:
                        available_ocr.append("OCR.Space")
                except Exception as e:
                    logger.warning(f"OCR.Space initialization failed: {e}")
                
                # 4. Hugging Face OCR
                try:
                    if self.settings.get('huggingface_ocr_enabled', True):
                        from ocr.huggingface_ocr import HuggingFaceOCR
                        self._preloaded_ocr_reader.huggingface_ocr = HuggingFaceOCR()
                        if hasattr(self._preloaded_ocr_reader, 'huggingface_ocr') and self._preloaded_ocr_reader.huggingface_ocr and self._preloaded_ocr_reader.huggingface_ocr.is_available:
                            available_ocr.append("Hugging Face")
                    else:
                        self._preloaded_ocr_reader.huggingface_ocr = None
                except Exception as e:
                    logger.warning(f"Hugging Face OCR initialization failed: {e}")
                    self._preloaded_ocr_reader.huggingface_ocr = None
                
                # 5. PaddleOCR - Handle carefully due to compatibility issues
                try:
                    if self.settings.get('paddle_ocr_enabled', False):  # Disabled by default
                        from ocr.paddle_ocr import PaddleOCR_Reader
                        self._preloaded_ocr_reader.paddle_ocr = PaddleOCR_Reader()
                        if hasattr(self._preloaded_ocr_reader, 'paddle_ocr') and self._preloaded_ocr_reader.paddle_ocr and self._preloaded_ocr_reader.paddle_ocr.is_available:
                            available_ocr.append("PaddleOCR")
                    else:
                        self._preloaded_ocr_reader.paddle_ocr = None
                except Exception as e:
                    logger.warning(f"PaddleOCR initialization failed (compatibility issues): {e}")
                    self._preloaded_ocr_reader.paddle_ocr = None
                
                # 6. PaddleOCR plate recogniser: reads the plate crop found by the plate model.
                #    Its model loads in the background; plates are read with EasyOCR until then.
                try:
                    if self.settings.get('paddle_rec_enabled', True):
                        from ocr.paddle_rec import PaddleTextRecognizer
                        self._preloaded_ocr_reader.paddle_rec = PaddleTextRecognizer(lazy=True)
                        self._preloaded_ocr_reader.paddle_rec.start_loading()
                        available_ocr.append("PaddleOCR plate recogniser (loading)")
                    else:
                        self._preloaded_ocr_reader.paddle_rec = None
                except Exception as e:
                    logger.warning(f"PaddleOCR plate recogniser unavailable: {e}")
                    self._preloaded_ocr_reader.paddle_rec = None

                # EasyOCR is always available as fallback
                available_ocr.append("EasyOCR")
                
                logger.info(f"[OK] OCR engines loaded: {', '.join(available_ocr)}")
                
            else:
                self._preloaded_ocr_reader = None
                logger.info("OCR disabled in settings")
        except Exception as e:
            logger.warning(f"[ERR] OCR pre-load failed: {e}")
            self._preloaded_ocr_reader = None

    def _try_import_classifiers(self):
        """Load color and make/model classifiers."""
        try:
            # Color classifier
            try:
                from classification.color_classifier import ColorClassifier
                self._preloaded_color_classifier = ColorClassifier()
                logger.info("[OK] Color classifier loaded")
            except Exception as e:
                logger.warning(f"Color classifier failed: {e}")
                self._preloaded_color_classifier = None
            
            # Make/model classifier
            try:
                from classification.make_model_classifier import MakeModelClassifier
                self._preloaded_make_model_classifier = MakeModelClassifier()
                logger.info("[OK] Make/model classifier loaded")
            except Exception as e:
                logger.warning(f"Make/model classifier failed: {e}")
                self._preloaded_make_model_classifier = None
                
        except Exception as e:
            logger.warning(f"[ERR] Classifier loading failed: {e}")
            self._preloaded_color_classifier = None
            self._preloaded_make_model_classifier = None

    def _try_import_alerts(self):
        """Load alert engine."""
        try:
            from alerts.alert_engine import AlertEngine
            self._preloaded_alert_engine = AlertEngine()
            logger.info("[OK] Alert engine loaded")
        except Exception as e:
            logger.warning(f"[ERR] Alert engine failed: {e}")
            self._preloaded_alert_engine = None
    
    def _finalize_init(self):
        """Finalize initialization and log summary."""
        components_loaded = []
        
        if getattr(self, '_preloaded_vehicle_detector', None):
            components_loaded.append("Vehicle Detection")
        if getattr(self, '_preloaded_ocr_reader', None):
            components_loaded.append("OCR System")
        if getattr(self, '_preloaded_color_classifier', None):
            components_loaded.append("Color Classification")
        if getattr(self, '_preloaded_make_model_classifier', None):
            components_loaded.append("Make/Model Classification")
        if getattr(self, '_preloaded_alert_engine', None):
            components_loaded.append("Alert System")
        
        logger.info(f" Initialization complete! Loaded: {', '.join(components_loaded) if components_loaded else 'Basic components'}")
        
        # Log system readiness status
        if len(components_loaded) >= 2:
            logger.info("[API] System ready for high-performance operation")
        elif len(components_loaded) >= 1:
            logger.info("[WARN]  System ready with limited functionality")
        else:
            logger.warning("[ERR] System running in minimal mode")

    def _preload_pipeline_with_fallback(self):
        """Enhanced pipeline loading with comprehensive fallback handling."""
        try:
            self._preload_pipeline()
            return True
        except Exception as e:
            logger.error(f"Enhanced pipeline initialization failed: {e}")
            return False

    # ------------------------------------------------------------------
    # Session expiry
    # ------------------------------------------------------------------

    def _on_session_expired(self):
        """Handle expired auth session -- hide main window, re-show login."""
        logger.warning("Authentication session expired")

        if self.sync_checker:
            self.sync_checker.stop()

        if self.main_window:
            self.main_window.hide()

        self.auth_tokens = None
        self._show_login()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _show_error(self, message: str):
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Critical)
        msg.setWindowTitle("Sentrix Error")
        msg.setText(message)
        msg.exec()

    def _show_info(self, message: str):
        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Information)
        msg.setWindowTitle("Sentrix")
        msg.setText(message)
        msg.exec()