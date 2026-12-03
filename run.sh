#!/usr/bin/env bash
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ! python3 -c 'import PyQt6' >/dev/null 2>&1; then
    echo "PyQt6 is missing. Install it with: sudo apt install python3-pyqt6"
    exit 1
fi
cd "$HERE"
exec python3 samsung_monitor.py "$@"
