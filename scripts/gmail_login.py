"""
gmail_login.py — Standalone Gmail OAuth Login
==============================================
Run this script directly to connect your Gmail account.

Usage:
    Double-click  RUN_LOGIN.bat
    OR in terminal:
    venv\Scripts\python.exe gmail_login.py

What it does:
  1. Prints the Google sign-in URL clearly
  2. Opens your default browser automatically
  3. Waits up to 5 minutes for you to complete sign-in
  4. Stores the token securely in Windows Credential Manager
  5. Verifies the connection by fetching your Gmail address
"""

import sys
import os
import json
import webbrowser
import threading
import time
import logging
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

# ── Minimal inline logging so output is clear ─────────────────────────────
logging.basicConfig(
    level=logging.WARNING,          # suppress library noise
    format="%(message)s",
)

OAUTH_CLIENT = PROJECT_ROOT / "config" / "oauth_client.json"
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/pubsub",
]

BANNER = """
╔══════════════════════════════════════════════════╗
║       Email OTP Autofill — Gmail Login           ║
╚══════════════════════════════════════════════════╝
"""

def main():
    print(BANNER)

    # ── 0. Show current account if already connected ──────────────────────
    from src.utils.config import AppConfig
    config = AppConfig.load()
    if config.gmail_address:
        print(f"ℹ️   Currently connected Gmail: {config.gmail_address}")
        print("    Continuing will let you sign in or switch to another Gmail account.\n")

    # ── 1. Check oauth_client.json ─────────────────────────────────────────
    if not OAUTH_CLIENT.exists():
        print("❌  ERROR: config\\oauth_client.json not found!")
        print(f"   Expected at: {OAUTH_CLIENT}")
        print("\n   Please download it from Google Cloud Console and try again.")
        input("\nPress Enter to exit...")
        sys.exit(1)

    print("✅  oauth_client.json found")

    # ── 2. Run OAuth flow ──────────────────────────────────────────────────
    print("\n📡  Starting Google sign-in...")
    print("    Your default browser will open automatically.")
    print("    If it doesn't open, copy the URL shown below into your browser.\n")
    print("─" * 52)

    try:
        from google_auth_oauthlib.flow import InstalledAppFlow

        # Allow OAuthlib to work over HTTP (localhost only - safe)
        os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

        flow = InstalledAppFlow.from_client_secrets_file(
            str(OAUTH_CLIENT),
            scopes=SCOPES,
        )

        # run_local_server opens browser + listens on localhost:8765
        print("   Opening browser for Google sign-in...")
        print("   ⚠️  If you see 'Google hasn't verified this app':")
        print("       → Click 'Advanced'")
        print("       → Click 'Go to Email OTP Autofill (unsafe)'")
        print("       → Click 'Continue'\n")
        print("─" * 52)

        creds = flow.run_local_server(
            port=8765,
            authorization_prompt_message="\n🔗  Sign-in URL (open this if browser didn't open):\n{url}\n",
            success_message=(
                "✅  Sign-in complete! You may close this browser tab and "
                "return to the terminal window."
            ),
            open_browser=True,
            timeout_seconds=300,   # 5-minute window
            prompt="login select_account",
        )

    except Exception as exc:
        print(f"\n❌  Sign-in failed: {exc}")
        print("\nTroubleshooting:")
        print("  • Make sure port 8765 is not blocked by a firewall")
        print("  • Make sure your Google account was added as a Test User")
        print("    in Google Cloud Console → APIs & Services → OAuth consent screen")
        input("\nPress Enter to exit...")
        sys.exit(1)

    print("\n─" * 52)
    print("✅  Google sign-in successful!")

    # ── 3. Verify Gmail profile & store token in Credential Manager ─────────
    print("📬  Verifying Gmail connection...")
    email = ""
    try:
        from googleapiclient.discovery import build
        service = build("gmail", "v1", credentials=creds)
        profile = service.users().getProfile(userId="me").execute()
        email = (profile.get("emailAddress", "") or "").strip().lower()
        total = profile.get("messagesTotal", "?")

        print(f"✅  Connected to Gmail: {email}")
        print(f"   Mailbox has {total:,} total messages")

        from src.utils.config import AppConfig
        config = AppConfig.load()
        config.gmail_address = email
        config.save()

    except Exception as exc:
        print(f"⚠️  Gmail verification failed: {exc}")
        print("   Storing token without email tag.")

    print("🔐  Storing credentials securely in Windows Credential Manager...")
    try:
        from src.security.credential_manager import store_token
        token_data = {
            "token":         creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri":     creds.token_uri,
            "client_id":     creds.client_id,
            "client_secret": creds.client_secret,
            "scopes":        list(creds.scopes) if creds.scopes else SCOPES,
        }
        store_token(token_data, email=email or None)
        print("✅  Credentials stored securely (never saved to any file)")
    except Exception as exc:
        print(f"❌  Could not store credentials: {exc}")
        input("\nPress Enter to exit...")
        sys.exit(1)

    # ── 5. Done ────────────────────────────────────────────────────────────
    print("\n" + "═" * 52)
    print("  🎉  Gmail connected successfully!")
    print("  If you have not set up Pub/Sub yet, run RUN_PUBSUB_SETUP.bat.")
    print("  Otherwise, double-click START_APP.bat to run in background.")
    print("═" * 52 + "\n")
    input("Press Enter to exit...")


if __name__ == "__main__":
    main()
