#!/bin/bash
# setup_pi.sh – Install dependencies for Tactile Image Display on Raspberry Pi OS
# Run: bash setup_pi.sh

set -e
echo "=========================================="
echo "  Tactile Image Display – Pi Setup"
echo "=========================================="

echo ""
echo "1. Updating package list..."
sudo apt-get update -q

echo ""
echo "2. Installing system dependencies..."
sudo apt-get install -y \
    python3-pip \
    python3-venv \
    bluetooth \
    bluez \
    libbluetooth-dev \
    python3-dev \
    libglib2.0-dev

echo ""
echo "3. Enabling Bluetooth service..."
sudo systemctl enable bluetooth
sudo systemctl start bluetooth

echo ""
echo "4. Adding user to dialout group (serial port access)..."
sudo usermod -aG dialout "$USER"
echo "   → You may need to log out and back in for this to take effect."

echo ""
echo "5. Creating Python virtual environment..."
python3 -m venv venv
source venv/bin/activate

echo ""
echo "6. Installing Python packages..."
pip install --upgrade pip
pip install \
    gradio \
    numpy \
    pillow \
    pyserial \
    bleak

echo ""
echo "=========================================="
echo "  Setup complete!"
echo ""
echo "  To run the app:"
echo "    source venv/bin/activate"
echo "    python ui_app.py"
echo ""
echo "  The web interface will be available at:"
echo "    http://<Pi-IP>:7860"
echo "=========================================="
