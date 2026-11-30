"""
tests/unit/test_imap_quick_connect.py — Unit tests for Quick Connect (IMAP + App Password),
decentralized ImapListener, DualModeListener coordination, and ConnectDialog UI.
"""

import imaplib
import socket
import sys
import time
import tkinter as tk
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.core.imap_listener import (
    ImapListener,
    extract_email_parts,
    infer_imap_settings,
    test_imap_connection as check_imap_connection,
)
from src.core.listener_coordinator import DualModeListener, get_connection_state
from src.core.otp_parser import OTPParser
from src.security.credential_manager import (
    delete_imap_credentials,
    list_accounts,
    list_imap_accounts,
    load_imap_credentials,
    load_token,
    store_imap_credentials,
    store_token,
    strip_app_password,
)
from src.utils.config import AppConfig


def _make_keyring_store():
    storage = {}
    mock_kr = MagicMock()
    mock_kr.set_password.side_effect = lambda svc, key, val: storage.update({key: val})
    mock_kr.get_password.side_effect = lambda svc, key: storage.get(key)
    mock_kr.delete_password.side_effect = lambda svc, key: storage.pop(key, None)
    return mock_kr, storage


class _FakeImapConnection:
    """Minimal in-memory IMAP4_SSL double supporting UIDNEXT, SEARCH, FETCH, and logout."""

    def __init__(self, uidnext=101, messages=None, capabilities=("IMAP4REV1", "IDLE")):
        self.uidnext = uidnext
        self.messages = dict(messages or {})
        self.capabilities = capabilities
        self.logged_in = None
        self.selected = None
        self.logged_out = False
        self.fail_on_login = None

    def login(self, email_addr, password):
        if self.fail_on_login is not None:
            raise self.fail_on_login
        self.logged_in = (email_addr, password)
        return ("OK", [b"Logged in"])

    def select(self, mailbox="INBOX", readonly=False):
        self.selected = (mailbox, readonly)
        return ("OK", [b"1"])

    def response(self, code):
        if code == "UIDNEXT":
            return ("UIDNEXT", [str(self.uidnext).encode("ascii")])
        return (code, [None])

    def status(self, mailbox, names):
        return ("OK", [f'"{mailbox}" (UIDNEXT {self.uidnext})'.encode("ascii")])

    def uid(self, command, *args):
        cmd = command.upper()
        if cmd == "SEARCH":
            uids = sorted(self.messages.keys())
            payload = " ".join(str(u) for u in uids).encode("ascii")
            return ("OK", [payload])
        if cmd == "FETCH":
            uid = int(args[0])
            raw = self.messages.get(uid)
            if raw is None:
                return ("NO", [])
            return ("OK", [(b"1 (BODY[] {100})", raw), b")"])
        return ("NO", [])

    def capability(self):
        return ("OK", [" ".join(self.capabilities).encode("ascii")])

    def noop(self):
        return ("OK", [b"NOOP completed"])

    def logout(self):
        self.logged_out = True
        return ("BYE", [b"Logging out"])


def _build_raw_otp_email(sender: str, subject: str, body_text: str, msg_id: str = "<1@test>") -> bytes:
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "user@gmail.com"
    msg["Subject"] = subject
    msg["Message-ID"] = msg_id
    msg.set_content(body_text)
    return msg.as_bytes()


class TestImapCredentialStorage:

    def test_strip_app_password_removes_spaces_without_length_lock(self):
        assert strip_app_password("abcd efgh ijkl mnop") == "abcdefghijklmnop"
        assert strip_app_password("  xy12\t34\nab  ") == "xy1234ab"

    @patch("src.security.credential_manager._get_keyring")
    def test_imap_and_oauth_credentials_are_isolated(self, mock_keyring_fn):
        mock_kr, _ = _make_keyring_store()
        mock_keyring_fn.return_value = mock_kr

        store_token(
            {"token": "oauth_tok", "refresh_token": "oauth_ref", "client_id": "cid", "client_secret": "sec"},
            email="oauth@gmail.com",
        )
        store_imap_credentials("imap@gmail.com", "abcd efgh ijkl mnop", "imap.gmail.com", 993)

        loaded = load_imap_credentials("imap@gmail.com")
        assert loaded is not None
        assert loaded["email"] == "imap@gmail.com"
        assert loaded["app_password"] == "abcdefghijklmnop"
        assert loaded["imap_host"] == "imap.gmail.com"
        assert loaded["imap_port"] == 993

        assert list_imap_accounts() == ["imap@gmail.com"]
        assert list_accounts() == ["oauth@gmail.com"]

        # Deleting IMAP account must NOT touch saved OAuth token
        delete_imap_credentials("imap@gmail.com")
        assert load_imap_credentials("imap@gmail.com") is None
        assert load_token("oauth@gmail.com")["token"] == "oauth_tok"


