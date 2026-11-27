"""
test_popup_live.py — Floating Popup Smoke Test (no Gmail needed)
================================================================
Run this BEFORE launching the full app to verify the popup UI
works correctly on your machine.

It shows a fake OTP popup for 30 seconds so you can test:
  - The countdown timer
  - The masked/reveal toggle
  - The Copy button
  - The Autofill button (safe — just logs, does not type anything)
  - Drag to reposition

Usage:
    Double-click  RUN_POPUP_TEST.bat
"""

import sys
import tkinter as tk
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


def main():
    from src.utils.logger import setup_logging
    from src.utils.config import AppConfig
    from src.core.otp_parser import OTPResult
    from src.ui.floating_popup import FloatingPopup
    import logging

    setup_logging(level=logging.DEBUG)
    config = AppConfig.load()

    print("=" * 52)
    print("  Floating Popup Smoke Test")
    print("=" * 52)
    print("  A test OTP popup will appear in the bottom-right")
    print("  corner of your screen.")
    print()
    print("  Test these features:")
    print("  [1] You should see ●●●●●● (masked OTP code)")
    print("  [2] Click 'Show' to reveal: 482910")
    print("  [3] Click 'Copy' to copy to clipboard")
    print("  [4] Click 'Autofill' (safe — just logs, doesn't type)")
    print("  [5] Watch the countdown timer count down from 30s")
    print("  [6] Drag the popup to move it around the screen")
    print()
    print("  The popup auto-dismisses after 30 seconds.")
    print("  Close the small hidden window to exit early.")
    print("=" * 52)

    # Create a hidden root window (required by tkinter)
    root = tk.Tk()
    root.withdraw()
    root.title("OTP Popup Test")

    popup = FloatingPopup(root, config)

    # Create a fake OTP result
    fake_result = OTPResult(
        code="482910",
        confidence=1.0,
        source_phrase="Your OTP is 482910. Valid for 5 minutes.",
        is_alphanumeric=False,
        expiry_hint_seconds=30,
    )

    def fake_autofill(code: str):
        print(f"\n  ✅ Autofill button clicked! Would type: {code}")
        print("     (In the real app this pastes into the focused input field)")

    # Show the popup (must happen on main thread via after())
    root.after(500, popup.show_otp,
               fake_result,
               "Google <noreply@accounts.google.com>",
               "Your Google verification code",
               fake_autofill)

    # Also exit cleanly when popup dismisses itself
    def check_done():
        if popup._window is None:
            print("\n  Popup dismissed. Test complete! ✅")
            root.after(1000, root.quit)
        else:
            root.after(500, check_done)

    root.after(1000, check_done)

    print("\n  [Running — popup should appear now...]\n")
    root.mainloop()
    print("\n  Smoke test finished.")


if __name__ == "__main__":
    main()
