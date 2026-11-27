"""
ui/tray_app.py — System Tray Application & Main UI Coordinator
===============================================================
Owns the main thread (required by tkinter + pystray on Windows).
Responsibilities:
  - Creates the hidden tk root window (required as parent for all UI)
  - Manages the system tray icon with right-click context menu
  - Receives OTP callbacks from PubSubListener (thread-safe via after())
  - Instantiates FloatingPopup and AutofillEngine
  - Opens Dashboard / Settings window on request
  - Handles Windows startup registration
"""

from __future__ import annotations
import logging
import queue
import threading
import tkinter as tk
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# Max OTP history entries kept in memory (never written to disk in full)
MAX_HISTORY = 20


class TrayApp:
    """
    Main application class — owns the Tk main loop and system tray icon.

    Call run() to start (blocks until quit).
    Call on_otp_detected() from any thread to show the floating popup.
    """

    def __init__(self, config, auth_manager, otp_parser):
        self._config = config
        self._auth = auth_manager
        self._parser = otp_parser

        # In-memory OTP history (code never written to disk)
        self._otp_history: list[dict] = []
        self._history_lock = threading.Lock()

        # Tkinter root (hidden — popup and dashboard are Toplevels)
        self._root = tk.Tk()
        self._root.withdraw()
        self._root.title("QuickOTP")
        try:
            from src.ui.branding import APP_ICON_ICO
            if APP_ICON_ICO.exists():
                self._root.iconbitmap(default=str(APP_ICON_ICO))
        except Exception:
            pass

        # Lazy imports to avoid circular imports at module load time
        from src.ui.floating_popup import FloatingPopup
        from src.autofill.engine import AutofillEngine

        self._popup = FloatingPopup(self._root, config)
        self._autofill = AutofillEngine(config)

        self._tray_icon = None
        self._dashboard = None
        self._listener = None
        self._op_lock = threading.Lock()
        self._op_in_progress: bool = False
        self._busy_message: str = ""
        self._pending_ui_callbacks: queue.SimpleQueue = queue.SimpleQueue()

    def set_listener(self, listener) -> None:
        """Attach the PubSubListener instance for pause/resume and account switching."""
        self._listener = listener

    def get_busy_state(self) -> tuple[bool, str]:
        """
        Return (is_busy, message) for short blocking background ops
        (like saved-account token refresh or sign-out).
        Note: interactive browser OAuth (`is_authenticating`) is non-blocking
        and supersedable, so it never locks the UI.
        """
        with self._op_lock:
            if self._op_in_progress:
                return True, self._busy_message
        return False, ""

    def _begin_op(self, message: str, cancel_pending_oauth: bool = False) -> bool:
        """Try to claim the async operation lock; returns False if already busy."""
        if cancel_pending_oauth:
            self._auth.cancel_auth()
        with self._op_lock:
            if self._op_in_progress:
                logger.info("Ignoring duplicate operation while busy: %s", self._busy_message or message)
                return False
            self._op_in_progress = True
            self._busy_message = message
            return True

    def _end_op(self) -> None:
        """Release the async operation lock and clear busy message."""
        with self._op_lock:
            self._op_in_progress = False
            self._busy_message = ""

    def _run_on_ui(self, fn) -> None:
        """
        Safely marshal a callback onto the Tk main thread.
        If Tk mainloop is not yet running (startup window or shutdown),
        queues the callback so startup flushes it instead of dropping it.
        """
        try:
            self._root.after(0, fn)
        except RuntimeError:
            self._pending_ui_callbacks.put(fn)

    def flush_pending_ui(self) -> None:
        """Drain any UI callbacks queued before Tk mainloop started."""
        while not self._pending_ui_callbacks.empty():
            try:
                fn = self._pending_ui_callbacks.get_nowait()
                fn()
            except queue.Empty:
                break
            except Exception as exc:
                logger.error("Error running queued UI callback: %s", exc, exc_info=True)

    def _is_paused(self) -> bool:
        return self._listener is not None and self._listener.is_paused

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Start the tray icon (in background thread) and the Tk main loop."""
        self._start_tray_icon()
        self._root.after(0, self.flush_pending_ui)
        logger.info("Entering Tk main loop")
        self._root.mainloop()

    def on_otp_detected(self, result, sender: str, subject: str) -> None:
        """
        Called by PubSubListener (from its daemon thread) when an OTP is found.
        Thread-safe — marshals work to the main Tk thread.
        """
        import datetime
        logger.info("OTP detected from '%s'", sender)

        # Store in history (memory only, no disk)
        with self._history_lock:
            self._otp_history.insert(0, {
                "code": result.code,
                "sender": sender,
                "subject": subject,
                "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
                "confidence": result.confidence,
            })
            # Trim history
            self._otp_history = self._otp_history[:MAX_HISTORY]

        # Show popup on main thread
        self._popup.show_otp(
            result=result,
            sender=sender,
            subject=subject,
            autofill_callback=self._do_autofill,
        )

        # Optional: Windows toast notification as backup
        self._show_toast_notification(sender)

    # ------------------------------------------------------------------
    # Private — System Tray
    # ------------------------------------------------------------------

    def _start_tray_icon(self) -> None:
        """Create and start the system tray icon in a background thread."""
        try:
            import pystray
            from PIL import Image, ImageDraw

            icon_image = self._create_tray_icon_image(
                paused=self._is_paused(),
                connected=self._auth.is_authenticated(),
            )
            menu = pystray.Menu(
                pystray.MenuItem(self._get_status_label, None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    self._get_pause_label,
                    self._on_menu_pause_toggle,
                    visible=lambda item: self._auth.is_authenticated(),
                ),
                pystray.MenuItem("📊 Dashboard", self._on_menu_dashboard, default=True),
                pystray.MenuItem("⚙️  Settings", self._on_menu_settings),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "🔗 Connect Gmail",
                    self._on_menu_connect,
                    visible=lambda item: not self._auth.is_authenticated(),
                ),
                pystray.MenuItem(
                    "🔄 Switch Gmail Account",
                    self._on_menu_switch_account,
                    visible=lambda item: self._auth.is_authenticated(),
                ),
                pystray.MenuItem(
                    "✕ Cancel Pending Sign-In",
                    self._on_menu_cancel_auth,
                    visible=lambda item: self._auth.is_authenticating,
                ),
                pystray.MenuItem(
                    "🔓 Disconnect Gmail",
                    self._on_menu_disconnect,
                    visible=lambda item: self._auth.is_authenticated(),
                ),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("❌ Quit", self._on_menu_quit),
            )

            self._tray_icon = pystray.Icon(
                name="EmailOTPAutofill",
                icon=icon_image,
                title=self._get_tooltip_text(),
                menu=menu,
            )

            tray_thread = threading.Thread(
                target=self._tray_icon.run,
                name="TrayIcon",
                daemon=True,
            )
            tray_thread.start()
            logger.info("System tray icon started")

        except ImportError as exc:
            logger.warning(
                "pystray or Pillow not available — tray icon disabled: %s", exc
            )

    def _create_tray_icon_image(self, paused: bool = False, connected: bool = True):
        """Render the QuickOTP Charcoal + Teal Shield/Pulse tray icon."""
        from src.ui.branding import render_quickotp_image
        return render_quickotp_image(size=64, paused=paused, connected=connected)

    def _get_status_label(self, item=None) -> str:
        if not self._auth.is_authenticated():
            return "QuickOTP — Not connected"
        if self._is_paused():
            return f"QuickOTP • Paused ({self._auth.get_user_email()})"
        return f"QuickOTP • Watching ({self._auth.get_user_email()})"

    def _get_pause_label(self, item=None) -> str:
        return "▶️ Resume Listening" if self._is_paused() else "⏸️ Pause Listening"

    def _get_tooltip_text(self) -> str:
        if not self._auth.is_authenticated():
            return "QuickOTP — Not connected"
        if self._is_paused():
            return f"QuickOTP — Paused ({self._auth.get_user_email()})"
        return f"QuickOTP — Watching ({self._auth.get_user_email()})"

    # ------------------------------------------------------------------
    # Private — Tray Menu Callbacks
    # ------------------------------------------------------------------

    def toggle_pause(self) -> bool:
        """Toggle pause/resume on a background worker thread and sync tray + dashboard."""
        if not self._begin_op("Updating listener state..."):
            return self._is_paused()

        self._refresh_dashboard()

        def _worker():
            try:
                if self._listener is not None:
                    paused = self._listener.toggle_pause()
                    logger.info("User toggled listening: paused=%s", paused)
            except Exception as exc:
                logger.error("Failed to toggle listener pause state: %s", exc, exc_info=True)
            finally:
                self._end_op()
                self._update_tray_tooltip()
                self._refresh_dashboard()

        threading.Thread(target=_worker, name="PauseToggleWorker", daemon=True).start()
        return not self._is_paused()

    def connect_account(self) -> bool:
        """
        Start (or supersede) OAuth login on a background thread.
        Never blocks UI or locks out retries if a previous browser tab was closed.
        """
        with self._op_lock:
            if self._op_in_progress:
                logger.info("Ignoring connect_account while short op in progress: %s", self._busy_message)
                return False

        started = self._auth.authenticate(
            on_complete=self._on_auth_complete,
            prompt="login select_account",
            supersede=True,
        )
        self._update_tray_tooltip()
        self._refresh_dashboard()
        return started

    def cancel_pending_auth(self) -> bool:
        """Immediately cancel any pending browser OAuth login and reset tray + dashboard."""
        cancelled = self._auth.cancel_auth()
        self._end_op()
        self._update_tray_tooltip()
        self._refresh_dashboard()
        return cancelled

    def switch_to_saved_account(self, email: str, on_result=None) -> bool:
        """
        Switch to a previously authenticated account on a background worker thread,
        then marshal UI updates and optional `on_result(ok, email)` to the main thread.
        """
        if not self._begin_op(f"Switching to {email}...", cancel_pending_oauth=True):
            return False

        self._refresh_dashboard()

        def _worker():
            ok = False
            try:
                ok = self._auth.switch_to_account(email)
                if ok and self._listener is not None:
                    self._listener.reset_watch()
                    if self._listener.is_paused:
                        self._listener.resume()
            except Exception as exc:
                logger.error("Error switching to saved account %s: %s", email, exc, exc_info=True)
                ok = False
            finally:
                self._end_op()
                self._update_tray_tooltip()
                self._refresh_dashboard()
                if on_result is not None:
                    self._run_on_ui(lambda res=ok: on_result(res, email))

        threading.Thread(target=_worker, name="SwitchAccountWorker", daemon=True).start()
        return True

    def sign_out_account(self, email: Optional[str] = None, on_result=None) -> None:
        """Remove account token + revoke over HTTP on a background worker thread."""
        if not self._begin_op("Signing out...", cancel_pending_oauth=True):
            return

        self._refresh_dashboard()

        def _worker():
            try:
                self._auth.sign_out(email=email)
                if self._listener is not None and not self._auth.is_authenticated():
                    self._listener.reset_watch()
            except Exception as exc:
                logger.error("Error signing out account: %s", exc, exc_info=True)
            finally:
                self._end_op()
                self._update_tray_tooltip()
                self._refresh_dashboard()
                if on_result is not None:
                    self._run_on_ui(on_result)

        threading.Thread(target=_worker, name="SignOutWorker", daemon=True).start()

    def _refresh_dashboard(self) -> None:
        """Marshal a dashboard refresh onto the Tk main thread if it is open."""
        def _do():
            if self._dashboard and self._dashboard.is_open():
                self._dashboard.refresh()
        self._run_on_ui(_do)

    def _on_menu_pause_toggle(self, icon=None, item=None) -> None:
        self.toggle_pause()

    def _on_menu_dashboard(self, icon=None, item=None) -> None:
        self._run_on_ui(lambda: self._open_dashboard(tab_index=0))

    def _on_menu_settings(self, icon=None, item=None) -> None:
        self._run_on_ui(lambda: self._open_dashboard(tab_index=2))

    def _on_menu_connect(self, icon=None, item=None) -> None:
        self.connect_account()

    def _on_menu_switch_account(self, icon=None, item=None) -> None:
        logger.info("Switching Gmail account via browser sign-in")
        self.connect_account()

    def _on_menu_cancel_auth(self, icon=None, item=None) -> None:
        logger.info("Cancel pending sign-in requested from tray menu")
        self.cancel_pending_auth()

    def _on_menu_disconnect(self, icon=None, item=None) -> None:
        self.sign_out_account()

    def _on_menu_quit(self, icon=None, item=None) -> None:
        logger.info("Quit requested from tray menu")
        if self._tray_icon:
            self._tray_icon.stop()
        self._run_on_ui(self._root.quit)

    def _on_auth_complete(self, success: bool) -> None:
        try:
            if success:
                logger.info("Authentication successful")
                if self._listener is not None:
                    self._listener.reset_watch()
                    if self._listener.is_paused:
                        self._listener.resume()
            else:
                logger.warning("Authentication failed, timed out, or was cancelled")
        except Exception as exc:
            logger.error("Error handling OAuth completion: %s", exc, exc_info=True)
        finally:
            self._end_op()
            self._update_tray_tooltip()
            self._refresh_dashboard()

    def _update_tray_tooltip(self) -> None:
        if self._tray_icon:
            self._tray_icon.icon = self._create_tray_icon_image(
                paused=self._is_paused(),
                connected=self._auth.is_authenticated(),
            )
            self._tray_icon.title = self._get_tooltip_text()
            try:
                self._tray_icon.update_menu()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Private — Dashboard / Settings Windows
    # ------------------------------------------------------------------

    def bring_dashboard_to_front(self) -> None:
        """Thread-safe entry point to open/focus Dashboard (e.g., on second launch or tray left-click)."""
        self._run_on_ui(lambda: self._open_dashboard(tab_index=0))

    def _open_dashboard(self, tab_index: int = 0) -> None:
        """Open the main dashboard window and bring it smoothly to the foreground."""
        from src.ui.dashboard import DashboardWindow
        if self._dashboard and self._dashboard.is_open():
            self._dashboard.refresh()
            self._dashboard.select_tab(tab_index)
            self._dashboard.focus()
            return
        self._dashboard = DashboardWindow(
            parent=self._root,
            config=self._config,
            auth_manager=self._auth,
            history=self._otp_history,
            listener=self._listener,
            on_pause_toggle=self.toggle_pause,
            on_connect_account=self.connect_account,
            on_cancel_auth=self.cancel_pending_auth,
            on_switch_saved_account=self.switch_to_saved_account,
            on_sign_out=self.sign_out_account,
            on_get_busy_state=self.get_busy_state,
        )
        self._dashboard.show(tab_index=tab_index)
        self._dashboard.focus()

    def _open_settings(self) -> None:
        """Open the settings panel (delegated to dashboard)."""
        self._open_dashboard(tab_index=2)

    # ------------------------------------------------------------------
    # Private — Autofill
    # ------------------------------------------------------------------

    def _do_autofill(self, otp_code: str) -> None:
        """Execute autofill (called from popup button, runs in background thread)."""
        logger.info("Autofill triggered")
        success = self._autofill.autofill(otp_code)
        if not success:
            logger.warning("Autofill failed — OTP is on clipboard as fallback")

    # ------------------------------------------------------------------
    # Private — Windows Toast Notification
    # ------------------------------------------------------------------

    def _show_toast_notification(self, sender: str) -> None:
        """Show a Windows toast notification as a secondary alert."""
        try:
            from win10toast import ToastNotifier  # type: ignore
            toaster = ToastNotifier()
            toaster.show_toast(
                "QuickOTP — OTP Detected",
                f"From: {sender[:50]}",
                duration=4,
                threaded=True,
            )
        except ImportError:
            pass  # win10toast optional — popup is primary notification
        except Exception as exc:
            logger.debug("Toast notification failed: %s", exc)
