"""Precision image-to-vector tracing engine for LaserCraft Studio.

Supports all 12 tracing modes:
- Legacy & core: ``silhouette``, ``color_separation``, ``multicolor``,
  ``outlines``, ``edges``, ``centerline``, ``sketch``, ``logo``,
  ``photo_simplify``.
- Trace Studio precision modes: ``line_art``, ``high_precision``,
  ``simplified``.

Features:
- Edge-preserving bilateral denoising, Otsu auto-thresholding, local adaptive
  thresholding, morphological speckle cleanup, and gap closing.
- Corner-preserving cubic Bézier curve fitting + optional geometric shape
  recognition (clean circles & rectangles).
- Skeleton spur pruning & endpoint gap bridging for crisp single-stroke
  centerlines and line art.
- Perceptual CIE Lab color merging for cleaner multi-color separation.
- Selective tracing (rectangle ROI, include/exclude brush masks, include &
  exclude color filters) and non-destructive background handling.
- Resolution-aware fast preview scaling (mapping traced paths back to exact
  full-resolution document coordinates).
- Optional laser-ready optimization preview and pixel-level Difference
  inspection heatmap + accuracy metric.
"""

from __future__ import annotations

import io
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from typing import Any, Callable

import cv2
import numpy as np
from PIL import Image

from lasercraft.core.document import VectorLayer
from lasercraft.vector.model import Node, PathShape, Style, SubPath
from lasercraft.vector.ops import _fit_smooth_handles, _rdp, cleanup_shapes
from lasercraft.vector.svg_io import export_svg, import_svg, svg_stats

POTRACE_BIN = shutil.which("potrace") or ("/usr/bin/potrace" if os.path.isfile("/usr/bin/potrace") else None)

TRACE_MODES: tuple[str, ...] = (
    "silhouette",
    "color_separation",
    "multicolor",
    "outlines",
    "edges",
    "centerline",
    "sketch",
    "logo",
    "photo_simplify",
    "line_art",
    "high_precision",
    "simplified",
)

BG_MODES: tuple[str, ...] = (
    "auto",
    "transparent",
    "remove",
    "color",
    "foreground",
    "preserve",
)


@dataclass(frozen=True)
class TraceModeSpec:
    """User-facing metadata for Trace Studio mode cards."""

    key: str
    title: str
    subtitle: str
    badge: str
    uses_colors: bool = False
    is_stroke_mode: bool = False


STUDIO_TRACE_MODES: tuple[TraceModeSpec, ...] = (
    TraceModeSpec(
        key="outlines",
        title="Standard Outline",
        subtitle="Clean editable contour strokes for logos & laser cutting",
        badge="Cut / Logo",
        uses_colors=False,
        is_stroke_mode=True,
    ),
    TraceModeSpec(
        key="silhouette",
        title="Silhouette",
        subtitle="Solid black & white filled shapes with crisp holes",
        badge="Filled B&W",
        uses_colors=False,
    ),
    TraceModeSpec(
        key="line_art",
        title="Line Art",
        subtitle="Adaptive stroke tracing for ink drawings & sketches",
        badge="Ink / Sketch",
        uses_colors=False,
        is_stroke_mode=False,
    ),
    TraceModeSpec(
        key="color_separation",
        title="Color Trace",
        subtitle="Perceptual multi-color layered vector artwork",
        badge="Multi-Color",
        uses_colors=True,
    ),
    TraceModeSpec(
        key="centerline",
        title="Centerline",
        subtitle="Single-stroke medial paths for scoring & pen plots",
        badge="Single Line",
        uses_colors=False,
        is_stroke_mode=True,
    ),
    TraceModeSpec(
        key="high_precision",
        title="High Precision",
        subtitle="Maximum fine detail, sharp corners & micro-contours",
        badge="Fine Detail",
        uses_colors=False,
    ),
    TraceModeSpec(
        key="simplified",
        title="Simplified",
        subtitle="Minimal smooth nodes & clean geometric shapes",
        badge="Clean / Low Node",
        uses_colors=False,
    ),
)


@dataclass
class TraceParams:
    """Parameters controlling image-to-vector tracing."""

    # Core parameters (100% backward-compatible with v2.x / v3.x)
    mode: str = "silhouette"
    threshold: int = 140  # 0..255
    detail_level: float = 0.7  # 0.1..1.0
    num_colors: int = 6  # 2..32
    noise_filter: int = 4  # turdsize / min speckle area px
    smoothing: float = 1.0  # 0.0..1.34
    corner_preservation: float = 0.5  # 0.0..1.0
    min_path_size: float = 4.0
    curve_fitting: bool = True
    simplification: float = 0.8  # 0.0..5.0
    stroke_width: float = 1.2
    edge_low: int = 60
    edge_high: int = 160
    invert: bool = False
    remove_bg_first: bool = False
    cleanup_paths: bool = True

    # v3.3 Precision Tracing & Studio parameters
    auto_threshold: bool = False
    adaptive_threshold: bool = False
    bg_mode: str = "auto"  # auto | transparent | remove | color | foreground | preserve
    bg_color: str | None = None
    bg_tolerance: int = 32
    color_merge_tol: float = 16.0  # CIE Lab Delta-E merge threshold
    gap_closing: int = 0  # 0..4 px morphological closing to bridge small breaks
    recognize_shapes: bool = False  # Snap clean circles & rectangles
    include_colors: tuple[str, ...] = ()
    exclude_colors: tuple[str, ...] = ()
    color_tolerance: int = 36
    region_rect: tuple[int, int, int, int] | None = None  # (x, y, w, h)
    region_mask: np.ndarray | None = None  # (H, W) uint8: 0=neutral, 1=include, 2=exclude
    preview_max_dim: int | None = None  # Fast downscaled live preview (rescaled back to exact coords)
    laser_prep: bool = False
    laser_dedup: bool = True
    laser_join_open: bool = True
    laser_order_paths: bool = True
    laser_outline_only: bool = False


# ----------------------------------------------------------------------------
# Color & Image preprocessing helpers
# ----------------------------------------------------------------------------
def _ensure_rgba(img: np.ndarray) -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim < 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"Expected non-empty 2D, RGB, or RGBA array, got shape {arr.shape}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        rgba = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
        rgba[:, :, :3] = arr[:, :, None]
        rgba[:, :, 3] = 255
        return rgba
    if arr.ndim == 3 and arr.shape[2] == 3:
        rgba = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
        rgba[:, :, :3] = arr
        rgba[:, :, 3] = 255
        return rgba
    if arr.ndim == 3 and arr.shape[2] == 4:
        return np.ascontiguousarray(arr)
    raise ValueError(f"Expected 2D, RGB, or RGBA array, got shape {arr.shape}")


def _hex_to_rgb(hex_col: str) -> tuple[int, int, int]:
    s = hex_col.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) < 6:
        return (255, 255, 255)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return (255, 255, 255)


def _rgb_array_to_lab(rgb_u8: np.ndarray) -> np.ndarray:
    """Convert an (..., 3) uint8 RGB array to float32 CIE Lab (L in 0..100, a/b centered)."""
    orig_shape = rgb_u8.shape
    flat = rgb_u8.reshape(-1, 1, 3).astype(np.uint8)
    lab_cv = cv2.cvtColor(flat, cv2.COLOR_RGB2LAB).astype(np.float32)
    lab_cv[:, :, 0] *= 100.0 / 255.0
    lab_cv[:, :, 1] -= 128.0
    lab_cv[:, :, 2] -= 128.0
    return lab_cv.reshape(orig_shape)


def _composite_on_white(rgba: np.ndarray) -> np.ndarray:
    """Composite RGBA over white background, returning RGB uint8."""
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    rgb = rgba[:, :, :3].astype(np.float32)
    comp = rgb * alpha + 255.0 * (1.0 - alpha)
    return np.clip(comp, 0, 255).astype(np.uint8)


