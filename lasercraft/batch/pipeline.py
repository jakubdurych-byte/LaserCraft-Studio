"""Resilient multi-step batch image processing and automation pipeline."""

from __future__ import annotations

import dataclasses
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

import cv2
import numpy as np

from lasercraft.core.tasks import Cancelled, CancelToken
from lasercraft.io.formats import (
    SUPPORTED_INPUT_EXTENSIONS,
    ExportOptions,
    compute_target_size,
    export_image,
    format_output_name,
    load_image,
    resize_rgba,
)

ProgressFn = Callable[[float, str], None]
ItemDoneFn = Callable[["BatchItemResult"], None]


@dataclass
class BatchStep:
    """Single configurable processing step in a batch pipeline.

    Supported ``kind`` values:
    - ``"remove_bg"``: ``mode`` (``"ai"`` | ``"smart_border"`` | ``"color"``), ``tolerance``, ``feather``
    - ``"resize"``: ``width``, ``height``, ``keep_aspect``, ``resample``
    - ``"enhance"``: ``scale``, ``preset``, ``sharpen``, ``denoise``
    - ``"adjust"``: ``kind``, ``params`` (delegates to ``apply_adjustment``)
    - ``"auto_trim"``: ``padding``
    - ``"laser_prep"``: ``method``, ``threshold``, ``invert``
    - ``"trace_svg"``: ``mode``, ``threshold``, ``noise_filter``, ``smoothing``, ``stroke_width``
    - ``"convert"``: uses pipeline ``ExportOptions`` (optional format/quality override)
    """

    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass
class BatchPreset:
    """Named, serializable batch workflow combining ordered steps and export settings."""

    name: str
    description: str
    steps: list[BatchStep] = field(default_factory=list)
    export: ExportOptions = field(default_factory=ExportOptions)


@dataclass
class BatchItemResult:
    """Execution outcome for a single input file in a batch run."""

    input_path: str
    output_path: str
    ok: bool
    error: str
    elapsed_sec: float
    output_bytes: int


BUILTIN_PRESETS: list[BatchPreset] = [
    BatchPreset(
        name="Remove BG & Export WebP",
        description="Remove backgrounds with local AI, auto-trim transparent margins, and export compact WebP.",
        steps=[
            BatchStep("remove_bg", {"mode": "ai", "tolerance": 24, "feather": 1}),
            BatchStep("auto_trim", {"padding": 8}),
            BatchStep("convert", {}),
        ],
        export=ExportOptions(format="WEBP", quality=88, keep_metadata=False, color_profile="srgb"),
    ),
    BatchPreset(
        name="Resize & Optimize for Web",
        description="Fit images within 1920x1080 (preserving aspect ratio) and export web-optimized WebP.",
        steps=[
            BatchStep("resize", {"width": 1920, "height": 1080, "keep_aspect": True, "resample": "lanczos"}),
            BatchStep("convert", {}),
        ],
        export=ExportOptions(format="WEBP", quality=85, keep_metadata=False, color_profile="srgb"),
    ),
    BatchPreset(
        name="2× Upscale & Enhance PNG",
        description="Upscale images 2× with detail enhancement and export lossless PNG.",
        steps=[
            BatchStep("enhance", {"scale": 2, "preset": "photo", "sharpen": 0.35, "denoise": 0.2}),
            BatchStep("convert", {}),
        ],
        export=ExportOptions(format="PNG", png_compression=6, keep_metadata=True),
    ),
    BatchPreset(
        name="Batch Laser SVG Vectorize",
        description="Prepare high-contrast artwork and trace clean laser-ready SVG paths.",
        steps=[
            BatchStep("laser_prep", {"method": "otsu", "threshold": 128, "invert": False}),
            BatchStep(
                "trace_svg",
                {"mode": "bw", "threshold": 128, "noise_filter": 4, "smoothing": 0.7, "stroke_width": 0.2},
            ),
            BatchStep("convert", {}),
        ],
        export=ExportOptions(format="SVG"),
    ),
    BatchPreset(
        name="Auto-Trim & Convert to PNG",
        description="Crop transparent borders with subtle padding and export lossless PNG.",
        steps=[
            BatchStep("auto_trim", {"padding": 4}),
            BatchStep("convert", {}),
        ],
        export=ExportOptions(format="PNG", png_compression=6, keep_metadata=True),
    ),
]


