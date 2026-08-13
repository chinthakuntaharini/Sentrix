"""
Settings Dialog

Exposes all AppSettings fields for editing, with Save and Sync Now actions.
"""

import logging
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout, QTabWidget,
    QWidget, QLineEdit, QSpinBox, QDoubleSpinBox, QCheckBox,
    QComboBox, QPushButton, QLabel, QMessageBox, QGroupBox
)
from PyQt6.QtCore import Qt

from desktop.settings import AppSettings, save_settings

logger = logging.getLogger(__name__)


class SettingsDialog(QDialog):
    """Dialog for editing AppSettings and triggering manual cloud sync."""

    def __init__(self, settings: AppSettings, db_manager, parent=None):
        super().__init__(parent)
        self.settings   = dict(settings)   # work on a local copy
        self.db_manager = db_manager
        self._setup_ui()
        self._load_values()

    # ------------------------------------------------------------------
    # UI setup
    # ------------------------------------------------------------------

    def _setup_ui(self):
        self.setWindowTitle("Sentrix Settings")
        self.setMinimumWidth(500)
        self.setModal(True)

        root = QVBoxLayout(self)

        tabs = QTabWidget()
        tabs.addTab(self._make_camera_tab(),   "Camera")
        tabs.addTab(self._make_detection_tab(), "Detection")
        tabs.addTab(self._make_cloud_tab(),    "Cloud & Sync")
        root.addWidget(tabs)

        # ── Bottom buttons ────────────────────────────────────────────
        btn_row = QHBoxLayout()

        self.sync_btn = QPushButton("Sync Now")
        self.sync_btn.clicked.connect(self._on_sync_now)
        self.sync_btn.setToolTip("Upload offline detections to AWS DynamoDB")

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        save_btn = QPushButton("Save")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._on_save)
        save_btn.setStyleSheet(
            "QPushButton { background-color:#3498db; color:white; border:none; "
            "border-radius:4px; padding:6px 18px; font-weight:bold; } "
            "QPushButton:hover { background-color:#2980b9; }"
        )

        btn_row.addWidget(self.sync_btn)
        btn_row.addStretch()
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        root.addLayout(btn_row)

    # ── Tab builders ──────────────────────────────────────────────────

    def _make_camera_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.camera_source_edit = QLineEdit()
        self.camera_source_edit.setPlaceholderText('0  or  rtsp://...  or  /path/to/file.mp4')
        f.addRow("Camera Source:", self.camera_source_edit)

        self.res_width_spin  = QSpinBox(); self.res_width_spin.setRange(320, 7680)
        self.res_height_spin = QSpinBox(); self.res_height_spin.setRange(240, 4320)
        res_row = QHBoxLayout()
        res_row.addWidget(self.res_width_spin)
        res_row.addWidget(QLabel("×"))
        res_row.addWidget(self.res_height_spin)
        f.addRow("Resolution (px):", res_row)

        self.fps_spin = QSpinBox()
        self.fps_spin.setRange(1, 60)
        f.addRow("FPS Limit:", self.fps_spin)

        self.overlay_combo = QComboBox()
        self.overlay_combo.addItems(["boxes", "minimal", "off"])
        f.addRow("Overlay Mode:", self.overlay_combo)

        return w

    def _make_detection_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.conf_spin = QDoubleSpinBox()
        self.conf_spin.setRange(0.0, 1.0)
        self.conf_spin.setSingleStep(0.05)
        self.conf_spin.setDecimals(2)
        f.addRow("Confidence Threshold:", self.conf_spin)

        self.ocr_check = QCheckBox("Enable OCR (EasyOCR)")
        f.addRow("OCR:", self.ocr_check)

        self.color_check = QCheckBox("Enable colour classification")
        f.addRow("Colour Detection:", self.color_check)

        self.makemodel_check = QCheckBox("Enable make/model classification")
        f.addRow("Make/Model:", self.makemodel_check)

        return w

    def _make_cloud_tab(self) -> QWidget:
        w = QWidget()
        f = QFormLayout(w)

        self.dynamo_port_spin = QSpinBox()
        self.dynamo_port_spin.setRange(1024, 65535)
        f.addRow("DynamoDB Local Port:", self.dynamo_port_spin)

        self.region_edit = QLineEdit()
        self.region_edit.setPlaceholderText("us-east-1")
        f.addRow("AWS Region:", self.region_edit)

        self.pool_id_edit = QLineEdit()
        self.pool_id_edit.setPlaceholderText("us-east-1_XXXXXXXXX")
        f.addRow("Cognito User Pool ID:", self.pool_id_edit)

        self.client_id_edit = QLineEdit()
        self.client_id_edit.setPlaceholderText("Cognito App Client ID")
        f.addRow("Cognito Client ID:", self.client_id_edit)

        self.sync_interval_spin = QSpinBox()
        self.sync_interval_spin.setRange(10, 3600)
        self.sync_interval_spin.setSuffix(" s")
        f.addRow("Sync Interval:", self.sync_interval_spin)

        # Google Vision credentials
        from PyQt6.QtWidgets import QFileDialog
        gv_group = QGroupBox("Google Vision OCR")
        gv_layout = QFormLayout(gv_group)
        
        # API Key option (recommended)
        self.gv_api_key_edit = QLineEdit()
        self.gv_api_key_edit.setPlaceholderText("AIzaSyDd... (Get from Google Cloud Console)")
        self.gv_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.gv_api_key_edit.setToolTip(
            "Google Vision API Key (Recommended)\n"
            "1. Go to console.cloud.google.com\n"
            "2. Create project → Enable Vision API\n"
            "3. Credentials → Create API Key\n"
            "Free: 1,000 calls/month"
        )
        gv_layout.addRow("API Key:", self.gv_api_key_edit)
        
        # OR Service Account JSON file option
        gv_row = QHBoxLayout()
        self.gv_creds_edit = QLineEdit()
        self.gv_creds_edit.setPlaceholderText("/path/to/google-service-account.json")
        self.gv_creds_edit.setToolTip("Alternative: Service Account JSON file")
        browse_btn = QPushButton("Browse…")
        browse_btn.setFixedWidth(75)

        def _browse():
            path, _ = QFileDialog.getOpenFileName(
                w, "Select Google credentials JSON", "", "JSON Files (*.json);;All Files (*)")
            if path:
                self.gv_creds_edit.setText(path)

        browse_btn.clicked.connect(_browse)
        gv_row.addWidget(self.gv_creds_edit)
        gv_row.addWidget(browse_btn)
        gv_layout.addRow("OR JSON File:", gv_row)
        
        f.addRow(gv_group)
        
        # Azure OCR credentials  
        azure_group = QGroupBox("Microsoft Azure OCR (97% Accuracy)")
        azure_layout = QFormLayout(azure_group)
        
        self.azure_api_key_edit = QLineEdit()
        self.azure_api_key_edit.setPlaceholderText("Azure Computer Vision API Key")
        self.azure_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.azure_api_key_edit.setToolTip(
            "Azure Computer Vision API Key (Highest Accuracy!)\n"
            "1. Go to portal.azure.com\n"
            "2. Create Computer Vision resource\n" 
            "3. Copy API Key and Endpoint\n"
            "Free: 5,000 calls/month (5x more than Google)"
        )
        azure_layout.addRow("API Key:", self.azure_api_key_edit)
        
        self.azure_endpoint_edit = QLineEdit()
        self.azure_endpoint_edit.setPlaceholderText("https://your-resource.cognitiveservices.azure.com/")
        self.azure_endpoint_edit.setToolTip("Azure Computer Vision Endpoint URL")
        azure_layout.addRow("Endpoint URL:", self.azure_endpoint_edit)
        
        f.addRow(azure_group)
        
        # OCR.Space API (Easy setup)
        ocrspace_group = QGroupBox("OCR.Space API (Easy Setup)")
        ocrspace_layout = QFormLayout(ocrspace_group)
        
        self.ocrspace_api_key_edit = QLineEdit()
        self.ocrspace_api_key_edit.setPlaceholderText("OCR.Space API Key")
        self.ocrspace_api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ocrspace_api_key_edit.setToolTip(
            "OCR.Space API Key (Easiest Setup!)\n"
            "1. Go to ocr.space/ocrapi\n"
            "2. Sign up with email (2 minutes)\n"
            "3. Get free API key\n"
            "Free: 25,000 calls/month (no credit card)"
        )
        ocrspace_layout.addRow("API Key:", self.ocrspace_api_key_edit)
        
        f.addRow(ocrspace_group)
        
        # Offline OCR options
        offline_group = QGroupBox("Offline OCR (No Internet Required)")
        offline_layout = QFormLayout(offline_group)
        
        self.huggingface_enabled = QCheckBox("Enable Hugging Face OCR (Free, No API)")
        self.huggingface_enabled.setToolTip(
            "Hugging Face OCR - completely free!\n"
            "No signup required, unlimited usage\n"
            "Requires internet but no API keys"
        )
        offline_layout.addRow("Hugging Face:", self.huggingface_enabled)
        
        self.paddle_enabled = QCheckBox("Enable PaddleOCR (Completely Offline)")
        self.paddle_enabled.setToolTip(
            "PaddleOCR - runs completely offline!\n"
            "No internet required, unlimited usage\n"
            "Install with: pip install paddlepaddle paddleocr"
        )
        offline_layout.addRow("PaddleOCR:", self.paddle_enabled)
        
        f.addRow(offline_group)
        
        # AWS Vehicle Processing Settings
        aws_group = QGroupBox("AWS Vehicle Processing (Enhanced Analysis)")
        aws_layout = QFormLayout()
        
        # AWS Enable/Disable
        self.aws_processing_enabled = QCheckBox("Enable AWS cloud processing for enhanced vehicle analysis")
        self.aws_processing_enabled.setToolTip(
            "Upload captured images to AWS S3 and analyze with Rekognition for:\n"
            "• Enhanced color detection\n"
            "• Vehicle make/model recognition\n"
            "• Alternative OCR text detection\n"
            "• Privacy/safety analysis\n\n"
            "Requires AWS credentials configured via AWS CLI or IAM roles"
        )
        aws_layout.addRow(self.aws_processing_enabled)
        
        # AWS Region
        self.aws_processing_region_combo = QComboBox()
        self.aws_processing_region_combo.addItems([
            'us-east-1', 'us-west-2', 'eu-west-1', 'ap-southeast-1', 'ap-south-1'
        ])
        self.aws_processing_region_combo.setToolTip("AWS region for S3 and Rekognition services")
        aws_layout.addRow("AWS Region:", self.aws_processing_region_combo)
        
        # S3 Bucket
        self.s3_bucket_edit = QLineEdit()
        self.s3_bucket_edit.setPlaceholderText("sentrix-vehicle-captures")
        self.s3_bucket_edit.setToolTip("S3 bucket name for storing vehicle images (will be created if doesn't exist)")
        aws_layout.addRow("S3 Bucket Name:", self.s3_bucket_edit)
        
        # DynamoDB Table
        self.dynamodb_vehicles_table_edit = QLineEdit()
        self.dynamodb_vehicles_table_edit.setPlaceholderText("sentrix-vehicles")
        self.dynamodb_vehicles_table_edit.setToolTip("DynamoDB table for storing vehicle metadata (will be created if doesn't exist)")
        aws_layout.addRow("DynamoDB Table:", self.dynamodb_vehicles_table_edit)
        
        # AWS Status
        self.aws_processing_status_label = QLabel("Status: Not tested")
        self.aws_processing_status_label.setStyleSheet("color: gray;")
        aws_layout.addRow("Connection:", self.aws_processing_status_label)
        
        # Test AWS Connection
        self.test_aws_processing_button = QPushButton("Test AWS Connection")
        self.test_aws_processing_button.clicked.connect(self.test_aws_processing_connection)
        aws_layout.addRow(self.test_aws_processing_button)
        
        # Reprocess Existing Images
        self.reprocess_aws_button = QPushButton("Reprocess Existing Images with AWS")
        self.reprocess_aws_button.clicked.connect(self.reprocess_existing_images)
        self.reprocess_aws_button.setToolTip("Analyze previously captured images with AWS Rekognition")
        aws_layout.addRow(self.reprocess_aws_button)
        
        aws_group.setLayout(aws_layout)
        f.addRow(aws_group)

        return w

    # ------------------------------------------------------------------
    # Load / save values
    # ------------------------------------------------------------------

    def _load_values(self):
        s = self.settings

        self.camera_source_edit.setText(str(s.get('camera_source', '0')))

        res = s.get('resolution', (1280, 720))
        self.res_width_spin.setValue(int(res[0]))
        self.res_height_spin.setValue(int(res[1]))

        self.fps_spin.setValue(int(s.get('fps_limit', 30)))

        overlay = s.get('overlay_mode', 'boxes')
        idx = self.overlay_combo.findText(overlay)
        self.overlay_combo.setCurrentIndex(idx if idx >= 0 else 0)

        self.conf_spin.setValue(float(s.get('confidence_threshold', 0.5)))
        self.ocr_check.setChecked(bool(s.get('ocr_enabled', True)))
        self.color_check.setChecked(bool(s.get('color_detection_enabled', True)))
        self.makemodel_check.setChecked(bool(s.get('make_model_enabled', True)))

        self.dynamo_port_spin.setValue(int(s.get('dynamodb_local_port', 8000)))
        self.region_edit.setText(str(s.get('aws_region', 'us-east-1')))
        self.pool_id_edit.setText(str(s.get('cognito_user_pool_id', '')))
        self.client_id_edit.setText(str(s.get('cognito_client_id', '')))
        self.sync_interval_spin.setValue(int(s.get('sync_interval_seconds', 60)))
        self.gv_creds_edit.setText(str(s.get('google_vision_credentials', '')))
        
        # Load Google Vision credentials path
        self.gv_creds_edit.setText(str(s.get('google_vision_credentials', '')))
        
        # Load Google Vision API key
        self.gv_api_key_edit.setText(str(s.get('google_vision_api_key', '')))
        
        # Load Azure OCR credentials
        self.azure_api_key_edit.setText(str(s.get('azure_vision_api_key', '')))
        self.azure_endpoint_edit.setText(str(s.get('azure_vision_endpoint', '')))
        
        # Load OCR.Space credentials
        self.ocrspace_api_key_edit.setText(str(s.get('ocrspace_api_key', '')))
        
        # Load offline OCR settings
        self.huggingface_enabled.setChecked(bool(s.get('huggingface_ocr_enabled', True)))
        self.paddle_enabled.setChecked(bool(s.get('paddle_ocr_enabled', False)))
        
        # Load AWS Vehicle Processing settings
        self.aws_processing_enabled.setChecked(bool(s.get('aws_vehicle_processing_enabled', False)))
        
        aws_region = s.get('aws_vehicle_processing_region', 'us-east-1')
        idx = self.aws_processing_region_combo.findText(aws_region)
        if idx >= 0:
            self.aws_processing_region_combo.setCurrentIndex(idx)
        
        self.s3_bucket_edit.setText(str(s.get('aws_s3_bucket', 'sentrix-vehicle-captures')))
        self.dynamodb_vehicles_table_edit.setText(str(s.get('aws_dynamodb_vehicles_table', 'sentrix-vehicles')))

    def _collect_values(self) -> AppSettings:
        """Read control values into a new AppSettings dict."""
        s = dict(self.settings)   # start from current to preserve unknown keys

        s['camera_source']           = self.camera_source_edit.text().strip()
        s['resolution']              = (self.res_width_spin.value(), self.res_height_spin.value())
        s['fps_limit']               = self.fps_spin.value()
        s['overlay_mode']            = self.overlay_combo.currentText()
        s['confidence_threshold']    = self.conf_spin.value()
        s['ocr_enabled']             = self.ocr_check.isChecked()
        s['color_detection_enabled'] = self.color_check.isChecked()
        s['make_model_enabled']      = self.makemodel_check.isChecked()
        s['dynamodb_local_port']     = self.dynamo_port_spin.value()
        s['aws_region']              = self.region_edit.text().strip()
        s['cognito_user_pool_id']    = self.pool_id_edit.text().strip()
        s['cognito_client_id']       = self.client_id_edit.text().strip()
        s['sync_interval_seconds']   = self.sync_interval_spin.value()
        s['google_vision_credentials'] = self.gv_creds_edit.text().strip()
        s['google_vision_credentials'] = self.gv_creds_edit.text().strip()
        s['google_vision_api_key'] = self.gv_api_key_edit.text().strip()
        s['azure_vision_api_key'] = self.azure_api_key_edit.text().strip()
        s['azure_vision_endpoint'] = self.azure_endpoint_edit.text().strip()
        s['ocrspace_api_key'] = self.ocrspace_api_key_edit.text().strip()
        s['huggingface_ocr_enabled'] = self.huggingface_enabled.isChecked()
        s['paddle_ocr_enabled'] = self.paddle_enabled.isChecked()
        
        # AWS Vehicle Processing settings
        s['aws_vehicle_processing_enabled'] = self.aws_processing_enabled.isChecked()
        s['aws_vehicle_processing_region'] = self.aws_processing_region_combo.currentText()
        s['aws_s3_bucket'] = self.s3_bucket_edit.text().strip()
        s['aws_dynamodb_vehicles_table'] = self.dynamodb_vehicles_table_edit.text().strip()

        return s

    # ------------------------------------------------------------------
    # Button handlers
    # ------------------------------------------------------------------

    def _on_save(self):
        updated = self._collect_values()
        if save_settings(updated):
            self.settings = updated
            logger.info("Settings saved")
            self.accept()
        else:
            QMessageBox.critical(self, "Save Error",
                                 "Failed to write settings to disk. Check permissions.")

    def _on_sync_now(self):
        if not self.db_manager:
            QMessageBox.warning(self, "Sync", "Database manager is not available.")
            return

        if not self.db_manager.is_online():
            QMessageBox.warning(self, "Offline",
                                "No internet connection available. Connect to the network and try again.")
            return

        self.sync_btn.setEnabled(False)
        self.sync_btn.setText("Syncing…")
        try:
            synced, failed = self.db_manager.sync_to_cloud()
            QMessageBox.information(
                self, "Sync Complete",
                f"Sync finished.\n\n"
                f"  Records synced : {synced}\n"
                f"  Records failed : {failed}"
            )
            logger.info(f"Manual sync: {synced} synced, {failed} failed")
        except Exception as e:
            logger.error(f"Sync error: {e}")
            QMessageBox.critical(self, "Sync Error", f"Sync failed:\n{e}")
        finally:
            self.sync_btn.setEnabled(True)
            self.sync_btn.setText("Sync Now")
    
    def test_aws_processing_connection(self):
        """Test AWS connection for vehicle processing."""
        try:
            from cloud.aws_vehicle_processor import AWSVehicleProcessor
            
            # Get current settings
            aws_region = self.aws_processing_region_combo.currentText()
            s3_bucket = self.s3_bucket_edit.text().strip() or 'sentrix-vehicle-captures'
            dynamodb_table = self.dynamodb_vehicles_table_edit.text().strip() or 'sentrix-vehicles'
            
            # Test connection
            self.test_aws_processing_button.setEnabled(False)
            self.test_aws_processing_button.setText("Testing...")
            self.aws_processing_status_label.setText("Testing AWS connection...")
            self.aws_processing_status_label.setStyleSheet("color: orange;")
            
            # Create processor with current settings
            processor = AWSVehicleProcessor(
                s3_bucket=s3_bucket,
                aws_region=aws_region,
                dynamodb_table=dynamodb_table
            )
            
            if processor.aws_available:
                stats = processor.get_processing_stats()
                self.aws_processing_status_label.setText(
                    f"✅ Connected (Region: {stats['aws_region']})"
                )
                self.aws_processing_status_label.setStyleSheet("color: green;")
                
                QMessageBox.information(
                    self, "AWS Connection Test",
                    f"✅ AWS Connection Successful!\n\n"
                    f"Region: {stats['aws_region']}\n"
                    f"S3 Bucket: {stats['s3_bucket']}\n"
                    f"DynamoDB Table: {stats['dynamodb_table']}\n\n"
                    f"Ready for enhanced vehicle analysis!"
                )
            else:
                self.aws_processing_status_label.setText("❌ AWS credentials not configured")
                self.aws_processing_status_label.setStyleSheet("color: red;")
                
                QMessageBox.warning(
                    self, "AWS Connection Failed",
                    "❌ AWS Connection Failed!\n\n"
                    "Please configure AWS credentials:\n"
                    "1. Install AWS CLI: aws configure\n"
                    "2. Or set IAM role for EC2 instance\n"
                    "3. Or set environment variables:\n"
                    "   - AWS_ACCESS_KEY_ID\n"
                    "   - AWS_SECRET_ACCESS_KEY\n\n"
                    "Ensure your AWS account has permissions for:\n"
                    "- S3 (CreateBucket, PutObject, GetObject)\n"
                    "- Rekognition (DetectLabels, DetectText)\n"
                    "- DynamoDB (CreateTable, PutItem, Query)"
                )
            
        except ImportError:
            self.aws_processing_status_label.setText("❌ AWS module not available")
            self.aws_processing_status_label.setStyleSheet("color: red;")
            QMessageBox.critical(
                self, "Module Error",
                "AWS Vehicle Processor module not found!\n"
                "Please install required dependencies:\n"
                "pip install boto3"
            )
        except Exception as e:
            self.aws_processing_status_label.setText(f"❌ Error: {str(e)[:50]}...")
            self.aws_processing_status_label.setStyleSheet("color: red;")
            QMessageBox.critical(
                self, "AWS Test Error",
                f"Error testing AWS connection:\n{str(e)}"
            )
        finally:
            self.test_aws_processing_button.setEnabled(True)
            self.test_aws_processing_button.setText("Test AWS Connection")
    
    def reprocess_existing_images(self):
        """Reprocess existing captured images with AWS."""
        try:
            from capture.vehicle_capture import VehicleCaptureSystem
            
            # Confirm action
            reply = QMessageBox.question(
                self, "Reprocess Images",
                "This will analyze all previously captured vehicle images with AWS Rekognition.\n\n"
                "This may take some time and will use AWS API calls.\n"
                "Do you want to continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            
            if reply != QMessageBox.StandardButton.Yes:
                return
            
            # Disable button during processing
            self.reprocess_aws_button.setEnabled(False)
            self.reprocess_aws_button.setText("Processing...")
            
            # Find capture directories
            import os
            capture_dirs = []
            
            # Look for standard capture directories
            if os.path.exists("captured_vehicles"):
                capture_dirs.append("captured_vehicles")
            
            # Look for timestamped directories
            for item in os.listdir("."):
                if os.path.isdir(item) and item.startswith("captured_vehicles_"):
                    capture_dirs.append(item)
            
            if not capture_dirs:
                QMessageBox.warning(
                    self, "No Images Found",
                    "No captured vehicle directories found.\n"
                    "Capture some vehicles first before reprocessing."
                )
                return
            
            # Create capture system with AWS enabled
            capture_system = VehicleCaptureSystem(enable_aws_processing=True)
            
            if not capture_system.enable_aws_processing:
                QMessageBox.warning(
                    self, "AWS Not Available",
                    "AWS processing is not available.\n"
                    "Please configure AWS credentials and test the connection first."
                )
                return
            
            # Process each directory
            total_stats = {'processed': 0, 'failed': 0, 'skipped': 0}
            
            for capture_dir in capture_dirs:
                logger.info(f"Reprocessing images in: {capture_dir}")
                stats = capture_system.reprocess_with_aws()
                
                if 'error' not in stats:
                    total_stats['processed'] += stats.get('processed', 0)
                    total_stats['failed'] += stats.get('failed', 0)
                    total_stats['skipped'] += stats.get('skipped', 0)
            
            # Show results
            QMessageBox.information(
                self, "Reprocessing Complete",
                f"AWS Reprocessing Complete!\n\n"
                f"✅ Processed: {total_stats['processed']}\n"
                f"❌ Failed: {total_stats['failed']}\n"
                f"⏭️ Skipped: {total_stats['skipped']}\n\n"
                f"Enhanced metadata saved as *_aws_enhanced.json files\n"
                f"Check the capture directories for results."
            )
            
        except ImportError:
            QMessageBox.critical(
                self, "Module Error",
                "Vehicle capture system not available!\n"
                "Required modules missing."
            )
        except Exception as e:
            logger.error(f"Reprocessing error: {e}")
            QMessageBox.critical(
                self, "Reprocessing Error",
                f"Error during reprocessing:\n{str(e)}"
            )
        finally:
            self.reprocess_aws_button.setEnabled(True)
            self.reprocess_aws_button.setText("Reprocess Existing Images with AWS")
