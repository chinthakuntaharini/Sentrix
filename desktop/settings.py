"""
Application Settings Management

Handles loading, saving, and validation of application configuration.
Settings are persisted to ~/.Sentrix/settings.json, with optional .env overrides.
"""

import json
import os
import logging
from typing import TypedDict, Any, Dict
from pathlib import Path

logger = logging.getLogger(__name__)

# Try loading .env if dotenv is installed
try:
    from dotenv import load_dotenv
    # Load .env from project root or current directory
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()
except ImportError:
    pass


class AppSettings(TypedDict, total=False):
    """Application settings schema."""
    # Camera configuration
    camera_source: str  # "0" | "rtsp://..." | "/path/to/video.mp4"
    resolution: tuple[int, int]  # (width, height)
    fps_limit: int
    
    # Detection configuration
    confidence_threshold: float  # 0.0 - 1.0
    ocr_enabled: bool
    color_detection_enabled: bool
    make_model_enabled: bool
    overlay_mode: str  # "boxes" | "minimal" | "off"
    
    # Database configuration
    database_mode: str  # "cloud" | "auto" | "local"
    dynamodb_local_port: int
    aws_region: str
    aws_access_key_id: str
    aws_secret_access_key: str
    aws_session_token: str
    
    # DynamoDB Tables & S3 Storage
    aws_dynamodb_detections_table: str
    aws_dynamodb_watchlist_table: str
    aws_dynamodb_alerts_table: str
    aws_dynamodb_vehicles_table: str
    aws_s3_bucket: str
    
    # AWS Vehicle Processing
    aws_vehicle_processing_enabled: bool
    aws_vehicle_processing_region: str
    
    # AWS Cognito Authentication configuration
    cognito_user_pool_id: str
    cognito_client_id: str
    cognito_client_secret: str
    
    # Sync configuration
    sync_interval_seconds: int

    # OCR API configurations
    google_vision_credentials: str   # path to service account JSON key file
    google_vision_api_key: str       # Google Vision API key
    azure_vision_api_key: str        # Azure Computer Vision API key
    azure_vision_endpoint: str       # Azure Computer Vision endpoint
    ocrspace_api_key: str           # OCR.Space API key
    huggingface_ocr_enabled: bool   # Enable Hugging Face OCR
    paddle_ocr_enabled: bool        # Enable PaddleOCR
    paddle_rec_enabled: bool        # PaddleOCR text-line model on located plates (offline)

    # Multi-camera monitoring
    aws_dynamodb_observations_table: str
    aws_dynamodb_events_table: str
    multicam_grid_layout: int            # tiles per side: 2, 4 or 6
    multicam_default_interval_ms: int    # default minimum gap between AI passes per camera
    multicam_max_frame_width: int        # frames wider than this are downscaled at capture
    display_timezone: str                # IANA name, "" = system local time
    ocr_cloud_fallback: str              # "keyed" | "all" | "off"
    ocr_max_passes_per_track: int
    plate_reliable_confidence: float
    plate_min_confidence: float          # weaker OCR text is not recorded as a plate at all
    plate_snapshot_verification: bool    # re-read each vehicle's sharpest snapshots before publishing
    plate_verify_max_crops: int          # plate views read carefully per vehicle
    plate_early_lock: bool               # publish as soon as repeated readings agree strongly
    plate_result_max_wait_s: float       # publish vehicles that stay in view after this long
    duplicate_window_s: float            # same plate on one camera within this: the same vehicle
    track_min_start_confidence: float    # weaker detections never start a vehicle track
    cloud_snapshots_enabled: bool        # upload each vehicle's snapshot (private S3) for the website
    reid_backend: str                    # "histogram" | "mobilenet"
    reid_window_minutes: int
    reid_probable_threshold: float
    reid_min_appearance: float
    camera_travel_times: list            # [{"from": id, "to": id, "min_s": n, "max_s": n}]
    track_max_lost_seconds: float
    event_cooldown_seconds: int
    evidence_retention_days: int
    evidence_max_mb: int
    web_bridge_enabled: bool             # let the local web dashboard see camera status and previews


