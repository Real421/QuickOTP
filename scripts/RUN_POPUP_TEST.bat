@echo off
title Email OTP Autofill — Popup Smoke Test
color 0E
echo.
echo ============================================================
echo   Email OTP Autofill — Floating Popup Test
echo ============================================================
echo.
echo A test OTP popup will appear in the BOTTOM-RIGHT corner.
echo.
echo Test:
echo   - See the masked code (round dots)
echo   - Click "Show" to reveal: 482910
echo   - Click "Copy" to copy the code
echo   - Watch the 30-second countdown
echo   - Try dragging the popup to move it
echo.
cd /d "%~dp0.."
call venv\Scripts\activate.bat
python scripts\test_popup_live.py
echo.
pause
