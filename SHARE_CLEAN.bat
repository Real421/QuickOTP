@echo off
setlocal EnableExtensions
title Email OTP Autofill — Safe Share & Clean Tool
color 0B

cd /d "%~dp0"

:MENU
cls
echo.
echo ============================================================
echo   Email OTP Autofill — Safe Share ^& Clean Tool
echo ============================================================
echo.
echo   Your Gmail sign-in token is stored safely inside Windows
echo   Credential Manager (never inside this project folder).
echo   However, your folder may still contain:
echo     - logs\app.log            (activity logs)
echo     - config\oauth_client.json (your Google Cloud client file)
echo     - config\app_settings.json (your Gmail address ^& Project ID)
echo     - venv\                    (large Python environment folder)
echo.
echo   Choose what you want to do:
echo.
echo   [1] Create a CLEAN ZIP to share (RECOMMENDED)
echo       - Builds "Email_OTP_Autofill_Clean.zip" in this folder
echo       - Excludes your config secrets, logs, caches, and venv\
echo       - Keeps your own working app 100%% untouched!
echo.
echo   [2] Clean logs ^& temporary files in this folder
echo       - Deletes logs\*.log, __pycache__, .pytest_cache, temp scripts
echo       - Keeps your Gmail settings so your app still works
echo.
echo   [3] Full factory reset of this folder (before giving away PC/folder)
echo       - Cleans logs + deletes config\oauth_client.json,
echo         config\app_settings.json, and signs out Gmail token
echo.
echo   [4] Exit
echo.
set /p CHOICE="Enter 1, 2, 3, or 4: "

if "%CHOICE%"=="1" goto EXPORT_CLEAN
if "%CHOICE%"=="2" goto CLEAN_LOGS
if "%CHOICE%"=="3" goto FULL_RESET
if "%CHOICE%"=="4" exit /b 0
goto MENU

:EXPORT_CLEAN
echo.
echo Creating clean shareable copy and ZIP...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = (Get-Location).Path;" ^
  "$stage = Join-Path $root 'share_export\Email OTP Autofill';" ^
  "$zip = Join-Path $root 'Email_OTP_Autofill_Clean.zip';" ^
  "if (Test-Path (Join-Path $root 'share_export')) { Remove-Item (Join-Path $root 'share_export') -Recurse -Force };" ^
  "if (Test-Path $zip) { Remove-Item $zip -Force };" ^
  "New-Item -ItemType Directory -Path $stage -Force | Out-Null;" ^
  "$excludeDirs = @('venv','env','.venv','logs','__pycache__','.pytest_cache','build','dist','share_export','.git');" ^
  "$excludeFiles = @('oauth_client.json','app_settings.json','credentials.json','token.json','verify_live.py','fix_sub_deadline.py','Email_OTP_Autofill_Clean.zip');" ^
  "Get-ChildItem -Path $root -Force | Where-Object { $excludeDirs -notcontains $_.Name -and $excludeFiles -notcontains $_.Name } | ForEach-Object {" ^
  "  $dest = Join-Path $stage $_.Name;" ^
  "  if ($_.PSIsContainer) {" ^
  "    Copy-Item $_.FullName $dest -Recurse -Force;" ^
  "    Get-ChildItem $dest -Recurse -Directory -Force | Where-Object { $excludeDirs -contains $_.Name } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue;" ^
  "    Get-ChildItem $dest -Recurse -File -Force | Where-Object { $excludeFiles -contains $_.Name -or $_.Extension -eq '.log' -or $_.Extension -eq '.pyc' } | Remove-Item -Force -ErrorAction SilentlyContinue;" ^
  "  } else {" ^
  "    Copy-Item $_.FullName $dest -Force;" ^
  "  }" ^
  "};" ^
  "New-Item -ItemType Directory -Path (Join-Path $stage 'config') -Force | Out-Null;" ^
  "New-Item -ItemType Directory -Path (Join-Path $stage 'logs') -Force | Out-Null;" ^
  "Add-Type -AssemblyName System.IO.Compression.FileSystem;" ^
  "[System.IO.Compression.ZipFile]::CreateFromDirectory((Join-Path $root 'share_export'), $zip, [System.IO.Compression.CompressionLevel]::Optimal, $false);" ^
  "Remove-Item (Join-Path $root 'share_export') -Recurse -Force;" ^
  "Write-Host 'SUCCESS: Created ' $zip"
echo.
echo Done! You can safely share "Email_OTP_Autofill_Clean.zip".
echo Your own active Gmail setup in this folder was NOT modified.
echo.
pause
goto MENU

:CLEAN_LOGS
echo.
echo Cleaning logs, caches, and temporary test scripts...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = (Get-Location).Path;" ^
  "Get-ChildItem (Join-Path $root 'logs') -Filter '*.log*' -ErrorAction SilentlyContinue | Remove-Item -Force;" ^
  "Get-ChildItem $root -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force;" ^
  "if (Test-Path (Join-Path $root '.pytest_cache')) { Remove-Item (Join-Path $root '.pytest_cache') -Recurse -Force };" ^
  "foreach ($f in @('verify_live.py','fix_sub_deadline.py')) { $p = Join-Path $root $f; if (Test-Path $p) { Remove-Item $p -Force } };" ^
  "Write-Host 'Logs and temporary files cleaned.'"
echo.
pause
goto MENU

:FULL_RESET
echo.
echo WARNING: This will remove your Gmail settings, oauth_client.json,
echo logs, and sign out your stored Windows Credential Manager token!
set /p CONFIRM="Type YES to confirm: "
if /I not "%CONFIRM%"=="YES" goto MENU

if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -c "import sys; sys.path.insert(0, '.'); from src.security.credential_manager import delete_token; delete_token()" 2>nul
)
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$root = (Get-Location).Path;" ^
  "Get-ChildItem (Join-Path $root 'logs') -Filter '*.log*' -ErrorAction SilentlyContinue | Remove-Item -Force;" ^
  "Get-ChildItem $root -Recurse -Directory -Filter '__pycache__' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force;" ^
  "foreach ($f in @('config\oauth_client.json','config\app_settings.json','verify_live.py','fix_sub_deadline.py')) { $p = Join-Path $root $f; if (Test-Path $p) { Remove-Item $p -Force } };" ^
  "Write-Host 'Folder reset to clean state.'"
echo.
pause
goto MENU
