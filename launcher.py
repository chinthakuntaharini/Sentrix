#!/usr/bin/env python3
"""
VeeSee Launcher Script
Simple launcher with command-line interface
"""

import sys
import os
import argparse
import subprocess
from pathlib import Path

def main():
    parser = argparse.ArgumentParser(
        description='VeeSee - AI-Powered Vehicle Surveillance System',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog='''
Examples:
  python launcher.py --start                    # Start VeeSee server
  python launcher.py --test                     # Run tests
  python launcher.py --install                  # Install dependencies
  python launcher.py --camera 0                 # Start with specific camera
  python launcher.py --rtsp rtsp://camera/url   # Start with RTSP camera
        '''
    )
    
    parser.add_argument('--start', action='store_true',
                       help='Start VeeSee surveillance system')
    parser.add_argument('--test', action='store_true',
                       help='Run system tests')
    parser.add_argument('--install', action='store_true',
                       help='Install dependencies')
    parser.add_argument('--camera', type=str, default='0',
                       help='Camera source (ID or RTSP URL)')
    parser.add_argument('--port', type=int, default=5000,
                       help='Web server port (default: 5000)')
    parser.add_argument('--host', type=str, default='0.0.0.0',
                       help='Web server host (default: 0.0.0.0)')
    parser.add_argument('--debug', action='store_true',
                       help='Enable debug mode')
    
    args = parser.parse_args()
    
    # Set environment variables
    os.environ['DEFAULT_CAMERA_ID'] = args.camera
    
    if args.debug:
        os.environ['FLASK_DEBUG'] = 'True'
        os.environ['FLASK_ENV'] = 'development'
    
    if args.install:
        install_dependencies()
    elif args.test:
        run_tests()
    elif args.start:
        start_veesee(args.host, args.port)
    else:
        parser.print_help()

def install_dependencies():
    """Install Python dependencies"""
    print("Installing VeeSee dependencies...")
    
    try:
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--upgrade', 'pip'], check=True)
        subprocess.run([sys.executable, '-m', 'pip', 'install', '-r', 'requirements.txt'], check=True)
        print("✅ Dependencies installed successfully!")
    except subprocess.CalledProcessError as e:
        print(f"❌ Installation failed: {e}")
        sys.exit(1)

def run_tests():
    """Run VeeSee tests"""
    print("Running VeeSee tests...")
    
    try:
        subprocess.run([sys.executable, 'run_tests.py'], check=True)
    except subprocess.CalledProcessError as e:
        print(f"❌ Tests failed: {e}")
        sys.exit(1)

def start_veesee(host='0.0.0.0', port=5000):
    """Start VeeSee server"""
    print("🚗 Starting VeeSee - AI Vehicle Surveillance System")
    print(f"   Web interface: http://{host}:{port}")
    print("   Press Ctrl+C to stop")
    print("")
    
    # Check if requirements are installed
    try:
        import flask
        import cv2
        import ultralytics
    except ImportError as e:
        print(f"❌ Missing dependency: {e}")
        print("Run: python launcher.py --install")
        sys.exit(1)
    
    # Start the main application
    os.environ['FLASK_RUN_HOST'] = host
    os.environ['FLASK_RUN_PORT'] = str(port)
    
    try:
        subprocess.run([sys.executable, 'app.py'], check=True)
    except KeyboardInterrupt:
        print("\n👋 VeeSee stopped by user")
    except subprocess.CalledProcessError as e:
        print(f"❌ VeeSee failed to start: {e}")
        sys.exit(1)

if __name__ == '__main__':
    main()