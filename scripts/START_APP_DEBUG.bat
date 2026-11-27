@echo off
title Email OTP Autofill — Debug Console Mode
color 0A
echo.
echo ============================================================
echo   Email OTP Autofill — Debug Console Mode
echo ============================================================
echo.
echo Running with visible console output for troubleshooting.
echo For normal silent background use, double-click START_APP.bat in the main folder.
echo.
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python src\main.py
pause
