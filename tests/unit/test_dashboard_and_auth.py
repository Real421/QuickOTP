"""
tests/unit/test_dashboard_and_auth.py — Unit tests for multi-account auth,
OAuth login+select_account prompt, Dashboard profile dropdown & Play/Pause sync.
"""

import inspect
import sys
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.core.auth_manager import AuthManager
from src.utils.config import AppConfig


class TestAuthMultiAccount:

    def test_authenticate_default_prompt_requires_login_and_select(self):
        sig = inspect.signature(AuthManager.authenticate)
        assert sig.parameters["prompt"].default == "login select_account"

    @patch("src.security.credential_manager._get_keyring")
    def test_switch_to_saved_account(self, mock_keyring_fn, tmp_path, monkeypatch):
        from src.security.credential_manager import store_token

        monkeypatch.setattr("src.utils.config.CONFIG_FILE", tmp_path / "settings.json")
        storage = {}
        mock_kr = MagicMock()
        mock_kr.set_password.side_effect = lambda svc, key, val: storage.update({key: val})
        mock_kr.get_password.side_effect = lambda svc, key: storage.get(key)
        mock_kr.delete_password.side_effect = lambda svc, key: storage.pop(key, None)
        mock_keyring_fn.return_value = mock_kr

        store_token(
            {"token": "tok_a", "refresh_token": "ref_a", "client_id": "cid", "client_secret": "sec"},
            email="first@gmail.com",
        )
        store_token(
            {"token": "tok_b", "refresh_token": "ref_b", "client_id": "cid", "client_secret": "sec"},
            email="second@gmail.com",
        )

        cfg = AppConfig(gmail_address="first@gmail.com")
        auth = AuthManager(cfg)
        assert auth.list_saved_accounts() == ["first@gmail.com", "second@gmail.com"]

        # Mock _ensure_refreshed so no real HTTP call is made
        with patch.object(auth, "_ensure_refreshed"):
            ok = auth.switch_to_account("second@gmail.com")

        assert ok is True
        assert cfg.gmail_address == "second@gmail.com"
        assert auth.get_user_email() == "second@gmail.com"


@pytest.fixture(scope="module")
def tk_root():
    try:
        root = tk.Tk()
        root.withdraw()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable: {exc}")
    yield root
    try:
        root.destroy()
    except Exception:
        pass


class TestDashboardUI:

    def test_dashboard_profile_dropdown_and_pause_sync(self, tk_root):
        from src.ui.dashboard import DashboardWindow

        root = tk_root
        cfg = AppConfig(gmail_address="user1@gmail.com", gcp_project_id="proj-1")
        auth = MagicMock()
        auth.is_authenticating = False
        auth.is_authenticated.return_value = True
        auth.get_user_email.return_value = "user1@gmail.com"
        auth.list_saved_accounts.return_value = ["user1@gmail.com", "user2@gmail.com"]

        listener = MagicMock()
        listener.is_paused = False

        pause_calls = []

        def on_pause():
            listener.is_paused = not listener.is_paused
            pause_calls.append(listener.is_paused)
            return listener.is_paused

        dash = DashboardWindow(
            parent=root,
            config=cfg,
            auth_manager=auth,
            history=[],
            listener=listener,
            on_pause_toggle=on_pause,
            on_connect_account=MagicMock(),
            on_switch_saved_account=MagicMock(return_value=True),
            on_sign_out=MagicMock(),
        )
        dash.show()
        root.update_idletasks()

        assert dash.is_open()
        assert dash._profile_pill is not None

        # Open dropdown and verify it builds without error
        dash._open_profile_dropdown()
        root.update_idletasks()
        assert dash._dropdown_win is not None
        assert dash._dropdown_win.winfo_exists()
        dash._close_dropdown()

        # Trigger pause toggle from dashboard
        dash._handle_pause_toggle()
        assert pause_calls == [True]
        assert listener.is_paused is True

        # Trigger resume toggle
        dash._handle_pause_toggle()
        assert pause_calls == [True, False]
        assert listener.is_paused is False
        dash._window.destroy()

    def test_dashboard_signed_out_shows_connect_button(self, tk_root):
        from src.ui.dashboard import DashboardWindow

        root = tk_root
        cfg = AppConfig(gmail_address="", gcp_project_id="proj-1")
        auth = MagicMock()
        auth.is_authenticating = False
        auth.is_authenticated.return_value = False
        auth.get_user_email.return_value = ""
        auth.list_saved_accounts.return_value = []

        connect_cb = MagicMock()
        dash = DashboardWindow(
            parent=root,
            config=cfg,
            auth_manager=auth,
            history=[],
            listener=None,
            on_connect_account=connect_cb,
        )
        dash.show()
        root.update_idletasks()

        # Find buttons inside status tab
        btn_texts = [
            w.cget("text")
            for frame in dash._status_tab.winfo_children()
            for w in frame.winfo_children()
            if isinstance(w, tk.Button)
        ]
        assert any("Connect Google Account" in t for t in btn_texts)
        dash._window.destroy()