# Default settings
DEFAULT_SETTINGS: AppSettings = {
    "camera_source": "0",
    "resolution": (1280, 720),
    "fps_limit": 30,
    "confidence_threshold": 0.5,
    "ocr_enabled": True,
    "color_detection_enabled": True,
    "make_model_enabled": True,
    "overlay_mode": "boxes",
    
    # Database defaults
    "database_mode": "cloud",  # Direct AWS Cloud Database by default
    "dynamodb_local_port": 8000,
    "aws_region": os.environ.get("AWS_REGION", os.environ.get("AWS_DEFAULT_REGION", "us-east-1")),
    "aws_access_key_id": os.environ.get("AWS_ACCESS_KEY_ID", ""),
    "aws_secret_access_key": os.environ.get("AWS_SECRET_ACCESS_KEY", ""),
    "aws_session_token": os.environ.get("AWS_SESSION_TOKEN", ""),
    
    # DynamoDB Cloud Tables & S3
    "aws_dynamodb_detections_table": os.environ.get("DYNAMODB_DETECTIONS_TABLE", "Sentrix-detections"),
    "aws_dynamodb_watchlist_table": os.environ.get("DYNAMODB_WATCHLIST_TABLE", "Sentrix-watchlist"),
    "aws_dynamodb_alerts_table": os.environ.get("DYNAMODB_ALERTS_TABLE", "Sentrix-alerts"),
    "aws_dynamodb_vehicles_table": os.environ.get("DYNAMODB_VEHICLES_TABLE", "sentrix-vehicles"),
    "aws_s3_bucket": os.environ.get("AWS_S3_BUCKET", "sentrix-vehicle-captures"),
    
    # AWS Vehicle Processing
    "aws_vehicle_processing_enabled": True,
    "aws_vehicle_processing_region": os.environ.get("AWS_REGION", "us-east-1"),
    
    # AWS Cognito
    "cognito_user_pool_id": os.environ.get("COGNITO_USER_POOL_ID", ""),
    "cognito_client_id": os.environ.get("COGNITO_CLIENT_ID", ""),
    "cognito_client_secret": os.environ.get("COGNITO_CLIENT_SECRET", ""),
    
    "sync_interval_seconds": 60,
    "google_vision_credentials": "",
    "google_vision_api_key": os.environ.get("GOOGLE_VISION_API_KEY", ""),
    "azure_vision_api_key": os.environ.get("AZURE_VISION_API_KEY", ""),
    "azure_vision_endpoint": os.environ.get("AZURE_VISION_ENDPOINT", ""),
    "ocrspace_api_key": os.environ.get("OCRSPACE_API_KEY", ""),
    "huggingface_ocr_enabled": True,
    "paddle_ocr_enabled": True,
    "paddle_rec_enabled": True,

    # Multi-camera monitoring
    "aws_dynamodb_observations_table": os.environ.get("DYNAMODB_OBSERVATIONS_TABLE", "Sentrix-observations"),
    "aws_dynamodb_events_table": os.environ.get("DYNAMODB_EVENTS_TABLE", "Sentrix-events"),
    "multicam_grid_layout": 2,
    "multicam_default_interval_ms": 250,
    "multicam_max_frame_width": 1280,
    "display_timezone": "",
    "ocr_cloud_fallback": "keyed",
    "ocr_max_passes_per_track": 8,
    "plate_reliable_confidence": 0.6,
    "plate_min_confidence": 0.30,
    "plate_snapshot_verification": True,
    "plate_verify_max_crops": 2,
    "plate_early_lock": True,
    "plate_result_max_wait_s": 10.0,
    "duplicate_window_s": 30.0,
    "track_min_start_confidence": 0.25,
    "cloud_snapshots_enabled": True,
    "reid_backend": "histogram",
    "reid_window_minutes": 120,
    "reid_probable_threshold": 0.78,
    "reid_min_appearance": 0.80,
    "camera_travel_times": [],
    "track_max_lost_seconds": 3.0,
    "event_cooldown_seconds": 120,
    "evidence_retention_days": 30,
    "evidence_max_mb": 2048,
    "web_bridge_enabled": True,
}