class TestImapConnectionAndInference:

    def test_infer_imap_settings_domains(self):
        assert infer_imap_settings("alice@gmail.com") == ("imap.gmail.com", 993)
        assert infer_imap_settings("bob@outlook.com") == ("outlook.office365.com", 993)
        assert infer_imap_settings("carol@yahoo.com") == ("imap.mail.yahoo.com", 993)
        assert infer_imap_settings("dave@icloud.com") == ("imap.mail.me.com", 993)
        assert infer_imap_settings("team@acme.org") == ("imap.acme.org", 993)

    def test_test_imap_connection_success_and_friendly_errors(self):
        good_conn = _FakeImapConnection()
        ok, msg = check_imap_connection(
            "User@Gmail.com", "abcd efgh ijkl mnop",
            imap_factory=lambda h, p, timeout=15: good_conn,
        )
        assert ok is True
        assert "imap.gmail.com:993" in msg
        assert good_conn.logged_in == ("user@gmail.com", "abcdefghijklmnop")
        assert good_conn.logged_out is True

        # Auth failure on Gmail
        bad_auth_conn = _FakeImapConnection()
        bad_auth_conn.fail_on_login = imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials")
        ok, err_msg = check_imap_connection(
            "user@gmail.com", "wrongpw",
            imap_factory=lambda h, p, timeout=15: bad_auth_conn,
        )
        assert ok is False
        assert "Google App Password" in err_msg

        # DNS / offline error
        ok, net_msg = check_imap_connection(
            "user@gmail.com", "abcdefghijklmnop",
            imap_factory=lambda h, p, timeout=15: (_ for _ in ()).throw(socket.gaierror("Name error")),
        )
        assert ok is False
        assert "internet connection" in net_msg.lower()

        # Timeout error
        ok, to_msg = check_imap_connection(
            "user@gmail.com", "abcdefghijklmnop",
            imap_factory=lambda h, p, timeout=15: (_ for _ in ()).throw(TimeoutError("timed out")),
        )
        assert ok is False
        assert "timed out" in to_msg.lower()


class TestImapListenerFilteringAndDeduplication:

    def test_ignores_historical_uids_and_triggers_on_new_otp_with_dedup(self):
        old_raw = _build_raw_otp_email("old@bank.com", "Old code", "Your verification code is 111222", "<old@m>")
        new_raw = _build_raw_otp_email("security@github.com", "GitHub Login", "Your OTP verification code is 849201.", "<new1@m>")
        dup_raw = _build_raw_otp_email("security@github.com", "GitHub Login", "Your OTP verification code is 849201.", "<new2@m>")

        conn = _FakeImapConnection(uidnext=101, messages={50: old_raw, 100: old_raw})
        detected = []

        cfg = AppConfig()
        listener = ImapListener(
            config=cfg,
            otp_parser=OTPParser(),
            on_otp_callback=lambda res, sender, subj: detected.append((res.code, sender, subj)),
            credential_loader=lambda _e=None: None,
        )

        # Simulate session initialization at UIDNEXT - 1 = 100
        listener._last_uid = listener._determine_start_uid(conn)
        assert listener._last_uid == 100

        # Old UIDs (<= 100) must be ignored completely
        assert listener.poll_once(conn) == 0
        assert detected == []

        # New message arrives at UID 101
        conn.messages[101] = new_raw
        assert listener.poll_once(conn) == 1
        assert len(detected) == 1
        assert detected[0][0] == "849201"
        assert "github.com" in detected[0][1].lower()

        # Re-polling or receiving same code within 30s cooldown is deduplicated
        conn.messages[102] = dup_raw
        listener.poll_once(conn)
        assert len(detected) == 1

    def test_respects_ignored_senders_and_pause_resume(self):
        ignored_raw = _build_raw_otp_email("noreply@spammer.example", "Verification code", "Your OTP is 554433", "<spam@m>")
        conn = _FakeImapConnection(uidnext=11, messages={11: ignored_raw})
        detected = []

        cfg = AppConfig(ignored_senders=["spammer.example"])
        listener = ImapListener(
            config=cfg,
            otp_parser=OTPParser(),
            on_otp_callback=lambda res, sender, subj: detected.append(res.code),
        )
        listener._last_uid = 10

        listener.pause()
        assert listener.is_paused is True
        assert listener.poll_once(conn) == 0

        listener.resume()
        assert listener.is_paused is False
        listener.poll_once(conn)
        assert detected == []

        listener.reset_watch()
        assert listener._last_uid is None
        listener.stop()

    def test_extract_email_parts_multipart_html_and_plain(self):
        msg = EmailMessage()
        msg["From"] = "Auth Service <noreply@example.com>"
        msg["Subject"] = "Login verification"
        msg["Message-ID"] = "<multi-1@example.com>"
        msg.set_content("Your code is 739104")
        msg.add_alternative("<p>Your code is <b>739104</b></p>", subtype="html")

        subj, sender, html, plain, mid = extract_email_parts(msg.as_bytes())
        assert subj == "Login verification"
        assert "noreply@example.com" in sender
        assert "739104" in plain
        assert "<b>739104</b>" in html
        assert mid == "<multi-1@example.com>"


