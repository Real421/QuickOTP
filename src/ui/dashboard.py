"""
ui/dashboard.py — QuickOTP Matte Dashboard & Settings Window
=============================================================
Refined matte Charcoal / Slate Black + Teal / Aqua design inspired by
the QuickOTP Shield & Pulse logo:
  - Soft matte surfaces with subtle 1px hairline borders (zero gloss/glare)
  - Interactive top-right profile pill, hover tooltip & account-switcher dropdown
  - Working Play/Pause Listening toggle synced with the system tray
  - Non-blocking OAuth status banner with instant Cancel Sign-In
  - Recent OTP history, Settings, and Google Cloud Setup Guide tabs
"""

from __future__ import annotations
import logging
import tkinter as tk
from tkinter import messagebox
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Matte Charcoal / Slate + Teal / Aqua Design Tokens
_BG = "#11161F"            # Deep matte charcoal canvas
_HEADER_BG = "#0D1219"     # Matte obsidian header
_CARD = "#18202C"          # Matte slate card surface
_CARD_ELEVATED = "#1E293B" # Hover / elevated slate surface
_BORDER = "#263244"        # Subtle 1px hairline border
_DIVIDER = "#232F40"       # Hairline divider inside cards
_FG = "#F1F5F9"            # Soft matte off-white text
_FG_DIM = "#94A3B8"        # Muted slate label text
_FG_SUBTLE = "#64748B"     # Subtle metadata text
_ACCENT = "#14B8A6"        # Matte teal primary accent
_ACCENT_HOVER = "#0D9488"  # Deeper matte teal hover
_AQUA = "#2DD4BF"          # Crisp aqua highlight / active indicator
_TEAL_SURFACE = "#13292C"  # Matte dark-teal banner background
_TEAL_BORDER = "#1E4E4B"   # Matte teal hairline border
_AMBER = "#D97706"         # Calm matte amber (Pause)
_AMBER_HOVER = "#B45309"
_AMBER_TEXT = "#FBBF24"
_GREEN_BTN = "#0D9488"     # Matte teal-emerald (Resume)
_GREEN_HOVER = "#0F766E"
_RED = "#F87171"           # Muted matte rose (Sign Out / Error)


def _bind_button_hover(btn: tk.Button, normal_bg: str, hover_bg: str) -> None:
    """Attach subtle matte hover color feedback to flat tk.Button widgets."""
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover_bg))
    btn.bind("<Leave>", lambda _e: btn.configure(bg=normal_bg))


