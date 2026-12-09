#!/bin/bash
set -euo pipefail

CERT_NAME="${1:-E7SecretShopLocalCert}"
KEYCHAIN="$HOME/Library/Keychains/login.keychain-db"

if security find-certificate -c "$CERT_NAME" "$KEYCHAIN" >/dev/null 2>&1; then
  echo "✓ Code-signing certificate '$CERT_NAME' already exists in your login keychain."
  exit 0
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

cat > "$TMP_DIR/cert.cnf" <<EOF
[ req ]
default_bits       = 2048
distinguished_name = req_dn
x509_extensions    = v3_code_sign
prompt             = no

[ req_dn ]
CN = $CERT_NAME

[ v3_code_sign ]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature
extendedKeyUsage = critical, codeSigning
EOF

echo "Generating local self-signed Code Signing certificate '$CERT_NAME'..."
openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout "$TMP_DIR/key.pem" \
  -out "$TMP_DIR/cert.pem" \
  -days 3650 \
  -config "$TMP_DIR/cert.cnf" >/dev/null 2>&1

P12_PASS="e7localtmp"
openssl pkcs12 -export -legacy \
  -inkey "$TMP_DIR/key.pem" \
  -in "$TMP_DIR/cert.pem" \
  -out "$TMP_DIR/cert.p12" \
  -passout "pass:$P12_PASS" >/dev/null 2>&1 || \
openssl pkcs12 -export \
  -inkey "$TMP_DIR/key.pem" \
  -in "$TMP_DIR/cert.pem" \
  -out "$TMP_DIR/cert.p12" \
  -passout "pass:$P12_PASS" >/dev/null 2>&1

security import "$TMP_DIR/cert.p12" \
  -k "$KEYCHAIN" \
  -P "$P12_PASS" \
  -T /usr/bin/codesign >/dev/null

echo "✓ Imported '$CERT_NAME' into login keychain ($KEYCHAIN)."
echo "  Future builds via ./scripts/build_macos.sh will automatically sign with this identity"
echo "  so macOS keeps Screen Recording & Accessibility permissions across rebuilds."
