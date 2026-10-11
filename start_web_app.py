#!/usr/bin/env python3
"""
Sentrix PWA Web App Launcher & Cloud Deployment Helper

1. Detects local network IP and displays terminal QR code for one-tap mobile access.
2. Runs the web server on 0.0.0.0:5000.
3. Provides one-click instant public HTTPS link via Cloudflare Quick Tunnel / ngrok.
"""

import sys
import os
import socket
import subprocess
import threading
import time

# Ensure project root is in sys.path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def get_local_ip() -> str:
    """Find the local network IP of this machine."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def print_ascii_qr(url: str):
    """Attempt to generate terminal QR code if qrcode is installed."""
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        print("\n  SCAN WITH YOUR PHONE TO OPEN INSTANTLY:")
        qr.print_ascii(invert=True)
    except Exception:
        pass


def main():
    port = int(os.environ.get("PORT", 5000))
    local_ip = get_local_ip()
    local_url = f"http://localhost:{port}"
    network_url = f"http://{local_ip}:{port}"

    print("=" * 65)
    print("  🚀 SENTRIX LIVE SURVEILLANCE & ANALYTICS PWA WEB APP")
    print("=" * 65)
    print(f"\n  📱 Local Desktop Access:  {local_url}")
    print(f"  📲 Mobile Phone (Wi-Fi):  {network_url}")
    print("\n  💡 TIP: On your phone, tap 'Add to Home Screen' or 'Install' to use as a native app!")
    print("=" * 65)

    print_ascii_qr(network_url)

    # Start Flask Web App
    from web.app import app
    app.run(host="0.0.0.0", port=port, debug=False)


if __name__ == "__main__":
    main()
