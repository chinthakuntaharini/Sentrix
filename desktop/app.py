"""
Sentrix Desktop Application Bootstrap

Main application class that coordinates authentication, database setup,
and UI initialization.
"""

import logging
import sys
from typing import Optional
from PyQt6.QtWidgets import QApplication, QMessageBox
from PyQt6.QtCore import QObject, pyqtSignal

from desktop.settings import load_settings, AppSettings
from desktop.auth.login_window import LoginWindow

logger = logging.getLogger(__name__)

class SentrixApp(QObject):
    """
    Main application coordinator.
    
    Handles the bootstrap sequence:
    1. Load settings
    2. Show login window
    3. Initialize database and AI components
    4. Show main window
    """
    
    # Signals
    session_expired = pyqtSignal()
    
    def __init__(self, qt_app: QApplication):
        super().__init__()
        self.qt_app = qt_app
        self.settings: AppSettings = load_settings()
        self.auth_tokens: Optional[dict] = None
        
        # Components that will be initialized after login
        self.db_manager = None
        self.main_window = None
        self.login_window = None
        
        # Start the authentication flow
        self._show_login()
    
    def _show_login(self):
        """Show the login window and start authentication."""
        try:
            # Import here to avoid circular imports
            from desktop.auth.login_window import LoginWindow
            
            self.login_window = LoginWindow(self.settings)
            self.login_window.login_successful.connect(self._on_login_successful)
            self.login_window.show()
            
        except ImportError as e:
            logger.error(f"Failed to import LoginWindow: {e}")
            self._show_error("Failed to load authentication components")
            sys.exit(1)
    
    def _on_login_successful(self, auth_tokens: dict):
        """Handle successful login and initialize the main application."""
        logger.info(f"Login successful for user: {auth_tokens.get('username', 'unknown')}")
        self.auth_tokens = auth_tokens
        
        # Hide login window
        if self.login_window:
            self.login_window.hide()
        
        try:
            self._initialize_database()
            self._initialize_components()
            self._show_main_window()
            
        except Exception as e:
            logger.error(f"Failed to initialize application: {e}", exc_info=True)
            self._show_error(f"Failed to initialize application: {str(e)}")
            sys.exit(1)
    
    def _initialize_database(self):
        """Initialize the DynamoDB manager and ensure tables exist."""
        try:
            # Import here to avoid circular imports
            from database.dynamodb_manager import DynamoDBManager
            
            self.db_manager = DynamoDBManager(
                region=self.settings['aws_region'],
                local_endpoint=f"http://localhost:{self.settings['dynamodb_local_port']}"
            )
            
            logger.info("DynamoDB manager initialized")
            
            # Try to ensure tables exist
            # Note: This might fail if DynamoDB Local is not running - we'll handle that in the actual implementation
            self.db_manager.ensure_tables_exist()
            logger.info("Database tables verified/created")
            
        except ImportError:
            logger.warning("DynamoDB manager not yet implemented, using placeholder")
            self.db_manager = None
    
    def _initialize_components(self):
        """Initialize AI pipeline components (lazy — done inside MainWindow on first feed start)."""
        logger.info("AI pipeline components will be initialised on first feed start")

    def _show_main_window(self):
        """Create and show the main application window."""
        try:
            from desktop.main_window import MainWindow
            from desktop.sync_checker import SyncChecker

            self.main_window = MainWindow(
                auth_tokens=self.auth_tokens,
                settings=self.settings,
                db_manager=self.db_manager
            )

            # Wire session expiry
            if self.login_window:
                self.login_window.session_expired.connect(self._on_session_expired)

            # Wire SyncChecker
            if self.db_manager:
                self.sync_checker = SyncChecker(
                    self.db_manager,
                    interval_seconds=self.settings.get('sync_interval_seconds', 60)
                )
                self.sync_checker.status_changed.connect(
                    self.main_window.on_sync_status_changed)
                self.sync_checker.start()
            else:
                self.sync_checker = None

            self.main_window.show()
            logger.info("Main window displayed")

        except ImportError as e:
            logger.warning(f"Could not import MainWindow: {e}")
            self._show_info("Application initialised. Main window coming soon.")
    
    def _on_session_expired(self):
        """Handle expired authentication session."""
        logger.warning("Authentication session expired")

        # Stop sync checker
        if hasattr(self, 'sync_checker') and self.sync_checker:
            self.sync_checker.stop()

        # Hide main window
        if self.main_window:
            self.main_window.hide()

        # Clear tokens
        self.auth_tokens = None

        # Show login window again
        self._show_login()
    
    def _show_error(self, message: str):
        """Show an error dialog."""
        msg_box = QMessageBox()
        msg_box.setIcon(QMessageBox.Icon.Critical)
        msg_box.setWindowTitle("Sentrix Error")
        msg_box.setText(message)
        msg_box.exec()
    
    def _show_info(self, message: str):
        """Show an info dialog."""
        msg_box = QMessageBox()
        msg_box.setIcon(QMessageBox.Icon.Information)
        msg_box.setWindowTitle("Sentrix")
        msg_box.setText(message)
        msg_box.exec()