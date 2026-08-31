"""
Login & Authentication Window for Sentrix

Provides modern AWS Cognito authentication workflow:
- Sign In (USER_PASSWORD_AUTH with token caching)
- Sign Up with Email Verification (Sign up -> OTP to email)
- Email Verification (Confirm sign up with 6-digit code)
- Resend Verification Code with cooldown
- Forgot / Reset Password via email OTP
- Quick AWS Cognito configuration dialog
- Offline & Keychain token cache fallback
"""

import logging
import json
import keyring
from typing import Dict, Any, Optional
from datetime import datetime, timezone

from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QLineEdit,
    QPushButton, QLabel, QMessageBox, QProgressBar, QCheckBox,
    QFrame, QStackedWidget, QWidget, QGroupBox
)
from PyQt6.QtCore import Qt, pyqtSignal, QTimer, QThread, pyqtSlot
from PyQt6.QtGui import QFont, QIcon

from desktop.settings import AppSettings, save_settings
from desktop.auth.cognito_manager import CognitoAuthManager, UserNotConfirmedError

logger = logging.getLogger(__name__)


# =====================================================================
# Background Worker Threads
# =====================================================================

class SignInWorker(QThread):
    """Background thread for signing in."""
    success = pyqtSignal(dict)
    unconfirmed = pyqtSignal(str, str)  # username, email
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str, password: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username
        self.password = password

    def run(self):
        try:
            tokens = self.cognito_mgr.sign_in(self.username, self.password)
            self.success.emit(tokens)
        except UserNotConfirmedError as e:
            self.unconfirmed.emit(self.username, str(e))
        except Exception as e:
            logger.error(f"Sign in failed: {e}")
            self.error.emit(str(e))


class SignUpWorker(QThread):
    """Background thread for user registration."""
    success = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str, password: str, email: str, name: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username
        self.password = password
        self.email = email
        self.name = name

    def run(self):
        try:
            result = self.cognito_mgr.sign_up(self.username, self.password, self.email, self.name)
            self.success.emit(result)
        except Exception as e:
            logger.error(f"Sign up failed: {e}")
            self.error.emit(str(e))


class ConfirmSignUpWorker(QThread):
    """Background thread for verifying email confirmation code."""
    success = pyqtSignal()
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str, code: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username
        self.code = code

    def run(self):
        try:
            self.cognito_mgr.confirm_sign_up(self.username, self.code)
            self.success.emit()
        except Exception as e:
            logger.error(f"Confirm sign up failed: {e}")
            self.error.emit(str(e))


class ResendCodeWorker(QThread):
    """Background thread for resending verification code."""
    success = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username

    def run(self):
        try:
            details = self.cognito_mgr.resend_confirmation_code(self.username)
            self.success.emit(details)
        except Exception as e:
            logger.error(f"Resend code failed: {e}")
            self.error.emit(str(e))


class ForgotPasswordWorker(QThread):
    """Background thread for initiating forgot password."""
    success = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username

    def run(self):
        try:
            details = self.cognito_mgr.forgot_password(self.username)
            self.success.emit(details)
        except Exception as e:
            logger.error(f"Forgot password failed: {e}")
            self.error.emit(str(e))


class ConfirmForgotPasswordWorker(QThread):
    """Background thread for confirming new password with code."""
    success = pyqtSignal()
    error = pyqtSignal(str)

    def __init__(self, cognito_mgr: CognitoAuthManager, username: str, code: str, new_password: str):
        super().__init__()
        self.cognito_mgr = cognito_mgr
        self.username = username
        self.code = code
        self.new_password = new_password

    def run(self):
        try:
            self.cognito_mgr.confirm_forgot_password(self.username, self.code, self.new_password)
            self.success.emit()
        except Exception as e:
            logger.error(f"Password reset confirmation failed: {e}")
            self.error.emit(str(e))


# =====================================================================
# AWS Cognito Quick Config Dialog
# =====================================================================