class TestDualModeCoordination:

    @patch("src.security.credential_manager._get_keyring")
    def test_dual_mode_switches_and_prevents_double_listening(self, mock_keyring_fn):
        mock_kr, _ = _make_keyring_store()
        mock_keyring_fn.return_value = mock_kr

        store_imap_credentials("quick@gmail.com", "abcd efgh ijkl mnop")
        cfg = AppConfig(auth_mode="auto", imap_email="quick@gmail.com")
        auth = MagicMock()
        auth.is_authenticated.return_value = True
        auth.get_user_email.return_value = "oauth@gmail.com"
        auth.list_saved_accounts.return_value = ["oauth@gmail.com"]

        state = get_connection_state(cfg, auth)
        assert state["mode"] == "imap"
        assert state["email"] == "quick@gmail.com"

        coord = DualModeListener(cfg, auth, OTPParser(), on_otp_callback=lambda *a: None)
        coord.sync_active_backend()
        assert coord.imap.is_paused is False
        assert coord.pubsub.is_paused is True

        # Explicitly choose OAuth -> pauses IMAP, resumes PubSub
        cfg.auth_mode = "oauth"
        coord.sync_active_backend()
        assert coord.imap.is_paused is True
        assert coord.pubsub.is_paused is False

        assert coord.toggle_pause() is True
        assert coord.imap.is_paused is True
        assert coord.pubsub.is_paused is True
        coord.stop()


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


