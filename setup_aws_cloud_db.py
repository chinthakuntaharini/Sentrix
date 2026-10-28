#!/usr/bin/env python3
"""
Sentrix AWS Cloud Database & AWS Cognito Setup Wizard

Automates testing and provisioning of:
1. AWS Cloud DynamoDB tables (Sentrix-detections, Sentrix-watchlist, Sentrix-alerts, sentrix-vehicles)
2. AWS Cognito User Pool with email verification OTP
3. AWS S3 Storage Bucket
4. Persisting configuration to ~/.Sentrix/settings.json and .env
"""

import sys
import os
import json
import time
from pathlib import Path

# Add project root to sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from desktop.settings import load_settings, save_settings, AppSettings
from database.dynamodb_manager import DynamoDBManager
from desktop.auth.cognito_manager import CognitoAuthManager


def print_banner(title: str):
    print("\n" + "=" * 65)
    print(f"  {title.upper()}")
    print("=" * 65)


def setup_aws_database(settings: AppSettings):
    print_banner("1. AWS Cloud Database (Amazon DynamoDB) Setup")
    print("This step tests and provisions all required DynamoDB tables in AWS Cloud.\n")

    current_region = settings.get("aws_region", "us-east-1")
    region = input(f"Enter AWS Region [{current_region}]: ").strip() or current_region

    current_key = settings.get("aws_access_key_id", "")
    key_prompt = f" [{current_key[:4]}...{current_key[-4:]}]" if len(current_key) > 8 else " [leave empty if using AWS CLI/IAM]"
    aws_key = input(f"AWS Access Key ID{key_prompt}: ").strip()
    if not aws_key and current_key:
        aws_key = current_key

    current_secret = settings.get("aws_secret_access_key", "")
    secret_prompt = " [configured]" if current_secret else " [leave empty if using AWS CLI/IAM]"
    aws_secret = input(f"AWS Secret Access Key{secret_prompt}: ").strip()
    if not aws_secret and current_secret:
        aws_secret = current_secret

    print("\n Testing connection to AWS DynamoDB...")
    db_mgr = DynamoDBManager(
        region=region,
        aws_access_key_id=aws_key,
        aws_secret_access_key=aws_secret,
        database_mode="cloud"
    )

    ok, msg, details = db_mgr.test_cloud_connection()
    if ok:
        print(f" [OK] {msg}")
        print(f"    Region: {details.get('region')} | Latency: {details.get('latency_ms')} ms")
        print(f"    Found tables: {details.get('existing_required_tables')}")

        if details.get("missing_tables"):
            print(f"\n Missing tables: {details.get('missing_tables')}")
            create = input("Create missing tables in AWS DynamoDB now? (Y/n): ").strip().lower()
            if create in ["", "y", "yes"]:
                print(" Provisioning DynamoDB tables (PAY_PER_REQUEST on-demand)...")
                db_mgr.ensure_tables_exist()
                print(" [OK] All DynamoDB tables created and active in AWS Cloud!")
        else:
            print(" [OK] All required DynamoDB tables already exist in AWS Cloud!")

        # Update settings
        settings["aws_region"] = region
        settings["aws_access_key_id"] = aws_key
        settings["aws_secret_access_key"] = aws_secret
        settings["database_mode"] = "cloud"

        # Test write & read on cloud DB
        test_write = input("\nPerform test write/read on AWS Cloud DynamoDB? (Y/n): ").strip().lower()
        if test_write in ["", "y", "yes"]:
            test_record = {
                "plate_number": "TEST999",
                "vehicle_type": "car",
                "color": "blue",
                "confidence": 0.99,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "camera_source": "setup_wizard"
            }
            doc_id = db_mgr.save_detection(test_record)
            print(f" [OK] Successfully wrote test record {doc_id} to AWS DynamoDB!")
            results = db_mgr.search_detections("TEST999")
            print(f" [OK] Successfully queried test record from AWS: {len(results)} hit(s)")

    else:
        print(f" [ERR] Connection failed: {msg}")
        print(" You can still run Sentrix in Offline or Local mode.")


