#!/usr/bin/env bash
set -e

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ICON_SVG="$APP_DIR/assets/icon.svg"
ICON_PNG="$APP_DIR/assets/icon.png"

# Render 256x256 PNG icon using PyQt6 QSvgRenderer
QT_QPA_PLATFORM=offscreen "$APP_DIR/.venv/bin/python" -c "
from PyQt6.QtWidgets import QApplication
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtSvg import QSvgRenderer

app = QApplication([])
renderer = QSvgRenderer('$ICON_SVG')
img = QImage(256, 256, QImage.Format.Format_RGBA8888)
img.fill(Qt.GlobalColor.transparent)
p = QPainter(img)
renderer.render(p, QRectF(0, 0, 256, 256))
p.end()
img.save('$ICON_PNG')
"

# Install icons into user XDG icon directories
mkdir -p "$HOME/.local/share/icons/hicolor/scalable/apps"
mkdir -p "$HOME/.local/share/icons/hicolor/256x256/apps"
cp "$ICON_SVG" "$HOME/.local/share/icons/hicolor/scalable/apps/lasercraft-studio.svg"
cp "$ICON_PNG" "$HOME/.local/share/icons/hicolor/256x256/apps/lasercraft-studio.png"

# Create .desktop file content
DESKTOP_FILE="$HOME/.local/share/applications/lasercraft-studio.desktop"
mkdir -p "$HOME/.local/share/applications"

cat > "$DESKTOP_FILE" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=LaserCraft Studio
GenericName=Image Converter & Laser SVG Editor
Comment=Studio AI Background Remover, Cutout, Super-Resolution & Laser SVG Vectorizer
Exec=$APP_DIR/run.sh %f
Path=$APP_DIR
Icon=$ICON_PNG
Terminal=false
Categories=Graphics;2DGraphics;VectorGraphics;RasterGraphics;Photography;
MimeType=image/png;image/jpeg;image/webp;image/svg+xml;image/bmp;image/tiff;image/x-icon;
StartupNotify=true
StartupWMClass=lasercraft-studio
Keywords=converter;svg;laser;background;remover;vector;cutout;upscale;png;jpg;
EOF

chmod +x "$DESKTOP_FILE"

# Also copy to ~/Desktop if present
if [ -d "$HOME/Desktop" ]; then
    cp "$DESKTOP_FILE" "$HOME/Desktop/LaserCraft Studio.desktop"
    chmod +x "$HOME/Desktop/LaserCraft Studio.desktop"
fi

# Symlink into ~/.local/bin/lasercraft
mkdir -p "$HOME/.local/bin"
ln -sf "$APP_DIR/run.sh" "$HOME/.local/bin/lasercraft"

# Refresh desktop database if available
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "LaserCraft Studio installed as a native desktop application!"
