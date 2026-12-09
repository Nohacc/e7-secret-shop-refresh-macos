#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

INSTALL_APP=false
for arg in "$@"; do
  case "$arg" in
    --install) INSTALL_APP=true ;;
  esac
done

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

APP_PATH="dist/E7 Secret Shop Refresh.app"
BUNDLE_ID="io.github.nohacc.e7-secret-shop-refresh"
DEFAULT_CERT="E7SecretShopLocalCert"
SIGN_ID="${CODESIGN_IDENTITY:-}"

if [ -z "$SIGN_ID" ]; then
  if security find-identity -p codesigning "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null | grep -Fq "\"$DEFAULT_CERT\""; then
    SIGN_ID="$DEFAULT_CERT"
  fi
fi

if [ -n "$SIGN_ID" ]; then
  echo "Signing app bundle with persistent identity: $SIGN_ID..."
  codesign --force --sign "$SIGN_ID" --identifier "$BUNDLE_ID" "$APP_PATH"
  codesign --verify --strict "$APP_PATH"
  echo "✓ Signed with '$SIGN_ID' (macOS permissions will persist across future rebuilds)."
else
  echo "ℹ️  No local signing certificate found — using default ad-hoc signature."
  echo "   Tip: Run ./scripts/create_local_cert.sh once so macOS remembers permissions across rebuilds."
fi

echo "Build complete: $APP_PATH"

if [ "$INSTALL_APP" = true ]; then
  echo "Installing to /Applications/E7 Secret Shop Refresh.app..."
  pkill -f "E7 Secret Shop Refresh" 2>/dev/null || true
  sleep 0.4
  rm -rf "/Applications/E7 Secret Shop Refresh.app"
  ditto "$APP_PATH" "/Applications/E7 Secret Shop Refresh.app"
  echo "✓ Installed to /Applications/E7 Secret Shop Refresh.app"
fi
