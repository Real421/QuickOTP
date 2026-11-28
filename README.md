# ⚡ QuickOTP

**A lightweight Windows 10/11 desktop app** that watches your inbox privately on your own PC, detects OTP verification codes in real time, and autofills them into any browser or Windows app with a single click.

---

## 🚀 Quick Start (No Coding or Cloud Setup Required)

### 1. Download & Launch `QuickOTP.exe`
1. Go to the **[Releases](https://github.com/Real421/QuickOTP/releases)** page on GitHub.
2. Download **`QuickOTP.exe`**.
3. Double-click **`QuickOTP.exe`** to start QuickOTP.
   - No Python installation or technical setup is needed.
   - Look for the **Teal Shield QuickOTP icon** in your bottom-right Windows system tray (near the clock), or click it to open the **QuickOTP Dashboard**.

### 2. Connect Your Email in 30 Seconds (Quick Connect)
QuickOTP connects directly from your PC to your email provider over encrypted TLS — **your emails never pass through any third-party server**.

1. **Turn on 2-Step Verification** in your Google Account security settings (if not already enabled).
2. Create a **Google App Password**:
   - Open **[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)** (or click the **Open Google App Passwords ↗** button inside QuickOTP).
   - Type **`QuickOTP`** as the app name and click **Create**.
   - Copy the **16-character App Password**.
3. In QuickOTP, click **⚡ Quick Connect Email**:
   - Enter your email address (Gmail, Outlook, Yahoo, iCloud, or custom IMAP domains are auto-detected).
   - Paste your App Password (spaces are removed automatically).
   - Click **Test & Connect Account** — you're ready to go!

---

## ✨ Key Features

- **⚡ Zero-Setup Quick Connect (IMAP IDLE)** — direct encrypted connection from your PC with instant push updates and 10-second polling fallback
- **🖱️ One-Click Autofill** — Windows UI Automation with automatic clipboard & keystroke fallback
- **🔔 Floating Matte Popup** — countdown timer, masked OTP preview, copy & autofill controls
- **⏸️ Play / Pause Sync** — pause listening from the system tray or Dashboard for 0% idle power
- **👥 Multi-Account Switcher** — switch between saved Quick Connect or OAuth accounts in 1 click
- **🔒 100% Private & Local** — credentials encrypted in Windows Credential Manager (DPAPI); OTPs never written to disk and clipboard auto-clears after 30 seconds

---

## 🛡️ Security & Privacy

- App Passwords and OAuth tokens are stored **only** in **Windows Credential Manager** (DPAPI encrypted), never in plain-text config files.
- OTP codes are kept in memory only, masked in logs, and automatically wiped from your clipboard after 30 seconds.
- Zero telemetry, zero central proxy servers, and zero shared rate limits.

---

<details>
<summary><strong>🔧 Advanced: Google Cloud OAuth + Pub/Sub & Running from Source</strong></summary>

### Option A — Google Cloud OAuth + Pub/Sub Mode
If you prefer OAuth 2.0 + Gmail Push Notifications over Quick Connect:
1. Create a Google Cloud Project and enable **Gmail API** and **Cloud Pub/Sub API**.
2. Create an **OAuth 2.0 Desktop App** client ID and save the JSON as `config/oauth_client.json`.
3. Create a Pub/Sub topic (`email-otp-autofill`) and subscription (`email-otp-autofill-sub`), granting `gmail-api-push@system.gserviceaccount.com` the **Pub/Sub Publisher** role.
4. In QuickOTP, open **Connect Email → Advanced (Google Cloud)** and click **Sign In with Google (OAuth)**.

### Option B — Running or Building from Source (Developers)
```powershell
python -m venv venv
venv\Scripts\pip install -r requirements.txt
venv\Scripts\python src/main.py
```

Build standalone `dist/QuickOTP.exe`:
```powershell
venv\Scripts\python installer/build.py
```

Run unit tests:
```powershell
venv\Scripts\python -m pytest tests/unit -v
```

</details>
