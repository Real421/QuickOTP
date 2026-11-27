"""
tests/unit/test_setup_wizard.py — Unit tests for setup wizard validation
"""
import sys
import json
import tempfile
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


class TestOAuthClientValidation:

    def test_missing_file_returns_false(self):
        from src.core.setup_wizard import validate_oauth_client_file
        with patch("src.core.setup_wizard.OAUTH_CLIENT_PATH",
                   Path("C:/nonexistent/path/oauth_client.json")):
            ok, msg = validate_oauth_client_file()
        assert ok is False
        assert "not found" in msg.lower() or "oauth_client.json" in msg

    def test_valid_desktop_credentials(self, tmp_path):
        from src.core.setup_wizard import validate_oauth_client_file
        fake = {
            "installed": {
                "client_id": "123456.apps.googleusercontent.com",
                "client_secret": "secret",
                "redirect_uris": ["urn:ietf:wg:oauth:2.0:oob"],
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        }
        f = tmp_path / "oauth_client.json"
        f.write_text(json.dumps(fake), encoding="utf-8")
        with patch("src.core.setup_wizard.OAUTH_CLIENT_PATH", f):
            ok, msg = validate_oauth_client_file()
        assert ok is True
        assert "valid" in msg.lower() or "✅" in msg

    def test_wrong_credential_type(self, tmp_path):
        from src.core.setup_wizard import validate_oauth_client_file
        # Service account key — wrong type
        fake = {"type": "service_account", "project_id": "test"}
        f = tmp_path / "oauth_client.json"
        f.write_text(json.dumps(fake), encoding="utf-8")
        with patch("src.core.setup_wizard.OAUTH_CLIENT_PATH", f):
            ok, msg = validate_oauth_client_file()
        assert ok is False

    def test_invalid_json(self, tmp_path):
        from src.core.setup_wizard import validate_oauth_client_file
        f = tmp_path / "oauth_client.json"
        f.write_text("{{not valid json", encoding="utf-8")
        with patch("src.core.setup_wizard.OAUTH_CLIENT_PATH", f):
            ok, msg = validate_oauth_client_file()
        assert ok is False
        assert "json" in msg.lower()


class TestProjectIdValidation:

    @pytest.mark.parametrize("project_id,expected_ok", [
        ("my-project-123456", True),
        ("email-otp-autofill-429103", True),
        ("test-proj", True),
        ("", False),               # Empty
        ("a", False),              # Too short
        ("MY-PROJECT", False),     # Uppercase
        ("project with spaces", False),  # Spaces
        ("123project", False),     # Starts with digit
        ("-project", False),       # Starts with hyphen
    ])
    def test_project_id_formats(self, project_id, expected_ok):
        from src.core.setup_wizard import validate_project_id
        ok, msg = validate_project_id(project_id)
        assert ok is expected_ok, f"project_id={project_id!r}: expected ok={expected_ok}, got {ok}. msg={msg}"
