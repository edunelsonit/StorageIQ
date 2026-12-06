#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APPDIR="$ROOT/packaging/AppDir"
ARCH="$(uname -m)"
OUTPUT="$ROOT/dist/StorageIQ-$ARCH.AppImage"

if ! command -v appimagetool >/dev/null 2>&1; then
    echo "appimagetool is required to build the AppImage." >&2
    exit 1
fi

cd "$ROOT"
python -m pip install -e ".[packaging]"
python -m PyInstaller --noconfirm --clean --windowed --name StorageIQ \
    packaging/launcher.py

rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/storageiq" "$APPDIR/usr/bin" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp -a "$ROOT/dist/StorageIQ/." "$APPDIR/usr/lib/storageiq/"
cp "$ROOT/packaging/storageiq.svg" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps/storageiq.svg"
python - "$APPDIR/storageiq.png" <<'PY'
import sys

from PIL import Image, ImageDraw

image = Image.new("RGBA", (256, 256), (24, 50, 75, 255))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((20, 34, 236, 222), radius=28, fill="#18324b")
draw.rectangle((44, 76, 212, 168), fill="#4e79a7")
draw.rectangle((44, 168, 212, 194), fill="#59a14f")
draw.line((73, 105, 141, 105), fill="white", width=12)
draw.line((73, 131, 116, 131), fill="white", width=12)
draw.ellipse((183, 174, 197, 188), fill="white")
image.save(sys.argv[1])
PY
cp "$APPDIR/storageiq.png" \
    "$APPDIR/usr/share/icons/hicolor/256x256/apps/storageiq.png"
cp "$APPDIR/storageiq.png" "$APPDIR/.DirIcon"
ln -sfn ../lib/storageiq/StorageIQ "$APPDIR/usr/bin/StorageIQ"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/storageiq/StorageIQ" "$@"
EOF
chmod +x "$APPDIR/AppRun"
cat > "$APPDIR/usr/share/applications/storageiq.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=StorageIQ
Comment=Storage analysis and duplicate review
Exec=AppRun
Icon=storageiq
Categories=Utility;System;
Terminal=false
EOF
mkdir -p "$ROOT/dist"
appimagetool "$APPDIR" "$OUTPUT"
echo "Created $OUTPUT"
