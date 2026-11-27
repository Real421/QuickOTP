"""
core/auth_manager.py — Gmail OAuth 2.0 Authentication Manager
==============================================================
Handles:
  - First-time OAuth flow (opens browser, handles redirect on localhost)
  - Token persistence via Windows Credential Manager (DPAPI)
  - Automatic token refresh before expiry
  - Graceful sign-out / revocation
"""

from __future__ import annotations
import json
import logging
import threading
from pathlib import Path
from typing import Optional, Callable

logger = logging.getLogger(__name__)

# Gmail read-only scope is the ONLY permission we request
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/pubsub",
]

REDIRECT_URI = "http://localhost:8765"
HTTP_TIMEOUT_SECONDS = 15
OAUTH_TIMEOUT_SECONDS = 120


def _make_timeout_request(timeout: int = HTTP_TIMEOUT_SECONDS):
    """Create a Google auth Request object that enforces a strict HTTP timeout."""
    from google.auth.transport.requests import Request

    class _TimeoutRequest(Request):
        def __call__(self, url, method="GET", body=None, headers=None,
                     timeout=timeout, **kwargs):
            return super().__call__(
                url, method=method, body=body, headers=headers,
                timeout=timeout, **kwargs
            )

    return _TimeoutRequest()


def _build_gmail_service(creds, timeout: int = HTTP_TIMEOUT_SECONDS):
    """Build a Gmail API client with a strict HTTP socket timeout."""
    import httplib2
    import google_auth_httplib2
    from googleapiclient.discovery import build

    authed_http = google_auth_httplib2.AuthorizedHttp(
        creds, http=httplib2.Http(timeout=timeout)
    )
    return build("gmail", "v1", http=authed_http, cache_discovery=False)


def _run_cancellable_local_server(
    flow,
    cancel_event: threading.Event,
    port: int,
    timeout_seconds: int,
    prompt: str = "",
):
    """
    Run Google OAuth local callback server with 0.35s poll slices so closing
    the browser tab + clicking Cancel or retrying supersedes immediately instead
    of blocking the port and thread for the full timeout.
    """
    import time
    import webbrowser
    import wsgiref.simple_server
    import wsgiref.util
    from google_auth_oauthlib.flow import (
        _ExclusiveWSGIServer,
        _WSGIRequestHandler,
        WSGITimeoutError,
    )

    class _SafeRedirectWSGIApp:
        def __init__(self, success_message: str):
            self.last_request_uri: Optional[str] = None
            self._success_message = success_message

        def __call__(self, environ, start_response):
            path = environ.get("PATH_INFO", "")
            if path == "/favicon.ico":
                try:
                    from src.ui.branding import get_favicon_png_bytes
                    icon_bytes = get_favicon_png_bytes()
                    start_response(
                        "200 OK",
                        [("Content-Type", "image/png"), ("Content-Length", str(len(icon_bytes)))],
                    )
                    return [icon_bytes]
                except Exception:
                    start_response("204 No Content", [])
                    return [b""]
            start_response("200 OK", [("Content-type", "text/plain; charset=utf-8")])
            self.last_request_uri = wsgiref.util.request_uri(environ)
            return [self._success_message.encode("utf-8")]

    wsgi_app = _SafeRedirectWSGIApp(
        "✅ QuickOTP authentication complete! You may close this tab."
    )
    local_server = wsgiref.simple_server.make_server(
        "localhost",
        port,
        wsgi_app,
        server_class=_ExclusiveWSGIServer,
        handler_class=_WSGIRequestHandler,
    )

    try:
        flow.redirect_uri = f"http://localhost:{local_server.server_port}/"
        auth_kwargs = {"prompt": prompt} if prompt else {}
        auth_url, _ = flow.authorization_url(**auth_kwargs)
        webbrowser.open(auth_url, new=1, autoraise=True)

        local_server.timeout = 0.35
        deadline = time.monotonic() + timeout_seconds
        while (
            wsgi_app.last_request_uri is None
            and not cancel_event.is_set()
            and time.monotonic() < deadline
        ):
            local_server.handle_request()

        if cancel_event.is_set():
            raise InterruptedError("OAuth login cancelled or superseded")

        if wsgi_app.last_request_uri is None:
            raise WSGITimeoutError(
                "Timed out waiting for response from authorization server"
            )

        authorization_response = wsgi_app.last_request_uri.replace("http", "https", 1)
        flow.fetch_token(authorization_response=authorization_response)
        return flow.credentials
    finally:
        local_server.server_close()


