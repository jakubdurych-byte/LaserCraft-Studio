#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

PYTHON="${ROOT}/.venv/bin/python"
if [ ! -x "$PYTHON" ]; then
    python3 -m venv .venv
    "$PYTHON" -m pip install --upgrade pip
    "$PYTHON" -m pip install -r requirements.txt pyinstaller
fi

"$PYTHON" -m PyInstaller --noconfirm --clean lasercraft.spec

APP_VER="$("$PYTHON" -c "import lasercraft; print(lasercraft.__version__)")"
echo "Standalone Linux build created at: ${ROOT}/dist/LaserCraftStudio/LaserCraftStudio"
tar -C dist -czf "dist/LaserCraftStudio-${APP_VER}-linux-x86_64.tar.gz" LaserCraftStudio
echo "Packaged archive: ${ROOT}/dist/LaserCraftStudio-${APP_VER}-linux-x86_64.tar.gz"