class TestQuickConnectUI:

    def test_connect_dialog_validation_and_success_flow(self, tk_root):
        from src.ui.connect_dialog import ConnectDialog

        saved_calls = []

        def fake_tester(email_addr, pw, host=None, port=993):
            if pw == "wrongpw":
                return False, "Sign-in rejected by Gmail."
            return True, f"Connected to {host}:{port}"

        dlg = ConnectDialog(
            parent=tk_root,
            on_quick_connect=lambda e, p, h, port: saved_calls.append((e, p, h, port)),
            on_oauth_connect=MagicMock(),
            connection_tester=fake_tester,
        )
        dlg.show()
        tk_root.update_idletasks()
        assert dlg.is_open()

        # Verify password show/hide toggle
        assert dlg._pw_entry.cget("show") == "•"
        dlg._toggle_password_visibility()
        assert dlg._pw_entry.cget("show") == ""
        dlg._toggle_password_visibility()
        assert dlg._pw_entry.cget("show") == "•"

        # Auto-detection updates host for outlook
        dlg._email_var.set("someone@outlook.com")
        dlg._on_email_changed()
        assert dlg._host_var.get() == "outlook.office365.com"

        # Failed connection keeps dialog open with inline status error
        dlg._email_var.set("user@gmail.com")
        dlg._on_email_changed()
        dlg._pw_var.set("wrongpw")
        dlg._on_submit_quick()
        deadline = time.time() + 3.0
        while time.time() < deadline and dlg._is_testing:
            tk_root.update()
            time.sleep(0.02)
        tk_root.update()
        assert dlg.is_open()
        assert "rejected" in dlg._status_lbl.cget("text").lower()
        assert saved_calls == []

        # Valid connection strips spaces, saves, and closes dialog
        dlg._pw_var.set("abcd efgh ijkl mnop")
        dlg._on_submit_quick()
        deadline = time.time() + 3.0
        while time.time() < deadline and dlg.is_open():
            tk_root.update()
            time.sleep(0.02)
        tk_root.update()
        assert not dlg.is_open()
        assert saved_calls == [("user@gmail.com", "abcdefghijklmnop", "imap.gmail.com", 993)]

    @patch("src.security.credential_manager._get_keyring")
    def test_dashboard_renders_quick_connect_imap_mode(self, mock_keyring_fn, tk_root):
        from src.ui.dashboard import DashboardWindow

        mock_kr, _ = _make_keyring_store()
        mock_keyring_fn.return_value = mock_kr

        store_imap_credentials("imapuser@gmail.com", "abcd efgh ijkl mnop")
        cfg = AppConfig(auth_mode="imap", imap_email="imapuser@gmail.com")
        auth = MagicMock()
        auth.is_authenticating = False
        auth.is_authenticated.return_value = False
        auth.get_user_email.return_value = ""
        auth.list_saved_accounts.return_value = []

        listener = MagicMock()
        listener.is_paused = False

        dash = DashboardWindow(
            parent=tk_root,
            config=cfg,
            auth_manager=auth,
            history=[],
            listener=listener,
        )
        dash.show()
        tk_root.update_idletasks()

        labels = [
            w.cget("text")
            for child in dash._status_tab.winfo_children()
            for row in child.winfo_children()
            for w in row.winfo_children()
            if isinstance(w, tk.Label)
        ]
        joined = " | ".join(labels)
        assert "imapuser@gmail.com" in joined
        assert "Quick Connect" in joined
        assert "IMAP IDLE" in joined

        dash._open_profile_dropdown()
        tk_root.update_idletasks()
        assert dash._dropdown_win is not None and dash._dropdown_win.winfo_exists()
        dash._close_dropdown()
        dash._window.destroy()

    def test_windows_app_user_model_id_and_design_preview_helpers(self, tk_root):
        from src.ui.branding import apply_window_icon, set_windows_app_user_model_id
        from src.ui.design_preview import _PreviewAuthManager, build_sample_history

        assert set_windows_app_user_model_id("QuickOTP.Test.App") is True

        top = tk.Toplevel(tk_root)
        apply_window_icon(top)
        assert hasattr(top, "_quickotp_icon_photo")
        top.destroy()

        history = build_sample_history()
        assert len(history) >= 2
        auth = _PreviewAuthManager()
        assert auth.is_authenticated() is False
        auth.mode = "connected_oauth"
        assert auth.is_authenticated() is True


