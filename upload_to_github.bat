@echo off
echo ==========================================
echo Sentrix GitHub Upload Script
echo ==========================================
echo.

echo Step 1: Creating GitHub Repository...
gh repo create Sentrix --public --description "AI-Powered Real-Time Vehicle Identification & Surveillance System - YOLOv8, OCR, Multi-Camera Support, Edge AI Processing"

if errorlevel 1 (
    echo.
    echo ERROR: Failed to create repository. This might be because:
    echo 1. Repository name 'Sentrix' already exists
    echo 2. Authentication expired
    echo.
    echo Trying alternative name...
    gh repo create Sentrix-AI-Surveillance --public --description "AI-Powered Real-Time Vehicle Identification & Surveillance System - YOLOv8, OCR, Multi-Camera Support, Edge AI Processing"
    
    if errorlevel 1 (
        echo.
        echo Please try a different repository name or check authentication:
        echo gh auth status
        pause
        exit /b 1
    )
    set REPO_NAME=Sentrix-AI-Surveillance
) else (
    set REPO_NAME=Sentrix
)

echo.
echo Step 2: Initializing Git Repository...
git init

echo.
echo Step 3: Configuring Git...
git config user.name "Sentrix Developer"
git config user.email "developer@Sentrix.ai"

echo.
echo Step 4: Adding all files...
git add .

echo.
echo Step 5: Creating initial commit...
git commit -m "Initial commit - Sentrix AI Vehicle Surveillance System

Features:
- Real-time vehicle detection using YOLOv8
- License plate recognition with multi-engine OCR 
- Vehicle color and make/model classification
- Multi-camera support (USB webcam, RTSP IP cameras)
- Web dashboard with live monitoring and analytics
- Alert system with email notifications
- Multiple database backends (SQLite, MongoDB, DynamoDB)
- Docker deployment ready
- Local-first Edge AI architecture"

echo.
echo Step 6: Getting GitHub username...
for /f "tokens=*" %%i in ('gh api user --jq .login') do set USERNAME=%%i
echo Your GitHub username: %USERNAME%

echo.
echo Step 7: Adding remote repository...
git remote add origin https://github.com/%USERNAME%/%REPO_NAME%.git

echo.
echo Step 8: Pushing to GitHub...
git branch -M main
git push -u origin main

echo.
echo Step 9: Adding topics to repository...
gh repo edit --add-topic ai,computer-vision,surveillance,yolov8,license-plate-recognition,vehicle-detection,python,flask,opencv,edge-ai

echo.
echo ==========================================
echo SUCCESS! Repository uploaded to GitHub
echo ==========================================
echo.
echo Repository URL: https://github.com/%USERNAME%/%REPO_NAME%
echo.
echo Opening repository in browser...
gh repo view --web

echo.
echo Setup complete! Your Sentrix project is now on GitHub.
pause