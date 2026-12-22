#!/usr/bin/env bash
set -euo pipefail

# Питание и экран блокировки — отдельно от defaults.sh, потому что здесь не
# `defaults write`, а pmset (просит sudo) и sysadminctl (просит пароль
# пользователя). Скрипт интерактивный, поэтому у него свой флаг install.sh --power.

# Mac mini всегда от сети, батареи нет, но -a покрывает все источники питания.
# displaysleep — когда гаснет экран, sleep — когда засыпает сама система.
# sleep 0: the system never sleeps, so the Remote Control server
# (claude/dev.mburtsev.claude-remote-control.plist) stays reachable from the phone.
# autorestart 1: after a power loss the Mac boots by itself; autologin.sh lets it log in alone too.
sudo pmset -a displaysleep 30 sleep 0 autorestart 1

# No unattended macOS update installs: an update reboots the machine in the middle of night work.
# Updates still download; install them from System Settings when it suits.
sudo defaults write /Library/Preferences/com.apple.SoftwareUpdate AutomaticallyInstallMacOSUpdates -bool false

# The screen locks five minutes after it goes dark. `defaults write com.apple.screensaver
# askForPassword` has been ignored since Ventura; only sysadminctl sets this (the same switch as
# System Settings -> Lock Screen -> "Require password after screen saver begins").
# Do not turn it off on a Mac with automatic login (autologin.sh): there it is the only password left.
# `-password -` makes sysadminctl ask for the password in the terminal.
sysadminctl -screenLock 300 -password -

echo
echo "Готово. Текущие значения:"
pmset -g custom | grep -E '(displaysleep|[^y]sleep|autorestart)'
sysadminctl -screenLock status