class AuthManager:
    """
    Manages Gmail OAuth 2.0 credentials with Windows Credential Manager storage.

    Usage:
        manager = AuthManager(config)
        if not manager.is_authenticated():
            manager.authenticate(on_complete=callback)
        creds = manager.get_credentials()
    """

    def __init__(self, config):
        self._config = config
        self._credentials = None          # google.oauth2.credentials.Credentials
        self._lock = threading.Lock()
        self._auth_state_lock = threading.Lock()
        self._auth_in_progress: bool = False
        self._current_generation: int = 0
        self._active_cancel_event: Optional[threading.Event] = None
        self._active_auth_thread: Optional[threading.Thread] = None

        # Lazy-load stored credentials on creation
        self._try_load_stored_credentials()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def is_authenticating(self) -> bool:
        """Return True while an interactive OAuth browser flow is running."""
        with self._auth_state_lock:
            return self._auth_in_progress

    def is_authenticated(self) -> bool:
        """Return True if we have valid (possibly refresh-able) credentials."""
        with self._lock:
            return (
                self._credentials is not None
                and (self._credentials.valid or self._credentials.refresh_token)
            )

    def get_credentials(self):
        """
        Return valid credentials, refreshing if needed.
        Raises RuntimeError if not authenticated.
        """
        with self._lock:
            if self._credentials is None:
                raise RuntimeError("Not authenticated. Call authenticate() first.")
            self._ensure_refreshed()
            return self._credentials

    def cancel_auth(self) -> bool:
        """
        Immediately cancel any pending interactive OAuth browser flow and reset
        state so the UI and subsequent login/switch attempts are never blocked.
        """
        with self._auth_state_lock:
            was_running = self._auth_in_progress
            self._current_generation += 1
            if self._active_cancel_event is not None:
                self._active_cancel_event.set()
            self._active_cancel_event = None
            self._auth_in_progress = False
        if was_running:
            logger.info("Pending OAuth login cancelled; state reset immediately")
        return was_running

    def authenticate(
        self,
        on_complete: Optional[Callable[[bool], None]] = None,
        prompt: str = "login select_account",
        supersede: bool = True,
    ) -> bool:
        """
        Start the OAuth flow in a background thread (opens the browser).
        Calls on_complete(success: bool) when finished.
        If `supersede=True` and a previous OAuth tab was left open/abandoned,
        cleanly cancels and supersedes the stale flow without blocking.
        """
        with self._auth_state_lock:
            if self._auth_in_progress:
                if not supersede:
                    logger.info("OAuth flow already in progress — ignoring duplicate request")
                    return False
                logger.info("Superseding previous pending OAuth flow with a fresh attempt")
                if self._active_cancel_event is not None:
                    self._active_cancel_event.set()
            prev_thread = self._active_auth_thread
            self._current_generation += 1
            my_gen = self._current_generation
            my_cancel = threading.Event()
            self._active_cancel_event = my_cancel
            self._auth_in_progress = True

            thread = threading.Thread(
                target=self._run_oauth_flow,
                args=(my_gen, my_cancel, prev_thread, on_complete, prompt),
                name=f"OAuthFlow-{my_gen}",
                daemon=True,
            )
            self._active_auth_thread = thread

        thread.start()
        return True

    def list_saved_accounts(self) -> list[str]:
        """Return all Gmail accounts stored in Windows Credential Manager."""
        from src.security.credential_manager import list_accounts
        accounts = list_accounts()
        active = (self._config.gmail_address or "").strip().lower()
        if active and self.is_authenticated() and active not in accounts:
            accounts.insert(0, active)
        return accounts

    def switch_to_account(self, email: str) -> bool:
        """
        Switch the active Gmail session to a previously authenticated account
        stored in Windows Credential Manager.
        """
        from src.security.credential_manager import load_token, store_token
        from google.oauth2.credentials import Credentials

        norm_email = email.strip().lower()
        token_data = load_token(norm_email)
        if token_data is None:
            logger.warning("No stored token found for %s", norm_email)
            return False

        try:
            creds = Credentials(
                token=token_data.get("token"),
                refresh_token=token_data.get("refresh_token"),
                token_uri=token_data.get("token_uri", "https://oauth2.googleapis.com/token"),
                client_id=token_data.get("client_id"),
                client_secret=token_data.get("client_secret"),
                scopes=token_data.get("scopes", SCOPES),
            )
            # Refresh BEFORE replacing active credentials so failures don't break current session
            if not creds.valid:
                if not creds.refresh_token:
                    raise RuntimeError("Stored token is expired and has no refresh_token")
                creds.refresh(_make_timeout_request())

            with self._lock:
                self._credentials = creds

            store_token(
                {
                    "token": creds.token,
                    "refresh_token": creds.refresh_token,
                    "token_uri": creds.token_uri,
                    "client_id": creds.client_id,
                    "client_secret": creds.client_secret,
                    "scopes": list(creds.scopes) if creds.scopes else SCOPES,
                },
                email=norm_email,
            )
            self._config.gmail_address = norm_email
            self._config.save()
            logger.info("Switched active Gmail account to: %s", norm_email)
            return True
        except Exception as exc:
            logger.error("Failed to switch to account %s: %s", norm_email, exc, exc_info=True)
            return False

    def sign_out(self, email: Optional[str] = None) -> None:
        """Revoke and delete stored credentials for the active or specified account."""
        from src.security.credential_manager import delete_token
        target_email = (email or self._config.gmail_address or "").strip().lower() or None
        active_email = (self._config.gmail_address or "").strip().lower()

        with self._lock:
            is_active = (target_email is None) or (target_email == active_email)
            if is_active and self._credentials is not None:
                try:
                    self._revoke()
                except Exception as exc:
                    logger.warning("Token revocation failed (continuing): %s", exc)
                self._credentials = None
            delete_token(email=target_email)

        if is_active:
            self._config.gmail_address = ""
            self._config.save()

        logger.info("User signed out — credentials cleared")

    def get_user_email(self) -> str:
        """Return the authenticated Gmail address."""
        return self._config.gmail_address or "Unknown"

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _try_load_stored_credentials(self) -> None:
        """Attempt to restore previously stored credentials from Credential Manager."""
        from src.security.credential_manager import load_token, store_token
        from google.oauth2.credentials import Credentials

        active_email = (self._config.gmail_address or "").strip().lower() or None
        token_data = load_token(active_email)
        if token_data is None and active_email is not None:
            token_data = load_token()
        if token_data is None:
            logger.debug("No stored credentials found")
            return

        try:
            creds = Credentials(
                token=token_data.get("token"),
                refresh_token=token_data.get("refresh_token"),
                token_uri=token_data.get("token_uri",
                                         "https://oauth2.googleapis.com/token"),
                client_id=token_data.get("client_id"),
                client_secret=token_data.get("client_secret"),
                scopes=token_data.get("scopes", SCOPES),
            )
            self._credentials = creds
            # Migrate legacy single-token slot into per-email index if email is known
            known_email = (token_data.get("email") or active_email or "").strip().lower()
            if known_email and not token_data.get("email"):
                store_token(token_data, email=known_email)
            logger.info("Credentials loaded from Credential Manager")
        except Exception as exc:
            logger.warning("Failed to restore credentials: %s", exc)

    def _run_oauth_flow(
        self,
        my_gen: int,
        cancel_event: threading.Event,
        prev_thread: Optional[threading.Thread],
        on_complete: Optional[Callable[[bool], None]],
        prompt: str = "login select_account",
    ) -> None:
        """Execute the full OAuth 2.0 authorisation code flow with strict cancellation & timeout."""
        success = False
        try:
            import os
            from google_auth_oauthlib.flow import InstalledAppFlow
            from src.security.credential_manager import store_token

            # Wait briefly off the UI thread for any superseded callback server to release port 8765
            if prev_thread is not None and prev_thread.is_alive():
                prev_thread.join(timeout=0.8)

            if cancel_event.is_set():
                return

            os.environ.setdefault("OAUTHLIB_INSECURE_TRANSPORT", "1")

            client_secrets_file = Path(__file__).resolve().parent.parent.parent \
                                   / "config" / "oauth_client.json"

            if not client_secrets_file.exists():
                raise FileNotFoundError(
                    f"OAuth client secrets file not found: {client_secrets_file}\n"
                    "Please download it from Google Cloud Console and save it to config/oauth_client.json"
                )

            flow = InstalledAppFlow.from_client_secrets_file(
                str(client_secrets_file),
                scopes=SCOPES,
                redirect_uri=REDIRECT_URI,
            )

            def _run_on_port(port_num: int):
                if isinstance(flow, InstalledAppFlow):
                    return _run_cancellable_local_server(
                        flow,
                        cancel_event=cancel_event,
                        port=port_num,
                        timeout_seconds=OAUTH_TIMEOUT_SECONDS,
                        prompt=prompt,
                    )
                extra_kwargs = {"prompt": prompt} if prompt else {}
                return flow.run_local_server(
                    port=port_num,
                    authorization_prompt_message="",
                    success_message="✅ Authentication complete! You may close this tab.",
                    open_browser=True,
                    timeout_seconds=OAUTH_TIMEOUT_SECONDS,
                    **extra_kwargs,
                )

            try:
                creds = _run_on_port(8765)
            except (TimeoutError, InterruptedError):
                raise
            except OSError as port_exc:
                # Port 8765 may be lingering from an aborted flow; retry on ephemeral port
                logger.warning("Port 8765 unavailable (%s) — falling back to ephemeral port", port_exc)
                creds = _run_on_port(0)

            with self._auth_state_lock:
                if cancel_event.is_set() or my_gen != self._current_generation:
                    logger.info("OAuth attempt #%d superseded before saving — keeping current session", my_gen)
                    return

            with self._lock:
                self._credentials = creds

            # Fetch the authenticated Gmail address first so we key the token by email
            email = self._fetch_gmail_address(creds)

            # Persist token data securely per-email in Credential Manager
            token_data = {
                "token": creds.token,
                "refresh_token": creds.refresh_token,
                "token_uri": creds.token_uri,
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
                "scopes": list(creds.scopes) if creds.scopes else SCOPES,
            }
            store_token(token_data, email=email or None)

            logger.info("OAuth authentication successful")
            success = True

        except InterruptedError:
            logger.info("OAuth attempt #%d cancelled or superseded cleanly", my_gen)
        except FileNotFoundError as exc:
            logger.error("OAuth setup error: %s", exc)
        except Exception as exc:
            logger.error("OAuth flow failed or was cancelled: %s", exc, exc_info=True)
        finally:
            should_notify = False
            with self._auth_state_lock:
                if self._current_generation == my_gen:
                    self._auth_in_progress = False
                    if self._active_cancel_event is cancel_event:
                        self._active_cancel_event = None
                    should_notify = True
                else:
                    logger.debug("Stale OAuth attempt #%d finished after cancel/supersede", my_gen)

            if should_notify and on_complete:
                try:
                    on_complete(success)
                except Exception as cb_exc:
                    logger.error("OAuth completion callback error: %s", cb_exc, exc_info=True)

    def _ensure_refreshed(self) -> None:
        """Refresh the access token if it has expired (call with lock held)."""
        if self._credentials is None:
            return
        if not self._credentials.valid:
            try:
                self._credentials.refresh(_make_timeout_request())
                self._persist_refreshed_token()
                logger.debug("Access token refreshed successfully")
            except Exception as exc:
                logger.error("Token refresh failed: %s", exc, exc_info=True)
                raise

    def _persist_refreshed_token(self) -> None:
        """Save updated token back to Credential Manager after refresh."""
        from src.security.credential_manager import store_token
        creds = self._credentials
        active_email = (self._config.gmail_address or "").strip().lower() or None
        store_token(
            {
                "token": creds.token,
                "refresh_token": creds.refresh_token,
                "token_uri": creds.token_uri,
                "client_id": creds.client_id,
                "client_secret": creds.client_secret,
                "scopes": list(creds.scopes) if creds.scopes else SCOPES,
            },
            email=active_email,
        )

    def _fetch_gmail_address(self, creds=None) -> str:
        """Call Gmail API to discover the authenticated email address."""
        try:
            service = _build_gmail_service(creds or self._credentials)
            profile = service.users().getProfile(userId="me").execute()
            email = (profile.get("emailAddress", "") or "").strip().lower()
            self._config.gmail_address = email
            self._config.save()
            logger.info("Authenticated as: %s", email)
            return email
        except Exception as exc:
            logger.warning("Could not fetch Gmail address: %s", exc, exc_info=True)
            return ""

    def _revoke(self) -> None:
        """Revoke the OAuth token with Google's revocation endpoint."""
        import requests as req
        if self._credentials and self._credentials.token:
            req.post(
                "https://oauth2.googleapis.com/revoke",
                params={"token": self._credentials.token},
                headers={"content-type": "application/x-www-form-urlencoded"},
                timeout=HTTP_TIMEOUT_SECONDS,
            )
