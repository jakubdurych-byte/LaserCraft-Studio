"""Native .lcproj project format (ZIP archive) with autosave and crash recovery."""

from __future__ import annotations

import io
import json
import os
import time
import zipfile
from typing import Any

import numpy as np
from PIL import Image
from PyQt6.QtCore import QStandardPaths

from .document import AdjustmentEntry, Document, GroupLayer, Guide, Layer, RasterLayer, VectorLayer
from lasercraft.vector.model import shape_from_dict, shape_to_dict

PROJECT_VERSION = 1


def _encode_png(arr: np.ndarray, mode: str) -> bytes:
    buf = io.BytesIO()
    Image.fromarray(arr, mode=mode).save(buf, format="PNG", compress_level=3)
    return buf.getvalue()


def _decode_png(data: bytes, mode: str) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as im:
        return np.array(im.convert(mode), dtype=np.uint8)


def _layer_to_dict(layer: Layer, zf: zipfile.ZipFile) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": layer.id,
        "kind": layer.kind,
        "name": layer.name,
        "visible": layer.visible,
        "locked": layer.locked,
        "opacity": layer.opacity,
        "blend_mode": layer.blend_mode,
        "meta": layer.meta,
    }
    if isinstance(layer, RasterLayer):
        img_ref = f"layers/{layer.id}.png"
        zf.writestr(img_ref, _encode_png(layer.image, "RGBA"))
        base["x"] = layer.x
        base["y"] = layer.y
        base["image"] = img_ref
        base["adjustments"] = [
            {"id": a.id, "kind": a.kind, "params": a.params, "enabled": a.enabled}
            for a in layer.adjustments
        ]
        if layer.mask is not None:
            mask_ref = f"layers/{layer.id}_mask.png"
            zf.writestr(mask_ref, _encode_png(layer.mask, "L"))
            base["mask"] = mask_ref
    elif isinstance(layer, VectorLayer):
        base["shapes"] = [shape_to_dict(s) for s in layer.shapes]
    elif isinstance(layer, GroupLayer):
        base["expanded"] = layer.expanded
        base["children"] = [_layer_to_dict(c, zf) for c in layer.children]
    return base


def _layer_from_dict(d: dict[str, Any], zf: zipfile.ZipFile) -> Layer:
    kind = d.get("kind", "raster")
    common = dict(
        id=d.get("id", ""),
        name=d.get("name", "Layer"),
        visible=bool(d.get("visible", True)),
        locked=bool(d.get("locked", False)),
        opacity=float(d.get("opacity", 1.0)),
        blend_mode=str(d.get("blend_mode", "normal")),
        meta=dict(d.get("meta", {})),
    )
    if kind == "raster":
        img = _decode_png(zf.read(d["image"]), "RGBA")
        mask = _decode_png(zf.read(d["mask"]), "L") if d.get("mask") else None
        adjs = [
            AdjustmentEntry(
                kind=a["kind"],
                params=dict(a.get("params", {})),
                enabled=bool(a.get("enabled", True)),
                id=a.get("id", ""),
            )
            for a in d.get("adjustments", [])
        ]
        layer = RasterLayer(
            **common,
            image=img,
            x=int(d.get("x", 0)),
            y=int(d.get("y", 0)),
            adjustments=adjs,
            mask=mask,
        )
        return layer
    if kind == "vector":
        shapes = [shape_from_dict(s) for s in d.get("shapes", [])]
        return VectorLayer(**common, shapes=shapes)
    if kind == "group":
        children = [_layer_from_dict(c, zf) for c in d.get("children", [])]
        return GroupLayer(**common, expanded=bool(d.get("expanded", True)), children=children)
    raise ValueError(f"Unknown layer kind: {kind}")


def save_project(doc: Document, path: str, include_thumbnail: bool = True) -> None:
    """Save ``doc`` atomically to ``path`` (.lcproj ZIP archive)."""
    tmp_path = f"{path}.tmp.{os.getpid()}"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    try:
        with zipfile.ZipFile(tmp_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            manifest: dict[str, Any] = {
                "version": PROJECT_VERSION,
                "name": doc.name,
                "width": doc.width,
                "height": doc.height,
                "dpi": doc.dpi,
                "active_id": doc.active_id,
                "background": list(doc.background) if doc.background is not None else None,
                "guides": [{"orientation": g.orientation, "position": g.position} for g in doc.guides],
                "source_path": doc.source_path,
                "settings": doc.settings,
                "saved_at": time.time(),
                "layers": [_layer_to_dict(layer, zf) for layer in doc.layers],
            }
            if doc.selection is not None:
                zf.writestr("selection.png", _encode_png(doc.selection, "L"))
                manifest["selection"] = "selection.png"
            # Preserve binary metadata blobs (exif, icc_profile)
            meta_index: dict[str, Any] = {}
            for k, v in doc.metadata.items():
                if isinstance(v, (bytes, bytearray)):
                    ref = f"meta/{k}.bin"
                    zf.writestr(ref, bytes(v))
                    meta_index[k] = {"bin": ref}
                else:
                    try:
                        json.dumps(v)
                        meta_index[k] = v
                    except TypeError:
                        pass
            manifest["metadata"] = meta_index
            zf.writestr("manifest.json", json.dumps(manifest, indent=2).encode("utf-8"))
            if include_thumbnail:
                try:
                    comp = doc.composite(scale=min(1.0, 256.0 / max(doc.width, doc.height, 1)))
                    zf.writestr("thumbnail.png", _encode_png(comp, "RGBA"))
                except Exception:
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
        doc = Document(
            width=int(manifest["width"]),
            height=int(manifest["height"]),
            name=str(manifest.get("name", os.path.splitext(os.path.basename(path))[0])),
        )
        doc.dpi = float(manifest.get("dpi", 96.0))
        bg = manifest.get("background")
        doc.background = tuple(int(c) for c in bg) if bg is not None else None  # type: ignore[assignment]
        doc.guides = [Guide(g["orientation"], float(g["position"])) for g in manifest.get("guides", [])]
        doc.source_path = manifest.get("source_path")
        doc.settings = dict(manifest.get("settings", {}))
        doc.layers = [_layer_from_dict(ld, zf) for ld in manifest.get("layers", [])]
        doc.active_id = manifest.get("active_id")
        if doc.active_id and doc.get(doc.active_id) is None:
            doc.active_id = doc.layers[-1].id if doc.layers else None
        if manifest.get("selection") and manifest["selection"] in zf.namelist():
            doc.selection = _decode_png(zf.read(manifest["selection"]), "L")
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
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    if not base:
        base = os.path.expanduser("~/.local/share/LaserCraftStudio")
    path = os.path.join(base, "autosave")
    os.makedirs(path, exist_ok=True)
    return path


def autosave_path_for(doc_key: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in doc_key)[:64] or "untitled"
    return os.path.join(autosave_dir(), f"{safe}.lcproj")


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
