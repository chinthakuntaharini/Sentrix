@echo off
setlocal enabledelayedexpansion
title Sentrix AI Surveillance System
cd /d "%~dp0"

echo ===================================================================
echo   Starting Sentrix v2.0 - AI Vehicle & Number Plate Detection
echo ===================================================================
echo.

:: Detect Python executable
set "PYTHON_EXE="

if exist "venv\Scripts\python.exe" (
    set "PYTHON_EXE=venv\Scripts\python.exe"
) else if exist ".venv\Scripts\python.exe" (
    set "PYTHON_EXE=.venv\Scripts\python.exe"
) else if exist "C:\Python313\python.exe" (
    set "PYTHON_EXE=C:\Python313\python.exe"
) else (
    where python >nul 2>nul
    if !errorlevel! equ 0 (
        set "PYTHON_EXE=python"
    )
)

if "%PYTHON_EXE%"=="" (
    echo [ERROR] Python was not found on your system!
    echo Please install Python 3.10+ or make sure it is added to your PATH.
    pause
    exit /b 1
)

echo [INFO] Using Python: %PYTHON_EXE%
echo [INFO] Launching Sentrix application...
echo.

"%PYTHON_EXE%" main.py

if %errorlevel% neq 0 (
    echo.
    echo [WARNING] Sentrix closed with error code %errorlevel%.
    pause
)
