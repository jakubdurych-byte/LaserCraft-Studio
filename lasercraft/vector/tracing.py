"""Advanced image-to-vector tracing engine for LaserCraft Studio 2.0.

Supports 9 tracing modes:
``silhouette``, ``color_separation``, ``multicolor``, ``outlines``, ``edges``,
``centerline``, ``sketch``, ``logo``, and ``photo_simplify``.

Uses Potrace (when installed), VTracer, OpenCV contours, and scikit-image
skeletonization, returning real editable :class:`VectorLayer` / :class:`PathShape`
objects alongside clean SVG 1.1 output.
"""

from __future__ import annotations

import io
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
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
)


@dataclass
class TraceParams:
    """Parameters controlling image-to-vector tracing."""

    mode: str = "silhouette"  # silhouette | color_separation | multicolor | outlines | edges | centerline | sketch | logo | photo_simplify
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


# ----------------------------------------------------------------------------
# Image preprocessing helpers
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


def _composite_on_white(rgba: np.ndarray) -> np.ndarray:
    """Composite RGBA over white background, returning RGB uint8."""
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    rgb = rgba[:, :, :3].astype(np.float32)
    comp = rgb * alpha + 255.0 * (1.0 - alpha)
    return np.clip(comp, 0, 255).astype(np.uint8)


def _remove_background_simple(rgba: np.ndarray) -> np.ndarray:
    """Remove solid/near-solid border background by flood-filling from image corners."""
    out = rgba.copy()
    h, w = out.shape[:2]
    if h < 4 or w < 4:
        return out
    # If image already has significant transparency, respect it
    if np.mean(out[:, :, 3] < 128) > 0.05:
        return out
    rgb = out[:, :, :3]
    # Sample 4 corners and find median border color
    corners = np.array([rgb[0, 0], rgb[0, w - 1], rgb[h - 1, 0], rgb[h - 1, w - 1]], dtype=np.float32)
    bg = np.median(corners, axis=0)
    dist = np.linalg.norm(rgb.astype(np.float32) - bg[None, None, :], axis=2)
    mask = np.zeros((h + 2, w + 2), np.uint8)
    seed_img = (dist < 32.0).astype(np.uint8) * 255
    for sx, sy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if seed_img[sy, sx] > 0:
            cv2.floodFill(seed_img, mask, (sx, sy), 128)
    bg_mask = seed_img == 128
    out[bg_mask, 3] = 0
    return out


def _binary_mask_from_rgba(rgba: np.ndarray, params: TraceParams) -> np.ndarray:
    """Return a uint8 binary foreground mask (255 = foreground, 0 = background)."""
    rgb = _composite_on_white(rgba)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    alpha = rgba[:, :, 3]

    if params.invert:
        mask = (gray > params.threshold).astype(np.uint8) * 255
    else:
        mask = (gray <= params.threshold).astype(np.uint8) * 255

    # Respect transparency: fully transparent pixels are background unless inverted
    if np.any(alpha < 250):
        mask[alpha < 128] = 0

    if params.noise_filter > 1:
        # Remove tiny connected components
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        for lbl in range(1, num_labels):
            if stats[lbl, cv2.CC_STAT_AREA] < params.noise_filter:
                mask[labels == lbl] = 0
    return mask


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

    if POTRACE_BIN is None:
        return _trace_mask_opencv(mask, params, fill_color=fill_color, stroke_color=stroke_color, stroke_width=stroke_width)

    # Potrace traces black pixels in a PBM/BMP image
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
    # Potrace outputs pt units (96/72 scale); rescale back to exact pixel dimensions (w, h)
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


def _contour_to_subpath(pts: np.ndarray, closed: bool, eps: float, fit_curves: bool, smoothing: float) -> SubPath | None:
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
        tension = max(0.1, min(0.35, 0.25 * max(0.3, smoothing)))
        _fit_smooth_handles(nodes, closed, tension=tension)
    return SubPath(nodes, closed=closed)


