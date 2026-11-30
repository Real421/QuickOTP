"""
QuickOTP — Portable Windows ZIP Builder (PSF Embeddable Python)
===============================================================
Run from project root:
  venv\\Scripts\\python.exe installer/build_portable.py

Builds a standalone portable package at:
  dist/QuickOTP-Portable.zip

Uses the official digitally-signed Windows Embeddable Python runtime from
python.org + a one-click `QuickOTP.bat` launcher so users can extract and
run QuickOTP with zero Python installation and without triggering Smart App
Control blocks on unsigned PyInstaller .exe binaries.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
BUILD_PORTABLE_DIR = PROJECT_ROOT / "build" / "portable"
STAGING_ROOT = BUILD_PORTABLE_DIR / "QuickOTP"
RUNTIME_DIR = STAGING_ROOT / "runtime"
APP_DIR = STAGING_ROOT / "app"
CACHE_DIR = PROJECT_ROOT / "build" / "cache"
DIST_DIR = PROJECT_ROOT / "dist"
OUTPUT_ZIP = DIST_DIR / "QuickOTP-Portable.zip"

# Dev/test-only and unused bloat packages excluded from the portable runtime
_EXCLUDED_TOP_LEVEL = {
    "pip",
    "setuptools",
    "wheel",
    "pkg_resources",
    "pytest",
    "_pytest",
    "pluggy",
    "iniconfig",
    "pyinstaller",
    "PyInstaller",
    "_pyinstaller_hooks_contrib",
    "altgraph",
    "pefile",
    "pywin32_ctypes",  # win32ctypes is used; keep win32ctypes
    "pygments",
    "customtkinter",
    "darkdetect",
    "pythonwin",
    "adodbapi",
    "win32comext",
    "PyWin32.chm",
    "__pycache__",
}


def _ignore_dev_caches(_src: str, names: list[str]) -> set[str]:
    return {n for n in names if n in ("__pycache__", ".pytest_cache") or n.endswith((".pyc", ".pyo"))}


def _ignore_site_bloat(_src: str, names: list[str]) -> set[str]:
    return {
        n for n in names
        if n in ("__pycache__", ".pytest_cache", "tests", "test", "testing", "Demos", "HTML", "docs")
        or n.endswith((".pyc", ".pyo", ".chm", ".pdb"))
    }


def _download_embeddable_python(version: str) -> Path:
    """Download official PSF-signed embeddable Python ZIP if not cached."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"python-{version}-embed-amd64.zip"
    cached_zip = CACHE_DIR / filename
    if cached_zip.exists() and cached_zip.stat().st_size > 1_000_000:
        print(f"Using cached embeddable Python: {cached_zip}")
        return cached_zip

    url = f"https://www.python.org/ftp/python/{version}/{filename}"
    print(f"Downloading official PSF embeddable Python: {url}")
    tmp_zip = cached_zip.with_suffix(".tmp")
    urllib.request.urlretrieve(url, tmp_zip)
    tmp_zip.replace(cached_zip)
    print(f"Downloaded ({cached_zip.stat().st_size / (1024 * 1024):.1f} MB)")
    return cached_zip


def _configure_pth(runtime_dir: Path) -> None:
    """Enable `import site` and add DLLs, site-packages, and app paths."""
    pth_files = list(runtime_dir.glob("python*._pth"))
    if not pth_files:
        raise FileNotFoundError(f"No python*._pth file found in {runtime_dir}")
    pth_file = pth_files[0]
    lines = pth_file.read_text(encoding="utf-8").splitlines()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped == "#import site":
            continue
        new_lines.append(line)

    for extra in ("Lib", "DLLs", r"Lib\site-packages", r"..\app", "import site"):
        if extra not in new_lines:
            new_lines.append(extra)

    pth_file.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    print(f"Configured {pth_file.name}")


def _copy_tkinter(base_prefix: Path, runtime_dir: Path) -> None:
    """Bundle Tkinter stdlib, Tcl/Tk scripts, and _tkinter DLLs into runtime."""
    tk_src = base_prefix / "Lib" / "tkinter"
    tk_dst = runtime_dir / "Lib" / "tkinter"
    if not tk_src.exists():
        raise FileNotFoundError(f"Tkinter stdlib not found at {tk_src}")
    shutil.copytree(tk_src, tk_dst, ignore=_ignore_dev_caches, dirs_exist_ok=True)

    tcl_src = base_prefix / "tcl"
    tcl_dst = runtime_dir / "tcl"
    tcl_dst.mkdir(parents=True, exist_ok=True)
    for sub in ("tcl8.6", "tk8.6", "tcl8"):
        src_sub = tcl_src / sub
        if src_sub.exists():
            shutil.copytree(src_sub, tcl_dst / sub, dirs_exist_ok=True)

    dlls_src = base_prefix / "DLLs"
    dlls_dst = runtime_dir / "DLLs"
    dlls_dst.mkdir(parents=True, exist_ok=True)
    for dll_name in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "zlib1.dll"):
        src_file = dlls_src / dll_name
        if src_file.exists():
            shutil.copy2(src_file, runtime_dir / dll_name)
            shutil.copy2(src_file, dlls_dst / dll_name)
    print("Bundled Tkinter & Tcl/Tk runtime")


