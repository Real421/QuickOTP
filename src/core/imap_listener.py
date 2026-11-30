"""
core/imap_listener.py — Decentralized Direct-TLS IMAP OTP Listener
==================================================================
Architecture:
  - Runs strictly locally on each user's PC with a direct TLS (`IMAP4_SSL`)
    connection to their email provider (e.g. `imap.gmail.com:993`).
  - Zero central proxy, zero shared rate limits, zero cloud setup required.
  - Uses RFC 2177 IMAP `IDLE` for instant near-zero-CPU push notifications,
    with automatic 10-second `NOOP` polling fallback if a provider does not
    support `IDLE`.
  - Tracks session start UID (`UIDNEXT - 1`) so old inbox messages NEVER
    trigger stale OTP popups on startup or reconnect.
  - Strictly enforces socket timeouts, exponential backoff reconnects,
    re-entrancy-safe pause/resume/reset, and shared OTP deduplication.
"""

from __future__ import annotations

import email
import email.header
import email.policy
import imaplib
import logging
import random
import re
import select
import socket
import ssl
import threading
import time
from typing import Callable, Optional

from src.core.otp_parser import _TRIGGER_RE, _strip_html
from src.security.credential_manager import load_imap_credentials, strip_app_password

logger = logging.getLogger(__name__)

DEFAULT_IMAP_TIMEOUT = 15
POLL_INTERVAL_SECONDS = 1.0        # Fast 1s fallback if provider rejects IDLE (< 3s latency)
IDLE_REFRESH_SECONDS = 7 * 60      # Refresh IDLE (~7 min, inside 4-9 min NAT/RFC window)
PARTIAL_FETCH_SPEC = (
    "(UID FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID CONTENT-TYPE CONTENT-TRANSFER-ENCODING)] "
    "BODY.PEEK[TEXT]<0.8192>)"
)
_RECONNECT_DELAYS = [2, 5, 10, 20, 40, 60]

_PROVIDER_IMAP_MAP: dict[str, tuple[str, int]] = {
    "gmail.com": ("imap.gmail.com", 993),
    "googlemail.com": ("imap.gmail.com", 993),
    "outlook.com": ("outlook.office365.com", 993),
    "hotmail.com": ("outlook.office365.com", 993),
    "live.com": ("outlook.office365.com", 993),
    "msn.com": ("outlook.office365.com", 993),
    "office365.com": ("outlook.office365.com", 993),
    "yahoo.com": ("imap.mail.yahoo.com", 993),
    "ymail.com": ("imap.mail.yahoo.com", 993),
    "rocketmail.com": ("imap.mail.yahoo.com", 993),
    "icloud.com": ("imap.mail.me.com", 993),
    "me.com": ("imap.mail.me.com", 993),
    "mac.com": ("imap.mail.me.com", 993),
    "aol.com": ("imap.aol.com", 993),
    "zoho.com": ("imap.zoho.com", 993),
    "fastmail.com": ("imap.fastmail.com", 993),
}


def infer_imap_settings(email_addr: str) -> tuple[str, int]:
    """Infer default IMAP (host, port) from an email address domain."""
    addr = (email_addr or "").strip().lower()
    if "@" not in addr:
        return ("imap.gmail.com", 993)
    domain = addr.split("@", 1)[1].strip()
    if not domain:
        return ("imap.gmail.com", 993)
    if domain in _PROVIDER_IMAP_MAP:
        return _PROVIDER_IMAP_MAP[domain]
    return (f"imap.{domain}", 993)


def _classify_imap_error(exc: Exception, email_addr: str = "", host: str = "") -> str:
    """Convert raw IMAP / socket / SSL exceptions into clear user-facing errors."""
    msg = str(exc) or exc.__class__.__name__
    lower = msg.lower()
    email_lower = (email_addr or "").strip().lower()

    if (
        isinstance(exc, imaplib.IMAP4.error)
        or "authenticationfailed" in lower
        or "invalid credentials" in lower
        or "application-specific password" in lower
        or "login failed" in lower
        or "bad credentials" in lower
    ):
        if email_lower.endswith("@gmail.com") or email_lower.endswith("@googlemail.com") or "gmail" in host.lower():
            return (
                "Sign-in rejected by Gmail. Use your Gmail address with a 16-character "
                "Google App Password (enable 2-Step Verification first; regular passwords are blocked)."
            )
        return "Incorrect email address or App Password. Verify your credentials and try again."

    if isinstance(exc, socket.gaierror):
        return f"Could not reach mail server '{host or 'IMAP server'}'. Check your internet connection and IMAP host."

    if isinstance(exc, (TimeoutError, socket.timeout)):
        return f"Connection to '{host or 'IMAP server'}' timed out. Check your internet connection or firewall."

    if isinstance(exc, ConnectionRefusedError):
        return f"Connection refused by '{host or 'IMAP server'}'. Verify the IMAP host and SSL port (993)."

    if isinstance(exc, ssl.SSLError):
        return f"Secure TLS handshake failed with '{host or 'IMAP server'}'. Confirm port 993 (SSL/TLS) is supported."

    return f"Connection failed ({host or 'IMAP'}): {msg}"