# ----------------------------------------------------------------------------
# Preset serialization
# ----------------------------------------------------------------------------
def _export_options_to_dict(opts: ExportOptions) -> dict[str, Any]:
    data = dataclasses.asdict(opts)
    if isinstance(data.get("bg_color"), tuple):
        data["bg_color"] = list(data["bg_color"])
    return data


def _export_options_from_dict(data: dict[str, Any]) -> ExportOptions:
    valid_fields = {f.name for f in dataclasses.fields(ExportOptions)}
    filtered = {k: v for k, v in data.items() if k in valid_fields}
    if "bg_color" in filtered and isinstance(filtered["bg_color"], list):
        bg = filtered["bg_color"]
        if len(bg) >= 3:
            filtered["bg_color"] = (int(bg[0]), int(bg[1]), int(bg[2]))
    return ExportOptions(**filtered)


def save_preset(preset: BatchPreset, path: str) -> None:
    """Save a :class:`BatchPreset` to a JSON file."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {
        "version": 1,
        "name": preset.name,
        "description": preset.description,
        "steps": [
            {"kind": s.kind, "params": dict(s.params), "enabled": bool(s.enabled)}
            for s in preset.steps
        ],
        "export": _export_options_to_dict(preset.export),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def load_preset(path: str) -> BatchPreset:
    """Load a :class:`BatchPreset` from a JSON file."""
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    steps = [
        BatchStep(
            kind=str(s.get("kind", "")),
            params=dict(s.get("params") or {}),
            enabled=bool(s.get("enabled", True)),
        )
        for s in payload.get("steps", [])
    ]
    export = _export_options_from_dict(payload.get("export") or {})
    return BatchPreset(
        name=str(payload.get("name", os.path.splitext(os.path.basename(path))[0])),
        description=str(payload.get("description", "")),
        steps=steps,
        export=export,
    )


# ----------------------------------------------------------------------------
# Input file discovery
# ----------------------------------------------------------------------------
def collect_input_files(paths: list[str], recursive: bool = True) -> list[str]:
    """Expand files and directories into a deduplicated, sorted list of supported image paths."""
    collected: list[str] = []
    seen: set[str] = set()

    def _add(file_path: str) -> None:
        ext = os.path.splitext(file_path)[1].lower()
        if ext not in SUPPORTED_INPUT_EXTENSIONS:
            return
        norm = os.path.abspath(file_path)
        if norm not in seen and os.path.isfile(norm):
            seen.add(norm)
            collected.append(norm)

    for raw in paths:
        if not raw:
            continue
        p = os.path.expanduser(raw)
        if os.path.isfile(p):
            _add(p)
        elif os.path.isdir(p):
            if recursive:
                for dirpath, dirnames, filenames in os.walk(p):
                    dirnames.sort()
                    for fname in sorted(filenames):
                        _add(os.path.join(dirpath, fname))
            else:
                for fname in sorted(os.listdir(p)):
                    full = os.path.join(p, fname)
                    if os.path.isfile(full):
                        _add(full)

    return collected


# ----------------------------------------------------------------------------
# Step executors (with lazy imports into raster / vector modules)
# ----------------------------------------------------------------------------
def _feather_alpha(alpha: np.ndarray, feather: int) -> np.ndarray:
    r = max(0, int(feather))
    if r <= 0:
        return alpha
    k = r * 2 + 1
    return cv2.GaussianBlur(alpha, (k, k), 0)


def _step_remove_bg(rgba: np.ndarray, params: dict[str, Any], token: CancelToken | None) -> np.ndarray:
    mode = str(params.get("mode", "ai")).lower()
    tolerance = int(params.get("tolerance", 24))
    feather = int(params.get("feather", 1))

    if mode == "ai":
        from lasercraft.ai.manager import ai_remove_background

        out = ai_remove_background(rgba, mode="general", token=token)
        if feather > 0:
            out = out.copy()
            out[:, :, 3] = _feather_alpha(out[:, :, 3], feather)
        return out

    if mode == "smart_border":
        try:
            from lasercraft.raster.cutout import remove_background_smart_border

            return remove_background_smart_border(rgba, tolerance=tolerance, feather=feather)
        except Exception:
            pass
        # Border flood-fill fallback
        h, w = rgba.shape[:2]
        rgb = rgba[:, :, :3].copy()
        ff_mask = np.zeros((h + 2, w + 2), dtype=np.uint8)
        tol = (tolerance, tolerance, tolerance)
        flags = 4 | (255 << 8) | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE
        for seed in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
            if ff_mask[seed[1] + 1, seed[0] + 1] == 0:
                cv2.floodFill(rgb, ff_mask, seed, (0, 0, 0), tol, tol, flags)
        bg = ff_mask[1:-1, 1:-1] > 0
        out = rgba.copy()
        alpha = np.where(bg, 0, out[:, :, 3]).astype(np.uint8)
        out[:, :, 3] = _feather_alpha(alpha, feather)
        return out

    if mode == "color":
        try:
            from lasercraft.raster.cutout import remove_background_color

            return remove_background_color(rgba, tolerance=tolerance, feather=feather)
        except Exception:
            pass
        # Corner-sampled color distance keying fallback
        rgb = rgba[:, :, :3].astype(np.float32)
        target = params.get("color")
        if target is None:
            corners = np.array([rgb[0, 0], rgb[0, -1], rgb[-1, 0], rgb[-1, -1]], dtype=np.float32)
            key_rgb = np.median(corners, axis=0)
        else:
            key_rgb = np.array(target[:3], dtype=np.float32)
        dist = np.linalg.norm(rgb - key_rgb[None, None, :], axis=2)
        alpha = np.where(dist <= float(tolerance) * 1.732, 0, rgba[:, :, 3]).astype(np.uint8)
        out = rgba.copy()
        out[:, :, 3] = _feather_alpha(alpha, feather)
        return out

    return rgba


def _step_resize(rgba: np.ndarray, params: dict[str, Any]) -> np.ndarray:
    width = int(params.get("width", 0))
    height = int(params.get("height", 0))
    keep_aspect = bool(params.get("keep_aspect", True))
    resample = str(params.get("resample", "lanczos"))
    if width <= 0 and height <= 0:
        return rgba
    tw, th = compute_target_size(rgba.shape[1], rgba.shape[0], width, height, keep_aspect)
    return resize_rgba(rgba, tw, th, resample)


def _step_enhance(rgba: np.ndarray, params: dict[str, Any], token: CancelToken | None) -> np.ndarray:
    scale = int(params.get("scale", 1))
    preset = str(params.get("preset", "photo"))
    sharpen = float(params.get("sharpen", 0.0))
    denoise = float(params.get("denoise", 0.0))

    try:
        from lasercraft.raster.enhance import EnhanceOptions, upscale_and_enhance

        valid = {f.name for f in dataclasses.fields(EnhanceOptions)}
        kw = {k: v for k, v in params.items() if k in valid}
        opts = EnhanceOptions(**kw)
        return upscale_and_enhance(rgba, opts, token=token)
    except Exception:
        pass

    from lasercraft.ai.manager import ai_enhance_image, ai_super_resolution

    out = rgba
    if scale > 1:
        out = ai_super_resolution(out, scale=scale, preset=preset, token=token)
    strength = max(sharpen, denoise)
    if strength > 0.0 or scale <= 1:
        out = ai_enhance_image(out, strength=min(1.0, max(0.35, strength)), token=token)
    return out


def _step_adjust(rgba: np.ndarray, params: dict[str, Any]) -> np.ndarray:
    adj_kind = str(params.get("kind", ""))
    adj_params = dict(params.get("params") or {})
    if not adj_kind:
        return rgba

    try:
        from lasercraft.raster.adjustments import apply_adjustment

        return apply_adjustment(rgba, adj_kind, adj_params)
    except Exception:
        pass

    # Lightweight built-in fallback for common adjustments
    out = rgba.copy()
    rgb = out[:, :, :3].astype(np.float32)
    if adj_kind == "brightness_contrast":
        b = float(adj_params.get("brightness", 0.0))
        c = float(adj_params.get("contrast", 0.0))
        factor = (100.0 + c) / 100.0
        rgb = (rgb - 128.0) * factor + 128.0 + b * 2.55
        out[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    elif adj_kind == "grayscale":
        gray = cv2.cvtColor(out[:, :, :3], cv2.COLOR_RGB2GRAY)
        out[:, :, :3] = gray[:, :, None]
    elif adj_kind == "invert":
        out[:, :, :3] = 255 - out[:, :, :3]
    return out


def _step_auto_trim(rgba: np.ndarray, params: dict[str, Any]) -> np.ndarray:
    padding = max(0, int(params.get("padding", 0)))
    alpha_threshold = int(params.get("alpha_threshold", 8))
    alpha = rgba[:, :, 3]
    ys, xs = np.where(alpha > alpha_threshold)
    if ys.size == 0 or xs.size == 0:
        return rgba
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    cropped = rgba[y0:y1, x0:x1]
    if padding <= 0:
        return np.ascontiguousarray(cropped)
    ch, cw = cropped.shape[:2]
    padded = np.zeros((ch + 2 * padding, cw + 2 * padding, 4), dtype=np.uint8)
    padded[padding : padding + ch, padding : padding + cw] = cropped
    return padded


def _floyd_steinberg(gray: np.ndarray) -> np.ndarray:
    arr = gray.astype(np.float32).copy()
    h, w = arr.shape
    for y in range(h):
        for x in range(w):
            old = arr[y, x]
            new = 255.0 if old >= 128.0 else 0.0
            arr[y, x] = new
            err = old - new
            if x + 1 < w:
                arr[y, x + 1] += err * (7.0 / 16.0)
            if y + 1 < h:
                if x > 0:
                    arr[y + 1, x - 1] += err * (3.0 / 16.0)
                arr[y + 1, x] += err * (5.0 / 16.0)
                if x + 1 < w:
                    arr[y + 1, x + 1] += err * (1.0 / 16.0)
    return np.clip(arr, 0, 255).astype(np.uint8)


def _step_laser_prep(rgba: np.ndarray, params: dict[str, Any]) -> np.ndarray:
    method = str(params.get("method", "otsu")).lower()
    threshold = int(np.clip(params.get("threshold", 128), 0, 255))
    invert = bool(params.get("invert", False))

    rgb = rgba[:, :, :3].astype(np.float32)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    comp = np.clip(rgb * alpha + 255.0 * (1.0 - alpha), 0, 255).astype(np.uint8)
    gray = cv2.cvtColor(comp, cv2.COLOR_RGB2GRAY)

    if method == "threshold":
        _, res = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY)
    elif method == "adaptive":
        res = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, 5)
    elif method == "floyd_steinberg":
        res = _floyd_steinberg(gray)
    elif method == "edge":
        edges = cv2.Canny(gray, max(10, threshold // 2), min(255, threshold + 40))
        res = 255 - edges
    else:  # "otsu"
        _, res = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

    if invert:
        res = 255 - res

    out = rgba.copy()
    out[:, :, 0] = res
    out[:, :, 1] = res
    out[:, :, 2] = res
    return out


def _fallback_trace_svg(rgba: np.ndarray, params: dict[str, Any]) -> str:
    """Simple contour-based SVG fallback when lasercraft.vector.tracing is unavailable."""
    h, w = rgba.shape[:2]
    threshold = int(params.get("threshold", 128))
    stroke_width = float(params.get("stroke_width", 0.5))
    rgb = rgba[:, :, :3]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    _, binary = cv2.threshold(gray, threshold, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    paths: list[str] = []
    for cnt in contours:
        if cv2.contourArea(cnt) < float(params.get("noise_filter", 2)):
            continue
        pts = cnt.reshape(-1, 2)
        if len(pts) < 2:
            continue
        d = f"M {pts[0][0]} {pts[0][1]} " + " ".join(f"L {x} {y}" for x, y in pts[1:]) + " Z"
        paths.append(f'  <path d="{d}" fill="none" stroke="#000000" stroke-width="{stroke_width}"/>')
    body = "\n".join(paths)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
        f"{body}\n"
        f"</svg>\n"
    )


def _step_trace_svg(rgba: np.ndarray, params: dict[str, Any]) -> str:
    try:
        from lasercraft.vector.tracing import TraceParams, trace_image_to_svg

        valid = {f.name for f in dataclasses.fields(TraceParams)}
        kw = {k: v for k, v in params.items() if k in valid}
        trace_params = TraceParams(**kw)
        svg_text, _ = trace_image_to_svg(rgba, trace_params)
        return svg_text
    except Exception:
        return _fallback_trace_svg(rgba, params)


# ----------------------------------------------------------------------------
# Batch execution engine
# ----------------------------------------------------------------------------
def _unique_path(path: str) -> str:
    """Return a non-colliding path by appending ``_1``, ``_2``, ... before the extension."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    idx = 1
    while True:
        candidate = f"{stem}_{idx}{ext}"
        if not os.path.exists(candidate):
            return candidate
        idx += 1


