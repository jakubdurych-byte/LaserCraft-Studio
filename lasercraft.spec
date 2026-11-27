# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for building standalone LaserCraft Studio (Windows & Linux)."""

import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

block_cipher = None
ROOT = os.path.abspath(SPECPATH)

datas = [
    (os.path.join(ROOT, "assets", "icon.svg"), "assets"),
    (os.path.join(ROOT, "assets", "icon.png"), "assets"),
]
ico_path = os.path.join(ROOT, "assets", "icon.ico")
if os.path.isfile(ico_path):
    datas.append((ico_path, "assets"))

binaries = []
hiddenimports = [
    "PIL._avif",
    "PIL.ImageCms",
    "scipy.interpolate",
    "scipy.ndimage",
    "skimage.morphology",
    "vtracer",
    "onnxruntime",
    "rawpy",
]

# Collect optional packages cleanly if installed
for pkg in ("vtracer", "onnxruntime", "rawpy", "pymatting"):
    try:
        datas += collect_data_files(pkg)
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

hiddenimports += collect_submodules("lasercraft")

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "matplotlib",
        "IPython",
        "pytest",
        "pytestqt",
        "converter_app",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="LaserCraftStudio",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # GUI app: no console window on Windows
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=ico_path if sys.platform == "win32" and os.path.isfile(ico_path) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="LaserCraftStudio",
)
