# Creates a "QuickOTP" shortcut on the Windows Desktop pointing to START_APP.bat
# Uses the custom Charcoal + Teal Shield icon and launches silently.

$ErrorActionPreference = "Stop"

$scriptsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $scriptsDir
$target = Join-Path $root "START_APP.bat"
$icon = Join-Path $root "assets\icons\app_icon.ico"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "QuickOTP.lnk"

if (-not (Test-Path $target)) {
    throw "Launcher not found: $target"
}

if (-not (Test-Path $icon)) {
    $venvPython = Join-Path $root "venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        Push-Location $root
        try {
            & $venvPython -c "import sys; sys.path.insert(0, '.'); from src.ui.branding import generate_icon_assets; generate_icon_assets()"
        } finally {
            Pop-Location
        }
    }
}

$shell = New-Object -ComObject WScript.Shell
$sc = $shell.CreateShortcut($lnkPath)
$sc.TargetPath = $target
$sc.WorkingDirectory = $root
if (Test-Path $icon) {
    $sc.IconLocation = "$icon,0"
}
# 7 = Minimized (prevents any terminal flash before launch_silent.vbs takes over)
$sc.WindowStyle = 7
$sc.Description = "QuickOTP - Instant Gmail OTP Autofill"
$sc.Save()

Write-Host "Shortcut created: $lnkPath"
