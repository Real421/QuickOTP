"""
security/credential_manager.py — Windows Credential Manager (DPAPI) wrapper
=============================================================================
Stores and retrieves OAuth tokens using the Windows Credential Manager via
the `keyring` library which wraps DPAPI/WinCred natively on Windows.

SECURITY CONTRACT:
  - Tokens are NEVER written to plain-text files.
  - keyring stores data in Windows' encrypted credential vault.
  - On non-Windows OS this falls back gracefully (useful for unit testing).
"""

from __future__ import annotations
import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)

_SERVICE_NAME = "EmailOTPAutofill"
_TOKEN_KEY = "gmail_oauth_token"
_ACCOUNTS_KEY = "gmail_oauth_accounts"
_CLIENT_KEY = "gmail_oauth_client"
_IMAP_CRED_KEY = "imap_credentials"
_IMAP_ACCOUNTS_KEY = "imap_accounts"


def _account_key(email: str) -> str:
    return f"{_TOKEN_KEY}:{email.strip().lower()}"


def _get_keyring():
    """Lazy import so unit tests on non-Windows don't fail at module load."""
    try:
        import keyring
        return keyring
    except ImportError as exc:
        raise RuntimeError(
            "keyring package is not installed. Run: pip install keyring"
        ) from exc


def _load_account_index(kr) -> list[str]:
    try:
        raw = kr.get_password(_SERVICE_NAME, _ACCOUNTS_KEY)
    except Exception as exc:
        logger.debug("Could not read OAuth account index from Credential Manager: %s", exc)
        return []
    if not raw:
        return []
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(e).strip().lower() for e in data if str(e).strip()]
    except json.JSONDecodeError:
        pass
    return []


def _save_account_index(kr, accounts: list[str]) -> None:
    deduped = []
    for email in accounts:
        norm = email.strip().lower()
        if norm and norm not in deduped:
            deduped.append(norm)
    kr.set_password(_SERVICE_NAME, _ACCOUNTS_KEY, json.dumps(deduped))


def list_accounts() -> list[str]:
    """Return all Gmail addresses that have a saved token in Credential Manager."""
    try:
        kr = _get_keyring()
    except Exception as exc:
        logger.debug("Keyring unavailable while listing OAuth accounts: %s", exc)
        return []
    accounts = _load_account_index(kr)
    valid = []
    for email in accounts:
        try:
            if kr.get_password(_SERVICE_NAME, _account_key(email)) is not None:
                valid.append(email)
        except Exception:
            pass
    if len(valid) != len(accounts):
        try:
            _save_account_index(kr, valid)
        except Exception:
            pass
    return valid


def store_token(token_data: dict, email: Optional[str] = None) -> None:
    """
    Serialise and securely store the OAuth token dict in Windows Credential Manager.

    Args:
        token_data: The dict returned by google-auth (token, refresh_token, etc.)
        email:      Optional Gmail address to store separately for multi-account switching.
    """
    kr = _get_keyring()
    payload = dict(token_data)
    if email:
        norm_email = email.strip().lower()
        payload["email"] = norm_email
        serialised = json.dumps(payload)
        kr.set_password(_SERVICE_NAME, _account_key(norm_email), serialised)
        accounts = _load_account_index(kr)
        if norm_email not in accounts:
            accounts.append(norm_email)
        _save_account_index(kr, accounts)
    else:
        serialised = json.dumps(payload)

    # Also update active legacy key for single-token callers
    kr.set_password(_SERVICE_NAME, _TOKEN_KEY, serialised)
    logger.debug("OAuth token stored in Windows Credential Manager")


def load_token(email: Optional[str] = None) -> Optional[dict]:
    """
    Load the OAuth token dict from Windows Credential Manager.

    Args:
        email: Optional Gmail address. If provided, loads that specific account's token.

    Returns:
        dict if token exists, None if not yet authenticated.
    """
    try:
        kr = _get_keyring()
        raw = None
        if email:
            raw = kr.get_password(_SERVICE_NAME, _account_key(email))
            if raw is None:
                # Backward-compatible check against legacy single-token slot
                legacy_raw = kr.get_password(_SERVICE_NAME, _TOKEN_KEY)
                if legacy_raw is not None:
                    try:
                        legacy_data = json.loads(legacy_raw)
                        legacy_email = (legacy_data.get("email") or "").strip().lower()
                        if not legacy_email or legacy_email == email.strip().lower():
                            raw = legacy_raw
                    except json.JSONDecodeError:
                        pass
        else:
            raw = kr.get_password(_SERVICE_NAME, _TOKEN_KEY)
    except Exception as exc:
        logger.debug("Could not read OAuth token from Credential Manager: %s", exc)
        return None

    if raw is None:
        logger.debug("No stored token found in Credential Manager")
        return None
    try:
        data = json.loads(raw)
        logger.debug("OAuth token loaded from Credential Manager")
        return data
    except json.JSONDecodeError:
        logger.warning("Stored token is corrupt — deleting it")
        delete_token(email=email)
        return None


