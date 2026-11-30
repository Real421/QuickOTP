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
from collections import deque
import logging
import queue
import threading
import time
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

        # Bounded in-memory OTP history (never written to disk)
        self._otp_history = deque(maxlen=MAX_HISTORY)
        self._history_lock = threading.Lock()
        self._otp_ui_queue: queue.Queue = queue.Queue(maxsize=200)
        self._otp_queue_lock = threading.Lock()
        self._otp_drain_scheduled: bool = False

        # Tkinter root (hidden — popup and dashboard are Toplevels)
        from src.ui.branding import apply_window_icon, set_windows_app_user_model_id
        set_windows_app_user_model_id()

        self._root = tk.Tk()
        self._root.withdraw()
        self._root.title("QuickOTP")
        apply_window_icon(self._root, is_root=True)

        # Lazy imports to avoid circular imports at module load time
        from src.ui.floating_popup import FloatingPopup
        from src.autofill.engine import AutofillEngine

        self._popup = FloatingPopup(self._root, config)
        self._autofill = AutofillEngine(config)

        self._tray_icon = None
        self._dashboard = None
        self._connect_dialog = None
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

    def _connection_state(self, include_accounts: bool = False) -> dict:
        from src.core.listener_coordinator import get_connection_state
        return get_connection_state(self._config, self._auth, include_accounts=include_accounts)

    def _is_connected(self) -> bool:
        return self._connection_state(include_accounts=False)["connected"]

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self) -> None:
        """Start the tray icon (in background thread), 50ms queue poll, and Tk main loop."""
        self._start_tray_icon()
        self._root.after(0, self.flush_pending_ui)
        self._root.after(50, self._poll_otp_ui_queue)
        logger.info("Entering Tk main loop")
        self._root.mainloop()

    def _poll_otp_ui_queue(self) -> None:
        """50ms main-thread safety poll ensuring queued OTPs render within < 100ms."""
        if not self._otp_ui_queue.empty():
            self._drain_otp_queue()
        try:
            self._root.after(50, self._poll_otp_ui_queue)
        except Exception:
            pass

    def on_otp_detected(self, result, sender: str, subject: str) -> None:
        """
        Called by ImapListener / PubSubListener from background threads when an OTP is found.
        Uses a bounded queue + coalesced main-thread drain so 100+ rapid OTP bursts
        keep memory flat and never freeze the Tkinter UI thread.
        """
        import datetime
        detected_ts = getattr(result, "_detected_perf", None) or time.perf_counter()
        logger.info("OTP detected from '%s'", sender)

        # Store immediately in bounded deque (memory only, zero disk writes)
        with self._history_lock:
            self._otp_history.appendleft({
                "code": result.code,
                "sender": sender,
                "subject": subject,
                "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
                "confidence": result.confidence,
            })

        # Push onto bounded UI burst queue (drop oldest stale event if burst exceeds 200)
        item = (result, sender, subject, detected_ts)
        try:
            self._otp_ui_queue.put_nowait(item)
        except queue.Full:
            try:
                self._otp_ui_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._otp_ui_queue.put_nowait(item)
            except queue.Full:
                pass

        with self._otp_queue_lock:
            if not self._otp_drain_scheduled:
                self._otp_drain_scheduled = True
                self._run_on_ui(self._drain_otp_queue)

    def _drain_otp_queue(self) -> None:
        """Coalesce any queued burst of OTP notifications cleanly on the Tk main thread."""
        with self._otp_queue_lock:
            self._otp_drain_scheduled = False

        latest = None
        drained = 0
        while True:
            try:
                latest = self._otp_ui_queue.get_nowait()
                drained += 1
            except queue.Empty:
                break

        if latest is None:
            return

        result, sender, subject, detected_ts = latest
        t_ui_start = time.perf_counter()
        self._popup.show_otp(
            result=result,
            sender=sender,
            subject=subject,
            autofill_callback=self._do_autofill,
        )
        ui_render_ms = (time.perf_counter() - t_ui_start) * 1000.0
        total_app_ms = (time.perf_counter() - detected_ts) * 1000.0
        stages = getattr(result, "_stage_timings", None) or {}
        logger.info(
            "OTP pipeline timings: burst=%d idle_wakeup_ms=%.1f imap_fetch_ms=%.1f parse_ms=%.1f ui_render_ms=%.1f total_app_ms=%.1f",
            drained,
            stages.get("idle_wakeup_ms", 0.0),
            stages.get("imap_fetch_ms", 0.0),
            stages.get("parse_ms", 0.0),
            ui_render_ms,
            total_app_ms,
        )
        self._show_toast_notification(sender)

        # If more items arrived while rendering, schedule one follow-up drain
        if not self._otp_ui_queue.empty():
            with self._otp_queue_lock:
                if not self._otp_drain_scheduled:
                    self._otp_drain_scheduled = True
                    self._run_on_ui(self._drain_otp_queue)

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
                connected=self._is_connected(),
            )
            menu = pystray.Menu(
                pystray.MenuItem(self._get_status_label, None, enabled=False),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    self._get_pause_label,
                    self._on_menu_pause_toggle,
                    visible=lambda item: self._is_connected(),
                ),
                pystray.MenuItem("📊 Dashboard", self._on_menu_dashboard, default=True),
                pystray.MenuItem("⚙️  Settings", self._on_menu_settings),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem(
                    "🔗 Connect Gmail",
                    self._on_menu_connect,
                    visible=lambda item: not self._is_connected(),
                ),
                pystray.MenuItem(
                    "🔄 Switch Gmail Account",
                    self._on_menu_switch_account,
                    visible=lambda item: self._is_connected(),
                ),
                pystray.MenuItem(
                    "✕ Cancel Pending Sign-In",
                    self._on_menu_cancel_auth,
                    visible=lambda item: self._auth.is_authenticating,
                ),
                pystray.MenuItem(
                    "🔓 Disconnect Gmail",
                    self._on_menu_disconnect,
                    visible=lambda item: self._is_connected(),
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
        state = self._connection_state()
        if not state["connected"]:
            return "QuickOTP — Not connected"
        email = state["email"]
        if self._is_paused():
            return f"QuickOTP • Paused ({email})"
        return f"QuickOTP • Watching ({email})"

    def _get_pause_label(self, item=None) -> str:
        return "▶️ Resume Listening" if self._is_paused() else "⏸️ Pause Listening"

    def _get_tooltip_text(self) -> str:
        state = self._connection_state()
        if not state["connected"]:
            return "QuickOTP — Not connected"
        email = state["email"]
        if self._is_paused():
            return f"QuickOTP — Paused ({email})"
        return f"QuickOTP — Watching ({email})"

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

    def open_connect_dialog(self, initial_tab: str = "quick") -> None:
        """Open (or focus) the matte Quick Connect + Advanced OAuth modal dialog."""
        from src.ui.connect_dialog import ConnectDialog

        if self._connect_dialog and self._connect_dialog.is_open():
            self._connect_dialog.focus()
            return

        parent = (
            self._dashboard._window
            if self._dashboard and self._dashboard.is_open()
            else self._root
        )
        self._connect_dialog = ConnectDialog(
            parent=parent,
            on_quick_connect=self.connect_imap_account,
            on_oauth_connect=self.connect_account,
            initial_tab=initial_tab,
        )
        self._connect_dialog.show()

    def connect_imap_account(
        self,
        email: str,
        app_password: str,
        imap_host: str = "imap.gmail.com",
        imap_port: int = 993,
    ) -> None:
        """Store verified Quick Connect IMAP credentials and activate IMAP listening."""
        from src.security.credential_manager import store_imap_credentials

        norm_email = email.strip().lower()
        store_imap_credentials(norm_email, app_password, imap_host=imap_host, imap_port=imap_port)
        self._config.auth_mode = "imap"
        self._config.imap_email = norm_email
        self._config.imap_host = imap_host
        self._config.imap_port = int(imap_port or 993)
        self._config.save()

        if self._listener is not None:
            self._listener.reset_watch()
            if self._listener.is_paused:
                self._listener.resume()

        self._update_tray_tooltip()
        self._refresh_dashboard()
        logger.info("Quick Connect IMAP account activated for '%s'", norm_email)

    def switch_to_saved_account(self, email: str, on_result=None, backend: Optional[str] = None) -> bool:
        """
        Switch to a previously authenticated IMAP or OAuth account on a background worker thread,
        then marshal UI updates and optional `on_result(ok, email)` to the main thread.
        """
        if not self._begin_op(f"Switching to {email}...", cancel_pending_oauth=True):
            return False

        self._refresh_dashboard()

        def _worker():
            ok = False
            try:
                from src.security.credential_manager import load_imap_credentials, store_imap_credentials

                norm = (email or "").strip().lower()
                imap_creds = load_imap_credentials(norm) if backend != "oauth" else None
                if backend == "imap" or (backend is None and imap_creds is not None):
                    if imap_creds:
                        store_imap_credentials(
                            imap_creds["email"],
                            imap_creds["app_password"],
                            imap_host=imap_creds["imap_host"],
                            imap_port=imap_creds["imap_port"],
                        )
                        self._config.auth_mode = "imap"
                        self._config.imap_email = imap_creds["email"]
                        self._config.imap_host = imap_creds["imap_host"]
                        self._config.imap_port = imap_creds["imap_port"]
                        self._config.save()
                        ok = True
                else:
                    ok = self._auth.switch_to_account(email)
                    if ok:
                        self._config.auth_mode = "oauth"
                        self._config.save()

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

    def sign_out_account(self, email: Optional[str] = None, on_result=None, backend: Optional[str] = None) -> None:
        """Remove active IMAP or OAuth credentials on a background worker thread."""
        if not self._begin_op("Signing out...", cancel_pending_oauth=True):
            return

        self._refresh_dashboard()

        def _worker():
            try:
                from src.security.credential_manager import delete_imap_credentials

                state = self._connection_state()
                target_mode = backend or state["mode"]
                target_email = email or state["email"]

                if target_mode == "imap":
                    delete_imap_credentials(target_email or None)
                    if (self._config.imap_email or "").strip().lower() == (target_email or "").strip().lower():
                        self._config.imap_email = ""
                    if self._config.auth_mode == "imap":
                        self._config.auth_mode = "auto"
                    self._config.save()
                else:
                    self._auth.sign_out(email=target_email)
                    if self._config.auth_mode == "oauth":
                        self._config.auth_mode = "auto"
                        self._config.save()

                if self._listener is not None:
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
        self._run_on_ui(lambda: self.open_connect_dialog("quick"))

    def _on_menu_switch_account(self, icon=None, item=None) -> None:
        logger.info("Opening Connect / Switch Email dialog from tray")
        self._run_on_ui(lambda: self.open_connect_dialog("quick"))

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
                self._config.auth_mode = "oauth"
                self._config.save()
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
            state = self._connection_state(include_accounts=False)
            connected = state["connected"]
            email = state["email"]
            paused = self._is_paused()
            self._tray_icon.icon = self._create_tray_icon_image(
                paused=paused,
                connected=connected,
            )
            if not connected:
                self._tray_icon.title = "QuickOTP — Not connected"
            elif paused:
                self._tray_icon.title = f"QuickOTP — Paused ({email})"
            else:
                self._tray_icon.title = f"QuickOTP — Watching ({email})"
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
            on_open_connect_dialog=self.open_connect_dialog,
            on_quick_connect=self.connect_imap_account,
        )
        self._dashboard.show(tab_index=tab_index)
        self._dashboard.focus()

    def _open_settings(self) -> None:
        """Open the settings panel (delegated to dashboard)."""
        self._open_dashboard(tab_index=2)

    # ------------------------------------------------------------------
    # Private — Autofill
    # ------------------------------------------------------------------

    def _do_autofill(self, otp_code: str, target_hwnd: Optional[int] = None) -> None:
        """Execute autofill (called from popup button, runs in background thread)."""
        logger.info("Autofill triggered")
        success = self._autofill.autofill(otp_code, target_hwnd=target_hwnd)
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