class TestQuickOTPBrandingAndIcons:

    def test_ico_and_png_assets_exist_with_all_sizes(self):
        from PIL import Image
        from src.ui.branding import (
            APP_ICON_ICO, APP_LOGO_PNG, render_quickotp_image, get_favicon_png_bytes,
        )

        assert APP_ICON_ICO.exists()
        assert APP_LOGO_PNG.exists()

        ico = Image.open(APP_ICON_ICO)
        assert ico.format == "ICO"
        assert {(16, 16), (32, 32), (48, 48), (256, 256)}.issubset(
            set(ico.info.get("sizes", []))
        )

        png = Image.open(APP_LOGO_PNG)
        assert png.size == (256, 256)

        # Active vs paused tray icon must differ visually
        active_img = render_quickotp_image(size=64, paused=False, connected=True)
        paused_img = render_quickotp_image(size=64, paused=True, connected=True)
        assert active_img.tobytes() != paused_img.tobytes()

        # OAuth favicon PNG bytes are valid
        fav = get_favicon_png_bytes()
        assert fav.startswith(b"\x89PNG")

    def test_quickotp_titles_in_tray_and_dashboard(self):
        try:
            from src.ui.tray_app import TrayApp
        except tk.TclError as exc:
            pytest.skip(f"Tk display unavailable: {exc}")

        cfg = AppConfig(gmail_address="user@gmail.com", gcp_project_id="proj-1")
        auth = MagicMock()
        auth.is_authenticating = False
        auth.is_authenticated.return_value = True
        auth.get_user_email.return_value = "user@gmail.com"
        auth.list_saved_accounts.return_value = ["user@gmail.com"]

        from src.core.otp_parser import OTPParser
        try:
            tray = TrayApp(cfg, auth, OTPParser())
        except tk.TclError as exc:
            pytest.skip(f"Tk display unavailable: {exc}")

        try:
            assert tray._root.title() == "QuickOTP"
            assert tray._get_tooltip_text().startswith("QuickOTP")
            tray._open_dashboard(tab_index=0)
            tray._root.update_idletasks()
            assert tray._dashboard._window.title() == "QuickOTP — Dashboard"

            # Verify tray left-click default action is Dashboard and all menu options remain intact
            with patch("pystray.Icon") as mock_icon_cls:
                tray._start_tray_icon()
                menu = mock_icon_cls.call_args.kwargs["menu"]
                items = [item for item in menu.items if item.text != "-"]
                labels = [
                    item.text(None) if callable(item.text) else item.text
                    for item in items
                ]
                assert any("Dashboard" in lbl for lbl in labels)
                assert any("Settings" in lbl for lbl in labels)
                assert any("Pause" in lbl or "Resume" in lbl for lbl in labels)
                assert any("Switch Gmail Account" in lbl for lbl in labels)
                assert any("Disconnect Gmail" in lbl for lbl in labels)
                assert any("Quit" in lbl for lbl in labels)
                dash_item = next(item for item in items if isinstance(item.text, str) and "Dashboard" in item.text)
                assert dash_item.default is True
        finally:
            tray._root.destroy()
