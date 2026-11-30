"""
utils/single_instance.py — Single-Instance Application Guard & Activation Signal
=================================================================================
Uses a Windows Named Mutex (CreateMutexW) + Named Auto-Reset Event (CreateEventW)
so launching QuickOTP a second time never creates duplicate instances, and
immediately brings the running Dashboard window forward.
"""

from __future__ import annotations
import ctypes
import logging
import sys
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)

_MUTEX_NAME = "Local\\EmailOTPAutofill_SingleInstance_Mutex"
_ACTIVATE_EVENT_NAME = "Local\\QuickOTP_ShowDashboard_Event"
_ERROR_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002
_INFINITE = 0xFFFFFFFF
_WAIT_OBJECT_0 = 0x00000000


class SingleInstanceGuard:
    """
    Acquires an OS-level named mutex on Windows.
    `acquire()` returns True if this is the only running instance,
    or False if another instance already holds the mutex.
    """

    def __init__(
        self,
        mutex_name: str = _MUTEX_NAME,
        activate_event_name: str = _ACTIVATE_EVENT_NAME,
    ):
        self._mutex_name = mutex_name
        self._activate_event_name = activate_event_name
        self._handle: Optional[int] = None
        self._event_handle: Optional[int] = None
        self._stop_listener = threading.Event()
        self._listener_thread: Optional[threading.Thread] = None

    def acquire(self) -> bool:
        """Attempt to acquire the single-instance mutex."""
        if sys.platform != "win32":
            return True

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            handle = kernel32.CreateMutexW(None, False, self._mutex_name)
            last_error = ctypes.get_last_error()

            if not handle:
                logger.warning("CreateMutexW returned null (err=%s); allowing startup", last_error)
                return True

            if last_error == _ERROR_ALREADY_EXISTS:
                kernel32.CloseHandle(handle)
                logger.info("Another instance of QuickOTP is already running")
                return False

            self._handle = handle
            return True
        except Exception as exc:
            logger.warning("SingleInstanceGuard check failed (%s); allowing startup", exc)
            return True

    def signal_existing_instance(self) -> bool:
        """
        Notify an already-running QuickOTP instance to bring its Dashboard
        window to the foreground. Returns True if signaled successfully.
        """
        if sys.platform != "win32":
            return False

        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ev = kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, self._activate_event_name)
            if not ev:
                return False
            try:
                ok = bool(kernel32.SetEvent(ev))
                if ok:
                    logger.info("Signaled running QuickOTP instance to open Dashboard")
                return ok
            finally:
                kernel32.CloseHandle(ev)
        except Exception as exc:
            logger.debug("Could not signal existing instance: %s", exc)
            return False

    def start_activation_listener(self, on_activate: Callable[[], None]) -> None:
        """
        Listen on a 0%-CPU Windows kernel event for second-launch activation
        signals and invoke `on_activate()` whenever signaled.
        """
        if sys.platform != "win32":
            return
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            ev = kernel32.CreateEventW(None, False, False, self._activate_event_name)
            if not ev:
                return
            self._event_handle = ev
            self._stop_listener.clear()

            def _wait_loop():
                while not self._stop_listener.is_set():
                    res = kernel32.WaitForSingleObject(ev, _INFINITE)
                    if self._stop_listener.is_set():
                        break
                    if res == _WAIT_OBJECT_0:
                        try:
                            on_activate()
                        except Exception as cb_exc:
                            logger.error("Activation callback failed: %s", cb_exc, exc_info=True)
                    else:
                        break

            self._listener_thread = threading.Thread(
                target=_wait_loop,
                name="SingleInstanceActivateListener",
                daemon=True,
            )
            self._listener_thread.start()
        except Exception as exc:
            logger.warning("Could not start activation listener: %s", exc)

    def release(self) -> None:
        """Release the OS mutex and activation event handles cleanly on shutdown."""
        self._stop_listener.set()
        if sys.platform == "win32":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                ev = self._event_handle
                thread = self._listener_thread
                if ev is not None:
                    kernel32.SetEvent(ev)
                if thread is not None and thread.is_alive():
                    thread.join(timeout=1.5)
                if ev is not None and (thread is None or not thread.is_alive()):
                    kernel32.CloseHandle(ev)
                self._event_handle = None
                self._listener_thread = None
                if self._handle is not None:
                    kernel32.CloseHandle(self._handle)
                    self._handle = None
            except Exception:
                pass
        else:
            self._handle = None
            self._event_handle = None
            self._listener_thread = None
