"""
Settings Dialog for Sentrix

Exposes all AppSettings fields for editing, including AWS Cloud Database (DynamoDB),
AWS Cognito Authentication, S3 Storage, and OCR Provider configurations.
"""

import logging
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QTabWidget,
    QWidget, QLineEdit, QSpinBox, QDoubleSpinBox, QCheckBox,
    QComboBox, QPushButton, QLabel, QMessageBox, QGroupBox,
    QScrollArea
)
from PyQt6.QtCore import Qt
from desktop import theme
from desktop.settings import AppSettings, save_settings
from desktop.auth.cognito_manager import CognitoAuthManager

logger = logging.getLogger(__name__)


class SettingsDialog(QDialog):
    """Dialog for editing AppSettings and testing AWS Cloud / Cognito connections."""

    def __init__(self, settings: AppSettings, db_manager, parent=None):
        super().__init__(parent)
        self.settings = dict(settings)
        self.db_manager = db_manager
        self._setup_ui()
        self._load_values()

    def _setup_ui(self):
        self.setWindowTitle("Sentrix Settings")
        self.setMinimumWidth(560)
        self.setMinimumHeight(520)
        self.setModal(True)

        root = QVBoxLayout(self)

        tabs = QTabWidget()
        tabs.addTab(self._make_aws_db_tab(),      "AWS Cloud DB")
        tabs.addTab(self._make_cognito_tab(),     "AWS Cognito Auth")
        tabs.addTab(self._make_camera_tab(),      "Camera")
        tabs.addTab(self._make_multicam_tab(),    "Multi-Camera")
        tabs.addTab(self._make_detection_tab(),   "Detection & AI")
        tabs.addTab(self._make_aws_process_tab(), "Cloud Storage & S3")
        tabs.addTab(self._make_ocr_tab(),         "OCR Providers")
        root.addWidget(tabs)

        # Bottom buttons
        btn_row = QHBoxLayout()

        self.sync_btn = QPushButton("Sync Offline Data Now")
        self.sync_btn.clicked.connect(self._on_sync_now)
        self.sync_btn.setToolTip("Upload offline detections to AWS DynamoDB")

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Save Settings")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        theme.set_variant(save_btn, "primary")

        btn_row.addWidget(self.sync_btn)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    # Tab 1: AWS Cloud Database
    # ------------------------------------------------------------------

    def _make_aws_db_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        w = QWidget()
        f = QFormLayout(w)

        # Database Mode
        self.db_mode_combo = QComboBox()
        self.db_mode_combo.addItem("Cloud (Direct AWS DynamoDB)", "cloud")
        self.db_mode_combo.addItem("Auto (Cloud with Local Fallback)", "auto")
        self.db_mode_combo.addItem("Local (DynamoDB Local Only)", "local")
        f.addRow("Database Mode:", self.db_mode_combo)

        # AWS Credentials Group
        cred_group = QGroupBox("AWS Credentials")
        cred_layout = QFormLayout(cred_group)

        self.aws_key_edit = QLineEdit()
        self.aws_key_edit.setPlaceholderText("AKIA... (Optional if using ~/.aws/credentials)")
        self.aws_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        cred_layout.addRow("AWS Access Key ID:", self.aws_key_edit)

        self.aws_secret_edit = QLineEdit()
        self.aws_secret_edit.setPlaceholderText("Secret Access Key")
        self.aws_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        cred_layout.addRow("AWS Secret Key:", self.aws_secret_edit)

        self.aws_session_edit = QLineEdit()
        self.aws_session_edit.setPlaceholderText("Optional Session Token")
        self.aws_session_edit.setEchoMode(QLineEdit.EchoMode.Password)
        cred_layout.addRow("AWS Session Token:", self.aws_session_edit)

        self.region_edit = QLineEdit()
        self.region_edit.setPlaceholderText("us-east-1")
        cred_layout.addRow("AWS Region:", self.region_edit)

        f.addRow(cred_group)

        # DynamoDB Tables Group
        tables_group = QGroupBox("DynamoDB Table Names")
        tables_layout = QFormLayout(tables_group)

        self.detections_table_edit = QLineEdit()
        self.detections_table_edit.setPlaceholderText("Sentrix-detections")
        tables_layout.addRow("Detections Table:", self.detections_table_edit)

        self.watchlist_table_edit = QLineEdit()
        self.watchlist_table_edit.setPlaceholderText("Sentrix-watchlist")
        tables_layout.addRow("Watchlist Table:", self.watchlist_table_edit)

        self.alerts_table_edit = QLineEdit()
        self.alerts_table_edit.setPlaceholderText("Sentrix-alerts")
        tables_layout.addRow("Alerts Table:", self.alerts_table_edit)

        self.dynamo_port_spin = QSpinBox()
        self.dynamo_port_spin.setRange(1024, 65535)
        tables_layout.addRow("Local Fallback Port:", self.dynamo_port_spin)

        self.sync_interval_spin = QSpinBox()
        self.sync_interval_spin.setRange(10, 3600)
        self.sync_interval_spin.setSuffix(" s")
        tables_layout.addRow("Auto-Sync Interval:", self.sync_interval_spin)

        f.addRow(tables_group)

        # Connection Actions
        test_row = QHBoxLayout()
        self.test_db_btn = QPushButton("Test AWS Cloud DB Connection")
        self.test_db_btn.clicked.connect(self._test_cloud_db)
        theme.set_variant(self.test_db_btn, "primary")

        self.provision_db_btn = QPushButton("Provision Tables in AWS Cloud")
        self.provision_db_btn.clicked.connect(self._provision_cloud_tables)
        theme.set_variant(self.provision_db_btn, "primary")

        test_row.addWidget(self.test_db_btn)
        test_row.addWidget(self.provision_db_btn)
        f.addRow(test_row)

        self.db_status_lbl = QLabel("")
        self.db_status_lbl.setWordWrap(True)
        f.addRow(self.db_status_lbl)

        scroll.setWidget(w)
        return scroll

    # ------------------------------------------------------------------
    # Tab 2: AWS Cognito Authentication
    # ------------------------------------------------------------------

    def _make_cognito_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        info = QLabel(
            "Configure AWS Cognito User Pool for email-based user registration,\n"
            "verification code OTPs, and authentication."
        )
        theme.set_tone(info, "muted")
        f.addRow(info)

        self.pool_id_edit = QLineEdit()
        self.pool_id_edit.setPlaceholderText("us-east-1_XXXXXXXXX")
        f.addRow("Cognito User Pool ID:", self.pool_id_edit)

        self.client_id_edit = QLineEdit()
        self.client_id_edit.setPlaceholderText("Cognito App Client ID")
        f.addRow("Cognito App Client ID:", self.client_id_edit)

        self.cognito_secret_edit = QLineEdit()
        self.cognito_secret_edit.setPlaceholderText("Optional Client Secret (leave empty for public clients)")
        self.cognito_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        f.addRow("Client Secret:", self.cognito_secret_edit)

        self.test_cognito_btn = QPushButton("Test Cognito Auth Connection")
        self.test_cognito_btn.clicked.connect(self._test_cognito)
        theme.set_variant(self.test_cognito_btn, "primary")
        f.addRow(self.test_cognito_btn)

        self.cognito_status_lbl = QLabel("")
        self.cognito_status_lbl.setWordWrap(True)
        f.addRow(self.cognito_status_lbl)

        return w

    # ------------------------------------------------------------------
    # Tab 3: Camera
    # ------------------------------------------------------------------

    def _make_camera_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.camera_source_edit = QLineEdit()
        self.camera_source_edit.setPlaceholderText('0  or  rtsp://...  or  /path/to/file.mp4')
        f.addRow("Camera Source:", self.camera_source_edit)

        self.res_width_spin = QSpinBox(); self.res_width_spin.setRange(320, 7680)
        self.res_height_spin = QSpinBox(); self.res_height_spin.setRange(240, 4320)
        res_row = QHBoxLayout()
        res_row.addWidget(self.res_width_spin)
        res_row.addWidget(QLabel("x"))
        res_row.addWidget(self.res_height_spin)
        f.addRow("Resolution (px):", res_row)

        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 60)
        f.addRow("FPS Limit:", self.fps_spin)

        self.overlay_combo = QComboBox()
        self.overlay_combo.addItems(["boxes", "minimal", "off"])
        f.addRow("Overlay Mode:", self.overlay_combo)

        return w

    # ------------------------------------------------------------------
    # Tab: Multi-Camera monitoring
    # ------------------------------------------------------------------

    def _make_multicam_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        note = QLabel("Cameras themselves are added under Cameras > Manage Cameras. "
                      "These settings apply to all cameras.")
        note.setWordWrap(True)
        theme.set_tone(note, "muted")
        f.addRow(note)

        self.grid_layout_combo = QComboBox()
        for per_side in (2, 4, 6):
            self.grid_layout_combo.addItem(f"{per_side} x {per_side}  ({per_side * per_side} tiles)", per_side)
        f.addRow("Grid layout:", self.grid_layout_combo)

        self.default_interval_spin = QSpinBox()
        self.default_interval_spin.setRange(50, 60000)
        self.default_interval_spin.setSingleStep(50)
        self.default_interval_spin.setSuffix(" ms")
        self.default_interval_spin.setToolTip("Default minimum time between AI passes for a newly added camera")
        f.addRow("Default AI interval:", self.default_interval_spin)

        self.max_frame_width_spin = QSpinBox()
        self.max_frame_width_spin.setRange(320, 3840)
        self.max_frame_width_spin.setSingleStep(160)
        self.max_frame_width_spin.setSuffix(" px")
        self.max_frame_width_spin.setToolTip("Wider frames are downscaled at capture to bound memory and CPU use")
        f.addRow("Max frame width:", self.max_frame_width_spin)

        self.timezone_edit = QLineEdit()
        self.timezone_edit.setPlaceholderText("System local time  (or e.g. Asia/Kolkata)")
        f.addRow("Display timezone:", self.timezone_edit)

        self.plate_reliable_spin = QDoubleSpinBox()
        self.plate_reliable_spin.setRange(0.30, 0.95)
        self.plate_reliable_spin.setSingleStep(0.05)
        self.plate_reliable_spin.setDecimals(2)
        self.plate_reliable_spin.setToolTip("Confidence a plate consensus needs before it identifies a vehicle")
        f.addRow("Plate reliable from:", self.plate_reliable_spin)

        self.cloud_fallback_combo = QComboBox()
        self.cloud_fallback_combo.addItem("Engines with an API key configured", "keyed")
        self.cloud_fallback_combo.addItem("All available engines (also keyless Hugging Face)", "all")
        self.cloud_fallback_combo.addItem("Off - local OCR only", "off")
        self.cloud_fallback_combo.setToolTip(
            "Cloud OCR is only used when local OCR is unsure, once per vehicle. "
            "The plate crop is sent to that provider.")
        f.addRow("Cloud OCR fallback:", self.cloud_fallback_combo)

        self.reid_backend_combo = QComboBox()
        self.reid_backend_combo.addItem("Colour / shape histogram (any hardware)", "histogram")
        self.reid_backend_combo.addItem("MobileNet features (experimental, needs calibration)", "mobilenet")
        f.addRow("Visual matching:", self.reid_backend_combo)

        self.reid_window_spin = QSpinBox()
        self.reid_window_spin.setRange(1, 1440)
        self.reid_window_spin.setSuffix(" min")
        self.reid_window_spin.setToolTip("How long after a sighting a vehicle can still be visually matched")
        f.addRow("Visual match window:", self.reid_window_spin)

        self.reid_threshold_spin = QDoubleSpinBox()
        self.reid_threshold_spin.setRange(0.50, 0.99)
        self.reid_threshold_spin.setSingleStep(0.01)
        self.reid_threshold_spin.setDecimals(2)
        self.reid_threshold_spin.setToolTip("Score needed to suggest a probable match (never merged automatically)")
        f.addRow("Probable match from:", self.reid_threshold_spin)

        self.event_cooldown_spin = QSpinBox()
        self.event_cooldown_spin.setRange(0, 86400)
        self.event_cooldown_spin.setSuffix(" s")
        self.event_cooldown_spin.setToolTip("The same vehicle raises the same event on a camera at most once in this time")
        f.addRow("Event cooldown:", self.event_cooldown_spin)

        self.retention_days_spin = QSpinBox()
        self.retention_days_spin.setRange(0, 3650)
        self.retention_days_spin.setSuffix(" days")
        self.retention_days_spin.setSpecialValueText("Keep forever")
        self.retention_mb_spin = QSpinBox()
        self.retention_mb_spin.setRange(0, 1000000)
        self.retention_mb_spin.setSingleStep(256)
        self.retention_mb_spin.setSuffix(" MB")
        self.retention_mb_spin.setSpecialValueText("No size limit")
        retention_row = QHBoxLayout()
        retention_row.addWidget(self.retention_days_spin)
        retention_row.addWidget(QLabel("and at most"))
        retention_row.addWidget(self.retention_mb_spin)
        f.addRow("Keep snapshots for:", retention_row)

        self.speed_limit_spin = QDoubleSpinBox()
        self.speed_limit_spin.setRange(1, 300)
        self.speed_limit_spin.setDecimals(0)
        self.speed_limit_spin.setSuffix(" km/h")
        self.speed_limit_spin.setToolTip(
            "Site Map: a vehicle seen at two connected camera points sooner than this speed allows "
            "raises a speed alarm (e.g. 1 km at 20 km/h needs at least 3 minutes)")
        f.addRow("Speed alarm limit:", self.speed_limit_spin)

        self.web_bridge_check = QCheckBox("Let the web dashboard on this computer show camera status and previews")
        self.web_bridge_check.setToolTip(
            "Opens a connection on this computer only (127.0.0.1), protected by a random token. "
            "Takes effect the next time the feeds are started.")
        f.addRow("Web dashboard:", self.web_bridge_check)

        return w

    # ------------------------------------------------------------------
    # Tab 4: Detection & AI
    # ------------------------------------------------------------------

    def _make_detection_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.conf_spin = QDoubleSpinBox()
        self.conf_spin.setRange(0.0, 1.0)
        self.conf_spin.setSingleStep(0.05)
        self.conf_spin.setDecimals(2)
        f.addRow("Confidence Threshold:", self.conf_spin)

        self.ocr_check = QCheckBox("Enable Plate OCR")
        f.addRow("OCR Recognition:", self.ocr_check)

        self.color_check = QCheckBox("Enable vehicle color classification")
        f.addRow("Colour Detection:", self.color_check)

        self.makemodel_check = QCheckBox("Enable vehicle make/model classification")
        f.addRow("Make/Model:", self.makemodel_check)

        return w

    # ------------------------------------------------------------------
    # Tab 5: Cloud Storage & S3
    # ------------------------------------------------------------------

    def _make_aws_process_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.aws_processing_enabled = QCheckBox("Enable AWS S3 snapshot storage & Rekognition analysis")
        f.addRow(self.aws_processing_enabled)

        self.s3_bucket_edit = QLineEdit()
        self.s3_bucket_edit.setPlaceholderText("sentrix-vehicle-captures")
        f.addRow("S3 Storage Bucket:", self.s3_bucket_edit)

        self.dynamodb_vehicles_table_edit = QLineEdit()
        self.dynamodb_vehicles_table_edit.setPlaceholderText("sentrix-vehicles")
        f.addRow("Vehicles DynamoDB Table:", self.dynamodb_vehicles_table_edit)

        self.test_aws_processing_button = QPushButton("Test S3 & Rekognition Connection")
        self.test_aws_processing_button.clicked.connect(self._test_aws_processing)
        f.addRow(self.test_aws_processing_button)

        self.reprocess_aws_button = QPushButton("Reprocess Existing Images with AWS")
        self.reprocess_aws_button.clicked.connect(self._reprocess_existing_images)
        f.addRow(self.reprocess_aws_button)

        return w

    # ------------------------------------------------------------------
    # Tab 6: OCR Providers
    # ------------------------------------------------------------------

    def _make_ocr_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        w = QWidget()
        f = QFormLayout(w)

        # Google Vision
        gv_group = QGroupBox("Google Cloud Vision OCR")
        gv_layout = QFormLayout(gv_group)
        self.gv_api_key_edit = QLineEdit()
        self.gv_api_key_edit.setPlaceholderText("Google Vision API Key")
        self.gv_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        gv_layout.addRow("API Key:", self.gv_api_key_edit)
        self.gv_creds_edit = QLineEdit()
        self.gv_creds_edit.setPlaceholderText("Service Account JSON path")
        gv_layout.addRow("JSON File Path:", self.gv_creds_edit)
        f.addRow(gv_group)

        # Azure OCR
        azure_group = QGroupBox("Microsoft Azure OCR")
        azure_layout = QFormLayout(azure_group)
        self.azure_api_key_edit = QLineEdit()
        self.azure_api_key_edit.setPlaceholderText("Azure Vision API Key")
        self.azure_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        azure_layout.addRow("API Key:", self.azure_api_key_edit)
        self.azure_endpoint_edit = QLineEdit()
        self.azure_endpoint_edit.setPlaceholderText("https://your-resource.cognitiveservices.azure.com/")
        azure_layout.addRow("Endpoint URL:", self.azure_endpoint_edit)
        f.addRow(azure_group)

        # OCR.Space
        ocr_group = QGroupBox("OCR.Space API")
        ocr_layout = QFormLayout(ocr_group)
        self.ocrspace_api_key_edit = QLineEdit()
        self.ocrspace_api_key_edit.setPlaceholderText("OCR.Space API Key")
        self.ocrspace_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        ocr_layout.addRow("API Key:", self.ocrspace_api_key_edit)
        f.addRow(ocr_group)

        # Offline OCR
        offline_group = QGroupBox("Offline Engines")
        offline_layout = QFormLayout(offline_group)
        self.huggingface_enabled = QCheckBox("Enable Hugging Face OCR")
        offline_layout.addRow("Hugging Face:", self.huggingface_enabled)
        self.paddle_enabled = QCheckBox("Enable PaddleOCR (Local)")
        offline_layout.addRow("PaddleOCR:", self.paddle_enabled)
        f.addRow(offline_group)

        scroll.setWidget(w)
        return scroll

    # ------------------------------------------------------------------
    # Load & Collect Values
    # ------------------------------------------------------------------

    @staticmethod
    def _site_map_store():
        from desktop.settings import get_settings_path
        from multicam.site_map import SiteMapStore
        return SiteMapStore(get_settings_path().parent)

    def _load_values(self):
        try:
            self.speed_limit_spin.setValue(float(self._site_map_store().load()["settings"]["speed_limit_kmh"]))
        except Exception as e:
            logger.warning(f"Could not read the speed limit: {e}")
        s = self.settings

        # Database
        mode = s.get('database_mode', 'cloud')
        idx = self.db_mode_combo.findData(mode)
        if idx >= 0:
            self.db_mode_combo.setCurrentIndex(idx)

        self.aws_key_edit.setText(str(s.get('aws_access_key_id', '')))
        self.aws_secret_edit.setText(str(s.get('aws_secret_access_key', '')))
        self.aws_session_edit.setText(str(s.get('aws_session_token', '')))
        self.region_edit.setText(str(s.get('aws_region', 'us-east-1')))
        self.detections_table_edit.setText(str(s.get('aws_dynamodb_detections_table', 'Sentrix-detections')))
        self.watchlist_table_edit.setText(str(s.get('aws_dynamodb_watchlist_table', 'Sentrix-watchlist')))
        self.alerts_table_edit.setText(str(s.get('aws_dynamodb_alerts_table', 'Sentrix-alerts')))
        self.dynamo_port_spin.setValue(int(s.get('dynamodb_local_port', 8000)))
        self.sync_interval_spin.setValue(int(s.get('sync_interval_seconds', 60)))

        # Cognito
        self.pool_id_edit.setText(str(s.get('cognito_user_pool_id', '')))
        self.client_id_edit.setText(str(s.get('cognito_client_id', '')))
        self.cognito_secret_edit.setText(str(s.get('cognito_client_secret', '')))

        # Camera
        self.camera_source_edit.setText(str(s.get('camera_source', '0')))
        res = s.get('resolution', (1280, 720))
        self.res_width_spin.setValue(int(res[0]))
        self.res_height_spin.setValue(int(res[1]))
        self.fps_spin.setValue(int(s.get('fps_limit', 30)))
        overlay = s.get('overlay_mode', 'boxes')
        idx = self.overlay_combo.findText(overlay)
        self.overlay_combo.setCurrentIndex(idx if idx >= 0 else 0)

        # Detection
        self.conf_spin.setValue(float(s.get('confidence_threshold', 0.5)))
        self.ocr_check.setChecked(bool(s.get('ocr_enabled', True)))
        self.color_check.setChecked(bool(s.get('color_detection_enabled', True)))
        self.makemodel_check.setChecked(bool(s.get('make_model_enabled', True)))

        # S3 & Cloud Storage
        self.aws_processing_enabled.setChecked(bool(s.get('aws_vehicle_processing_enabled', True)))
        self.s3_bucket_edit.setText(str(s.get('aws_s3_bucket', 'sentrix-vehicle-captures')))
        self.dynamodb_vehicles_table_edit.setText(str(s.get('aws_dynamodb_vehicles_table', 'sentrix-vehicles')))

        # OCR
        self.gv_api_key_edit.setText(str(s.get('google_vision_api_key', '')))
        self.gv_creds_edit.setText(str(s.get('google_vision_credentials', '')))
        self.azure_api_key_edit.setText(str(s.get('azure_vision_api_key', '')))
        self.azure_endpoint_edit.setText(str(s.get('azure_vision_endpoint', '')))
        self.ocrspace_api_key_edit.setText(str(s.get('ocrspace_api_key', '')))
        self.huggingface_enabled.setChecked(bool(s.get('huggingface_ocr_enabled', True)))
        self.paddle_enabled.setChecked(bool(s.get('paddle_ocr_enabled', True)))

        # Multi-camera
        def _select(combo, value):
            idx = combo.findData(value)
            combo.setCurrentIndex(idx if idx >= 0 else 0)

        _select(self.grid_layout_combo, int(s.get('multicam_grid_layout', 2)))
        self.default_interval_spin.setValue(int(s.get('multicam_default_interval_ms', 250)))
        self.max_frame_width_spin.setValue(int(s.get('multicam_max_frame_width', 1280)))
        self.timezone_edit.setText(str(s.get('display_timezone', '')))
        self.plate_reliable_spin.setValue(float(s.get('plate_reliable_confidence', 0.6)))
        _select(self.cloud_fallback_combo, s.get('ocr_cloud_fallback', 'keyed'))
        _select(self.reid_backend_combo, s.get('reid_backend', 'histogram'))
        self.reid_window_spin.setValue(int(s.get('reid_window_minutes', 120)))
        self.reid_threshold_spin.setValue(float(s.get('reid_probable_threshold', 0.78)))
        self.event_cooldown_spin.setValue(int(s.get('event_cooldown_seconds', 120)))
        self.retention_days_spin.setValue(int(s.get('evidence_retention_days', 30)))
        self.retention_mb_spin.setValue(int(s.get('evidence_max_mb', 2048)))
        self.web_bridge_check.setChecked(bool(s.get('web_bridge_enabled', True)))

    def _collect_values(self) -> AppSettings:
        s = dict(self.settings)

        s['database_mode'] = self.db_mode_combo.currentData()
        s['aws_access_key_id'] = self.aws_key_edit.text().strip()
        s['aws_secret_access_key'] = self.aws_secret_edit.text().strip()
        s['aws_session_token'] = self.aws_session_edit.text().strip()
        s['aws_region'] = self.region_edit.text().strip() or "us-east-1"
        s['aws_dynamodb_detections_table'] = self.detections_table_edit.text().strip() or "Sentrix-detections"
        s['aws_dynamodb_watchlist_table'] = self.watchlist_table_edit.text().strip() or "Sentrix-watchlist"
        s['aws_dynamodb_alerts_table'] = self.alerts_table_edit.text().strip() or "Sentrix-alerts"
        s['dynamodb_local_port'] = self.dynamo_port_spin.value()
        s['sync_interval_seconds'] = self.sync_interval_spin.value()

        s['cognito_user_pool_id'] = self.pool_id_edit.text().strip()
        s['cognito_client_id'] = self.client_id_edit.text().strip()
        s['cognito_client_secret'] = self.cognito_secret_edit.text().strip()

        s['camera_source'] = self.camera_source_edit.text().strip()
        s['resolution'] = (self.res_width_spin.value(), self.res_height_spin.value())
        s['fps_limit'] = self.fps_spin.value()
        s['overlay_mode'] = self.overlay_combo.currentText()

        s['confidence_threshold'] = self.conf_spin.value()
        s['ocr_enabled'] = self.ocr_check.isChecked()
        s['color_detection_enabled'] = self.color_check.isChecked()
        s['make_model_enabled'] = self.makemodel_check.isChecked()

        s['aws_vehicle_processing_enabled'] = self.aws_processing_enabled.isChecked()
        s['aws_s3_bucket'] = self.s3_bucket_edit.text().strip()
        s['aws_dynamodb_vehicles_table'] = self.dynamodb_vehicles_table_edit.text().strip()

        s['google_vision_api_key'] = self.gv_api_key_edit.text().strip()
        s['google_vision_credentials'] = self.gv_creds_edit.text().strip()
        s['azure_vision_api_key'] = self.azure_api_key_edit.text().strip()
        s['azure_vision_endpoint'] = self.azure_endpoint_edit.text().strip()
        s['ocrspace_api_key'] = self.ocrspace_api_key_edit.text().strip()
        s['huggingface_ocr_enabled'] = self.huggingface_enabled.isChecked()
        s['paddle_ocr_enabled'] = self.paddle_enabled.isChecked()

        # Multi-camera
        s['multicam_grid_layout'] = self.grid_layout_combo.currentData()
        s['multicam_default_interval_ms'] = self.default_interval_spin.value()
        s['multicam_max_frame_width'] = self.max_frame_width_spin.value()
        s['display_timezone'] = self.timezone_edit.text().strip()
        s['plate_reliable_confidence'] = round(self.plate_reliable_spin.value(), 2)
        s['ocr_cloud_fallback'] = self.cloud_fallback_combo.currentData()
        s['reid_backend'] = self.reid_backend_combo.currentData()
        s['reid_window_minutes'] = self.reid_window_spin.value()
        s['reid_probable_threshold'] = round(self.reid_threshold_spin.value(), 2)
        s['event_cooldown_seconds'] = self.event_cooldown_spin.value()
        s['evidence_retention_days'] = self.retention_days_spin.value()
        s['evidence_max_mb'] = self.retention_mb_spin.value()
        s['web_bridge_enabled'] = self.web_bridge_check.isChecked()

        return s

    # ------------------------------------------------------------------
    # Actions & Test Handlers
    # ------------------------------------------------------------------

    def _on_save(self):
        try:
            store = self._site_map_store()
            if abs(float(store.load()["settings"]["speed_limit_kmh"]) - self.speed_limit_spin.value()) > 1e-6:
                store.update_settings({"speed_limit_kmh": self.speed_limit_spin.value()})
        except Exception as e:
            QMessageBox.critical(self, "Save Error", f"The speed limit could not be saved: {e}")
            return
        updated = self._collect_values()
        if save_settings(updated):
            self.settings = updated
            logger.info("Settings saved successfully")
            self.accept()
        else:
            QMessageBox.critical(self, "Save Error", "Failed to write settings to disk.")

    def _test_cloud_db(self):
        from database.dynamodb_manager import DynamoDBManager
        temp_mgr = DynamoDBManager(
            region=self.region_edit.text().strip() or "us-east-1",
            aws_access_key_id=self.aws_key_edit.text().strip(),
            aws_secret_access_key=self.aws_secret_edit.text().strip(),
            aws_session_token=self.aws_session_edit.text().strip(),
            database_mode="cloud",
            detections_table=self.detections_table_edit.text().strip() or "Sentrix-detections",
            watchlist_table=self.watchlist_table_edit.text().strip() or "Sentrix-watchlist",
            alerts_table=self.alerts_table_edit.text().strip() or "Sentrix-alerts"
        )
        ok, msg, details = temp_mgr.test_cloud_connection()
        if ok:
            self.db_status_lbl.setText(f"[OK] {msg}")
            theme.set_tone(self.db_status_lbl, "success")
            QMessageBox.information(self, "AWS DynamoDB Connection", msg)
        else:
            self.db_status_lbl.setText(f"[ERR] {msg}")
            theme.set_tone(self.db_status_lbl, "danger")
            QMessageBox.warning(self, "AWS DynamoDB Test Failed", msg)

    def _provision_cloud_tables(self):
        reply = QMessageBox.question(
            self, "Provision AWS Cloud Tables",
            "This will create the required DynamoDB tables (Sentrix-detections, Sentrix-watchlist, Sentrix-alerts, sentrix-vehicles) in your AWS Account using On-Demand (PAY_PER_REQUEST) billing.\n\nProceed?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        from database.dynamodb_manager import DynamoDBManager
        temp_mgr = DynamoDBManager(
            region=self.region_edit.text().strip() or "us-east-1",
            aws_access_key_id=self.aws_key_edit.text().strip(),
            aws_secret_access_key=self.aws_secret_edit.text().strip(),
            aws_session_token=self.aws_session_edit.text().strip(),
            database_mode="cloud",
            detections_table=self.detections_table_edit.text().strip() or "Sentrix-detections",
            watchlist_table=self.watchlist_table_edit.text().strip() or "Sentrix-watchlist",
            alerts_table=self.alerts_table_edit.text().strip() or "Sentrix-alerts"
        )
        try:
            temp_mgr.ensure_tables_exist()
            QMessageBox.information(self, "Provisioning Complete", "All DynamoDB tables verified/created in AWS Cloud!")
            self.db_status_lbl.setText("[OK] Tables created/verified in AWS Cloud DynamoDB")
            theme.set_tone(self.db_status_lbl, "success")
        except Exception as e:
            QMessageBox.critical(self, "Provisioning Error", f"Failed to provision tables:\n{str(e)}")

    def _test_cognito(self):
        mgr = CognitoAuthManager(
            user_pool_id=self.pool_id_edit.text().strip(),
            client_id=self.client_id_edit.text().strip(),
            client_secret=self.cognito_secret_edit.text().strip(),
            region=self.region_edit.text().strip() or "us-east-1",
            aws_access_key_id=self.aws_key_edit.text().strip(),
            aws_secret_access_key=self.aws_secret_edit.text().strip(),
            aws_session_token=self.aws_session_edit.text().strip()
        )
        ok, msg, details = mgr.test_connection()
        if ok:
            self.cognito_status_lbl.setText(f"[OK] {msg}")
            theme.set_tone(self.cognito_status_lbl, "success")
            QMessageBox.information(self, "Cognito Test", f"{msg}\nClient: {details.get('client_id')}")
        else:
            self.cognito_status_lbl.setText(f"[ERR] {msg}")
            theme.set_tone(self.cognito_status_lbl, "danger")
            QMessageBox.warning(self, "Cognito Test Failed", msg)

    def _on_sync_now(self):
        if not self.db_manager:
            QMessageBox.warning(self, "Sync", "Database manager is not available.")
            return

        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("Syncing...")
        try:
            synced, failed = self.db_manager.sync_to_cloud()
            QMessageBox.information(
                self, "Sync Complete",
                f"Sync finished:\n\n  Records synced : {synced}\n  Records failed : {failed}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Sync Error", f"Sync failed:\n{e}")
        finally:
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("Sync Offline Data Now")

    def _test_aws_processing(self):
        try:
            from cloud.aws_vehicle_processor import AWSVehicleProcessor
            processor = AWSVehicleProcessor(
                s3_bucket=self.s3_bucket_edit.text().strip() or 'sentrix-vehicle-captures',
                aws_region=self.region_edit.text().strip() or 'us-east-1',
                dynamodb_table=self.dynamodb_vehicles_table_edit.text().strip() or 'sentrix-vehicles'
            )
            if processor.aws_available:
                QMessageBox.information(self, "AWS S3/Rekognition", "[OK] AWS S3 & Rekognition connected successfully!")
            else:
                QMessageBox.warning(self, "AWS Test", "AWS S3 / Rekognition could not be reached. Check IAM permissions.")
        except Exception as e:
            QMessageBox.critical(self, "AWS Error", str(e))

    def _reprocess_existing_images(self):
        try:
            from capture.vehicle_capture import VehicleCaptureSystem
            import os
            capture_dirs = [d for d in os.listdir(".") if os.path.isdir(d) and (d == "captured_vehicles" or d.startswith("captured_vehicles_"))]
            if not capture_dirs:
                QMessageBox.warning(self, "No Images", "No captured vehicle folders found.")
                return

            system = VehicleCaptureSystem(enable_aws_processing=True)
            total = 0
            for d in capture_dirs:
                stats = system.reprocess_with_aws()
                total += stats.get('processed', 0)

            QMessageBox.information(self, "Complete", f"Reprocessed {total} images with AWS Rekognition.")
        except Exception as e:
            QMessageBox.critical(self, "Reprocess Error", str(e))
