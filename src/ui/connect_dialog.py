"""
ui/connect_dialog.py — Matte Charcoal + Teal Quick Connect & OAuth Dialog
==========================================================================
Presents a clean, high-contrast desktop modal for connecting an email account:
  - Quick Connect (Recommended): Email + App Password over direct TLS IMAP
    with whitespace stripping, Show/Hide password toggle, domain auto-detection,
    background thread validation (zero UI freezes), and concise 3-step guide.
  - Advanced (Google Cloud OAuth): Launches the existing OAuth sign-in flow.
"""

from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
import webbrowser
from typing import Callable, Optional

from src.core.imap_listener import infer_imap_settings, test_imap_connection
from src.security.credential_manager import strip_app_password

logger = logging.getLogger(__name__)

# Shared Matte Charcoal / Slate + Teal / Aqua Palette
_BG = "#11161F"
_HEADER_BG = "#0D1219"
_CARD = "#18202C"
_CARD_ELEVATED = "#1E293B"
_INPUT_BG = "#0D1219"
_BORDER = "#263244"
_DIVIDER = "#232F40"
_FG = "#F1F5F9"
_FG_DIM = "#94A3B8"
_FG_SUBTLE = "#64748B"
_ACCENT = "#14B8A6"
_ACCENT_HOVER = "#0D9488"
_AQUA = "#2DD4BF"
_TEAL_SURFACE = "#13292C"
_TEAL_BORDER = "#1E4E4B"
_ERR_BG = "#2A151B"
_ERR_BORDER = "#6E2834"
_ERR_FG = "#FCA5A5"

GOOGLE_APP_PASSWORDS_URL = "https://myaccount.google.com/apppasswords"


