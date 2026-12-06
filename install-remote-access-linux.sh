#!/usr/bin/env bash
# Node-local HTTPS and OTP Remote Access, owned by the Linux Browser Harness package.
set -euo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
python3 "$ROOT/web-domain/install.py" "$@"
python3 "$ROOT/remote-access/install.py" "$@"
