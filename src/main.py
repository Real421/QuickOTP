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
from src.core.pubsub_listener import PubSubListener
from src.core.otp_parser import OTPParser
from src.ui.tray_app import TrayApp

logger = logging.getLogger(__name__)


def main() -> None:
    """Application entry point."""
    setup_logging()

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

    # Pub/Sub listener runs in a daemon thread; it calls tray.on_otp_detected()
    listener = PubSubListener(config, auth_manager, otp_parser,
                              on_otp_callback=tray.on_otp_detected)
    tray.set_listener(listener)

    listener_thread = threading.Thread(
        target=listener.run,
        name="PubSubListener",
        daemon=True,
    )
    listener_thread.start()
    logger.info("PubSub listener thread started")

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
