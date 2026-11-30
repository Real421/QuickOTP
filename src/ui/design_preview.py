"""
ui/design_preview.py — Safe Frontend Design Preview & Visual QA Harness
=====================================================================
Run directly to inspect and iterate on QuickOTP's Matte Charcoal + Teal UI
without touching live email accounts, Windows Credential Manager, or autofill:
  venv\\Scripts\\python.exe src/main.py --design-preview
"""

from __future__ import annotations

import datetime
import tkinter as tk
from typing import Optional

from src.core.otp_parser import OTPResult
from src.ui.branding import apply_window_icon, set_windows_app_user_model_id
from src.ui.connect_dialog import ConnectDialog
from src.ui.dashboard import DashboardWindow
from src.ui.floating_popup import FloatingPopup
from src.utils.config import AppConfig


class _PreviewAuthManager:
    """In-memory mock AuthManager for safe UI state previews."""

    def __init__(self) -> None:
        self.mode = "connected_imap"  # connected_imap | connected_oauth | paused | signed_out
        self.is_authenticating = False

    def is_authenticated(self) -> bool:
        return self.mode == "connected_oauth"

    def get_user_email(self) -> str:
        if self.mode == "connected_oauth":
            return "alex.dev@gmail.com"
        return ""

    def list_saved_accounts(self) -> list[str]:
        return ["alex.dev@gmail.com"] if self.mode != "signed_out" else []

    def authenticate(self, on_complete=None, **_kwargs) -> bool:
        self.is_authenticating = True
        return True

    def cancel_auth(self) -> bool:
        self.is_authenticating = False
        return True


class _PreviewListener:
    def __init__(self) -> None:
        self.is_paused = False

    def toggle_pause(self) -> bool:
        self.is_paused = not self.is_paused
        return self.is_paused

    def reset_watch(self) -> None:
        pass


def build_sample_history() -> list[dict]:
    now = datetime.datetime.now()
    return [
        {
            "code": "482910",
            "sender": "GitHub <noreply@github.com>",
            "subject": "[GitHub] Please verify your device",
            "timestamp": (now - datetime.timedelta(minutes=2)).isoformat(timespec="seconds"),
            "confidence": 0.96,
        },
        {
            "code": "739104",
            "sender": "Stripe <security@stripe.com>",
            "subject": "Your Stripe verification code",
            "timestamp": (now - datetime.timedelta(minutes=14)).isoformat(timespec="seconds"),
            "confidence": 0.94,
        },
    ]


