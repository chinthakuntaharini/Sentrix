#!/bin/bash

# Sentrix Installation Script
# AI-Powered Vehicle Identification & Surveillance System

set -e  # Exit on any error

echo "=========================================="
echo "Sentrix Installation Script"
echo "AI-Powered Vehicle Surveillance System"
echo "=========================================="

# Color codes for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_status() {
    echo -e "${GREEN}[INFO]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

print_header() {
    echo -e "${BLUE}[STEP]${NC} $1"
}

# Check if running as root
if [[ $EUID -eq 0 ]]; then
   print_error "This script should not be run as root. Please run as a regular user."
   exit 1
fi

# Function to check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Check system requirements
print_header "Checking system requirements..."

# Check OS
if [[ "$OSTYPE" == "linux-gnu"* ]]; then
    print_status "Linux system detected"
    OS="linux"
elif [[ "$OSTYPE" == "darwin"* ]]; then
    print_status "macOS system detected"
    OS="macos"
elif [[ "$OSTYPE" == "msys" ]] || [[ "$OSTYPE" == "cygwin" ]]; then
    print_status "Windows system detected"
    OS="windows"
else
    print_error "Unsupported operating system: $OSTYPE"
    exit 1
fi

# Check Python
if command_exists python3; then
    PYTHON_VERSION=$(python3 --version 2>&1 | cut -d' ' -f2)
    print_status "Python 3 found: $PYTHON_VERSION"
    PYTHON_CMD="python3"
elif command_exists python; then
    PYTHON_VERSION=$(python --version 2>&1 | cut -d' ' -f2)
    if [[ $PYTHON_VERSION == 3.* ]]; then
        print_status "Python 3 found: $PYTHON_VERSION"
        PYTHON_CMD="python"
    else
        print_error "Python 3 is required. Found Python $PYTHON_VERSION"
        exit 1
    fi
else
    print_error "Python 3 is not installed. Please install Python 3.8 or higher."
    exit 1
fi

# Check pip
if command_exists pip3; then
    PIP_CMD="pip3"
elif command_exists pip; then
    PIP_CMD="pip"
else
    print_error "pip is not installed. Please install pip."
    exit 1
fi

# Install system dependencies
print_header "Installing system dependencies..."

if [[ "$OS" == "linux" ]]; then
    print_status "Installing Linux dependencies..."
    
    # Detect package manager
    if command_exists apt-get; then
        PKG_MANAGER="apt-get"
        UPDATE_CMD="sudo apt-get update"
        INSTALL_CMD="sudo apt-get install -y"
    elif command_exists yum; then
        PKG_MANAGER="yum"
        UPDATE_CMD="sudo yum update -y"
        INSTALL_CMD="sudo yum install -y"
    elif command_exists dnf; then
        PKG_MANAGER="dnf"
        UPDATE_CMD="sudo dnf update -y"
        INSTALL_CMD="sudo dnf install -y"
    else
        print_error "Unsupported package manager. Please install dependencies manually."
        exit 1
    fi
    
    print_status "Updating package list..."
    $UPDATE_CMD
    
    print_status "Installing required packages..."
    if [[ "$PKG_MANAGER" == "apt-get" ]]; then
        $INSTALL_CMD \
            python3-pip \
            python3-dev \
            python3-venv \
            libgl1-mesa-glx \
            libglib2.0-0 \
            libsm6 \
            libxext6 \
            libxrender-dev \
            libgomp1 \
            libgtk-3-0 \
            libavcodec-dev \
            libavformat-dev \
            libswscale-dev \
            libgstreamer-plugins-base1.0-dev \
            libgstreamer1.0-dev \
            ffmpeg \
            tesseract-ocr \
            tesseract-ocr-eng \
            git \
            curl \
            wget
    else
        $INSTALL_CMD \
            python3-pip \
            python3-devel \
            opencv-devel \
            ffmpeg \
            tesseract \
            git \
            curl \
            wget
    fi

elif [[ "$OS" == "macos" ]]; then
    print_status "Installing macOS dependencies..."
    
    if command_exists brew; then
        print_status "Using Homebrew..."
        brew update
        brew install python3 opencv ffmpeg tesseract git curl wget
    else
        print_warning "Homebrew not found. Please install Homebrew first:"
        print_warning "  /bin/bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)\""
        exit 1
    fi

elif [[ "$OS" == "windows" ]]; then
    print_warning "Windows installation requires manual dependency installation."
    print_warning "Please ensure you have installed:"
    print_warning "  - Visual Studio Build Tools"
    print_warning "  - CMake"
    print_warning "  - Git"
    print_warning "Continuing with Python package installation..."
fi

# Create virtual environment
print_header "Creating Python virtual environment..."

if [[ ! -d "venv" ]]; then
    print_status "Creating virtual environment..."
    $PYTHON_CMD -m venv venv
else
    print_status "Virtual environment already exists"
fi

