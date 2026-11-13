#!/usr/bin/env python3
"""
Sentrix 1-Click AWS CLI Automated Deployer

Deploys the Sentrix Live Vehicle Surveillance PWA Web Application to AWS with an instant
public HTTPS URL using AWS Lambda & AWS API Gateway.

Usage:
    python deploy_to_aws_cli.py
"""

import sys
import os
import json
import time
import zipfile
import shutil
import subprocess
from pathlib import Path
import boto3
from botocore.exceptions import ClientError

ROOT_DIR = Path(__file__).resolve().parent
BUILD_DIR = ROOT_DIR / "build_lambda"
ZIP_PATH = ROOT_DIR / "sentrix_lambda_package.zip"

FUNCTION_NAME = "SentrixWebApp"
API_NAME = "SentrixPWA"
ROLE_NAME = "SentrixLambdaExecutionRole"
REGION = "us-east-1"


def print_banner(msg: str):
    print("\n" + "=" * 65)
    print(f"  [AWS DEPLOY] {msg.upper()}")
    print("=" * 65)


def prepare_lambda_package() -> Path:
    """Bundle application and pure-python dependencies into a deployment zip."""
    print("[1/4] Building clean Lambda deployment package...")

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    BUILD_DIR.mkdir(parents=True)

    print("    Installing runtime dependencies (flask, werkzeug)...")
    subprocess.check_call([
        sys.executable, "-m", "pip", "install",
        "flask>=3.0.0",
        "werkzeug>=3.0.0",
        "--target", str(BUILD_DIR),
        "--no-user",
        "--quiet"
    ])

    print("    Copying web application, static assets, database, and multicam modules...")
    shutil.copytree(ROOT_DIR / "web", BUILD_DIR / "web", dirs_exist_ok=True)
    shutil.copytree(ROOT_DIR / "database", BUILD_DIR / "database", dirs_exist_ok=True)
    shutil.copytree(ROOT_DIR / "multicam", BUILD_DIR / "multicam", dirs_exist_ok=True)

    (BUILD_DIR / "desktop").mkdir(exist_ok=True)
    (BUILD_DIR / "desktop" / "auth").mkdir(exist_ok=True)
    shutil.copy2(ROOT_DIR / "desktop" / "settings.py", BUILD_DIR / "desktop" / "settings.py")
    shutil.copy2(ROOT_DIR / "desktop" / "__init__.py", BUILD_DIR / "desktop" / "__init__.py")
    shutil.copy2(ROOT_DIR / "desktop" / "auth" / "cognito_manager.py", BUILD_DIR / "desktop" / "auth" / "cognito_manager.py")
    shutil.copy2(ROOT_DIR / "desktop" / "auth" / "__init__.py", BUILD_DIR / "desktop" / "auth" / "__init__.py")

    if ZIP_PATH.exists():
        ZIP_PATH.unlink()

    print(f"    Compressing into {ZIP_PATH.name}...")
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED) as zipf:
        for root, dirs, files in os.walk(BUILD_DIR):
            for f in files:
                if f.endswith(".pyc") or "__pycache__" in root:
                    continue
                full_path = Path(root) / f
                rel_path = full_path.relative_to(BUILD_DIR)
                zipf.write(full_path, arcname=str(rel_path))

    size_mb = ZIP_PATH.stat().st_size / (1024 * 1024)
    print(f"    [OK] Package ready: {ZIP_PATH.name} ({size_mb:.2f} MB)")
    return ZIP_PATH


INLINE_POLICY_NAME = "SentrixDataAccess"
# Granted by earlier versions of this script; they allow every table and bucket in the account.
BROAD_POLICIES = [
    "arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess",
    "arn:aws:iam::aws:policy/AmazonS3FullAccess",
]


