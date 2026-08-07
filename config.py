"""
Sentrix Configuration Management
"""

import os
from pathlib import Path
from typing import Dict, Any

class Config:
    """Base configuration class"""
    
    # Application Settings
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')
    DEBUG = os.getenv('FLASK_DEBUG', 'False').lower() == 'true'
    
    # Database Configuration
    DATABASE_TYPE = os.getenv('DATABASE_TYPE', 'sqlite')
    MONGODB_URL = os.getenv('MONGODB_URL', 'mongodb://localhost:27017/sentrix')
    DYNAMODB_REGION = os.getenv('DYNAMODB_REGION', 'us-east-1')
    
    # Camera Settings
    DEFAULT_CAMERA_ID = int(os.getenv('DEFAULT_CAMERA_ID', '0'))
    DEFAULT_RESOLUTION = os.getenv('DEFAULT_RESOLUTION', '1280x720')
    DEFAULT_FPS = int(os.getenv('DEFAULT_FPS', '30'))
    
    # AI Model Settings
    VEHICLE_MODEL_PATH = os.getenv('VEHICLE_MODEL_PATH', 'models/yolov8n.pt')
    CONFIDENCE_THRESHOLD = float(os.getenv('CONFIDENCE_THRESHOLD', '0.5'))
    OCR_LANGUAGES = os.getenv('OCR_LANGUAGES', 'en').split(',')
    
    # Alert Settings
    ENABLE_EMAIL_ALERTS = os.getenv('ENABLE_EMAIL_ALERTS', 'False').lower() == 'true'
    SMTP_SERVER = os.getenv('SMTP_SERVER', 'smtp.gmail.com')
    SMTP_PORT = int(os.getenv('SMTP_PORT', '587'))
    SMTP_USERNAME = os.getenv('SMTP_USERNAME', '')
    SMTP_PASSWORD = os.getenv('SMTP_PASSWORD', '')
    ALERT_RECIPIENTS = os.getenv('ALERT_RECIPIENTS', '').split(',') if os.getenv('ALERT_RECIPIENTS') else []
    
    # Security Settings
    ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1').split(',')
    MAX_UPLOAD_SIZE = int(os.getenv('MAX_UPLOAD_SIZE', '16777216'))  # 16MB
    
    # Performance Settings
    MAX_WORKERS = int(os.getenv('MAX_WORKERS', '4'))
    DETECTION_QUEUE_SIZE = int(os.getenv('DETECTION_QUEUE_SIZE', '100'))
    FRAME_BUFFER_SIZE = int(os.getenv('FRAME_BUFFER_SIZE', '5'))
    
    # Logging
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    LOG_FILE = os.getenv('LOG_FILE', 'logs/sentrix.log')
    
    # AWS Settings
    AWS_ACCESS_KEY_ID = os.getenv('AWS_ACCESS_KEY_ID', '')
    AWS_SECRET_ACCESS_KEY = os.getenv('AWS_SECRET_ACCESS_KEY', '')
    AWS_S3_BUCKET = os.getenv('AWS_S3_BUCKET', '')
    AWS_REGION = os.getenv('AWS_REGION', 'us-east-1')
    
    @classmethod
    def get_camera_resolution(cls) -> tuple:
        """Get camera resolution as tuple"""
        try:
            width, height = cls.DEFAULT_RESOLUTION.split('x')
            return int(width), int(height)
        except:
            return 1280, 720
    
    @classmethod
    def get_email_config(cls) -> Dict[str, Any]:
        """Get email configuration"""
        return {
            'enabled': cls.ENABLE_EMAIL_ALERTS,
            'smtp_server': cls.SMTP_SERVER,
            'smtp_port': cls.SMTP_PORT,
            'username': cls.SMTP_USERNAME,
            'password': cls.SMTP_PASSWORD,
            'recipients': cls.ALERT_RECIPIENTS
        }
    
    @classmethod
    def get_database_config(cls) -> Dict[str, Any]:
        """Get database configuration"""
        return {
            'type': cls.DATABASE_TYPE,
            'mongodb_url': cls.MONGODB_URL,
            'dynamodb_region': cls.DYNAMODB_REGION
        }

class DevelopmentConfig(Config):
    """Development configuration"""
    DEBUG = True
    DATABASE_TYPE = 'sqlite'
    CONFIDENCE_THRESHOLD = 0.3  # Lower threshold for development

class ProductionConfig(Config):
    """Production configuration"""
    DEBUG = False
    SECRET_KEY = os.getenv('SECRET_KEY')  # Must be set in production
    CONFIDENCE_THRESHOLD = 0.6  # Higher threshold for production

class TestingConfig(Config):
    """Testing configuration"""
    TESTING = True
    DATABASE_TYPE = 'sqlite'
    WTF_CSRF_ENABLED = False

# Configuration mapping
config_map = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig
}

def get_config(config_name=None):
    """Get configuration class based on environment"""
    if config_name is None:
        config_name = os.getenv('FLASK_ENV', 'default')
    
    return config_map.get(config_name, DevelopmentConfig)

# Create directories
def create_directories():
    """Create necessary directories"""
    directories = [
        'data',
        'models',
        'logs',
        'backup',
        'dashboard/static/uploads'
    ]
    
    for directory in directories:
        Path(directory).mkdir(parents=True, exist_ok=True)

if __name__ == '__main__':
    create_directories()
    print("Configuration directories created successfully")