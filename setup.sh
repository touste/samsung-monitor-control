#!/usr/bin/env bash
# Backwards-compatible helper: install the DDC/CI udev rule.
# Run with sudo.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$HERE/packaging/install-udev.sh" "$@"
