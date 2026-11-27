@echo off
title Email OTP Autofill — Gmail Login
color 0A
echo.
echo ============================================================
echo   Email OTP Autofill — Gmail Sign-In
echo ============================================================
echo.
echo This window will open your browser for Google sign-in.
echo.
echo IMPORTANT — When you see the Google warning screen:
echo   1. Click "Advanced" (small link at the bottom)
echo   2. Click "Go to Email OTP Autofill (unsafe)"
echo   3. Click "Continue"
echo.
echo After signing in, return to this window.
echo.
pause

cd /d "%~dp0"
call venv\Scripts\activate.bat
python scripts\gmail_login.py

echo.
pause
