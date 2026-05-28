#!/bin/bash
# DeepAgent ARM Gateway — Redirector Registration
# Erkennt HTTP-URL und Tailscale-Hostname, sendet beide an den Service-Dashboard-Redirector.
# Wird beim Boot und alle 5 Min vom Timer aufgerufen.

set -e

# Config
GATEWAY_PORT="${GATEWAY_PORT:-3000}"
REDIRECTOR_URL="${REDIRECTOR_URL:-http://192.168.1.100:8090}"
GATEWAY_IP=$(hostname -I 2>/dev/null | awk '{print $1}')

# HTTP-URL (feste IP)
HTTP_URL="http://${GATEWAY_IP}:${GATEWAY_PORT}"

# Tailscale-URL (nur wenn Tailscale läuft)
TAILSCALE_URL=""
if command -v tailscale &>/dev/null; then
    TAILSCALE_HOST=$(tailscale status --json 2>/dev/null | python3 -c "import sys,json; d=json.load(sys.stdin); print(d.get('Self',{}).get('DNSName','').rstrip('.'))" 2>/dev/null || echo "")
    if [ -n "$TAILSCALE_HOST" ]; then
        TAILSCALE_URL="https://${TAILSCALE_HOST}:${GATEWAY_PORT}"
    fi
fi

# POST to Redirector
PAYLOAD=$(python3 -c "
import json
print(json.dumps({
    'http_url': '${HTTP_URL}',
    'tailscale_url': '${TAILSCALE_URL}'
}))
")

curl -s -X POST "${REDIRECTOR_URL}/api/register-gateway" \
    -H "Content-Type: application/json" \
    -d "$PAYLOAD" \
    -o /dev/null -w "Redirector: %{http_code}\n" 2>/dev/null || echo "Redirector nicht erreichbar"