def _copy_site_packages(venv_site: Path, runtime_site: Path) -> None:
    """Copy lean runtime dependencies from venv/Lib/site-packages without bloat."""
    if not venv_site.exists():
        raise FileNotFoundError(f"venv site-packages not found at {venv_site}")
    runtime_site.mkdir(parents=True, exist_ok=True)

    for entry in venv_site.iterdir():
        name = entry.name
        lower = name.lower()
        if name in _EXCLUDED_TOP_LEVEL:
            continue
        if any(lower.startswith(prefix) for prefix in (
            "pip-", "setuptools-", "wheel-", "pytest", "pluggy-",
            "iniconfig-", "pyinstaller", "pygments-", "customtkinter-",
        )):
            continue
        if name.endswith((".pyc", ".chm")):
            continue
        dst = runtime_site / name
        if entry.is_dir():
            shutil.copytree(entry, dst, ignore=_ignore_site_bloat, dirs_exist_ok=True)
        else:
            shutil.copy2(entry, dst)

    # Strip ~108 MB of non-Gmail Google Cloud discovery JSONs (keep only gmail.v1.json)
    gdocs = runtime_site / "googleapiclient" / "discovery_cache" / "documents"
    if gdocs.exists():
        removed = 0
        for doc in gdocs.glob("*.json"):
            if doc.name != "gmail.v1.json":
                doc.unlink()
                removed += 1
        print(f"Pruned {removed} unused Google API discovery JSONs")
    print("Bundled lean runtime site-packages")


def _copy_app_files(app_dir: Path) -> None:
    """Copy clean application source, assets, and README (zero personal config/logs)."""
    app_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PROJECT_ROOT / "src", app_dir / "src", ignore=_ignore_dev_caches, dirs_exist_ok=True)
    shutil.copytree(PROJECT_ROOT / "assets", app_dir / "assets", ignore=_ignore_dev_caches, dirs_exist_ok=True)
    icon_src = PROJECT_ROOT / "assets" / "icons" / "app_icon.ico"
    if icon_src.exists():
        shutil.copy2(icon_src, app_dir / "assets" / "app_icon.ico")
    shutil.copy2(PROJECT_ROOT / "README.md", app_dir / "README.md")
    print("Copied clean src/, assets/, and README.md")


def _write_launchers(staging_root: Path) -> None:
    """Create one-click QuickOTP.bat and Create_Desktop_Shortcut.bat with custom-icon .lnk support."""
    quickotp_bat = """@echo off
setlocal
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
set "RUNTIME_DIR=%ROOT_DIR%\\runtime"
set "APP_DIR=%ROOT_DIR%\\app"
set "ICON_PATH=%APP_DIR%\\assets\\app_icon.ico"
set "TCL_LIBRARY=%RUNTIME_DIR%\\tcl\\tcl8.6"
set "TK_LIBRARY=%RUNTIME_DIR%\\tcl\\tk8.6"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH=%APP_DIR%"

if not exist "%RUNTIME_DIR%\\pythonw.exe" (
    echo ERROR: QuickOTP runtime not found at "%RUNTIME_DIR%"
    pause
    exit /b 1
)

start "" /D "%APP_DIR%" "%RUNTIME_DIR%\\pythonw.exe" "%APP_DIR%\\src\\main.py" %*

if not exist "%ROOT_DIR%\\QuickOTP.lnk" (
    powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command ^
      "$Wsh = New-Object -ComObject WScript.Shell; " ^
      "$Desktop = [Environment]::GetFolderPath('Desktop'); " ^
      "foreach ($dest in @((Join-Path '%ROOT_DIR%' 'QuickOTP.lnk'), (Join-Path $Desktop 'QuickOTP.lnk'))) { " ^
      "  $s = $Wsh.CreateShortcut($dest); " ^
      "  $s.TargetPath = '%ROOT_DIR%\\QuickOTP.bat'; " ^
      "  $s.WorkingDirectory = '%ROOT_DIR%'; " ^
      "  $s.IconLocation = '%ICON_PATH%,0'; " ^
      "  $s.WindowStyle = 7; " ^
      "  $s.Description = 'QuickOTP - Instant Email OTP Autofill'; " ^
      "  $s.Save(); " ^
      "}" >nul 2>&1
)
exit /b 0
"""
    (staging_root / "QuickOTP.bat").write_text(quickotp_bat, encoding="utf-8")

    shortcut_bat = """@echo off
setlocal
set "ROOT_DIR=%~dp0"
if "%ROOT_DIR:~-1%"=="\\" set "ROOT_DIR=%ROOT_DIR:~0,-1%"
set "TARGET=%ROOT_DIR%\\QuickOTP.bat"
set "ICON=%ROOT_DIR%\\app\\assets\\app_icon.ico"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$Wsh = New-Object -ComObject WScript.Shell; " ^
  "$Desktop = [Environment]::GetFolderPath('Desktop'); " ^
  "foreach ($dest in @((Join-Path '%ROOT_DIR%' 'QuickOTP.lnk'), (Join-Path $Desktop 'QuickOTP.lnk'))) { " ^
  "  $s = $Wsh.CreateShortcut($dest); " ^
  "  $s.TargetPath = '%TARGET%'; " ^
  "  $s.WorkingDirectory = '%ROOT_DIR%'; " ^
  "  $s.IconLocation = '%ICON%,0'; " ^
  "  $s.WindowStyle = 7; " ^
  "  $s.Description = 'QuickOTP - Instant Email OTP Autofill'; " ^
  "  $s.Save(); " ^
  "}"

if %ERRORLEVEL% EQU 0 (
    echo QuickOTP local and Desktop shortcuts created with QuickOTP icon!
) else (
    echo Failed to create shortcuts.
)
pause
"""
    (staging_root / "Create_Desktop_Shortcut.bat").write_text(shortcut_bat, encoding="utf-8")
    print("Created QuickOTP.bat and Create_Desktop_Shortcut.bat")


def _verify_portable_imports(runtime_dir: Path, app_dir: Path) -> None:
    """Verify the staged embeddable runtime can import all critical modules cleanly."""
    env = os.environ.copy()
    env["TCL_LIBRARY"] = str(runtime_dir / "tcl" / "tcl8.6")
    env["TK_LIBRARY"] = str(runtime_dir / "tcl" / "tk8.6")
    env["PYTHONNOUSERSITE"] = "1"
    env["PYTHONPATH"] = str(app_dir)

    probe = (
        "import tkinter, certifi, keyring.backends.Windows, pystray._win32, "
        "PIL.ImageTk, win32ctypes.pywin32, src.core.imap_listener, "
        "src.core.listener_coordinator, src.ui.connect_dialog, src.ui.dashboard, src.ui.branding; "
        "print('PORTABLE_IMPORTS_OK')"
    )
    res = subprocess.run(
        [str(runtime_dir / "python.exe"), "-c", probe],
        cwd=app_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0 or "PORTABLE_IMPORTS_OK" not in res.stdout:
        print("STDOUT:", res.stdout)
        print("STDERR:", res.stderr)
        raise RuntimeError("Portable runtime import verification failed")
    print("Verified portable runtime imports: PORTABLE_IMPORTS_OK")


def _package_zip(staging_root: Path, output_zip: Path) -> None:
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    if output_zip.exists():
        output_zip.unlink()

    parent_dir = staging_root.parent
    with zipfile.ZipFile(output_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(staging_root.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(parent_dir))

    size_mb = output_zip.stat().st_size / (1024 * 1024)
    print(f"Created portable archive: {output_zip} ({size_mb:.1f} MB)")


def main() -> None:
    print("=" * 60)
    print("QuickOTP — Portable Windows ZIP Builder")
    print("=" * 60)

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    base_prefix = Path(sys.base_prefix)
    venv_site = PROJECT_ROOT / "venv" / "Lib" / "site-packages"

    if STAGING_ROOT.exists():
        print(f"Cleaning staging folder: {STAGING_ROOT}")
        shutil.rmtree(STAGING_ROOT)
    STAGING_ROOT.mkdir(parents=True, exist_ok=True)

    embed_zip = _download_embeddable_python(py_ver)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(embed_zip, "r") as zf:
        zf.extractall(RUNTIME_DIR)

    _configure_pth(RUNTIME_DIR)
    _copy_tkinter(base_prefix, RUNTIME_DIR)
    _copy_site_packages(venv_site, RUNTIME_DIR / "Lib" / "site-packages")
    _copy_app_files(APP_DIR)
    _write_launchers(STAGING_ROOT)
    _verify_portable_imports(RUNTIME_DIR, APP_DIR)
    _package_zip(STAGING_ROOT, OUTPUT_ZIP)
    print("Portable build complete!")


if __name__ == "__main__":
    main()
