@echo off
:: Email OTP Autofill — Quick Setup Runner
:: Double-click this file to run the setup wizard
echo.
echo ============================================================
echo   Email OTP Autofill — Setup Wizard
echo ============================================================
echo.
echo This will guide you through connecting your Gmail account.
echo Make sure you have:
echo   - Completed the Google Cloud Console steps (see Phase2 guide)
echo   - Placed oauth_client.json in the config\ folder
echo   - Your GCP Project ID ready
echo.
pause

cd /d "%~dp0.."
call venv\Scripts\activate.bat
python src\core\setup_wizard.py

echo.
pause