def _trace_mask_opencv(
    mask: np.ndarray,
    params: TraceParams,
    fill_color: str | None = "#000000",
    stroke_color: str | None = None,
    stroke_width: float = 1.0,
) -> list[PathShape]:
    """Trace a binary mask using OpenCV contours with hierarchy (outer + holes)."""
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if not contours or hierarchy is None:
        return []
    hier = hierarchy[0]
    eps = max(0.2, (1.1 - params.detail_level) * 1.5 + params.simplification * 0.4)
    min_area = max(float(params.noise_filter), params.min_path_size)

    shapes: list[PathShape] = []
    # Group each outer contour with its immediate hole children
    for idx, cnt in enumerate(contours):
        if hier[idx][3] != -1:
            continue  # skip holes here; they are attached to their parent
        area = cv2.contourArea(cnt)
        if area < min_area and cv2.arcLength(cnt, True) < max(4.0, params.min_path_size * 2.0):
            continue
        sps: list[SubPath] = []
        outer_sp = _contour_to_subpath(cnt.reshape(-1, 2), True, eps, params.curve_fitting, params.smoothing)
        if outer_sp is None:
            continue
        sps.append(outer_sp)
        child = hier[idx][2]
        while child != -1:
            c_cnt = contours[child]
            if cv2.contourArea(c_cnt) >= min_area * 0.5:
                hole_sp = _contour_to_subpath(c_cnt.reshape(-1, 2), True, eps, params.curve_fitting, params.smoothing)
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


def _trace_edges(rgba: np.ndarray, params: TraceParams) -> list[PathShape]:
    """Trace Canny edges into single-stroke open/closed PathShapes (no double-backed contours)."""
    rgb = _composite_on_white(rgba)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blur_k = 3 if params.smoothing < 0.8 else 5
    blurred = cv2.GaussianBlur(gray, (blur_k, blur_k), 0)
    edges = cv2.Canny(blurred, int(params.edge_low), int(params.edge_high))
    if np.any(rgba[:, :, 3] < 250):
        edges[rgba[:, :, 3] < 128] = 0
    if not np.any(edges):
        return []

    try:
        from skimage.morphology import skeletonize

        skel = skeletonize(edges > 0)
    except Exception:
        skel = edges > 0

    lines = _trace_skeleton_polylines(skel)
    eps = max(0.3, (1.1 - params.detail_level) * 1.5 + params.simplification * 0.4)
    min_len = max(3.0, params.min_path_size)

    shapes: list[PathShape] = []
    for line in lines:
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
        sp = _contour_to_subpath(arr, closed, eps, params.curve_fitting, params.smoothing)
        if sp is not None:
            shapes.append(
                PathShape(
                    style=Style(fill=None, stroke="#000000", stroke_width=params.stroke_width),
                    name="Edge Path",
                    subpaths=[sp],
                )
            )
    return shapes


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

    # 1) Start from endpoints (deg == 1) and junctions (deg >= 3)
    for pt, adj in nbrs.items():
        if len(adj) != 2:
            for nb in adj:
                if _edge_key(pt, nb) not in visited_edges:
                    polylines.append(_walk(pt, nb))

    # 2) Remaining closed loops (all deg == 2)
    for pt, adj in nbrs.items():
        for nb in adj:
            if _edge_key(pt, nb) not in visited_edges:
                polylines.append(_walk(pt, nb))

    return polylines


def _trace_centerline(rgba: np.ndarray, params: TraceParams) -> list[PathShape]:
    """Skeletonize binary foreground and trace single-line centerlines."""
    from skimage.morphology import skeletonize

    mask = _binary_mask_from_rgba(rgba, params)
    if not np.any(mask):
        return []
    skel = skeletonize(mask > 0)
    lines = _trace_skeleton_polylines(skel)

    eps = max(0.4, (1.1 - params.detail_level) * 1.4 + params.simplification * 0.4)
    min_len = max(3.0, params.min_path_size)
    shapes: list[PathShape] = []
    for line in lines:
        if len(line) < 2:
            continue
        length = sum(math.hypot(line[i + 1][0] - line[i][0], line[i + 1][1] - line[i][1]) for i in range(len(line) - 1))
        if length < min_len:
            continue
        closed = len(line) > 3 and math.hypot(line[0][0] - line[-1][0], line[0][1] - line[-1][1]) <= 1.5
        arr = np.array(line[:-1] if closed else line, dtype=np.float32)
        sp = _contour_to_subpath(arr, closed, eps, params.curve_fitting, params.smoothing)
        if sp is not None:
            shapes.append(
                PathShape(
                    style=Style(fill=None, stroke="#000000", stroke_width=params.stroke_width),
                    name="Centerline",
                    subpaths=[sp],
                )
            )
    return shapes