class TestSub3sLatencyBurstAndNonStealingAutofill:

    def test_sub3s_idle_config_partial_fetch_and_latency_logging(self, caplog):
        from src.core.imap_listener import (
            IDLE_REFRESH_SECONDS,
            PARTIAL_FETCH_SPEC,
            POLL_INTERVAL_SECONDS,
        )

        # Keepalive must sit within 4-9 min window and fallback poll <= 1.5s
        assert 240 <= IDLE_REFRESH_SECONDS <= 540
        assert POLL_INTERVAL_SECONDS <= 1.5
        assert "UID" in PARTIAL_FETCH_SPEC
        assert "HEADER.FIELDS" in PARTIAL_FETCH_SPEC
        assert "BODY.PEEK[TEXT]<0.8192>" in PARTIAL_FETCH_SPEC

        class _SingleRangeFetchConn(_FakeImapConnection):
            def __init__(self):
                super().__init__(uidnext=201, messages={200: b"old", 201: b"new", 202: b"seen"})
                self.commands = []

            def uid(self, command, *args):
                self.commands.append((command.upper(), args))
                if command.upper() == "FETCH":
                    header_new = (
                        b"From: GitHub <noreply@github.com>\r\n"
                        b"Subject: [GitHub] Verification code\r\n"
                        b"Message-ID: <partial-201@github.com>\r\n"
                        b"Content-Type: text/plain; charset=utf-8\r\n"
                    )
                    body_new = b"Your verification code is 582941. It expires in 5 minutes."
                    header_seen = (
                        b"From: Bank <noreply@bank.com>\r\n"
                        b"Subject: OTP code\r\n"
                        b"Message-ID: <partial-202@bank.com>\r\n"
                    )
                    body_seen = b"Your verification code is 999111."
                    return (
                        "OK",
                        [
                            # Older UID 200 returned by N:* must be skipped
                            (b"1 (UID 200 FLAGS () BODY[TEXT]<0> {3}", b"old"),
                            b")",
                            # New unseen UID 201 must trigger
                            (b"2 (UID 201 FLAGS () BODY[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID CONTENT-TYPE CONTENT-TRANSFER-ENCODING)] {150}", header_new),
                            (b"BODY[TEXT]<0> {58}", body_new),
                            b")",
                            # Already-seen UID 202 must be skipped
                            (b"3 (UID 202 FLAGS (\\Seen) BODY[HEADER.FIELDS (FROM SUBJECT DATE)] {60}", header_seen),
                            (b"BODY[TEXT]<0> {31}", body_seen),
                            b")",
                        ],
                    )
                return super().uid(command, *args)

        conn = _SingleRangeFetchConn()
        detected = []
        listener = ImapListener(
            config=AppConfig(),
            otp_parser=OTPParser(),
            on_otp_callback=lambda res, sender, subj: detected.append((res, sender, subj)),
        )
        listener._last_uid = 200

        with caplog.at_level("INFO"):
            count = listener.poll_once(conn, detected_at=time.perf_counter(), idle_wakeup_ms=12.5)

        assert count == 1
        # Must use ONE single UID FETCH 201:* command with NO extra SEARCH call
        assert conn.commands == [("FETCH", ("201:*", PARTIAL_FETCH_SPEC))]
        assert len(detected) == 1
        assert detected[0][0].code == "582941"
        assert detected[0][0]._stage_timings["idle_wakeup_ms"] == 12.5
        assert listener._last_latency_ms is not None and listener._last_latency_ms < 3000.0
        assert "582941" not in caplog.text

    def test_150_otp_burst_coalesced_and_bounded_memory(self, tk_root):
        from collections import deque
        from src.core.otp_parser import OTPResult
        from src.ui.tray_app import MAX_HISTORY, TrayApp

        cfg = AppConfig(auth_mode="imap", imap_email="user@gmail.com")
        auth = MagicMock()
        auth.is_authenticating = False
        auth.is_authenticated.return_value = False
        auth.get_user_email.return_value = ""
        auth.list_saved_accounts.return_value = []

        tray = TrayApp(cfg, auth, OTPParser())
        tray._popup = MagicMock()
        tray._show_toast_notification = MagicMock()

        try:
            for i in range(150):
                code = f"{900000 + i}"
                res = OTPResult(code=code, confidence=0.95, source_phrase=f"OTP is {code}")
                tray.on_otp_detected(res, f"svc{i}@example.com", "Login code")

            assert isinstance(tray._otp_history, deque)
            assert len(tray._otp_history) == MAX_HISTORY
            assert tray._otp_history[0]["code"] == "900149"

            # Coalesced UI drain renders ONLY the latest OTP from the 150-item burst
            tray._drain_otp_queue()
            assert tray._popup.show_otp.call_count == 1
            assert tray._popup.show_otp.call_args.kwargs["result"].code == "900149"
            assert tray._show_toast_notification.call_count == 1
        finally:
            tray._root.destroy()

    def test_non_stealing_popup_preserves_and_restores_target_hwnd(self, tk_root):
        from src.autofill.engine import AutofillEngine
        from src.core.otp_parser import OTPResult
        from src.ui.floating_popup import FloatingPopup

        cfg = AppConfig()
        popup = FloatingPopup(tk_root, cfg)
        received = []
        done = __import__("threading").Event()

        def cb(code, target_hwnd=None):
            received.append((code, target_hwnd))
            done.set()

        with patch.object(FloatingPopup, "_capture_foreground_hwnd", return_value=998877):
            with patch.object(FloatingPopup, "_apply_noactivate_style"):
                popup._do_show(
                    OTPResult(code="731942", confidence=0.96, source_phrase="Code 731942"),
                    "GitHub <noreply@github.com>",
                    "Device verification",
                    cb,
                )
                assert popup._target_hwnd == 998877
                popup._on_autofill()
                tk_root.update_idletasks()

        assert done.wait(timeout=2.0)
        assert received == [("731942", 998877)]

        engine = AutofillEngine(cfg)
        with patch.object(engine, "_restore_target_focus") as mock_restore, \
             patch.object(engine, "_try_uia_inject", return_value=True):
            assert engine.autofill("731942", target_hwnd=998877) is True
            mock_restore.assert_called_once_with(998877)
