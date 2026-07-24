@echo off
REM VeeSee Test Script for Windows

echo VeeSee Test Runner
echo ==================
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

REM Run tests
echo [INFO] Running VeeSee tests...
python run_tests.py