"""
security/clipboard_guard.py — Secure clipboard handling
========================================================
After pasting an OTP into the target application, the clipboard must be
cleared so other processes cannot read the code. A background timer
handles the auto-wipe.
"""

from __future__ import annotations
import logging
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

# Sentinel value written to clipboard after clearing (empty string)
_CLEAR_VALUE = ""

_wipe_timer: Optional[threading.Timer] = None
_last_copied_otp: Optional[str] = None
_lock = threading.Lock()


def _get_pyperclip():
    try:
        import pyperclip
        return pyperclip
    except ImportError as exc:
        raise RuntimeError(
            "pyperclip package not installed. Run: pip install pyperclip"
        ) from exc


def copy_otp_to_clipboard(otp_code: str, wipe_after_seconds: int = 30) -> None:
    """
    Copy the OTP to the system clipboard and schedule an auto-wipe.

    Args:
        otp_code:          The OTP string to copy.
        wipe_after_seconds: Seconds until the clipboard is automatically cleared (0 = no auto-wipe).
    """
    global _last_copied_otp
    pc = _get_pyperclip()
    pc.copy(otp_code)
    with _lock:
        _last_copied_otp = otp_code
    if wipe_after_seconds and wipe_after_seconds > 0:
        logger.info("OTP copied to clipboard; scheduled wipe in %ds", wipe_after_seconds)
        _schedule_wipe(wipe_after_seconds, otp_code)
    else:
        logger.info("OTP copied to clipboard (auto-wipe disabled)")


def clear_clipboard_now() -> None:
    """Immediately wipe the clipboard content."""
    global _last_copied_otp
    pc = _get_pyperclip()
    with _lock:
        _cancel_pending_wipe()
        _last_copied_otp = None
        try:
            pc.copy(_CLEAR_VALUE)
            logger.debug("Clipboard cleared immediately")
        except Exception as exc:
            logger.warning("Could not clear clipboard: %s", exc)


def _schedule_wipe(delay_seconds: int, expected_otp: str) -> None:
    with _lock:
        _cancel_pending_wipe()
        global _wipe_timer
        _wipe_timer = threading.Timer(delay_seconds, _wipe_callback, args=(expected_otp,))
        _wipe_timer.daemon = True
        _wipe_timer.start()


def _cancel_pending_wipe() -> None:
    global _wipe_timer
    if _wipe_timer is not None:
        _wipe_timer.cancel()
        _wipe_timer = None


def _wipe_callback(expected_otp: Optional[str] = None) -> None:
    pc = _get_pyperclip()
    try:
        # Only wipe if our OTP is still on the clipboard; don't clobber user's newer copy
        if expected_otp is not None:
            try:
                if pc.paste() != expected_otp:
                    logger.debug("Clipboard changed by user — skipping OTP auto-wipe")
                    return
            except Exception:
                pass
        pc.copy(_CLEAR_VALUE)
        logger.debug("Clipboard auto-wiped after timeout")
    except Exception as exc:
        logger.warning("Auto-wipe failed: %s", exc)