class DashboardWindow:
    """
    Main dashboard and settings window with matte styling, profile switcher
    dropdown, and live Play/Pause sync with the system tray.
    """

    def __init__(
        self,
        parent: tk.Tk,
        config,
        auth_manager,
        history: list,
        listener=None,
        on_pause_toggle: Optional[Callable[[], bool]] = None,
        on_connect_account: Optional[Callable[[], bool]] = None,
        on_cancel_auth: Optional[Callable[[], bool]] = None,
        on_switch_saved_account: Optional[Callable[..., bool]] = None,
        on_sign_out: Optional[Callable[..., None]] = None,
        on_get_busy_state: Optional[Callable[[], tuple[bool, str]]] = None,
        on_open_connect_dialog: Optional[Callable[[str], None]] = None,
        on_quick_connect: Optional[Callable[..., None]] = None,
    ):
        self._parent = parent
        self._config = config
        self._auth = auth_manager
        self._history = history
        self._listener = listener
        self._on_pause_toggle_cb = on_pause_toggle
        self._on_connect_cb = on_connect_account
        self._on_cancel_auth_cb = on_cancel_auth
        self._on_switch_saved_cb = on_switch_saved_account
        self._on_sign_out_cb = on_sign_out
        self._on_get_busy_state = on_get_busy_state
        self._on_open_connect_dialog_cb = on_open_connect_dialog
        self._on_quick_connect_cb = on_quick_connect

        self._window: Optional[tk.Toplevel] = None
        self._notebook = None
        self._profile_container: Optional[tk.Frame] = None
        self._profile_pill: Optional[tk.Frame] = None
        self._status_tab: Optional[tk.Frame] = None
        self._history_tab: Optional[tk.Frame] = None
        self._tooltip_win: Optional[tk.Toplevel] = None
        self._dropdown_win: Optional[tk.Toplevel] = None
        self._connect_dialog = None
        self._local_busy: bool = False
        self._local_busy_msg: str = ""
        self._header_logo_img = None

    def _get_connection_state(self, include_accounts: bool = False) -> dict:
        from src.core.listener_coordinator import get_connection_state
        return get_connection_state(self._config, self._auth, include_accounts=include_accounts)

    def _is_authenticating(self) -> bool:
        return getattr(self._auth, "is_authenticating", False) is True

    def _get_busy(self) -> tuple[bool, str]:
        if self._on_get_busy_state:
            return self._on_get_busy_state()
        if self._local_busy:
            return True, self._local_busy_msg
        return False, ""

    def show(self, tab_index: int = 0) -> None:
        """Create and display the dashboard window."""
        from src.ui.branding import apply_window_icon
        self._window = win = tk.Toplevel(self._parent)
        win.title("QuickOTP — Dashboard")
        win.geometry("730x615")
        win.configure(bg=_BG)
        win.resizable(True, True)
        win.minsize(620, 500)
        apply_window_icon(win)

        # Hide instead of destroying on close; dismiss floating menus first
        win.protocol("WM_DELETE_WINDOW", self._on_close)
        win.bind("<Button-1>", self._on_window_click, add="+")

        self._build_ui(win)
        self.select_tab(tab_index)

    def is_open(self) -> bool:
        return self._window is not None and self._window.winfo_exists()

    def focus(self) -> None:
        """Restore if hidden/minimized and bring smoothly to the Windows foreground."""
        if not self._window:
            return
        try:
            self._window.deiconify()
            self._window.state("normal")
            self._window.lift()
            # Brief topmost pulse guarantees Windows brings window in front of other apps
            self._window.attributes("-topmost", True)
            self._window.after(60, lambda: self._window and self._window.winfo_exists() and self._window.attributes("-topmost", False))
            self._window.focus_force()
        except tk.TclError:
            pass

    def select_tab(self, tab_index: int) -> None:
        """Switch to the specified notebook tab if valid."""
        if self._notebook is not None:
            try:
                self._notebook.select(tab_index)
            except Exception:
                pass

    def refresh(self) -> None:
        """Re-render dynamic header profile pill, status tab, and history tab in place."""
        if not self.is_open():
            return
        try:
            self._close_dropdown()
            self._hide_tooltip()
            state = self._get_connection_state(include_accounts=False)
            if self._profile_container is not None:
                for child in self._profile_container.winfo_children():
                    child.destroy()
                self._build_profile_pill(self._profile_container, state=state)
            if self._status_tab is not None:
                for child in self._status_tab.winfo_children():
                    child.destroy()
                self._build_status_tab(self._status_tab, state=state)
            if self._history_tab is not None:
                for child in self._history_tab.winfo_children():
                    child.destroy()
                self._build_history_tab(self._history_tab)
        except tk.TclError:
            pass  # Window was closed mid-refresh

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self, win: tk.Toplevel) -> None:
        """Build the matte Dashboard UI."""
        # --- Matte Header Bar ---
        title_frame = tk.Frame(win, bg=_HEADER_BG, pady=12)
        title_frame.pack(fill=tk.X)

        # 1px hairline separator below header
        tk.Frame(win, bg=_BORDER, height=1).pack(fill=tk.X)

        left_box = tk.Frame(title_frame, bg=_HEADER_BG)
        left_box.pack(side=tk.LEFT, padx=18)

        try:
            from PIL import ImageTk
            from src.ui.branding import render_quickotp_image
            self._header_logo_img = ImageTk.PhotoImage(
                render_quickotp_image(size=26, paused=False, connected=True)
            )
            tk.Label(
                left_box,
                image=self._header_logo_img,
                bg=_HEADER_BG,
            ).pack(side=tk.LEFT, padx=(0, 10))
        except Exception:
            pass

        brand_stack = tk.Frame(left_box, bg=_HEADER_BG)
        brand_stack.pack(side=tk.LEFT)

        title_row = tk.Frame(brand_stack, bg=_HEADER_BG)
        title_row.pack(anchor=tk.W)

        tk.Label(
            title_row,
            text="QuickOTP",
            bg=_HEADER_BG,
            fg=_FG,
            font=("Segoe UI", 14, "bold"),
        ).pack(side=tk.LEFT)

        tk.Label(
            brand_stack,
            text="Private local OTP detection & one-click autofill",
            bg=_HEADER_BG,
            fg=_FG_DIM,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W, pady=(1, 0))

        # Top-right interactive matte profile pill
        self._profile_container = tk.Frame(title_frame, bg=_HEADER_BG)
        self._profile_container.pack(side=tk.RIGHT, padx=18)
        self._build_profile_pill(self._profile_container)

        # --- Matte Notebook / Tab Container ---
        notebook_frame = tk.Frame(win, bg=_BG)
        notebook_frame.pack(fill=tk.BOTH, expand=True, padx=18, pady=14)

        try:
            import tkinter.ttk as ttk
            style = ttk.Style()
            style.theme_use("clam")
            style.configure(
                "Matte.TNotebook",
                background=_BG,
                borderwidth=0,
                tabmargins=[0, 0, 0, 6],
            )
            style.configure(
                "Matte.TNotebook.Tab",
                background=_CARD,
                foreground=_FG_DIM,
                padding=[14, 7],
                borderwidth=0,
                focuscolor=_BG,
                font=("Segoe UI Semibold", 9),
            )
            style.map(
                "Matte.TNotebook.Tab",
                background=[("selected", _CARD_ELEVATED), ("active", _CARD_ELEVATED)],
                foreground=[("selected", _AQUA), ("active", _FG)],
            )

            nb = ttk.Notebook(notebook_frame, style="Matte.TNotebook")
            nb.pack(fill=tk.BOTH, expand=True)
            self._notebook = nb

            # Tab 1: Status
            tab_status = tk.Frame(nb, bg=_BG, padx=4, pady=10)
            nb.add(tab_status, text="  Status  ")
            self._status_tab = tab_status
            self._build_status_tab(tab_status)

            # Tab 2: History
            tab_history = tk.Frame(nb, bg=_BG, padx=4, pady=10)
            nb.add(tab_history, text="  OTP History  ")
            self._history_tab = tab_history
            self._build_history_tab(tab_history)

            # Tab 3: Settings
            tab_settings = tk.Frame(nb, bg=_BG, padx=4, pady=10)
            nb.add(tab_settings, text="  Settings  ")
            self._build_settings_tab(tab_settings)

            # Tab 4: Setup Guide
            tab_guide = tk.Frame(nb, bg=_BG, padx=4, pady=10)
            nb.add(tab_guide, text="  Setup Guide  ")
            self._build_guide_tab(tab_guide)

        except Exception as exc:
            logger.warning("Notebook creation failed: %s", exc)
            tk.Label(
                notebook_frame,
                text="Dashboard loaded (simplified mode)",
                bg=_BG,
                fg=_FG_DIM,
            ).pack()

    # ------------------------------------------------------------------
    # Top-Right Matte Profile Avatar Pill, Hover Tooltip & Dropdown
    # ------------------------------------------------------------------

    def _build_profile_pill(self, parent: tk.Frame, state: Optional[dict] = None) -> None:
        state = state or self._get_connection_state(include_accounts=False)
        is_auth = state["connected"]
        email = state["email"]
        initial = email[0].upper() if email else "?"
        display_name = email if len(email) <= 26 else f"{email[:23]}..."
        if not is_auth:
            display_name = "Not Connected"

        pill = tk.Frame(
            parent,
            bg=_CARD,
            padx=9,
            pady=5,
            cursor="hand2",
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        pill.pack()
        self._profile_pill = pill

        avatar_bg = _ACCENT if is_auth else "#334155"
        avatar_fg = "#0D1219" if is_auth else _FG
        avatar = tk.Label(
            pill,
            text=initial,
            bg=avatar_bg,
            fg=avatar_fg,
            font=("Segoe UI Semibold", 9),
            width=2,
            padx=2,
            pady=1,
            cursor="hand2",
        )
        avatar.pack(side=tk.LEFT, padx=(0, 7))

        name_lbl = tk.Label(
            pill,
            text=display_name,
            bg=_CARD,
            fg=_FG if is_auth else _FG_DIM,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        name_lbl.pack(side=tk.LEFT)

        arrow_lbl = tk.Label(
            pill,
            text=" ▾",
            bg=_CARD,
            fg=_FG_SUBTLE,
            font=("Segoe UI", 9),
            cursor="hand2",
        )
        arrow_lbl.pack(side=tk.LEFT)

        def on_enter(_e):
            pill.configure(bg=_CARD_ELEVATED, highlightbackground="#334155")
            name_lbl.configure(bg=_CARD_ELEVATED)
            arrow_lbl.configure(bg=_CARD_ELEVATED)
            self._show_tooltip()

        def on_leave(_e):
            pill.configure(bg=_CARD, highlightbackground=_BORDER)
            name_lbl.configure(bg=_CARD)
            arrow_lbl.configure(bg=_CARD)
            self._hide_tooltip()

        def on_click(_e):
            self._hide_tooltip()
            self._toggle_profile_dropdown()
            return "break"

        for widget in (pill, avatar, name_lbl, arrow_lbl):
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
            widget.bind("<Button-1>", on_click)

    def _show_tooltip(self) -> None:
        """Show a matte tooltip with active email, mode, and connection status."""
        if self._dropdown_win and self._dropdown_win.winfo_exists():
            return
        if self._tooltip_win or not self._profile_pill:
            return

        state = self._get_connection_state(include_accounts=False)
        is_auth = state["connected"]
        is_paused = self._listener is not None and self._listener.is_paused
        if not is_auth:
            line1 = "No email account connected"
            line2 = "Click to connect via Quick Connect or OAuth"
            line2_fg = _FG_DIM
        elif is_paused:
            line1 = state["email"]
            line2 = f"{state['mode_label']} • Paused"
            line2_fg = _AMBER_TEXT
        else:
            line1 = state["email"]
            line2 = f"{state['mode_label']} • Watching"
            line2_fg = _AQUA

        tip = tk.Toplevel(self._window)
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        tip.configure(bg=_BORDER)
        self._tooltip_win = tip

        inner = tk.Frame(tip, bg=_HEADER_BG, padx=11, pady=7)
        inner.pack(padx=1, pady=1)

        tk.Label(inner, text=line1, bg=_HEADER_BG, fg=_FG,
                 font=("Segoe UI Semibold", 8)).pack(anchor=tk.W)
        tk.Label(inner, text=line2, bg=_HEADER_BG, fg=line2_fg,
                 font=("Segoe UI", 8)).pack(anchor=tk.W, pady=(1, 0))

        self._profile_pill.update_idletasks()
        x = self._profile_pill.winfo_rootx()
        y = self._profile_pill.winfo_rooty() + self._profile_pill.winfo_height() + 5
        tip.geometry(f"+{x}+{y}")

    def _hide_tooltip(self) -> None:
        if self._tooltip_win:
            try:
                self._tooltip_win.destroy()
            except Exception:
                pass
            self._tooltip_win = None

    def _toggle_profile_dropdown(self) -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        if self._dropdown_win and self._dropdown_win.winfo_exists():
            self._close_dropdown()
            return
        self._open_profile_dropdown()

    def _open_profile_dropdown(self) -> None:
        """Open the matte account switcher dropdown right below the profile pill."""
        if not self._profile_pill or not self._window:
            return

        menu_win = tk.Toplevel(self._window)
        menu_win.overrideredirect(True)
        menu_win.attributes("-topmost", True)
        menu_win.configure(bg=_BORDER)
        self._dropdown_win = menu_win

        container = tk.Frame(menu_win, bg=_HEADER_BG, padx=6, pady=6)
        container.pack(padx=1, pady=1)

        state = self._get_connection_state(include_accounts=True)
        is_auth = state["connected"]
        active_email = (state["email"] or "").strip().lower()
        active_mode = state["mode"]
        imap_accounts = state["imap_accounts"]
        oauth_accounts = state["oauth_accounts"]

        def add_menu_item(text, command, fg=_FG, badge="", badge_fg=_AQUA, enabled=True):
            row = tk.Frame(
                container,
                bg=_HEADER_BG,
                padx=9,
                pady=6,
                cursor="hand2" if enabled else "arrow",
            )
            row.pack(fill=tk.X)

            if badge:
                b_lbl = tk.Label(
                    row, text=badge, bg=_HEADER_BG, fg=badge_fg,
                    font=("Segoe UI Semibold", 9), width=2, anchor="w",
                )
                b_lbl.pack(side=tk.LEFT)
            else:
                b_lbl = None

            t_lbl = tk.Label(
                row, text=text, bg=_HEADER_BG, fg=fg,
                font=("Segoe UI", 9), anchor="w",
            )
            t_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

            if enabled:
                def hover_in(_e):
                    row.configure(bg=_CARD_ELEVATED)
                    t_lbl.configure(bg=_CARD_ELEVATED)
                    if b_lbl:
                        b_lbl.configure(bg=_CARD_ELEVATED)

                def hover_out(_e):
                    row.configure(bg=_HEADER_BG)
                    t_lbl.configure(bg=_HEADER_BG)
                    if b_lbl:
                        b_lbl.configure(bg=_HEADER_BG)

                def clicked(_e):
                    self._close_dropdown()
                    command()

                for w in (row, t_lbl) + ((b_lbl,) if b_lbl else ()):
                    w.bind("<Enter>", hover_in)
                    w.bind("<Leave>", hover_out)
                    w.bind("<Button-1>", clicked)

        tk.Label(
            container,
            text="CONNECTED ACCOUNTS",
            bg=_HEADER_BG,
            fg=_FG_SUBTLE,
            font=("Segoe UI Semibold", 7),
            padx=9,
            pady=3,
        ).pack(anchor=tk.W)

        if is_auth and active_email:
            mode_tag = "IMAP" if active_mode == "imap" else "OAuth"
            add_menu_item(
                f"{active_email}  ({mode_tag} • Active)",
                command=lambda: None,
                fg=_FG,
                badge="✓",
                badge_fg=_AQUA,
                enabled=False,
            )

        for acc in imap_accounts:
            if active_mode == "imap" and acc == active_email:
                continue
            add_menu_item(
                f"{acc}  (Quick Connect)",
                command=lambda e=acc: self._handle_switch_saved(e, backend="imap"),
                fg=_FG,
                badge="⚡",
                badge_fg=_AQUA,
                enabled=True,
            )

        for acc in oauth_accounts:
            if active_mode == "oauth" and acc == active_email:
                continue
            add_menu_item(
                f"{acc}  (Google OAuth)",
                command=lambda e=acc: self._handle_switch_saved(e, backend="oauth"),
                fg=_FG,
                badge="○",
                badge_fg=_FG_SUBTLE,
                enabled=True,
            )

        has_others = any(
            not (active_mode == "imap" and a == active_email) for a in imap_accounts
        ) or any(
            not (active_mode == "oauth" and a == active_email) for a in oauth_accounts
        )
        if not is_auth and not has_others:
            tk.Label(
                container,
                text="No account signed in",
                bg=_HEADER_BG,
                fg=_FG_SUBTLE,
                font=("Segoe UI", 8, "italic"),
                padx=9,
                pady=4,
            ).pack(anchor=tk.W)

        tk.Frame(container, bg=_DIVIDER, height=1).pack(fill=tk.X, pady=5)

        add_menu_item(
            "+ Add / Connect Email Account",
            command=lambda: self._handle_open_connect_dialog("quick"),
            fg=_AQUA,
            enabled=True,
        )

        if self._is_authenticating():
            add_menu_item(
                "Cancel Pending Sign-In",
                command=self._handle_cancel_auth,
                fg=_AMBER_TEXT,
                badge="✕",
                badge_fg=_AMBER_TEXT,
                enabled=True,
            )

        if is_auth:
            add_menu_item(
                "Sign Out / Remove Account",
                command=lambda: self._handle_sign_out(active_email, backend=active_mode),
                fg=_RED,
                badge="🔓",
                badge_fg=_RED,
                enabled=True,
            )

        self._profile_pill.update_idletasks()
        menu_win.update_idletasks()
        pill_right = self._profile_pill.winfo_rootx() + self._profile_pill.winfo_width()
        menu_w = max(290, menu_win.winfo_reqwidth())
        x = pill_right - menu_w
        y = self._profile_pill.winfo_rooty() + self._profile_pill.winfo_height() + 5
        menu_win.geometry(f"{menu_w}x{menu_win.winfo_reqheight()}+{x}+{y}")

        menu_win.bind("<Escape>", lambda _e: self._close_dropdown())
        menu_win.bind("<FocusOut>", lambda _e: self._window.after(80, self._check_dropdown_focus))
        menu_win.focus_set()

    def _check_dropdown_focus(self) -> None:
        if not self._dropdown_win or not self._dropdown_win.winfo_exists():
            return
        try:
            focused = self._dropdown_win.focus_get()
            if focused is None or focused.winfo_toplevel() != self._dropdown_win:
                self._close_dropdown()
        except Exception:
            self._close_dropdown()

    def _close_dropdown(self) -> None:
        if self._dropdown_win:
            try:
                self._dropdown_win.destroy()
            except Exception:
                pass
            self._dropdown_win = None

    def _on_window_click(self, event: tk.Event) -> None:
        if self._dropdown_win and self._dropdown_win.winfo_exists():
            self._close_dropdown()

    def _on_close(self) -> None:
        self._close_dropdown()
        self._hide_tooltip()
        if self._window:
            self._window.withdraw()

    # ------------------------------------------------------------------
    # Account & Listener Action Handlers (non-blocking)
    # ------------------------------------------------------------------

    def _safe_ui_refresh(self) -> None:
        try:
            self._parent.after(0, self.refresh)
        except Exception:
            pass

    def _handle_open_connect_dialog(self, initial_tab: str = "quick") -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        if self._on_open_connect_dialog_cb:
            self._on_open_connect_dialog_cb(initial_tab)
            return

        from src.ui.connect_dialog import ConnectDialog
        if self._connect_dialog and self._connect_dialog.is_open():
            self._connect_dialog.focus()
            return
        self._connect_dialog = ConnectDialog(
            parent=self._window or self._parent,
            on_quick_connect=self._handle_quick_connect_saved,
            on_oauth_connect=self._handle_connect_account,
            initial_tab=initial_tab,
        )
        self._connect_dialog.show()

    def _handle_quick_connect_saved(
        self,
        email: str,
        app_password: str,
        imap_host: str,
        imap_port: int,
    ) -> None:
        if self._on_quick_connect_cb:
            self._on_quick_connect_cb(email, app_password, imap_host, imap_port)
        else:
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
        self.refresh()

    def _handle_connect_account(self) -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        if self._on_connect_cb:
            self._on_connect_cb()
        else:
            self._auth.authenticate(
                on_complete=lambda _ok: self._safe_ui_refresh(),
                prompt="login select_account",
                supersede=True,
            )
            self.refresh()

    def _handle_cancel_auth(self) -> None:
        if self._on_cancel_auth_cb:
            self._on_cancel_auth_cb()
        else:
            if hasattr(self._auth, "cancel_auth"):
                self._auth.cancel_auth()
            self._local_busy = False
            self._local_busy_msg = ""
            self.refresh()

    def _on_switch_finished(self, ok: bool, email: str) -> None:
        self._local_busy = False
        self._local_busy_msg = ""
        self.refresh()
        if not ok and self.is_open():
            messagebox.showwarning(
                "Account Switch",
                f"Stored credentials for {email} expired or could not be refreshed.\n"
                "Please sign in again using '+ Add / Connect Email Account'.",
                parent=self._window,
            )

    def _handle_switch_saved(self, email: str, backend: Optional[str] = None) -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        if self._on_switch_saved_cb:
            try:
                self._on_switch_saved_cb(email, on_result=self._on_switch_finished, backend=backend)
            except TypeError:
                self._on_switch_saved_cb(email, on_result=self._on_switch_finished)
        else:
            import threading
            self._local_busy = True
            self._local_busy_msg = f"Switching to {email}..."
            self.refresh()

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
                except Exception as exc:
                    logger.error("Error switching account in standalone dashboard: %s", exc, exc_info=True)
                finally:
                    try:
                        self._parent.after(0, lambda r=ok: self._on_switch_finished(r, email))
                    except Exception:
                        pass

            threading.Thread(target=_worker, name="DashSwitchWorker", daemon=True).start()

    def _handle_sign_out(self, email: Optional[str] = None, backend: Optional[str] = None) -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        state = self._get_connection_state(include_accounts=False)
        target_backend = backend or state["mode"]
        target = email or state["email"]
        if not messagebox.askyesno(
            "Sign Out",
            f"Sign out and remove saved credentials for:\n{target}?",
            parent=self._window,
        ):
            return
        if self._on_sign_out_cb:
            try:
                self._on_sign_out_cb(target, backend=target_backend)
            except TypeError:
                self._on_sign_out_cb(target)
        else:
            import threading
            self._local_busy = True
            self._local_busy_msg = "Signing out..."
            self.refresh()

            def _worker():
                try:
                    from src.security.credential_manager import delete_imap_credentials
                    if target_backend == "imap":
                        delete_imap_credentials(target or None)
                        if (self._config.imap_email or "").strip().lower() == (target or "").strip().lower():
                            self._config.imap_email = ""
                        if self._config.auth_mode == "imap":
                            self._config.auth_mode = "auto"
                        self._config.save()
                    else:
                        self._auth.sign_out(email=target)
                        if self._config.auth_mode == "oauth":
                            self._config.auth_mode = "auto"
                            self._config.save()
                    if self._listener is not None:
                        self._listener.reset_watch()
                except Exception as exc:
                    logger.error("Error signing out in standalone dashboard: %s", exc, exc_info=True)
                finally:
                    self._local_busy = False
                    self._local_busy_msg = ""
                    self._safe_ui_refresh()

            threading.Thread(target=_worker, name="DashSignOutWorker", daemon=True).start()

    def _handle_pause_toggle(self) -> None:
        is_busy, _ = self._get_busy()
        if is_busy:
            return
        if self._on_pause_toggle_cb:
            self._on_pause_toggle_cb()
        elif self._listener is not None:
            self._listener.toggle_pause()
            self.refresh()

    # ------------------------------------------------------------------
    # Tabs (Matte Cards + Clean Alignment)
    # ------------------------------------------------------------------

    def _build_status_tab(self, parent: tk.Frame, state: Optional[dict] = None) -> None:
        """Gmail connection status card & live Play/Pause controls."""
        state = state or self._get_connection_state(include_accounts=False)
        is_auth = state["connected"]
        mode = state["mode"]
        is_paused = self._listener is not None and self._listener.is_paused

        # Hero Status Strip for immediate scannability & typographic hierarchy
        hero = tk.Frame(
            parent,
            bg=_TEAL_SURFACE if (is_auth and not is_paused) else _CARD,
            padx=16,
            pady=13,
            highlightbackground=_TEAL_BORDER if (is_auth and not is_paused) else _BORDER,
            highlightthickness=1,
        )
        hero.pack(fill=tk.X, pady=(0, 12))

        hero_bg = _TEAL_SURFACE if (is_auth and not is_paused) else _CARD
        if not is_auth:
            hero_title = "Ready to Connect"
            hero_sub = "Connect your email in 30 seconds with Quick Connect or OAuth."
            hero_fg = _FG
            badge_text = "OFFLINE"
            badge_bg, badge_fg = _CARD_ELEVATED, _FG_DIM
        elif is_paused:
            hero_title = "Listening Paused"
            hero_sub = f"{state['email']}  •  0% idle background power"
            hero_fg = _AMBER_TEXT
            badge_text = "PAUSED"
            badge_bg, badge_fg = "#2D2212", _AMBER_TEXT
        else:
            hero_title = "Watching for OTPs"
            hero_sub = f"{state['email']}  •  Real-time detection active"
            hero_fg = _AQUA
            badge_text = "IMAP IDLE" if mode == "imap" else "PUB/SUB"
            badge_bg, badge_fg = "#0D3B38", _AQUA

        hero_left = tk.Frame(hero, bg=hero_bg)
        hero_left.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Label(
            hero_left,
            text=hero_title,
            bg=hero_bg,
            fg=hero_fg,
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor=tk.W)
        tk.Label(
            hero_left,
            text=hero_sub,
            bg=hero_bg,
            fg=_FG_DIM,
            font=("Segoe UI", 9),
        ).pack(anchor=tk.W, pady=(2, 0))

        tk.Label(
            hero,
            text=badge_text,
            bg=badge_bg,
            fg=badge_fg,
            font=("Segoe UI Semibold", 8),
            padx=10,
            pady=4,
            highlightbackground=_TEAL_BORDER if (is_auth and not is_paused) else _BORDER,
            highlightthickness=1,
        ).pack(side=tk.RIGHT)

        tk.Label(
            parent,
            text="CONNECTION DETAILS",
            bg=_BG,
            fg=_FG_SUBTLE,
            font=("Segoe UI Semibold", 8),
        ).pack(anchor=tk.W, pady=(0, 6))

        # Single cohesive matte card with 1px hairline border and row dividers
        card = tk.Frame(
            parent,
            bg=_CARD,
            highlightbackground=_BORDER,
            highlightthickness=1,
        )
        card.pack(fill=tk.X)

        def add_row(label_text: str, value: str, value_color: str = _FG, last: bool = False):
            r = tk.Frame(card, bg=_CARD)
            r.pack(fill=tk.X, padx=14)
            tk.Label(
                r,
                text=label_text,
                bg=_CARD,
                fg=_FG_DIM,
                font=("Segoe UI", 9),
                width=20,
                anchor="w",
                pady=9,
            ).pack(side=tk.LEFT)
            tk.Label(
                r,
                text=value,
                bg=_CARD,
                fg=value_color,
                font=("Segoe UI Semibold", 9),
                anchor="w",
                pady=9,
            ).pack(side=tk.LEFT, fill=tk.X, expand=True)
            if not last:
                tk.Frame(card, bg=_DIVIDER, height=1).pack(fill=tk.X, padx=14)

        status_text = "●  Connected" if is_auth else "○  Not Connected"
        status_color = _AQUA if is_auth else _RED

        if not is_auth:
            listener_text = "○  Waiting for email connection"
            listener_color = _FG_DIM
        elif is_paused:
            listener_text = "⏸  Paused  •  0% idle power"
            listener_color = _AMBER_TEXT
        elif mode == "imap":
            listener_text = "●  Watching  •  Direct TLS IMAP IDLE"
            listener_color = _AQUA
        else:
            listener_text = "●  Watching  •  Battery-friendly StreamingPull"
            listener_color = _AQUA

        add_row("Account", state["email"] or "—")
        add_row("Connection", status_text, value_color=status_color)
        add_row("Mode", state["mode_label"] if is_auth else "Quick Connect (Ready)", value_color=_FG)
        if mode == "oauth":
            add_row("Listener", listener_text, value_color=listener_color)
            add_row("Pub/Sub Project", self._config.gcp_project_id or "Not configured")
            add_row("Subscription", self._config.pubsub_subscription, last=True)
        else:
            add_row("Listener", listener_text, value_color=listener_color)
            add_row(
                "IMAP Server",
                state["imap_host"] or f"{self._config.imap_host}:{self._config.imap_port} (TLS Auto-detect)",
                value_color=_FG_DIM if not is_auth else _FG,
                last=True,
            )

        # Non-blocking matte banner when browser sign-in is open
        if self._is_authenticating():
            banner = tk.Frame(
                parent,
                bg=_TEAL_SURFACE,
                padx=12,
                pady=9,
                highlightbackground=_TEAL_BORDER,
                highlightthickness=1,
            )
            banner.pack(fill=tk.X, pady=(12, 0))
            tk.Label(
                banner,
                text="🌐  Browser sign-in open — complete login or cancel anytime",
                bg=_TEAL_SURFACE,
                fg=_FG,
                font=("Segoe UI", 9),
            ).pack(side=tk.LEFT)
            cancel_btn = tk.Button(
                banner,
                text="✕  Cancel Sign-In",
                bg=_CARD_ELEVATED,
                fg=_FG,
                font=("Segoe UI Semibold", 8),
                bd=0,
                highlightthickness=0,
                padx=10,
                pady=4,
                cursor="hand2",
                activebackground="#334155",
                activeforeground=_FG,
                command=self._handle_cancel_auth,
            )
            cancel_btn.pack(side=tk.RIGHT)
            _bind_button_hover(cancel_btn, _CARD_ELEVATED, "#334155")

        # Primary matte action buttons
        is_busy, busy_msg = self._get_busy()
        btn_frame = tk.Frame(parent, bg=_BG, pady=16)
        btn_frame.pack(fill=tk.X)

        if is_busy:
            tk.Label(
                btn_frame,
                text=f"⏳  {busy_msg or 'Working...'}",
                bg=_CARD,
                fg=_FG,
                font=("Segoe UI Semibold", 10),
                padx=16,
                pady=9,
                highlightbackground=_BORDER,
                highlightthickness=1,
            ).pack(side=tk.LEFT)
            return

        if not is_auth:
            quick_btn = tk.Button(
                btn_frame,
                text="⚡  Quick Connect Email",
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
                command=lambda: self._handle_open_connect_dialog("quick"),
            )
            quick_btn.pack(side=tk.LEFT, padx=(0, 10))
            _bind_button_hover(quick_btn, _ACCENT, _ACCENT_HOVER)

            conn_btn = tk.Button(
                btn_frame,
                text="🌐  Connect Google Account",
                bg=_CARD,
                fg=_FG,
                font=("Segoe UI", 9),
                bd=0,
                highlightthickness=1,
                highlightbackground=_BORDER,
                padx=14,
                pady=9,
                cursor="hand2",
                activebackground=_CARD_ELEVATED,
                activeforeground=_FG,
                command=self._handle_connect_account,
            )
            conn_btn.pack(side=tk.LEFT)
            _bind_button_hover(conn_btn, _CARD, _CARD_ELEVATED)
        else:
            pause_text = "▶️  Resume Listening" if is_paused else "⏸  Pause Listening"
            pause_bg = _GREEN_BTN if is_paused else _AMBER
            pause_hover = _GREEN_HOVER if is_paused else _AMBER_HOVER

            pause_btn = tk.Button(
                btn_frame,
                text=pause_text,
                bg=pause_bg,
                fg="white",
                font=("Segoe UI Semibold", 10),
                bd=0,
                highlightthickness=0,
                padx=16,
                pady=9,
                cursor="hand2",
                activebackground=pause_hover,
                activeforeground="white",
                command=self._handle_pause_toggle,
            )
            pause_btn.pack(side=tk.LEFT, padx=(0, 10))
            _bind_button_hover(pause_btn, pause_bg, pause_hover)

            switch_btn = tk.Button(
                btn_frame,
                text="🔄  Switch / Add Account",
                bg=_CARD,
                fg=_FG,
                font=("Segoe UI", 9),
                bd=0,
                highlightthickness=1,
                highlightbackground=_BORDER,
                padx=14,
                pady=9,
                cursor="hand2",
                activebackground=_CARD_ELEVATED,
                activeforeground=_FG,
                command=lambda: self._handle_open_connect_dialog("quick"),
            )
            switch_btn.pack(side=tk.LEFT, padx=(0, 10))
            _bind_button_hover(switch_btn, _CARD, _CARD_ELEVATED)

            signout_btn = tk.Button(
                btn_frame,
                text="🔓  Sign Out",
                bg=_CARD,
                fg=_RED,
                font=("Segoe UI", 9),
                bd=0,
                highlightthickness=1,
                highlightbackground=_BORDER,
                padx=14,
                pady=9,
                cursor="hand2",
                activebackground=_CARD_ELEVATED,
                activeforeground=_RED,
                command=self._handle_sign_out,
            )
            signout_btn.pack(side=tk.LEFT)
            _bind_button_hover(signout_btn, _CARD, _CARD_ELEVATED)

    def _build_history_tab(self, parent: tk.Frame) -> None:
        """Matte OTP history list (in-memory only)."""
        tk.Label(
            parent,
            text="RECENT OTP CODES (IN-MEMORY ONLY — NEVER SAVED TO DISK)",
            bg=_BG,
            fg=_FG_SUBTLE,
            font=("Segoe UI Semibold", 8),
        ).pack(anchor=tk.W, pady=(0, 6))

        list_frame = tk.Frame(
            parent,
            bg=_CARD,
            highlightbackground=_BORDER,
            highlightthickness=1,
            padx=2,
            pady=2,
        )
        list_frame.pack(fill=tk.BOTH, expand=True)

        scrollbar = tk.Scrollbar(list_frame)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        listbox = tk.Listbox(
            list_frame,
            bg=_CARD,
            fg=_FG,
            selectbackground=_ACCENT,
            selectforeground="#0D1219",
            font=("Consolas", 10),
            bd=0,
            highlightthickness=0,
            activestyle="none",
            yscrollcommand=scrollbar.set,
        )
        listbox.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        scrollbar.config(command=listbox.yview)

        for entry in self._history:
            ts = entry.get("timestamp", "")[:19].replace("T", " ")
            sender = entry.get("sender", "")[:30]
            code = "●" * len(entry.get("code", ""))
            listbox.insert(tk.END, f" {ts}  │  {sender}  │  {code}")

        if not self._history:
            listbox.insert(tk.END, "  No OTP codes detected yet.")

        clear_btn = tk.Button(
            parent,
            text="🗑  Clear History",
            bg=_CARD,
            fg=_FG,
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            padx=12,
            pady=6,
            cursor="hand2",
            activebackground=_CARD_ELEVATED,
            command=lambda: (self._history.clear(), listbox.delete(0, tk.END)),
        )
        clear_btn.pack(anchor=tk.E, pady=(10, 0))
        _bind_button_hover(clear_btn, _CARD, _CARD_ELEVATED)

    def _build_settings_tab(self, parent: tk.Frame) -> None:
        """Matte user-configurable settings."""
        def section(text):
            tk.Label(
                parent, text=text, bg=_BG, fg=_AQUA,
                font=("Segoe UI Semibold", 8),
            ).pack(anchor=tk.W, pady=(10, 4))

        def toggle_group(items: list[tuple[str, tk.BooleanVar]]):
            card = tk.Frame(
                parent,
                bg=_CARD,
                highlightbackground=_BORDER,
                highlightthickness=1,
            )
            card.pack(fill=tk.X)
            for idx, (label_text, var) in enumerate(items):
                f = tk.Frame(card, bg=_CARD)
                f.pack(fill=tk.X, padx=12)
                tk.Label(
                    f, text=label_text, bg=_CARD, fg=_FG,
                    font=("Segoe UI", 9),
                ).pack(side=tk.LEFT, pady=8)
                tk.Checkbutton(
                    f, variable=var, bg=_CARD, activebackground=_CARD,
                    selectcolor=_ACCENT, fg=_FG, bd=0, highlightthickness=0,
                ).pack(side=tk.RIGHT)
                if idx < len(items) - 1:
                    tk.Frame(card, bg=_DIVIDER, height=1).pack(fill=tk.X, padx=12)

        section("AUTOFILL")
        req_confirm = tk.BooleanVar(value=self._config.require_confirmation)
        prefer_uia = tk.BooleanVar(value=self._config.prefer_uia)
        toggle_group([
            ("Ask for confirmation before autofilling", req_confirm),
            ("Use Windows UI Automation (more precise)", prefer_uia),
        ])

        section("NOTIFICATIONS & PRIVACY")
        notif_sound = tk.BooleanVar(value=self._config.notification_sound)
        show_masked = tk.BooleanVar(value=self._config.show_masked_otp)
        cb_clear = tk.BooleanVar(value=self._config.clipboard_clear_delay_seconds > 0)
        toggle_group([
            ("Play notification sound", notif_sound),
            ("Show masked OTP in popup (●●●●●●)", show_masked),
            ("Auto-clear clipboard after 30 seconds", cb_clear),
        ])

        section("SYSTEM")
        startup = tk.BooleanVar(value=self._config.start_with_windows)
        toggle_group([
            ("Launch silently at Windows startup", startup),
        ])

        def save():
            self._config.require_confirmation = req_confirm.get()
            self._config.prefer_uia = prefer_uia.get()
            self._config.notification_sound = notif_sound.get()
            self._config.show_masked_otp = show_masked.get()
            self._config.clipboard_clear_delay_seconds = 30 if cb_clear.get() else 0
            self._config.start_with_windows = startup.get()
            self._config.save()
            if startup.get():
                self._register_startup()
            else:
                self._unregister_startup()
            messagebox.showinfo("QuickOTP Settings", "Settings saved!", parent=self._window)

        save_btn = tk.Button(
            parent,
            text="💾  Save Settings",
            bg=_ACCENT,
            fg="#0D1219",
            font=("Segoe UI Semibold", 10),
            bd=0,
            highlightthickness=0,
            padx=18,
            pady=8,
            cursor="hand2",
            activebackground=_ACCENT_HOVER,
            activeforeground="white",
            command=save,
        )
        save_btn.pack(anchor=tk.E, pady=14)
        _bind_button_hover(save_btn, _ACCENT, _ACCENT_HOVER)

    def _build_guide_tab(self, parent: tk.Frame) -> None:
        """Clean, scannable 3-step Quick Connect Setup Guide (~30 seconds)."""
        import webbrowser
        from src.ui.connect_dialog import GOOGLE_APP_PASSWORDS_URL

        # Header block with strong typographic hierarchy
        hdr = tk.Frame(parent, bg=_BG)
        hdr.pack(fill=tk.X, pady=(2, 10))

        title_line = tk.Frame(hdr, bg=_BG)
        title_line.pack(fill=tk.X)
        tk.Label(
            title_line,
            text="Quick Connect Setup Guide",
            bg=_BG,
            fg=_FG,
            font=("Segoe UI", 13, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            title_line,
            text="~30 SECONDS",
            bg=_TEAL_SURFACE,
            fg=_AQUA,
            font=("Segoe UI Semibold", 8),
            padx=8,
            pady=2,
            highlightbackground=_TEAL_BORDER,
            highlightthickness=1,
        ).pack(side=tk.LEFT, padx=(10, 0))

        def add_step_card(
            step_num: str,
            title: str,
            body: str,
            btn_text: Optional[str] = None,
            btn_cmd=None,
            accent_btn: bool = False,
        ) -> None:
            card = tk.Frame(
                parent,
                bg=_CARD,
                padx=14,
                pady=11,
                highlightbackground=_BORDER,
                highlightthickness=1,
            )
            card.pack(fill=tk.X, pady=(0, 9))

            row = tk.Frame(card, bg=_CARD)
            row.pack(fill=tk.X)

            badge = tk.Label(
                row,
                text=step_num,
                bg=_ACCENT,
                fg="#0D1219",
                font=("Segoe UI", 9, "bold"),
                width=3,
                pady=3,
            )
            badge.pack(side=tk.LEFT, anchor=tk.N, padx=(0, 12), pady=(1, 0))

            body_col = tk.Frame(row, bg=_CARD)
            body_col.pack(side=tk.LEFT, fill=tk.X, expand=True)

            tk.Label(
                body_col,
                text=title,
                bg=_CARD,
                fg=_FG,
                font=("Segoe UI Semibold", 10),
                anchor="w",
            ).pack(fill=tk.X)
            tk.Label(
                body_col,
                text=body,
                bg=_CARD,
                fg="#CBD5E1",
                font=("Segoe UI", 9),
                justify=tk.LEFT,
                wraplength=540,
                anchor="w",
            ).pack(fill=tk.X, pady=(2, 0))

            if btn_text and btn_cmd:
                b_bg = _ACCENT if accent_btn else _CARD_ELEVATED
                b_fg = "#0D1219" if accent_btn else _AQUA
                b_hover = _ACCENT_HOVER if accent_btn else "#283548"
                btn = tk.Button(
                    body_col,
                    text=btn_text,
                    bg=b_bg,
                    fg=b_fg,
                    font=("Segoe UI Semibold", 8),
                    bd=0,
                    highlightthickness=1,
                    highlightbackground=_TEAL_BORDER if not accent_btn else _ACCENT,
                    padx=10,
                    pady=4,
                    cursor="hand2",
                    activebackground=b_hover,
                    activeforeground=_FG,
                    command=btn_cmd,
                )
                btn.pack(anchor=tk.W, pady=(7, 0))
                _bind_button_hover(btn, b_bg, b_hover)

        add_step_card(
            "01",
            "Turn On 2-Step Verification & Create an App Password",
            "Open Google Account → Security and make sure 2-Step Verification is ON. "
            "Then open App passwords, enter a name like \"QuickOTP\", click Create, and copy the code. "
            "(An App Password is a separate app-only code from Google — not your main password — and can be revoked anytime.)",
            btn_text="Open Google App Passwords ↗",
            btn_cmd=lambda: webbrowser.open(GOOGLE_APP_PASSWORDS_URL),
        )
        add_step_card(
            "02",
            "Connect in QuickOTP",
            "Click Open Quick Connect below, enter your email address, paste the App Password "
            "(spaces are handled automatically and major email providers are detected automatically), "
            "and click Test & Connect Account.",
            btn_text="⚡  Open Quick Connect",
            btn_cmd=lambda: self._handle_open_connect_dialog("quick"),
            accent_btn=True,
        )
        add_step_card(
            "03",
            "Automatic OTP Detection",
            "Once connected, newly arrived unseen emails with OTP codes trigger the popup and autofill "
            "automatically while older emails are ignored.",
        )

    def _register_startup(self) -> None:
        """Register QuickOTP to run silently at Windows startup via the registry."""
        try:
            import winreg
            import sys
            from pathlib import Path
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path,
                                0, winreg.KEY_SET_VALUE) as key:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    python_exe = Path(sys.executable)
                    pythonw_exe = python_exe.with_name("pythonw.exe")
                    runner = pythonw_exe if pythonw_exe.exists() else python_exe
                    main_py = Path(__file__).resolve().parent.parent / "main.py"
                    cmd = f'"{runner}" "{main_py}"'
                winreg.SetValueEx(key, "EmailOTPAutofill", 0, winreg.REG_SZ, cmd)
            logger.info("Registered QuickOTP for Windows startup (windowless)")
        except Exception as exc:
            logger.error("Failed to register startup: %s", exc)

    def _unregister_startup(self) -> None:
        """Remove the Windows startup registry entry if it exists."""
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path,
                                0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, "EmailOTPAutofill")
            logger.info("Removed QuickOTP from Windows startup")
        except FileNotFoundError:
            pass
        except Exception as exc:
            logger.error("Failed to remove startup entry: %s", exc)
