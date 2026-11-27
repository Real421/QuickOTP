"""
tests/unit/test_stability_and_concurrency.py — Stability, Thread Isolation,
Re-entrancy, Popup Cleanup, Logger & Single-Instance Tests
"""

import logging
import logging.handlers
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.core.auth_manager import AuthManager, OAUTH_TIMEOUT_SECONDS
from src.core.otp_parser import OTPParser, OTPResult
from src.utils.config import AppConfig
from src.utils.single_instance import SingleInstanceGuard


class TestSingleInstanceGuard:

    def test_duplicate_instance_blocked_until_released(self):
        mutex_name = f"Local\\EmailOTPAutofill_Test_{threading.get_ident()}_{time.time_ns()}"
        g1 = SingleInstanceGuard(mutex_name=mutex_name)
        g2 = SingleInstanceGuard(mutex_name=mutex_name)
        try:
            assert g1.acquire() is True
            assert g2.acquire() is False
        finally:
            g1.release()
            g2.release()

        # After release, a new instance can acquire cleanly
        g3 = SingleInstanceGuard(mutex_name=mutex_name)
        try:
            assert g3.acquire() is True
        finally:
            g3.release()

    def test_activation_event_signals_existing_instance(self):
        suffix = f"{threading.get_ident()}_{time.time_ns()}"
        mutex_name = f"Local\\EmailOTPAutofill_ActTest_{suffix}"
        event_name = f"Local\\QuickOTP_ShowDash_Test_{suffix}"
        activated = threading.Event()

        g1 = SingleInstanceGuard(mutex_name=mutex_name, activate_event_name=event_name)
        g2 = SingleInstanceGuard(mutex_name=mutex_name, activate_event_name=event_name)
        try:
            assert g1.acquire() is True
            g1.start_activation_listener(activated.set)
            assert g2.acquire() is False
            assert g2.signal_existing_instance() is True
            assert activated.wait(timeout=2.0) is True
        finally:
            g2.release()
            g1.release()


