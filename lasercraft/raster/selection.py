"""Selection masks and mask editing operations for LaserCraft Studio 2.0.

All selection masks are ``(H, W)`` ``uint8`` arrays with values in ``0..255``.
"""

from __future__ import annotations

from typing import Sequence

import cv2
import numpy as np


def _ensure_rgba(img: np.ndarray) -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim < 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"Expected non-empty 2D, RGB, or RGBA array, got shape {arr.shape}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    if arr.ndim == 2:
        h, w = arr.shape
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[:, :, :3] = arr[:, :, None]
        out[:, :, 3] = 255
        return out
    if arr.ndim == 3 and arr.shape[2] == 3:
        h, w = arr.shape[:2]
        out = np.empty((h, w, 4), dtype=np.uint8)
        out[:, :, :3] = arr
        out[:, :, 3] = 255
        return out
    if arr.ndim == 3 and arr.shape[2] == 4:
        return np.ascontiguousarray(arr)
    raise ValueError(f"Expected 2D, RGB, or RGBA array, got shape {arr.shape}")


def _ensure_mask(mask: np.ndarray) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D selection mask, got shape {arr.shape}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    return np.ascontiguousarray(arr)


def combine_masks(
    existing: np.ndarray | None,
    new_mask: np.ndarray,
    mode: str = "replace",
) -> np.ndarray:
    """Combine ``existing`` and ``new_mask`` using ``replace``, ``add``, ``subtract``, or ``intersect``."""
    nm = _ensure_mask(new_mask)
    m = mode.lower()
    if existing is None or m == "replace":
        return nm.copy()

    ex = _ensure_mask(existing)
    if ex.shape != nm.shape:
        raise ValueError(f"Mask shape mismatch: existing {ex.shape} vs new {nm.shape}")

    if m == "add":
        return np.maximum(ex, nm)
    if m == "subtract":
        return np.clip(ex.astype(np.int16) - nm.astype(np.int16), 0, 255).astype(np.uint8)
    if m == "intersect":
        return np.minimum(ex, nm)
    raise ValueError(f"Unknown mask combine mode: {mode!r}")


def feather_mask(mask: np.ndarray, radius: float) -> np.ndarray:
    """Soften mask edges with a Gaussian blur of sigma ``radius`` pixels."""
    m = _ensure_mask(mask)
    r = float(max(0.0, radius))
    if r <= 0.0:
        return m.copy()
    return cv2.GaussianBlur(m, (0, 0), sigmaX=r, sigmaY=r)


def rect_mask(
    h: int,
    w: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    feather: float = 0.0,
) -> np.ndarray:
    """Create a rectangular selection mask of shape ``(h, w)``."""
    mask = np.zeros((int(h), int(w)), dtype=np.uint8)
    xa, xb = sorted((int(round(x0)), int(round(x1))))
    ya, yb = sorted((int(round(y0)), int(round(y1))))
    xa = max(0, min(xa, w))
    xb = max(0, min(xb, w))
    ya = max(0, min(ya, h))
    yb = max(0, min(yb, h))
    if xb > xa and yb > ya:
        mask[ya:yb, xa:xb] = 255
    return feather_mask(mask, feather) if feather > 0 else mask


def ellipse_mask(
    h: int,
    w: int,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    feather: float = 0.0,
) -> np.ndarray:
    """Create an elliptical selection mask inscribed in ``(x0, y0)-(x1, y1)``."""
    mask = np.zeros((int(h), int(w)), dtype=np.uint8)
    xa, xb = sorted((float(x0), float(x1)))
    ya, yb = sorted((float(y0), float(y1)))
    rx = (xb - xa) * 0.5
    ry = (yb - ya) * 0.5
    if rx > 0.5 and ry > 0.5:
        cx = int(round((xa + xb) * 0.5))
        cy = int(round((ya + yb) * 0.5))
        cv2.ellipse(mask, (cx, cy), (int(round(rx)), int(round(ry))), 0.0, 0.0, 360.0, 255, -1, lineType=cv2.LINE_AA)
    return feather_mask(mask, feather) if feather > 0 else mask


def polygon_mask(
    h: int,
    w: int,
    points: Sequence[Sequence[float]],
    feather: float = 0.0,
) -> np.ndarray:
    """Create a filled polygon selection mask from ``[(x, y), ...]`` vertices."""
    mask = np.zeros((int(h), int(w)), dtype=np.uint8)
    if len(points) >= 3:
        pts = np.round(np.asarray(points, dtype=np.float32)).astype(np.int32).reshape(-1, 1, 2)
        cv2.fillPoly(mask, [pts], 255, lineType=cv2.LINE_AA)
    return feather_mask(mask, feather) if feather > 0 else mask