class ConnectDialog:
    """
    Modal dialog for Quick Connect (IMAP + App Password) and Advanced OAuth.
    All IMAP connectivity checks run on a daemon worker thread and marshal
    results back onto the Tk main thread via `after(0, ...)`.
    """

    def __init__(
        self,
        parent: tk.Misc,
        on_quick_connect: Optional[Callable[[str, str, str, int], None]] = None,
        on_oauth_connect: Optional[Callable[[], None]] = None,
        initial_tab: str = "quick",
        initial_email: str = "",
        connection_tester: Optional[Callable[..., tuple[bool, str]]] = None,
    ):
        self._parent = parent
        self._on_quick_connect = on_quick_connect
        self._on_oauth_connect = on_oauth_connect
        self._initial_tab = initial_tab if initial_tab in ("quick", "oauth") else "quick"
        self._initial_email = (initial_email or "").strip()
        self._connection_tester = connection_tester or test_imap_connection

        self._win: Optional[tk.Toplevel] = None
        self._testing_lock = threading.Lock()
        self._is_testing = False
        self._result_queue: queue.SimpleQueue = queue.SimpleQueue()
        self._active_tab = self._initial_tab
        self._show_password = False
        self._advanced_server_open = False
        self._host_manually_edited = False

        # Dynamic widgets / variables populated in show()
        self._email_var: Optional[tk.StringVar] = None
        self._pw_var: Optional[tk.StringVar] = None
        self._host_var: Optional[tk.StringVar] = None
        self._port_var: Optional[tk.StringVar] = None
        self._pw_entry: Optional[tk.Entry] = None
        self._toggle_pw_btn: Optional[tk.Button] = None
        self._server_summary_lbl: Optional[tk.Label] = None
        self._server_fields_frame: Optional[tk.Frame] = None
        self._status_frame: Optional[tk.Frame] = None
        self._status_lbl: Optional[tk.Label] = None
        self._submit_btn: Optional[tk.Button] = None
        self._tab_quick_btn: Optional[tk.Button] = None
        self._tab_oauth_btn: Optional[tk.Button] = None
        self._body_quick: Optional[tk.Frame] = None
        self._body_oauth: Optional[tk.Frame] = None

    def is_open(self) -> bool:
        return self._win is not None and self._win.winfo_exists()

    def focus(self) -> None:
        if self._win and self._win.winfo_exists():
            try:
                self._win.deiconify()
                self._win.lift()
                self._win.focus_force()
            except tk.TclError:
                pass

    def show(self) -> None:
        if self.is_open():
            self.focus()
            return

        win = tk.Toplevel(self._parent)
        self._win = win
        win.title("QuickOTP — Connect Email Account")
        win.configure(bg=_BG)
        win.resizable(False, False)
        try:
            from src.ui.branding import APP_ICON_ICO
            if APP_ICON_ICO.exists():
                win.iconbitmap(str(APP_ICON_ICO))
        except Exception:
            pass

        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())

        self._email_var = tk.StringVar(value=self._initial_email)
        self._pw_var = tk.StringVar(value="")
        init_host, init_port = infer_imap_settings(self._initial_email or "user@gmail.com")
        self._host_var = tk.StringVar(value=init_host)
        self._port_var = tk.StringVar(value=str(init_port))

        self._build_ui(win)
        self._switch_tab(self._initial_tab)

        win.update_idletasks()
        w = 500
        h = win.winfo_reqheight()
        try:
            sw = win.winfo_screenwidth()
            sh = win.winfo_screenheight()
            x = max(24, (sw - w) // 2)
            y = max(24, (sh - h) // 2)
            win.geometry(f"{w}x{h}+{x}+{y}")
        except tk.TclError:
            win.geometry(f"{w}x{h}")

        win.transient(self._parent)
        win.grab_set()
        self.focus()

    def close(self) -> None:
        if self._win and self._win.winfo_exists():
            try:
                self._win.grab_release()
            except Exception:
                pass
            try:
                self._win.destroy()
            except Exception:
                pass
        self._win = None
        self._email_var = None
        self._pw_var = None
        self._host_var = None
        self._port_var = None

    # ------------------------------------------------------------------
    # Layout Construction
    # ------------------------------------------------------------------

    def _build_ui(self, win: tk.Toplevel) -> None:
        # Matte Obsidian Header
        header = tk.Frame(win, bg=_HEADER_BG, padx=22, pady=16)
        header.pack(fill=tk.X)
        tk.Label(
            header,
            text="Connect Your Email",
            bg=_HEADER_BG,
            fg=_FG,
            font=("Segoe UI Semibold", 13),
        ).pack(anchor=tk.W)
        tk.Label(
            header,
            text="Runs privately on your PC — direct encrypted connection, zero shared servers.",
            bg=_HEADER_BG,
            fg=_FG_DIM,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(2, 0))

        tk.Frame(win, bg=_BORDER, height=1).pack(fill=tk.X)

        # Segmented Mode Tabs
        seg_wrap = tk.Frame(win, bg=_BG, padx=22, pady=14)
        seg_wrap.pack(fill=tk.X)
        seg_bar = tk.Frame(
            seg_wrap,
            bg=_CARD,
            padx=4,
            pady=4,
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        seg_bar.pack(fill=tk.X)

        self._tab_quick_btn = tk.Button(
            seg_bar,
            text="Quick Connect  •  Recommended",
            font=("Segoe UI Semibold", 9),
            bd=0,
            highlightthickness=0,
            pady=7,
            cursor="hand2",
            command=lambda: self._switch_tab("quick"),
        )
        self._tab_quick_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 3))

        self._tab_oauth_btn = tk.Button(
            seg_bar,
            text="Advanced (Google Cloud)",
            font=("Segoe UI Semibold", 9),
            bd=0,
            highlightthickness=0,
            pady=7,
            cursor="hand2",
            command=lambda: self._switch_tab("oauth"),
        )
        self._tab_oauth_btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(3, 0))

        # Content area
        content = tk.Frame(win, bg=_BG, padx=22)
        content.pack(fill=tk.BOTH, expand=True, pady=(0, 18))

        self._body_quick = tk.Frame(content, bg=_BG)
        self._build_quick_tab(self._body_quick)

        self._body_oauth = tk.Frame(content, bg=_BG)
        self._build_oauth_tab(self._body_oauth)

    def _build_quick_tab(self, parent: tk.Frame) -> None:
        # Concise 3-step App Password micro-guide card
        guide = tk.Frame(
            parent,
            bg=_TEAL_SURFACE,
            padx=14,
            pady=11,
            highlightbackground=_TEAL_BORDER,
            highlightthickness=1,
        )
        guide.pack(fill=tk.X, pady=(0, 14))

        top_row = tk.Frame(guide, bg=_TEAL_SURFACE)
        top_row.pack(fill=tk.X)
        tk.Label(
            top_row,
            text="HOW TO GET A GMAIL APP PASSWORD (30 SECONDS)",
            bg=_TEAL_SURFACE,
            fg=_AQUA,
            font=("Segoe UI Semibold", 8),
        ).pack(side=tk.LEFT)

        link_btn = tk.Button(
            top_row,
            text="Open Google App Passwords ↗",
            bg=_CARD,
            fg=_AQUA,
            font=("Segoe UI Semibold", 8),
            bd=0,
            highlightthickness=1,
            highlightbackground=_TEAL_BORDER,
            padx=8,
            pady=2,
            cursor="hand2",
            activebackground=_CARD_ELEVATED,
            activeforeground=_FG,
            command=lambda: webbrowser.open(GOOGLE_APP_PASSWORDS_URL),
        )
        link_btn.pack(side=tk.RIGHT)

        steps_text = (
            "1. Enable 2-Step Verification on your Google account.\n"
            "2. Open App Passwords, type \"QuickOTP\", and copy the 16-character code.\n"
            "3. Paste your email and code below — spaces are removed automatically."
        )
        tk.Label(
            guide,
            text=steps_text,
            bg=_TEAL_SURFACE,
            fg=_FG,
            font=("Segoe UI", 8),
            justify=tk.LEFT,
            anchor="w",
        ).pack(fill=tk.X, pady=(6, 0))

        # Credentials Form Card
        form = tk.Frame(
            parent,
            bg=_CARD,
            padx=16,
            pady=14,
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        form.pack(fill=tk.X)

        tk.Label(
            form,
            text="EMAIL ADDRESS",
            bg=_CARD,
            fg=_FG_DIM,
            font=("Segoe UI Semibold", 8),
        ).pack(anchor=tk.W)

        email_entry = tk.Entry(
            form,
            textvariable=self._email_var,
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_AQUA,
            font=("Segoe UI", 10),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            highlightcolor=_ACCENT,
        )
        email_entry.pack(fill=tk.X, ipady=7, pady=(5, 12))
        email_entry.bind("<KeyRelease>", lambda _e: self._on_email_changed())

        tk.Label(
            form,
            text="APP PASSWORD",
            bg=_CARD,
            fg=_FG_DIM,
            font=("Segoe UI Semibold", 8),
        ).pack(anchor=tk.W)

        pw_row = tk.Frame(form, bg=_CARD)
        pw_row.pack(fill=tk.X, pady=(5, 10))

        self._pw_entry = tk.Entry(
            pw_row,
            textvariable=self._pw_var,
            show="•",
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_AQUA,
            font=("Consolas", 10),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            highlightcolor=_ACCENT,
        )
        self._pw_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=7)
        self._pw_entry.bind("<Return>", lambda _e: self._on_submit_quick())

        self._toggle_pw_btn = tk.Button(
            pw_row,
            text="Show",
            bg=_CARD_ELEVATED,
            fg=_FG_DIM,
            font=("Segoe UI Semibold", 8),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            padx=10,
            pady=7,
            cursor="hand2",
            activebackground="#334155",
            activeforeground=_FG,
            command=self._toggle_password_visibility,
        )
        self._toggle_pw_btn.pack(side=tk.LEFT, padx=(6, 0))

        # Collapsible Server Settings Row
        srv_header = tk.Frame(form, bg=_CARD, cursor="hand2")
        srv_header.pack(fill=tk.X, pady=(2, 0))
        self._server_summary_lbl = tk.Label(
            srv_header,
            text=f"▸ IMAP Server: {self._host_var.get()}:{self._port_var.get()}  (Auto-detected • Change)",
            bg=_CARD,
            fg=_FG_SUBTLE,
            font=("Segoe UI", 8),
            cursor="hand2",
        )
        self._server_summary_lbl.pack(anchor=tk.W)
        self._server_summary_lbl.bind("<Button-1>", lambda _e: self._toggle_server_fields())

        self._server_fields_frame = tk.Frame(form, bg=_CARD, pady=8)
        host_col = tk.Frame(self._server_fields_frame, bg=_CARD)
        host_col.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 8))
        tk.Label(host_col, text="IMAP HOST", bg=_CARD, fg=_FG_SUBTLE, font=("Segoe UI Semibold", 7)).pack(anchor=tk.W)
        host_entry = tk.Entry(
            host_col,
            textvariable=self._host_var,
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_AQUA,
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            highlightcolor=_ACCENT,
        )
        host_entry.pack(fill=tk.X, ipady=5, pady=(3, 0))
        host_entry.bind("<KeyRelease>", lambda _e: setattr(self, "_host_manually_edited", True))

        port_col = tk.Frame(self._server_fields_frame, bg=_CARD, width=82)
        port_col.pack(side=tk.LEFT)
        tk.Label(port_col, text="SSL PORT", bg=_CARD, fg=_FG_SUBTLE, font=("Segoe UI Semibold", 7)).pack(anchor=tk.W)
        tk.Entry(
            port_col,
            textvariable=self._port_var,
            bg=_INPUT_BG,
            fg=_FG,
            insertbackground=_AQUA,
            font=("Segoe UI", 9),
            width=8,
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            highlightcolor=_ACCENT,
        ).pack(ipady=5, pady=(3, 0))

        # Inline status feedback box (hidden until needed)
        self._status_frame = tk.Frame(
            parent,
            bg=_ERR_BG,
            padx=12,
            pady=9,
            highlightbackground=_ERR_BORDER,
            highlightthickness=1,
        )
        self._status_lbl = tk.Label(
            self._status_frame,
            text="",
            bg=_ERR_BG,
            fg=_ERR_FG,
            font=("Segoe UI", 8),
            justify=tk.LEFT,
            wraplength=425,
            anchor="w",
        )
        self._status_lbl.pack(fill=tk.X)

        # Action row
        actions = tk.Frame(parent, bg=_BG)
        actions.pack(fill=tk.X, pady=(14, 0))

        cancel_btn = tk.Button(
            actions,
            text="Cancel",
            bg=_CARD,
            fg=_FG_DIM,
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            padx=16,
            pady=9,
            cursor="hand2",
            activebackground=_CARD_ELEVATED,
            activeforeground=_FG,
            command=self.close,
        )
        cancel_btn.pack(side=tk.RIGHT, padx=(8, 0))

        self._submit_btn = tk.Button(
            actions,
            text="Test & Connect Account",
            bg=_ACCENT,
            fg="#0D1219",
            font=("Segoe UI Semibold", 10),
            bd=0,
            highlightthickness=0,
            padx=18,
            pady=9,
            cursor="hand2",
            activebackground=_ACCENT_HOVER,
            activeforeground="white",
            command=self._on_submit_quick,
        )
        self._submit_btn.pack(side=tk.RIGHT)

    def _build_oauth_tab(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=_CARD,
            padx=18,
            pady=16,
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        card.pack(fill=tk.X)

        tk.Label(
            card,
            text="Google Cloud OAuth + Pub/Sub (Advanced)",
            bg=_CARD,
            fg=_FG,
            font=("Segoe UI Semibold", 10),
        ).pack(anchor=tk.W)
        tk.Label(
            card,
            text=(
                "Use this mode if you have configured your own Google Cloud project,\n"
                "Pub/Sub topic/subscription, and config/oauth_client.json.\n"
                "Google will open your browser and require account verification."
            ),
            bg=_CARD,
            fg=_FG_DIM,
            font=("Segoe UI", 9),
            justify=tk.LEFT,
        ).pack(anchor=tk.W, pady=(6, 14))

        btn_row = tk.Frame(card, bg=_CARD)
        btn_row.pack(fill=tk.X)

        oauth_btn = tk.Button(
            btn_row,
            text="🌐  Sign In with Google (OAuth)",
            bg=_ACCENT,
            fg="#0D1219",
            font=("Segoe UI Semibold", 10),
            bd=0,
            highlightthickness=0,
            padx=18,
            pady=9,
            cursor="hand2",
            activebackground=_ACCENT_HOVER,
            activeforeground="white",
            command=self._on_trigger_oauth,
        )
        oauth_btn.pack(side=tk.LEFT)

        cancel_btn = tk.Button(
            btn_row,
            text="Cancel",
            bg=_CARD_ELEVATED,
            fg=_FG_DIM,
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            padx=14,
            pady=9,
            cursor="hand2",
            command=self.close,
        )
        cancel_btn.pack(side=tk.RIGHT)

    # ------------------------------------------------------------------
    # Behavior & State Helpers
    # ------------------------------------------------------------------

    def _switch_tab(self, tab: str) -> None:
        self._active_tab = tab
        if self._body_quick and self._body_oauth:
            self._body_quick.pack_forget()
            self._body_oauth.pack_forget()
            if tab == "quick":
                self._body_quick.pack(fill=tk.BOTH, expand=True)
            else:
                self._body_oauth.pack(fill=tk.BOTH, expand=True)

        if self._tab_quick_btn and self._tab_oauth_btn:
            if tab == "quick":
                self._tab_quick_btn.configure(bg=_CARD_ELEVATED, fg=_AQUA)
                self._tab_oauth_btn.configure(bg=_CARD, fg=_FG_DIM)
            else:
                self._tab_quick_btn.configure(bg=_CARD, fg=_FG_DIM)
                self._tab_oauth_btn.configure(bg=_CARD_ELEVATED, fg=_AQUA)
        self._resize_to_fit()

    def _resize_to_fit(self) -> None:
        if not self.is_open():
            return
        try:
            self._win.update_idletasks()
            self._win.geometry(f"500x{self._win.winfo_reqheight()}")
        except tk.TclError:
            pass

    def _on_email_changed(self) -> None:
        if self._host_manually_edited or not self._email_var or not self._host_var or not self._port_var:
            return
        host, port = infer_imap_settings(self._email_var.get())
        self._host_var.set(host)
        self._port_var.set(str(port))
        if self._server_summary_lbl:
            arrow = "▾" if self._advanced_server_open else "▸"
            self._server_summary_lbl.configure(
                text=f"{arrow} IMAP Server: {host}:{port}  (Auto-detected • Change)"
            )

    def _toggle_server_fields(self) -> None:
        self._advanced_server_open = not self._advanced_server_open
        if self._server_fields_frame and self._server_summary_lbl:
            host = self._host_var.get() if self._host_var else "imap.gmail.com"
            port = self._port_var.get() if self._port_var else "993"
            if self._advanced_server_open:
                self._server_fields_frame.pack(fill=tk.X)
                self._server_summary_lbl.configure(text=f"▾ IMAP Server: {host}:{port}")
            else:
                self._server_fields_frame.pack_forget()
                self._server_summary_lbl.configure(text=f"▸ IMAP Server: {host}:{port}  (Auto-detected • Change)")
        self._resize_to_fit()

    def _toggle_password_visibility(self) -> None:
        self._show_password = not self._show_password
        if self._pw_entry and self._toggle_pw_btn:
            self._pw_entry.configure(show="" if self._show_password else "•")
            self._toggle_pw_btn.configure(text="Hide" if self._show_password else "Show")

    def _set_status(self, message: str, is_error: bool = False) -> None:
        if not self._status_frame or not self._status_lbl:
            return
        if not message:
            self._status_frame.pack_forget()
            self._resize_to_fit()
            return
        if is_error:
            bg, border, fg = _ERR_BG, _ERR_BORDER, _ERR_FG
        else:
            bg, border, fg = _TEAL_SURFACE, _TEAL_BORDER, _AQUA
        self._status_frame.configure(bg=bg, highlightbackground=border)
        self._status_lbl.configure(text=message, bg=bg, fg=fg)
        self._status_frame.pack(fill=tk.X, pady=(10, 0))
        self._resize_to_fit()

    def _set_busy(self, busy: bool) -> None:
        with self._testing_lock:
            self._is_testing = busy
        if self._submit_btn and self.is_open():
            self._submit_btn.configure(
                state=tk.DISABLED if busy else tk.NORMAL,
                text="Verifying TLS Connection..." if busy else "Test & Connect Account",
            )

    def _on_submit_quick(self) -> None:
        with self._testing_lock:
            if self._is_testing:
                return

        email_addr = (self._email_var.get() if self._email_var else "").strip().lower()
        clean_pw = strip_app_password(self._pw_var.get() if self._pw_var else "")
        host = (self._host_var.get() if self._host_var else "").strip().lower()
        port_raw = (self._port_var.get() if self._port_var else "993").strip()

        if not email_addr or "@" not in email_addr:
            self._set_status("Enter a valid email address.", is_error=True)
            return
        if not clean_pw:
            self._set_status("Paste your App Password (spaces are trimmed automatically).", is_error=True)
            return

        default_host, default_port = infer_imap_settings(email_addr)
        resolved_host = host or default_host
        try:
            resolved_port = int(port_raw or default_port)
        except ValueError:
            self._set_status("IMAP SSL port must be a valid number (usually 993).", is_error=True)
            return

        # Normalize displayed fields cleanly
        if self._pw_var is not None:
            self._pw_var.set(clean_pw)

        self._set_busy(True)
        self._set_status(f"Testing encrypted IMAP connection to {resolved_host}:{resolved_port}...", is_error=False)

        tester = self._connection_tester
        result_queue = self._result_queue

        def _worker():
            ok, msg = False, "Connection failed."
            try:
                ok, msg = tester(
                    email_addr, clean_pw, host=resolved_host, port=resolved_port
                )
            except Exception as exc:
                logger.error("Unexpected error testing IMAP connection: %s", exc, exc_info=True)
                ok, msg = False, f"Unexpected error: {exc}"
            finally:
                result_queue.put((ok, msg, email_addr, clean_pw, resolved_host, resolved_port))

        threading.Thread(target=_worker, name="ImapTestWorker", daemon=True).start()
        if self._win and self.is_open():
            self._win.after(15, self._poll_results)

    def _poll_results(self) -> None:
        if not self.is_open():
            return
        try:
            result = self._result_queue.get_nowait()
        except queue.Empty:
            if self._is_testing and self.is_open():
                try:
                    self._win.after(20, self._poll_results)
                except Exception:
                    pass
            return
        self._on_test_finished(*result)

    def _on_test_finished(
        self,
        ok: bool,
        msg: str,
        email_addr: str,
        clean_pw: str,
        host: str,
        port: int,
    ) -> None:
        self._set_busy(False)
        if not ok:
            if self.is_open():
                self._set_status(msg, is_error=True)
            return

        try:
            if self._on_quick_connect:
                self._on_quick_connect(email_addr, clean_pw, host, port)
        except Exception as exc:
            logger.error("Failed saving Quick Connect credentials: %s", exc, exc_info=True)
            if self.is_open():
                self._set_status(f"Connected, but failed to save credentials: {exc}", is_error=True)
            return

        self.close()

    def _on_trigger_oauth(self) -> None:
        cb = self._on_oauth_connect
        self.close()
        if cb:
            cb()