class TestOAuthReentrancyAndCancellation:

    @patch("src.security.credential_manager.load_token", return_value=None)
    def test_duplicate_authenticate_blocked_and_resets_on_cancel(self, _mock_load, tmp_path):
        cfg = AppConfig()
        auth = AuthManager(cfg)

        gate = threading.Event()
        done_event = threading.Event()
        results = []

        fake_client = tmp_path / "oauth_client.json"
        fake_client.write_text('{"installed": {"client_id": "abc"}}', encoding="utf-8")

        fake_flow = MagicMock()

        def fake_local_server(**kwargs):
            assert kwargs.get("timeout_seconds") == OAUTH_TIMEOUT_SECONDS
            gate.wait(timeout=5)
            raise TimeoutError("User closed browser or timed out")

        fake_flow.run_local_server.side_effect = fake_local_server

        with patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file",
                   return_value=fake_flow), \
             patch("src.core.auth_manager.Path.resolve",
                   return_value=tmp_path / "a" / "b" / "c.py"):
            # Point oauth_client.json check to tmp_path/config/oauth_client.json
            (tmp_path / "config").mkdir(exist_ok=True)
            (tmp_path / "config" / "oauth_client.json").write_text(
                '{"installed": {"client_id": "abc"}}', encoding="utf-8"
            )

            started_1 = auth.authenticate(
                on_complete=lambda ok: (results.append(ok), done_event.set())
            )
            assert started_1 is True
            assert auth.is_authenticating is True

            # Second concurrent click with supersede=False must be rejected cleanly
            started_2 = auth.authenticate(supersede=False)
            assert started_2 is False

            # Simulate browser cancel/timeout
            gate.set()
            assert done_event.wait(timeout=3) is True
            assert results == [False]
            assert auth.is_authenticating is False

    @patch("src.security.credential_manager.store_token")
    @patch("src.security.credential_manager.load_token")
    def test_repeated_10x_cancel_and_supersede_followed_by_success(
        self, mock_load, mock_store, tmp_path
    ):
        """
        Simulate 10+ consecutive abandoned/cancelled OAuth logins (both explicit
        cancel_auth() and immediate supersede via authenticate()) followed by a
        successful login. Existing session must stay intact until success.
        """
        mock_load.return_value = {
            "token": "existing_tok",
            "refresh_token": "existing_ref",
            "client_id": "cid",
            "client_secret": "sec",
            "email": "existing@gmail.com",
        }
        cfg = AppConfig(gmail_address="existing@gmail.com")
        auth = AuthManager(cfg)
        assert auth.is_authenticated() is True

        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / "config" / "oauth_client.json").write_text(
            '{"installed": {"client_id": "abc"}}', encoding="utf-8"
        )

        gates = []
        succeed_next = [False]
        done_success = threading.Event()
        final_results = []

        def fake_from_secrets(*args, **kwargs):
            flow = MagicMock()
            my_gate = threading.Event()
            gates.append(my_gate)

            def fake_local_server(**_kw):
                if succeed_next[0]:
                    fake_creds = MagicMock()
                    fake_creds.token = "new_tok"
                    fake_creds.refresh_token = "new_ref"
                    fake_creds.token_uri = "https://oauth2.googleapis.com/token"
                    fake_creds.client_id = "cid"
                    fake_creds.client_secret = "sec"
                    fake_creds.scopes = ["https://www.googleapis.com/auth/gmail.readonly"]
                    return fake_creds
                my_gate.wait(timeout=0.4)
                raise TimeoutError("Closed browser tab")

            flow.run_local_server.side_effect = fake_local_server
            return flow

        with patch("google_auth_oauthlib.flow.InstalledAppFlow.from_client_secrets_file",
                   side_effect=fake_from_secrets), \
             patch("src.core.auth_manager.Path.resolve",
                   return_value=tmp_path / "a" / "b" / "c.py"), \
             patch.object(auth, "_fetch_gmail_address", return_value="new@gmail.com"):

            # 12 consecutive cancel / supersede / error cycles
            for i in range(12):
                started = auth.authenticate(supersede=True)
                assert started is True
                assert auth.is_authenticating is True
                if i % 2 == 0:
                    # User explicitly clicks Cancel Sign-In right away
                    assert auth.cancel_auth() is True
                    assert auth.is_authenticating is False
                # Else: user closes browser tab and immediately clicks Switch Account again
                # (next iteration supersedes it!)

                # Existing connected session must NEVER be lost on cancel/supersede
                assert auth.is_authenticated() is True
                assert auth.get_user_email() == "existing@gmail.com"

            # Ensure final pending cycle finishes or cancels cleanly
            auth.cancel_auth()
            assert auth.is_authenticating is False

            # Release any waiting mock threads so test exits fast
            for g in gates:
                g.set()

            # Now 13th attempt succeeds!
            succeed_next[0] = True
            assert auth.authenticate(
                on_complete=lambda ok: (final_results.append(ok), done_success.set()),
                supersede=True,
            ) is True
            assert done_success.wait(timeout=3) is True
            assert final_results == [True]
            assert auth.is_authenticating is False


