#!/usr/bin/env python3
"""
Sentrix Desktop Application Entry Point

This replaces the previous app.py Flask entry point with a PyQt6 desktop application.
"""

import sys
import os
import logging
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QDir
from desktop.app import SentrixApp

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
        # Create QApplication
        app = QApplication(sys.argv)
        app.setApplicationName("Sentrix")
        app.setApplicationDisplayName("Sentrix Vehicle Surveillance")
        app.setApplicationVersion("2.0.0")
        app.setOrganizationName("Sentrix")
        app.setOrganizationDomain("sentrix.local")
        
        # Ensure settings directory exists
        settings_dir = os.path.expanduser("~/.Sentrix")
        os.makedirs(settings_dir, exist_ok=True)
        
        logger.info("Starting Sentrix Desktop Application")
        
        # Initialize and run the Sentrix application
        sentrix_app = SentrixApp(app)
        
        # Start the Qt event loop
        exit_code = app.exec()
        logger.info(f"Application exited with code: {exit_code}")
        return exit_code
        
    except Exception as e:
        logger.error(f"Fatal error starting application: {e}", exc_info=True)
        return 1

if __name__ == "__main__":
    sys.exit(main())