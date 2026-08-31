#!/usr/bin/env python3
"""
Sentrix Credentials Setup Assistant

This script helps you configure all credentials for maximum accuracy and functionality.
Run this before using Sentrix for the first time.
"""

import os
import json
from pathlib import Path

def create_sentrix_dir():
    """Create Sentrix directory for storing credentials."""
    sentrix_dir = Path.home() / ".Sentrix"
    sentrix_dir.mkdir(exist_ok=True)
    return sentrix_dir

def setup_google_vision():
    """Guide user through Google Vision setup."""
    print("\n" + "="*60)
    print("  GOOGLE CLOUD VISION API SETUP")
    print("="*60)
    
    print("\n Steps to get Google Vision credentials:")
    print("1. Go to: https://console.cloud.google.com")
    print("2. Create project (or select existing)")
    print("3. Enable 'Cloud Vision API'")
    print("4. Create Service Account with 'Cloud Vision AI Service Agent' role")
    print("5. Download JSON key file")
    
    print("\n  Where did you save the Google Vision JSON file?")
    print("  Tip: Save it as 'google-vision-credentials.json' in a safe folder")
    
    while True:
        json_path = input("\n Enter full path to your JSON file (or 'skip' to configure later): ").strip()
        
        if json_path.lower() == 'skip':
            print("    Skipping Google Vision setup - you can configure this later in Settings")
            return None
            
        if os.path.exists(json_path):
            # Validate it's a valid JSON
            try:
                with open(json_path, 'r') as f:
                    creds = json.load(f)
                if 'type' in creds and creds['type'] == 'service_account':
                    print("[OK] Valid Google Vision credentials found!")
                    return json_path
                else:
                    print("[ERR] This doesn't look like a service account JSON file")
            except Exception as e:
                print(f"[ERR] Error reading JSON file: {e}")
        else:
            print("[ERR] File not found. Please check the path.")

def setup_aws_cognito():
    """Guide user through AWS Cognito setup."""
    print("\n" + "="*60)
    print("  AWS COGNITO SETUP")
    print("="*60)
    
    print("\n Steps to get AWS Cognito credentials:")
    print("1. Go to: https://console.aws.amazon.com/cognito")
    print("2. Create User Pool:")
    print("   - Sign-in: Email")
    print("   - User pool name: SentrixUserPool")  
    print("   - App client name: SentrixDesktopApp")
    print("   - DON'T generate client secret")
    print("3. Copy User Pool ID and App Client ID")
    
    print("\n Enter your AWS Cognito details:")
    
    user_pool_id = input("User Pool ID (us-east-1_XXXXXXXXX): ").strip()
    client_id = input("App Client ID (xxxxxxxxxxxxxxxxxxxx): ").strip()
    region = input("AWS Region (us-east-1): ").strip() or "us-east-1"
    
    if user_pool_id and client_id:
        print("[OK] AWS Cognito credentials saved!")
        return {
            'user_pool_id': user_pool_id,
            'client_id': client_id,
            'region': region
        }
    else:
        print("    Skipping AWS Cognito setup - you can configure this later")
        return None

def setup_aws_cli():
    """Guide user through AWS CLI setup."""
    print("\n" + "="*60)
    print("  AWS CLI SETUP")
    print("="*60)
    
    print("\n Steps to get AWS access keys:")
    print("1. Go to: https://console.aws.amazon.com/iam")
    print("2. Create user: sentrix-desktop-user")
    print("3. Attach policies:")
    print("   - AmazonDynamoDBFullAccess")
    print("   - AmazonCognitoPowerUser") 
    print("4. Create access keys for 'Application running outside AWS'")
    
    print("\n  Configure AWS CLI:")
    print("Run this command in your terminal:")
    print("   aws configure")
    print("\nThen enter:")
    print("   - AWS Access Key ID: AKIAXXXXXXXXXXXXXXXXX")
    print("   - AWS Secret Access Key: xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx")
    print("   - Default region: us-east-1")
    print("   - Default output format: json")
    
    configured = input("\n[OK] Have you run 'aws configure'? (y/n): ").strip().lower()
    return configured == 'y'

