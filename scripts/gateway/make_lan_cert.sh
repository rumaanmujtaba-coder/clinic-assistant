#!/usr/bin/env bash
# Make the LAN HTTPS certificate for the gateway (ADR 0039 §4, owner item L-1). Operator tool, run
# once on the Spark from the repository root. Offline: openssl only, no network.
#
#   scripts/gateway/make_lan_cert.sh            # refuses to overwrite an existing certificate
#   scripts/gateway/make_lan_cert.sh --force    # make a new one (staff must accept it again)
#
# Writes (all gitignored, under .local/, never committed, never in chat):
#   .local/lan-ca/ca.key, ca.crt          a small local CA (10 years). The CA key stays here and
#                                         is NOT mounted into any container.
#   .local/gateway-tls/server.key, .crt   the gateway's certificate for IP 10.170.1.132
#                                         (825 days), signed by that CA; mounted read-only.
#   .local/gateway-tls/ca.crt             the CA certificate, to install on staff PCs once
#                                         (docs/guides/lan-access.md) so the browser trusts it.
set -euo pipefail
umask 077

LAN_IP="10.170.1.132"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CA_DIR="$ROOT/.local/lan-ca"
TLS_DIR="$ROOT/.local/gateway-tls"

if [[ -f "$TLS_DIR/server.crt" && "${1:-}" != "--force" ]]; then
  echo "A certificate already exists in .local/gateway-tls/ (use --force to replace it)." >&2
  exit 1
fi
mkdir -p "$CA_DIR" "$TLS_DIR"

if [[ ! -f "$CA_DIR/ca.key" || "${1:-}" == "--force" ]]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
    -keyout "$CA_DIR/ca.key" -out "$CA_DIR/ca.crt" -days 3650 \
    -subj "/CN=Clinic Assistant local CA (synthetic demo)" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" 2>/dev/null
fi

openssl req -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
  -keyout "$TLS_DIR/server.key" -out "$TLS_DIR/server.csr" \
  -subj "/CN=$LAN_IP" 2>/dev/null
cat > "$TLS_DIR/server.ext" <<EXT
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=IP:$LAN_IP
EXT
openssl x509 -req -in "$TLS_DIR/server.csr" -CA "$CA_DIR/ca.crt" -CAkey "$CA_DIR/ca.key" \
  -CAcreateserial -out "$TLS_DIR/server.crt" -days 825 -sha256 \
  -extfile "$TLS_DIR/server.ext" 2>/dev/null
rm -f "$TLS_DIR/server.csr" "$TLS_DIR/server.ext"
cp "$CA_DIR/ca.crt" "$TLS_DIR/ca.crt"
# The gateway's nginx master (root in the container) reads the key; certificates are public.
chmod 600 "$TLS_DIR/server.key" "$CA_DIR/ca.key"
chmod 644 "$TLS_DIR/server.crt" "$TLS_DIR/ca.crt" "$CA_DIR/ca.crt"
chmod 755 "$TLS_DIR"

echo "LAN certificate written for https://$LAN_IP:28443/"
openssl x509 -in "$TLS_DIR/server.crt" -noout -subject -enddate -ext subjectAltName
echo "CA certificate for staff PCs: .local/gateway-tls/ca.crt"
echo "SHA-256 fingerprint of the CA (read it to staff when they install it):"
openssl x509 -in "$CA_DIR/ca.crt" -noout -fingerprint -sha256
