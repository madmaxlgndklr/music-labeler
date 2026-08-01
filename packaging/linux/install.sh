#!/usr/bin/env bash
# Music Labeler — Linux installer.
# Installs the cdtag CLI and GUI into a self-contained virtualenv under
# ~/.local (no root needed). Override the location with PREFIX=/usr/local etc.
set -euo pipefail

PREFIX="${PREFIX:-$HOME/.local}"
SHARE="$PREFIX/share/music-labeler"
BIN="$PREFIX/bin"
APPS="$PREFIX/share/applications"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

echo "Music Labeler installer"
echo "  source : $SRC_DIR"
echo "  target : $SHARE"
echo

command -v python3 >/dev/null 2>&1 || { echo "error: python3 is required." >&2; exit 1; }

mkdir -p "$SHARE" "$BIN" "$APPS"
cp "$SRC_DIR/cdtag.py" "$SRC_DIR/cdtag_gui.py" "$SHARE/"

echo "Creating virtualenv and installing dependencies..."
if ! python3 -m venv "$SHARE/venv" 2>/dev/null; then
  # Some distros ship venv without ensurepip; bootstrap pip by hand.
  python3 -m venv --without-pip "$SHARE/venv"
fi
if [ ! -x "$SHARE/venv/bin/pip" ]; then
  curl -fsSL https://bootstrap.pypa.io/get-pip.py | "$SHARE/venv/bin/python"
fi
"$SHARE/venv/bin/pip" install --quiet --upgrade mutagen musicbrainzngs

# --- launchers -------------------------------------------------------------
cat > "$BIN/cdtag" <<EOF
#!/usr/bin/env bash
exec "$SHARE/venv/bin/python" "$SHARE/cdtag.py" "\$@"
EOF
cat > "$BIN/cdtag-gui" <<EOF
#!/usr/bin/env bash
exec "$SHARE/venv/bin/python" "$SHARE/cdtag_gui.py" "\$@"
EOF
chmod +x "$BIN/cdtag" "$BIN/cdtag-gui"

# --- desktop entry (for the GUI) -------------------------------------------
cat > "$APPS/cdtag.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CD Tagger
Comment=Tag ripped CD tracks with metadata from MusicBrainz
Exec=$BIN/cdtag-gui
Terminal=false
Categories=AudioVideo;Audio;
EOF

echo
echo "Installed:"
echo "  $BIN/cdtag       (command line)"
echo "  $BIN/cdtag-gui   (graphical app)"
echo "  $APPS/cdtag.desktop"

# --- post-install checks ---------------------------------------------------
if ! "$SHARE/venv/bin/python" -c "import tkinter" >/dev/null 2>&1; then
  echo
  echo "NOTE: the graphical app needs Tk, which isn't installed for your Python."
  echo "      Install your distro's Tk package, then the GUI will work:"
  echo "        Debian/Ubuntu : sudo apt install python3-tk"
  echo "        Fedora        : sudo dnf install python3-tkinter"
  echo "        Arch          : sudo pacman -S tk"
fi
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo; echo "NOTE: $BIN is not on your PATH. Add this to ~/.bashrc:"
     echo "        export PATH=\"$BIN:\$PATH\"" ;;
esac
echo
echo "Done. Try:  cdtag --help    or launch 'CD Tagger' from your app menu."
