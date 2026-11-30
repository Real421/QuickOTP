"""
ui/floating_popup.py — Sleek OTP Floating Notification Window
==============================================================
A borderless, always-on-top popup that appears near the screen corner
when an OTP is detected. Features:
  - Masked OTP display (●●●●●●) with reveal toggle
  - Countdown progress bar (auto-dismiss timer)
  - One-click Autofill button
  - Copy to Clipboard button
  - Sender / service name display
  - Smooth fade-in / fade-out animation
  - Respects the configured corner (bottom-right by default)

Must be created and updated from the main thread (tkinter requirement).
Communicate from other threads via the thread-safe `show_otp()` method
which uses `after()` to marshal to the main thread.
"""

from __future__ import annotations
import ctypes
import inspect
import logging
import os
import sys
import threading
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable, Optional
import time

logger = logging.getLogger(__name__)

# Win32 extended styles for non-stealing floating popup
_GWL_EXSTYLE = -20
_WS_EX_TOPMOST = 0x00000008
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_SWP_NOSIZE = 0x0001
_SWP_NOMOVE = 0x0002
_SWP_NOACTIVATE = 0x0010
_SWP_FRAMECHANGED = 0x0020
_HWND_TOPMOST = -1

# Matte Charcoal + Teal/Aqua palette (QuickOTP logo-inspired)
_BG        = "#11161F"   # Deep matte charcoal canvas
_SURFACE   = "#18202C"   # Matte slate inner code well
_ACCENT    = "#14B8A6"   # Matte teal accent
_BTN_AUTO  = "#14B8A6"   # Autofill button
_BTN_AUTO_HOVER = "#0D9488"
_BTN_COPY  = "#1E293B"   # Copy button
_BTN_COPY_HOVER = "#283548"
_BTN_CLOSE = "#1E293B"   # Close / reveal button
_FG        = "#F1F5F9"   # Soft matte off-white text
_FG_DIM    = "#94A3B8"   # Muted slate text
_FG_OTP    = "#2DD4BF"   # Aqua OTP digits
_BAR_BG    = "#1E293B"   # Progress bar background
_BAR_FG    = "#14B8A6"   # Progress bar fill
_SHADOW    = "#263244"   # Subtle 1px hairline border

POPUP_WIDTH  = 348
POPUP_HEIGHT = 192
POPUP_MARGIN = 20
FADE_STEPS   = 10
FADE_DELAY   = 12  # Fast ~120ms crisp entrance so total perceived latency stays well under 3s


