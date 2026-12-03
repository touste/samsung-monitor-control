#!/bin/sh
set -e

# The i2c group is used as a fallback when logind's uaccess ACL is unavailable.
if command -v groupadd >/dev/null 2>&1; then
    groupadd -f i2c 2>/dev/null || true
fi

if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
    udevadm trigger --subsystem-match=i2c-dev >/dev/null 2>&1 || true
fi

exit 0
