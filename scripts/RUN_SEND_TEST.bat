@echo off
title Email OTP Autofill — Send Test OTP Email
color 0D
echo.
echo ============================================================
echo   Email OTP Autofill — Send Live Test OTP
echo ============================================================
echo.
echo This sends a real OTP email to yourself to test the app.
echo.
echo BEFORE RUNNING: Make sure START_APP.bat is already running
echo (look for the purple envelope icon in your taskbar tray)
echo.
pause

cd /d "%~dp0.."
call venv\Scripts\activate.bat
python scripts\send_test_otp_email.py
echo.
pause