def delete_token(email: Optional[str] = None) -> None:
    """
    Remove a stored OAuth token from Windows Credential Manager.
    If `email` is specified, removes that account (and active slot if it matches).
    If `email` is None, deletes the active legacy token slot.
    """
    kr = _get_keyring()
    if email:
        norm_email = email.strip().lower()
        try:
            kr.delete_password(_SERVICE_NAME, _account_key(norm_email))
        except Exception:
            pass
        accounts = [a for a in _load_account_index(kr) if a != norm_email]
        _save_account_index(kr, accounts)

        # Clear active legacy slot if it belonged to this account (or had no email tag)
        legacy_raw = kr.get_password(_SERVICE_NAME, _TOKEN_KEY)
        if legacy_raw is not None:
            try:
                legacy_email = (json.loads(legacy_raw).get("email") or "").strip().lower()
                if not legacy_email or legacy_email == norm_email:
                    kr.delete_password(_SERVICE_NAME, _TOKEN_KEY)
            except Exception:
                try:
                    kr.delete_password(_SERVICE_NAME, _TOKEN_KEY)
                except Exception:
                    pass
        logger.info("OAuth token deleted for account from Credential Manager")
        return

    try:
        kr.delete_password(_SERVICE_NAME, _TOKEN_KEY)
        logger.info("OAuth token deleted from Credential Manager")
    except Exception:
        pass  # Already deleted or never existed


def store_client_secrets(client_id: str, client_secret: str) -> None:
    """
    Store OAuth client credentials (client_id + secret) in Credential Manager.
    These come from the user's downloaded client_secret.json.
    """
    kr = _get_keyring()
    payload = json.dumps({"client_id": client_id, "client_secret": client_secret})
    kr.set_password(_SERVICE_NAME, _CLIENT_KEY, payload)
    logger.debug("OAuth client secrets stored in Credential Manager")


def load_client_secrets() -> Optional[tuple[str, str]]:
    """
    Returns (client_id, client_secret) or None if not yet configured.
    """
    kr = _get_keyring()
    raw = kr.get_password(_SERVICE_NAME, _CLIENT_KEY)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
        return data["client_id"], data["client_secret"]
    except (json.JSONDecodeError, KeyError):
        return None


# ------------------------------------------------------------------
# Quick Connect (IMAP + App Password) Credentials
# ------------------------------------------------------------------


def strip_app_password(raw: str) -> str:
    """Remove all whitespace (spaces, tabs, newlines) from a pasted App Password."""
    return "".join((raw or "").split())


def _imap_account_key(email: str) -> str:
    return f"imap_credentials:{email.strip().lower()}"


def _save_imap_accounts_index(kr, emails: list[str]) -> None:
    deduped = list(dict.fromkeys(e.strip().lower() for e in emails if e and e.strip()))
    kr.set_password(_SERVICE_NAME, _IMAP_ACCOUNTS_KEY, json.dumps(deduped))


def list_imap_accounts() -> list[str]:
    """Return all IMAP email addresses stored in Windows Credential Manager."""
    try:
        kr = _get_keyring()
    except Exception as exc:
        logger.debug("Keyring unavailable while listing IMAP accounts: %s", exc)
        return []

    accounts: list[str] = []
    try:
        raw = kr.get_password(_SERVICE_NAME, _IMAP_ACCOUNTS_KEY)
    except Exception as exc:
        logger.debug("Failed reading IMAP accounts index from Credential Manager: %s", exc)
        raw = None
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                accounts = [str(e).strip().lower() for e in parsed if str(e).strip()]
        except json.JSONDecodeError:
            accounts = []

    try:
        active_raw = kr.get_password(_SERVICE_NAME, _IMAP_CRED_KEY)
    except Exception:
        active_raw = None
    if active_raw:
        try:
            active_email = (json.loads(active_raw).get("email") or "").strip().lower()
            if active_email and active_email not in accounts:
                accounts.append(active_email)
        except json.JSONDecodeError:
            pass
    return list(dict.fromkeys(accounts))


