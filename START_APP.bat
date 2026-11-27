@echo off
:: Email OTP Autofill — Silent Background Launcher
:: Launches the app quietly with no terminal window.
:: Look for the purple envelope icon in the bottom-right Windows system tray.

cd /d "%~dp0"

if exist "scripts\launch_silent.vbs" (
    wscript.exe //B //Nologo "%~dp0scripts\launch_silent.vbs"
) else (
    start "" /D "%~dp0" "%~dp0venv\Scripts\pythonw.exe" "%~dp0src\main.py"
)
exit /b 0