def get_settings_path() -> Path:
    """Get the path to the settings file."""
    if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
        settings_dir = Path("/tmp/.Sentrix")
    else:
        try:
            settings_dir = Path.home() / ".Sentrix"
        except Exception:
            settings_dir = Path("/tmp/.Sentrix")
            
    try:
        settings_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        settings_dir = Path("/tmp/.Sentrix")
        try:
            settings_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

    return settings_dir / "settings.json"


def load_settings() -> AppSettings:
    """
    Load application settings from ~/.Sentrix/settings.json.
    
    Returns:
        AppSettings with loaded values or defaults if file doesn't exist.
    """
    settings_path = get_settings_path()
    
    if not settings_path.exists():
        logger.info("Settings file not found, using defaults")
        return DEFAULT_SETTINGS.copy()
    
    try:
        with open(settings_path, 'r', encoding='utf-8') as f:
            loaded_data = json.load(f)
        
        # Start with defaults and update with loaded values
        settings = DEFAULT_SETTINGS.copy()
        
        # Validate and merge loaded settings
        for key, value in loaded_data.items():
            if key in DEFAULT_SETTINGS:
                # Type validation for critical settings
                if key == "resolution" and isinstance(value, (list, tuple)) and len(value) == 2:
                    settings[key] = (int(value[0]), int(value[1]))
                elif key == "fps_limit":
                    settings[key] = max(1, min(60, int(value)))
                elif key == "confidence_threshold":
                    settings[key] = max(0.0, min(1.0, float(value)))
                elif key == "dynamodb_local_port":
                    settings[key] = max(1024, min(65535, int(value)))
                elif key == "sync_interval_seconds":
                    settings[key] = max(10, int(value))
                elif key in ["ocr_enabled", "color_detection_enabled", "make_model_enabled",
                             "huggingface_ocr_enabled", "paddle_ocr_enabled", "aws_vehicle_processing_enabled",
                             "paddle_rec_enabled", "plate_snapshot_verification", "plate_early_lock",
                             "cloud_snapshots_enabled"]:
                    settings[key] = bool(value)
                elif key == "overlay_mode" and value in ["boxes", "minimal", "off"]:
                    settings[key] = value
                elif key == "database_mode" and value in ["cloud", "auto", "local"]:
                    settings[key] = value
                else:
                    settings[key] = value
            else:
                settings[key] = value
        
        # If env variables exist and settings are empty, pull from env
        if not settings.get("aws_access_key_id") and os.environ.get("AWS_ACCESS_KEY_ID"):
            settings["aws_access_key_id"] = os.environ.get("AWS_ACCESS_KEY_ID", "")
        if not settings.get("aws_secret_access_key") and os.environ.get("AWS_SECRET_ACCESS_KEY"):
            settings["aws_secret_access_key"] = os.environ.get("AWS_SECRET_ACCESS_KEY", "")
        if not settings.get("cognito_user_pool_id") and os.environ.get("COGNITO_USER_POOL_ID"):
            settings["cognito_user_pool_id"] = os.environ.get("COGNITO_USER_POOL_ID", "")
        if not settings.get("cognito_client_id") and os.environ.get("COGNITO_CLIENT_ID"):
            settings["cognito_client_id"] = os.environ.get("COGNITO_CLIENT_ID", "")

        logger.info(f"Settings loaded from {settings_path}")
        return settings
        
    except (json.JSONDecodeError, IOError, ValueError) as e:
        logger.error(f"Error loading settings: {e}, using defaults")
        return DEFAULT_SETTINGS.copy()


