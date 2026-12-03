#!/usr/bin/env bash
# Install a prebuilt (PyInstaller) release tarball into ~/.local or $PREFIX.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${PREFIX:-$HOME/.local}"
APP_DIR="$PREFIX/share/samsung-monitor-control"
BIN_DIR="$PREFIX/bin"

if [[ ! -x "$HERE/app/samsung-monitor-control" ]]; then
    echo "This installer must be run from the extracted release tarball." >&2
    exit 1
fi

echo "==> Installing into $APP_DIR"
install -d "$APP_DIR" "$BIN_DIR" \
    "$PREFIX/share/applications" \
    "$PREFIX/share/icons/hicolor/scalable/apps"
cp -a "$HERE/app/." "$APP_DIR/"

cat >"$BIN_DIR/samsung-monitor-control" <<EOF
#!/bin/sh
exec "$APP_DIR/samsung-monitor-control" "\$@"
EOF
chmod 0755 "$BIN_DIR/samsung-monitor-control"

sed "s|^Exec=.*|Exec=$BIN_DIR/samsung-monitor-control|" \
    "$HERE/samsung-monitor-control.desktop" \
    >"$PREFIX/share/applications/samsung-monitor-control.desktop"
chmod 0644 "$PREFIX/share/applications/samsung-monitor-control.desktop"

install -m 0644 "$HERE/samsung-monitor-control.svg" \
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
    sudo "$HERE/install-udev.sh"
else
    echo "To grant access to the monitor, run once:"
    echo "  sudo $HERE/install-udev.sh"
    echo "(or re-run this installer with --udev)"
fi
