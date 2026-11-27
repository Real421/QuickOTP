"""
pubsub_setup.py — Pub/Sub Provisioning & Gmail Watch Registration
=================================================================
Run AFTER gmail_login.py has successfully stored credentials.

What it does:
  1. Loads your stored OAuth token
  2. Creates the Pub/Sub topic (if not already exists)
  3. Grants gmail-api-push@... Publisher rights on the topic
  4. Creates the Pub/Sub subscription (if not already exists)
  5. Registers Gmail users.watch() to start push notifications
  6. Confirms everything is working
"""

import sys
import logging
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

logging.basicConfig(level=logging.WARNING, format="%(message)s")

BANNER = """
╔══════════════════════════════════════════════════╗
║   Email OTP Autofill — Pub/Sub Setup             ║
╚══════════════════════════════════════════════════╝
"""

def main():
    print(BANNER)

    # ── 1. Load config ─────────────────────────────────────────────────────
    from src.utils.config import AppConfig
    config = AppConfig.load()

    if not config.gcp_project_id:
        print("❌  No GCP Project ID found in config.")
        print("   Please run RUN_LOGIN.bat first, or set it manually.")
        input("\nPress Enter to exit...")
        sys.exit(1)

    print(f"✅  Project ID: {config.gcp_project_id}")
    print(f"✅  Gmail: {config.gmail_address or '(not set — run RUN_LOGIN.bat first)'}")

    # ── 2. Load credentials ────────────────────────────────────────────────
    print("\n🔐  Loading stored credentials...")
    from src.security.credential_manager import load_token
    from google.oauth2.credentials import Credentials

    token_data = load_token()
    if not token_data:
        print("❌  No stored credentials found!")
        print("   Please run RUN_LOGIN.bat first to sign in with Gmail.")
        input("\nPress Enter to exit...")
        sys.exit(1)

    creds = Credentials(
        token=token_data.get("token"),
        refresh_token=token_data.get("refresh_token"),
        token_uri=token_data.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=token_data.get("client_id"),
        client_secret=token_data.get("client_secret"),
        scopes=token_data.get("scopes"),
    )

    # Refresh if expired
    if not creds.valid and creds.refresh_token:
        print("   Refreshing access token...")
        from google.auth.transport.requests import Request
        creds.refresh(Request())
        from src.security.credential_manager import store_token
        store_token({
            "token": creds.token,
            "refresh_token": creds.refresh_token,
            "token_uri": creds.token_uri,
            "client_id": creds.client_id,
            "client_secret": creds.client_secret,
            "scopes": list(creds.scopes) if creds.scopes else [],
        })

    print("✅  Credentials loaded and valid")

    # ── 3. Provision Pub/Sub ───────────────────────────────────────────────
    print("\n📡  Setting up Pub/Sub...")
    from src.core.setup_wizard import provision_pubsub, register_gmail_watch

    ok, msg = provision_pubsub(config.gcp_project_id, creds)
    print(msg)
    if not ok:
        print("\n⚠️  Pub/Sub setup had issues. See above.")
        print("   You may need to check your Google Cloud Console permissions.")

    # ── 4. Register Gmail Watch ────────────────────────────────────────────
    print("\n📬  Registering Gmail push notifications...")
    ok2, msg2 = register_gmail_watch(config.gcp_project_id, creds)
    print(msg2)

    # ── 5. Summary ─────────────────────────────────────────────────────────
    print("\n" + "═" * 52)
    if ok and ok2:
        print("  🎉  Pub/Sub setup complete!")
        print(f"  Gmail inbox of {config.gmail_address}")
        print("  is now connected via real-time push notifications.")
        print()
        print("  NEXT STEP:")
        print("  Run START_APP.bat to launch the application,")
        print("  then send yourself a test OTP email to verify!")
    else:
        print("  ⚠️  Setup completed with some warnings.")
        print("  Check the messages above and fix any issues.")
    print("═" * 52 + "\n")
    input("Press Enter to exit...")


if __name__ == "__main__":
    main()
