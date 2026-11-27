"""
tests/unit/test_pubsub_listener.py — Unit tests for PubSubListener resource formatting & config
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from src.core.otp_parser import OTPParser
from src.core.pubsub_listener import PubSubListener
from src.utils.config import AppConfig


class TestPubSubResourcePaths:

    def test_topic_name_full_format(self):
        cfg = AppConfig(gcp_project_id="sample-gcp-project-123")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        assert listener.get_topic_name() == "projects/sample-gcp-project-123/topics/email-otp-autofill"

    def test_subscription_path_full_format(self):
        cfg = AppConfig(
            gcp_project_id="sample-gcp-project-123",
            pubsub_subscription="email-otp-autofill-sub",
        )
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        assert (
            listener.get_subscription_path()
            == "projects/sample-gcp-project-123/subscriptions/email-otp-autofill-sub"
        )

    def test_missing_project_id_raises_clear_error(self):
        cfg = AppConfig(gcp_project_id="")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        with pytest.raises(ValueError, match="GCP Project ID"):
            listener.get_topic_name()
        with pytest.raises(ValueError, match="GCP Project ID"):
            listener.get_subscription_path()

    def test_already_qualified_subscription_preserved(self):
        cfg = AppConfig(
            gcp_project_id="sample-gcp-project-123",
            pubsub_subscription="projects/custom-proj/subscriptions/custom-sub",
        )
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        assert listener.get_subscription_path() == "projects/custom-proj/subscriptions/custom-sub"


class TestPauseResumeAndWatchReset:

    def test_pause_resume_toggle(self):
        cfg = AppConfig(gcp_project_id="sample-gcp-project-123")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        assert listener.is_paused is False

        assert listener.toggle_pause() is True
        assert listener.is_paused is True

        assert listener.toggle_pause() is False
        assert listener.is_paused is False

    def test_pause_stops_stream_and_wake_event(self):
        cfg = AppConfig(gcp_project_id="sample-gcp-project-123")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        fake_future = MagicMock()
        listener._active_future = fake_future

        listener.pause()
        assert listener.is_paused is True
        fake_future.cancel.assert_called_once()

    def test_reset_watch_clears_state(self):
        cfg = AppConfig(gcp_project_id="sample-gcp-project-123")
        listener = PubSubListener(cfg, MagicMock(), OTPParser(), MagicMock())
        listener._watch_expiry = 9999999999.0
        listener._last_history_id = 530450
        listener._mark_message_seen("msg-1")
        listener._is_duplicate_otp("482910", "Google <noreply@accounts.google.com>")

        listener.reset_watch()
        assert listener._watch_expiry == 0.0
        assert listener._last_history_id is None
        assert len(listener._processed_message_ids) == 0
        assert len(listener._recent_otps) == 0


class TestWindowlessLoggingSafety:

    def test_setup_logging_with_none_stderr(self, monkeypatch):
        import logging
        from src.utils.logger import setup_logging

        root = logging.getLogger()
        old_handlers = list(root.handlers)
        root.handlers.clear()
        try:
            monkeypatch.setattr(sys, "stderr", None)
            setup_logging()
            assert len(root.handlers) == 1  # File handler only, no crash on None stderr
        finally:
            for h in root.handlers:
                h.close()
            root.handlers[:] = old_handlers