def _open_imap_ssl(host: str, port: int, timeout: int, imap_factory=None):
    """Open an IMAP4_SSL connection with strict TLS verification and timeout."""
    if imap_factory is not None:
        return imap_factory(host, port, timeout=timeout)
    try:
        import certifi
        ssl_ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ssl_ctx = ssl.create_default_context()
    return imaplib.IMAP4_SSL(host, port, ssl_context=ssl_ctx, timeout=timeout)


def test_imap_connection(
    email_addr: str,
    app_password: str,
    host: Optional[str] = None,
    port: Optional[int] = None,
    timeout: int = DEFAULT_IMAP_TIMEOUT,
    imap_factory=None,
) -> tuple[bool, str]:
    """
    Validate Quick Connect IMAP credentials over TLS without saving anything.
    Returns (success, human_friendly_message). Never logs the App Password.
    """
    norm_email = (email_addr or "").strip().lower()
    if not norm_email or "@" not in norm_email:
        return False, "Enter a valid email address."

    clean_pw = strip_app_password(app_password)
    if not clean_pw:
        return False, "Enter your App Password."

    default_host, default_port = infer_imap_settings(norm_email)
    resolved_host = (host or "").strip().lower() or default_host
    try:
        resolved_port = int(port or default_port)
    except (TypeError, ValueError):
        resolved_port = default_port

    conn = None
    try:
        conn = _open_imap_ssl(resolved_host, resolved_port, timeout=timeout, imap_factory=imap_factory)
        typ, _ = conn.login(norm_email, clean_pw)
        if typ != "OK":
            return False, "Mail server rejected login. Verify your email and App Password."
        sel_typ, _ = conn.select("INBOX", readonly=True)
        if sel_typ != "OK":
            return False, f"Connected, but could not open INBOX on {resolved_host}."
        return True, f"Connected to {resolved_host}:{resolved_port}"
    except Exception as exc:
        logger.warning("IMAP test connection failed for '%s' (%s:%s): %s", norm_email, resolved_host, resolved_port, exc)
        return False, _classify_imap_error(exc, email_addr=norm_email, host=resolved_host)
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def _decode_mime_header(value: str) -> str:
    """Decode RFC 2047 encoded email headers into a clean str."""
    if not value:
        return ""
    parts = []
    try:
        for chunk, charset in email.header.decode_header(value):
            if isinstance(chunk, bytes):
                parts.append(chunk.decode(charset or "utf-8", errors="replace"))
            else:
                parts.append(str(chunk))
        return "".join(parts).strip()
    except Exception:
        return str(value).strip()


def extract_email_parts(raw_bytes: bytes) -> tuple[str, str, str, str, str]:
    """
    Parse RFC 822 raw email bytes into (subject, sender, body_html, body_plain, message_id).
    """
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    subject = _decode_mime_header(str(msg.get("Subject", "") or ""))
    sender = _decode_mime_header(str(msg.get("From", "") or ""))
    message_id = str(msg.get("Message-ID", "") or "").strip()

    body_html = ""
    body_plain = ""

    def _decode_payload(part) -> str:
        payload = part.get_payload(decode=True)
        if payload is None:
            text = part.get_payload()
            return str(text) if isinstance(text, str) else ""
        charset = part.get_content_charset() or "utf-8"
        return payload.decode(charset, errors="replace")

    if msg.is_multipart():
        for part in msg.walk():
            if part.is_multipart():
                continue
            disp = str(part.get_content_disposition() or "").lower()
            if disp == "attachment":
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype == "text/plain" and not body_plain:
                body_plain = _decode_payload(part)
            elif ctype == "text/html" and not body_html:
                body_html = _decode_payload(part)
    else:
        ctype = (msg.get_content_type() or "").lower()
        content = _decode_payload(msg)
        if ctype == "text/html":
            body_html = content
        else:
            body_plain = content

    return subject, sender, body_html, body_plain, message_id