def scoped_data_policy(account_id: str) -> dict:
    """Read/write access to the Sentrix tables and evidence bucket only.

    Mirrors aws/iam/sentrix-lambda-role-policy.json, but uses the table and bucket
    names from the local settings. Logging comes from AWSLambdaBasicExecutionRole.
    """
    from desktop.settings import load_settings
    settings = load_settings()

    table_keys = ["aws_dynamodb_detections_table", "aws_dynamodb_watchlist_table",
                  "aws_dynamodb_alerts_table", "aws_dynamodb_vehicles_table",
                  "aws_dynamodb_observations_table", "aws_dynamodb_events_table"]
    tables = sorted({str(settings.get(k, "")).strip() for k in table_keys} - {""})
    table_arns = []
    for name in tables:
        arn = f"arn:aws:dynamodb:{REGION}:{account_id}:table/{name}"
        table_arns += [arn, f"{arn}/index/*"]
    bucket = str(settings.get("aws_s3_bucket", "") or "sentrix-vehicle-captures").strip()

    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "SentrixTablesReadWrite",
                "Effect": "Allow",
                "Action": [
                    "dynamodb:DescribeTable", "dynamodb:GetItem", "dynamodb:BatchGetItem",
                    "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem",
                    "dynamodb:BatchWriteItem", "dynamodb:Query", "dynamodb:Scan"
                ],
                "Resource": table_arns
            },
            {"Sid": "SentrixListTables", "Effect": "Allow",
             "Action": "dynamodb:ListTables", "Resource": "*"},
            {"Sid": "SentrixEvidenceBucket", "Effect": "Allow",
             "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{bucket}"},
            {"Sid": "SentrixEvidenceObjects", "Effect": "Allow",
             "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
             "Resource": f"arn:aws:s3:::{bucket}/*"}
        ]
    }


def apply_role_policies(iam_client, account_id: str) -> None:
    """Give the role the scoped data policy and remove the account-wide ones."""
    iam_client.attach_role_policy(
        RoleName=ROLE_NAME,
        PolicyArn="arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole")
    iam_client.put_role_policy(RoleName=ROLE_NAME, PolicyName=INLINE_POLICY_NAME,
                               PolicyDocument=json.dumps(scoped_data_policy(account_id)))
    print(f"    [OK] Applied inline policy: {INLINE_POLICY_NAME} (Sentrix tables and bucket only)")
    for arn in BROAD_POLICIES:
        try:
            iam_client.detach_role_policy(RoleName=ROLE_NAME, PolicyArn=arn)
            print(f"    [OK] Detached account-wide policy: {arn.split('/')[-1]}")
        except ClientError as e:
            if e.response["Error"]["Code"] != "NoSuchEntity":
                raise


def ensure_iam_role(iam_client, account_id: str) -> str:
    """Create or get IAM role for Lambda execution with DynamoDB and S3 access."""
    print("[2/4] Configuring IAM execution role...")

    trust_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole"
            }
        ]
    }

    try:
        role_resp = iam_client.create_role(
            RoleName=ROLE_NAME,
            AssumeRolePolicyDocument=json.dumps(trust_policy),
            Description="Execution role for Sentrix Web PWA on AWS Lambda"
        )
        role_arn = role_resp["Role"]["Arn"]
        print(f"    [OK] Created IAM Role: {ROLE_NAME}")
        apply_role_policies(iam_client, account_id)

        print("    Waiting 8 seconds for IAM role replication...")
        time.sleep(8)

    except ClientError as e:
        if e.response["Error"]["Code"] == "EntityAlreadyExists":
            role_resp = iam_client.get_role(RoleName=ROLE_NAME)
            role_arn = role_resp["Role"]["Arn"]
            print(f"    [OK] Using existing IAM Role: {ROLE_NAME}")
            # Also moves roles made by earlier versions off the account-wide policies.
            apply_role_policies(iam_client, account_id)
        else:
            raise

    return role_arn


def deploy_lambda_function(lambda_client, role_arn: str, zip_path: Path) -> str:
    """Create or update AWS Lambda function with the zip package."""
    print("[3/4] Deploying AWS Lambda function...")

    with open(zip_path, "rb") as f:
        zip_bytes = f.read()

    from desktop.settings import load_settings
    local_settings = load_settings()

    env_vars = {
        "DATABASE_MODE": "cloud",
        "DYNAMODB_DETECTIONS_TABLE": str(local_settings.get("aws_dynamodb_detections_table", "Sentrix-detections")),
        "DYNAMODB_WATCHLIST_TABLE": str(local_settings.get("aws_dynamodb_watchlist_table", "Sentrix-watchlist")),
        "DYNAMODB_ALERTS_TABLE": str(local_settings.get("aws_dynamodb_alerts_table", "Sentrix-alerts")),
        "DYNAMODB_VEHICLES_TABLE": str(local_settings.get("aws_dynamodb_vehicles_table", "sentrix-vehicles")),
        "AWS_S3_BUCKET": str(local_settings.get("aws_s3_bucket", "sentrix-vehicle-captures")),
        "COGNITO_USER_POOL_ID": str(local_settings.get("cognito_user_pool_id", "")),
        "COGNITO_CLIENT_ID": str(local_settings.get("cognito_client_id", ""))
    }

    try:
        lambda_client.get_function(FunctionName=FUNCTION_NAME)
        print(f"    Updating code for function: {FUNCTION_NAME}...")
        lambda_client.update_function_code(
            FunctionName=FUNCTION_NAME,
            ZipFile=zip_bytes
        )
        
        time.sleep(4)

        print(f"    Updating configuration...")
        lambda_client.update_function_configuration(
            FunctionName=FUNCTION_NAME,
            Runtime="python3.11",
            Handler="web.lambda_handler.handler",
            Timeout=30,
            MemorySize=1024,
            Environment={"Variables": env_vars}
        )
        print(f"    [OK] Function {FUNCTION_NAME} updated successfully")

    except ClientError as e:
        if e.response["Error"]["Code"] == "ResourceNotFoundException":
            print(f"    Creating new function: {FUNCTION_NAME}...")
            retry_count = 0
            while retry_count < 6:
                try:
                    lambda_client.create_function(
                        FunctionName=FUNCTION_NAME,
                        Runtime="python3.11",
                        Role=role_arn,
                        Handler="web.lambda_handler.handler",
                        Code={"ZipFile": zip_bytes},
                        Description="Sentrix Live Vehicle Surveillance PWA and Analytics Web App",
                        Timeout=30,
                        MemorySize=1024,
                        Environment={"Variables": env_vars}
                    )
                    print(f"    [OK] Function {FUNCTION_NAME} created successfully")
                    break
                except ClientError as ce:
                    if "The role defined for the function cannot be assumed by Lambda" in str(ce):
                        print("    Waiting for IAM role propagation (5s)...")
                        time.sleep(5)
                        retry_count += 1
                    else:
                        raise
        else:
            raise

    return FUNCTION_NAME


