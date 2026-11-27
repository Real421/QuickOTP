"""
send_test_otp_email.py — Send a Real Test OTP to Your Own Gmail
===============================================================
Sends an email TO yourself FROM yourself (using Gmail SMTP via
Google's smtplib) containing a realistic OTP pattern so the app
can detect it end-to-end.

Requirements:
  - You must generate a Gmail App Password for this script.
  - Your normal Gmail password will NOT work (Google requires
    App Passwords for SMTP when 2-Step Verification is on).

HOW TO GET AN APP PASSWORD:
  1. Go to https://myaccount.google.com/apppasswords
  2. Sign in if prompted
  3. Under "App name", type: OTP Test
  4. Click "Create"
  5. Copy the 16-character password shown
  6. Paste it below when the script asks

Usage:
    Double-click  RUN_SEND_TEST.bat
"""

import sys
import smtplib
import random
import getpass
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from datetime import datetime

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

def _get_target_gmail() -> str:
    """Load the connected Gmail address from config, or prompt the user."""
    try:
        from src.utils.config import AppConfig
        cfg = AppConfig.load()
        if cfg.gmail_address:
            return cfg.gmail_address.strip()
    except Exception:
        pass
    return input("  Enter your Gmail address: ").strip()

# OTP email templates that test different detection patterns
TEMPLATES = [
    {
        "subject": "Your verification code is {otp}",
        "body": """
<html><body>
<p>Hi there,</p>
<p>Your one-time password (OTP) is:</p>
<h2 style="letter-spacing:8px; color:#7C3AED;">{otp}</h2>
<p>This code expires in 5 minutes. Do not share it with anyone.</p>
<p>If you didn't request this code, ignore this email.</p>
<p>— Email OTP Autofill Test System</p>
</body></html>
""",
        "plain": "Your one-time password is {otp}. Valid for 5 minutes.",
    },
    {
        "subject": "OTP for Email OTP Autofill Test",
        "body": """
<html><body>
<p>Security verification required.</p>
<p>Enter this code to continue: <strong>{otp}</strong></p>
<p>Expires in 10 minutes.</p>
</body></html>
""",
        "plain": "Security code: {otp}. Expires in 10 minutes.",
    },
    {
        "subject": "Login verification code",
        "body": """
<html><body>
<div style="font-family:Arial;max-width:480px;margin:auto;">
  <h3>🔐 Two-factor authentication</h3>
  <p>Use this code to sign in:</p>
  <div style="font-size:32px;font-weight:bold;letter-spacing:12px;color:#1a1a2e;">{otp}</div>
  <p><small>This code is valid for 5 minutes.</small></p>
</div>
</body></html>
""",
        "plain": "Two-factor authentication code: {otp}. Valid for 5 minutes.",
    },
]


def main():
    print("=" * 56)
    print("  QuickOTP — Live End-to-End Test")
    print("=" * 56)
    print()
    gmail_address = _get_target_gmail()
    if not gmail_address:
        print("  ❌ Gmail address is required.")
        sys.exit(1)
    print(f"  This sends a test OTP email TO: {gmail_address}")
    print(f"  FROM: {gmail_address}  (yourself)")
    print()
    print("  REQUIREMENT: Gmail App Password")
    print("  ─────────────────────────────────────────────────")
    print("  1. Go to: https://myaccount.google.com/apppasswords")
    print("  2. App name: 'OTP Test'  →  Click Create")
    print("  3. Copy the 16-character password  (e.g. abcd efgh ijkl mnop)")
    print("  ─────────────────────────────────────────────────")
    print()

    app_password = getpass.getpass(
        "  Paste your App Password here (input hidden): "
    ).strip().replace(" ", "")

    if len(app_password) < 16:
        print(f"\n  ⚠️  That password looks too short ({len(app_password)} chars).")
        print("  App passwords are exactly 16 characters (spaces don't count).")
        cont = input("  Continue anyway? (y/n): ").strip().lower()
        if cont != 'y':
            sys.exit(0)

    # Pick a random template and generate OTP
    import random
    template = random.choice(TEMPLATES)
    otp = str(random.randint(100000, 999999))

    print(f"\n  Generating OTP: {otp}")
    print(f"  Template: \"{template['subject'].format(otp=otp)}\"")

    subject = template["subject"].format(otp=otp)
    body_html = template["body"].format(otp=otp)
    body_plain = template["plain"].format(otp=otp)

    # Build email
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = gmail_address
    msg["To"] = gmail_address
    msg["X-OTP-Test"] = "QuickOTP"
    msg.attach(MIMEText(body_plain, "plain"))
    msg.attach(MIMEText(body_html, "html"))

    # Send via Gmail SMTP
    print("\n  Connecting to Gmail SMTP...")
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(gmail_address, app_password)
            server.send_message(msg)
        print("  ✅ Email sent successfully!")
        print()
        print("  ══════════════════════════════════════════════")
        print(f"  Expected OTP in popup: {otp}")
        print(f"  Subject: {subject}")
        print("  ══════════════════════════════════════════════")
        print()
        print("  ⏱️  The popup should appear within 1–10 seconds.")
        print("  Make sure the app (START_APP.bat) is running!")
        print()
        print("  Watch for the purple floating popup in the")
        print("  bottom-right corner of your screen.")
        print()
        print(f"  The code you should see: {otp}")

    except smtplib.SMTPAuthenticationError:
        print("\n  ❌ Authentication failed!")
        print("  Make sure you used an App Password, not your regular password.")
        print("  Get one at: https://myaccount.google.com/apppasswords")
    except Exception as exc:
        print(f"\n  ❌ Failed to send: {exc}")

    print()
    input("  Press Enter to exit...")


if __name__ == "__main__":
    main()