def run_batch(
    files: list[str],
    output_dir: str,
    steps: list[BatchStep],
    export: ExportOptions,
    preserve_structure: bool = False,
    root_dir: str | None = None,
    overwrite: bool = True,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
    on_item_done: ItemDoneFn | None = None,
) -> list[BatchItemResult]:
    """Run ``steps`` and ``export`` over every file in ``files``.

    Resilient per-file error handling: a corrupted or unreadable file records an error
    in its :class:`BatchItemResult` and processing continues for the remaining files.
    Cooperative cancellation via ``token`` stops immediately between files and steps.
    """
    results: list[BatchItemResult] = []
    total = len(files)
    if total == 0:
        if progress:
            progress(1.0, "No input files to process")
        return results

    os.makedirs(output_dir, exist_ok=True)
    active_steps = [s for s in steps if s.enabled]

    base_root: str | None = None
    if preserve_structure:
        if root_dir:
            base_root = os.path.abspath(root_dir)
        else:
            try:
                base_root = os.path.commonpath([os.path.dirname(os.path.abspath(f)) for f in files])
            except ValueError:
                base_root = None

    for idx, input_path in enumerate(files):
        if token is not None:
            token.check()

        filename = os.path.basename(input_path)
        if progress is not None:
            progress(idx / total, f"[{idx + 1}/{total}] {filename}")

        t0 = time.perf_counter()
        out_path = ""
        try:
            rgba, meta = load_image(input_path)
            svg_content: str | None = None
            item_export = dataclasses.replace(export)

            for step in active_steps:
                if token is not None:
                    token.check()
                kind = step.kind.lower().strip()
                p = step.params or {}
                if kind == "remove_bg":
                    rgba = _step_remove_bg(rgba, p, token)
                elif kind == "resize":
                    rgba = _step_resize(rgba, p)
                elif kind == "enhance":
                    rgba = _step_enhance(rgba, p, token)
                elif kind == "adjust":
                    rgba = _step_adjust(rgba, p)
                elif kind == "auto_trim":
                    rgba = _step_auto_trim(rgba, p)
                elif kind == "laser_prep":
                    rgba = _step_laser_prep(rgba, p)
                elif kind == "trace_svg":
                    svg_content = _step_trace_svg(rgba, p)
                    item_export.format = "SVG"
                elif kind == "convert":
                    if "format" in p and p["format"]:
                        item_export.format = str(p["format"]).upper()
                    if "quality" in p and p["quality"] is not None:
                        item_export.quality = int(p["quality"])

            if token is not None:
                token.check()

            h, w = rgba.shape[:2]
            stem = os.path.splitext(filename)[0]
            out_name = format_output_name(
                item_export.naming_template,
                stem=stem,
                fmt=item_export.format,
                width=w,
                height=h,
                index=idx + 1,
            )

            target_dir = output_dir
            if preserve_structure and base_root:
                rel = os.path.relpath(os.path.dirname(os.path.abspath(input_path)), base_root)
                if rel and rel != "." and not rel.startswith(".."):
                    target_dir = os.path.join(output_dir, rel)
            os.makedirs(target_dir, exist_ok=True)

            out_path = os.path.join(target_dir, out_name)
            if not overwrite:
                out_path = _unique_path(out_path)

            info = export_image(rgba, out_path, item_export, metadata=meta, svg_content=svg_content)
            elapsed = time.perf_counter() - t0
            item_res = BatchItemResult(
                input_path=input_path,
                output_path=out_path,
                ok=True,
                error="",
                elapsed_sec=round(elapsed, 4),
                output_bytes=int(info.get("bytes", 0)),
            )
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - isolate per-file failures
            elapsed = time.perf_counter() - t0
            item_res = BatchItemResult(
                input_path=input_path,
                output_path=out_path,
                ok=False,
                error=f"{type(exc).__name__}: {exc}",
                elapsed_sec=round(elapsed, 4),
                output_bytes=0,
            )

        results.append(item_res)
        if on_item_done is not None:
            on_item_done(item_res)

    if progress is not None:
        progress(1.0, f"Completed {total}/{total}")
    return results