def configure_api_gateway(apigw_client, lambda_client, caller_account: str) -> str:
    """Create or retrieve public AWS API Gateway HTTP API."""
    print("[4/4] Configuring public AWS API Gateway HTTP API...")

    lambda_arn = f"arn:aws:lambda:{REGION}:{caller_account}:function:{FUNCTION_NAME}"

    # Check if API exists
    apis = apigw_client.get_apis().get("Items", [])
    target_api = next((a for a in apis if a["Name"] == API_NAME), None)

    if not target_api:
        print("    Creating API Gateway HTTP API...")
        target_api = apigw_client.create_api(
            Name=API_NAME,
            ProtocolType="HTTP",
            Target=lambda_arn
        )
        print(f"    [OK] Created API: {target_api['ApiEndpoint']}")
    else:
        print(f"    [OK] Using existing API Gateway: {target_api['ApiEndpoint']}")

    api_id = target_api["ApiId"]
    api_endpoint = target_api["ApiEndpoint"]

    # Grant invoke permission
    try:
        lambda_client.add_permission(
            FunctionName=FUNCTION_NAME,
            StatementId="APIGatewayInvokePermission",
            Action="lambda:InvokeFunction",
            Principal="apigateway.amazonaws.com",
            SourceArn=f"arn:aws:execute-api:{REGION}:{caller_account}:{api_id}/*/*"
        )
        print("    [OK] Granted API Gateway invoke permission")
    except ClientError:
        pass

    return api_endpoint


def main():
    print_banner("Sentrix AWS CLI 1-Click Deployment")
    print(f"Target Region: {REGION}")

    session = boto3.Session(region_name=REGION)
    sts = session.client("sts")
    caller = sts.get_caller_identity()
    caller_account = caller["Account"]
    print(f"Authenticated as AWS Account: {caller_account} ({caller['Arn'].split('/')[-1]})\n")

    iam = session.client("iam")
    lambda_client = session.client("lambda", region_name=REGION)
    apigw_client = session.client("apigatewayv2", region_name=REGION)

    # 1. Prepare Zip
    zip_path = prepare_lambda_package()

    # 2. IAM Role
    role_arn = ensure_iam_role(iam, caller_account)

    # 3. Deploy Function
    deploy_lambda_function(lambda_client, role_arn, zip_path)

    # 4. Create Public URL via API Gateway
    public_url = configure_api_gateway(apigw_client, lambda_client, caller_account)

    # 5. Summary
    print_banner("DEPLOYMENT COMPLETE & LIVE ON AWS!")
    print(f"\n  >> LIVE PUBLIC HTTPS URL:\n     {public_url}")
    print(f"\n  Mobile PWA Ready: Open the link on any phone (iOS/Android) and tap 'Install' or 'Add to Home Screen'!")
    print(f"  Connected to AWS Cloud DynamoDB & S3 in {REGION}")
    print("=" * 65 + "\n")

    # Clean up temp build folder
    try:
        if BUILD_DIR.exists():
            shutil.rmtree(BUILD_DIR)
    except Exception:
        pass


if __name__ == "__main__":
    main()
