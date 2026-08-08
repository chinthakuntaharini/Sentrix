"""
Sentrix Desktop Application Bootstrap

Main application class that coordinates authentication, database setup,
and UI initialization.
"""

import logging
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
        self.settings: AppSettings = load_settings()
        self.auth_tokens: Optional[dict] = None

        self.db_manager = None
        self.main_window = None
        self.login_window = None
        self.sync_checker = None

        # DynamoDB Local retry timer (Req 11.3)
        self._db_retry_timer: Optional[QTimer] = None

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
        """Init DynamoDB manager and ensure tables. Shows retry dialog if Local is down."""
        try:
            from database.dynamodb_manager import DynamoDBManager
            self.db_manager = DynamoDBManager(
                region=self.settings['aws_region'],
                local_endpoint=f"http://localhost:{self.settings['dynamodb_local_port']}"
            )
            # Wire token auto-refresh (Task 19 / Req 11.5)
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
        """Try to create tables; on failure show warning and start 30-second retry."""
        if not self.db_manager:
            return
        try:
            self.db_manager.ensure_tables_exist()
            logger.info("Database tables verified/created")
            # Stop retry timer if it was running
            if self._db_retry_timer and self._db_retry_timer.isActive():
                self._db_retry_timer.stop()
        except Exception as e:
            logger.warning(f"ensure_tables_exist failed: {e}")
            # Show one-time modal warning
            if not (self._db_retry_timer and self._db_retry_timer.isActive()):
                QMessageBox.warning(
                    None,
                    "DynamoDB Local Unavailable",
                    "Could not connect to DynamoDB Local.\n\n"
                    "Detections will be buffered in memory until the connection\n"
                    "is restored. Sentrix will retry every 30 seconds.\n\n"
                    "To fix: start DynamoDB Local on port "
                    f"{self.settings.get('dynamodb_local_port', 8000)}."
                )
                # Start 30-second retry timer (Req 11.3)
                self._db_retry_timer = QTimer(self)
                self._db_retry_timer.setInterval(30_000)
                self._db_retry_timer.timeout.connect(self._try_ensure_tables)
                self._db_retry_timer.start()

    # ------------------------------------------------------------------
    # Main window
    # ------------------------------------------------------------------

    def _show_main_window(self):
        """Create main window, wire SyncChecker, show."""
        try:
            from desktop.main_window import MainWindow
            from desktop.sync_checker import SyncChecker

            # Pre-warm the AI pipeline before creating MainWindow
            # This loads torch/ultralytics/easyocr in the main thread
            # where the DLL context is stable (avoids WinError 1114)
            self._preload_pipeline()

            self.main_window = MainWindow(
                auth_tokens=self.auth_tokens,
                settings=self.settings,
                db_manager=self.db_manager
            )

            # Wire session expiry from LoginWindow
            if self.login_window:
                self.login_window.session_expired.connect(self._on_session_expired)

            # SyncChecker
            if self.db_manager:
                self.sync_checker = SyncChecker(
                    self.db_manager,
                    interval_seconds=self.settings.get('sync_interval_seconds', 60)
                )
                self.sync_checker.status_changed.connect(
                    self.main_window.on_sync_status_changed)
                self.sync_checker.start()

            self.main_window.show()
            logger.info("Main window displayed")

        except ImportError as e:
            logger.warning(f"Could not import MainWindow: {e}")
            self._show_info("Application initialised. Main window coming soon.")

    def _preload_pipeline(self):
        """
        Pre-import torch, ultralytics, and easyocr in the main Qt thread.
        Showing a progress dialog so the user sees something during load.
        This prevents WinError 1114 (DLL init failure) that occurs when
        these libraries are first imported from a QThread.
        """
        from PyQt6.QtWidgets import QProgressDialog
        from PyQt6.QtCore import Qt

        steps = [
            ("Loading AI engine…",        self._try_import_torch),
            ("Loading vehicle detector…", self._try_import_yolo),
            ("Loading OCR engine…",       self._try_import_easyocr),
        ]

        progress = QProgressDialog("Initialising Sentrix…", None, 0, len(steps))
        progress.setWindowTitle("Please Wait")
        progress.setWindowModality(Qt.WindowModality.ApplicationModal)
        progress.setMinimumDuration(0)
        progress.setMinimumWidth(350)
        progress.show()

        from PyQt6.QtWidgets import QApplication
        for i, (label, fn) in enumerate(steps):
            progress.setLabelText(label)
            progress.setValue(i)
            QApplication.processEvents()
            fn()

        progress.setValue(len(steps))
        progress.close()

    def _try_import_torch(self):
        try:
            import torch  # noqa: F401
            logger.info(f"torch pre-loaded: {torch.__version__}")
        except Exception as e:
            logger.warning(f"torch pre-load failed: {e}")

    def _try_import_yolo(self):
        try:
            from ultralytics import YOLO  # noqa: F401
            # Touch the model so it downloads/loads now rather than on first frame
            from detection.vehicle_detector import VehicleDetector
            self._preloaded_vehicle_detector = VehicleDetector(
                confidence_threshold=self.settings.get('confidence_threshold', 0.5))
            logger.info("YOLOv8 pre-loaded")
        except Exception as e:
            logger.warning(f"YOLOv8 pre-load failed: {e}")
            self._preloaded_vehicle_detector = None

    def _try_import_easyocr(self):
        try:
            from ocr.easyocr_reader import OCRReader  # noqa: F401
            if self.settings.get('ocr_enabled', True):
                self._preloaded_ocr_reader = OCRReader()
                logger.info("EasyOCR pre-loaded")
            else:
                self._preloaded_ocr_reader = None
        except Exception as e:
            logger.warning(f"EasyOCR pre-load failed: {e}")
            self._preloaded_ocr_reader = None

    # ------------------------------------------------------------------
    # Session expiry
    # ------------------------------------------------------------------

    def _on_session_expired(self):
        """Handle expired auth session — hide main window, re-show login."""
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