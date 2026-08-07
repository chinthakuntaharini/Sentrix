@echo off
REM Sentrix Start Script for Windows

echo Starting Sentrix - AI Vehicle Surveillance System...
echo.

REM Check if virtual environment exists
if not exist "venv\Scripts\activate.bat" (
    echo [ERROR] Virtual environment not found!
    echo Please run install.bat first.
    pause
    exit /b 1
)

REM Activate virtual environment
echo [INFO] Activating virtual environment...
call venv\Scripts\activate.bat

REM Check if .env exists
if not exist ".env" (
    echo [WARNING] .env file not found. Using defaults.
    echo Consider copying .env.example to .env and configuring it.
)

REM Start the application
echo [INFO] Starting Sentrix application...
echo [INFO] Web interface will be available at: http://localhost:5000
echo [INFO] Press Ctrl+C to stop the application
echo.

python app.py