"""
utils/logger.py — Sanitised, rotating file + console logger
============================================================
Rules:
  - OTP codes are NEVER written to log files (they appear as [REDACTED])
  - Full email bodies are never logged
  - Log files rotate at 1 MB, keeping 5 backups
"""

import logging
import logging.handlers
import os
import re
import sys
from pathlib import Path

# Match common OTP patterns (4-8 consecutive digits) for redaction
_OTP_PATTERN = re.compile(r'\b\d{4,8}\b')

if getattr(sys, "frozen", False):
    LOG_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "QuickOTP" / "logs"
else:
    LOG_DIR = Path(__file__).resolve().parent.parent.parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "app.log"


class SanitisedFormatter(logging.Formatter):
    """Strips digit sequences that look like OTPs from log messages."""

    def format(self, record: logging.LogRecord) -> str:
        original = super().format(record)
        # Replace anything that looks like an OTP in log output
        return _OTP_PATTERN.sub("[REDACTED]", original)


def setup_logging(level: int = logging.DEBUG) -> None:
    """Configure application-wide logging. Call once at startup."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(level)

    fmt = SanitisedFormatter(
        fmt="%(asctime)s [%(levelname)-8s] %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Rotating file handler (1 MB max, 2 backups to keep disk I/O minimal)
    file_handler = logging.handlers.RotatingFileHandler(
        LOG_FILE, maxBytes=1_048_576, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    file_handler.setLevel(logging.DEBUG)
    root.addHandler(file_handler)

    # Console handler only when a console stderr exists (pythonw.exe has stderr=None)
    if sys.stderr is not None:
        console_handler = logging.StreamHandler(sys.stderr)
        console_handler.setFormatter(fmt)
        console_handler.setLevel(logging.INFO)
        root.addHandler(console_handler)

    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)
    logging.getLogger("google.auth.transport.requests").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