def magic_wand_mask(
    rgba: np.ndarray,
    seed_xy: tuple[int, int],
    tolerance: float = 30.0,
    contiguous: bool = True,
    anti_alias: bool = True,
) -> np.ndarray:
    """Select pixels similar in color to the pixel at ``seed_xy`` ``(x, y)``."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    sx = int(np.clip(round(seed_xy[0]), 0, w - 1))
    sy = int(np.clip(round(seed_xy[1]), 0, h - 1))
    tol = float(max(0.0, tolerance))

    # Compare in perceptual Lab + alpha space for accurate color similarity
    alpha_f = src[:, :, 3].astype(np.float32)
    seed_a = float(src[sy, sx, 3])
    diff_a = np.abs(alpha_f - seed_a)
    if seed_a == 0.0:
        dist = diff_a * 0.5
    else:
        lab = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2LAB).astype(np.float32)
        seed_lab = lab[sy, sx]
        diff_rgb = np.linalg.norm(lab - seed_lab[None, None, :], axis=2)
        rgb_weight = np.minimum(alpha_f, seed_a) / 255.0
        dist = np.maximum(diff_rgb * rgb_weight, diff_a * 0.5)

    binary = (dist <= tol).astype(np.uint8) * 255
    if contiguous:
        num_labels, labels = cv2.connectedComponents(binary, connectivity=4)
        _ = num_labels
        seed_label = labels[sy, sx]
        if seed_label == 0:
            return np.zeros((h, w), dtype=np.uint8)
        mask = (labels == seed_label).astype(np.uint8) * 255
    else:
        mask = binary

    if anti_alias and np.any(mask):
        mask = cv2.GaussianBlur(mask, (3, 3), 0.7)
    return mask


def color_range_mask(
    rgba: np.ndarray,
    target_rgb: tuple[int, int, int],
    tolerance: float = 30.0,
    fuzziness: float = 10.0,
) -> np.ndarray:
    """Select all pixels within ``tolerance`` of ``target_rgb``, with soft ``fuzziness`` falloff."""
    src = _ensure_rgba(rgba)
    rgb = src[:, :, :3].astype(np.float32)
    target = np.array(target_rgb[:3], dtype=np.float32)[None, None, :]
    # Euclidean RGB distance normalized to 0..255 scale
    dist = np.linalg.norm(rgb - target, axis=2) / np.sqrt(3.0)

    tol = float(max(0.0, tolerance))
    fuzz = float(max(0.0, fuzziness))
    if fuzz <= 1e-4:
        mask = (dist <= tol).astype(np.uint8) * 255
    else:
        t = np.clip((tol + fuzz - dist) / fuzz, 0.0, 1.0)
        mask = np.round(t * 255.0).astype(np.uint8)
    # Modulate by pixel alpha so fully transparent pixels don't match hidden RGB values
    mask = ((mask.astype(np.uint16) * src[:, :, 3].astype(np.uint16)) // 255).astype(np.uint8)
    return mask


def object_select_mask(
    rgba: np.ndarray,
    rect_or_polygon: tuple[int, int, int, int] | Sequence[Sequence[float]],
    iterations: int = 5,
) -> np.ndarray:
    """Segment an object inside a bounding rectangle ``(x0, y0, x1, y1)`` or polygon via GrabCut."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    bgr = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2BGR)

    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    iters = max(1, int(iterations))

    is_rect = (
        len(rect_or_polygon) == 4
        and all(isinstance(v, (int, float, np.integer, np.floating)) for v in rect_or_polygon)
    )

    try:
        if is_rect:
            x0, y0, x1, y1 = rect_or_polygon  # type: ignore[misc]
            xa, xb = sorted((int(round(x0)), int(round(x1))))
            ya, yb = sorted((int(round(y0)), int(round(y1))))
            xa = max(0, min(xa, w - 2))
            ya = max(0, min(ya, h - 2))
            rw = max(2, min(xb - xa, w - xa))
            rh = max(2, min(yb - ya, h - ya))
            gc_mask = np.zeros((h, w), dtype=np.uint8)
            cv2.grabCut(bgr, gc_mask, (xa, ya, rw, rh), bgd_model, fgd_model, iters, cv2.GC_INIT_WITH_RECT)
        else:
            poly = polygon_mask(h, w, rect_or_polygon)  # type: ignore[arg-type]
            gc_mask = np.full((h, w), cv2.GC_BGD, dtype=np.uint8)
            gc_mask[poly > 127] = cv2.GC_PR_FGD
            # Erode interior slightly to seed definite foreground if region is large enough
            eroded = cv2.erode(poly, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
            if np.any(eroded > 127):
                gc_mask[eroded > 127] = cv2.GC_FGD
            cv2.grabCut(bgr, gc_mask, None, bgd_model, fgd_model, iters, cv2.GC_INIT_WITH_MASK)

        fg = np.where((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
        return fg
    except cv2.error:
        # Fallback to the input shape if GrabCut cannot converge (e.g. uniform image)
        if is_rect:
            x0, y0, x1, y1 = rect_or_polygon  # type: ignore[misc]
            return rect_mask(h, w, x0, y0, x1, y1)
        return polygon_mask(h, w, rect_or_polygon)  # type: ignore[arg-type]


def select_subject_mask(rgba: np.ndarray) -> np.ndarray:
    """Return a subject selection mask ``(H, W)`` uint8 using AI background segmentation."""
    from lasercraft.raster.cutout import remove_background_ai

    cut = remove_background_ai(_ensure_rgba(rgba))
    return np.ascontiguousarray(cut[:, :, 3].copy())


def invert_mask(mask: np.ndarray) -> np.ndarray:
    """Invert a selection mask (``255 - mask``)."""
    m = _ensure_mask(mask)
    return (255 - m).astype(np.uint8)


def expand_mask(mask: np.ndarray, px: int) -> np.ndarray:
    """Dilate (expand) a selection mask outward by ``px`` pixels."""
    m = _ensure_mask(mask)
    r = int(px)
    if r <= 0:
        return m.copy()
    k = r * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    return cv2.dilate(m, kernel)


def contract_mask(mask: np.ndarray, px: int) -> np.ndarray:
    """Erode (contract) a selection mask inward by ``px`` pixels."""
    m = _ensure_mask(mask)
    r = int(px)
    if r <= 0:
        return m.copy()
    k = r * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    return cv2.erode(m, kernel)


def smooth_mask(mask: np.ndarray, radius: float) -> np.ndarray:
    """Smooth jagged mask contours while preserving overall edge sharpness."""
    m = _ensure_mask(mask)
    r = float(max(0.0, radius))
    if r <= 0.0:
        return m.copy()
    blurred = cv2.GaussianBlur(m.astype(np.float32), (0, 0), sigmaX=r, sigmaY=r)
    # Re-tighten the ramp around 128 so edges stay crisp while corners round smoothly
    tight = np.clip((blurred - 127.5) * 2.0 + 127.5, 0.0, 255.0)
    return np.round(tight).astype(np.uint8)


def apply_mask_to_rgba(
    rgba: np.ndarray,
    mask: np.ndarray,
    keep_inside: bool = True,
) -> np.ndarray:
    """Multiply ``rgba`` alpha by ``mask`` (or ``255 - mask`` when ``keep_inside=False``)."""
    src = _ensure_rgba(rgba)
    m = _ensure_mask(mask)
    if m.shape != src.shape[:2]:
        raise ValueError(f"Mask shape {m.shape} does not match image shape {src.shape[:2]}")
    effective = m if keep_inside else (255 - m)
    out = src.copy()
    out[:, :, 3] = ((src[:, :, 3].astype(np.uint16) * effective.astype(np.uint16)) // 255).astype(np.uint8)
    return out


def brush_dab_mask(
    mask: np.ndarray,
    pt1: tuple[float, float],
    pt2: tuple[float, float],
    radius: float,
    value: int = 255,
    hardness: float = 0.8,
) -> np.ndarray:
    """Paint a soft or hard brush stroke from ``pt1`` to ``pt2`` onto a copy of ``mask``."""
    m = _ensure_mask(mask).copy()
    h, w = m.shape[:2]
    r = float(max(0.5, radius))
    val = int(np.clip(value, 0, 255))
    hard = float(np.clip(hardness, 0.0, 1.0))

    x1, y1 = float(pt1[0]), float(pt1[1])
    x2, y2 = float(pt2[0]), float(pt2[1])

    # Bounding box of stroke to avoid full-image math on small dabs
    pad = int(np.ceil(r)) + 2
    bx0 = max(0, int(np.floor(min(x1, x2))) - pad)
    by0 = max(0, int(np.floor(min(y1, y2))) - pad)
    bx1 = min(w, int(np.ceil(max(x1, x2))) + pad)
    by1 = min(h, int(np.ceil(max(y1, y2))) + pad)
    if bx1 <= bx0 or by1 <= by0:
        return m

    yy, xx = np.mgrid[by0:by1, bx0:bx1].astype(np.float32)
    dx, dy = x2 - x1, y2 - y1
    seg_len2 = dx * dx + dy * dy
    if seg_len2 < 1e-6:
        dist = np.hypot(xx - x1, yy - y1)
    else:
        t = np.clip(((xx - x1) * dx + (yy - y1) * dy) / seg_len2, 0.0, 1.0)
        px = x1 + t * dx
        py = y1 + t * dy
        dist = np.hypot(xx - px, yy - py)

    inner = r * hard
    if hard >= 0.999 or r - inner < 1e-4:
        alpha = (dist <= r).astype(np.float32)
    else:
        alpha = np.clip((r - dist) / (r - inner), 0.0, 1.0)
        # Smoothstep falloff for natural airbrush feel
        alpha = alpha * alpha * (3.0 - 2.0 * alpha)

    roi = m[by0:by1, bx0:bx1].astype(np.float32)
    blended = roi * (1.0 - alpha) + float(val) * alpha
    m[by0:by1, bx0:bx1] = np.clip(np.round(blended), 0, 255).astype(np.uint8)
    return m