# Activate virtual environment
print_status "Activating virtual environment..."
if [[ "$OS" == "windows" ]]; then
    source venv/Scripts/activate
else
    source venv/bin/activate
fi

# Upgrade pip
print_status "Upgrading pip..."
$PIP_CMD install --upgrade pip

# Install Python dependencies
print_header "Installing Python dependencies..."

print_status "Installing Sentrix requirements..."
$PIP_CMD install -r requirements.txt

# Download AI models
print_header "Downloading AI models..."

print_status "Creating models directory..."
mkdir -p models

# Download YOLOv8 model if not exists
if [[ ! -f "models/yolov8n.pt" ]]; then
    print_status "Downloading YOLOv8 nano model..."
    $PYTHON_CMD -c "
from ultralytics import YOLO
import os
os.makedirs('models', exist_ok=True)
model = YOLO('yolov8n.pt')
model.save('models/yolov8n.pt')
print('YOLOv8 model downloaded successfully')
"
else
    print_status "YOLOv8 model already exists"
fi

# Create necessary directories
print_header "Creating directory structure..."

directories=(
    "data"
    "logs"
    "backup" 
    "dashboard/static/uploads"
)

for dir in "${directories[@]}"; do
    if [[ ! -d "$dir" ]]; then
        print_status "Creating directory: $dir"
        mkdir -p "$dir"
    fi
done

# Set up configuration
print_header "Setting up configuration..."

if [[ ! -f ".env" ]]; then
    print_status "Creating .env file from template..."
    cp .env.example .env
    print_warning "Please edit .env file with your configuration"
else
    print_status ".env file already exists"
fi

# Run initial tests
print_header "Running system tests..."

print_status "Testing basic functionality..."
$PYTHON_CMD -c "
import sys
print('Testing imports...')

try:
    import cv2
    print('✓ OpenCV imported successfully')
except ImportError as e:
    print('✗ OpenCV import failed:', e)
    sys.exit(1)

try:
    import torch
    print('✓ PyTorch imported successfully')
    print(f'  CUDA available: {torch.cuda.is_available()}')
except ImportError:
    print('✗ PyTorch import failed')

try:
    import ultralytics
    print('✓ Ultralytics imported successfully')
except ImportError:
    print('✗ Ultralytics import failed')

try:
    import easyocr
    print('✓ EasyOCR imported successfully')
except ImportError:
    print('✗ EasyOCR import failed')

try:
    import flask
    print('✓ Flask imported successfully')
except ImportError:
    print('✗ Flask import failed')

print('Basic tests completed!')
"

if [[ $? -eq 0 ]]; then
    print_status "Basic tests passed!"
else
    print_error "Basic tests failed. Please check the error messages above."
    exit 1
fi

# Create service file (Linux only)
if [[ "$OS" == "linux" ]] && command_exists systemctl; then
    print_header "Creating systemd service..."
    
    SERVICE_FILE="/etc/systemd/system/Sentrix.service"
    CURRENT_DIR=$(pwd)
    CURRENT_USER=$(whoami)
    
    print_status "Creating service file at $SERVICE_FILE"
    
    sudo tee $SERVICE_FILE > /dev/null <<EOF
[Unit]
Description=Sentrix AI Vehicle Surveillance System
After=network.target

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$CURRENT_DIR
Environment=PATH=$CURRENT_DIR/venv/bin
ExecStart=$CURRENT_DIR/venv/bin/python app.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

    print_status "Reloading systemd daemon..."
    sudo systemctl daemon-reload
    
    print_status "Service created. You can now use:"
    print_status "  sudo systemctl start Sentrix    # Start the service"
    print_status "  sudo systemctl enable Sentrix   # Enable auto-start on boot"
    print_status "  sudo systemctl status Sentrix   # Check service status"
fi

# Final instructions
print_header "Installation completed!"

echo ""
echo "=========================================="
echo "Sentrix Installation Summary"
echo "=========================================="
echo ""
print_status "✓ System dependencies installed"
print_status "✓ Python virtual environment created"
print_status "✓ Python packages installed"
print_status "✓ AI models downloaded"
print_status "✓ Directory structure created"
print_status "✓ Basic tests passed"

if [[ "$OS" == "linux" ]] && command_exists systemctl; then
    print_status "✓ Systemd service created"
fi

echo ""
echo "Next steps:"
echo "1. Edit .env file with your configuration:"
echo "   nano .env"
echo ""
echo "2. Run comprehensive tests:"
echo "   python run_tests.py"
echo ""
echo "3. Start Sentrix:"
echo "   python app.py"
echo ""
echo "4. Open web browser and go to:"
echo "   http://localhost:5000"
echo ""

if [[ "$OS" == "linux" ]] && command_exists systemctl; then
    echo "5. (Optional) Start as system service:"
    echo "   sudo systemctl start Sentrix"
    echo "   sudo systemctl enable Sentrix"
    echo ""
fi

print_status "Installation completed successfully!"
print_warning "Please ensure you have a camera connected before starting the system."

echo "=========================================="