"""
Email OTP Autofill — Application Entry Point
=============================================
Bootstraps the application: logging, config, tray icon, and
the Gmail Pub/Sub listener running in a background thread.
"""

import sys
import threading
import logging
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure src/ is importable when running directly (python src/main.py)
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.utils.logger import setup_logging
from src.utils.config import AppConfig
from src.utils.single_instance import SingleInstanceGuard
from src.core.auth_manager import AuthManager
from src.core.listener_coordinator import DualModeListener
from src.core.otp_parser import OTPParser
from src.ui.tray_app import TrayApp

logger = logging.getLogger(__name__)


def main(argv=None) -> None:
    """Application entry point."""
    import argparse

    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--design-preview", action="store_true")
    parser.add_argument("--preview-state", default="connected_imap")
    args, _ = parser.parse_known_args(argv)

    setup_logging()

    from src.ui.branding import set_windows_app_user_model_id
    set_windows_app_user_model_id()

    if args.design_preview:
        from src.ui.design_preview import run_design_preview
        run_design_preview(initial_state=args.preview_state)
        return

    instance_guard = SingleInstanceGuard()
    if not instance_guard.acquire():
        instance_guard.signal_existing_instance()
        logger.info("Duplicate launch detected — signaled existing instance and exiting")
        return

    config = AppConfig.load()

    logger.info("QuickOTP starting up (v%s)", config.VERSION)

    auth_manager = AuthManager(config)
    otp_parser = OTPParser()

    # TrayApp owns the main thread (required by tkinter/pystray on Windows)
    tray = TrayApp(config, auth_manager, otp_parser)
    instance_guard.start_activation_listener(tray.bring_dashboard_to_front)

    # Dual-mode listener runs IMAP IDLE & Pub/Sub StreamingPull under one coordinator
    listener = DualModeListener(config, auth_manager, otp_parser,
                                on_otp_callback=tray.on_otp_detected)
    tray.set_listener(listener)

    listener_thread = threading.Thread(
        target=listener.run,
        name="ListenerCoordinator",
        daemon=True,
    )
    listener_thread.start()
    logger.info("Dual-mode listener thread started (active mode=%s)", listener.active_mode())

    try:
        tray.run()  # Blocks until user quits
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received — shutting down")
    except Exception:
        logger.exception("Unhandled fatal error in main loop")
    finally:
        listener.stop()
        listener_thread.join(timeout=2.0)
        instance_guard.release()
        logger.info("Email OTP Autofill shut down cleanly")


if __name__ == "__main__":
    main()
