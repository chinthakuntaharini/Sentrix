"""
Login Window

Handles AWS Cognito authentication with offline fallback using cached credentials.
"""

import logging
import json
import keyring
from typing import Dict, Any, Optional
from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QLineEdit, QPushButton, QLabel, QMessageBox, 
                             QProgressBar, QCheckBox, QFrame)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QThread, pyqtSlot
from PyQt6.QtGui import QFont, QPixmap, QIcon
from desktop.settings import AppSettings

logger = logging.getLogger(__name__)

class AuthWorker(QThread):
    """Worker thread for Cognito authentication to avoid blocking the UI."""
    
    auth_success = pyqtSignal(dict)  # AuthTokens dict
    auth_error = pyqtSignal(str)     # Error message
    
    def __init__(self, username: str, password: str, settings: AppSettings):
        super().__init__()
        self.username = username
        self.password = password
        self.settings = settings
    
    def run(self):
        """Perform authentication in background thread."""
        try:
            # Try online authentication first
            auth_tokens = self._authenticate_online()
            if auth_tokens:
                self.auth_success.emit(auth_tokens)
                return
            
            # If online auth returns None (no connection), try offline
            auth_tokens = self._authenticate_offline()
            if auth_tokens:
                self.auth_success.emit(auth_tokens)
            else:
                self.auth_error.emit("No internet connection and no valid cached credentials. Please connect to the internet for first-time login.")
                
        except Exception as e:
            logger.error(f"Authentication failed: {e}")
            self.auth_error.emit(f"Authentication failed: {str(e)}")
    
    def _authenticate_online(self) -> Optional[Dict[str, Any]]:
        """Attempt online authentication via AWS Cognito."""
        logger.info(f"Attempting authentication for user: {self.username}")
        
        try:
            # For development/demo purposes, allow demo credentials
            if self.username.lower() == 'skip' and self.password.lower() == 'skip':
                logger.info("Using development bypass authentication")
                
                from datetime import datetime, timezone
                import uuid
                
                # Create mock auth tokens for development
                auth_tokens = {
                    'id_token': 'dev_bypass_token',
                    'access_token': 'dev_bypass_token',
                    'refresh_token': 'dev_bypass_token',
                    'expires_at': datetime.now(timezone.utc).timestamp() + 86400,  # 24 hours
                    'username': 'developer',
                    'sub': str(uuid.uuid4()),
                    'offline': False
                }
                
                logger.info("Development bypass authentication successful")
                return auth_tokens
            
            # For development/demo purposes, allow demo credentials
            if self.username.lower() in ['demo', 'admin', 'test'] and self.password in ['demo', 'password', '123']:
                logger.info(f"Using demo credentials for user: {self.username}")
                
                from datetime import datetime, timezone
                import uuid
                
                # Create mock auth tokens for demo
                auth_tokens = {
                    'id_token': 'demo_id_token',
                    'access_token': 'demo_access_token',
                    'refresh_token': 'demo_refresh_token',
                    'expires_at': datetime.now(timezone.utc).timestamp() + 3600,  # 1 hour
                    'username': self.username,
                    'sub': str(uuid.uuid4()),
                    'offline': False
                }
                
                # Save to keychain
                self._save_to_keychain(auth_tokens)
                
                logger.info(f"Demo authentication successful for user: {self.username}")
                return auth_tokens
            
            logger.info("Demo credentials not matched, trying real Cognito authentication")
            
            import boto3
            from botocore.exceptions import ClientError, NoCredentialsError, EndpointConnectionError
            import jwt
            from datetime import datetime, timezone
            
            # Create Cognito client
            client = boto3.client(
                'cognito-idp',
                region_name=self.settings['aws_region']
            )
            
            # Initiate authentication
            response = client.initiate_auth(
                ClientId=self.settings['cognito_client_id'],
                AuthFlow='USER_PASSWORD_AUTH',
                AuthParameters={
                    'USERNAME': self.username,
                    'PASSWORD': self.password
                }
            )
            
            # Extract tokens
            result = response['AuthenticationResult']
            
            # Decode ID token to get user info
            id_token_data = jwt.decode(
                result['IdToken'], 
                options={"verify_signature": False}
            )
            
            # Build auth tokens structure
            auth_tokens = {
                'id_token': result['IdToken'],
                'access_token': result['AccessToken'],
                'refresh_token': result['RefreshToken'],
                'expires_at': datetime.now(timezone.utc).timestamp() + result['ExpiresIn'],
                'username': self.username,
                'sub': id_token_data.get('sub'),
                'offline': False
            }
            
            # Save to keychain
            self._save_to_keychain(auth_tokens)
            
            logger.info(f"Online authentication successful for user: {self.username}")
            return auth_tokens
            
        except ClientError as e:
            error_code = e.response.get('Error', {}).get('Code', 'Unknown')
            if error_code == 'NotAuthorizedException':
                raise Exception("Invalid username or password")
            elif error_code == 'UserNotFoundException':
                raise Exception("User not found")
            else:
                raise Exception(f"Authentication error: {error_code}")
                
        except (NoCredentialsError, EndpointConnectionError):
            logger.info("No internet connection, will try offline authentication")
            return None
            
        except ImportError as e:
            # If AWS libraries are missing, but we're using demo creds, that should have worked above
            logger.warning(f"AWS libraries not available: {e}")
            if self.username.lower() in ['demo', 'admin', 'test'] and self.password in ['demo', 'password', '123']:
                # This shouldn't happen since demo auth is above, but just in case
                raise Exception("Demo authentication should have worked but failed due to import error")
            else:
                raise Exception(f"Missing required packages for authentication: {e}")
    
    def _authenticate_offline(self) -> Optional[Dict[str, Any]]:
        """Attempt offline authentication using cached credentials."""
        try:
            cached_tokens = self._load_from_keychain()
            
            if not cached_tokens:
                logger.info("No cached credentials found")
                return None
            
            # Check if tokens are still valid (not expired)
            if cached_tokens['expires_at'] <= datetime.now(timezone.utc).timestamp():
                logger.info("Cached tokens have expired")
                return None
            
            # Mark as offline mode
            cached_tokens['offline'] = True
            
            logger.info(f"Offline authentication successful for user: {cached_tokens['username']}")
            return cached_tokens
            
        except Exception as e:
            logger.error(f"Error loading cached credentials: {e}")
            return None
    
    def _save_to_keychain(self, auth_tokens: Dict[str, Any]):
        """Save authentication tokens to OS keychain."""
        try:
            # Serialize tokens to JSON
            token_data = {
                'id_token': auth_tokens['id_token'],
                'access_token': auth_tokens['access_token'], 
                'refresh_token': auth_tokens['refresh_token'],
                'expires_at': auth_tokens['expires_at'],
                'username': auth_tokens['username'],
                'sub': auth_tokens['sub']
            }
            
            # Store in keychain
            keyring.set_password(
                "Sentrix", 
                f"user_{auth_tokens['username']}", 
                json.dumps(token_data)
            )
            
            logger.debug("Tokens saved to keychain")
            
        except Exception as e:
            logger.error(f"Error saving tokens to keychain: {e}")
    
    def _load_from_keychain(self) -> Optional[Dict[str, Any]]:
        """Load authentication tokens from OS keychain."""
        try:
            from datetime import datetime, timezone
            
            # Try to load for the current user first
            token_json = keyring.get_password("Sentrix", f"user_{self.username}")
            
            if not token_json:
                # Try to find any stored credentials
                # Note: keyring doesn't have a list function, so we'll try common usernames
                for username in ["admin", "user", "test"]:
                    token_json = keyring.get_password("Sentrix", f"user_{username}")
                    if token_json:
                        break
            
            if not token_json:
                return None
            
            # Parse JSON
            token_data = json.loads(token_json)
            
            return token_data
            
        except Exception as e:
            logger.error(f"Error loading tokens from keychain: {e}")
            return None

