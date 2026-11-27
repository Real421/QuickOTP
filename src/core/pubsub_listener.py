"""
core/pubsub_listener.py — Gmail Push Notifications via Google Cloud Pub/Sub
============================================================================
Architecture:
  1. We call Gmail API `users.watch()` to register our Pub/Sub topic
     for the authenticated mailbox. Gmail sends a notification to our
     topic whenever a new message arrives.
  2. We use the Google Cloud Pub/Sub *Pull* (StreamingPull) API — this
     works from any local desktop without needing a public webhook URL.
  3. When a notification fires, we fetch only the new message headers +
     body via Gmail API, run the OTP parser, and invoke the callback.
  4. The Gmail watch auto-renews every 5 days (expires at 7 days).

Thread safety:
  - `run()` blocks; call it in a daemon thread.
  - `stop()` signals a clean shutdown from any thread.
"""

from __future__ import annotations
import base64
import json
import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# How long (seconds) to wait between reconnection attempts after an error
_RECONNECT_DELAYS = [5, 10, 30, 60, 120]  # exponential-ish backoff


class PubSubListener:
    """
    Listens for Gmail Push Notifications via Pub/Sub StreamingPull.

    Args:
        config:           AppConfig instance.
        auth_manager:     AuthManager instance (provides credentials).
        otp_parser:       OTPParser instance.
        on_otp_callback:  Called with (OTPResult, sender_email, subject) on detection.
    """

    def __init__(self, config, auth_manager, otp_parser,
                 on_otp_callback: Callable):
        self._config = config
        self._auth = auth_manager
        self._parser = otp_parser
        self._on_otp = on_otp_callback
        self._stop_event = threading.Event()
        self._paused_event = threading.Event()
        self._wake_event = threading.Event()
        self._state_lock = threading.Lock()
        self._dedup_lock = threading.Lock()
        self._active_future = None
        self._stream_wake: Optional[threading.Event] = None
        # Insertion-ordered dict used as an LRU-bounded set (retains newest msg IDs)
        self._processed_message_ids: dict[str, None] = {}
        self._recent_otps: dict[tuple[str, str], float] = {}
        self._watch_expiry: float = 0.0  # Unix timestamp
        self._last_history_id: Optional[int] = None

    # ------------------------------------------------------------------
    # Path / Resource Name Helpers
    # ------------------------------------------------------------------

    def get_topic_name(self) -> str:
        """
        Return the fully-qualified Pub/Sub topic name:
        'projects/<project_id>/topics/<topic_id>'
        """
        project_id = (self._config.gcp_project_id or "").strip()
        if not project_id:
            raise ValueError(
                "GCP Project ID is not configured in config/app_settings.json. "
                "Run RUN_SETUP.bat or set 'gcp_project_id' in Settings."
            )
        topic_id = getattr(self._config, "pubsub_topic", "email-otp-autofill").strip()
        if topic_id.startswith("projects/"):
            return topic_id
        return f"projects/{project_id}/topics/{topic_id}"

    def get_subscription_path(self) -> str:
        """
        Return the fully-qualified Pub/Sub subscription path:
        'projects/<project_id>/subscriptions/<subscription_id>'
        """
        sub_name = (self._config.pubsub_subscription or "email-otp-autofill-sub").strip()
        if sub_name.startswith("projects/"):
            return sub_name
        project_id = (self._config.gcp_project_id or "").strip()
        if not project_id:
            raise ValueError(
                "GCP Project ID is not configured in config/app_settings.json. "
                "Run RUN_SETUP.bat or set 'gcp_project_id' in Settings."
            )
        return f"projects/{project_id}/subscriptions/{sub_name}"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_paused(self) -> bool:
        """Return True if listening is currently paused by the user."""
        return self._paused_event.is_set()

    def pause(self) -> None:
        """Pause email listening (closes active stream for 0% idle battery use)."""
        self._paused_event.set()
        self._cancel_active_stream()
        self._wake_event.set()
        logger.info("PubSubListener paused")

    def resume(self) -> None:
        """Resume email listening."""
        self._paused_event.clear()
        self._wake_event.set()
        logger.info("PubSubListener resumed")

    def toggle_pause(self) -> bool:
        """Toggle pause state and return the new is_paused boolean."""
        if self.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    def reset_watch(self) -> None:
        """Reset watch & history state (used after switching Gmail accounts)."""
        self._watch_expiry = 0.0
        self._last_history_id = None
        with self._dedup_lock:
            self._processed_message_ids.clear()
            self._recent_otps.clear()
        self._cancel_active_stream()
        self._wake_event.set()
        logger.info("PubSubListener watch reset requested")

    def _cancel_active_stream(self) -> None:
        """Cancel any active StreamingPullFuture and wake the stream loop."""
        with self._state_lock:
            future = self._active_future
            wake = self._stream_wake
        if future is not None:
            try:
                future.cancel()
            except Exception:
                pass
        if wake is not None:
            wake.set()

    def run(self) -> None:
        """
        Main loop — blocks until stop() is called.
        Uses gRPC StreamingPull (zero-polling kernel wait) and automatically
        reconnects on transient network errors.
        """
        attempt = 0
        while not self._stop_event.is_set():
            try:
                if self._paused_event.is_set():
                    self._wake_event.clear()
                    # Re-check after clearing to avoid missed wakeup race
                    if self._paused_event.is_set() and not self._stop_event.is_set():
                        self._wake_event.wait()
                    continue

                if not self._auth.is_authenticated():
                    logger.debug("PubSubListener: not authenticated — sleeping")
                    self._wake_event.clear()
                    if not self._auth.is_authenticated() and not self._stop_event.is_set():
                        self._wake_event.wait(30)
                    continue

                self._ensure_watch_active()
                self._stream_pull_loop()
                attempt = 0  # Reset backoff on clean exit

            except KeyboardInterrupt:
                break
            except Exception as exc:
                if self._stop_event.is_set() or self._paused_event.is_set():
                    attempt = 0
                    continue
                delay = _RECONNECT_DELAYS[min(attempt, len(_RECONNECT_DELAYS) - 1)]
                logger.error(
                    "PubSubListener error (attempt %d): %s — retrying in %ds",
                    attempt + 1, exc, delay
                )
                self._stop_event.wait(delay)
                attempt += 1

        logger.info("PubSubListener stopped cleanly")

    def stop(self) -> None:
        """Signal the listener to shut down immediately."""
        self._stop_event.set()
        self._cancel_active_stream()
        self._wake_event.set()
        logger.debug("PubSubListener stop requested")

    # ------------------------------------------------------------------
    # Private — Gmail Watch
    # ------------------------------------------------------------------

    def _ensure_watch_active(self) -> None:
        """Register (or renew) the Gmail watch if it's missing or near expiry."""
        # Renew if expiry is within 24 hours
        if time.time() < self._watch_expiry - 86_400:
            return

        logger.info("Registering Gmail watch on Pub/Sub topic")
        try:
            from src.core.auth_manager import _build_gmail_service
            creds = self._auth.get_credentials()
            service = _build_gmail_service(creds)

            topic_name = self.get_topic_name()
            logger.debug("Gmail watch topicName: %s", topic_name)

            response = service.users().watch(
                userId="me",
                body={
                    "topicName": topic_name,
                    "labelIds": ["INBOX"],
                    "labelFilterBehavior": "INCLUDE",
                }
            ).execute()

            self._watch_expiry = int(response.get("expiration", 0)) / 1000
            if response.get("historyId"):
                new_hid = int(response["historyId"])
                if self._last_history_id is None:
                    self._last_history_id = new_hid
            logger.info(
                "Gmail watch registered (historyId=%s). Expiry: %s",
                response.get("historyId", "?"),
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self._watch_expiry))
            )
        except Exception as exc:
            logger.error("Failed to register Gmail watch: %s", exc)
            raise

    # ------------------------------------------------------------------
    # Private — Pub/Sub Pull
    # ------------------------------------------------------------------

    def _stream_pull_loop(self) -> None:
        """
        Listen via Google Cloud Pub/Sub StreamingPull (subscriber.subscribe).
        Sleeps in OS socket wait using near-zero CPU/battery until a
        push notification arrives or watch renewal is due.
        """
        from google.cloud import pubsub_v1
        from google.cloud.pubsub_v1.types import FlowControl

        subscription_path = self.get_subscription_path()
        creds = self._auth.get_credentials()
        subscriber = pubsub_v1.SubscriberClient(credentials=creds)

        logger.info("Starting battery-friendly StreamingPull on: %s", subscription_path)

        stream_wake = threading.Event()

        def _on_message(message) -> None:
            try:
                if not self._paused_event.is_set() and not self._stop_event.is_set():
                    self._handle_notification(message)
            finally:
                try:
                    message.ack()
                except Exception:
                    pass

        with subscriber:
            future = subscriber.subscribe(
                subscription_path,
                callback=_on_message,
                flow_control=FlowControl(max_messages=10),
            )
            with self._state_lock:
                self._active_future = future
                self._stream_wake = stream_wake

            future.add_done_callback(lambda _f: stream_wake.set())

            try:
                while not self._stop_event.is_set() and not self._paused_event.is_set():
                    # Sleep up to 1 hour between Gmail watch renewal checks (0% idle CPU)
                    stream_wake.wait(timeout=3600)
                    stream_wake.clear()

                    if self._stop_event.is_set() or self._paused_event.is_set():
                        break

                    if future.done():
                        exc = future.exception(timeout=0)
                        if exc is not None:
                            raise exc
                        break

                    # Periodic watch renewal check (renews if <24h remaining)
                    self._ensure_watch_active()
            finally:
                with self._state_lock:
                    self._active_future = None
                    self._stream_wake = None
                try:
                    future.cancel()
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Private — Message Processing
    # ------------------------------------------------------------------

    def _handle_notification(self, pubsub_message) -> None:
        """
        Process a single Pub/Sub message from Gmail.
        Gmail sends a notification with {emailAddress, historyId} — we
        then fetch the actual new messages via Gmail API.
        """
        try:
            if not self._auth.is_authenticated() or self._paused_event.is_set():
                return
            payload = json.loads(pubsub_message.data.decode("utf-8"))
            history_id = payload.get("historyId")
            if not history_id:
                return
            logger.debug("Received Gmail notification — historyId: %s", history_id)
            self._fetch_new_messages(int(history_id))
        except Exception as exc:
            logger.warning("Failed to handle Pub/Sub notification: %s", exc)

    def _mark_message_seen(self, msg_id: str) -> bool:
        """
        Atomically check & record `msg_id` using insertion order.
        Returns True if newly seen, False if already processed.
        """
        with self._dedup_lock:
            if msg_id in self._processed_message_ids:
                return False
            self._processed_message_ids[msg_id] = None
            while len(self._processed_message_ids) > 500:
                oldest_key = next(iter(self._processed_message_ids))
                del self._processed_message_ids[oldest_key]
            return True

    def _is_duplicate_otp(self, code: str, sender: str, cooldown_seconds: float = 30.0) -> bool:
        """Suppress duplicate notifications for the identical (code, sender) within cooldown."""
        key = (code, (sender or "").strip().lower())
        now = time.monotonic()
        with self._dedup_lock:
            # Prune expired entries
            expired = [k for k, ts in self._recent_otps.items() if (now - ts) >= cooldown_seconds]
            for k in expired:
                del self._recent_otps[k]
            if key in self._recent_otps:
                return True
            self._recent_otps[key] = now
            return False

    def _fetch_new_messages(self, history_id: int) -> None:
        """
        Use Gmail API history feed to find new message IDs, then
        fetch and parse each one.
        """
        try:
            from src.core.auth_manager import _build_gmail_service
            creds = self._auth.get_credentials()
            service = _build_gmail_service(creds)

            start_id = (
                self._last_history_id
                if self._last_history_id and self._last_history_id < history_id
                else max(1, history_id - 1)
            )

            history = service.users().history().list(
                userId="me",
                startHistoryId=start_id,
                historyTypes=["messageAdded"],
                labelId="INBOX",
            ).execute()

            self._last_history_id = max(self._last_history_id or 0, history_id)

            messages_added = []
            for record in history.get("history", []):
                messages_added.extend(record.get("messagesAdded", []))

            for item in messages_added:
                msg_id = item["message"]["id"]
                if not self._mark_message_seen(msg_id):
                    continue
                self._process_message(service, msg_id)

        except Exception as exc:
            # Reset stale startHistoryId if Gmail rejected it (e.g. 404 historyId too old)
            if "404" in str(exc):
                self._last_history_id = history_id
            logger.error("Failed to fetch new messages: %s", exc)

    def _process_message(self, service, msg_id: str) -> None:
        """Fetch a full message, parse for OTP, invoke callback if found."""
        try:
            msg = service.users().messages().get(
                userId="me",
                id=msg_id,
                format="full",
            ).execute()

            subject, sender, body_html, body_plain = self._extract_parts(msg)

            # Respect user's ignored senders list
            sender_lower = sender.lower()
            for ignored in getattr(self._config, "ignored_senders", []):
                if ignored and ignored.lower() in sender_lower:
                    logger.debug("Message %s skipped — sender ignored", msg_id)
                    return

            # Quick pre-filter using plain text or stripped HTML
            from src.core.otp_parser import _TRIGGER_RE, _strip_html
            preview = body_plain[:500] if body_plain else _strip_html(body_html)[:500]
            if not _TRIGGER_RE.search(subject) and not _TRIGGER_RE.search(preview):
                logger.debug("Message %s skipped — no OTP trigger phrase", msg_id)
                return

            result = self._parser.extract(subject, body_html, body_plain)
            if result:
                if self._is_duplicate_otp(result.code, sender):
                    logger.info("Duplicate OTP from '%s' suppressed within cooldown", sender)
                    return
                logger.info(
                    "OTP found in message from '%s' — confidence=%.2f",
                    sender, result.confidence
                )
                self._on_otp(result, sender, subject)
            else:
                logger.debug("No OTP found in message %s", msg_id)

        except Exception as exc:
            logger.error("Error processing message %s: %s", msg_id, exc)

    @staticmethod
    def _extract_parts(msg: dict) -> tuple[str, str, str, str]:
        """
        Extract subject, sender, HTML body, and plain-text body from
        a Gmail API full-format message dict.
        """
        headers = {h["name"].lower(): h["value"]
                   for h in msg.get("payload", {}).get("headers", [])}
        subject = headers.get("subject", "")
        sender = headers.get("from", "")

        body_html = ""
        body_plain = ""

        def _decode_part(part: dict) -> None:
            nonlocal body_html, body_plain
            mime = part.get("mimeType", "")
            data = part.get("body", {}).get("data", "")
            if data:
                decoded = base64.urlsafe_b64decode(data + "==").decode("utf-8", errors="replace")
                if mime == "text/html":
                    body_html = body_html or decoded
                elif mime == "text/plain":
                    body_plain = body_plain or decoded
            for sub in part.get("parts", []):
                _decode_part(sub)

        _decode_part(msg.get("payload", {}))
        return subject, sender, body_html, body_plain