class TestTrayAsyncIsolationAndDashboardLifecycle:

    def _make_tray_or_skip(self):
        try:
            from src.ui.tray_app import TrayApp
            cfg = AppConfig(gmail_address="a@gmail.com", gcp_project_id="proj-1")
            auth = MagicMock()
            auth.is_authenticating = False
            auth.is_authenticated.return_value = True
            auth.get_user_email.return_value = "a@gmail.com"
            auth.list_saved_accounts.return_value = ["a@gmail.com", "b@gmail.com"]
            tray = TrayApp(cfg, auth, OTPParser())
            return tray, auth
        except tk.TclError as exc:
            pytest.skip(f"Tk display unavailable: {exc}")

    def test_concurrent_switch_blocks_duplicate_and_recovers_on_error(self):
        tray, auth = self._make_tray_or_skip()
        try:
            gate = threading.Event()
            outcomes = []

            def slow_fail_switch(email):
                gate.wait(timeout=5)
                raise RuntimeError("Network timeout")

            auth.switch_to_account.side_effect = slow_fail_switch

            def on_done(ok, em):
                outcomes.append((ok, em))
                tray._root.quit()

            assert tray.switch_to_saved_account(
                "b@gmail.com",
                on_result=on_done,
            ) is True
            # Second click while busy is ignored cleanly
            assert tray.switch_to_saved_account("b@gmail.com") is False

            # Release worker once mainloop is active; safety timeout avoids test hangs
            tray._root.after(50, gate.set)
            tray._root.after(3000, tray._root.quit)
            tray._root.mainloop()

            assert tray.get_busy_state() == (False, "")
            assert outcomes == [(False, "b@gmail.com")]
        finally:
            tray._root.destroy()

    def test_dashboard_hide_and_reopen_reuses_single_window(self):
        tray, _auth = self._make_tray_or_skip()
        try:
            tray._open_dashboard(tab_index=0)
            tray._root.update_idletasks()
            first_win = tray._dashboard._window
            assert tray._dashboard.is_open()

            # Simulate closing (withdraw) and reopening
            tray._dashboard._on_close()
            tray._root.update_idletasks()
            tray._open_dashboard(tab_index=2)
            tray._root.update_idletasks()

            assert tray._dashboard._window is first_win
        finally:
            tray._root.destroy()

    def test_floating_popup_rapid_replacement_cleans_old_jobs(self):
        tray, _auth = self._make_tray_or_skip()
        try:
            res1 = OTPResult(code="111222", confidence=1.0)
            res2 = OTPResult(code="333444", confidence=1.0)
            tray._popup._do_show(res1, "Svc1 <a@svc1.com>", "OTP", lambda c: None)
            first_win = tray._popup._window
            tray._popup._do_show(res2, "Svc2 <a@svc2.com>", "OTP", lambda c: None)
            second_win = tray._popup._window

            assert first_win is not second_win
            assert first_win.winfo_exists() == 0
            assert second_win.winfo_exists() == 1
            assert tray._popup._otp_code == "333444"
            tray._popup._destroy_window_immediately()
            assert tray._popup._window is None
        finally:
            tray._root.destroy()

    def test_tray_connect_cancel_retry_10x_keeps_dashboard_unblocked(self):
        tray, auth = self._make_tray_or_skip()
        try:
            auth.authenticate.return_value = True
            auth.cancel_auth.return_value = True

            tray._open_dashboard(tab_index=0)
            tray._root.update_idletasks()

            for _ in range(10):
                auth.is_authenticating = True
                assert tray.connect_account() is True
                # UI must NOT freeze into modal busy lock while browser login is open
                assert tray.get_busy_state() == (False, "")

                tray._dashboard.refresh()
                tray._root.update_idletasks()

                # Cancel must immediately reset and keep Dashboard responsive
                auth.is_authenticating = False
                assert tray.cancel_pending_auth() is True
                tray._dashboard.refresh()
                tray._root.update_idletasks()
                assert tray.get_busy_state() == (False, "")
        finally:
            tray._root.destroy()


class TestCancellableWSGIServer:

    def test_cancellable_local_server_exits_fast_and_frees_port(self):
        from google_auth_oauthlib.flow import InstalledAppFlow
        from src.core.auth_manager import _run_cancellable_local_server

        fake_client_config = {
            "installed": {
                "client_id": "test-client-id.apps.googleusercontent.com",
                "client_secret": "test-secret",
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "redirect_uris": ["http://localhost"],
            }
        }
        flow = InstalledAppFlow.from_client_config(
            fake_client_config,
            scopes=["https://www.googleapis.com/auth/gmail.readonly"],
        )

        cancel_evt = threading.Event()
        timer = threading.Timer(0.25, cancel_evt.set)
        timer.daemon = True
        timer.start()

        start = time.monotonic()
        with patch("webbrowser.open"):
            with pytest.raises(InterruptedError):
                _run_cancellable_local_server(
                    flow,
                    cancel_event=cancel_evt,
                    port=0,
                    timeout_seconds=60,
                    prompt="login select_account",
                )
        elapsed = time.monotonic() - start
        # Must abort in ~0.35s-1.0s, NOT block for 60s!
        assert elapsed < 2.0


class TestLoggerRotationConfig:

    def test_rotating_file_handler_uses_two_backups(self):
        from src.utils.logger import setup_logging

        root = logging.getLogger()
        old_handlers = list(root.handlers)
        root.handlers.clear()
        try:
            setup_logging()
            file_handlers = [
                h for h in root.handlers
                if isinstance(h, logging.handlers.RotatingFileHandler)
            ]
            assert len(file_handlers) == 1
            assert file_handlers[0].maxBytes == 1_048_576
            assert file_handlers[0].backupCount == 2
        finally:
            for h in root.handlers:
                h.close()
            root.handlers[:] = old_handlers