class CognitoConfigDialog(QDialog):
    """Modal dialog to configure AWS Cognito User Pool settings."""
    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.setWindowTitle("AWS Cognito Configuration")
        self.setMinimumWidth(450)
        self.setModal(True)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)

        info = QLabel("Configure your AWS Cognito User Pool for email authentication.\n"
                      "Ensure your User Pool allows EMAIL sign-in and public app client.")
        info.setWordWrap(True)
        info.setStyleSheet("color: #7f8c8d; margin-bottom: 10px;")
        layout.addWidget(info)

        form = QFormLayout()

        self.region_edit = QLineEdit(self.settings.get("aws_region", "us-east-1"))
        self.region_edit.setPlaceholderText("us-east-1")
        form.addRow("AWS Region:", self.region_edit)

        self.pool_id_edit = QLineEdit(self.settings.get("cognito_user_pool_id", ""))
        self.pool_id_edit.setPlaceholderText("us-east-1_XXXXXXXXX")
        form.addRow("User Pool ID:", self.pool_id_edit)

        self.client_id_edit = QLineEdit(self.settings.get("cognito_client_id", ""))
        self.client_id_edit.setPlaceholderText("Cognito App Client ID")
        form.addRow("App Client ID:", self.client_id_edit)

        self.secret_edit = QLineEdit(self.settings.get("cognito_client_secret", ""))
        self.secret_edit.setPlaceholderText("Optional (leave empty for public clients)")
        self.secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Client Secret:", self.secret_edit)

        layout.addLayout(form)

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        btn_row = QHBoxLayout()
        test_btn = QPushButton("Test Connection")
        test_btn.clicked.connect(self._test_connection)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Save & Apply")
        save_btn.setDefault(True)
        save_btn.setStyleSheet("background-color: #3498db; color: white; font-weight: bold;")
        save_btn.clicked.connect(self._save)

        btn_row.addWidget(test_btn)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

    def _test_connection(self):
        mgr = CognitoAuthManager(
            user_pool_id=self.pool_id_edit.text().strip(),
            client_id=self.client_id_edit.text().strip(),
            client_secret=self.secret_edit.text().strip(),
            region=self.region_edit.text().strip(),
            aws_access_key_id=self.settings.get("aws_access_key_id", ""),
            aws_secret_access_key=self.settings.get("aws_secret_access_key", ""),
            aws_session_token=self.settings.get("aws_session_token", "")
        )
        ok, msg, details = mgr.test_connection()
        if ok:
            self.status_label.setText(f" [OK] {msg}")
            self.status_label.setStyleSheet("color: #27ae60; font-weight: bold;")
        else:
            self.status_label.setText(f" [ERR] {msg}")
            self.status_label.setStyleSheet("color: #e74c3c; font-weight: bold;")

    def _save(self):
        self.settings["aws_region"] = self.region_edit.text().strip()
        self.settings["cognito_user_pool_id"] = self.pool_id_edit.text().strip()
        self.settings["cognito_client_id"] = self.client_id_edit.text().strip()
        self.settings["cognito_client_secret"] = self.secret_edit.text().strip()
        save_settings(self.settings)
        self.accept()


# =====================================================================
# Main Login & Auth Window
# =====================================================================

