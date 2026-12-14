#!/usr/bin/env bash
# Add spacesuit to the coding agents on this computer. It only adds; it never removes.
# Deprecated: use `spacesuit-mcp install`, or `python3 agy_mcp.py install` in a git checkout.
# All options go to the installer (src/spacesuit/installer.py). Run `./install.sh --help` for the list.
set -euo pipefail
if ! command -v python3 >/dev/null 2>&1; then
    echo "error: python3 is not installed. Install python3 (3.11 or later) and run this again." >&2
    exit 1
fi
exec python3 "$(dirname "$(readlink -f "$0")")/agy_mcp.py" install "$@"
