# ⚡ QuickOTP

**Production-quality Windows 10/11 desktop application** that monitors your Gmail inbox via Google Push Notifications (Pub/Sub), detects OTP codes in real time, and autofills them into any browser or Windows desktop application with a single click.

---

## ✨ Features

- 🔐 **Secure Gmail OAuth 2.0** — read-only access, tokens stored in Windows Credential Manager (DPAPI)
- 📡 **Real-time Push Notifications** — Gmail Pub/Sub (no polling; instant delivery)
- 🧠 **Smart OTP Parser** — 4–8 digit/alphanumeric codes with false-positive filtering
- 🖱️ **One-click Autofill** — Windows UI Automation + clipboard/keystroke fallback
- 🔔 **Floating Desktop Popup** — countdown timer, masked OTP, copy & autofill buttons
- 🗂️ **System Tray App** — runs silently in background with Windows startup support
- 🔒 **Privacy-first** — 100% local processing, no telemetry, clipboard auto-wiped

---

## 🏗️ Architecture

```
Email OTP Autofill/
├── src/
│   ├── core/           # Gmail auth, Pub/Sub listener, OTP parser
│   ├── ui/             # System tray, floating popup, dashboard
│   ├── autofill/       # UIA engine, clipboard/keystroke injection
│   ├── security/       # Credential Manager, DPAPI, clipboard wipe
│   └── utils/          # Logging, config, helpers
├── assets/             # Icons, sounds
├── config/             # App config (no secrets stored here)
├── tests/              # Pytest unit + integration tests
├── installer/          # Inno Setup script
├── logs/               # Sanitized runtime logs
└── requirements.txt
```

---

## 🚀 Setup

### Prerequisites
- Windows 10/11 (64-bit)
- Python 3.11+
- Google Cloud Project with Gmail API + Pub/Sub enabled

### Running the App (Beginner Guide)

- **Start quietly in the background (no black window):**
  Double-click **`START_APP.bat`** in the main folder (or use the **QuickOTP** Desktop shortcut).
  Look for the **Teal Shield QuickOTP icon** in the bottom-right Windows system tray (near the clock).
- **Create a QuickOTP Desktop Shortcut:**
  Double-click **`scripts\CREATE_DESKTOP_SHORTCUT.bat`** to place a **QuickOTP** shortcut with the custom Teal Shield icon on your Windows Desktop.
- **Preview the QuickOTP Icon & Logo:**
  Open `assets\icons\quickotp_logo.png` or `assets\icons\app_icon.ico`.
- **Pause / Resume Listening (save battery):**
  - Right-click the tray icon → click **⏸️ Pause Listening** / **▶️ Resume Listening**, **OR**
  - Open the **QuickOTP Dashboard** and click the **⏸ Pause Listening** / **▶️ Resume Listening** button (both stay in sync!).
- **Switch or Add Gmail Accounts:**
  - Click the **top-right profile avatar pill** in the Dashboard to switch between saved Gmail accounts in 1 click, add a new Gmail account (Google requires email, password, and 2FA verification), or sign out.
  - Or run **`RUN_LOGIN.bat`** in the main folder.
  *(Note: if your Google Cloud OAuth screen is in Testing mode, add any extra Gmail addresses under Google Cloud Console → OAuth consent screen → Test users first.)*
- **Helper & Troubleshooting Scripts (`scripts\` folder):**
  - `scripts\CREATE_DESKTOP_SHORTCUT.bat` — creates a silent Desktop shortcut with the QuickOTP icon
  - `scripts\START_APP_DEBUG.bat` — run with live console logs for troubleshooting
  - `scripts\RUN_POPUP_TEST.bat` — test the floating OTP popup offline
  - `scripts\RUN_SEND_TEST.bat` — send a test OTP email to yourself
  - `scripts\RUN_PUBSUB_SETUP.bat` / `scripts\RUN_SETUP.bat` — re-run Pub/Sub setup

---

## 📦 Sharing This Folder Safely

Never share your personal `config\oauth_client.json`, `config\app_settings.json`, `logs\`, or `venv\` folder directly.

Double-click **`SHARE_CLEAN.bat`** and choose **Option 1**:
- Creates **`Email_OTP_Autofill_Clean.zip`** containing only safe source code, scripts, and tests.
- Automatically excludes your `oauth_client.json`, `app_settings.json`, logs, caches, and `venv\`.
- Keeps your own working app setup 100% untouched.

*(Your Gmail OAuth tokens are stored inside Windows Credential Manager — never in any file inside this folder.)*

---

## 📋 Development Phases

| Phase | Status | Description |
|-------|--------|-------------|
| 0 | ✅ Done | Project setup & architecture |
| 1 | 🔄 Active | Gmail OAuth 2.0 & Pub/Sub listener |
| 2 | ⏳ Pending | OTP detection engine |
| 3 | ⏳ Pending | Floating popup UI |
| 4 | ⏳ Pending | Browser & Windows autofill engine |
| 5 | ⏳ Pending | Security hardening & system tray |
| 6 | ⏳ Pending | Automated testing |
| 7 | ⏳ Pending | Windows installer |

---

## 🔐 Security Notes

- OAuth tokens stored **only** in Windows Credential Manager (never plain files)
- OTPs **never** written to disk; wiped from memory after use/timeout
- Gmail scope: `gmail.readonly` only — the app cannot send or delete email
- Clipboard automatically cleared 30 seconds after autofill