class FloatingPopup:
    """
    Manages the floating OTP notification popup.

    Call `show_otp(result, sender, subject, autofill_callback)` to display.
    This is thread-safe.
    """

    def __init__(self, root: tk.Tk, config):
        self._root = root
        self._config = config
        self._window: Optional[tk.Toplevel] = None
        self._countdown_job: Optional[str] = None
        self._fade_job: Optional[str] = None
        self._remaining: int = 0
        self._otp_code: str = ""
        self._otp_revealed: bool = False
        self._autofill_cb: Optional[Callable] = None
        self._mini_logo_img = None
        self._action_taken: bool = False
        self._copy_btn: Optional[tk.Button] = None
        self._copy_reset_job: Optional[str] = None
        self._target_hwnd: Optional[int] = None

    @staticmethod
    def _capture_foreground_hwnd() -> Optional[int]:
        """Capture external foreground HWND (ignoring QuickOTP's own windows)."""
        if sys.platform != "win32":
            return None
        try:
            user32 = ctypes.windll.user32
            hwnd = int(user32.GetForegroundWindow() or 0)
            if not hwnd:
                return None
            pid = ctypes.c_uint32(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == os.getpid():
                return None
            return hwnd
        except Exception:
            return None

    @staticmethod
    def _apply_noactivate_style(win: tk.Toplevel) -> None:
        """Apply WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW so popup never steals focus."""
        if sys.platform != "win32":
            return
        try:
            win.update_idletasks()
            user32 = ctypes.windll.user32
            raw_id = win.winfo_id()
            top_hwnd = int(user32.GetParent(raw_id) or 0) or raw_id
            ex_style = user32.GetWindowLongW(top_hwnd, _GWL_EXSTYLE)
            new_style = ex_style | _WS_EX_NOACTIVATE | _WS_EX_TOOLWINDOW | _WS_EX_TOPMOST
            user32.SetWindowLongW(top_hwnd, _GWL_EXSTYLE, new_style)
            user32.SetWindowPos(
                top_hwnd,
                _HWND_TOPMOST,
                0, 0, 0, 0,
                _SWP_NOMOVE | _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_FRAMECHANGED,
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Public (thread-safe)
    # ------------------------------------------------------------------

    def show_otp(self, result, sender: str, subject: str,
                 autofill_callback: Callable[[str], None]) -> None:
        """
        Display the floating popup for the given OTP result.
        Thread-safe — can be called from any thread.
        """
        self._root.after(0, self._do_show, result, sender, subject, autofill_callback)

    def dismiss(self) -> None:
        """Dismiss the popup from any thread."""
        self._root.after(0, self._do_dismiss)

    # ------------------------------------------------------------------
    # Private — UI construction (main thread only)
    # ------------------------------------------------------------------

    def _do_show(self, result, sender: str, subject: str,
                 autofill_callback: Callable) -> None:
        """Build and display the non-activating popup window."""
        captured_hwnd = self._capture_foreground_hwnd()
        if captured_hwnd:
            self._target_hwnd = captured_hwnd

        # Immediately clean up any existing popup and pending animations
        self._destroy_window_immediately()

        self._otp_code = result.code
        self._otp_revealed = not self._config.show_masked_otp
        self._autofill_cb = autofill_callback
        self._action_taken = False
        timeout = result.expiry_hint_seconds or self._config.popup_timeout_seconds
        self._remaining = timeout

        win = tk.Toplevel(self._root)
        self._window = win
        win.overrideredirect(True)       # Borderless
        win.attributes("-topmost", True) # Always on top
        win.attributes("-alpha", 0.0)    # Start transparent for fade-in
        win.configure(bg=_SHADOW)
        win.resizable(False, False)

        # Position near configured corner & enforce WS_EX_NOACTIVATE so browser/input stays focused
        self._position_window(win)
        self._apply_noactivate_style(win)

        # --- Outer frame (1px border effect) ---
        outer = tk.Frame(win, bg=_SHADOW, padx=1, pady=1)
        outer.pack(fill=tk.BOTH, expand=True)

        inner = tk.Frame(outer, bg=_BG, padx=14, pady=12)
        inner.pack(fill=tk.BOTH, expand=True)

        # --- Header row: QuickOTP mini shield + service name + close button ---
        header = tk.Frame(inner, bg=_BG)
        header.pack(fill=tk.X)

        try:
            from PIL import ImageTk
            from src.ui.branding import render_quickotp_image
            self._mini_logo_img = ImageTk.PhotoImage(
                render_quickotp_image(size=16, paused=False, connected=True)
            )
            tk.Label(header, image=self._mini_logo_img, bg=_BG).pack(side=tk.LEFT, padx=(0, 6))
        except Exception:
            pass

        service_name = self._extract_service_name(sender, subject)
        tk.Label(
            header,
            text=f"QuickOTP  •  {service_name}",
            bg=_BG,
            fg=_FG_DIM,
            font=("Segoe UI Semibold", 9),
        ).pack(side=tk.LEFT)

        close_btn = tk.Button(
            header, text="✕", bg=_BTN_CLOSE, fg=_FG_DIM,
            font=("Segoe UI Semibold", 8), bd=0, highlightthickness=0,
            padx=7, pady=2, cursor="hand2",
            activebackground="#334155", activeforeground=_FG,
            command=self._do_dismiss,
        )
        close_btn.pack(side=tk.RIGHT)

        # --- Matte OTP code well ---
        otp_frame = tk.Frame(
            inner,
            bg=_SURFACE,
            padx=14,
            pady=8,
            highlightbackground=_SHADOW,
            highlightthickness=1,
        )
        otp_frame.pack(fill=tk.X, pady=(10, 9))

        self._otp_var = tk.StringVar(value=self._display_code())
        otp_label = tk.Label(
            otp_frame,
            textvariable=self._otp_var,
            bg=_SURFACE,
            fg=_FG_OTP,
            font=("Consolas", 22, "bold"),
        )
        otp_label.pack(side=tk.LEFT)

        # Reveal / hide toggle
        self._reveal_btn_var = tk.StringVar(
            value="👁 Show" if self._config.show_masked_otp else "👁 Hide"
        )
        tk.Button(
            otp_frame, textvariable=self._reveal_btn_var,
            bg=_BTN_CLOSE, fg=_FG, font=("Segoe UI Semibold", 8), bd=0,
            highlightthickness=0, padx=9, pady=4, cursor="hand2",
            activebackground="#334155", activeforeground=_FG,
            command=self._toggle_reveal,
        ).pack(side=tk.RIGHT, padx=(8, 0))

        # --- Matte Action buttons ---
        btn_frame = tk.Frame(inner, bg=_BG)
        btn_frame.pack(fill=tk.X, pady=(2, 0))

        auto_btn = tk.Button(
            btn_frame, text="⚡ Autofill",
            bg=_BTN_AUTO, fg="#0D1219",
            font=("Segoe UI Semibold", 10), bd=0,
            highlightthickness=0, padx=10, pady=6, cursor="hand2",
            activebackground=_BTN_AUTO_HOVER, activeforeground="white",
            command=self._on_autofill,
        )
        auto_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        auto_btn.bind("<Enter>", lambda _e: auto_btn.configure(bg=_BTN_AUTO_HOVER))
        auto_btn.bind("<Leave>", lambda _e: auto_btn.configure(bg=_BTN_AUTO))

        tk.Frame(btn_frame, bg=_BG, width=8).pack(side=tk.LEFT)

        copy_btn = tk.Button(
            btn_frame, text="📋 Copy",
            bg=_BTN_COPY, fg=_FG,
            font=("Segoe UI", 10), bd=0,
            highlightthickness=1, highlightbackground=_SHADOW,
            padx=10, pady=6, cursor="hand2",
            activebackground=_BTN_COPY_HOVER, activeforeground=_FG,
            command=self._on_copy,
        )
        copy_btn.pack(side=tk.LEFT, fill=tk.X, expand=True)
        copy_btn.bind("<Enter>", lambda _e: copy_btn.configure(bg=_BTN_COPY_HOVER))
        copy_btn.bind("<Leave>", lambda _e: copy_btn.configure(bg=_BTN_COPY))
        self._copy_btn = copy_btn

        # --- Slim countdown progress bar ---
        bar_frame = tk.Frame(inner, bg=_BAR_BG, height=3)
        bar_frame.pack(fill=tk.X, pady=(10, 2))
        bar_frame.pack_propagate(False)

        self._bar = tk.Frame(bar_frame, bg=_BAR_FG, height=3)
        self._bar.place(x=0, y=0, relwidth=1.0, height=3)

        self._timer_var = tk.StringVar(value=f"{timeout}s")
        tk.Label(inner, textvariable=self._timer_var,
                 bg=_BG, fg=_FG_DIM, font=("Segoe UI", 7)).pack(anchor=tk.E)

        # Kick off fade-in and countdown
        self._fade_in()
        self._tick_countdown(timeout, timeout)

        # Bind drag-to-reposition
        win.bind("<Button-1>", self._start_drag)
        win.bind("<B1-Motion>", self._do_drag)

        logger.debug("Floating popup shown for service: %s", service_name)

    def _cancel_jobs(self) -> None:
        """Cancel any scheduled countdown or fade callbacks."""
        if self._countdown_job:
            try:
                self._root.after_cancel(self._countdown_job)
            except Exception:
                pass
            self._countdown_job = None
        if self._fade_job:
            try:
                self._root.after_cancel(self._fade_job)
            except Exception:
                pass
            self._fade_job = None
        if self._copy_reset_job:
            try:
                self._root.after_cancel(self._copy_reset_job)
            except Exception:
                pass
            self._copy_reset_job = None

    def _destroy_window_immediately(self) -> None:
        """Cancel jobs and destroy any active popup window cleanly."""
        self._cancel_jobs()
        self._copy_btn = None
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
            self._window = None

    def _do_dismiss(self) -> None:
        """Fade out and destroy the popup."""
        self._cancel_jobs()
        if self._window:
            self._fade_out()

    def _position_window(self, win: tk.Toplevel) -> None:
        """Position the popup near the configured screen corner."""
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        corner = self._config.popup_corner

        if corner == "bottom-right":
            x = sw - POPUP_WIDTH - POPUP_MARGIN
            y = sh - POPUP_HEIGHT - POPUP_MARGIN - 48  # above taskbar
        elif corner == "bottom-left":
            x = POPUP_MARGIN
            y = sh - POPUP_HEIGHT - POPUP_MARGIN - 48
        elif corner == "top-right":
            x = sw - POPUP_WIDTH - POPUP_MARGIN
            y = POPUP_MARGIN
        else:  # top-left
            x = POPUP_MARGIN
            y = POPUP_MARGIN

        win.geometry(f"{POPUP_WIDTH}x{POPUP_HEIGHT}+{x}+{y}")

    # ------------------------------------------------------------------
    # Private — Countdown
    # ------------------------------------------------------------------

    def _tick_countdown(self, remaining: int, total: int) -> None:
        if not self._window:
            return
        self._remaining = remaining
        self._timer_var.set(f"{remaining}s")
        # Update progress bar width
        ratio = remaining / total if total > 0 else 0
        self._bar.place(x=0, y=0, relwidth=ratio, height=3)

        if remaining <= 0:
            self._do_dismiss()
            return

        self._countdown_job = self._root.after(
            1000, self._tick_countdown, remaining - 1, total
        )

    # ------------------------------------------------------------------
    # Private — Fade animation
    # ------------------------------------------------------------------

    def _fade_in(self, step: int = 0) -> None:
        if not self._window or not self._window.winfo_exists():
            self._fade_job = None
            return
        try:
            alpha = step / FADE_STEPS
            self._window.attributes("-alpha", min(alpha, 0.95))
            if step < FADE_STEPS:
                self._fade_job = self._root.after(FADE_DELAY, self._fade_in, step + 1)
            else:
                self._fade_job = None
        except tk.TclError:
            self._fade_job = None

    def _fade_out(self, step: int = FADE_STEPS) -> None:
        if not self._window or not self._window.winfo_exists():
            self._window = None
            self._fade_job = None
            return
        try:
            alpha = step / FADE_STEPS * 0.95
            self._window.attributes("-alpha", max(alpha, 0.0))
            if step > 0:
                self._fade_job = self._root.after(FADE_DELAY, self._fade_out, step - 1)
            else:
                self._destroy_window_immediately()
        except tk.TclError:
            self._destroy_window_immediately()

    # ------------------------------------------------------------------
    # Private — Actions
    # ------------------------------------------------------------------

    def _on_autofill(self) -> None:
        if self._action_taken:
            return
        self._action_taken = True
        code = self._otp_code
        cb = self._autofill_cb
        target_hwnd = self._target_hwnd
        # Destroy immediately so focus returns cleanly to target input before paste
        self._destroy_window_immediately()
        if cb and code:
            def _dispatch():
                try:
                    params = inspect.signature(cb).parameters
                    if "target_hwnd" in params or len(params) >= 2:
                        cb(code, target_hwnd)
                        return
                except Exception:
                    pass
                cb(code)

            threading.Thread(
                target=_dispatch,
                name="AutofillWorker",
                daemon=True,
            ).start()

    def _on_copy(self) -> None:
        from src.security.clipboard_guard import copy_otp_to_clipboard
        copy_otp_to_clipboard(
            self._otp_code,
            wipe_after_seconds=self._config.clipboard_clear_delay_seconds,
        )
        if self._copy_btn and self._copy_btn.winfo_exists():
            self._copy_btn.configure(text="✓ Copied!", fg=_FG_OTP)
            if self._copy_reset_job:
                try:
                    self._root.after_cancel(self._copy_reset_job)
                except Exception:
                    pass
            self._copy_reset_job = self._root.after(1400, self._reset_copy_btn)

    def _reset_copy_btn(self) -> None:
        self._copy_reset_job = None
        if self._copy_btn and self._copy_btn.winfo_exists():
            try:
                self._copy_btn.configure(text="📋 Copy", fg=_FG)
            except tk.TclError:
                pass

    def _toggle_reveal(self) -> None:
        self._otp_revealed = not self._otp_revealed
        self._otp_var.set(self._display_code())
        self._reveal_btn_var.set("👁 Hide" if self._otp_revealed else "👁 Show")

    def _display_code(self) -> str:
        if self._otp_revealed:
            return self._otp_code
        return "●" * len(self._otp_code)

    # ------------------------------------------------------------------
    # Private — Drag to reposition
    # ------------------------------------------------------------------

    def _start_drag(self, event: tk.Event) -> None:
        self._drag_x = event.x_root
        self._drag_y = event.y_root
        self._win_x = self._window.winfo_x()
        self._win_y = self._window.winfo_y()

    def _do_drag(self, event: tk.Event) -> None:
        if not self._window:
            return
        dx = event.x_root - self._drag_x
        dy = event.y_root - self._drag_y
        new_x = self._win_x + dx
        new_y = self._win_y + dy
        self._window.geometry(f"+{new_x}+{new_y}")

    # ------------------------------------------------------------------
    # Private — Utilities
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_service_name(sender: str, subject: str) -> str:
        """
        Try to extract a friendly service name from the sender field.
        "Google <noreply@accounts.google.com>" → "Google"
        """
        import re
        # Try "Display Name <email>"
        match = re.match(r'^"?([^"<]{2,40})"?\s*<', sender)
        if match:
            name = match.group(1).strip()
            if name and len(name) < 40:
                return name
        # Try domain from email
        email_match = re.search(r'@([\w.\-]+)', sender)
        if email_match:
            domain = email_match.group(1)
            # e.g. accounts.google.com → Google
            parts = domain.split(".")
            if len(parts) >= 2:
                return parts[-2].capitalize()
        return "New OTP"
