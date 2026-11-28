"""In-app GitHub Releases update checker & Windows/Linux installer downloader."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request
from dataclasses import dataclass

from lasercraft import __version__

GITHUB_REPO = "jakubdurych-byte/LaserCraft-Studio"
LATEST_RELEASE_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
_ALLOWED_DOWNLOAD_HOSTS = ("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com")
_SEMVER_RE = re.compile(r"^[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:[-.](.+))?$")


@dataclass(frozen=True)
class UpdateInfo:
    current_version: str
    latest_version: str
    has_update: bool
    release_url: str
    notes: str
    asset_name: str | None = None
    asset_url: str | None = None


def parse_version(v: str) -> tuple[int, int, int]:
    """Parse major.minor.patch integers (ignoring prerelease suffix)."""
    m = _SEMVER_RE.match(v.strip())
    if m:
        return (int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0))
    return (0, 0, 0)


def is_newer_version(latest: str, current: str) -> bool:
    """Semver comparison where stable releases beat prereleases of the same version."""
    m_lat = _SEMVER_RE.match(latest.strip())
    m_cur = _SEMVER_RE.match(current.strip())
    v_lat = parse_version(latest)
    v_cur = parse_version(current)
    if v_lat != v_cur:
        return v_lat > v_cur
    pre_lat = (m_lat.group(4) or "").strip() if m_lat else ""
    pre_cur = (m_cur.group(4) or "").strip() if m_cur else ""
    # Stable (no prerelease) beats prerelease of identical core version
    if not pre_lat and pre_cur:
        return True
    if pre_lat and not pre_cur:
        return False
    return pre_lat > pre_cur


def _pick_asset_for_platform(assets: list[dict]) -> tuple[str | None, str | None]:
    if not isinstance(assets, list):
        return None, None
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

    tag = str(data.get("tag_name") or __version__)
    latest = tag.lstrip("vV")
    has_update = is_newer_version(latest, __version__)
    asset_name, asset_url = _pick_asset_for_platform(data.get("assets") or [])
    return UpdateInfo(
        current_version=__version__,
        latest_version=latest,
        has_update=has_update,
        release_url=str(data.get("html_url") or RELEASES_PAGE_URL),
        notes=str(data.get("body") or "").strip(),
        asset_name=asset_name,
        asset_url=asset_url,
    )


def download_update_asset(url: str, filename: str, progress=None, token=None) -> str:
    """Download a release installer/archive atomically into an isolated temp directory."""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not any(host == h or host.endswith("." + h) for h in _ALLOWED_DOWNLOAD_HOSTS):
        raise ValueError(f"Refusing to download update from untrusted URL: {url}")

    safe_name = os.path.basename(filename).strip()
    if not safe_name or safe_name in (".", ".."):
        raise ValueError("Invalid update asset filename.")

    upd_dir = tempfile.mkdtemp(prefix="lasercraft_update_")
    dest = os.path.join(upd_dir, safe_name)
    part = dest + ".part"
    req = urllib.request.Request(url, headers={"User-Agent": f"LaserCraftStudio/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as out:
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
                    progress(read_bytes / total, f"Downloading {safe_name} ({read_bytes // 1048576} / {max(1, total // 1048576)} MB)")
        if total > 0 and read_bytes != total:
            raise IOError(f"Incomplete download ({read_bytes} of {total} bytes received).")
        os.replace(part, dest)
        return dest
    except BaseException:
        for p in (part, dest):
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        raise


def launch_installer(path: str) -> None:
    """Launch a downloaded Windows .exe installer or reveal archive across platforms."""
    if sys.platform == "win32":
        if path.lower().endswith(".exe"):
            os.startfile(path)  # type: ignore[attr-defined]
        else:
            os.startfile(os.path.dirname(path))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", os.path.dirname(path)])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
