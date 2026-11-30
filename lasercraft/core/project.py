"""Native .lcproj project format (ZIP archive) with autosave and crash recovery."""

from __future__ import annotations

import hashlib
import io
import json
import numbers
import os
import tempfile
import time
import zipfile
from typing import Any

import numpy as np
from PIL import Image

from .document import AdjustmentEntry, Document, GroupLayer, Guide, Layer, RasterLayer, VectorLayer, new_id
from .paths import user_config_dir
from lasercraft.vector.model import shape_from_dict, shape_to_dict

PROJECT_VERSION = 2


def _json_safe(value: Any) -> Any:
    """Recursively coerce numpy scalars, Pillow IFDRational, tuples & sets into JSON-safe values."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        return float(value)
    if isinstance(value, numbers.Real):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    return str(value)


def _safe_slug(text: str, max_len: int = 40) -> str:
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in text)[:max_len] or "item"


def _encode_png(arr: np.ndarray, mode: str) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr, mode=mode).save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def _decode_png(data: bytes, mode: str) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as im:
        return np.array(im.convert(mode), dtype=np.uint8)


def _layer_to_dict(layer: Layer, zf: zipfile.ZipFile, counter: list[int]) -> dict[str, Any]:
    idx = counter[0]
    counter[0] += 1
    safe_id = _safe_slug(layer.id or new_id(), 32)
    base: dict[str, Any] = {
        "id": layer.id or new_id(),
        "kind": layer.kind,
        "name": layer.name,
        "visible": layer.visible,
        "locked": layer.locked,
        "opacity": float(layer.opacity),
        "blend_mode": layer.blend_mode,
        "meta": _json_safe(layer.meta),
    }
    if isinstance(layer, RasterLayer):
        img_ref = f"layers/{idx:04d}_{safe_id}.png"
        zf.writestr(img_ref, _encode_png(layer.image, "RGBA"))
        base["x"] = int(layer.x)
        base["y"] = int(layer.y)
        base["image"] = img_ref
        base["adjustments"] = [
            {"id": a.id or new_id(), "kind": a.kind, "params": _json_safe(a.params), "enabled": bool(a.enabled)}
            for a in layer.adjustments
        ]
        if layer.mask is not None:
            mask_ref = f"layers/{idx:04d}_{safe_id}_mask.png"
            m2d = layer.mask[:, :, 0] if layer.mask.ndim == 3 else layer.mask
            zf.writestr(mask_ref, _encode_png(m2d, "L"))
            base["mask"] = mask_ref
    elif isinstance(layer, VectorLayer):
        base["shapes"] = [_json_safe(shape_to_dict(s)) for s in layer.shapes]
    elif isinstance(layer, GroupLayer):
        base["expanded"] = bool(layer.expanded)
        base["children"] = [_layer_to_dict(c, zf, counter) for c in layer.children]
    return base


def _layer_from_dict(d: dict[str, Any], zf: zipfile.ZipFile) -> Layer:
    kind = d.get("kind", "raster")
    common = dict(
        id=str(d.get("id") or "") or new_id(),
        name=str(d.get("name", "Layer")),
        visible=bool(d.get("visible", True)),
        locked=bool(d.get("locked", False)),
        opacity=max(0.0, min(1.0, float(d.get("opacity", 1.0)))),
        blend_mode=str(d.get("blend_mode", "normal")),
        meta=dict(d.get("meta", {})),
    )
    if kind == "raster":
        img = _decode_png(zf.read(d["image"]), "RGBA")
        mask = _decode_png(zf.read(d["mask"]), "L") if d.get("mask") and d["mask"] in zf.namelist() else None
        adjs = [
            AdjustmentEntry(
                kind=str(a["kind"]),
                params=dict(a.get("params", {})),
                enabled=bool(a.get("enabled", True)),
                id=str(a.get("id") or "") or new_id(),
            )
            for a in d.get("adjustments", [])
        ]
        return RasterLayer(
            **common,
            image=img,
            x=int(d.get("x", 0)),
            y=int(d.get("y", 0)),
            adjustments=adjs,
            mask=mask,
        )
    if kind == "vector":
        shapes = [shape_from_dict(s) for s in d.get("shapes", [])]
        return VectorLayer(**common, shapes=shapes)
    if kind == "group":
        children = [_layer_from_dict(c, zf) for c in d.get("children", [])]
        return GroupLayer(**common, expanded=bool(d.get("expanded", True)), children=children)
    raise ValueError(f"Unknown layer kind: {kind}")


def save_project(doc: Document, path: str, include_thumbnail: bool = True) -> None:
    """Save ``doc`` atomically to ``path`` (.lcproj ZIP archive)."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".lcproj_", suffix=".tmp", dir=parent)
    os.close(fd)
    try:
        counter = [0]
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            manifest: dict[str, Any] = {
                "version": PROJECT_VERSION,
                "name": doc.name,
                "width": int(doc.width),
                "height": int(doc.height),
                "dpi": float(doc.dpi),
                "active_id": doc.active_id,
                "background": list(doc.background) if doc.background is not None else None,
                "guides": [{"orientation": g.orientation, "position": float(g.position)} for g in doc.guides],
                "source_path": doc.source_path,
                "settings": _json_safe(doc.settings),
                "active_mode": str(getattr(doc, "active_mode", "raster") or "raster"),
                "motion_data": _json_safe(getattr(doc, "motion_data", {}) or {}),
                "video_data": _json_safe(getattr(doc, "video_data", {}) or {}),
                "saved_at": time.time(),
                "layers": [_layer_to_dict(layer, zf, counter) for layer in doc.layers],
            }
            if doc.selection is not None:
                zf.writestr("selection.png", _encode_png(doc.selection, "L"))
                manifest["selection"] = "selection.png"
            # Preserve binary metadata blobs (exif, icc_profile) with safe archive keys
            meta_index: dict[str, Any] = {}
            for m_idx, (k, v) in enumerate(doc.metadata.items()):
                if isinstance(v, (bytes, bytearray)):
                    ref = f"meta/{m_idx:03d}_{_safe_slug(str(k), 32)}.bin"
                    zf.writestr(ref, bytes(v))
                    meta_index[str(k)] = {"bin": ref}
                else:
                    meta_index[str(k)] = _json_safe(v)
            manifest["metadata"] = meta_index
            zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
            if include_thumbnail:
                try:
                    comp = doc.composite(scale=min(1.0, 256.0 / max(doc.width, doc.height, 1)))
                    zf.writestr("thumbnail.png", _encode_png(comp, "RGBA"))
                except Exception:
                    pass
        try:
            with open(tmp_path, "rb+") as fh:
                os.fsync(fh.fileno())
        except OSError:
            pass
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def load_project(path: str) -> Document:
    """Load a ``.lcproj`` project archive into a :class:`Document`."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"Project file not found: {path}")
    with zipfile.ZipFile(path, "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        ver = int(manifest.get("version", 1))
        if ver > PROJECT_VERSION:
            raise ValueError(f"Project file requires newer LaserCraft Studio format v{ver} (supported: v{PROJECT_VERSION}).")
        doc = Document(
            width=max(1, int(manifest["width"])),
            height=max(1, int(manifest["height"])),
            name=str(manifest.get("name", os.path.splitext(os.path.basename(path))[0])),
        )
        doc.dpi = max(1.0, float(manifest.get("dpi", 96.0)))
        bg = manifest.get("background")
        if isinstance(bg, (list, tuple)) and len(bg) in (3, 4):
            vals = [max(0, min(255, int(c))) for c in bg]
            if len(vals) == 3:
                vals.append(255)
            doc.background = (vals[0], vals[1], vals[2], vals[3])
        else:
            doc.background = None
        doc.guides = [Guide(str(g["orientation"]), float(g["position"])) for g in manifest.get("guides", [])]
        doc.source_path = manifest.get("source_path")
        doc.settings = dict(manifest.get("settings", {}))
        doc.active_mode = str(manifest.get("active_mode", "raster") or "raster")
        doc.motion_data = dict(manifest.get("motion_data", {})) if isinstance(manifest.get("motion_data"), dict) else {}
        doc.video_data = dict(manifest.get("video_data", {})) if isinstance(manifest.get("video_data"), dict) else {}
        doc.layers = [_layer_from_dict(ld, zf) for ld in manifest.get("layers", [])]
        doc.active_id = manifest.get("active_id")
        if doc.active_id and doc.get(doc.active_id) is None:
            doc.active_id = doc.layers[-1].id if doc.layers else None
        if manifest.get("selection") and manifest["selection"] in zf.namelist():
            sel = _decode_png(zf.read(manifest["selection"]), "L")
            if sel.shape == (doc.height, doc.width):
                doc.selection = sel
        for k, v in manifest.get("metadata", {}).items():
            if isinstance(v, dict) and "bin" in v and v["bin"] in zf.namelist():
                doc.metadata[k] = zf.read(v["bin"])
            else:
                doc.metadata[k] = v
        doc.project_path = path
        return doc


# ----------------------------------------------------------------------------
# Autosave & Crash Recovery
# ----------------------------------------------------------------------------
def autosave_dir() -> str:
    path = os.path.join(user_config_dir(), "autosave")
    os.makedirs(path, exist_ok=True)
    return path


def autosave_path_for(doc_key: str) -> str:
    slug = _safe_slug(doc_key, 48)
    digest = hashlib.sha256(doc_key.encode("utf-8", errors="replace")).hexdigest()[:10]
    return os.path.join(autosave_dir(), f"{slug}_{digest}.lcproj")


def write_autosave(doc: Document, doc_key: str) -> str:
    path = autosave_path_for(doc_key)
    save_project(doc, path, include_thumbnail=False)
    return path


def clear_autosave(doc_key: str) -> None:
    path = autosave_path_for(doc_key)
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def list_recovery_files() -> list[str]:
    d = autosave_dir()
    if not os.path.isdir(d):
        return []
    files = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".lcproj")]
    files.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return files
