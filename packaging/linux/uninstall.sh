#!/usr/bin/env sh
set -eu

PREFIX=${1:-"${HOME}/.local"}

rm -f \
    "$PREFIX/bin/turbotransfer" \
    "$PREFIX/share/applications/turbotransfer.desktop" \
    "$PREFIX/share/icons/hicolor/scalable/apps/turbotransfer.svg" \
    "$PREFIX/share/icons/hicolor/48x48/apps/turbotransfer.png" \
    "$PREFIX/share/icons/hicolor/128x128/apps/turbotransfer.png" \
    "$PREFIX/share/icons/hicolor/256x256/apps/turbotransfer.png"
rm -rf \
    "$PREFIX/lib/turbotransfer" \
    "$PREFIX/share/licenses/turbotransfer"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$PREFIX/share/applications" >/dev/null 2>&1 || true
fi

echo "Removed TurboTransfer from $PREFIX"