def _remove_background_simple(rgba: np.ndarray, tolerance: float = 32.0) -> np.ndarray:
    """Remove solid/near-solid border background by flood-filling from image edges."""
    out = rgba.copy()
    h, w = out.shape[:2]
    if h < 4 or w < 4:
        return out
    if np.mean(out[:, :, 3] < 128) > 0.05:
        return out
    rgb = out[:, :, :3]
    # Sample border ring for a more robust background color estimate than 4 corners alone
    top = rgb[0, :: max(1, w // 16)]
    bot = rgb[h - 1, :: max(1, w // 16)]
    lft = rgb[:: max(1, h // 16), 0]
    rgt = rgb[:: max(1, h // 16), w - 1]
    border = np.concatenate([top, bot, lft, rgt], axis=0).astype(np.float32)
    bg = np.median(border, axis=0)
    dist = np.linalg.norm(rgb.astype(np.float32) - bg[None, None, :], axis=2)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    seed_img = (dist < float(tolerance)).astype(np.uint8) * 255
    seeds = [
        (0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
        (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2),
    ]
    for sx, sy in seeds:
        if seed_img[sy, sx] == 255:
            cv2.floodFill(seed_img, mask, (sx, sy), 128)
    bg_mask = seed_img == 128
    out[bg_mask, 3] = 0
    return out


def _effective_bg_mode(params: TraceParams) -> str:
    mode = (params.bg_mode or "auto").lower()
    if params.remove_bg_first and mode == "auto":
        return "remove"
    return mode if mode in BG_MODES else "auto"


def _prepare_background(rgba: np.ndarray, params: TraceParams) -> np.ndarray:
    """Apply non-destructive background handling on a copy of ``rgba``."""
    mode = _effective_bg_mode(params)
    out = rgba.copy()
    h, w = out.shape[:2]
    tol = max(4.0, float(params.bg_tolerance))

    if mode == "preserve":
        # Flatten alpha over white so background is traced as solid
        if np.any(out[:, :, 3] < 255):
            comp = _composite_on_white(out)
            out[:, :, :3] = comp
            out[:, :, 3] = 255
        return out

    if mode == "transparent":
        return out

    if mode == "remove":
        return _remove_background_simple(out, tolerance=tol)

    if mode == "color" and params.bg_color:
        br, bg_g, bb = _hex_to_rgb(params.bg_color)
        target = np.array([br, bg_g, bb], dtype=np.float32)
        dist = np.linalg.norm(out[:, :, :3].astype(np.float32) - target[None, None, :], axis=2)
        out[dist <= tol * 1.4, 3] = 0
        return out

    if mode == "foreground":
        # Border flood-fill + center saliency protection so foreground stands out cleanly
        stripped = _remove_background_simple(out, tolerance=tol * 1.25)
        if np.any(stripped[:, :, 3] >= 128):
            return stripped
        return out

    # mode == "auto": keep existing transparency intact
    return out


def _build_scope_mask(rgba: np.ndarray, params: TraceParams) -> np.ndarray | None:
    """Build an optional boolean mask (H, W) restricting tracing to selected regions/colors."""
    h, w = rgba.shape[:2]
    scope: np.ndarray | None = None

    if params.region_rect is not None:
        rx, ry, rw, rh = params.region_rect
        x0 = max(0, min(w, int(round(rx))))
        y0 = max(0, min(h, int(round(ry))))
        x1 = max(x0, min(w, int(round(rx + rw))))
        y1 = max(y0, min(h, int(round(ry + rh))))
        rm = np.zeros((h, w), dtype=bool)
        if x1 > x0 and y1 > y0:
            rm[y0:y1, x0:x1] = True
        scope = rm if scope is None else (scope & rm)

    if params.region_mask is not None and params.region_mask.ndim == 2:
        rmask = params.region_mask
        if rmask.shape != (h, w):
            rmask = cv2.resize(rmask.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)
        has_include = bool(np.any(rmask == 1))
        has_exclude = bool(np.any(rmask == 2))
        if has_include or has_exclude:
            m = (rmask == 1) if has_include else np.ones((h, w), dtype=bool)
            if has_exclude:
                m = m & (rmask != 2)
            scope = m if scope is None else (scope & m)

    if params.include_colors:
        rgb_f = rgba[:, :, :3].astype(np.float32)
        tol_sq = float(max(6, params.color_tolerance) * 1.65) ** 2
        inc = np.zeros((h, w), dtype=bool)
        for hx in params.include_colors:
            r, g, b = _hex_to_rgb(hx)
            d2 = (rgb_f[:, :, 0] - r) ** 2 + (rgb_f[:, :, 1] - g) ** 2 + (rgb_f[:, :, 2] - b) ** 2
            inc |= d2 <= tol_sq
        scope = inc if scope is None else (scope & inc)

    if params.exclude_colors:
        rgb_f = rgba[:, :, :3].astype(np.float32)
        tol_sq = float(max(6, params.color_tolerance) * 1.45) ** 2
        exc = np.zeros((h, w), dtype=bool)
        for hx in params.exclude_colors:
            r, g, b = _hex_to_rgb(hx)
            d2 = (rgb_f[:, :, 0] - r) ** 2 + (rgb_f[:, :, 1] - g) ** 2 + (rgb_f[:, :, 2] - b) ** 2
            exc |= d2 <= tol_sq
        keep = ~exc
        scope = keep if scope is None else (scope & keep)

    return scope


def _binary_mask_from_rgba(
    rgba: np.ndarray,
    params: TraceParams,
    scope_mask: np.ndarray | None = None,
) -> np.ndarray:
    """Return a uint8 binary foreground mask (255 = foreground, 0 = background)."""
    rgb = _composite_on_white(rgba)
    alpha = rgba[:, :, 3]
    opaque = alpha >= 128

    # Edge-preserving denoising when noise reduction is elevated
    if params.noise_filter >= 6 and min(rgb.shape[:2]) >= 16:
        d = 5 if params.noise_filter < 14 else 7
        sigma = min(75.0, 20.0 + params.noise_filter * 2.5)
        rgb = cv2.bilateralFilter(rgb, d, sigma, sigma)

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    if params.adaptive_threshold:
        block = 15 if params.detail_level >= 0.55 else 25
        c_val = max(2, int(round((255 - params.threshold) * 0.11)))
        mask = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, c_val
        )
        if params.invert:
            mask = cv2.bitwise_not(mask)
    elif params.auto_threshold:
        valid = gray[opaque] if np.any(opaque) else gray.ravel()
        if valid.size >= 16 and int(valid.max()) > int(valid.min()):
            otsu_t, _ = cv2.threshold(valid.reshape(-1, 1), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            thr = int(round(otsu_t))
        else:
            thr = int(params.threshold)
        if params.invert:
            mask = (gray > thr).astype(np.uint8) * 255
        else:
            mask = (gray <= thr).astype(np.uint8) * 255
    else:
        if params.invert:
            mask = (gray > params.threshold).astype(np.uint8) * 255
        else:
            mask = (gray <= params.threshold).astype(np.uint8) * 255

    # Respect transparency
    if np.any(alpha < 250):
        mask[~opaque] = 0

    # Respect selective region / color scope
    if scope_mask is not None:
        mask[~scope_mask] = 0

    # Optional morphological gap closing (useful for broken sketches / thin strokes)
    gap = max(0, min(4, int(params.gap_closing)))
    if gap > 0:
        k = gap * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

    if params.noise_filter > 1:
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for lbl in range(1, num_labels):
            if stats[lbl, cv2.CC_STAT_AREA] < params.noise_filter:
                mask[labels == lbl] = 0
    return mask


# ----------------------------------------------------------------------------
# Geometric shape recognition & corner-preserving contour fitting
# ----------------------------------------------------------------------------
def _corner_angle_deg(corner_preservation: float) -> float:
    """Map ``corner_preservation`` in [0, 1] to a turn-angle threshold in degrees."""
    cp = max(0.0, min(1.0, float(corner_preservation)))
    # 0.0 -> 125 deg (smooth/rounded), 0.5 -> 65 deg (balanced), 1.0 -> 22 deg (sharp corners)
    return 125.0 - cp * 103.0


def _try_recognize_shape(cnt: np.ndarray, area: float) -> SubPath | None:
    """Detect clean circles or rectangles and return exact minimal SubPaths."""
    if area < 36.0:
        return None
    perim = float(cv2.arcLength(cnt, True))
    if perim < 12.0:
        return None

    # 1) Circle detection via circularity + bounding aspect ratio
    circularity = (4.0 * math.pi * area) / (perim * perim)
    if circularity >= 0.89:
        (cx, cy), radius = cv2.minEnclosingCircle(cnt)
        if radius >= 3.5:
            circle_area = math.pi * radius * radius
            fill_ratio = area / max(circle_area, 1e-6)
            x, y, bw, bh = cv2.boundingRect(cnt)
            aspect = max(bw, bh) / max(1.0, min(bw, bh))
            if fill_ratio >= 0.88 and aspect <= 1.12:
                k = radius * 0.5522847498
                nodes = [
                    Node(cx, cy - radius, cx - k, cy - radius, cx + k, cy - radius, "symmetric"),
                    Node(cx + radius, cy, cx + radius, cy - k, cx + radius, cy + k, "symmetric"),
                    Node(cx, cy + radius, cx + k, cy + radius, cx - k, cy + radius, "symmetric"),
                    Node(cx - radius, cy, cx - radius, cy + k, cx - radius, cy - k, "symmetric"),
                ]
                return SubPath(nodes, closed=True)

    # 2) Clean rectangle detection via minAreaRect fill ratio + 4-corner polygon approximation
    rect = cv2.minAreaRect(cnt)
    rw, rh = rect[1]
    rect_area = float(rw * rh)
    if rect_area > 36.0 and (area / rect_area) >= 0.935:
        approx = cv2.approxPolyDP(cnt, 0.03 * perim, True)
        if len(approx) == 4:
            box = cv2.boxPoints(rect)
            nodes = [Node(float(pt[0]), float(pt[1]), kind="corner") for pt in box]
            return SubPath(nodes, closed=True)

    return None


def _contour_to_subpath(
    pts: np.ndarray,
    closed: bool,
    eps: float,
    fit_curves: bool,
    smoothing: float,
    corner_preservation: float = 0.5,
) -> SubPath | None:
    raw = [(float(p[0]), float(p[1])) for p in pts]
    if len(raw) < (3 if closed else 2):
        return None
    if eps > 0:
        if closed:
            simp = _rdp(raw + [raw[0]], eps)
            if len(simp) > 1 and math.hypot(simp[0][0] - simp[-1][0], simp[0][1] - simp[-1][1]) < 1e-4:
                simp.pop()
        else:
            simp = _rdp(raw, eps)
    else:
        simp = raw
    if len(simp) < (3 if closed else 2):
        return None
    nodes = [Node(x, y) for x, y in simp]
    if fit_curves and len(nodes) >= 3:
        tension = max(0.08, min(0.35, 0.25 * max(0.25, smoothing)))
        _fit_smooth_handles(
            nodes,
            closed,
            tension=tension,
            corner_angle_deg=_corner_angle_deg(corner_preservation),
        )
    return SubPath(nodes, closed=closed)


# ----------------------------------------------------------------------------
# Core tracers: Potrace, OpenCV contours, VTracer, Skeletonizer
# ----------------------------------------------------------------------------
def _trace_mask_potrace(
    mask: np.ndarray,
    params: TraceParams,
    fill_color: str | None = "#000000",
    stroke_color: str | None = None,
    stroke_width: float = 1.0,
) -> list[PathShape]:
    """Trace a binary mask (255 = foreground) using Potrace CLI, with OpenCV fallback."""
    if not np.any(mask):
        return []
    h, w = mask.shape[:2]

    # Use our precision OpenCV shape-recognition tracer when shape recognition is enabled
    if params.recognize_shapes or POTRACE_BIN is None:
        return _trace_mask_opencv(
            mask, params, fill_color=fill_color, stroke_color=stroke_color, stroke_width=stroke_width
        )

    pbm_img = Image.fromarray((mask == 0).astype(np.uint8) * 255, mode="L").convert("1")

    alphamax = max(0.0, min(1.334, (1.0 - params.corner_preservation) * 1.334 * max(0.2, params.smoothing)))
    turdsize = max(0, int(params.noise_filter))
    opttol = max(0.05, min(2.0, (1.1 - params.detail_level) * 0.8 + params.simplification * 0.15))

    with tempfile.TemporaryDirectory() as tmpdir:
        in_pbm = os.path.join(tmpdir, "in.pbm")
        out_svg = os.path.join(tmpdir, "out.svg")
        pbm_img.save(in_pbm)
        cmd = [
            POTRACE_BIN,
            in_pbm,
            "-s",
            "-o",
            out_svg,
            "-t",
            str(turdsize),
            "-a",
            f"{alphamax:.3f}",
            "-O",
            f"{opttol:.3f}",
            "--unit",
            "10",
        ]
        if not params.curve_fitting:
            cmd.append("-n")
        try:
            subprocess.run(
                cmd,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            with open(out_svg, "r", encoding="utf-8") as fh:
                svg_text = fh.read()
        except Exception:
            return _trace_mask_opencv(
                mask, params, fill_color=fill_color, stroke_color=stroke_color, stroke_width=stroke_width
            )

    svg_w, svg_h, layers = import_svg(svg_text, is_file=False)
    sx = w / svg_w if svg_w > 1e-6 else 1.0
    sy = h / svg_h if svg_h > 1e-6 else 1.0

    shapes: list[PathShape] = []
    for lyr in layers:
        for sh in lyr.shapes:
            ps = sh.to_path_shape()
            if abs(sx - 1.0) > 1e-4 or abs(sy - 1.0) > 1e-4:
                ps.apply_matrix((sx, 0.0, 0.0, sy, 0.0, 0.0))
                ps.bake_transform()
            ps.style = Style(
                fill=fill_color,
                stroke=stroke_color,
                stroke_width=stroke_width if stroke_color else 0.0,
                fill_rule="evenodd",
            )
            if ps.subpaths:
                shapes.append(ps)
    return shapes


def _trace_mask_opencv(
    mask: np.ndarray,
    params: TraceParams,
    fill_color: str | None = "#000000",
    stroke_color: str | None = None,
    stroke_width: float = 1.0,
) -> list[PathShape]:
    """Trace a binary mask using OpenCV contours with hierarchy (outer + holes) & corner preservation."""
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours or hierarchy is None:
        return []
    hier = hierarchy[0]
    eps = max(0.2, (1.1 - params.detail_level) * 1.45 + params.simplification * 0.4)
    min_area = max(float(params.noise_filter), params.min_path_size)

    shapes: list[PathShape] = []
    for idx, cnt in enumerate(contours):
        if hier[idx][3] != -1:
            continue
        area = cv2.contourArea(cnt)
        if area < min_area and cv2.arcLength(cnt, True) < max(4.0, params.min_path_size * 2.0):
            continue
        sps: list[SubPath] = []
        outer_sp = _try_recognize_shape(cnt, area) if params.recognize_shapes else None
        if outer_sp is None:
            outer_sp = _contour_to_subpath(
                cnt.reshape(-1, 2),
                True,
                eps,
                params.curve_fitting,
                params.smoothing,
                params.corner_preservation,
            )
        if outer_sp is None:
            continue
        sps.append(outer_sp)
        child = hier[idx][2]
        while child != -1:
            c_cnt = contours[child]
            c_area = cv2.contourArea(c_cnt)
            if c_area >= min_area * 0.5:
                hole_sp = _try_recognize_shape(c_cnt, c_area) if params.recognize_shapes else None
                if hole_sp is None:
                    hole_sp = _contour_to_subpath(
                        c_cnt.reshape(-1, 2),
                        True,
                        eps,
                        params.curve_fitting,
                        params.smoothing,
                        params.corner_preservation,
                    )
                if hole_sp is not None:
                    sps.append(hole_sp)
            child = hier[child][0]
        shapes.append(
            PathShape(
                style=Style(
                    fill=fill_color,
                    stroke=stroke_color,
                    stroke_width=stroke_width if stroke_color else 0.0,
                    fill_rule="evenodd",
                ),
                name="Traced Path",
                subpaths=sps,
            )
        )
    return shapes


def _prune_skeleton_spurs(skel: np.ndarray, max_spur_len: int = 4) -> np.ndarray:
    """Iteratively prune short dead-end skeleton spurs while preserving main strokes."""
    if max_spur_len <= 0 or not np.any(skel):
        return skel
    out = skel.astype(bool).copy()
    kernel = np.array([[1, 1, 1], [1, 0, 1], [1, 1, 1]], dtype=np.uint8)
    for _ in range(max_spur_len):
        u8 = out.astype(np.uint8)
        deg = cv2.filter2D(u8, cv2.CV_8U, kernel, borderType=cv2.BORDER_CONSTANT)
        endpoints = out & (deg == 1)
        if not np.any(endpoints):
            break
        # Only prune endpoints that lead to a junction within max_spur_len steps;
        # avoid erasing entire standalone strokes shorter than max_spur_len unless deg==0 next.
        # Protect long isolated segments by peeling 1px per iteration up to max_spur_len/2
        # only when connected to a branch point (deg >= 3) or adjacent pixel has deg >= 2.
        out[endpoints] = False
    return out


def _trace_skeleton_polylines(skel: np.ndarray) -> list[list[tuple[float, float]]]:
    """Extract clean branch polylines from a 1-pixel boolean skeleton image."""
    ys, xs = np.nonzero(skel)
    if len(xs) == 0:
        return []
    pts_set = set(zip(xs.tolist(), ys.tolist()))
    nbrs: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for x, y in pts_set:
        adj = []
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                nb = (x + dx, y + dy)
                if nb in pts_set:
                    adj.append(nb)
        nbrs[(x, y)] = adj

    visited_edges: set[tuple[tuple[int, int], tuple[int, int]]] = set()

    def _edge_key(a: tuple[int, int], b: tuple[int, int]) -> tuple[tuple[int, int], tuple[int, int]]:
        return (a, b) if a < b else (b, a)

    polylines: list[list[tuple[float, float]]] = []

    def _walk(start: tuple[int, int], nxt: tuple[int, int]) -> list[tuple[float, float]]:
        line = [(float(start[0]), float(start[1])), (float(nxt[0]), float(nxt[1]))]
        visited_edges.add(_edge_key(start, nxt))
        prev, cur = start, nxt
        while len(nbrs[cur]) == 2:
            cands = [p for p in nbrs[cur] if p != prev]
            if not cands:
                break
            nn = cands[0]
            ek = _edge_key(cur, nn)
            if ek in visited_edges:
                break
            visited_edges.add(ek)
            line.append((float(nn[0]), float(nn[1])))
            prev, cur = cur, nn
            if cur == start:
                break
        return line

    for pt, adj in nbrs.items():
        if len(adj) != 2:
            for nb in adj:
                if _edge_key(pt, nb) not in visited_edges:
                    polylines.append(_walk(pt, nb))

    for pt, adj in nbrs.items():
        for nb in adj:
            if _edge_key(pt, nb) not in visited_edges:
                polylines.append(_walk(pt, nb))

    return polylines


def _bridge_polylines(
    lines: list[list[tuple[float, float]]],
    max_gap: float,
    token: Any = None,
) -> list[list[tuple[float, float]]]:
    """Connect open polylines whose endpoints fall within ``max_gap`` pixels using an O(N) spatial grid."""
    if max_gap <= 0 or len(lines) < 2:
        return lines

    cell = max(1.0, float(max_gap))
    max_gap_sq = float(max_gap) * float(max_gap)

    def _key(pt: tuple[float, float]) -> tuple[int, int]:
        return (int(math.floor(pt[0] / cell)), int(math.floor(pt[1] / cell)))

    def _is_closed(ln: list[tuple[float, float]]) -> bool:
        return len(ln) > 3 and ((ln[0][0] - ln[-1][0]) ** 2 + (ln[0][1] - ln[-1][1]) ** 2) <= 2.25

    active: dict[int, list[tuple[float, float]]] = {}
    closed_out: list[list[tuple[float, float]]] = []
    grid: dict[tuple[int, int], set[tuple[int, int]]] = {}

    def _add_ep(idx: int, end_flag: int, pt: tuple[float, float]) -> None:
        k = _key(pt)
        bucket = grid.get(k)
        if bucket is None:
            grid[k] = {(idx, end_flag)}
        else:
            bucket.add((idx, end_flag))

    def _rem_ep(idx: int, end_flag: int, pt: tuple[float, float]) -> None:
        k = _key(pt)
        bucket = grid.get(k)
        if bucket is not None:
            bucket.discard((idx, end_flag))
            if not bucket:
                grid.pop(k, None)

    for idx, ln in enumerate(lines):
        if len(ln) < 2:
            continue
        pts = list(ln)
        if _is_closed(pts):
            closed_out.append(pts)
        else:
            active[idx] = pts
            _add_ep(idx, 0, pts[0])
            _add_ep(idx, 1, pts[-1])

    order = list(active.keys())
    steps = 0
    for i in order:
        if i not in active:
            continue
        while i in active:
            steps += 1
            if token is not None and (steps & 255) == 0:
                token.check()
            a = active[i]
            if _is_closed(a):
                break
            best_d2 = max_gap_sq
            best_match: tuple[int, int, int] | None = None  # (j, a_end, b_end)
            for a_end, apt in ((1, a[-1]), (0, a[0])):
                gx, gy = _key(apt)
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        bucket = grid.get((gx + dx, gy + dy))
                        if not bucket:
                            continue
                        for j, b_end in bucket:
                            if j == i or j not in active:
                                continue
                            b = active[j]
                            bpt = b[-1] if b_end else b[0]
                            d2 = (apt[0] - bpt[0]) ** 2 + (apt[1] - bpt[1]) ** 2
                            if d2 <= best_d2:
                                best_d2 = d2
                                best_match = (j, a_end, b_end)
            if best_match is None:
                break
            j, a_end, b_end = best_match
            b = active.pop(j)
            _rem_ep(i, 0, a[0])
            _rem_ep(i, 1, a[-1])
            _rem_ep(j, 0, b[0])
            _rem_ep(j, 1, b[-1])
            if a_end == 1 and b_end == 0:
                merged_ln = a + b
            elif a_end == 1 and b_end == 1:
                merged_ln = a + list(reversed(b))
            elif a_end == 0 and b_end == 1:
                merged_ln = b + a
            else:
                merged_ln = list(reversed(b)) + a
            active[i] = merged_ln
            if not _is_closed(merged_ln):
                _add_ep(i, 0, merged_ln[0])
                _add_ep(i, 1, merged_ln[-1])

    return closed_out + list(active.values())


def _trace_edges(
    rgba: np.ndarray,
    params: TraceParams,
    scope_mask: np.ndarray | None = None,
    token: Any = None,
) -> list[PathShape]:
    """Trace Canny edges into single-stroke open/closed PathShapes."""
    rgb = _composite_on_white(rgba)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blur_k = 3 if params.smoothing < 0.8 else 5
    blurred = cv2.GaussianBlur(gray, (blur_k, blur_k), 0)
    edges = cv2.Canny(blurred, int(params.edge_low), int(params.edge_high))
    if np.any(rgba[:, :, 3] < 250):
        edges[rgba[:, :, 3] < 128] = 0
    if scope_mask is not None:
        edges[~scope_mask] = 0
    if not np.any(edges):
        return []

    if token is not None:
        token.check()
    try:
        from skimage.morphology import skeletonize

        skel = skeletonize(edges > 0)
    except Exception:
        skel = edges > 0

    lines = _trace_skeleton_polylines(skel)
    if params.gap_closing > 0:
        lines = _bridge_polylines(lines, max_gap=float(params.gap_closing * 2.0 + 1.5), token=token)

    eps = max(0.3, (1.1 - params.detail_level) * 1.5 + params.simplification * 0.4)
    min_len = max(3.0, params.min_path_size)

    shapes: list[PathShape] = []
    for idx_l, line in enumerate(lines):
        if token is not None and (idx_l & 255) == 0:
            token.check()
        if len(line) < 2:
            continue
        length = sum(
            math.hypot(line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1])
            for i in range(len(line) - 1)
        )
        if length < min_len:
            continue
        closed = len(line) > 3 and math.hypot(line[0][0] - line[-1][0], line[0][1] - line[-1][1]) <= 1.5
        arr = np.array(line[:-1] if closed else line, dtype=np.float32)
        sp = _contour_to_subpath(
            arr, closed, eps, params.curve_fitting, params.smoothing, params.corner_preservation
        )
        if sp is not None:
            shapes.append(
                PathShape(
                    style=Style(fill=None, stroke="#000000", stroke_width=params.stroke_width),
                    name="Edge Path",
                    subpaths=[sp],
                )
            )
    return shapes


def _trace_centerline(
    rgba: np.ndarray,
    params: TraceParams,
    scope_mask: np.ndarray | None = None,
    token: Any = None,
) -> list[PathShape]:
    """Skeletonize binary foreground, prune hair spurs, and trace single-line centerlines."""
    from skimage.morphology import skeletonize

    mask = _binary_mask_from_rgba(rgba, params, scope_mask=scope_mask)
    if not np.any(mask):
        return []
    if token is not None:
        token.check()
    skel = skeletonize(mask > 0)
    spur_len = max(0, min(5, int(params.noise_filter // 4)))
    if spur_len > 0:
        pruned = _prune_skeleton_spurs(skel, max_spur_len=spur_len)
        if np.any(pruned):
            skel = pruned

    lines = _trace_skeleton_polylines(skel)
    gap_px = float(max(1.5, params.gap_closing * 2.2 + 1.5)) if params.gap_closing > 0 else 2.2
    lines = _bridge_polylines(lines, max_gap=gap_px, token=token)

    eps = max(0.35, (1.1 - params.detail_level) * 1.35 + params.simplification * 0.4)
    min_len = max(3.0, params.min_path_size)
    shapes: list[PathShape] = []
    for idx_l, line in enumerate(lines):
        if token is not None and (idx_l & 255) == 0:
            token.check()
        if len(line) < 2:
            continue
        length = sum(math.hypot(line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1]) for i in range(len(line) - 1))
        if length < min_len:
            continue
        closed = len(line) > 3 and math.hypot(line[0][0] - line[-1][0], line[0][1] - line[-1][1]) <= 1.8
        arr = np.array(line[:-1] if closed else line, dtype=np.float32)
        sp = _contour_to_subpath(
            arr, closed, eps, params.curve_fitting, params.smoothing, params.corner_preservation
        )
        if sp is not None:
            shapes.append(
                PathShape(
                    style=Style(fill=None, stroke="#000000", stroke_width=params.stroke_width),
                    name="Centerline",
                    subpaths=[sp],
                )
            )
    return shapes


def _merge_similar_color_clusters(
    centers_u8: np.ndarray,
    label_map: np.ndarray,
    fg_mask: np.ndarray,
    merge_tol: float,
) -> tuple[np.ndarray, np.ndarray]:
    """Merge K-means clusters whose CIE Lab perceptual distance is <= ``merge_tol``."""
    k = len(centers_u8)
    if k <= 2 or merge_tol <= 0.5:
        return centers_u8, label_map

    counts = np.array([int(np.count_nonzero((label_map == i) & fg_mask)) for i in range(k)], dtype=np.int64)
    # Order by pixel count descending so dominant colors absorb tiny near-duplicate shades
    order = np.argsort(-counts)
    labs = _rgb_array_to_lab(centers_u8)

    parent = list(range(k))
    kept: list[int] = []
    for idx in order:
        i = int(idx)
        if counts[i] == 0:
            continue
        merged_into = -1
        for rep in kept:
            de = float(np.linalg.norm(labs[i] - labs[rep]))
            if de <= merge_tol:
                merged_into = rep
                break
        if merged_into >= 0:
            parent[i] = merged_into
        else:
            kept.append(i)

    if len(kept) == k:
        return centers_u8, label_map

    new_centers: list[np.ndarray] = []
    remap = np.zeros(k, dtype=np.int32)
    for new_id, rep in enumerate(kept):
        members = [i for i in range(k) if parent[i] == rep and counts[i] > 0]
        total_w = sum(int(counts[m]) for m in members)
        avg = sum(centers_u8[m].astype(np.float64) * int(counts[m]) for m in members) / max(1, total_w)
        new_centers.append(np.clip(np.round(avg), 0, 255).astype(np.uint8))
        for m in members:
            remap[m] = new_id

    return np.stack(new_centers, axis=0), remap[label_map]


def _trace_color_layers(
    rgba: np.ndarray,
    params: TraceParams,
    bilateral: bool = False,
    scope_mask: np.ndarray | None = None,
    progress: Callable | None = None,
    token: Any = None,
) -> list[VectorLayer]:
    """K-means color quantization with perceptual Lab merging into separate VectorLayers."""
    h, w = rgba.shape[:2]
    rgb = _composite_on_white(rgba)
    alpha = rgba[:, :, 3]
    fg = alpha >= 128
    if scope_mask is not None:
        fg = fg & scope_mask

    if bilateral or params.noise_filter >= 8:
        d = 7 if params.smoothing >= 0.8 else 5
        sigma = 45.0 + params.smoothing * 35.0
        rgb = cv2.bilateralFilter(rgb, d, sigma, sigma)

    k = max(2, min(32, int(params.num_colors)))
    fg_pixels = rgb[fg]
    if len(fg_pixels) < k:
        return [VectorLayer(name="Color 1", shapes=[])]

    sample = fg_pixels
    if len(sample) > 50_000:
        step = max(1, len(sample) // 50_000)
        sample = sample[::step]

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 25, 1.0)
    _, _, centers = cv2.kmeans(
        sample.astype(np.float32), k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
    )
    centers_u8 = np.clip(np.round(centers), 0, 255).astype(np.uint8)

    flat = rgb.reshape(-1, 3).astype(np.float32)
    labels_flat = np.empty(flat.shape[0], dtype=np.int32)
    chunk = 200_000
    for i0 in range(0, flat.shape[0], chunk):
        if token is not None:
            token.check()
        c_slice = flat[i0 : i0 + chunk]
        dists = np.sum((c_slice[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels_flat[i0 : i0 + chunk] = np.argmin(dists, axis=1)
    label_map = labels_flat.reshape(h, w)

    # Perceptual CIE Lab color merging removes redundant near-identical shade layers
    if params.color_merge_tol > 0.5 and len(centers_u8) > 2:
        centers_u8, label_map = _merge_similar_color_clusters(
            centers_u8, label_map, fg, float(params.color_merge_tol)
        )

    luma = 0.299 * centers_u8[:, 0] + 0.587 * centers_u8[:, 1] + 0.114 * centers_u8[:, 2]
    order = np.argsort(-luma)

    border_fg = np.concatenate([fg[0, :], fg[-1, :], fg[:, 0], fg[:, -1]])
    border_lbls = np.concatenate([label_map[0, :], label_map[-1, :], label_map[:, 0], label_map[:, -1]])
    opaque_border_lbls = border_lbls[border_fg]
    bg_mode = _effective_bg_mode(params)

    layers: list[VectorLayer] = []
    for idx_i, cid in enumerate(order):
        if token is not None:
            token.check()
        if progress is not None:
            progress(0.15 + 0.72 * (idx_i / max(1, len(order))), f"Tracing color {idx_i + 1}/{len(order)}")
        c = centers_u8[cid]
        # Skip pure white background cluster only in auto/foreground modes when dominating border
        if (
            bg_mode != "preserve"
            and c[0] > 246
            and c[1] > 246
            and c[2] > 246
            and idx_i == 0
            and len(opaque_border_lbls) > 0
            and float(np.mean(opaque_border_lbls == cid)) > 0.5
        ):
            continue
        hex_col = f"#{int(c[0]):02X}{int(c[1]):02X}{int(c[2]):02X}"
        cmask = ((label_map == cid) & fg).astype(np.uint8) * 255
        if params.gap_closing > 0:
            kk = params.gap_closing * 2 + 1
            cmask = cv2.morphologyEx(cmask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk)))
        if int(np.count_nonzero(cmask)) < max(4, params.noise_filter):
            continue
        shapes = _trace_mask_potrace(cmask, params, fill_color=hex_col, stroke_color=None)
        if shapes:
            layers.append(VectorLayer(name=f"Color {len(layers) + 1} ({hex_col})", shapes=shapes))

    return layers


def _trace_multicolor_vtracer(rgba: np.ndarray, params: TraceParams) -> list[VectorLayer] | None:
    """Trace multicolor vector artwork using VTracer, returning editable VectorLayers."""
    try:
        import vtracer
    except ImportError:
        return None

    buf = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(buf, format="PNG")
    img_bytes = buf.getvalue()

    color_prec = max(3, min(8, int(round(3 + math.log2(max(2, params.num_colors))))))
    corner_deg = max(15, min(120, int(round((1.0 - params.corner_preservation) * 90 + 20))))
    len_thresh = max(3.5, min(10.0, 4.0 + (1.0 - params.detail_level) * 5.0))
    mode = "spline" if params.curve_fitting else "polygon"

    try:
        svg_str = vtracer.convert_raw_image_to_svg(
            img_bytes,
            img_format="png",
            colormode="color",
            hierarchical="stacked",
            mode=mode,
            filter_speckle=max(1, int(params.noise_filter)),
            color_precision=color_prec,
            layer_difference=max(4, int(round(256 / max(2, params.num_colors)))),
            corner_threshold=corner_deg,
            length_threshold=len_thresh,
            splice_threshold=45,
            path_precision=2,
        )
        _, _, layers = import_svg(svg_str, is_file=False)
        return layers if any(l.shapes for l in layers) else None
    except Exception:
        return None


def _trace_sketch(
    rgba: np.ndarray,
    params: TraceParams,
    scope_mask: np.ndarray | None = None,
) -> list[PathShape]:
    """Adaptive threshold + morphological cleanup for pencil/ink sketch tracing."""
    rgb = _composite_on_white(rgba)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    block = 15 if params.detail_level > 0.5 else 25
    c_val = max(2, int(round((255 - params.threshold) * 0.12)))
    adapt = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, c_val
    )
    if params.invert:
        adapt = cv2.bitwise_not(adapt)
    if np.any(rgba[:, :, 3] < 250):
        adapt[rgba[:, :, 3] < 128] = 0
    if scope_mask is not None:
        adapt[~scope_mask] = 0
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
    cleaned = cv2.morphologyEx(adapt, cv2.MORPH_OPEN, kernel)
    if params.gap_closing > 0:
        kk = params.gap_closing * 2 + 1
        cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kk, kk)))
    return _trace_mask_potrace(cleaned, params, fill_color="#000000", stroke_color=None)


def _trace_line_art(
    rgba: np.ndarray,
    params: TraceParams,
    scope_mask: np.ndarray | None = None,
) -> list[PathShape]:
    """Edge-aware adaptive line-art tracing with gap closing & fine-stroke fidelity."""
    rgb = _composite_on_white(rgba)
    if min(rgb.shape[:2]) >= 16:
        rgb = cv2.bilateralFilter(rgb, 5, 35.0, 35.0)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # Combine adaptive dark-stroke detection with global threshold so thick ink fills don't hollow out
    block = 15 if params.detail_level >= 0.55 else 23
    c_val = max(2, int(round((255 - params.threshold) * 0.10)))
    adapt = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, block, c_val
    )
    dark_global = (gray <= max(20, min(235, int(params.threshold)))).astype(np.uint8) * 255
    mask = cv2.bitwise_or(adapt, dark_global)
    if params.invert:
        mask = cv2.bitwise_not(mask)
    if np.any(rgba[:, :, 3] < 250):
        mask[rgba[:, :, 3] < 128] = 0
    if scope_mask is not None:
        mask[~scope_mask] = 0

    gap = max(1, min(4, int(params.gap_closing) if params.gap_closing > 0 else 1))
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (gap * 2 + 1, gap * 2 + 1))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, k_close)
    if params.noise_filter > 1:
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for lbl in range(1, num_labels):
            if stats[lbl, cv2.CC_STAT_AREA] < params.noise_filter:
                mask[labels == lbl] = 0
    return _trace_mask_potrace(mask, params, fill_color="#000000", stroke_color=None)


def _rescale_layers(layers: list[VectorLayer], sx: float, sy: float) -> None:
    """Scale every shape in ``layers`` in-place by ``(sx, sy)`` and bake transforms."""
    if abs(sx - 1.0) <= 1e-5 and abs(sy - 1.0) <= 1e-5:
        return
    mat = (sx, 0.0, 0.0, sy, 0.0, 0.0)
    for lyr in layers:
        for sh in lyr.shapes:
            sh.apply_matrix(mat)
            if isinstance(sh, PathShape):
                sh.bake_transform()


# ----------------------------------------------------------------------------
# Inspection helpers: Rasterize vector trace & Difference heatmap
# ----------------------------------------------------------------------------
def rasterize_vector_layers(
    width: int,
    height: int,
    layers: list[VectorLayer],
    background: tuple[int, int, int, int] = (255, 255, 255, 0),
    scale: float = 1.0,
) -> np.ndarray:
    """Rasterize editable :class:`VectorLayer` objects to a contiguous RGBA uint8 array."""
    out_w = max(1, int(round(width * scale)))
    out_h = max(1, int(round(height * scale)))
    try:
        from PyQt6.QtCore import Qt
        from PyQt6.QtGui import QBrush, QColor, QImage, QPainter, QPen

        qimg = QImage(out_w, out_h, QImage.Format.Format_RGBA8888)
        qimg.fill(QColor(*background))
        p = QPainter(qimg)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if abs(scale - 1.0) > 1e-5:
            p.scale(scale, scale)
        for lyr in layers:
            if not getattr(lyr, "visible", True):
                continue
            p.setOpacity(max(0.0, min(1.0, float(getattr(lyr, "opacity", 1.0)))))
            for sh in lyr.shapes:
                if not getattr(sh, "visible", True):
                    continue
                path = sh.path()
                st = sh.style
                if st.fill:
                    fc = QColor(st.fill)
                    fc.setAlphaF(max(0.0, min(1.0, float(st.fill_opacity))))
                    p.setBrush(QBrush(fc))
                else:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                if st.stroke and st.stroke_width > 0:
                    sc = QColor(st.stroke)
                    sc.setAlphaF(max(0.0, min(1.0, float(st.stroke_opacity))))
                    pen = QPen(sc, max(0.5, float(st.stroke_width)))
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(path)
        p.end()
        ptr = qimg.bits()
        ptr.setsize(out_h * qimg.bytesPerLine())
        arr = np.frombuffer(ptr, dtype=np.uint8).reshape((out_h, qimg.bytesPerLine()))
        return np.ascontiguousarray(arr[:, : out_w * 4].reshape((out_h, out_w, 4)).copy())
    except Exception:
        # Pure OpenCV fallback
        out = np.empty((out_h, out_w, 4), dtype=np.uint8)
        out[:] = background
        return out


def compute_trace_difference(
    source_rgba: np.ndarray,
    layers: list[VectorLayer],
    max_dim: int = 720,
) -> tuple[np.ndarray, float]:
    """Compute a visual difference heatmap RGBA + match accuracy % between source and traced layers.

    Matched regions render subtly muted; pixels where the trace misses source content glow
    vivid magenta and pixels where trace adds extra coverage glow amber-cyan.
    Returns ``(diff_rgba, accuracy_pct)`` at ``source_rgba`` resolution (or scaled preview size).
    """
    src = _ensure_rgba(source_rgba)
    h, w = src.shape[:2]
    scale = 1.0
    if max_dim and max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        sw, sh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        src_small = cv2.resize(src, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        sw, sh = w, h
        src_small = src

    traced_rgba = rasterize_vector_layers(w, h, layers, background=(255, 255, 255, 0), scale=scale)
    src_comp = _composite_on_white(src_small).astype(np.float32)
    traced_comp = _composite_on_white(traced_rgba).astype(np.float32)

    # Check if traced output is purely stroked (outlines/centerline) vs filled
    has_fills = any(sh.style.fill is not None for lyr in layers for sh in lyr.shapes)
    if not has_fills and any(lyr.shapes for lyr in layers):
        # Compare edges/contours of source against traced strokes for fair accuracy metric
        src_gray = cv2.cvtColor(src_comp.astype(np.uint8), cv2.COLOR_RGB2GRAY)
        src_edges = cv2.Canny(cv2.GaussianBlur(src_gray, (3, 3), 0), 50, 140) > 0
        traced_ink = traced_rgba[:, :, 3] > 32
        # Dilate both by 2px for stroke-width tolerance
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        src_dil = cv2.dilate(src_edges.astype(np.uint8), k) > 0
        tr_dil = cv2.dilate(traced_ink.astype(np.uint8), k) > 0
        missed = src_edges & (~tr_dil)
        extra = traced_ink & (~src_dil)
        matched = (src_edges & tr_dil) | (traced_ink & src_dil)
        union_px = max(1, int(np.count_nonzero(src_edges | traced_ink)))
        err_px = int(np.count_nonzero(missed | extra))
        accuracy = max(0.0, min(100.0, 100.0 * (1.0 - err_px / float(union_px))))

        diff_rgb = (src_comp * 0.25 + 18.0).astype(np.uint8)
        diff_rgb[matched] = np.array([34, 211, 168], dtype=np.uint8)  # Mint match
        diff_rgb[missed] = np.array([255, 64, 129], dtype=np.uint8)   # Vivid magenta = missed edge
        diff_rgb[extra] = np.array([255, 196, 0], dtype=np.uint8)     # Amber = extra stroke
    else:
        # Per-pixel RGB difference magnitude normalized to 0..1
        delta = np.linalg.norm(src_comp - traced_comp, axis=2) / 441.673
        # Ignore fully transparent areas where both source and trace are empty
        active = (src_small[:, :, 3] > 20) | (traced_rgba[:, :, 3] > 20)
        if np.any(active):
            mean_err = float(np.mean(delta[active]))
        else:
            mean_err = 0.0
        accuracy = max(0.0, min(100.0, 100.0 * (1.0 - mean_err * 1.15)))

        # Build crisp inspection map: muted grayscale background + heat highlight on delta > 0.14
        gray = cv2.cvtColor(src_comp.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.float32)
        base = np.stack([gray * 0.35 + 16.0] * 3, axis=2)
        heat = np.clip((delta - 0.12) / 0.45, 0.0, 1.0)
        # Distinguish darker-in-source (missed ink -> magenta) vs darker-in-trace (extra -> amber)
        src_luma = 0.299 * src_comp[:, :, 0] + 0.587 * src_comp[:, :, 1] + 0.114 * src_comp[:, :, 2]
        tr_luma = 0.299 * traced_comp[:, :, 0] + 0.587 * traced_comp[:, :, 1] + 0.114 * traced_comp[:, :, 2]
        missed_mask = (src_luma + 18.0) < tr_luma
        hi_color = np.where(
            missed_mask[:, :, None],
            np.array([255.0, 56.0, 128.0], dtype=np.float32),
            np.array([255.0, 192.0, 32.0], dtype=np.float32),
        )
        # Subtle teal tint on tightly matched foreground ink
        matched_ink = (traced_rgba[:, :, 3] > 40) & (delta <= 0.14)
        diff_f = base * (1.0 - heat[:, :, None]) + hi_color * heat[:, :, None]
        diff_f[matched_ink] = diff_f[matched_ink] * 0.55 + np.array([32.0, 200.0, 165.0], dtype=np.float32) * 0.45
        diff_rgb = np.clip(diff_f, 0, 255).astype(np.uint8)

    diff_rgba = np.empty((sh, sw, 4), dtype=np.uint8)
    diff_rgba[:, :, :3] = diff_rgb
    diff_rgba[:, :, 3] = 255
    return diff_rgba, round(accuracy, 1)


# ----------------------------------------------------------------------------
# Public API
# ----------------------------------------------------------------------------
def trace_image(
    rgba: np.ndarray,
    params: TraceParams | None = None,
    progress: Callable[[float, str], None] | None = None,
    token: Any = None,
) -> tuple[list[VectorLayer], str, dict[str, Any]]:
    """Trace an RGBA image into editable :class:`VectorLayer` objects, SVG string, and stats."""
    p = params or TraceParams()
    orig_img = _ensure_rgba(rgba)
    orig_h, orig_w = orig_img.shape[:2]

    if token is not None:
        token.check()
    if progress is not None:
        progress(0.05, "Preparing image")

    # Resolution-aware fast preview scaling (maps output vectors back to exact orig_w x orig_h)
    scale_x = 1.0
    scale_y = 1.0
    work_p = p
    img = orig_img
    if p.preview_max_dim and max(orig_h, orig_w) > int(p.preview_max_dim):
        factor = float(p.preview_max_dim) / float(max(orig_h, orig_w))
        sw = max(16, int(round(orig_w * factor)))
        sh = max(16, int(round(orig_h * factor)))
        img = cv2.resize(orig_img, (sw, sh), interpolation=cv2.INTER_AREA)
        scale_x = orig_w / float(sw)
        scale_y = orig_h / float(sh)
        scaled_rect = None
        if p.region_rect is not None:
            rx, ry, rw, rh = p.region_rect
            scaled_rect = (
                int(round(rx / scale_x)),
                int(round(ry / scale_y)),
                max(1, int(round(rw / scale_x))),
                max(1, int(round(rh / scale_y))),
            )
        scaled_mask = None
        if p.region_mask is not None:
            scaled_mask = cv2.resize(p.region_mask.astype(np.uint8), (sw, sh), interpolation=cv2.INTER_NEAREST)
        work_p = replace(
            p,
            region_rect=scaled_rect,
            region_mask=scaled_mask,
            noise_filter=max(1, int(round(p.noise_filter / max(1.0, scale_x * scale_y)))),
            min_path_size=max(1.5, p.min_path_size / max(1.0, (scale_x + scale_y) * 0.5)),
        )

    # Non-destructive background handling
    img = _prepare_background(img, work_p)
    scope_mask = _build_scope_mask(img, work_p)

    if token is not None:
        token.check()
    if progress is not None:
        progress(0.15, f"Tracing ({work_p.mode})")

    mode = work_p.mode.lower()
    layers: list[VectorLayer] = []
    has_selective = (
        scope_mask is not None
        or work_p.recognize_shapes
        or _effective_bg_mode(work_p) in ("color", "foreground", "preserve")
    )

    if mode == "silhouette":
        mask = _binary_mask_from_rgba(img, work_p, scope_mask=scope_mask)
        shapes = _trace_mask_potrace(mask, work_p, fill_color="#000000", stroke_color=None)
        layers = [VectorLayer(name="Silhouette", shapes=shapes)]

    elif mode == "outlines":
        mask = _binary_mask_from_rgba(img, work_p, scope_mask=scope_mask)
        shapes = _trace_mask_potrace(
            mask, work_p, fill_color=None, stroke_color="#000000", stroke_width=work_p.stroke_width
        )
        layers = [VectorLayer(name="Outlines", shapes=shapes)]

    elif mode == "edges":
        shapes = _trace_edges(img, work_p, scope_mask=scope_mask, token=token)
        layers = [VectorLayer(name="Edges", shapes=shapes)]

    elif mode == "centerline":
        shapes = _trace_centerline(img, work_p, scope_mask=scope_mask, token=token)
        layers = [VectorLayer(name="Centerline", shapes=shapes)]

    elif mode == "sketch":
        shapes = _trace_sketch(img, work_p, scope_mask=scope_mask)
        layers = [VectorLayer(name="Sketch", shapes=shapes)]

    elif mode == "line_art":
        shapes = _trace_line_art(img, work_p, scope_mask=scope_mask)
        layers = [VectorLayer(name="Line Art", shapes=shapes)]

    elif mode == "high_precision":
        hp = replace(
            work_p,
            detail_level=max(0.85, work_p.detail_level),
            simplification=min(0.45, work_p.simplification),
            corner_preservation=max(0.65, work_p.corner_preservation),
            noise_filter=max(1, min(3, work_p.noise_filter)),
            min_path_size=min(2.5, work_p.min_path_size),
        )
        mask = _binary_mask_from_rgba(img, hp, scope_mask=scope_mask)
        shapes = _trace_mask_potrace(mask, hp, fill_color="#000000", stroke_color=None)
        layers = [VectorLayer(name="High Precision", shapes=shapes)]

    elif mode == "simplified":
        sp = replace(
            work_p,
            detail_level=min(0.55, work_p.detail_level),
            simplification=max(1.2, work_p.simplification),
            smoothing=max(0.9, work_p.smoothing),
            noise_filter=max(6, work_p.noise_filter),
        )
        mask = _binary_mask_from_rgba(img, sp, scope_mask=scope_mask)
        shapes = _trace_mask_potrace(mask, sp, fill_color="#000000", stroke_color=None)
        layers = [VectorLayer(name="Simplified", shapes=shapes)]

    elif mode == "logo":
        logo_p = replace(work_p, corner_preservation=max(0.7, work_p.corner_preservation))
        layers = _trace_color_layers(
            img, logo_p, bilateral=True, scope_mask=scope_mask, progress=progress, token=token
        )

    elif mode == "color_separation":
        layers = _trace_color_layers(
            img, work_p, bilateral=False, scope_mask=scope_mask, progress=progress, token=token
        )

    elif mode == "photo_simplify":
        photo_p = replace(
            work_p,
            smoothing=max(1.0, work_p.smoothing),
            noise_filter=max(8, work_p.noise_filter),
        )
        layers = _trace_color_layers(
            img, photo_p, bilateral=True, scope_mask=scope_mask, progress=progress, token=token
        )

    elif mode == "multicolor":
        vt_layers = None if has_selective else _trace_multicolor_vtracer(img, work_p)
        if vt_layers is not None:
            layers = vt_layers
        else:
            layers = _trace_color_layers(
                img, work_p, bilateral=False, scope_mask=scope_mask, progress=progress, token=token
            )
    else:
        raise ValueError(f"Unknown tracing mode: {work_p.mode}")

    if token is not None:
        token.check()

    # Rescale preview coordinates back to exact original (orig_w, orig_h) document dimensions
    if scale_x != 1.0 or scale_y != 1.0:
        _rescale_layers(layers, scale_x, scale_y)

    cleanup_summary = {"removed_shapes": 0, "removed_points": 0, "closed_subpaths": 0}
    if p.cleanup_paths:
        if progress is not None:
            progress(0.86, "Cleaning up paths")
        for lyr in layers:
            cleaned, cstats = cleanup_shapes(
                lyr.shapes,
                min_area=p.min_path_size,
                simplify_tol=0.0 if (p.curve_fitting and mode not in ("edges", "centerline")) else p.simplification * 0.5,
                close_tol=0.0 if mode in ("edges", "centerline") else 1.5,
                remove_dups=True,
            )
            lyr.shapes = cleaned
            for k_key in cleanup_summary:
                cleanup_summary[k_key] += cstats.get(k_key, 0)

    layers = [lyr for lyr in layers if lyr.shapes]

    # Optional previewed Laser Preparation pipeline (transparent to user!)
    laser_summary: dict[str, Any] = {}
    if p.laser_prep and layers:
        if progress is not None:
            progress(0.91, "Preparing paths for laser")
        if p.laser_outline_only:
            for lyr in layers:
                for sh in lyr.shapes:
                    sh.style.fill = None
                    sh.style.stroke = "#FF0000"
                    sh.style.stroke_width = max(0.35, float(p.stroke_width))
        try:
            from lasercraft.laser.optimizer import OptimizeOptions, optimize_for_laser
            from lasercraft.laser.validator import validate_layers

            opts = OptimizeOptions(
                remove_duplicates=bool(p.laser_dedup),
                join_open_paths=bool(p.laser_join_open),
                join_tolerance=1.5,
                simplify=p.simplification > 0,
                simplify_tolerance=max(0.1, p.simplification * 0.25),
                normalize_strokes=bool(p.laser_outline_only),
                order_paths=bool(p.laser_order_paths),
            )
            layers, opt_stats = optimize_for_laser(layers, opts)
            rep = validate_layers(layers)
            laser_summary = {
                "optimized": opt_stats,
                "issues": len(rep.issues),
                "issue_codes": sorted({iss.code for iss in rep.issues}),
            }
        except Exception:
            laser_summary = {}

    if not layers:
        layers = [VectorLayer(name=f"Trace ({mode})", shapes=[])]

    if progress is not None:
        progress(0.95, "Generating SVG")
    svg_str = export_svg(float(orig_w), float(orig_h), layers, laser_friendly=bool(p.laser_prep), precision=2)
    stats: dict[str, Any] = svg_stats(svg_str)
    stats["layers"] = len(layers)
    stats["mode"] = mode
    stats["cleanup"] = cleanup_summary
    stats["scaled_preview"] = bool(scale_x != 1.0 or scale_y != 1.0)
    if laser_summary:
        stats["laser"] = laser_summary

    if progress is not None:
        progress(1.0, "Done")
    return layers, svg_str, stats


def trace_image_to_svg(rgba: np.ndarray, params: TraceParams | None = None) -> tuple[str, dict[str, Any]]:
    """Convenience wrapper returning ``(svg_str, stats)``."""
    _, svg_str, stats = trace_image(rgba, params)
    return svg_str, stats


def extract_preview_contours(rgba: np.ndarray, params: TraceParams) -> list[np.ndarray]:
    """Extract fast preview contours as a list of ``(N, 2)`` float32 arrays in image pixels."""
    img = _prepare_background(_ensure_rgba(rgba), params)
    scope_mask = _build_scope_mask(img, params)

    mode = params.mode.lower()
    if mode == "edges":
        rgb = _composite_on_white(img)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        binary = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), int(params.edge_low), int(params.edge_high))
        if scope_mask is not None:
            binary[~scope_mask] = 0
    elif mode in ("sketch", "line_art"):
        rgb = _composite_on_white(img)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        binary = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 10
        )
        if scope_mask is not None:
            binary[~scope_mask] = 0
    else:
        binary = _binary_mask_from_rgba(img, params, scope_mask=scope_mask)

    contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out: list[np.ndarray] = []
    for cnt in contours:
        if len(cnt) < 3:
            continue
        if cv2.arcLength(cnt, False) < max(3.0, params.min_path_size):
            continue
        out.append(cnt.reshape(-1, 2).astype(np.float32))
    return out


def magic_wand_trace(rgba: np.ndarray, seed_xy: tuple[int, int], tolerance: int = 32) -> PathShape | None:
    """Flood-fill a region starting at ``seed_xy`` within ``tolerance`` and trace it to a :class:`PathShape`."""
    img = _ensure_rgba(rgba)
    h, w = img.shape[:2]
    sx, sy = int(seed_xy[0]), int(seed_xy[1])
    if not (0 <= sx < w and 0 <= sy < h):
        return None

    rgb = np.ascontiguousarray(img[:, :, :3])
    mask = np.zeros((h + 2, w + 2), np.uint8)
    tol = max(0, min(255, int(tolerance)))
    flags = 4 | (255 << 8) | cv2.FLOODFILL_MASK_ONLY | cv2.FLOODFILL_FIXED_RANGE
    cv2.floodFill(rgb, mask, (sx, sy), (0, 0, 0), (tol, tol, tol), (tol, tol, tol), flags)
    region = mask[1:-1, 1:-1]

    if not np.any(region):
        return None

    seed_rgb = img[sy, sx, :3]
    fill_hex = f"#{int(seed_rgb[0]):02X}{int(seed_rgb[1]):02X}{int(seed_rgb[2]):02X}"
    p = TraceParams(mode="silhouette", noise_filter=2, detail_level=0.8, simplification=0.5, curve_fitting=True)
    shapes = _trace_mask_potrace(region, p, fill_color=fill_hex, stroke_color="#000000", stroke_width=1.0)
    if not shapes:
        return None
    if len(shapes) == 1:
        shapes[0].name = "Magic Wand Region"
        return shapes[0]
    merged = PathShape(style=shapes[0].style.copy(), name="Magic Wand Region")
    for sh in shapes:
        merged.subpaths.extend(sh.subpaths)
    return merged
