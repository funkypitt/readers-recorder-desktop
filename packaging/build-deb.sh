#!/bin/bash
# Builds readers-recorder_<version>_amd64.deb next to this script: the app with everything it
# needs (PyInstaller's folder) under /opt/readers-recorder. Needs dpkg-deb, fakeroot, and a Python
# with the app's requirements and pyinstaller (the one on the PATH, or PYTHON=…).
# The folder is built on the oldest Ubuntu still supported so that the package installs on it
# and on everything newer.
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"; SRC="$HERE/.."
cd "$SRC"
[ -d "dist/readers-recorder" ] && [ -z "$REBUILD" ] || "$HERE/build-app.sh" readers-recorder
VERSION=$(grep -oE '^VERSION = "[^"]+"' "$SRC/readers_recorder.py" | cut -d'"' -f2)
ROOT="$HERE/deb-root"; rm -rf "$ROOT"
mkdir -p "$ROOT/opt"
cp -a "$SRC/dist/readers-recorder" "$ROOT/opt/readers-recorder"
install -Dm755 /dev/stdin "$ROOT/usr/bin/readers-recorder" <<'SH'
#!/bin/sh
# On a Wayland desktop the app is a Wayland window (sharp on a scaled screen), else an X11 one.
if [ -n "$WAYLAND_DISPLAY" ] && [ -z "$QT_QPA_PLATFORM" ]; then
    export QT_QPA_PLATFORM="wayland;xcb"
fi
exec /opt/readers-recorder/readers-recorder "$@"
SH
install -Dm644 "$HERE/readers-recorder.desktop" "$ROOT/usr/share/applications/readers-recorder.desktop"
install -Dm644 "$HERE/readers-recorder.svg" "$ROOT/usr/share/icons/hicolor/scalable/apps/readers-recorder.svg"
install -Dm644 "$SRC/LICENSE" "$ROOT/usr/share/doc/readers-recorder/copyright"
SIZE=$(du -sk "$ROOT" | cut -f1)
GLIBC=$(ldd --version | head -1 | grep -oE '[0-9]+\.[0-9]+$')        # what it was built against is the least it runs on
mkdir -p "$ROOT/DEBIAN"
cat > "$ROOT/DEBIAN/control" <<CTRL
Package: readers-recorder
Version: $VERSION
Section: sound
Priority: optional
Architecture: amd64
Installed-Size: $SIZE
Depends: libc6 (>= $GLIBC), libgl1, libegl1, libfontconfig1, libdbus-1-3, libxkbcommon-x11-0, libxcb-xinerama0, libxcb-cursor0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-render-util0, libxcb-shape0, libpulse0
Maintainer: funkypitt <pierregallaz@gmail.com>
Homepage: https://github.com/funkypitt/readers-recorder-desktop
Description: Record, and have what was said transcribed with care, on this computer
 Records from the microphone, brings in sound files, and transcribes them
 with Whisper large-v3 on this computer: the language is found by listening,
 the text comes in paragraphs, nothing is sent anywhere. The model (3.1 GB,
 or 1.6 GB for the quicker one) is fetched once, when you ask for the first
 transcription. With an NVIDIA graphics card transcribing is ten to thirty
 times faster.
 .
 The recordings are plain files in a folder, shared with the Reader's
 Recorder Android app over your own WebDAV folder (kDrive, Nextcloud...).
 Black and white or colour themes, no account with the app.
CTRL
fakeroot dpkg-deb -Zxz --build "$ROOT" "$HERE/readers-recorder_${VERSION}_amd64.deb"
rm -rf "$ROOT"
echo "built $HERE/readers-recorder_${VERSION}_amd64.deb"
