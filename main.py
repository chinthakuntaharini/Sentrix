#!/usr/bin/env python3
"""
Sentrix Desktop Application Entry Point
"""

import sys
import os
import logging
from pathlib import Path

# Load .env environment variables if present
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path)
    else:
        load_dotenv()
except ImportError:
    pass


# Detection runs as hundreds of short GPU calls per frame, each of which hands the
# interpreter back and has to get it again. At Python's default 5 ms switch interval any
# other thread doing Python work (the window, OCR, cloud sync) makes each of those waits
# long: measured, a 12 ms detection pass takes over 5 seconds beside one busy thread, and
# 21 ms at 0.5 ms. This is what keeps the video and detection from stalling under load.
sys.setswitchinterval(0.0005)


def _preimport_ai_libs():
    """
    Import torch and ultralytics BEFORE QApplication is created.
    Enhanced with better user feedback during loading.

    On Windows, PyTorch's c10.dll (and dependent CUDA/CPU DLLs) must be
    loaded in the main thread's DLL search context.  Once Qt sets up its
    own DLL directory isolation the same import fails with WinError 1114.
    Importing here -- at process start, before any Qt object exists -- is
    the reliable fix.
    """
    print("[API] Starting Sentrix v2.0 - AI-Powered Vehicle Detection System", flush=True)
    print("=" * 65, flush=True)
    print("[startup] Pre-loading AI libraries (torch, ultralytics, easyocr)...", flush=True)
    print("[startup] This prevents DLL initialization errors in Qt context", flush=True)
    
    # Create a simple progress indicator
    steps = [
        ("torch", " Loading PyTorch AI engine..."),
        ("ultralytics", " Loading YOLOv8 vehicle detector..."),
        ("easyocr", " Loading OCR text recognition..."),
    ]
    # PaddlePaddle is deliberately not imported here: sharing a process with PyTorch slows
    # both down several times over. Its plate recogniser runs in a worker process
    # (ocr/paddle_rec.py).
    
    loaded_components = []
    
    for lib_name, description in steps:
        print(f"{description}", flush=True)
        try:
            if lib_name == "torch":
                import torch          # noqa: F401
                print(f"[startup] [OK] torch {torch.__version__} OK", flush=True)
                loaded_components.append("PyTorch")
            elif lib_name == "ultralytics":
                from ultralytics import YOLO   # noqa: F401
                print("[startup] [OK] ultralytics OK", flush=True)
                loaded_components.append("YOLOv8")
            elif lib_name == "easyocr":
                import easyocr         # noqa: F401
                print("[startup] [OK] easyocr OK", flush=True)
                loaded_components.append("EasyOCR")
        except Exception as e:
            print(f"[startup] [WARN]   {lib_name} import warning: {e}", flush=True)
            print(f"[startup]   System will continue with limited functionality", flush=True)
    
    print(f"[startup]  Pre-loading complete! Loaded: {', '.join(loaded_components) if loaded_components else 'Basic components'}", flush=True)
    print("=" * 65, flush=True)


#    Pre-import AI libs BEFORE importing Qt                                   
_preimport_ai_libs()

#    Now import Qt                                                             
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
        from desktop.theme import apply_theme
        apply_theme(app)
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
