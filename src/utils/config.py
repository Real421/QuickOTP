"""
utils/config.py — Application configuration (non-secret settings only)
=======================================================================
Secrets (OAuth client_id, client_secret, tokens) are stored ONLY in
Windows Credential Manager — never in this file or any JSON on disk.
"""

from __future__ import annotations
import json
import logging
import os
import sys
from pathlib import Path
from dataclasses import dataclass, field, asdict

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if getattr(sys, "frozen", False):
    CONFIG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "QuickOTP" / "config"
else:
    CONFIG_DIR = PROJECT_ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "app_settings.json"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

# Path where the user places their downloaded OAuth client_secret JSON
OAUTH_CLIENT_FILE = CONFIG_DIR / "oauth_client.json"


@dataclass
class AppConfig:
    """All user-tunable, non-sensitive application settings."""

    VERSION: str = "1.0.0"

    # --- Gmail / Pub/Sub ---
    # Active login backend: "auto" (prefers IMAP if configured, else OAuth), "imap", or "oauth"
    auth_mode: str = "auto"
    # Quick Connect (IMAP) account address & server settings (App Password lives in Windows Credential Manager)
    imap_email: str = ""
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    # The user's Gmail address (populated after first auth)
    gmail_address: str = ""
    # Google Cloud project ID (populated during setup)
    gcp_project_id: str = ""
    # Pub/Sub subscription name (created by setup wizard)
    pubsub_subscription: str = "email-otp-autofill-sub"
    # How often (seconds) to renew the Gmail watch before 7-day expiry
    watch_renewal_interval_hours: int = 120  # renew every 5 days

    # --- OTP Detection ---
    otp_min_digits: int = 4
    otp_max_digits: int = 8
    otp_expiry_seconds: int = 300  # OTP popup auto-dismisses after this

    # --- Autofill ---
    autofill_delay_ms: int = 300          # ms to wait before injecting input
    clipboard_clear_delay_seconds: int = 30
    prefer_uia: bool = True              # Try UIA before clipboard fallback
    require_confirmation: bool = False   # True = click button, False = auto

    # --- UI ---
    popup_corner: str = "bottom-right"   # "bottom-right" | "bottom-left" | "top-right"
    popup_timeout_seconds: int = 30
    show_masked_otp: bool = True         # Show ●●●●●● until revealed
    start_with_windows: bool = False
    notification_sound: bool = True

    # --- Privacy ---
    keep_history_count: int = 20         # Max recent OTPs kept in memory
    ignored_senders: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self) -> None:
        """Persist settings to disk (non-sensitive only)."""
        try:
            data = asdict(self)
            # Remove runtime-only / constant fields
            data.pop("VERSION", None)
            CONFIG_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
            logger.debug("Settings saved to %s", CONFIG_FILE)
        except OSError as exc:
            logger.error("Failed to save settings: %s", exc)

    @classmethod
    def load(cls) -> "AppConfig":
        """Load settings from disk, falling back to defaults."""
        config = cls()
        if CONFIG_FILE.exists():
            try:
                data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
                for key, value in data.items():
                    if hasattr(config, key):
                        setattr(config, key, value)
                logger.debug("Settings loaded from %s", CONFIG_FILE)
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Could not load settings (%s) — using defaults", exc)
        return config
