@echo off
title Email OTP Autofill — Pub/Sub Setup
color 0B
echo.
echo ============================================================
echo   Email OTP Autofill — Pub/Sub Setup ^& Gmail Watch
echo ============================================================
echo.
echo This creates/verifies your Pub/Sub subscription and
echo registers Gmail push notifications.
echo.
echo Make sure you have already run RUN_LOGIN.bat first!
echo.
pause

cd /d "%~dp0.."
call venv\Scripts\activate.bat
python scripts\pubsub_setup.py

echo.
pause
