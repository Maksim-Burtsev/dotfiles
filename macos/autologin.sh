#!/usr/bin/env bash
set -euo pipefail

# After a power cut the Mac boots by itself (autorestart in power.sh), but FileVault then waits for
# the password, and until someone types it no LaunchAgent runs: no Remote Control, no proxy, no
# watchers. So on a desktop that has to come back alone FileVault goes off and login is automatic;
# comeback/comeback.py locks the screen right after such a login.
# The price: whoever carries the Mac away can get at its data. Never on a laptop.
if pmset -g batt | grep -q InternalBattery; then
  echo "This Mac has a battery, so it is a laptop: FileVault stays on." >&2
  exit 1
fi

if [[ "$(fdesetup isactive)" == true ]]; then
  echo "1/2 Turning FileVault off. Enter the Mac password, then the user name ($USER) and the password again."
  sudo fdesetup disable
fi
until fdesetup status | grep -q '^FileVault is Off'; do
  fdesetup status | grep -q 'Decryption in progress' || exit 1
  fdesetup status
  sleep 5
done

echo "2/2 Turning automatic login on. Enter the Mac password once more."
sudo sysadminctl -autologin set -userName "$USER" -password -

echo
fdesetup status
sysadminctl -autologin status