def store_imap_credentials(
    email: str,
    app_password: str,
    imap_host: str = "imap.gmail.com",
    imap_port: int = 993,
) -> None:
    """
    Encrypt & store Quick Connect IMAP credentials in Windows Credential Manager.
    Kept completely separate from Google Cloud OAuth tokens.
    """
    norm_email = (email or "").strip().lower()
    if not norm_email:
        raise ValueError("Email address is required")
    clean_password = strip_app_password(app_password)
    if not clean_password:
        raise ValueError("App Password is required")

    host = (imap_host or "imap.gmail.com").strip().lower()
    try:
        port = int(imap_port or 993)
    except (TypeError, ValueError):
        port = 993

    payload = json.dumps({
        "email": norm_email,
        "app_password": clean_password,
        "imap_host": host,
        "imap_port": port,
    })

    kr = _get_keyring()
    kr.set_password(_SERVICE_NAME, _imap_account_key(norm_email), payload)
    kr.set_password(_SERVICE_NAME, _IMAP_CRED_KEY, payload)

    accounts = list_imap_accounts()
    if norm_email not in accounts:
        accounts.append(norm_email)
    _save_imap_accounts_index(kr, accounts)
    logger.info("IMAP credentials stored securely in Credential Manager for '%s'", norm_email)


def load_imap_credentials(email: Optional[str] = None) -> Optional[dict]:
    """
    Load stored IMAP credentials (returns dict with email, app_password, imap_host, imap_port)
    or None if no credentials exist or keyring access is denied.
    """
    try:
        kr = _get_keyring()
        raw = None
        if email and email.strip():
            norm_email = email.strip().lower()
            raw = kr.get_password(_SERVICE_NAME, _imap_account_key(norm_email))
            if raw is None:
                active_raw = kr.get_password(_SERVICE_NAME, _IMAP_CRED_KEY)
                if active_raw:
                    try:
                        data = json.loads(active_raw)
                        if (data.get("email") or "").strip().lower() == norm_email:
                            raw = active_raw
                    except json.JSONDecodeError:
                        pass
        else:
            raw = kr.get_password(_SERVICE_NAME, _IMAP_CRED_KEY)
            if raw is None:
                accounts = list_imap_accounts()
                if accounts:
                    raw = kr.get_password(_SERVICE_NAME, _imap_account_key(accounts[0]))
    except Exception as exc:
        logger.debug("Could not read IMAP credentials from Credential Manager: %s", exc)
        return None

    if raw is None:
        return None
    try:
        data = json.loads(raw)
        if not data.get("email") or not data.get("app_password"):
            return None
        return {
            "email": str(data["email"]).strip().lower(),
            "app_password": strip_app_password(str(data["app_password"])),
            "imap_host": str(data.get("imap_host") or "imap.gmail.com").strip().lower(),
            "imap_port": int(data.get("imap_port") or 993),
        }
    except (json.JSONDecodeError, TypeError, ValueError):
        logger.warning("Corrupted IMAP credential entry in Credential Manager; ignoring")
        return None


def delete_imap_credentials(email: Optional[str] = None) -> None:
    """Remove stored IMAP credentials (per email or active slot) from Credential Manager."""
    kr = _get_keyring()
    if email and email.strip():
        norm_email = email.strip().lower()
        try:
            kr.delete_password(_SERVICE_NAME, _imap_account_key(norm_email))
        except Exception:
            pass
        accounts = [a for a in list_imap_accounts() if a != norm_email]
        try:
            _save_imap_accounts_index(kr, accounts)
        except Exception:
            pass
        active_raw = kr.get_password(_SERVICE_NAME, _IMAP_CRED_KEY)
        if active_raw is not None:
            try:
                active_email = (json.loads(active_raw).get("email") or "").strip().lower()
                if not active_email or active_email == norm_email:
                    kr.delete_password(_SERVICE_NAME, _IMAP_CRED_KEY)
            except Exception:
                try:
                    kr.delete_password(_SERVICE_NAME, _IMAP_CRED_KEY)
                except Exception:
                    pass
        logger.info("IMAP credentials deleted for '%s'", norm_email)
        return

    try:
        kr.delete_password(_SERVICE_NAME, _IMAP_CRED_KEY)
        logger.info("Active IMAP credentials deleted from Credential Manager")
    except Exception:
        pass