def _trace_color_layers(
    rgba: np.ndarray,
    params: TraceParams,
    bilateral: bool = False,
    progress: Callable | None = None,
    token: Any = None,
) -> list[VectorLayer]:
    """K-means color quantization into ``num_colors`` separate VectorLayers."""
    h, w = rgba.shape[:2]
    rgb = _composite_on_white(rgba)
    alpha = rgba[:, :, 3]
    fg = alpha >= 128

    if bilateral:
        d = 7 if params.smoothing >= 0.8 else 5
        sigma = 50.0 + params.smoothing * 35.0
        rgb = cv2.bilateralFilter(rgb, d, sigma, sigma)

    k = max(2, min(32, int(params.num_colors)))
    fg_pixels = rgb[fg]
    if len(fg_pixels) < k:
        return [VectorLayer(name="Color 1", shapes=[])]

    # Subsample for fast K-means on large images
    sample = fg_pixels
    if len(sample) > 50_000:
        step = max(1, len(sample) // 50_000)
        sample = sample[::step]

    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 25, 1.0)
    _, _, centers = cv2.kmeans(
        sample.astype(np.float32), k, None, criteria, 3, cv2.KMEANS_PP_CENTERS
    )
    centers_u8 = np.clip(np.round(centers), 0, 255).astype(np.uint8)

    # Assign every pixel to nearest cluster center
    flat = rgb.reshape(-1, 3).astype(np.float32)
    # Chunked distance computation to stay memory-friendly
    labels_flat = np.empty(flat.shape[0], dtype=np.int32)
    chunk = 200_000
    for i0 in range(0, flat.shape[0], chunk):
        if token is not None:
            token.check()
        c_slice = flat[i0 : i0 + chunk]
        dists = np.sum((c_slice[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        labels_flat[i0 : i0 + chunk] = np.argmin(dists, axis=1)
    label_map = labels_flat.reshape(h, w)

    # Sort clusters from lightest (background-like) to darkest so darkest sits on top
    luma = 0.299 * centers_u8[:, 0] + 0.587 * centers_u8[:, 1] + 0.114 * centers_u8[:, 2]
    order = np.argsort(-luma)

    # Check opaque border pixels so white foreground logos on transparent/dark backgrounds are kept
    border_fg = np.concatenate([fg[0, :], fg[-1, :], fg[:, 0], fg[:, -1]])
    border_lbls = np.concatenate([label_map[0, :], label_map[-1, :], label_map[:, 0], label_map[:, -1]])
    opaque_border_lbls = border_lbls[border_fg]

    layers: list[VectorLayer] = []
    for idx_i, cid in enumerate(order):
        if token is not None:
            token.check()
        if progress is not None:
            progress(0.15 + 0.75 * (idx_i / max(1, len(order))), f"Tracing color {idx_i + 1}/{len(order)}")
        c = centers_u8[cid]
        # Skip pure white background cluster only when it dominates the opaque border
        if c[0] > 248 and c[1] > 248 and c[2] > 248 and idx_i == 0 and len(opaque_border_lbls) > 0:
            if float(np.mean(opaque_border_lbls == cid)) > 0.5:
                continue
        hex_col = f"#{int(c[0]):02X}{int(c[1]):02X}{int(c[2]):02X}"
        cmask = ((label_map == cid) & fg).astype(np.uint8) * 255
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


def _trace_sketch(rgba: np.ndarray, params: TraceParams) -> list[PathShape]:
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
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2, 2))
    cleaned = cv2.morphologyEx(adapt, cv2.MORPH_OPEN, kernel)
    return _trace_mask_potrace(cleaned, params, fill_color="#000000", stroke_color=None)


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
    img = _ensure_rgba(rgba)
    h, w = img.shape[:2]

    if token is not None:
        token.check()
    if progress is not None:
        progress(0.05, "Preparing image")

    if p.remove_bg_first:
        img = _remove_background_simple(img)

    if token is not None:
        token.check()
    if progress is not None:
        progress(0.15, f"Tracing ({p.mode})")

    mode = p.mode.lower()
    layers: list[VectorLayer] = []

    if mode == "silhouette":
        mask = _binary_mask_from_rgba(img, p)
        shapes = _trace_mask_potrace(mask, p, fill_color="#000000", stroke_color=None)
        layers = [VectorLayer(name="Silhouette", shapes=shapes)]

    elif mode == "outlines":
        mask = _binary_mask_from_rgba(img, p)
        shapes = _trace_mask_potrace(mask, p, fill_color=None, stroke_color="#000000", stroke_width=p.stroke_width)
        layers = [VectorLayer(name="Outlines", shapes=shapes)]

    elif mode == "edges":
        shapes = _trace_edges(img, p)
        layers = [VectorLayer(name="Edges", shapes=shapes)]

    elif mode == "centerline":
        shapes = _trace_centerline(img, p)
        layers = [VectorLayer(name="Centerline", shapes=shapes)]

    elif mode == "sketch":
        shapes = _trace_sketch(img, p)
        layers = [VectorLayer(name="Sketch", shapes=shapes)]

    elif mode == "logo":
        logo_p = TraceParams(**p.__dict__)
        logo_p.corner_preservation = max(0.7, p.corner_preservation)
        layers = _trace_color_layers(img, logo_p, bilateral=True, progress=progress, token=token)

    elif mode == "color_separation":
        layers = _trace_color_layers(img, p, bilateral=False, progress=progress, token=token)

    elif mode == "photo_simplify":
        photo_p = TraceParams(**p.__dict__)
        photo_p.smoothing = max(1.0, p.smoothing)
        photo_p.noise_filter = max(8, p.noise_filter)
        layers = _trace_color_layers(img, photo_p, bilateral=True, progress=progress, token=token)

    elif mode == "multicolor":
        vt_layers = _trace_multicolor_vtracer(img, p)
        if vt_layers is not None:
            layers = vt_layers
        else:
            layers = _trace_color_layers(img, p, bilateral=False, progress=progress, token=token)
    else:
        raise ValueError(f"Unknown tracing mode: {p.mode}")

    if token is not None:
        token.check()

    cleanup_summary = {"removed_shapes": 0, "removed_points": 0, "closed_subpaths": 0}
    if p.cleanup_paths:
        if progress is not None:
            progress(0.88, "Cleaning up paths")
        for lyr in layers:
            cleaned, cstats = cleanup_shapes(
                lyr.shapes,
                min_area=p.min_path_size,
                simplify_tol=0.0 if (p.curve_fitting and mode not in ("edges", "centerline")) else p.simplification * 0.5,
                close_tol=0.0 if mode in ("edges", "centerline") else 1.5,
                remove_dups=True,
            )
            lyr.shapes = cleaned
            for k in cleanup_summary:
                cleanup_summary[k] += cstats.get(k, 0)

    layers = [lyr for lyr in layers if lyr.shapes]
    if not layers:
        layers = [VectorLayer(name=f"Trace ({mode})", shapes=[])]

    if progress is not None:
        progress(0.95, "Generating SVG")
    svg_str = export_svg(float(w), float(h), layers, laser_friendly=False, precision=2)
    stats: dict[str, Any] = svg_stats(svg_str)
    stats["layers"] = len(layers)
    stats["mode"] = mode
    stats["cleanup"] = cleanup_summary

    if progress is not None:
        progress(1.0, "Done")
    return layers, svg_str, stats


def trace_image_to_svg(rgba: np.ndarray, params: TraceParams | None = None) -> tuple[str, dict[str, Any]]:
    """Convenience wrapper returning ``(svg_str, stats)``."""
    _, svg_str, stats = trace_image(rgba, params)
    return svg_str, stats


def extract_preview_contours(rgba: np.ndarray, params: TraceParams) -> list[np.ndarray]:
    """Extract fast preview contours as a list of ``(N, 2)`` float32 arrays in image pixels."""
    img = _ensure_rgba(rgba)
    if params.remove_bg_first:
        img = _remove_background_simple(img)

    mode = params.mode.lower()
    if mode == "edges":
        rgb = _composite_on_white(img)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        binary = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), int(params.edge_low), int(params.edge_high))
    elif mode == "sketch":
        rgb = _composite_on_white(img)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        binary = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 15, 10
        )
    else:
        binary = _binary_mask_from_rgba(img, params)

    contours, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    out: list[np.ndarray] = []
    min_pts = 3
    for cnt in contours:
        if len(cnt) < min_pts:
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