def save_settings(settings: AppSettings) -> bool:
    """
    Save application settings to ~/.Sentrix/settings.json atomically.
    
    Args:
        settings: The AppSettings to save
        
    Returns:
        True if saved successfully, False otherwise
    """
    settings_path = get_settings_path()
    temp_path = settings_path.with_suffix('.json.tmp')
    
    try:
        # Validate settings before saving
        validated_settings = _validate_settings(settings)
        
        # Write to temporary file first
        with open(temp_path, 'w', encoding='utf-8') as f:
            json.dump(validated_settings, f, indent=2, ensure_ascii=False)
        
        # Atomic move
        temp_path.replace(settings_path)
        
        logger.info(f"Settings saved to {settings_path}")
        return True
        
    except Exception as e:
        logger.error(f"Error saving settings: {e}")
        # Clean up temp file if it exists
        if temp_path.exists():
            try:
                temp_path.unlink()
            except Exception:
                pass
        return False


def update_setting(key: str, value: Any) -> bool:
    """
    Persist a single setting without rewriting the rest.

    Only the keys already present in settings.json plus this one are written, so
    values that currently come from environment variables (.env) are not copied
    into the file as a side effect.
    """
    settings_path = get_settings_path()
    temp_path = settings_path.with_suffix('.json.tmp')
    try:
        data: Dict[str, Any] = {}
        if settings_path.exists():
            with open(settings_path, 'r', encoding='utf-8') as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                data = loaded
        data[key] = value
        with open(temp_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        temp_path.replace(settings_path)
        return True
    except Exception as e:
        logger.error(f"Error updating setting {key}: {e}")
        return False


def _validate_settings(settings: AppSettings) -> Dict[str, Any]:
    """Validate and sanitize settings before saving."""
    validated = {}
    
    for key, default_value in DEFAULT_SETTINGS.items():
        value = settings.get(key, default_value)
        
        # Type and value validation
        if key == "resolution":
            if isinstance(value, (list, tuple)) and len(value) == 2:
                validated[key] = [max(320, int(value[0])), max(240, int(value[1]))]
            else:
                validated[key] = list(default_value)
        elif key == "fps_limit":
            validated[key] = max(1, min(60, int(value)))
        elif key == "confidence_threshold":
            validated[key] = max(0.0, min(1.0, float(value)))
        elif key == "dynamodb_local_port":
            validated[key] = max(1024, min(65535, int(value)))
        elif key == "sync_interval_seconds":
            validated[key] = max(10, int(value))
        elif key in ["ocr_enabled", "color_detection_enabled", "make_model_enabled",
                     "huggingface_ocr_enabled", "paddle_ocr_enabled", "aws_vehicle_processing_enabled",
                     "paddle_rec_enabled", "plate_snapshot_verification", "plate_early_lock",
                             "cloud_snapshots_enabled"]:
            validated[key] = bool(value)
        elif key == "overlay_mode":
            validated[key] = value if value in ["boxes", "minimal", "off"] else default_value
        elif key == "database_mode":
            validated[key] = value if value in ["cloud", "auto", "local"] else "cloud"
        elif key in ["cognito_user_pool_id", "cognito_client_id", "cognito_client_secret",
                     "aws_access_key_id", "aws_secret_access_key", "aws_session_token",
                     "aws_region", "aws_s3_bucket", "aws_dynamodb_detections_table",
                     "aws_dynamodb_watchlist_table", "aws_dynamodb_alerts_table", "aws_dynamodb_vehicles_table"]:
            validated[key] = str(value).strip() if value is not None else ""
        else:
            validated[key] = value
            
    # Preserve any other non-default keys
    for k, v in settings.items():
        if k not in validated:
            validated[k] = v
    
    return validated


def get_logs_directory() -> Path:
    """Get the logs directory, creating it if necessary."""
    logs_dir = Path.home() / ".Sentrix" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir