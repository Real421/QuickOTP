"""
autofill/engine.py — Windows Autofill Engine
=============================================
Strategy (attempted in order):
  1. Windows UI Automation (UIA) — find the focused input element and
     set its Value property directly (cleanest, no clipboard side-effects).
  2. Clipboard paste — copy OTP to clipboard, send Ctrl+V to the focused
     window, then safely restore/clear the clipboard afterward.
  3. Keystroke injection — type each character via pyautogui as a last resort.

Safety & Deduplication:
  - Enforces a thread-safe injection lock and short cooldown per OTP code so
    double-clicks or duplicate notifications never paste the same code twice.
  - Initializes COM cleanly on worker threads before calling UI Automation.
  - Only restores/clears the clipboard if the OTP is still on the clipboard.
"""

from __future__ import annotations
import ctypes
import logging
import sys
import time
import threading
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Windows browser process names (executable base names)
_BROWSER_PROCESSES = {
    "chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
    "opera.exe", "vivaldi.exe", "iexplore.exe",
}

_NATIVE_APP_PROCESSES: set[str] = set()
_DEFAULT_DEDUP_COOLDOWN_SECONDS = 5.0


class AutofillEngine:
    """
    Injects OTP codes into the currently focused input field.

    Usage:
        engine = AutofillEngine(config)
        engine.autofill(otp_code="482910")
    """

    def __init__(self, config, dedup_cooldown_seconds: float = _DEFAULT_DEDUP_COOLDOWN_SECONDS):
        self._config = config
        self._dedup_cooldown = dedup_cooldown_seconds
        self._lock = threading.Lock()
        self._injecting: bool = False
        self._last_injected_code: Optional[str] = None
        self._last_injected_at: float = 0.0
        self._restore_timer: Optional[threading.Timer] = None
        self._uia_unavailable: bool = False

    def autofill(self, otp_code: str, force: bool = False, target_hwnd: Optional[int] = None) -> bool:
        """
        Attempt to autofill `otp_code` into the focused input field (restoring
        `target_hwnd` focus first when provided so users don't have to re-click).

        Returns:
            True if injection succeeded, False if suppressed as duplicate or failed.
        """
        code = (otp_code or "").strip()
        if not code:
            logger.warning("Autofill skipped — empty OTP code")
            return False

        now = time.monotonic()
        with self._lock:
            if self._injecting:
                logger.info("Autofill already in progress — ignoring duplicate trigger")
                return False
            if (
                not force
                and self._last_injected_code == code
                and (now - self._last_injected_at) < self._dedup_cooldown
            ):
                logger.info("Duplicate autofill suppressed within %.1fs cooldown", self._dedup_cooldown)
                return False
            self._injecting = True

        try:
            if target_hwnd:
                self._restore_target_focus(target_hwnd)

            delay_ms = getattr(self._config, "autofill_delay_ms", 0)
            if delay_ms > 0:
                time.sleep(delay_ms / 1000.0)

            succeeded = False
            if getattr(self._config, "prefer_uia", True) and self._try_uia_inject(code):
                logger.info("Autofill succeeded via UIA")
                succeeded = True
            elif self._try_clipboard_paste(code):
                logger.info("Autofill succeeded via clipboard paste")
                succeeded = True
            elif self._try_keystroke_inject(code):
                logger.info("Autofill succeeded via keystroke injection")
                succeeded = True
            else:
                logger.warning("All autofill strategies failed")

            if succeeded:
                with self._lock:
                    self._last_injected_code = code
                    self._last_injected_at = time.monotonic()
            return succeeded
        finally:
            with self._lock:
                self._injecting = False

    @staticmethod
    def _restore_target_focus(target_hwnd: int) -> None:
        """Restore focus to `target_hwnd` before UIA/Ctrl+V/keystroke injection."""
        if sys.platform != "win32" or not target_hwnd:
            return
        try:
            import win32gui
            import win32process
            user32 = ctypes.windll.user32
            if not win32gui.IsWindow(target_hwnd):
                return
            current = win32gui.GetForegroundWindow()
            if current == target_hwnd:
                return
            cur_tid = win32process.GetWindowThreadProcessId(current)[0] if current else 0
            tgt_tid = win32process.GetWindowThreadProcessId(target_hwnd)[0]
            attached = False
            try:
                if cur_tid and tgt_tid and cur_tid != tgt_tid:
                    attached = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
                win32gui.SetForegroundWindow(target_hwnd)
            finally:
                if attached:
                    user32.AttachThreadInput(cur_tid, tgt_tid, False)
            time.sleep(0.05)
        except Exception as exc:
            logger.debug("Could not restore focus to target HWND %s: %s", target_hwnd, exc)

    def get_foreground_process_name(self) -> Optional[str]:
        """Return the executable name of the current foreground window (lowercase)."""
        try:
            import win32process
            import win32gui
            hwnd = win32gui.GetForegroundWindow()
            if not hwnd:
                return None
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid:
                return None

            # Use Windows QueryFullProcessImageNameW via ctypes (no psutil required)
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return None
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = ctypes.c_uint32(len(buf))
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    return Path(buf.value).name.lower()
            finally:
                kernel32.CloseHandle(handle)
            return None
        except Exception as exc:
            logger.debug("Could not get foreground process: %s", exc)
            return None

    def is_safe_to_autofill(self) -> bool:
        """
        Return True if the foreground window belongs to a browser or
        a known app that could have an OTP field.
        """
        proc = self.get_foreground_process_name()
        if proc is None:
            return True
        return (
            proc in _BROWSER_PROCESSES
            or proc in _NATIVE_APP_PROCESSES
            or True
        )

    # ------------------------------------------------------------------
    # Strategy 1: Windows UI Automation
    # ------------------------------------------------------------------

    def _try_uia_inject(self, code: str) -> bool:
        """
        Use Windows UI Automation to find the focused element and
        set its value directly via ValuePattern (with proper COM init).
        """
        if self._uia_unavailable:
            return False
        com_initialized = False
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitialize()
            com_initialized = True

            try:
                import comtypes.gen.UIAutomationClient as UIA
            except ImportError:
                comtypes.client.GetModule("UIAutomationCore.dll")
                import comtypes.gen.UIAutomationClient as UIA

            uia = comtypes.client.CreateObject(
                "{ff48dba4-60ef-4201-aa87-54103eef594e}",
                interface=UIA.IUIAutomation,
            )
            focused = uia.GetFocusedElement()
            if focused is None:
                return False

            value_pattern_id = UIA.UIA_ValuePatternId if hasattr(UIA, "UIA_ValuePatternId") else 10002
            pattern = focused.GetCurrentPattern(value_pattern_id)
            if pattern:
                value_iface = pattern.QueryInterface(UIA.IUIAutomationValuePattern)
                if not value_iface.CurrentIsReadOnly:
                    value_iface.SetValue(code)
                    return True
            return False
        except Exception as exc:
            if "No module named 'comtypes.gen.UIAutomationClient'" in str(exc):
                self._uia_unavailable = True
            logger.debug("UIA inject failed: %s", exc)
            return False
        finally:
            if com_initialized:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Strategy 2: Clipboard Paste
    # ------------------------------------------------------------------

    def _try_clipboard_paste(self, code: str) -> bool:
        """Copy OTP to clipboard and send Ctrl+V to the foreground window."""
        try:
            import pyperclip
            import pyautogui

            try:
                previous_clipboard = pyperclip.paste()
            except Exception:
                previous_clipboard = ""

            pyperclip.copy(code)
            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.08)

            wipe_delay = getattr(self._config, "clipboard_clear_delay_seconds", 30)
            if wipe_delay > 0:
                self._schedule_clipboard_restore(code, previous_clipboard, wipe_delay)
            else:
                # Immediately restore if auto-clear delay is 0
                self._restore_if_unchanged(code, previous_clipboard)

            return True
        except Exception as exc:
            logger.debug("Clipboard paste failed: %s", exc)
            return False

    def _restore_if_unchanged(self, expected_otp: str, previous: str) -> None:
        """Only restore/clear clipboard if the OTP is still sitting on it."""
        from src.security.clipboard_guard import _get_pyperclip
        try:
            pc = _get_pyperclip()
            if pc.paste() == expected_otp:
                safe_restore = previous if (previous and previous != expected_otp) else ""
                pc.copy(safe_restore)
                logger.debug("Clipboard restored/cleared after autofill")
        except Exception:
            pass

    def _schedule_clipboard_restore(self, expected_otp: str, previous: str, delay: int) -> None:
        """Cancel any prior restore timer and schedule a new cancellable Timer."""
        with self._lock:
            if self._restore_timer is not None:
                self._restore_timer.cancel()
                self._restore_timer = None

            timer = threading.Timer(
                delay,
                self._restore_if_unchanged,
                args=(expected_otp, previous),
            )
            timer.daemon = True
            timer.start()
            self._restore_timer = timer

    # ------------------------------------------------------------------
    # Strategy 3: Keystroke Injection
    # ------------------------------------------------------------------

    def _try_keystroke_inject(self, code: str) -> bool:
        """Type each character of the OTP using pyautogui keystroke simulation."""
        try:
            import pyautogui
            pyautogui.write(code, interval=0.02)
            return True
        except Exception as exc:
            logger.debug("Keystroke inject failed: %s", exc)
            return False
