#!/usr/bin/env python3
"""
Sentrix Desktop Application Entry Point
"""

import sys
import os
import logging


def _preimport_ai_libs():
    """
    Import torch and ultralytics BEFORE QApplication is created.

    On Windows, PyTorch's c10.dll (and dependent CUDA/CPU DLLs) must be
    loaded in the main thread's DLL search context.  Once Qt sets up its
    own DLL directory isolation the same import fails with WinError 1114.
    Importing here — at process start, before any Qt object exists — is
    the reliable fix.
    """
    print("[startup] Pre-loading AI libraries (torch, ultralytics, easyocr)…",
          flush=True)
    try:
        import torch          # noqa: F401
        print(f"[startup] torch {torch.__version__} OK", flush=True)
    except Exception as e:
        print(f"[startup] torch import warning: {e}", flush=True)

    try:
        from ultralytics import YOLO   # noqa: F401
        print("[startup] ultralytics OK", flush=True)
    except Exception as e:
        print(f"[startup] ultralytics import warning: {e}", flush=True)

    try:
        import easyocr         # noqa: F401
        print("[startup] easyocr OK", flush=True)
    except Exception as e:
        print(f"[startup] easyocr import warning: {e}", flush=True)


# ── Pre-import AI libs BEFORE importing Qt ──────────────────────────────────
_preimport_ai_libs()

# ── Now import Qt ────────────────────────────────────────────────────────────
from PyQt6.QtWidgets import QApplication   # noqa: E402
from desktop.app import SentrixApp         # noqa: E402


def setup_logging():
    """Configure application logging."""
    log_dir = os.path.expanduser("~/.Sentrix/logs")
    os.makedirs(log_dir, exist_ok=True)

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(os.path.join(log_dir, 'sentrix.log')),
            logging.StreamHandler(sys.stdout)
        ]
    )


def main():
    """Main application entry point."""
    setup_logging()
    logger = logging.getLogger(__name__)

    try:
        app = QApplication(sys.argv)
        app.setApplicationName("Sentrix")
        app.setApplicationDisplayName("Sentrix Vehicle Surveillance")
        app.setApplicationVersion("2.0.0")
        app.setOrganizationName("Sentrix")
        app.setOrganizationDomain("sentrix.local")

        os.makedirs(os.path.expanduser("~/.Sentrix"), exist_ok=True)

        logger.info("Starting Sentrix Desktop Application")

        sentrix_app = SentrixApp(app)

        exit_code = app.exec()
        logger.info(f"Application exited with code: {exit_code}")
        return exit_code

    except Exception as e:
        logger.error(f"Fatal error starting application: {e}", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
