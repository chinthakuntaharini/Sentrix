#!/usr/bin/env python3
"""
AWS Deployment Package Builder for Sentrix

Creates a clean, production-ready deployment ZIP archive: 'sentrix_aws_deployment.zip'
Ready for 1-click deployment on:
- AWS App Runner
- AWS Elastic Beanstalk
- AWS Lightsail
- Docker / Render / Railway
"""

import os
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
OUTPUT_ZIP = ROOT_DIR / "sentrix_aws_deployment.zip"

INCLUDE_PATHS = [
    "web",
    "database",
    "desktop/settings.py",
    "desktop/__init__.py",
    "desktop/auth/cognito_manager.py",
    "desktop/auth/__init__.py",
    "cloud",
    "requirements.txt",
    "Dockerfile",
    "Procfile",
    "vercel.json"
]

EXCLUDE_PATTERNS = [
    "__pycache__",
    ".git",
    "*.pyc",
    "*.tmp",
    ".pytest_cache"
]


def should_exclude(path_str: str) -> bool:
    for pattern in EXCLUDE_PATTERNS:
        if pattern.startswith("*.") and path_str.endswith(pattern[1:]):
            return True
        if pattern in path_str:
            return True
    return False


def create_deployment_zip():
    print(f"Creating AWS deployment package: {OUTPUT_ZIP.name}...")
    
    with zipfile.ZipFile(OUTPUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zipf:
        for item in INCLUDE_PATHS:
            item_path = ROOT_DIR / item
            if not item_path.exists():
                continue
            
            if item_path.is_file():
                zipf.write(item_path, arcname=item)
                print(f"  + Added {item}")
            elif item_path.is_dir():
                for root, dirs, files in os.walk(item_path):
                    for file in files:
                        full_path = Path(root) / file
                        rel_path = full_path.relative_to(ROOT_DIR)
                        rel_str = str(rel_path).replace("\\", "/")
                        if not should_exclude(rel_str):
                            zipf.write(full_path, arcname=rel_str)
                            print(f"  + Added {rel_str}")
        
        # Add Procfile
        procfile_path = ROOT_DIR / "Procfile"
        if not procfile_path.exists():
            zipf.writestr("Procfile", "web: python web/app.py\n")

    size_mb = OUTPUT_ZIP.stat().st_size / (1024 * 1024)
    print(f"\n[OK] Package created successfully: {OUTPUT_ZIP.name} ({size_mb:.2f} MB)")
    print("Ready to upload to AWS App Runner / Elastic Beanstalk!")


if __name__ == "__main__":
    create_deployment_zip()
