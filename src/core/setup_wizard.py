"""
core/setup_wizard.py — First-Run Setup & Credential Validation Wizard
=======================================================================
Guides the user through:
  1. Validating that oauth_client.json exists and is well-formed
  2. Entering / confirming their GCP Project ID
  3. Creating the Pub/Sub topic & subscription if they don't exist
  4. Registering the Gmail watch
  5. Running the OAuth login flow

This module is used both by the CLI setup script and by the UI dashboard's
"Complete Setup" wizard panel.
"""

from __future__ import annotations
import json
import logging
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
OAUTH_CLIENT_PATH = PROJECT_ROOT / "config" / "oauth_client.json"

# The Gmail push notification service account — this is a fixed Google address
GMAIL_PUSH_SA = "gmail-api-push@system.gserviceaccount.com"
PUBSUB_TOPIC_NAME = "email-otp-autofill"
PUBSUB_SUB_NAME  = "email-otp-autofill-sub"


# ---------------------------------------------------------------------------
# Validation helpers (used by both CLI and UI)
# ---------------------------------------------------------------------------

def validate_oauth_client_file() -> tuple[bool, str]:
    """
    Check that oauth_client.json exists and contains the expected structure.

    Returns:
        (ok: bool, message: str)
    """
    if not OAUTH_CLIENT_PATH.exists():
        return False, (
            f"oauth_client.json not found at:\n  {OAUTH_CLIENT_PATH}\n\n"
            "Please download it from Google Cloud Console → APIs & Services → "
            "Credentials → your OAuth 2.0 Client ID → Download JSON,\n"
            "then rename it to oauth_client.json and place it in the config/ folder."
        )
    try:
        data = json.loads(OAUTH_CLIENT_PATH.read_text(encoding="utf-8"))
        # Google Desktop app credentials have an "installed" key
        if "installed" not in data and "web" not in data:
            return False, (
                "oauth_client.json doesn't look like a valid Google OAuth file.\n"
                "Make sure you downloaded an 'OAuth client ID' credential "
                "(Application type: Desktop app), not a Service Account key."
            )
        client_type = "installed" if "installed" in data else "web"
        client_id = data[client_type].get("client_id", "")
        if not client_id:
            return False, "oauth_client.json is missing the client_id field."

        logger.info("oauth_client.json validated OK (client_id: %s...)", client_id[:20])
        return True, f"✅  oauth_client.json is valid\n    Client: {client_id[:40]}..."

    except json.JSONDecodeError as exc:
        return False, f"oauth_client.json contains invalid JSON: {exc}"
    except Exception as exc:
        return False, f"Error reading oauth_client.json: {exc}"


def validate_project_id(project_id: str) -> tuple[bool, str]:
    """Basic format validation for a GCP Project ID."""
    import re
    if not project_id:
        return False, "Project ID cannot be empty."
    if not re.match(r'^[a-z][a-z0-9\-]{4,28}[a-z0-9]$', project_id):
        return False, (
            f"'{project_id}' doesn't look like a valid GCP Project ID.\n"
            "Project IDs must be 6–30 lowercase letters, digits, and hyphens, "
            "starting with a letter."
        )
    return True, f"✅  Project ID format valid: {project_id}"


# ---------------------------------------------------------------------------
# Pub/Sub provisioning (called after auth)
# ---------------------------------------------------------------------------

def provision_pubsub(project_id: str, credentials) -> tuple[bool, str]:
    """
    Idempotently create the Pub/Sub topic and subscription if they don't exist,
    and ensure the Gmail push service account has Publisher rights on the topic.

    Args:
        project_id:   GCP project ID string.
        credentials:  google.oauth2.credentials.Credentials object.

    Returns:
        (ok: bool, message: str)
    """
    try:
        from google.cloud import pubsub_v1
        from google.api_core.exceptions import AlreadyExists, NotFound
        from googleapiclient.discovery import build as gapi_build

        topic_path = f"projects/{project_id}/topics/{PUBSUB_TOPIC_NAME}"
        sub_path   = f"projects/{project_id}/subscriptions/{PUBSUB_SUB_NAME}"

        publisher  = pubsub_v1.PublisherClient(credentials=credentials)
        subscriber = pubsub_v1.SubscriberClient(credentials=credentials)

        messages = []

        # --- Create topic ---
        try:
            publisher.create_topic(request={"name": topic_path})
            messages.append(f"✅  Topic created: {topic_path}")
            logger.info("Pub/Sub topic created: %s", topic_path)
        except AlreadyExists:
            messages.append(f"ℹ️   Topic already exists: {PUBSUB_TOPIC_NAME}")
            logger.debug("Topic already exists — OK")

        # --- Grant Gmail push SA publisher rights ---
        try:
            policy = publisher.get_iam_policy(request={"resource": topic_path})
            binding_exists = any(
                b.role == "roles/pubsub.publisher" and
                f"serviceAccount:{GMAIL_PUSH_SA}" in b.members
                for b in policy.bindings
            )
            if not binding_exists:
                from google.iam.v1 import policy_pb2
                policy.bindings.add(
                    role="roles/pubsub.publisher",
                    members=[f"serviceAccount:{GMAIL_PUSH_SA}"],
                )
                publisher.set_iam_policy(
                    request={"resource": topic_path, "policy": policy}
                )
                messages.append(f"✅  Gmail push permission granted on topic")
                logger.info("IAM binding for Gmail push SA added")
            else:
                messages.append("ℹ️   Gmail push permission already set")
        except Exception as exc:
            # Non-fatal — user may have set this manually in the console
            messages.append(
                f"⚠️   Could not set IAM policy automatically: {exc}\n"
                "     Please add gmail-api-push@system.gserviceaccount.com "
                "as Pub/Sub Publisher manually in the Cloud Console."
            )
            logger.warning("Could not set IAM: %s", exc)

        # --- Create subscription ---
        try:
            subscriber.create_subscription(request={
                "name": sub_path,
                "topic": topic_path,
                "ack_deadline_seconds": 60,
                "message_retention_duration": {"seconds": 7 * 24 * 3600},
            })
            messages.append(f"✅  Subscription created: {PUBSUB_SUB_NAME}")
            logger.info("Pub/Sub subscription created: %s", sub_path)
        except AlreadyExists:
            messages.append(f"ℹ️   Subscription already exists: {PUBSUB_SUB_NAME}")
            logger.debug("Subscription already exists — OK")

        return True, "\n".join(messages)

    except Exception as exc:
        logger.error("Pub/Sub provisioning failed: %s", exc)
        return False, f"❌  Pub/Sub provisioning failed: {exc}"