class LoginWindow(QDialog):
    """
    Login dialog with Cognito authentication and offline fallback.
    """
    
    login_successful = pyqtSignal(dict)   # Emits AuthTokens dict
    session_expired  = pyqtSignal()       # Emitted when token refresh fails
    
    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        
        self.settings = settings
        self.auth_worker = None
        
        self._setup_ui()
        self._setup_connections()
        
        logger.debug("Login window initialized")
    
    def _setup_ui(self):
        """Set up the login window UI."""
        self.setWindowTitle("Sentrix - Login")
        self.setFixedSize(400, 300)
        self.setModal(True)
        
        # Main layout
        layout = QVBoxLayout()
        self.setLayout(layout)
        
        # Header with logo/title
        header_frame = QFrame()
        header_layout = QVBoxLayout(header_frame)
        
        title_label = QLabel("Sentrix")
        title_label.setFont(QFont("Arial", 24, QFont.Weight.Bold))
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setStyleSheet("color: #2c3e50; margin: 10px;")
        
        subtitle_label = QLabel("Vehicle Surveillance System")
        subtitle_label.setFont(QFont("Arial", 12))
        subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle_label.setStyleSheet("color: #7f8c8d; margin-bottom: 20px;")
        
        header_layout.addWidget(title_label)
        header_layout.addWidget(subtitle_label)
        
        layout.addWidget(header_frame)
        
        # Login form
        form_frame = QFrame()
        form_layout = QFormLayout(form_frame)
        
        # Username field
        self.username_input = QLineEdit()
        self.username_input.setPlaceholderText("Enter your username")
        self.username_input.setMinimumHeight(30)
        form_layout.addRow("Username:", self.username_input)
        
        # Password field
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Enter your password")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.password_input.setMinimumHeight(30)
        form_layout.addRow("Password:", self.password_input)
        
        # Remember me checkbox
        self.remember_checkbox = QCheckBox("Remember me")
        self.remember_checkbox.setChecked(True)
        form_layout.addRow("", self.remember_checkbox)
        
        layout.addWidget(form_frame)
        
        # Progress bar (initially hidden)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate progress
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        
        # Buttons
        button_layout = QHBoxLayout()
        
        self.login_button = QPushButton("Sign In")
        self.login_button.setMinimumHeight(35)
        self.login_button.setDefault(True)
        self.login_button.setStyleSheet("""
            QPushButton {
                background-color: #3498db;
                color: white;
                border: none;
                border-radius: 5px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #2980b9;
            }
            QPushButton:pressed {
                background-color: #21618c;
            }
            QPushButton:disabled {
                background-color: #bdc3c7;
            }
        """)
        
        cancel_button = QPushButton("Cancel")
        cancel_button.setMinimumHeight(35)
        cancel_button.clicked.connect(self.reject)
        
        button_layout.addWidget(cancel_button)
        button_layout.addWidget(self.login_button)
        
        layout.addLayout(button_layout)
        
        # Status/error message
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet("color: #e74c3c; margin: 10px;")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        
        # Demo credentials info
        demo_info = QLabel("Demo credentials: username='demo', password='demo'\nOr use 'skip' / 'skip' to bypass authentication")
        demo_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        demo_info.setStyleSheet("color: #7f8c8d; font-size: 10px; margin: 5px;")
        layout.addWidget(demo_info)
        
        # Set focus to username field
        self.username_input.setFocus()
    
    def _setup_connections(self):
        """Set up signal connections."""
        self.login_button.clicked.connect(self._attempt_login)
        self.password_input.returnPressed.connect(self._attempt_login)
        self.username_input.returnPressed.connect(self.password_input.setFocus)
    
    def _attempt_login(self):
        """Start the authentication process."""
        username = self.username_input.text().strip()
        password = self.password_input.text()
        
        # Validate inputs
        if not username:
            self._show_error("Please enter your username")
            self.username_input.setFocus()
            return
        
        if not password:
            self._show_error("Please enter your password") 
            self.password_input.setFocus()
            return
        
        # Clear any previous error message
        self.status_label.clear()
        
        # Show progress and disable form
        self._set_loading_state(True)
        
        # Start authentication worker thread
        self.auth_worker = AuthWorker(username, password, self.settings)
        self.auth_worker.auth_success.connect(self._on_auth_success)
        self.auth_worker.auth_error.connect(self._on_auth_error)
        self.auth_worker.finished.connect(lambda: self._set_loading_state(False))
        self.auth_worker.start()
        
        logger.info(f"Authentication attempt started for user: {username}")
    
    @pyqtSlot(dict)
    def _on_auth_success(self, auth_tokens: Dict[str, Any]):
        """Handle successful authentication."""
        logger.info(f"Authentication successful for user: {auth_tokens.get('username')}")
        
        # Hide the dialog and emit success
        self.hide()
        self.login_successful.emit(auth_tokens)
    
    @pyqtSlot(str)
    def _on_auth_error(self, error_message: str):
        """Handle authentication error."""
        logger.warning(f"Authentication failed: {error_message}")
        self._show_error(error_message)
    
    def _show_error(self, message: str):
        """Display an error message to the user."""
        self.status_label.setText(message)
        self.status_label.setStyleSheet("color: #e74c3c; margin: 10px;")
    
    def _show_info(self, message: str):
        """Display an info message to the user."""
        self.status_label.setText(message)
        self.status_label.setStyleSheet("color: #3498db; margin: 10px;")
    
    def _set_loading_state(self, loading: bool):
        """Enable/disable loading state UI."""
        self.login_button.setEnabled(not loading)
        self.username_input.setEnabled(not loading)
        self.password_input.setEnabled(not loading)
        self.progress_bar.setVisible(loading)
        
        if loading:
            self.login_button.setText("Signing In...")
        else:
            self.login_button.setText("Sign In")
    
    def closeEvent(self, event):
        """Handle window close event."""
        # Stop any running authentication worker
        if self.auth_worker and self.auth_worker.isRunning():
            self.auth_worker.terminate()
            self.auth_worker.wait()
        
        event.accept()

    # ------------------------------------------------------------------
    # Token refresh (called by SentrixApp on ExpiredTokenException)
    # ------------------------------------------------------------------

    def refresh_session(self, refresh_token: str) -> dict | None:
        """
        Use the Cognito REFRESH_TOKEN_AUTH flow to obtain new tokens.

        Returns an updated AuthTokens dict on success, or None on failure.
        On failure the `session_expired` signal is emitted so the app
        can hide the MainWindow and re-show the LoginWindow.
        """
        from datetime import datetime, timezone

        try:
            import boto3
            from botocore.exceptions import ClientError

            client = boto3.client(
                'cognito-idp',
                region_name=self.settings.get('aws_region', 'us-east-1')
            )

            response = client.initiate_auth(
                ClientId=self.settings.get('cognito_client_id', ''),
                AuthFlow='REFRESH_TOKEN_AUTH',
                AuthParameters={'REFRESH_TOKEN': refresh_token}
            )

            result = response['AuthenticationResult']

            # Load the cached record so we can preserve username / sub / refresh_token
            cached = None
            try:
                import keyring, json
                # Try common usernames stored in keychain
                for uname in ['admin', 'user', 'test', 'demo']:
                    raw = keyring.get_password("Sentrix", f"user_{uname}")
                    if raw:
                        cached = json.loads(raw)
                        break
            except Exception:
                pass

            tokens: dict = {
                'id_token':      result.get('IdToken',      cached.get('id_token', '') if cached else ''),
                'access_token':  result.get('AccessToken',  cached.get('access_token', '') if cached else ''),
                'refresh_token': refresh_token,   # Cognito does not rotate this in REFRESH flow
                'expires_at':    datetime.now(timezone.utc).timestamp() + result.get('ExpiresIn', 3600),
                'username':      cached.get('username', 'unknown') if cached else 'unknown',
                'sub':           cached.get('sub', '') if cached else '',
                'offline':       False,
            }

            # Update keychain with new tokens
            try:
                import keyring, json
                keyring.set_password(
                    "Sentrix",
                    f"user_{tokens['username']}",
                    json.dumps({k: v for k, v in tokens.items() if k != 'offline'})
                )
            except Exception as e:
                logger.warning(f"Could not update keychain after refresh: {e}")

            logger.info("Session refreshed successfully")
            return tokens

        except Exception as e:
            logger.warning(f"Token refresh failed: {e}")
            self.session_expired.emit()
            return None