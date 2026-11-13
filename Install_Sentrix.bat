@echo off
title Sentrix Installer
cd /d "%~dp0"

echo ===================================================================
echo   Sentrix - One-click installer
echo   Installs Python (if needed), all dependencies and a desktop shortcut.
echo   First install downloads 1-4 GB and takes 10-30 minutes.
echo ===================================================================
echo.

:: -ExecutionPolicy Bypass applies to this one PowerShell process only;
:: no system setting is changed.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install.ps1" %*

if %errorlevel% neq 0 (
    echo.
    echo [ERROR] Installation did not finish. See installer\install.log for details.
    pause
    exit /b %errorlevel%
)

echo.
pause
