#!/usr/bin/env bash
# Install the DDC/CI udev rule and grant the calling user access to the I2C
# buses.  Run once with sudo.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="${SUDO_USER:-${USER:-}}"

if [[ $EUID -ne 0 ]]; then
    echo "This script needs root. Run:"
    echo "  sudo $HERE/install-udev.sh"
    exit 1
fi

RULE=""
for candidate in \
    "$HERE/99-samsung-monitor-i2c.rules" \
    "$HERE/packaging/99-samsung-monitor-i2c.rules" \
    "$HERE/../packaging/99-samsung-monitor-i2c.rules"; do
    if [[ -f "$candidate" ]]; then
        RULE="$candidate"
        break
    fi
done
if [[ -z "$RULE" ]]; then
    echo "Could not find 99-samsung-monitor-i2c.rules next to this script." >&2
    exit 1
fi

if command -v groupadd >/dev/null 2>&1; then
    groupadd -f i2c 2>/dev/null || true
fi

if command -v modprobe >/dev/null 2>&1; then
    modprobe i2c-dev 2>/dev/null || true
fi
if [[ -d /etc/modules-load.d ]]; then
    echo i2c-dev >/etc/modules-load.d/i2c-dev.conf
fi

install -m 0644 "$RULE" /etc/udev/rules.d/99-samsung-monitor-i2c.rules

if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules || true
    udevadm trigger --subsystem-match=i2c-dev || true
fi

# uaccess normally covers the active desktop user.  Add an explicit ACL for
# the user who invoked sudo so it also works before the next login.
if [[ -n "$USER_NAME" && "$USER_NAME" != "root" ]]; then
    if command -v usermod >/dev/null 2>&1; then
        usermod -aG i2c "$USER_NAME" 2>/dev/null || true
    fi
    if command -v setfacl >/dev/null 2>&1; then
        for device in /dev/i2c-*; do
            [[ -e "$device" ]] || continue
            setfacl -m "u:${USER_NAME}:rw" "$device" 2>/dev/null || true
        done
    fi
fi

echo
echo "DDC/CI access rule installed."
echo "If the app still cannot open /dev/i2c-*, log out and back in once."