def register_gmail_watch(project_id: str, credentials) -> tuple[bool, str]:
    """
    Call Gmail API users.watch() to start push notifications.
    Returns (ok, message).
    """
    try:
        from googleapiclient.discovery import build
        import time

        service = build("gmail", "v1", credentials=credentials)
        topic_name = f"projects/{project_id}/topics/{PUBSUB_TOPIC_NAME}"

        response = service.users().watch(
            userId="me",
            body={
                "topicName": topic_name,
                "labelIds": ["INBOX"],
                "labelFilterBehavior": "INCLUDE",
            }
        ).execute()

        expiry_ms = int(response.get("expiration", 0))
        expiry_str = ""
        if expiry_ms:
            import datetime
            expiry_dt = datetime.datetime.fromtimestamp(expiry_ms / 1000)
            expiry_str = expiry_dt.strftime("%Y-%m-%d %H:%M")

        msg = (
            f"✅  Gmail watch registered successfully\n"
            f"    History ID: {response.get('historyId')}\n"
            f"    Expires: {expiry_str} (auto-renewed by app)"
        )
        logger.info("Gmail watch registered. Expiry: %s", expiry_str)
        return True, msg

    except Exception as exc:
        logger.error("Gmail watch registration failed: %s", exc)
        return False, f"❌  Gmail watch failed: {exc}"


# ---------------------------------------------------------------------------
# CLI setup runner (python -m src.core.setup_wizard)
# ---------------------------------------------------------------------------

def run_cli_setup():
    """Interactive command-line setup for users who prefer the terminal."""
    from src.utils.logger import setup_logging
    from src.utils.config import AppConfig
    from src.core.auth_manager import AuthManager

    setup_logging(level=logging.INFO)
    config = AppConfig.load()

    print("\n" + "=" * 60)
    print("  Email OTP Autofill — Setup Wizard")
    print("=" * 60)

    # Step 1: Validate oauth_client.json
    print("\n[Step 1/4] Checking OAuth client credentials file...")
    ok, msg = validate_oauth_client_file()
    print(f"  {msg}")
    if not ok:
        print("\n❌ Setup cannot continue. Please fix the issue above and re-run.")
        sys.exit(1)

    # Step 2: Get Project ID
    print("\n[Step 2/4] Google Cloud Project ID")
    if config.gcp_project_id:
        print(f"  Current: {config.gcp_project_id}")
        answer = input("  Press Enter to keep it, or type a new Project ID: ").strip()
        if answer:
            config.gcp_project_id = answer
    else:
        while True:
            project_id = input(
                "  Enter your GCP Project ID\n"
                "  (find it in the Google Cloud Console top dropdown, grey text):\n  > "
            ).strip()
            ok, msg = validate_project_id(project_id)
            print(f"  {msg}")
            if ok:
                config.gcp_project_id = project_id
                config.save()
                break

    print(f"\n  Project ID set to: {config.gcp_project_id}")

    # Step 3: OAuth login
    print("\n[Step 3/4] Gmail Authentication")
    print("  Your browser will open for Google sign-in...")
    print("  Sign in with the Gmail account you want to monitor.")
    print("  (You may see a warning — click 'Advanced' → 'Go to Email OTP Autofill')")
    input("\n  Press Enter when you're ready to open the browser...")

    auth = AuthManager(config)
    done = threading.Event() if True else None

    import threading
    done_event = threading.Event()
    auth_result = [False]

    def on_auth(success):
        auth_result[0] = success
        done_event.set()

    auth.authenticate(on_complete=on_auth)
    done_event.wait(timeout=120)

    if not auth_result[0]:
        print("\n❌ Authentication failed or timed out. Please try again.")
        sys.exit(1)

    print(f"\n  ✅ Authenticated as: {config.gmail_address}")

    # Step 4: Provision Pub/Sub and register watch
    print("\n[Step 4/4] Setting up Gmail Push Notifications (Pub/Sub)...")
    creds = auth.get_credentials()

    ok, msg = provision_pubsub(config.gcp_project_id, creds)
    print(f"\n{msg}")
    if not ok:
        print("\n⚠️  Pub/Sub setup had issues. Check the messages above.")

    ok, msg = register_gmail_watch(config.gcp_project_id, creds)
    print(f"\n{msg}")

    if ok:
        print("\n" + "=" * 60)
        print("  ✅ Setup Complete!")
        print("  Your app is now connected to Gmail via real-time push.")
        print("  Run the app with:  python src/main.py")
        print("=" * 60 + "\n")
    else:
        print("\n⚠️  Setup completed with warnings. Check the log file for details.")


if __name__ == "__main__":
    run_cli_setup()