def run_design_preview(initial_state: str = "connected_imap") -> None:
    """Launch Dashboard + safe floating Preview Toolbar in complete isolation."""
    set_windows_app_user_model_id("QuickOTP.DesignPreview")
    root = tk.Tk()
    root.withdraw()
    apply_window_icon(root, is_root=True)

    cfg = AppConfig(
        auth_mode="imap",
        imap_email="alex.quick@gmail.com",
        gcp_project_id="quickotp-demo",
    )
    auth = _PreviewAuthManager()
    listener = _PreviewListener()
    history = build_sample_history()
    popup = FloatingPopup(root, cfg)

    dash: Optional[DashboardWindow] = None

    def _apply_state(state_name: str) -> None:
        auth.mode = state_name
        if state_name == "signed_out":
            cfg.auth_mode = "oauth"
            cfg.imap_email = ""
            listener.is_paused = False
        elif state_name == "connected_oauth":
            cfg.auth_mode = "oauth"
            cfg.imap_email = ""
            listener.is_paused = False
        elif state_name == "paused":
            cfg.auth_mode = "imap"
            cfg.imap_email = "alex.quick@gmail.com"
            listener.is_paused = True
        else:
            cfg.auth_mode = "imap"
            cfg.imap_email = "alex.quick@gmail.com"
            listener.is_paused = False
        if dash and dash.is_open():
            dash.refresh()

    def _open_connect_preview(tab: str = "quick") -> None:
        dlg = ConnectDialog(
            parent=dash._window if dash and dash.is_open() else root,
            on_quick_connect=lambda e, p, h, port: _apply_state("connected_imap"),
            on_oauth_connect=lambda: _apply_state("connected_oauth"),
            initial_tab=tab,
            connection_tester=lambda e, p, host=None, port=993: (True, f"Preview OK ({host}:{port})"),
        )
        dlg.show()

    def _preview_popup() -> None:
        sample = OTPResult(code="482910", confidence=0.97, source_phrase="Your verification code is 482910")
        popup.show_otp(
            result=sample,
            sender="GitHub <noreply@github.com>",
            subject="[GitHub] Please verify your device",
            autofill_callback=lambda _code: None,
        )

    # Monkeypatch DashboardWindow._get_connection_state on this preview instance only
    # so zero Windows Credential Manager reads occur during design preview.
    def _preview_conn_state(_self_dash=None, include_accounts: bool = False) -> dict:
        if auth.mode == "signed_out":
            return {
                "connected": False,
                "mode": "none",
                "mode_label": "Not Connected",
                "email": "",
                "imap_host": "",
                "imap_accounts": [],
                "oauth_accounts": [],
            }
        if auth.mode == "connected_oauth":
            return {
                "connected": True,
                "mode": "oauth",
                "mode_label": "Google Cloud OAuth",
                "email": "alex.dev@gmail.com",
                "imap_host": "",
                "imap_accounts": ["alex.quick@gmail.com"] if include_accounts else [],
                "oauth_accounts": ["alex.dev@gmail.com"] if include_accounts else [],
            }
        return {
            "connected": True,
            "mode": "imap",
            "mode_label": "Quick Connect (IMAP)",
            "email": "alex.quick@gmail.com",
            "imap_host": "imap.gmail.com:993",
            "imap_accounts": ["alex.quick@gmail.com"] if include_accounts else [],
            "oauth_accounts": ["alex.dev@gmail.com"] if include_accounts else [],
        }

    dash = DashboardWindow(
        parent=root,
        config=cfg,
        auth_manager=auth,
        history=history,
        listener=listener,
        on_pause_toggle=lambda: (listener.toggle_pause(), dash.refresh())[0],
        on_connect_account=lambda: _apply_state("connected_oauth"),
        on_open_connect_dialog=_open_connect_preview,
    )
    dash._get_connection_state = _preview_conn_state
    _apply_state(initial_state)
    dash.show(tab_index=0)

    # Compact floating Design Preview Toolbar
    bar = tk.Toplevel(root)
    bar.title("QuickOTP — Design Preview Controls")
    bar.configure(bg="#0D1219")
    bar.resizable(False, False)
    apply_window_icon(bar)
    bar.geometry("+24+24")

    tk.Label(
        bar, text="DESIGN PREVIEW MODE (NO LIVE EMAIL)", bg="#0D1219", fg="#2DD4BF",
        font=("Segoe UI Semibold", 8), padx=12, pady=8,
    ).pack(anchor=tk.W)

    for label, cmd in [
        ("State: Connected (IMAP)", lambda: _apply_state("connected_imap")),
        ("State: Connected (OAuth)", lambda: _apply_state("connected_oauth")),
        ("State: Paused", lambda: _apply_state("paused")),
        ("State: Signed Out", lambda: _apply_state("signed_out")),
        ("Show Floating OTP Popup", _preview_popup),
        ("Open Connect Dialog", lambda: _open_connect_preview("quick")),
        ("Exit Preview", root.quit),
    ]:
        tk.Button(
            bar, text=label, bg="#18202C", fg="#F1F5F9", bd=0,
            highlightthickness=1, highlightbackground="#263244",
            font=("Segoe UI", 9), padx=12, pady=6, anchor="w", cursor="hand2",
            command=cmd,
        ).pack(fill=tk.X, padx=10, pady=3)

    tk.Frame(bar, bg="#0D1219", height=8).pack()
    bar.protocol("WM_DELETE_WINDOW", root.quit)
    dash._window.protocol("WM_DELETE_WINDOW", root.quit)
    root.mainloop()


if __name__ == "__main__":
    run_design_preview()