class LoginWindow(QDialog):
    """
    Unified Authentication dialog for Sentrix:
    - Sign In
    - Create Account (Sign Up with Email OTP verification)
    - Verify Email (Confirm OTP)
    - Forgot / Reset Password
    - Offline fallback
    """

    login_successful = pyqtSignal(dict)   # Emits AuthTokens dict
    session_expired  = pyqtSignal()       # Emitted when token refresh fails

    PAGE_SIGN_IN = 0
    PAGE_SIGN_UP = 1
    PAGE_VERIFY_EMAIL = 2
    PAGE_FORGOT_PW = 3

    def __init__(self, settings: AppSettings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self.cognito_mgr = None
        self._active_worker = None
        self._resend_timer = QTimer(self)
        self._resend_cooldown = 0

        self._init_cognito_manager()
        self._setup_ui()
        self._setup_connections()

        logger.debug("Login window initialized")

    def _init_cognito_manager(self):
        """Initialize or refresh the CognitoAuthManager instance."""
        self.cognito_mgr = CognitoAuthManager(
            user_pool_id=self.settings.get("cognito_user_pool_id", ""),
            client_id=self.settings.get("cognito_client_id", ""),
            client_secret=self.settings.get("cognito_client_secret", ""),
            region=self.settings.get("aws_region", "us-east-1"),
            aws_access_key_id=self.settings.get("aws_access_key_id", ""),
            aws_secret_access_key=self.settings.get("aws_secret_access_key", ""),
            aws_session_token=self.settings.get("aws_session_token", "")
        )

    # ------------------------------------------------------------------
    # UI Setup
    # ------------------------------------------------------------------

    def _setup_ui(self):
        self.setWindowTitle("Sentrix - Authentication")
        self.setFixedSize(460, 560)
        self.setModal(True)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24, 20, 24, 20)
        main_layout.setSpacing(12)

        # Header Frame
        header = QFrame()
        h_layout = QVBoxLayout(header)
        h_layout.setContentsMargins(0, 0, 0, 0)
        h_layout.setSpacing(2)

        title = QLabel("Sentrix")
        title.setFont(QFont("Arial", 22, QFont.Weight.Bold))
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("color: #1a252f; letter-spacing: 1px;")

        subtitle = QLabel("Vehicle Surveillance & AI Intelligence")
        subtitle.setFont(QFont("Arial", 10))
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setStyleSheet("color: #7f8c8d; margin-bottom: 8px;")

        h_layout.addWidget(title)
        h_layout.addWidget(subtitle)
        main_layout.addWidget(header)

        # Stacked Widget for Auth Views
        self.stack = QStackedWidget()
        self.stack.addWidget(self._create_sign_in_page())        # Index 0
        self.stack.addWidget(self._create_sign_up_page())        # Index 1
        self.stack.addWidget(self._create_verify_email_page())   # Index 2
        self.stack.addWidget(self._create_forgot_pw_page())      # Index 3
        main_layout.addWidget(self.stack)

        # Global Progress Bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setFixedHeight(4)
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet("QProgressBar::chunk { background-color: #3498db; }")
        main_layout.addWidget(self.progress_bar)

        # Global Status / Alert Label
        self.status_label = QLabel("")
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color: #e74c3c; font-size: 11px;")
        main_layout.addWidget(self.status_label)

        # Bottom Bar: AWS Config & Demo bypass info
        footer_layout = QHBoxLayout()
        self.aws_config_btn = QPushButton("⚙ Configure AWS")
        self.aws_config_btn.setFlat(True)
        self.aws_config_btn.setStyleSheet("color: #3498db; font-size: 11px; text-decoration: underline;")
        self.aws_config_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aws_config_btn.clicked.connect(self._open_cognito_config)

        demo_hint = QLabel("Demo: username='demo', password='demo'")
        demo_hint.setStyleSheet("color: #95a5a6; font-size: 10px;")

        footer_layout.addWidget(self.aws_config_btn)
        footer_layout.addStretch()
        footer_layout.addWidget(demo_hint)
        main_layout.addLayout(footer_layout)

    # ------------------------------------------------------------------
    # Page 0: Sign In
    # ------------------------------------------------------------------

    def _create_sign_in_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.signin_username_input = QLineEdit()
        self.signin_username_input.setPlaceholderText("Email or Username")
        self.signin_username_input.setMinimumHeight(34)
        form.addRow("Username / Email:", self.signin_username_input)

        self.signin_password_input = QLineEdit()
        self.signin_password_input.setPlaceholderText("Password")
        self.signin_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.signin_password_input.setMinimumHeight(34)
        form.addRow("Password:", self.signin_password_input)

        self.remember_checkbox = QCheckBox("Remember my credentials on this device")
        self.remember_checkbox.setChecked(True)
        form.addRow("", self.remember_checkbox)

        layout.addLayout(form)

        # Sign In Button
        self.signin_btn = QPushButton("Sign In")
        self.signin_btn.setMinimumHeight(38)
        self.signin_btn.setDefault(True)
        self.signin_btn.setStyleSheet("""
            QPushButton {
                background-color: #2980b9;
                color: white;
                font-weight: bold;
                font-size: 13px;
                border-radius: 6px;
            }
            QPushButton:hover { background-color: #3498db; }
            QPushButton:pressed { background-color: #1f618d; }
            QPushButton:disabled { background-color: #bdc3c7; }
        """)
        layout.addWidget(self.signin_btn)

        # Links
        links_layout = QHBoxLayout()
        self.to_signup_btn = QPushButton("Create Account (Sign Up)")
        self.to_signup_btn.setFlat(True)
        self.to_signup_btn.setStyleSheet("color: #2980b9; font-size: 12px; font-weight: 500;")
        self.to_signup_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.to_forgot_btn = QPushButton("Forgot Password?")
        self.to_forgot_btn.setFlat(True)
        self.to_forgot_btn.setStyleSheet("color: #7f8c8d; font-size: 11px;")
        self.to_forgot_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        links_layout.addWidget(self.to_signup_btn)
        links_layout.addStretch()
        links_layout.addWidget(self.to_forgot_btn)
        layout.addLayout(links_layout)

        layout.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 1: Sign Up (Create Account)
    # ------------------------------------------------------------------

    def _create_sign_up_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header_lbl = QLabel("Create a New Account")
        header_lbl.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        header_lbl.setStyleSheet("color: #2c3e50;")
        layout.addWidget(header_lbl)

        form = QFormLayout()
        form.setSpacing(6)

        self.signup_name_input = QLineEdit()
        self.signup_name_input.setPlaceholderText("e.g. John Doe (Optional)")
        self.signup_name_input.setMinimumHeight(32)
        form.addRow("Full Name:", self.signup_name_input)

        self.signup_email_input = QLineEdit()
        self.signup_email_input.setPlaceholderText("user@company.com")
        self.signup_email_input.setMinimumHeight(32)
        form.addRow("Email Address *:", self.signup_email_input)

        self.signup_password_input = QLineEdit()
        self.signup_password_input.setPlaceholderText("Minimum 8 characters")
        self.signup_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.signup_password_input.setMinimumHeight(32)
        form.addRow("Password *:", self.signup_password_input)

        self.signup_confirm_pw_input = QLineEdit()
        self.signup_confirm_pw_input.setPlaceholderText("Re-type password")
        self.signup_confirm_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.signup_confirm_pw_input.setMinimumHeight(32)
        form.addRow("Confirm Password *:", self.signup_confirm_pw_input)

        layout.addLayout(form)

        info = QLabel(" A verification code will be sent to your email to verify your identity.")
        info.setStyleSheet("color: #7f8c8d; font-size: 10px;")
        info.setWordWrap(True)
        layout.addWidget(info)

        self.signup_submit_btn = QPushButton("Send Verification Code & Sign Up")
        self.signup_submit_btn.setMinimumHeight(36)
        self.signup_submit_btn.setStyleSheet("""
            QPushButton {
                background-color: #27ae60;
                color: white;
                font-weight: bold;
                font-size: 12px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #2ecc71; }
            QPushButton:disabled { background-color: #bdc3c7; }
        """)
        layout.addWidget(self.signup_submit_btn)

        self.signup_to_signin_btn = QPushButton("← Already have an account? Sign In")
        self.signup_to_signin_btn.setFlat(True)
        self.signup_to_signin_btn.setStyleSheet("color: #3498db; font-size: 11px;")
        self.signup_to_signin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.signup_to_signin_btn)

        layout.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 2: Email Verification (OTP Confirmation)
    # ------------------------------------------------------------------

    def _create_verify_email_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header_lbl = QLabel("Verify Your Email Address")
        header_lbl.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        header_lbl.setStyleSheet("color: #2c3e50;")
        layout.addWidget(header_lbl)

        self.verify_info_lbl = QLabel("We sent a 6-digit confirmation code to your email. Enter it below to activate your account:")
        self.verify_info_lbl.setWordWrap(True)
        self.verify_info_lbl.setStyleSheet("color: #555; font-size: 11px;")
        layout.addWidget(self.verify_info_lbl)

        form = QFormLayout()
        form.setSpacing(8)

        self.verify_username_input = QLineEdit()
        self.verify_username_input.setPlaceholderText("Email or Username")
        self.verify_username_input.setMinimumHeight(32)
        form.addRow("Account / Email:", self.verify_username_input)

        self.verify_code_input = QLineEdit()
        self.verify_code_input.setPlaceholderText("e.g. 123456")
        self.verify_code_input.setMaxLength(10)
        self.verify_code_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verify_code_input.setFont(QFont("Arial", 14, QFont.Weight.Bold))
        self.verify_code_input.setMinimumHeight(38)
        self.verify_code_input.setStyleSheet("letter-spacing: 4px;")
        form.addRow("Verification Code:", self.verify_code_input)

        layout.addLayout(form)

        self.verify_submit_btn = QPushButton("Verify Email & Activate Account")
        self.verify_submit_btn.setMinimumHeight(36)
        self.verify_submit_btn.setStyleSheet("""
            QPushButton {
                background-color: #2980b9;
                color: white;
                font-weight: bold;
                font-size: 12px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #3498db; }
            QPushButton:disabled { background-color: #bdc3c7; }
        """)
        layout.addWidget(self.verify_submit_btn)

        # Resend code row
        resend_row = QHBoxLayout()
        self.resend_code_btn = QPushButton("Resend Confirmation Code")
        self.resend_code_btn.setFlat(True)
        self.resend_code_btn.setStyleSheet("color: #e67e22; font-size: 11px; font-weight: bold;")
        self.resend_code_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        self.verify_back_to_signin_btn = QPushButton("← Back to Sign In")
        self.verify_back_to_signin_btn.setFlat(True)
        self.verify_back_to_signin_btn.setStyleSheet("color: #7f8c8d; font-size: 11px;")
        self.verify_back_to_signin_btn.setCursor(Qt.CursorShape.PointingHandCursor)

        resend_row.addWidget(self.resend_code_btn)
        resend_row.addStretch()
        resend_row.addWidget(self.verify_back_to_signin_btn)
        layout.addLayout(resend_row)

        layout.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 3: Forgot / Reset Password
    # ------------------------------------------------------------------

    def _create_forgot_pw_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        header_lbl = QLabel("Reset Password")
        header_lbl.setFont(QFont("Arial", 13, QFont.Weight.Bold))
        header_lbl.setStyleSheet("color: #2c3e50;")
        layout.addWidget(header_lbl)

        form = QFormLayout()
        form.setSpacing(6)

        self.forgot_username_input = QLineEdit()
        self.forgot_username_input.setPlaceholderText("Email or Username")
        self.forgot_username_input.setMinimumHeight(32)
        form.addRow("Account Email:", self.forgot_username_input)

        self.forgot_send_code_btn = QPushButton("Send Reset Code to Email")
        self.forgot_send_code_btn.setStyleSheet("background-color: #f39c12; color: white; font-weight: bold; border-radius: 4px; padding: 4px;")
        form.addRow("", self.forgot_send_code_btn)

        self.forgot_code_input = QLineEdit()
        self.forgot_code_input.setPlaceholderText("6-digit code from email")
        self.forgot_code_input.setMinimumHeight(32)
        form.addRow("Reset Code:", self.forgot_code_input)

        self.forgot_new_pw_input = QLineEdit()
        self.forgot_new_pw_input.setPlaceholderText("New Password")
        self.forgot_new_pw_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.forgot_new_pw_input.setMinimumHeight(32)
        form.addRow("New Password:", self.forgot_new_pw_input)

        layout.addLayout(form)

        self.forgot_submit_btn = QPushButton("Set New Password & Proceed")
        self.forgot_submit_btn.setMinimumHeight(36)
        self.forgot_submit_btn.setStyleSheet("""
            QPushButton {
                background-color: #27ae60;
                color: white;
                font-weight: bold;
                font-size: 12px;
                border-radius: 5px;
            }
            QPushButton:hover { background-color: #2ecc71; }
            QPushButton:disabled { background-color: #bdc3c7; }
        """)
        layout.addWidget(self.forgot_submit_btn)

        self.forgot_back_to_signin_btn = QPushButton("← Back to Sign In")
        self.forgot_back_to_signin_btn.setFlat(True)
        self.forgot_back_to_signin_btn.setStyleSheet("color: #3498db; font-size: 11px;")
        self.forgot_back_to_signin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.forgot_back_to_signin_btn)

        layout.addStretch()
        return page

    # ------------------------------------------------------------------
    # Connections & Navigation
    # ------------------------------------------------------------------

    def _setup_connections(self):
        # Sign in page
        self.signin_btn.clicked.connect(self._on_sign_in)
        self.signin_password_input.returnPressed.connect(self._on_sign_in)
        self.signin_username_input.returnPressed.connect(self.signin_password_input.setFocus)
        self.to_signup_btn.clicked.connect(lambda: self._switch_page(self.PAGE_SIGN_UP))
        self.to_forgot_btn.clicked.connect(lambda: self._switch_page(self.PAGE_FORGOT_PW))

        # Sign up page
        self.signup_submit_btn.clicked.connect(self._on_sign_up)
        self.signup_to_signin_btn.clicked.connect(lambda: self._switch_page(self.PAGE_SIGN_IN))

        # Verify email page
        self.verify_submit_btn.clicked.connect(self._on_verify_code)
        self.resend_code_btn.clicked.connect(self._on_resend_code)
        self.verify_back_to_signin_btn.clicked.connect(lambda: self._switch_page(self.PAGE_SIGN_IN))

        # Forgot password page
        self.forgot_send_code_btn.clicked.connect(self._on_forgot_send_code)
        self.forgot_submit_btn.clicked.connect(self._on_forgot_submit)
        self.forgot_back_to_signin_btn.clicked.connect(lambda: self._switch_page(self.PAGE_SIGN_IN))

        # Timer for resend cooldown
        self._resend_timer.timeout.connect(self._update_resend_timer)

    def _switch_page(self, page_index: int):
        self.status_label.clear()
        self.stack.setCurrentIndex(page_index)
        if page_index == self.PAGE_SIGN_IN:
            self.signin_username_input.setFocus()
        elif page_index == self.PAGE_SIGN_UP:
            self.signup_email_input.setFocus()
        elif page_index == self.PAGE_VERIFY_EMAIL:
            self.verify_code_input.setFocus()
        elif page_index == self.PAGE_FORGOT_PW:
            self.forgot_username_input.setFocus()

    def _set_loading(self, loading: bool, message: str = ""):
        self.progress_bar.setVisible(loading)
        self.signin_btn.setEnabled(not loading)
        self.signup_submit_btn.setEnabled(not loading)
        self.verify_submit_btn.setEnabled(not loading)
        self.forgot_submit_btn.setEnabled(not loading)
        self.forgot_send_code_btn.setEnabled(not loading)

        if loading and message:
            self.status_label.setText(message)
            self.status_label.setStyleSheet("color: #3498db; font-size: 11px;")

    def _show_error(self, message: str):
        self.status_label.setText(f"[!] {message}")
        self.status_label.setStyleSheet("color: #e74c3c; font-weight: bold; font-size: 11px;")

    def _show_success(self, message: str):
        self.status_label.setText(f"[OK] {message}")
        self.status_label.setStyleSheet("color: #27ae60; font-weight: bold; font-size: 11px;")

    def _open_cognito_config(self):
        dlg = CognitoConfigDialog(self.settings, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._init_cognito_manager()
            self._show_success("AWS Cognito configuration updated")

    # ------------------------------------------------------------------
    # Actions: Sign In
    # ------------------------------------------------------------------

    def _on_sign_in(self):
        username = self.signin_username_input.text().strip()
        password = self.signin_password_input.text()

        if not username:
            self._show_error("Please enter your username or email")
            self.signin_username_input.setFocus()
            return
        if not password:
            self._show_error("Please enter your password")
            self.signin_password_input.setFocus()
            return

        self._set_loading(True, "Authenticating with AWS Cognito...")

        self._active_worker = SignInWorker(self.cognito_mgr, username, password)
        self._active_worker.success.connect(self._on_sign_in_success)
        self._active_worker.unconfirmed.connect(self._on_user_unconfirmed)
        self._active_worker.error.connect(self._on_sign_in_error)
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()

    @pyqtSlot(dict)
    def _on_sign_in_success(self, auth_tokens: dict):
        logger.info(f"Authentication successful for user: {auth_tokens.get('username')}")
        if self.remember_checkbox.isChecked():
            self._save_to_keychain(auth_tokens)
        self.hide()
        self.login_successful.emit(auth_tokens)

    @pyqtSlot(str, str)
    def _on_user_unconfirmed(self, username: str, msg: str):
        self.verify_username_input.setText(username)
        self._switch_page(self.PAGE_VERIFY_EMAIL)
        self._show_error("Your email is not verified yet. Please enter the verification code sent to your email.")

    @pyqtSlot(str)
    def _on_sign_in_error(self, err: str):
        # Check if offline fallback is possible
        cached = self._load_from_keychain()
        if cached:
            logger.info("Online login failed, attempting offline cached login")
            self._show_success("Logged in using cached credentials (Offline Mode)")
            cached["offline"] = True
            self.hide()
            self.login_successful.emit(cached)
            return

        self._show_error(err)

    # ------------------------------------------------------------------
    # Actions: Sign Up
    # ------------------------------------------------------------------

    def _on_sign_up(self):
        email = self.signup_email_input.text().strip()
        name = self.signup_name_input.text().strip()
        password = self.signup_password_input.text()
        confirm_pw = self.signup_confirm_pw_input.text()

        if not email or "@" not in email:
            self._show_error("Please enter a valid email address")
            self.signup_email_input.setFocus()
            return
        if len(password) < 6:
            self._show_error("Password must be at least 6 characters long")
            self.signup_password_input.setFocus()
            return
        if password != confirm_pw:
            self._show_error("Passwords do not match")
            self.signup_confirm_pw_input.setFocus()
            return

        self._set_loading(True, "Creating account and sending verification email...")
        self._active_worker = SignUpWorker(self.cognito_mgr, email, password, email, name)
        self._active_worker.success.connect(self._on_sign_up_success)
        self._active_worker.error.connect(lambda err: self._show_error(err))
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()

    @pyqtSlot(dict)
    def _on_sign_up_success(self, result: dict):
        email = self.signup_email_input.text().strip()
        self.verify_username_input.setText(email)
        self._switch_page(self.PAGE_VERIFY_EMAIL)
        self._show_success(f"Verification code sent to {email}! Please enter it below.")
        self._start_resend_cooldown(60)

    # ------------------------------------------------------------------
    # Actions: Verify Email
    # ------------------------------------------------------------------

    def _on_verify_code(self):
        username = self.verify_username_input.text().strip()
        code = self.verify_code_input.text().strip()

        if not username:
            self._show_error("Please enter your account email / username")
            return
        if not code:
            self._show_error("Please enter the verification code from your email")
            self.verify_code_input.setFocus()
            return

        self._set_loading(True, "Verifying confirmation code...")
        self._active_worker = ConfirmSignUpWorker(self.cognito_mgr, username, code)
        self._active_worker.success.connect(self._on_verify_code_success)
        self._active_worker.error.connect(lambda err: self._show_error(err))
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()

    @pyqtSlot()
    def _on_verify_code_success(self):
        username = self.verify_username_input.text().strip()
        self.signin_username_input.setText(username)
        self._switch_page(self.PAGE_SIGN_IN)
        self._show_success("Email verified successfully! You can now Sign In.")

    def _on_resend_code(self):
        username = self.verify_username_input.text().strip()
        if not username:
            self._show_error("Please enter your email to resend code")
            return

        self._set_loading(True, "Resending verification email...")
        self._active_worker = ResendCodeWorker(self.cognito_mgr, username)
        self._active_worker.success.connect(lambda res: self._show_success(f"New code sent to {username}!"))
        self._active_worker.error.connect(lambda err: self._show_error(err))
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()
        self._start_resend_cooldown(60)

    def _start_resend_cooldown(self, seconds: int):
        self._resend_cooldown = seconds
        self.resend_code_btn.setEnabled(False)
        self.resend_code_btn.setText(f"Resend in {self._resend_cooldown}s")
        self._resend_timer.start(1000)

    def _update_resend_timer(self):
        self._resend_cooldown -= 1
        if self._resend_cooldown <= 0:
            self._resend_timer.stop()
            self.resend_code_btn.setEnabled(True)
            self.resend_code_btn.setText("Resend Confirmation Code")
        else:
            self.resend_code_btn.setText(f"Resend in {self._resend_cooldown}s")

    # ------------------------------------------------------------------
    # Actions: Forgot Password
    # ------------------------------------------------------------------

    def _on_forgot_send_code(self):
        username = self.forgot_username_input.text().strip()
        if not username:
            self._show_error("Please enter your account email")
            self.forgot_username_input.setFocus()
            return

        self._set_loading(True, "Sending password reset code...")
        self._active_worker = ForgotPasswordWorker(self.cognito_mgr, username)
        self._active_worker.success.connect(lambda res: self._show_success(f"Reset code sent to {username}! Check your inbox."))
        self._active_worker.error.connect(lambda err: self._show_error(err))
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()

    def _on_forgot_submit(self):
        username = self.forgot_username_input.text().strip()
        code = self.forgot_code_input.text().strip()
        new_pw = self.forgot_new_pw_input.text()

        if not username or not code or not new_pw:
            self._show_error("Please complete all fields (Email, Reset Code, and New Password)")
            return
        if len(new_pw) < 6:
            self._show_error("New password must be at least 6 characters long")
            return

        self._set_loading(True, "Resetting password...")
        self._active_worker = ConfirmForgotPasswordWorker(self.cognito_mgr, username, code, new_pw)
        self._active_worker.success.connect(self._on_forgot_submit_success)
        self._active_worker.error.connect(lambda err: self._show_error(err))
        self._active_worker.finished.connect(lambda: self._set_loading(False))
        self._active_worker.start()

    @pyqtSlot()
    def _on_forgot_submit_success(self):
        username = self.forgot_username_input.text().strip()
        self.signin_username_input.setText(username)
        self._switch_page(self.PAGE_SIGN_IN)
        self._show_success("Password reset successfully! Please sign in with your new password.")

    # ------------------------------------------------------------------
    # Keychain Token Management & Token Refresh
    # ------------------------------------------------------------------

    def _save_to_keychain(self, tokens: Dict[str, Any]):
        try:
            token_data = {
                "id_token": tokens.get("id_token", ""),
                "access_token": tokens.get("access_token", ""),
                "refresh_token": tokens.get("refresh_token", ""),
                "expires_at": tokens.get("expires_at", 0),
                "username": tokens.get("username", "user"),
                "sub": tokens.get("sub", ""),
                "email": tokens.get("email", "")
            }
            keyring.set_password("Sentrix", f"user_{tokens['username']}", json.dumps(token_data))
            keyring.set_password("Sentrix", "last_user", tokens["username"])
            logger.debug("Credentials saved to OS Keychain")
        except Exception as e:
            logger.warning(f"Failed to save credentials to Keychain: {e}")

    def _load_from_keychain(self) -> Optional[Dict[str, Any]]:
        try:
            last_user = keyring.get_password("Sentrix", "last_user")
            usernames = [last_user] if last_user else []
            usernames.extend(["admin", "user", "demo", "test"])

            for uname in usernames:
                if not uname:
                    continue
                raw = keyring.get_password("Sentrix", f"user_{uname}")
                if raw:
                    data = json.loads(raw)
                    if data.get("expires_at", 0) > datetime.now(timezone.utc).timestamp():
                        return data
        except Exception as e:
            logger.warning(f"Error reading from keychain: {e}")
        return None

    def refresh_session(self, refresh_token: str) -> Optional[Dict[str, Any]]:
        """Invoked automatically by SentrixApp when token expires."""
        try:
            tokens = self.cognito_mgr.refresh_tokens(refresh_token)
            if tokens:
                self._save_to_keychain(tokens)
                return tokens
            self.session_expired.emit()
            return None
        except Exception as e:
            logger.warning(f"Token refresh failed: {e}")
            self.session_expired.emit()
            return None

    def closeEvent(self, event):
        if self._active_worker and self._active_worker.isRunning():
            self._active_worker.terminate()
            self._active_worker.wait()
        event.accept()