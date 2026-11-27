"""
Email OTP Autofill — PyInstaller build script
=============================================
Run from project root:  python installer/build.py

This script:
  1. Cleans previous build artifacts
  2. Runs PyInstaller to bundle the app + all dependencies
  3. Copies required assets into the dist folder
  4. Optionally compiles the Inno Setup installer (requires Inno Setup installed)
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"
VENV_PYTHON = PROJECT_ROOT / "venv" / "Scripts" / "python.exe"

PYINSTALLER_ARGS = [
    str(VENV_PYTHON), "-m", "PyInstaller",
    "--name=EmailOTPAutofill",
    "--windowed",                           # No console window
    "--onedir",                             # Folder (faster startup than onefile)
    "--clean",
    "--noconfirm",
    f"--distpath={DIST_DIR}",
    f"--workpath={BUILD_DIR}",
    # Icons
    f"--icon={PROJECT_ROOT / 'assets' / 'icons' / 'app_icon.ico'}",
    # Hidden imports that PyInstaller may miss
    "--hidden-import=google.auth",
    "--hidden-import=google.auth.transport.requests",
    "--hidden-import=google_auth_oauthlib.flow",
    "--hidden-import=googleapiclient.discovery",
    "--hidden-import=google.cloud.pubsub_v1",
    "--hidden-import=keyring.backends.Windows",
    "--hidden-import=pystray._win32",
    "--hidden-import=PIL._tkinter_finder",
    "--hidden-import=comtypes.gen",
    # Data files to include
    f"--add-data={PROJECT_ROOT / 'assets'};assets",
    f"--add-data={PROJECT_ROOT / 'config' / 'app_settings.json'};config",
    # Main entry point
    str(PROJECT_ROOT / "src" / "main.py"),
]


def main():
    print("=" * 60)
    print("Email OTP Autofill — PyInstaller Build")
    print("=" * 60)

    # Clean old artifacts
    for d in (DIST_DIR, BUILD_DIR):
        if d.exists():
            print(f"Cleaning: {d}")
            shutil.rmtree(d)

    # Verify venv python exists
    if not VENV_PYTHON.exists():
        print(f"ERROR: venv Python not found at {VENV_PYTHON}")
        print("Run: python -m venv venv && venv\\Scripts\\pip install -r requirements.txt")
        sys.exit(1)

    # Run PyInstaller
    print("\nRunning PyInstaller...")
    result = subprocess.run(PYINSTALLER_ARGS, cwd=PROJECT_ROOT)
    if result.returncode != 0:
        print("ERROR: PyInstaller build failed")
        sys.exit(1)

    print("\n✅ PyInstaller build complete!")
    print(f"   Output: {DIST_DIR / 'EmailOTPAutofill'}")

    # Try to compile Inno Setup installer
    inno_compiler = Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")
    iss_file = PROJECT_ROOT / "installer" / "setup.iss"

    if inno_compiler.exists() and iss_file.exists():
        print("\nCompiling Inno Setup installer...")
        result = subprocess.run([str(inno_compiler), str(iss_file)])
        if result.returncode == 0:
            output_exe = PROJECT_ROOT / "installer" / "output" / "EmailOTPAutofill_Setup_v1.0.0.exe"
            print(f"✅ Installer created: {output_exe}")
        else:
            print("WARNING: Inno Setup compilation failed — installer not created")
    else:
        print("\nINFO: Inno Setup not found — skipping installer compilation")
        print("      Install from: https://jrsoftware.org/isdl.php")
        print(f"      Then run: ISCC.exe {iss_file}")


if __name__ == "__main__":
    main()
