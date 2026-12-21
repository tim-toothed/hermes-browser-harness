#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "$0")/.." && pwd)
LINUX="$ROOT/linux"
RUNTIME_DST=/usr/local/libexec/hermes-browsered
install -d -m 0755 "$RUNTIME_DST" /etc/tmpfiles.d /etc/systemd/system
install -d -m 0700 /etc/hermes-browser
install -m 0755 "$LINUX/scripts/hermes-browser-idle-check" "$RUNTIME_DST/browser-idle-check"
install -m 0755 "$LINUX/scripts/browser-profile" "$RUNTIME_DST/browser-profile"
install -m 0644 "$ROOT/chrome_preferences.py" "$RUNTIME_DST/chrome_preferences.py"
install -m 0755 "$LINUX/scripts/browser-chrome-launch" "$RUNTIME_DST/browser-chrome-launch"
install -m 0755 "$LINUX/scripts/install-browser-extensions" "$RUNTIME_DST/install-browser-extensions"
install -m 0755 "$LINUX/scripts/browser-install-state" "$RUNTIME_DST/browser-install-state"
install -m 0644 "$LINUX/systemd/tmpfiles-hermes-browser.conf" /etc/tmpfiles.d/hermes-browser.conf
for unit in "$LINUX"/systemd/hermes-*.service "$LINUX"/systemd/hermes-*.timer "$LINUX"/systemd/hermes-browser.target; do
  install -m 0644 "$unit" "/etc/systemd/system/$(basename "$unit")"
done
python3 "$ROOT/installer/host_inventory.py" record "$1"
