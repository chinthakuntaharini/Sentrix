@echo off
REM Sentrix Installation Script for Windows
REM AI-Powered Vehicle Identification & Surveillance System

echo ==========================================
echo Sentrix Installation Script for Windows
echo AI-Powered Vehicle Surveillance System
echo ==========================================
echo.

REM Check if Python is installed
python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python is not installed or not in PATH
    echo Please install Python 3.8 or higher from https://python.org
    pause
    exit /b 1
) else (
    echo [INFO] Python found
)

REM Check if pip is installed
pip --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] pip is not installed
    echo Please ensure pip is installed with Python
    pause
    exit /b 1
) else (
    echo [INFO] pip found
)

echo.
echo [STEP] Creating virtual environment...
if not exist "venv" (
    python -m venv venv
    echo [INFO] Virtual environment created
) else (
    echo [INFO] Virtual environment already exists
)

echo.
echo [STEP] Activating virtual environment...
call venv\Scripts\activate.bat

echo.
echo [STEP] Upgrading pip...
pip install --upgrade pip

echo.
echo [STEP] Installing Python dependencies...
pip install -r requirements.txt

echo.
echo [STEP] Creating directory structure...
if not exist "data" mkdir data
if not exist "models" mkdir models
if not exist "logs" mkdir logs
if not exist "backup" mkdir backup
if not exist "dashboard\static\uploads" mkdir dashboard\static\uploads

echo.
echo [STEP] Setting up configuration...
if not exist ".env" (
    copy ".env.example" ".env"
    echo [INFO] .env file created from template
    echo [WARNING] Please edit .env file with your configuration
) else (
    echo [INFO] .env file already exists
)

echo.
echo [STEP] Downloading AI models...
python -c "from ultralytics import YOLO; import os; os.makedirs('models', exist_ok=True); model = YOLO('yolov8n.pt'); model.save('models/yolov8n.pt'); print('YOLOv8 model downloaded successfully')"

echo.
echo [STEP] Running basic tests...
python -c "import cv2, torch, ultralytics, easyocr, flask; print('All basic imports successful!')"

if errorlevel 1 (
    echo [ERROR] Basic tests failed
    pause
    exit /b 1
)

echo.
echo ==========================================
echo Sentrix Installation Summary
echo ==========================================
echo.
echo [INFO] ✓ Virtual environment created
echo [INFO] ✓ Python packages installed
echo [INFO] ✓ AI models downloaded
echo [INFO] ✓ Directory structure created
echo [INFO] ✓ Basic tests passed
echo.
echo Next steps:
echo 1. Edit .env file with your configuration
echo 2. Run comprehensive tests: python run_tests.py
echo 3. Start Sentrix: python app.py
echo 4. Open browser to: http://localhost:5000
echo.
echo [INFO] Installation completed successfully!
echo [WARNING] Please ensure you have a camera connected before starting the system.
echo.
pause