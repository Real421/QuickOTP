"""
QuickOTP — PyInstaller Standalone Build Script
===============================================
Run from project root:  venv\\Scripts\\python.exe installer/build.py

Produces a standalone Windows executable at:
  dist/QuickOTP.exe

Bundles:
  - Decentralized IMAP IDLE listener + ConnectDialog + DualModeListener
  - Optional Google Cloud OAuth + Pub/Sub modules
  - certifi CA bundle for TLS/IMAP connections
  - Custom Charcoal + Teal Shield icon & PNG assets (assets/)
  - Zero user secrets/configs (never bundles oauth_client.json or app_settings.json)
"""

import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"
VENV_PYTHON = PROJECT_ROOT / "venv" / "Scripts" / "python.exe"
ICON_FILE = PROJECT_ROOT / "assets" / "icons" / "app_icon.ico"

PYINSTALLER_ARGS = [
    str(VENV_PYTHON), "-m", "PyInstaller",
    "--name=QuickOTP",
    "--windowed",                           # No console window
    "--onefile",                            # Single portable QuickOTP.exe
    "--clean",
    "--noconfirm",
    f"--distpath={DIST_DIR}",
    f"--workpath={BUILD_DIR}",
    f"--specpath={BUILD_DIR}",
    # Icon
    f"--icon={ICON_FILE}",
    # Hidden imports that PyInstaller may miss
    "--hidden-import=certifi",
    "--hidden-import=src.core.imap_listener",
    "--hidden-import=src.core.listener_coordinator",
    "--hidden-import=src.ui.connect_dialog",
    "--hidden-import=src.ui.branding",
    "--hidden-import=google.auth",
    "--hidden-import=google.auth.transport.requests",
    "--hidden-import=google_auth_oauthlib.flow",
    "--hidden-import=googleapiclient.discovery",
    "--hidden-import=google.cloud.pubsub_v1",
    "--hidden-import=keyring.backends.Windows",
    "--hidden-import=win32ctypes.pywin32",
    "--hidden-import=win32ctypes.core.cffi",
    "--hidden-import=pystray._win32",
    "--hidden-import=PIL._tkinter_finder",
    "--hidden-import=comtypes.gen",
    # SSL certificates & visual assets (never bundle user config/secrets)
    "--collect-data=certifi",
    f"--add-data={PROJECT_ROOT / 'assets'};assets",
    # Main entry point
    str(PROJECT_ROOT / "src" / "main.py"),
]


def main() -> None:
    print("=" * 60)
    print("QuickOTP — PyInstaller Standalone Build")
    print("=" * 60)

    for d in (DIST_DIR, BUILD_DIR):
        if d.exists():
            print(f"Cleaning: {d}")
            shutil.rmtree(d)

    if not VENV_PYTHON.exists():
        print(f"ERROR: venv Python not found at {VENV_PYTHON}")
        print("Run: python -m venv venv && venv\\Scripts\\pip install -r requirements.txt")
        sys.exit(1)

    if not ICON_FILE.exists():
        print(f"ERROR: App icon not found at {ICON_FILE}")
        sys.exit(1)

    print("\nRunning PyInstaller...")
    result = subprocess.run(PYINSTALLER_ARGS, cwd=PROJECT_ROOT)
    if result.returncode != 0:
        print("ERROR: PyInstaller build failed")
        sys.exit(1)

    exe_path = DIST_DIR / "QuickOTP.exe"
    if not exe_path.exists():
        print(f"ERROR: Expected executable not found at {exe_path}")
        sys.exit(1)

    size_mb = exe_path.stat().st_size / (1024 * 1024)
    print(f"\nPyInstaller build complete: {exe_path} ({size_mb:.1f} MB)")

    # Optional: compile Inno Setup installer if installed
    inno_compiler = Path(r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe")
    iss_file = PROJECT_ROOT / "installer" / "setup.iss"

    if inno_compiler.exists() and iss_file.exists():
        print("\nCompiling Inno Setup installer...")
        result = subprocess.run([str(inno_compiler), str(iss_file)], cwd=PROJECT_ROOT)
        if result.returncode == 0:
            output_exe = PROJECT_ROOT / "installer" / "output" / "QuickOTP_Setup_v1.0.0.exe"
            print(f"Installer created: {output_exe}")
        else:
            print("WARNING: Inno Setup compilation failed — standalone QuickOTP.exe is still ready")
    else:
        print("\nINFO: Inno Setup not found — standalone QuickOTP.exe is ready in dist/")


if __name__ == "__main__":
    main()