def setup_dynamodb_local():
    """Guide user through DynamoDB Local setup."""
    print("\n" + "="*60)
    print("  DYNAMODB LOCAL SETUP (Optional)")
    print("="*60)
    
    print("\n For offline mode, you can run DynamoDB Local:")
    print("1. Install Java: https://www.java.com/download/")
    print("2. Download DynamoDB Local:")
    print("   https://docs.aws.amazon.com/amazondynamodb/latest/developerguide/DynamoDBLocal.DownloadingAndRunning.html")
    print("3. Extract to: C:\\DynamoDBLocal\\")
    print("4. Run command:")
    print("   cd C:\\DynamoDBLocal")
    print("   java -Djava.library.path=./DynamoDBLocal_lib -jar DynamoDBLocal.jar -sharedDb")
    
    setup = input("\n Do you want to set up DynamoDB Local now? (y/n): ").strip().lower()
    return setup == 'y'

def create_settings_file(sentrix_dir, google_vision_path=None, cognito_config=None):
    """Create Sentrix settings file."""
    settings = {
        "camera_source": "0",
        "resolution": [1280, 720],
        "fps_limit": 30,
        "overlay_mode": "boxes",
        "confidence_threshold": 0.5,
        "ocr_enabled": True,
        "color_detection_enabled": True,
        "make_model_enabled": True,
        "dynamodb_local_port": 8000,
        "aws_region": "us-east-1",
        "cognito_user_pool_id": "",
        "cognito_client_id": "",
        "sync_interval_seconds": 60,
        "google_vision_credentials": ""
    }
    
    # Add Google Vision path if provided
    if google_vision_path:
        settings["google_vision_credentials"] = google_vision_path
    
    # Add Cognito config if provided
    if cognito_config:
        settings["aws_region"] = cognito_config["region"]
        settings["cognito_user_pool_id"] = cognito_config["user_pool_id"]
        settings["cognito_client_id"] = cognito_config["client_id"]
    
    # Save settings
    settings_file = sentrix_dir / "settings.json"
    with open(settings_file, 'w') as f:
        json.dump(settings, f, indent=2)
    
    print(f"\n[OK] Settings saved to: {settings_file}")
    return settings_file

def main():
    """Main setup wizard."""
    print("[API] SENTRIX CREDENTIALS SETUP ASSISTANT")
    print("="*60)
    print("\nThis wizard will help you configure all credentials for maximum")
    print("accuracy and functionality in Sentrix vehicle detection system.")
    
    # Create Sentrix directory
    sentrix_dir = create_sentrix_dir()
    print(f"\n  Sentrix config directory: {sentrix_dir}")
    
    # Setup components
    google_vision_path = setup_google_vision()
    cognito_config = setup_aws_cognito()
    aws_configured = setup_aws_cli()
    dynamodb_setup = setup_dynamodb_local()
    
    # Create settings file
    settings_file = create_settings_file(sentrix_dir, google_vision_path, cognito_config)
    
    # Final summary
    print("\n" + "="*60)
    print(" SETUP COMPLETE!")
    print("="*60)
    
    print(f"\n  Configuration saved to: {settings_file}")
    
    print("\n[OK] What's configured:")
    print(f"     Google Vision OCR: {'[OK]' if google_vision_path else '[WARN]  Not configured'}")
    print(f"     AWS Cognito: {'[OK]' if cognito_config else '[WARN]  Not configured'}")
    print(f"     AWS CLI: {'[OK]' if aws_configured else '[WARN]  Not configured'}")
    print(f"     DynamoDB Local: {'[OK] Ready to start' if dynamodb_setup else '[WARN]  Not set up'}")
    
    print("\n[API] Next steps:")
    print("1. Run Sentrix: python main.py")
    print("2. Login with: skip / skip")
    print("3. Go to Tools -> Settings to verify configuration")
    print("4. Start video feed and enjoy improved accuracy!")
    
    if not google_vision_path:
        print("\n  To get Google Vision (recommended for best OCR accuracy):")
        print("   - Go to Settings -> Cloud & Sync tab in Sentrix")
        print("   - Browse for your Google Vision JSON file")
    
    if not cognito_config:
        print("\n  To enable cloud sync:")
        print("   - Set up AWS Cognito User Pool")  
        print("   - Add credentials in Settings -> Cloud & Sync tab")

if __name__ == "__main__":
    main()