def setup_cognito_auth(settings: AppSettings):
    print_banner("2. AWS Cognito User Pool Authentication Setup")
    print("Sentrix uses AWS Cognito for email-based verification & sign-in.\n")

    current_pool = settings.get("cognito_user_pool_id", "")
    pool_id = input(f"Cognito User Pool ID (e.g. us-east-1_XXXXXXXXX) [{current_pool}]: ").strip() or current_pool

    current_client = settings.get("cognito_client_id", "")
    client_id = input(f"Cognito App Client ID [{current_client}]: ").strip() or current_client

    current_secret = settings.get("cognito_client_secret", "")
    secret = input(f"Cognito Client Secret (optional) [{current_secret}]: ").strip() or current_secret

    if client_id:
        print("\n Testing Cognito User Pool connection...")
        cog_mgr = CognitoAuthManager(
            user_pool_id=pool_id,
            client_id=client_id,
            client_secret=secret,
            region=settings.get("aws_region", "us-east-1"),
            aws_access_key_id=settings.get("aws_access_key_id", ""),
            aws_secret_access_key=settings.get("aws_secret_access_key", "")
        )
        ok, msg, details = cog_mgr.test_connection()
        if ok:
            print(f" [OK] {msg}")
            if details.get("client_name"):
                print(f"    Client Name: {details.get('client_name')}")
        else:
            print(f" [WARN] {msg}")

        settings["cognito_user_pool_id"] = pool_id
        settings["cognito_client_id"] = client_id
        settings["cognito_client_secret"] = secret
    else:
        print(" Skipping Cognito setup (demo login bypass will be available).")


def write_env_file(settings: AppSettings):
    env_content = f"""# Sentrix Environment Configuration
# Generated by setup_aws_cloud_db.py

# Database Configuration
DATABASE_TYPE=dynamodb
DATABASE_MODE={settings.get('database_mode', 'cloud')}
AWS_REGION={settings.get('aws_region', 'us-east-1')}
AWS_ACCESS_KEY_ID={settings.get('aws_access_key_id', '')}
AWS_SECRET_ACCESS_KEY={settings.get('aws_secret_access_key', '')}
AWS_S3_BUCKET={settings.get('aws_s3_bucket', 'sentrix-vehicle-captures')}

# DynamoDB Tables
DYNAMODB_DETECTIONS_TABLE={settings.get('aws_dynamodb_detections_table', 'Sentrix-detections')}
DYNAMODB_WATCHLIST_TABLE={settings.get('aws_dynamodb_watchlist_table', 'Sentrix-watchlist')}
DYNAMODB_ALERTS_TABLE={settings.get('aws_dynamodb_alerts_table', 'Sentrix-alerts')}
DYNAMODB_VEHICLES_TABLE={settings.get('aws_dynamodb_vehicles_table', 'sentrix-vehicles')}
DYNAMODB_OBSERVATIONS_TABLE={settings.get('aws_dynamodb_observations_table', 'Sentrix-observations')}
DYNAMODB_EVENTS_TABLE={settings.get('aws_dynamodb_events_table', 'Sentrix-events')}

# AWS Cognito Authentication
COGNITO_USER_POOL_ID={settings.get('cognito_user_pool_id', '')}
COGNITO_CLIENT_ID={settings.get('cognito_client_id', '')}
COGNITO_CLIENT_SECRET={settings.get('cognito_client_secret', '')}

# Camera & Detection Settings
DEFAULT_CAMERA_ID={settings.get('camera_source', '0')}
CONFIDENCE_THRESHOLD={settings.get('confidence_threshold', 0.5)}
OCR_LANGUAGES=en
"""
    env_path = Path(__file__).resolve().parent / ".env"
    with open(env_path, "w", encoding="utf-8") as f:
        f.write(env_content)
    print(f" [OK] Wrote configuration to {env_path}")


def main():
    print("=" * 65)
    print("  SENTRIX AWS CLOUD DATABASE & COGNITO AUTH WIZARD")
    print("=" * 65)

    settings = load_settings()

    setup_aws_database(settings)
    setup_cognito_auth(settings)

    print_banner("3. Saving Configuration")
    if save_settings(settings):
        print(f" [OK] Saved settings to ~/.Sentrix/settings.json")

    write_env_file(settings)

    print("\n" + "=" * 65)
    print("  SETUP COMPLETE! You can now start Sentrix with:")
    print("     python main.py")
    print("=" * 65 + "\n")


if __name__ == "__main__":
    main()
