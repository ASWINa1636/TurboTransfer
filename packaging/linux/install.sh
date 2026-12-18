#!/usr/bin/env sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PREFIX=${1:-"${HOME}/.local"}

mkdir -p "$PREFIX/bin" "$PREFIX/lib/turbotransfer" "$PREFIX/share/applications" "$PREFIX/share/licenses/turbotransfer"
cp -f "$SCRIPT_DIR/bin/turbotransfer" "$PREFIX/bin/turbotransfer"
chmod 755 "$PREFIX/bin/turbotransfer"

rm -rf "$PREFIX/lib/turbotransfer"
mkdir -p "$PREFIX/lib/turbotransfer"
cp -R "$SCRIPT_DIR/lib/turbotransfer/." "$PREFIX/lib/turbotransfer/"

cp -f "$SCRIPT_DIR/share/applications/turbotransfer.desktop" "$PREFIX/share/applications/turbotransfer.desktop"
cp -R "$SCRIPT_DIR/share/icons" "$PREFIX/share/"
cp -R "$SCRIPT_DIR/share/licenses/turbotransfer/." "$PREFIX/share/licenses/turbotransfer/"

if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$PREFIX/share/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$PREFIX/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "Installed TurboTransfer to $PREFIX"
