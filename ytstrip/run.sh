#!/bin/bash
# Strips ads from the YouTube iOS app: Tailscale split DNS sends youtubei.googleapis.com to the
# yt-proxy node, whose port 443 forwards to mitmproxy on :8443; addon.py rewrites the responses.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
TS="/opt/homebrew/opt/tailscale/bin/tailscale --socket=$HOME/.local/share/ytstrip/ts.sock"
until YTSTRIP_IP=$($TS ip -4 2>/dev/null); do sleep 5; done
YTSTRIP_IP6=$($TS ip -6)
export YTSTRIP_IP YTSTRIP_IP6
$TS serve --bg --tcp 443 tcp://127.0.0.1:8443 >/dev/null
$TS serve --bg --tls-terminated-tcp 853 tcp://127.0.0.1:53 >/dev/null # DNS over TLS for the phones' DNS profile
# What the phones install: the CA and the DNS profile. serve may not read files without root, so a tiny
# local server; without Apple's MIME type Safari saves the profile as a plain file.
PUB="$HOME/.local/share/ytstrip/pub"
NAME=$($TS status --json | /usr/bin/python3 -c 'import json, sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')
sed -e "s/@IP@/$YTSTRIP_IP/" -e "s/@NAME@/$NAME/" "$HERE/ytstrip-dns.mobileconfig" >"$PUB/ytstrip-dns.mobileconfig"
/usr/bin/python3 -c 'import http.server as h, os, sys
os.chdir(sys.argv[1])
h.SimpleHTTPRequestHandler.extensions_map[".mobileconfig"] = "application/x-apple-aspen-config"
h.ThreadingHTTPServer(("127.0.0.1", 8081), h.SimpleHTTPRequestHandler).serve_forever()' "$PUB" >/dev/null 2>&1 &
$TS serve --bg --http 80 http://127.0.0.1:8081 >/dev/null
exec /opt/homebrew/bin/mitmdump -q -s "$HERE/addon.py" --set confdir="$HOME/.local/share/ytstrip/ca" --set upstream_cert=false --set ssl_verify_upstream_trusted_ca=/etc/ssl/cert.pem \
  --mode reverse:https://youtubei.googleapis.com@127.0.0.1:8443 --mode dns@53
