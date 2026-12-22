#!/bin/bash
# Every page an agent shares over Tailscale, in one server that starts at login.
# A page is a link in ~/.local/share/pages: `ln -s <folder> ~/.local/share/pages/<name>`, and it is
# at https://<this Mac's tailnet name>/<name>/. The root route is set once and survives reboots:
#   tailscale serve --bg --set-path / http://127.0.0.1:8750
# A page that saves something keeps a server.py in its folder, with its own port and route.
# ponytail: nobody restarts a server.py that crashes, only the next login does.
for s in "$HOME"/.local/share/pages/*/server.py; do
  [ -e "$s" ] && /opt/homebrew/bin/python3 "$s" &
done
exec /opt/homebrew/bin/caddy run --config "$(dirname "$0")/Caddyfile" --adapter caddyfile
