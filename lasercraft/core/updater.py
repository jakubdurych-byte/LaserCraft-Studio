"""In-app GitHub Releases update checker & Windows/Linux installer downloader."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass

from lasercraft import __version__

GITHUB_REPO = "jakubdurych-byte/LaserCraft-Studio"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    has_update: bool
    release_url: str
    notes: str
    asset_name: str | None = None
    asset_url: str | None = None


def parse_version(v: str) -> tuple[int, ...]:
    cleaned = v.strip().lstrip("vV")
    parts = []
    for seg in cleaned.split("."):
        num = "".join(ch for ch in seg if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def _pick_asset_for_platform(assets: list[dict]) -> tuple[str | None, str | None]:
    if sys.platform == "win32":
        for a in assets:
            name = str(a.get("name", ""))
            if name.lower().endswith(".exe") and "setup" in name.lower():
                return name, a.get("browser_download_url")
        for a in assets:
            name = str(a.get("name", ""))
            if name.lower().endswith(".zip") and "windows" in name.lower():
                return name, a.get("browser_download_url")
    elif sys.platform.startswith("linux"):
        for a in assets:
            name = str(a.get("name", ""))
            if name.lower().endswith(".tar.gz") and "linux" in name.lower():
                return name, a.get("browser_download_url")
    return None, None


def check_for_updates(timeout: float = 6.0) -> UpdateInfo:
    """Query GitHub Releases for a newer version. Safe to run in a background thread."""
    req = urllib.request.Request(
        LATEST_RELEASE_API,
        headers={"Accept": "application/vnd.github+json", "User-Agent": f"LaserCraftStudio/{__version__}"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    tag = str(data.get("tag_name", __version__))
    latest = tag.lstrip("vV")
    has_update = parse_version(latest) > parse_version(__version__)
    asset_name, asset_url = _pick_asset_for_platform(data.get("assets", []))
    return UpdateInfo(
        current_version=__version__,
        latest_version=latest,
        has_update=has_update,
        release_url=str(data.get("html_url", RELEASES_PAGE_URL)),
        notes=str(data.get("body", "")).strip(),
        asset_name=asset_name,
        asset_url=asset_url,
    )


def download_update_asset(url: str, filename: str, progress=None, token=None) -> str:
    """Download a release installer/archive to the OS temp directory."""
    dest = os.path.join(tempfile.gettempdir(), filename)
    req = urllib.request.Request(url, headers={"User-Agent": f"LaserCraftStudio/{__version__}"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
        total = int(resp.headers.get("Content-Length", "0") or 0)
        read_bytes = 0
        while True:
            if token is not None:
                token.check()
            chunk = resp.read(65536)
            if not chunk:
                break
            out.write(chunk)
            read_bytes += len(chunk)
            if progress and total > 0:
                progress(read_bytes / total, f"Downloading {filename} ({read_bytes // 1048576} / {max(1, total // 1048576)} MB)")
    return dest


def launch_installer(path: str) -> None:
    """Launch a downloaded Windows .exe installer in-place."""
    if sys.platform == "win32" and path.lower().endswith(".exe"):
        os.startfile(path)  # type: ignore[attr-defined]
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
