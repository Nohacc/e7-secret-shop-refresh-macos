#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d ".venv" ]; then
  echo "Creating virtual environment..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip
  .venv/bin/pip install -r requirements-macos.txt
fi

if ! .venv/bin/python -c "import PyInstaller" >/dev/null 2>&1; then
  echo "Installing PyInstaller..."
  .venv/bin/pip install pyinstaller
fi

echo "Building E7 Secret Shop Refresh.app..."
rm -rf build dist
.venv/bin/python -m PyInstaller --noconfirm "E7 Secret Shop Refresh.spec"

echo "Build complete: dist/E7 Secret Shop Refresh.app"
