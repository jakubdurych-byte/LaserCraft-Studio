"""Cross-platform resource & bundle path helpers (works from source and PyInstaller bundles)."""

from __future__ import annotations

import os
import sys


def is_frozen() -> bool:
    """Return True when running inside a PyInstaller standalone executable."""
    return bool(getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"))


def bundle_root() -> str:
    """Root directory containing bundled application assets."""
    if is_frozen():
        return str(sys._MEIPASS)  # type: ignore[attr-defined]
    # lasercraft/core/paths.py -> project root
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resource_path(*parts: str) -> str:
    """Resolve a path relative to the application root (source or PyInstaller bundle)."""
    return os.path.join(bundle_root(), *parts)


def user_config_dir() -> str:
    """Cross-platform user configuration directory for preferences, themes & layouts."""
    override = os.environ.get("LASERCRAFT_CONFIG_DIR")
    if override:
        base = os.path.expanduser(override)
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
        base = os.path.join(appdata, "LaserCraftStudio")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support/LaserCraftStudio")
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        base = os.path.join(xdg, "lasercraft-studio")
    os.makedirs(base, exist_ok=True)
    return base


def user_themes_dir() -> str:
    """Directory storing user-created and imported custom themes."""
    d = os.path.join(user_config_dir(), "themes")
    os.makedirs(d, exist_ok=True)
    return d


def app_icon_path() -> str | None:
    """Return the best available application icon for the current platform."""
    candidates = (
        ("assets", "icon.ico"),
        ("assets", "icon.svg"),
        ("assets", "icon.png"),
    ) if sys.platform == "win32" else (
        ("assets", "icon.svg"),
        ("assets", "icon.png"),
        ("assets", "icon.ico"),
    )
    for parts in candidates:
        p = resource_path(*parts)
        if os.path.isfile(p):
            return p
    return None
