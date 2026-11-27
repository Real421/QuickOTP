@echo off
title QuickOTP — Create Desktop Shortcut
color 0B

cd /d "%~dp0.."

echo.
echo ============================================================
echo   QuickOTP — Create Desktop Shortcut
echo ============================================================
echo.

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_desktop_shortcut.ps1"

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ERROR: Could not create the Desktop shortcut.
    echo.
    pause
    exit /b 1
)

echo.
echo Done! Double-click "QuickOTP" on your Desktop to launch silently
echo (or bring up the Dashboard if QuickOTP is already running).
echo.
pause
