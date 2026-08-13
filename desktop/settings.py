"""
Application Settings Management

Handles loading, saving, and validation of application configuration.
Settings are persisted to ~/.Sentrix/settings.json.
"""

import json
import os
import logging
from typing import TypedDict, Any, Dict
from pathlib import Path

logger = logging.getLogger(__name__)

class AppSettings(TypedDict):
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
    dynamodb_local_port: int
    aws_region: str
    
    # Authentication configuration
    cognito_user_pool_id: str
    cognito_client_id: str
    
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

# Default settings
DEFAULT_SETTINGS: AppSettings = {
    "camera_source": "3",
    "resolution": (1280, 720),
    "fps_limit": 30,
    "confidence_threshold": 0.5,
    "ocr_enabled": True,
    "color_detection_enabled": True,
    "make_model_enabled": True,
    "overlay_mode": "boxes",
    "dynamodb_local_port": 8000,
    "aws_region": "us-east-1",
    "cognito_user_pool_id": "",
    "cognito_client_id": "",
    "sync_interval_seconds": 60,
    "google_vision_credentials": "",
    "google_vision_api_key": "",
    "azure_vision_api_key": "",
    "azure_vision_endpoint": "",
    "ocrspace_api_key": "",
    "huggingface_ocr_enabled": True,
    "paddle_ocr_enabled": True,
}

def get_settings_path() -> Path:
    """Get the path to the settings file."""
    settings_dir = Path.home() / ".Sentrix"
    settings_dir.mkdir(exist_ok=True)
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
                elif key in ["ocr_enabled", "color_detection_enabled", "make_model_enabled"]:
                    settings[key] = bool(value)
                elif key == "overlay_mode" and value in ["boxes", "minimal", "off"]:
                    settings[key] = value
                else:
                    settings[key] = value
            else:
                logger.warning(f"Unknown setting key ignored: {key}")
        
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
            except:
                pass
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
        elif key in ["ocr_enabled", "color_detection_enabled", "make_model_enabled"]:
            validated[key] = bool(value)
        elif key == "overlay_mode":
            validated[key] = value if value in ["boxes", "minimal", "off"] else default_value
        elif key in ["cognito_user_pool_id", "cognito_client_id"]:
            # Sanitize sensitive fields
            validated[key] = str(value).strip()
        else:
            validated[key] = value
    
    return validated

def get_logs_directory() -> Path:
    """Get the logs directory, creating it if necessary."""
    logs_dir = Path.home() / ".Sentrix" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir