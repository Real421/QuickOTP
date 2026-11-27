"""
tests/unit/test_credential_manager.py — Unit tests for secure credential storage
==================================================================================
Uses mocking so tests pass without a real Windows Credential Manager.
Run with:  pytest tests/unit/test_credential_manager.py -v
"""

import pytest
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestCredentialManager:

    @patch("src.security.credential_manager._get_keyring")
    def test_store_and_load_token(self, mock_keyring_fn):
        """Token round-trip: store then load should return the same data."""
        from src.security.credential_manager import store_token, load_token

        storage = {}
        mock_kr = MagicMock()
        mock_kr.set_password.side_effect = lambda svc, key, val: storage.update({key: val})
        mock_kr.get_password.side_effect = lambda svc, key: storage.get(key)
        mock_keyring_fn.return_value = mock_kr

        token = {
            "token": "ya29.access_token",
            "refresh_token": "1//refresh_token",
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": "client.apps.googleusercontent.com",
            "client_secret": "secret",
            "scopes": ["https://www.googleapis.com/auth/gmail.readonly"],
        }

        store_token(token)
        loaded = load_token()

        assert loaded is not None
        assert loaded["token"] == "ya29.access_token"
        assert loaded["refresh_token"] == "1//refresh_token"

    @patch("src.security.credential_manager._get_keyring")
    def test_load_returns_none_when_empty(self, mock_keyring_fn):
        """load_token() returns None if nothing has been stored."""
        from src.security.credential_manager import load_token

        mock_kr = MagicMock()
        mock_kr.get_password.return_value = None
        mock_keyring_fn.return_value = mock_kr

        result = load_token()
        assert result is None

    @patch("src.security.credential_manager._get_keyring")
    def test_delete_token(self, mock_keyring_fn):
        """delete_token() should call keyring.delete_password."""
        from src.security.credential_manager import delete_token

        mock_kr = MagicMock()
        mock_keyring_fn.return_value = mock_kr

        delete_token()
        mock_kr.delete_password.assert_called_once()

    @patch("src.security.credential_manager._get_keyring")
    def test_corrupt_token_returns_none(self, mock_keyring_fn):
        """Corrupted stored token should return None and not raise."""
        from src.security.credential_manager import load_token

        mock_kr = MagicMock()
        mock_kr.get_password.return_value = "not-valid-json{{{"
        mock_keyring_fn.return_value = mock_kr

        result = load_token()
        assert result is None

    @patch("src.security.credential_manager._get_keyring")
    def test_multi_account_store_list_load_and_delete(self, mock_keyring_fn):
        """Multiple Gmail accounts should be stored, listed, loaded, and removed independently."""
        from src.security.credential_manager import (
            store_token, load_token, list_accounts, delete_token,
        )

        storage = {}
        mock_kr = MagicMock()
        mock_kr.set_password.side_effect = lambda svc, key, val: storage.update({key: val})
        mock_kr.get_password.side_effect = lambda svc, key: storage.get(key)
        mock_kr.delete_password.side_effect = lambda svc, key: storage.pop(key, None)
        mock_keyring_fn.return_value = mock_kr

        store_token({"token": "tok1", "refresh_token": "ref1"}, email="Alice@gmail.com")
        store_token({"token": "tok2", "refresh_token": "ref2"}, email="bob@gmail.com")

        assert list_accounts() == ["alice@gmail.com", "bob@gmail.com"]
        assert load_token("alice@gmail.com")["token"] == "tok1"
        assert load_token("bob@gmail.com")["token"] == "tok2"

        delete_token(email="alice@gmail.com")
        assert list_accounts() == ["bob@gmail.com"]
        assert load_token("alice@gmail.com") is None
        assert load_token("bob@gmail.com")["token"] == "tok2"


class TestClipboardGuard:

    @patch("src.security.clipboard_guard._get_pyperclip")
    def test_copy_otp_calls_pyperclip(self, mock_pc_fn):
        """copy_otp_to_clipboard should call pyperclip.copy with the OTP."""
        from src.security.clipboard_guard import copy_otp_to_clipboard

        mock_pc = MagicMock()
        mock_pc_fn.return_value = mock_pc

        copy_otp_to_clipboard("482910", wipe_after_seconds=1)
        mock_pc.copy.assert_called_once_with("482910")

    @patch("src.security.clipboard_guard._get_pyperclip")
    def test_clear_clipboard_now(self, mock_pc_fn):
        """clear_clipboard_now should call pyperclip.copy with empty string."""
        from src.security.clipboard_guard import clear_clipboard_now

        mock_pc = MagicMock()
        mock_pc_fn.return_value = mock_pc

        clear_clipboard_now()
        mock_pc.copy.assert_called_with("")
