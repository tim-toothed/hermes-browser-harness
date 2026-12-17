#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y xvfb curl ca-certificates
if ! command -v google-chrome-stable >/dev/null; then
  chrome_deb=$(mktemp --suffix=.deb)
  trap 'rm -f "$chrome_deb"' EXIT
  curl -fsSL https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o "$chrome_deb"
  printf '%s  %s\n' 'eba0cc859cf5a41516fc74caffcfda5630da3a44cb89742500fd172424685fb2' "$chrome_deb" | sha256sum -c - || { echo 'Chrome package changed. Install Chrome from Google and rerun setup.' >&2; exit 1; }
  apt-get install -y "$chrome_deb"
  rm -f "$chrome_deb"
  trap - EXIT
fi
