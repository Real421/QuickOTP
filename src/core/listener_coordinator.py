"""
core/listener_coordinator.py — Unified Dual-Mode Connection & Listener State
=============================================================================
Coordinates Quick Connect (IMAP IDLE) and Google Cloud OAuth (Pub/Sub)
so only the active mode listens at any moment, preventing duplicate OTP
triggers while keeping zero-CPU sleep for whichever backend is inactive.
"""

from __future__ import annotations

import logging
import threading
from typing import Callable, Optional

from src.core.imap_listener import ImapListener
from src.core.pubsub_listener import PubSubListener
from src.security.credential_manager import (
    list_imap_accounts,
    load_imap_credentials,
)

logger = logging.getLogger(__name__)


def get_connection_state(config, auth_manager, include_accounts: bool = True) -> dict:
    """
    Single source of truth for the active account, backend mode, and saved accounts
    across Quick Connect (IMAP) and Google Cloud OAuth.
    """
    preferred_mode = (getattr(config, "auth_mode", "auto") or "auto").strip().lower()
    imap_email_cfg = (getattr(config, "imap_email", "") or "").strip().lower()

    imap_creds = None
    imap_accounts: list[str] = []
    if preferred_mode != "oauth" or include_accounts:
        try:
            if include_accounts:
                imap_accounts = list_imap_accounts()
            if preferred_mode != "oauth":
                imap_creds = load_imap_credentials(imap_email_cfg or None)
        except Exception as exc:
            logger.debug("Could not inspect IMAP credentials: %s", exc)

    oauth_connected = bool(auth_manager and auth_manager.is_authenticated())
    oauth_email = ""
    oauth_accounts: list[str] = []
    if auth_manager:
        try:
            oauth_email = (auth_manager.get_user_email() or "").strip().lower()
        except Exception:
            oauth_email = ""
        if include_accounts:
            try:
                raw_oauth = auth_manager.list_saved_accounts()
                if isinstance(raw_oauth, list):
                    oauth_accounts = [str(a).strip().lower() for a in raw_oauth if str(a).strip()]
            except Exception:
                oauth_accounts = []

    if preferred_mode == "imap":
        if imap_creds:
            mode = "imap"
        elif oauth_connected:
            mode = "oauth"
        else:
            mode = "none"
    elif preferred_mode == "oauth":
        if oauth_connected:
            mode = "oauth"
        elif imap_creds:
            mode = "imap"
        else:
            mode = "none"
    else:  # "auto" (prefers Quick Connect IMAP if configured, else OAuth)
        if imap_creds:
            mode = "imap"
        elif oauth_connected:
            mode = "oauth"
        else:
            mode = "none"

    if mode == "imap" and imap_creds:
        active_email = imap_creds["email"]
        mode_label = "Quick Connect (IMAP)"
        imap_host = f"{imap_creds.get('imap_host', 'imap.gmail.com')}:{imap_creds.get('imap_port', 993)}"
    elif mode == "oauth":
        active_email = oauth_email
        mode_label = "Google Cloud OAuth"
        imap_host = ""
    else:
        active_email = ""
        mode_label = "Not Connected"
        imap_host = ""

    return {
        "connected": mode != "none",
        "mode": mode,
        "mode_label": mode_label,
        "email": active_email,
        "imap_host": imap_host,
        "imap_accounts": imap_accounts,
        "oauth_accounts": oauth_accounts,
    }


class DualModeListener:
    """
    Unified listener managing both ImapListener and PubSubListener behind the
    standard listener contract (is_paused, pause, resume, toggle_pause, reset_watch, run, stop).
    """

    def __init__(
        self,
        config,
        auth_manager,
        otp_parser,
        on_otp_callback: Callable,
        imap_listener: Optional[ImapListener] = None,
        pubsub_listener: Optional[PubSubListener] = None,
    ):
        self._config = config
        self._auth = auth_manager
        self._paused_event = threading.Event()
        self._stop_event = threading.Event()
        self.imap = imap_listener or ImapListener(config, otp_parser, on_otp_callback)
        self.pubsub = pubsub_listener or PubSubListener(config, auth_manager, otp_parser, on_otp_callback)
        self._threads: list[threading.Thread] = []

    def active_mode(self) -> str:
        return get_connection_state(self._config, self._auth)["mode"]

    @property
    def is_paused(self) -> bool:
        return self._paused_event.is_set()

    def sync_active_backend(self) -> str:
        """Ensure only the currently selected backend runs when unpaused."""
        mode = self.active_mode()
        if self._paused_event.is_set() or mode == "none":
            self.imap.pause()
            self.pubsub.pause()
            return mode

        if mode == "imap":
            self.pubsub.pause()
            self.imap.resume()
        else:
            self.imap.pause()
            self.pubsub.resume()
        return mode

    def pause(self) -> None:
        self._paused_event.set()
        self.imap.pause()
        self.pubsub.pause()
        logger.info("DualModeListener paused")

    def resume(self) -> None:
        self._paused_event.clear()
        mode = self.sync_active_backend()
        logger.info("DualModeListener resumed (mode=%s)", mode)

    def toggle_pause(self) -> bool:
        if self.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    def reset_watch(self) -> None:
        self.imap.reset_watch()
        self.pubsub.reset_watch()
        mode = self.sync_active_backend()
        logger.info("DualModeListener reset complete (active mode=%s)", mode)

    def run(self) -> None:
        """Start both backend worker loops in supervised daemon threads until stop()."""
        self.sync_active_backend()
        self._threads = [
            threading.Thread(target=self.imap.run, name="ImapListener", daemon=True),
            threading.Thread(target=self.pubsub.run, name="PubSubListener", daemon=True),
        ]
        for th in self._threads:
            th.start()

        while not self._stop_event.is_set():
            self._stop_event.wait(0.5)

        for th in self._threads:
            th.join(timeout=1.5)
        logger.info("DualModeListener stopped cleanly")

    def stop(self) -> None:
        self._stop_event.set()
        self.imap.stop()
        self.pubsub.stop()
