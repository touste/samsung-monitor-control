#!/usr/bin/env bash
# Install from a source checkout into ~/.local (or $PREFIX).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
APP_DIR="$PREFIX/share/samsung-monitor-control"
BIN_DIR="$PREFIX/bin"

if ! command -v python3 >/dev/null 2>&1; then
    echo "python3 is required." >&2
    exit 1
fi

echo "==> Installing into $APP_DIR"
install -d "$APP_DIR" "$BIN_DIR" \
    "$PREFIX/share/applications" \
    "$PREFIX/share/icons/hicolor/scalable/apps"

if ! python3 -m venv --system-site-packages "$APP_DIR/venv" >/dev/null 2>&1; then
    echo "Could not create a Python virtual environment." >&2
    echo "Install the venv package for your distribution, for example:" >&2
    echo "  Debian/Ubuntu: sudo apt install python3-venv" >&2
    echo "  Fedora:        sudo dnf install python3" >&2
    echo "  Arch:          sudo pacman -S python" >&2
    echo "  openSUSE:      sudo zypper install python3" >&2
    exit 1
fi

if ! "$APP_DIR/venv/bin/python" -c 'import PyQt6' >/dev/null 2>&1; then
    echo "==> Installing PyQt6"
    "$APP_DIR/venv/bin/pip" install --upgrade pip
    "$APP_DIR/venv/bin/pip" install 'PyQt6>=6.5'
fi

install -m 0644 "$HERE/samsung_monitor.py" "$APP_DIR/samsung_monitor.py"

cat >"$BIN_DIR/samsung-monitor-control" <<EOF
#!/bin/sh
exec "$APP_DIR/venv/bin/python" "$APP_DIR/samsung_monitor.py" "\$@"
EOF
chmod 0755 "$BIN_DIR/samsung-monitor-control"

sed "s|^Exec=.*|Exec=$BIN_DIR/samsung-monitor-control|" \
    "$HERE/packaging/samsung-monitor-control.desktop" \
    >"$PREFIX/share/applications/samsung-monitor-control.desktop"
chmod 0644 "$PREFIX/share/applications/samsung-monitor-control.desktop"

install -m 0644 "$HERE/assets/samsung-monitor-control.svg" \
    "$PREFIX/share/icons/hicolor/scalable/apps/samsung-monitor-control.svg"

command -v update-desktop-database >/dev/null 2>&1 && \
    update-desktop-database "$PREFIX/share/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && \
    gtk-update-icon-cache -f -t "$PREFIX/share/icons/hicolor" >/dev/null 2>&1 || true

echo
echo "Installed. Launch it from the application menu or run:"
echo "  $BIN_DIR/samsung-monitor-control"
echo

if [[ "${1:-}" == "--udev" ]]; then
    sudo "$HERE/packaging/install-udev.sh"
else
    echo "To grant access to the monitor, run once:"
    echo "  sudo $HERE/packaging/install-udev.sh"
    echo "(or re-run this installer with --udev)"
fi
