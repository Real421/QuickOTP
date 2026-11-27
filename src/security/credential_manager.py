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
    raw = kr.get_password(_SERVICE_NAME, _ACCOUNTS_KEY)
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
    kr = _get_keyring()
    accounts = _load_account_index(kr)
    valid = []
    for email in accounts:
        if kr.get_password(_SERVICE_NAME, _account_key(email)) is not None:
            valid.append(email)
    if len(valid) != len(accounts):
        _save_account_index(kr, valid)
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
