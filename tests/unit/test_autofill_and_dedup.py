"""
tests/unit/test_autofill_and_dedup.py — End-to-End Verification Tests for:
  - AutofillEngine deduplication, cooldown, empty input, UIA -> clipboard -> keystroke fallback
  - Clipboard restore / wipe safety (never clobbers newer user clipboard data)
  - FloatingPopup single-shot autofill (prevents double-click duplicate paste) & copy feedback
  - PubSubListener ordered message-ID deduplication & OTP cooldown suppression
"""

import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.autofill.engine import AutofillEngine
from src.core.otp_parser import OTPParser, OTPResult
from src.core.pubsub_listener import PubSubListener
from src.utils.config import AppConfig


class TestAutofillDeduplicationAndStrategies:

    def test_duplicate_autofill_suppressed_within_cooldown(self):
        cfg = AppConfig(autofill_delay_ms=0, prefer_uia=True, clipboard_clear_delay_seconds=30)
        engine = AutofillEngine(cfg, dedup_cooldown_seconds=5.0)

        with patch.object(engine, "_try_uia_inject", return_value=True) as mock_uia:
            assert engine.autofill("482910") is True
            # Immediate repeat of same OTP must be suppressed
            assert engine.autofill("482910") is False
            assert mock_uia.call_count == 1

            # Different OTP is allowed immediately
            assert engine.autofill("998877") is True
            assert mock_uia.call_count == 2

            # Force=True overrides cooldown when explicitly requested
            assert engine.autofill("998877", force=True) is True
            assert mock_uia.call_count == 3

    def test_empty_otp_skipped(self):
        cfg = AppConfig(autofill_delay_ms=0)
        engine = AutofillEngine(cfg)
        assert engine.autofill("") is False
        assert engine.autofill("   ") is False

    def test_uia_failure_falls_back_to_clipboard_then_keystrokes(self):
        cfg = AppConfig(autofill_delay_ms=0, prefer_uia=True, clipboard_clear_delay_seconds=0)
        engine = AutofillEngine(cfg)

        with patch.object(engine, "_try_uia_inject", return_value=False), \
             patch.object(engine, "_try_clipboard_paste", return_value=False), \
             patch.object(engine, "_try_keystroke_inject", return_value=True) as mock_keys:
            assert engine.autofill("738291") is True
            mock_keys.assert_called_once_with("738291")


class TestClipboardSafety:

    def test_restore_does_not_clobber_user_new_clipboard_value(self):
        cfg = AppConfig(clipboard_clear_delay_seconds=30)
        engine = AutofillEngine(cfg)

        mock_pc = MagicMock()
        # User already copied something else before restore timer fired
        mock_pc.paste.return_value = "user-typed-something-else"

        with patch("src.security.clipboard_guard._get_pyperclip", return_value=mock_pc):
            engine._restore_if_unchanged("482910", "old-clip")
            mock_pc.copy.assert_not_called()

    def test_restore_clears_or_restores_when_otp_still_on_clipboard(self):
        cfg = AppConfig(clipboard_clear_delay_seconds=30)
        engine = AutofillEngine(cfg)

        mock_pc = MagicMock()
        mock_pc.paste.return_value = "482910"

        with patch("src.security.clipboard_guard._get_pyperclip", return_value=mock_pc):
            engine._restore_if_unchanged("482910", "prior-text")
            mock_pc.copy.assert_called_once_with("prior-text")

    def test_clipboard_guard_wipe_skips_if_user_changed_clipboard(self):
        from src.security.clipboard_guard import _wipe_callback

        mock_pc = MagicMock()
        mock_pc.paste.return_value = "different-user-value"

        with patch("src.security.clipboard_guard._get_pyperclip", return_value=mock_pc):
            _wipe_callback(expected_otp="482910")
            mock_pc.copy.assert_not_called()


class TestFloatingPopupSingleShotAndCopy:

    def test_double_click_autofill_fires_only_once(self):
        try:
            root = tk.Tk()
            root.withdraw()
        except tk.TclError as exc:
            pytest.skip(f"Tk display unavailable: {exc}")

        try:
            from src.ui.floating_popup import FloatingPopup
            cfg = AppConfig(popup_timeout_seconds=10, show_masked_otp=True)
            popup = FloatingPopup(root, cfg)

            calls = []
            done = threading.Event()

            def cb(code):
                calls.append(code)
                done.set()

            res = OTPResult(code="554433", confidence=1.0)
            popup._do_show(res, "GitHub <noreply@github.com>", "OTP", cb)
            assert popup._window is not None

            popup._on_autofill()
            popup._on_autofill()  # Second rapid click must be ignored
            assert done.wait(timeout=2.0) is True
            assert calls == ["554433"]
            assert popup._window is None
        finally:
            root.destroy()


class TestPubSubDeduplication:

    def test_ordered_message_id_eviction_keeps_newest_ids(self):
        cfg = AppConfig(gcp_project_id="proj-1")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())

        for i in range(550):
            assert listener._mark_message_seen(f"msg-{i}") is True

        # Oldest IDs evicted, newest IDs retained
        assert "msg-0" not in listener._processed_message_ids
        assert "msg-549" in listener._processed_message_ids
        assert listener._mark_message_seen("msg-549") is False

    def test_duplicate_otp_suppressed_within_cooldown(self):
        cfg = AppConfig(gcp_project_id="proj-1")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())

        assert listener._is_duplicate_otp("482910", "Google <no-reply@accounts.google.com>") is False
        assert listener._is_duplicate_otp("482910", "Google <no-reply@accounts.google.com>") is True
        # Different OTP or different sender is allowed
        assert listener._is_duplicate_otp("112233", "Google <no-reply@accounts.google.com>") is False
        assert listener._is_duplicate_otp("482910", "GitHub <noreply@github.com>") is False

    def test_notification_ignored_when_paused_or_signed_out(self):
        cfg = AppConfig(gcp_project_id="proj-1")
        auth = MagicMock()
        auth.is_authenticated.return_value = False
        listener = PubSubListener(cfg, auth, OTPParser(), MagicMock())

        fake_msg = MagicMock()
        fake_msg.data = b'{"historyId": 100}'
        with patch.object(listener, "_fetch_new_messages") as mock_fetch:
            listener._handle_notification(fake_msg)
            mock_fetch.assert_not_called()

            auth.is_authenticated.return_value = True
            listener.pause()
            listener._handle_notification(fake_msg)
            mock_fetch.assert_not_called()