class ImapListener:
    """
    Direct-TLS IMAP listener implementing the same lifecycle interface as PubSubListener:
      - is_paused, pause(), resume(), toggle_pause(), reset_watch(), run(), stop()
    """

    def __init__(
        self,
        config,
        otp_parser,
        on_otp_callback: Callable,
        credential_loader: Optional[Callable[[Optional[str]], Optional[dict]]] = None,
        imap_factory=None,
    ):
        self._config = config
        self._parser = otp_parser
        self._on_otp = on_otp_callback
        self._credential_loader = credential_loader or load_imap_credentials
        self._imap_factory = imap_factory

        self._stop_event = threading.Event()
        self._paused_event = threading.Event()
        self._wake_event = threading.Event()
        self._reset_event = threading.Event()

        self._conn_lock = threading.Lock()
        self._conn = None
        self._connected_flag = False
        self._active_email = ""
        self._last_error = ""

        self._dedup_lock = threading.Lock()
        self._last_uid: Optional[int] = None
        self._processed_keys: dict[str, None] = {}
        self._recent_otps: dict[tuple[str, str], float] = {}
        self._last_latency_ms: Optional[float] = None

    @property
    def is_paused(self) -> bool:
        return self._paused_event.is_set()

    @property
    def is_connected(self) -> bool:
        return self._connected_flag

    @property
    def active_email(self) -> str:
        return self._active_email

    @property
    def last_error(self) -> str:
        return self._last_error

    def pause(self) -> None:
        self._paused_event.set()
        self._interrupt_connection()
        self._wake_event.set()
        logger.info("ImapListener paused")

    def resume(self) -> None:
        self._paused_event.clear()
        self._wake_event.set()
        logger.info("ImapListener resumed")

    def toggle_pause(self) -> bool:
        if self.is_paused:
            self.resume()
            return False
        self.pause()
        return True

    def reset_watch(self) -> None:
        """Reset UID cursor and deduplication state (e.g. account switch / disconnect)."""
        self._reset_event.set()
        self._last_uid = None
        self._last_error = ""
        with self._dedup_lock:
            self._processed_keys.clear()
            self._recent_otps.clear()
        self._interrupt_connection()
        self._wake_event.set()
        logger.info("ImapListener watch reset requested")

    def stop(self) -> None:
        """Signal the IMAP listener to disconnect and stop immediately."""
        self._stop_event.set()
        self._interrupt_connection()
        self._wake_event.set()
        logger.debug("ImapListener stop requested")

    def _interrupt_connection(self) -> None:
        """Best-effort close of active socket so blocking IDLE/read returns immediately."""
        with self._conn_lock:
            conn = self._conn
            self._connected_flag = False
        if conn is None:
            return
        try:
            sock = getattr(conn, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
                try:
                    sock.close()
                except Exception:
                    pass
        except Exception:
            pass

    def _load_active_credentials(self) -> Optional[dict]:
        preferred = (getattr(self._config, "imap_email", "") or "").strip().lower() or None
        creds = self._credential_loader(preferred)
        if creds is None and preferred is not None:
            creds = self._credential_loader(None)
        return creds

    def run(self) -> None:
        """Main daemon loop: IDLE + 10s poll fallback with automatic reconnect."""
        attempt = 0
        while not self._stop_event.is_set():
            try:
                if self._paused_event.is_set():
                    self._wake_event.clear()
                    if self._paused_event.is_set() and not self._stop_event.is_set():
                        self._wake_event.wait()
                    continue

                creds = self._load_active_credentials()
                if not creds:
                    self._connected_flag = False
                    self._active_email = ""
                    self._wake_event.clear()
                    if not self._stop_event.is_set() and not self._paused_event.is_set():
                        self._wake_event.wait(5.0)
                    continue

                self._reset_event.clear()
                self._session_loop(creds)
                attempt = 0

            except KeyboardInterrupt:
                break
            except Exception as exc:
                self._connected_flag = False
                if self._stop_event.is_set() or self._paused_event.is_set() or self._reset_event.is_set():
                    attempt = 0
                    continue
                email_addr = (getattr(self._config, "imap_email", "") or "")
                self._last_error = _classify_imap_error(exc, email_addr=email_addr)
                base_delay = _RECONNECT_DELAYS[min(attempt, len(_RECONNECT_DELAYS) - 1)]
                delay = round(base_delay * random.uniform(0.8, 1.2), 2)
                logger.error(
                    "ImapListener error (attempt %d): %s — retrying in %.1fs",
                    attempt + 1, exc, delay,
                )
                self._wake_event.clear()
                self._wake_event.wait(delay)
                attempt += 1

        self._connected_flag = False
        logger.info("ImapListener stopped cleanly")

    def _session_loop(self, creds: dict) -> None:
        email_addr = creds["email"]
        app_password = creds["app_password"]
        default_host, default_port = infer_imap_settings(email_addr)
        host = (creds.get("imap_host") or default_host).strip().lower()
        port = int(creds.get("imap_port") or default_port)

        conn = _open_imap_ssl(host, port, timeout=DEFAULT_IMAP_TIMEOUT, imap_factory=self._imap_factory)
        with self._conn_lock:
            self._conn = conn

        try:
            conn.login(email_addr, app_password)
            sel_typ, _ = conn.select("INBOX", readonly=True)
            if sel_typ != "OK":
                raise RuntimeError(f"Could not select INBOX on {host}")

            self._active_email = email_addr
            self._connected_flag = True
            self._last_error = ""

            if self._last_uid is None:
                self._last_uid = self._determine_start_uid(conn)
                logger.info(
                    "ImapListener connected to %s (%s) — ignoring historical mail <= UID %d",
                    host, email_addr, self._last_uid,
                )

            supports_idle = self._server_supports_idle(conn)
            logger.info(
                "ImapListener watching INBOX via %s (%s)",
                f"IDLE ({IDLE_REFRESH_SECONDS // 60}m keepalive)" if supports_idle else f"{POLL_INTERVAL_SECONDS:.0f}s fallback polling",
                email_addr,
            )

            while not self._stop_event.is_set() and not self._paused_event.is_set() and not self._reset_event.is_set():
                t_cycle = time.perf_counter()
                idle_wakeup_ms = getattr(self, "_pending_idle_wakeup_ms", 0.0)
                self._pending_idle_wakeup_ms = 0.0
                self.poll_once(conn, detected_at=t_cycle, idle_wakeup_ms=idle_wakeup_ms)
                if self._stop_event.is_set() or self._paused_event.is_set() or self._reset_event.is_set():
                    break

                if supports_idle:
                    idle_ok, woke_by_push, wakeup_ms = self._wait_with_idle(conn, timeout_seconds=IDLE_REFRESH_SECONDS)
                    if not idle_ok:
                        supports_idle = False
                        logger.info("IMAP IDLE unavailable/declined — falling back to %.0fs polling", POLL_INTERVAL_SECONDS)
                    elif woke_by_push:
                        self._pending_idle_wakeup_ms = wakeup_ms
                    elif not (
                        self._stop_event.is_set() or self._paused_event.is_set() or self._reset_event.is_set()
                    ):
                        # Keepalive refresh only when 7-min IDLE window expires cleanly
                        logger.debug("IMAP IDLE keepalive refresh (%ds interval)", IDLE_REFRESH_SECONDS)
                        conn.noop()
                else:
                    self._wake_event.clear()
                    if not self._stop_event.is_set() and not self._paused_event.is_set() and not self._reset_event.is_set():
                        self._wake_event.wait(POLL_INTERVAL_SECONDS)

        finally:
            self._connected_flag = False
            with self._conn_lock:
                self._conn = None
            try:
                conn.logout()
            except Exception:
                pass

    def _determine_start_uid(self, conn) -> int:
        """
        Return the highest existing UID in INBOX so only new messages arriving
        after session start are processed.
        """
        try:
            uidnext_resp = conn.response("UIDNEXT")
            if uidnext_resp and uidnext_resp[1]:
                raw = uidnext_resp[1][0]
                text = raw.decode("ascii", errors="ignore") if isinstance(raw, bytes) else str(raw)
                m = re.search(r"(\d+)", text)
                if m:
                    return max(0, int(m.group(1)) - 1)
        except Exception:
            pass

        try:
            typ, data = conn.status("INBOX", "(UIDNEXT)")
            if typ == "OK" and data and data[0]:
                raw = data[0]
                text = raw.decode("ascii", errors="ignore") if isinstance(raw, bytes) else str(raw)
                m = re.search(r"UIDNEXT\s+(\d+)", text, re.IGNORECASE)
                if m:
                    return max(0, int(m.group(1)) - 1)
        except Exception:
            pass

        try:
            typ, data = conn.uid("SEARCH", None, "ALL")
            if typ == "OK" and data and data[0]:
                uids = [int(tok) for tok in data[0].split() if tok.isdigit()]
                if uids:
                    return max(uids)
        except Exception:
            pass

        return 0

    @staticmethod
    def _server_supports_idle(conn) -> bool:
        try:
            caps = getattr(conn, "capabilities", ()) or ()
            if "IDLE" in caps or b"IDLE" in caps:
                return True
            typ, data = conn.capability()
            if typ == "OK" and data:
                joined = " ".join(
                    d.decode("ascii", errors="ignore") if isinstance(d, bytes) else str(d)
                    for d in data if d
                ).upper()
                return "IDLE" in joined.split()
        except Exception:
            pass
        return False

    def _wait_with_idle(self, conn, timeout_seconds: float = IDLE_REFRESH_SECONDS) -> tuple[bool, bool, float]:
        """
        Enter RFC 2177 IDLE and block efficiently on socket readiness until
        new mailbox activity arrives, `timeout_seconds` elapses, or stop/pause fires.
        Returns (idle_supported, woke_by_push, idle_wakeup_ms).
        """
        sock = getattr(conn, "sock", None)
        if sock is None or not hasattr(conn, "_new_tag") or not hasattr(conn, "send"):
            return False, False, 0.0

        tag = conn._new_tag()
        if isinstance(tag, str):
            tag = tag.encode("ascii")

        conn.send(tag + b" IDLE\r\n")
        line = conn.readline()
        if not line.startswith(b"+"):
            return False, False, 0.0

        woke_by_push = False
        t_push = None
        deadline = time.monotonic() + timeout_seconds
        try:
            while time.monotonic() < deadline:
                if self._stop_event.is_set() or self._paused_event.is_set() or self._reset_event.is_set():
                    break
                remaining = min(0.25, max(0.05, deadline - time.monotonic()))
                has_buffered = getattr(sock, "pending", lambda: 0)() > 0
                if has_buffered:
                    ready = [sock]
                else:
                    ready, _, _ = select.select([sock], [], [], remaining)
                if ready:
                    resp_line = conn.readline()
                    if not resp_line:
                        raise ConnectionError("IMAP IDLE connection closed by server")
                    if b"EXISTS" in resp_line or b"RECENT" in resp_line or b"FETCH" in resp_line:
                        t_push = time.perf_counter()
                        woke_by_push = True
                        break
        finally:
            prev_timeout = None
            try:
                if hasattr(sock, "gettimeout") and hasattr(sock, "settimeout"):
                    prev_timeout = sock.gettimeout()
                    sock.settimeout(3.0)
                conn.send(b"DONE\r\n")
                for _ in range(16):
                    done_line = conn.readline()
                    if not done_line or done_line.startswith(tag):
                        break
            except Exception:
                pass
            finally:
                if prev_timeout is not None and hasattr(sock, "settimeout"):
                    try:
                        sock.settimeout(prev_timeout)
                    except Exception:
                        pass
        idle_wakeup_ms = ((time.perf_counter() - t_push) * 1000.0) if t_push is not None else 0.0
        return True, woke_by_push, idle_wakeup_ms

    @staticmethod
    def _assemble_fetch_bytes(msg_data) -> Optional[bytes]:
        """Combine partial FETCH response parts into valid RFC 822 bytes."""
        header_bytes = b""
        text_bytes = b""
        fallback_full = None

        for part in msg_data:
            if not (isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray))):
                continue
            desc = part[0].upper() if isinstance(part[0], (bytes, bytearray)) else str(part[0]).upper().encode("ascii", errors="ignore")
            payload = bytes(part[1])
            if b"HEADER" in desc:
                header_bytes = payload
            elif b"BODY[TEXT]" in desc:
                text_bytes = payload
            elif fallback_full is None:
                fallback_full = payload

        if header_bytes or text_bytes:
            if not header_bytes:
                return text_bytes
            return header_bytes.rstrip(b"\r\n") + b"\r\n\r\n" + text_bytes
        return fallback_full

    @classmethod
    def _extract_fetch_items(cls, msg_data, default_uid: Optional[int] = None) -> list[tuple[int, bool, bytes]]:
        """
        Group IMAP UID FETCH response items into (uid, is_seen, raw_bytes).
        Handles multi-message range fetches `(UID FLAGS HEADER BODY[TEXT])`
        as well as single-message or test-double responses.
        """
        groups: list[list[tuple[bytes, bytes]]] = []
        current: list[tuple[bytes, bytes]] = []

        for item in msg_data or ():
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
                desc = item[0] if isinstance(item[0], (bytes, bytearray)) else str(item[0]).encode("ascii", errors="ignore")
                # New sequence header (e.g. b"42 (UID 105 ...") starts a new group if current already has parts
                if current and re.match(rb"^\d+\s*\(", desc.lstrip()):
                    groups.append(current)
                    current = []
                current.append((bytes(desc), bytes(item[1])))
            elif item == b")" or (isinstance(item, bytes) and item.strip() == b")"):
                if current:
                    groups.append(current)
                    current = []

        if current:
            groups.append(current)

        results: list[tuple[int, bool, bytes]] = []
        for grp in groups:
            uid_val = default_uid
            is_seen = False
            for desc, _ in grp:
                u_match = re.search(rb"\bUID\s+(\d+)", desc, re.IGNORECASE)
                if u_match:
                    uid_val = int(u_match.group(1))
                f_match = re.search(rb"\bFLAGS\s*\(([^)]*)\)", desc, re.IGNORECASE)
                if f_match and b"\\seen" in f_match.group(1).lower():
                    is_seen = True
            raw = cls._assemble_fetch_bytes(grp)
            if raw and uid_val is not None:
                results.append((uid_val, is_seen, raw))
        return results

    def poll_once(
        self,
        conn,
        detected_at: Optional[float] = None,
        idle_wakeup_ms: float = 0.0,
    ) -> int:
        """
        Fetch ONLY minimal headers + <=8KB body snippet for new UNSEEN messages
        whose UID > self._last_uid in a SINGLE `UID FETCH <last+1>:*` command
        (falling back to `SEARCH UNSEEN` + single `FETCH` if rejected by a server).
        """
        if self._paused_event.is_set() or self._stop_event.is_set():
            return 0

        t_fetch_start = time.perf_counter()
        t_arrival = detected_at if detected_at is not None else t_fetch_start
        start_uid = self._last_uid or 0
        inspected = 0

        # Fast path: single pipelined UID FETCH <start_uid+1>:*
        fetched_items: Optional[list[tuple[int, bool, bytes]]] = None
        try:
            fetch_typ, msg_data = conn.uid("FETCH", f"{start_uid + 1}:*", PARTIAL_FETCH_SPEC)
            if fetch_typ == "OK":
                fetched_items = self._extract_fetch_items(msg_data)
        except (ValueError, imaplib.IMAP4.error):
            fetched_items = None

        if fetched_items is not None:
            imap_fetch_ms = (time.perf_counter() - t_fetch_start) * 1000.0
            for uid, is_seen, raw_bytes in sorted(fetched_items, key=lambda x: x[0]):
                if self._paused_event.is_set() or self._stop_event.is_set() or self._reset_event.is_set():
                    break
                if uid <= start_uid:
                    continue
                self._last_uid = max(self._last_uid or 0, uid)
                if is_seen or not self._mark_seen(f"uid:{uid}"):
                    continue
                inspected += 1
                self._process_raw_email(
                    raw_bytes,
                    uid,
                    detected_at=t_arrival,
                    idle_wakeup_ms=idle_wakeup_ms,
                    imap_fetch_ms=imap_fetch_ms,
                )
            return inspected

        # Compatibility fallback (e.g., servers/mocks requiring explicit SEARCH + UID FETCH)
        typ, data = conn.uid("SEARCH", None, "UNSEEN", f"UID {start_uid + 1}:*")
        if typ != "OK" or not data or not data[0]:
            return 0

        candidate_uids = sorted(
            int(tok) for tok in data[0].split() if tok.isdigit() and int(tok) > start_uid
        )
        for uid in candidate_uids:
            if self._paused_event.is_set() or self._stop_event.is_set() or self._reset_event.is_set():
                break
            self._last_uid = max(self._last_uid or 0, uid)
            if not self._mark_seen(f"uid:{uid}"):
                continue

            t_single = time.perf_counter()
            fetch_typ, msg_data = conn.uid("FETCH", str(uid), PARTIAL_FETCH_SPEC)
            items = self._extract_fetch_items(msg_data, default_uid=uid) if (fetch_typ == "OK" and msg_data) else []
            if not items:
                fetch_typ, msg_data = conn.uid("FETCH", str(uid), "(BODY.PEEK[])")
                items = self._extract_fetch_items(msg_data, default_uid=uid) if (fetch_typ == "OK" and msg_data) else []
            if not items:
                continue
            imap_fetch_ms = (time.perf_counter() - t_single) * 1000.0
            inspected += 1
            self._process_raw_email(
                items[0][2],
                uid,
                detected_at=t_arrival,
                idle_wakeup_ms=idle_wakeup_ms,
                imap_fetch_ms=imap_fetch_ms,
            )

        return inspected

    def _process_raw_email(
        self,
        raw_bytes: bytes,
        uid: int,
        detected_at: Optional[float] = None,
        idle_wakeup_ms: float = 0.0,
        imap_fetch_ms: float = 0.0,
    ) -> None:
        t0 = detected_at if detected_at is not None else time.perf_counter()
        t_parse_start = time.perf_counter()
        try:
            subject, sender, body_html, body_plain, message_id = extract_email_parts(raw_bytes)
            if message_id and not self._mark_seen(f"mid:{message_id}"):
                logger.debug("IMAP message %d skipped — duplicate Message-ID", uid)
                return

            sender_lower = sender.lower()
            for ignored in getattr(self._config, "ignored_senders", []):
                if ignored and ignored.lower() in sender_lower:
                    logger.debug("IMAP UID %d skipped — sender ignored", uid)
                    return

            preview = body_plain[:500] if body_plain else _strip_html(body_html)[:500]
            if not _TRIGGER_RE.search(subject) and not _TRIGGER_RE.search(preview):
                logger.debug("IMAP UID %d skipped — no OTP trigger phrase", uid)
                return

            result = self._parser.extract(subject, body_html, body_plain)
            if not result:
                logger.debug("No OTP found in IMAP UID %d", uid)
                return

            if self._is_duplicate_otp(result.code, sender):
                logger.info("Duplicate OTP suppressed within cooldown (uid=%d)", uid)
                return

            parse_ms = (time.perf_counter() - t_parse_start) * 1000.0
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self._last_latency_ms = elapsed_ms
            try:
                setattr(result, "_detected_perf", t0)
                setattr(result, "_stage_timings", {
                    "idle_wakeup_ms": round(idle_wakeup_ms, 2),
                    "imap_fetch_ms": round(imap_fetch_ms, 2),
                    "parse_ms": round(parse_ms, 2),
                })
            except Exception:
                pass
            logger.info(
                "IMAP OTP pipeline: uid=%d idle_wakeup_ms=%.1f imap_fetch_ms=%.1f parse_ms=%.1f total_ms=%.1f",
                uid, idle_wakeup_ms, imap_fetch_ms, parse_ms, elapsed_ms,
            )
            self._on_otp(result, sender, subject)
        except Exception as exc:
            logger.error("Error processing IMAP UID %d: %s", uid, exc)

    def _mark_seen(self, key: str) -> bool:
        with self._dedup_lock:
            if key in self._processed_keys:
                return False
            self._processed_keys[key] = None
            while len(self._processed_keys) > 500:
                oldest = next(iter(self._processed_keys))
                del self._processed_keys[oldest]
            return True

    def _is_duplicate_otp(self, code: str, sender: str, cooldown_seconds: float = 30.0) -> bool:
        key = (code, (sender or "").strip().lower())
        now = time.monotonic()
        with self._dedup_lock:
            expired = [k for k, ts in self._recent_otps.items() if (now - ts) >= cooldown_seconds]
            for k in expired:
                del self._recent_otps[k]
            if key in self._recent_otps:
                return True
            self._recent_otps[key] = now
            while len(self._recent_otps) > 500:
                oldest = next(iter(self._recent_otps))
                del self._recent_otps[oldest]
            return False
