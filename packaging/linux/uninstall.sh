#!/usr/bin/env bash
# Music Labeler — Linux uninstaller. Reverses install.sh.
set -euo pipefail
PREFIX="${PREFIX:-$HOME/.local}"
rm -rf "$PREFIX/share/music-labeler"
rm -f  "$PREFIX/bin/cdtag" "$PREFIX/bin/cdtag-gui"
rm -f  "$PREFIX/share/applications/cdtag.desktop"
echo "Music Labeler uninstalled from $PREFIX."
