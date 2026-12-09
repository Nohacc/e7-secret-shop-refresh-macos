#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements-macos.txt
elif ! .venv/bin/python -c "import PySide6, cv2, mss, Quartz, AppKit, ApplicationServices" >/dev/null 2>&1; then
  echo "Installing missing macOS dependencies..."
  .venv/bin/pip install -r requirements-macos.txt
fi

exec .venv/bin/python E7SecretShopRefreshMac.py
