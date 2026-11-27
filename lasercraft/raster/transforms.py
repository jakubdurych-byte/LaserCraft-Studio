"""Geometric raster transformations (crop, rotate, straighten, flip, resize, perspective, trim)."""

from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np


def _ensure_rgba(img: np.ndarray) -> np.ndarray:
    arr = np.asarray(img)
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


def crop(rgba: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
    """Crop ``rgba`` to the clamped rectangle ``[x0:x1, y0:y1]``."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    xa, xb = sorted((int(round(x0)), int(round(x1))))
    ya, yb = sorted((int(round(y0)), int(round(y1))))
    xa = max(0, min(xa, w - 1))
    ya = max(0, min(ya, h - 1))
    xb = max(xa + 1, min(xb, w))
    yb = max(ya + 1, min(yb, h))
    return np.ascontiguousarray(src[ya:yb, xa:xb].copy())


def rotate_90(rgba: np.ndarray, k: int = 1) -> np.ndarray:
    """Rotate by ``k * 90`` degrees counter-clockwise (k=1 CCW, k=2 180, k=3 CW)."""
    src = _ensure_rgba(rgba)
    steps = int(k) % 4
    if steps == 0:
        return src.copy()
    return np.ascontiguousarray(np.rot90(src, k=steps))


def rotate_angle(
    rgba: np.ndarray,
    angle_deg: float,
    expand: bool = True,
    bg: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> np.ndarray:
    """Rotate ``rgba`` counter-clockwise by ``angle_deg`` degrees.

    When ``expand=True``, the output canvas grows to contain the entire rotated image.
    """
    src = _ensure_rgba(rgba)
    ang = float(angle_deg) % 360.0
    if abs(ang) < 1e-6:
        return src.copy()
    if abs(ang - 90.0) < 1e-6 and expand:
        return rotate_90(src, 1)
    if abs(ang - 180.0) < 1e-6 and expand:
        return rotate_90(src, 2)
    if abs(ang - 270.0) < 1e-6 and expand:
        return rotate_90(src, 3)

    h, w = src.shape[:2]
    cx, cy = w / 2.0, h / 2.0
    mat = cv2.getRotationMatrix2D((cx, cy), ang, 1.0)

    if expand:
        cos_a = abs(mat[0, 0])
        sin_a = abs(mat[0, 1])
        new_w = max(1, int(math.ceil(h * sin_a + w * cos_a)))
        new_h = max(1, int(math.ceil(h * cos_a + w * sin_a)))
        mat[0, 2] += (new_w / 2.0) - cx
        mat[1, 2] += (new_h / 2.0) - cy
    else:
        new_w, new_h = w, h

    border_val = tuple(int(c) for c in bg[:4])
    out = cv2.warpAffine(
        src,
        mat,
        (new_w, new_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=border_val,
    )
    return np.ascontiguousarray(out)


def _largest_rotated_rect(w: int, h: int, angle_rad: float) -> tuple[int, int]:
    """Compute (width, height) of the largest axis-aligned rectangle inside a rotated w x h box."""
    if w <= 0 or h <= 0:
        return 1, 1
    quadrant = int(math.floor(angle_rad / (math.pi / 2.0))) & 1
    sign_alpha = angle_rad if (quadrant & 1) == 0 else math.pi - angle_rad
    alpha = (sign_alpha % math.pi + math.pi) % math.pi

    bb_w = w * math.cos(alpha) + h * math.sin(alpha)
    bb_h = w * math.sin(alpha) + h * math.cos(alpha)

    gamma = math.atan2(bb_w, bb_w) if w < h else math.atan2(bb_w, bb_w)
    # Standard closed-form solution for largest inscribed rectangle
    width_is_longer = w >= h
    side_long, side_short = (w, h) if width_is_longer else (h, w)
    sin_a = abs(math.sin(angle_rad))
    cos_a = abs(math.cos(angle_rad))

    if side_short <= 2.0 * sin_a * cos_a * side_long or abs(sin_a - cos_a) < 1e-10:
        x = 0.5 * side_short
        if width_is_longer:
            wr, hr = x / sin_a, x / cos_a
        else:
            wr, hr = x / cos_a, x / sin_a
    else:
        cos_2a = cos_a * cos_a - sin_a * sin_a
        wr = (w * cos_a - h * sin_a) / cos_2a
        hr = (h * cos_a - w * sin_a) / cos_2a
    _ = (bb_h, gamma)  # silence unused locals
    return max(1, int(math.floor(wr))), max(1, int(math.floor(hr)))


def straighten(rgba: np.ndarray, angle_deg: float) -> np.ndarray:
    """Rotate by ``angle_deg`` and auto-crop to the largest inscribed rectangle without empty corners."""
    src = _ensure_rgba(rgba)
    if abs(angle_deg) < 1e-6:
        return src.copy()

    h, w = src.shape[:2]
    rotated = rotate_angle(src, angle_deg, expand=True, bg=(0, 0, 0, 0))
    rh, rw = rotated.shape[:2]

    crop_w, crop_h = _largest_rotated_rect(w, h, math.radians(angle_deg))
    crop_w = min(crop_w, rw)
    crop_h = min(crop_h, rh)

    x0 = (rw - crop_w) // 2
    y0 = (rh - crop_h) // 2
    return crop(rotated, x0, y0, x0 + crop_w, y0 + crop_h)


def flip(rgba: np.ndarray, horizontal: bool = True) -> np.ndarray:
    """Flip ``rgba`` horizontally (left-right) or vertically (top-bottom)."""
    src = _ensure_rgba(rgba)
    code = 1 if horizontal else 0
    return np.ascontiguousarray(cv2.flip(src, code))


_RESIZE_METHODS: dict[str, int] = {
    "nearest": cv2.INTER_NEAREST,
    "bilinear": cv2.INTER_LINEAR,
    "bicubic": cv2.INTER_CUBIC,
    "lanczos": cv2.INTER_LANCZOS4,
    "area": cv2.INTER_AREA,
}


def resize(rgba: np.ndarray, width: int, height: int, method: str = "lanczos") -> np.ndarray:
    """Resize ``rgba`` to ``(height, width)`` using the specified interpolation method.

    Supported methods: ``nearest``, ``bilinear``, ``bicubic``, ``lanczos``, ``area``.
    """
    src = _ensure_rgba(rgba)
    tw = max(1, int(round(width)))
    th = max(1, int(round(height)))
    if src.shape[1] == tw and src.shape[0] == th:
        return src.copy()

    interp = _RESIZE_METHODS.get(method.lower())
    if interp is None:
        raise ValueError(f"Unknown resize method: {method!r}. Expected one of {sorted(_RESIZE_METHODS)}")

    # Use premultiplied alpha for smooth interpolation to prevent dark fringing at transparent edges
    if interp in (cv2.INTER_LINEAR, cv2.INTER_CUBIC, cv2.INTER_LANCZOS4, cv2.INTER_AREA) and np.any(src[:, :, 3] < 255):
        a = src[:, :, 3:4].astype(np.float32) / 255.0
        premult = np.concatenate([src[:, :, :3].astype(np.float32) * a, src[:, :, 3:4].astype(np.float32)], axis=-1)
        warped = cv2.resize(premult, (tw, th), interpolation=interp)
        out_a = np.clip(warped[:, :, 3:4], 0.0, 255.0)
        safe_a = np.where(out_a > 1e-3, out_a / 255.0, 1.0)
        rgb = np.where(out_a > 1e-3, warped[:, :, :3] / safe_a, 0.0)
        out = np.empty((th, tw, 4), dtype=np.uint8)
        out[:, :, :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
        out[:, :, 3] = np.clip(np.round(out_a[:, :, 0]), 0, 255).astype(np.uint8)
        return out

    return np.ascontiguousarray(cv2.resize(src, (tw, th), interpolation=interp))


def perspective_correct(
    rgba: np.ndarray,
    src_quad: Sequence[Sequence[float]],
    dst_size: tuple[int, int] | None = None,
) -> np.ndarray:
    """Warp the quadrilateral ``src_quad`` (4 ``(x, y)`` corners: TL, TR, BR, BL) to a rectangle."""
    src = _ensure_rgba(rgba)
    pts = np.asarray(src_quad, dtype=np.float32)
    if pts.shape != (4, 2):
        raise ValueError(f"src_quad must have shape (4, 2), got {pts.shape}")

    if dst_size is None:
        w_top = float(np.linalg.norm(pts[1] - pts[0]))
        w_bot = float(np.linalg.norm(pts[2] - pts[3]))
        h_left = float(np.linalg.norm(pts[3] - pts[0]))
        h_right = float(np.linalg.norm(pts[2] - pts[1]))
        out_w = max(1, int(round(max(w_top, w_bot))))
        out_h = max(1, int(round(max(h_left, h_right))))
    else:
        out_w = max(1, int(round(dst_size[0])))
        out_h = max(1, int(round(dst_size[1])))

    dst = np.array(
        [[0.0, 0.0], [out_w - 1.0, 0.0], [out_w - 1.0, out_h - 1.0], [0.0, out_h - 1.0]],
        dtype=np.float32,
    )
    homography = cv2.getPerspectiveTransform(pts, dst)
    warped = cv2.warpPerspective(
        src,
        homography,
        (out_w, out_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    )
    return np.ascontiguousarray(warped)


def auto_trim_transparent(
    rgba: np.ndarray,
    padding: int = 6,
    alpha_threshold: int = 10,
) -> np.ndarray:
    """Trim transparent borders where ``alpha <= alpha_threshold``, keeping ``padding`` pixels."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    mask = src[:, :, 3] > int(np.clip(alpha_threshold, 0, 254))
    if not np.any(mask):
        return src.copy()

    ys, xs = np.nonzero(mask)
    pad = max(0, int(padding))
    x0 = max(0, int(xs.min()) - pad)
    y0 = max(0, int(ys.min()) - pad)
    x1 = min(w, int(xs.max()) + 1 + pad)
    y1 = min(h, int(ys.max()) + 1 + pad)
    return np.ascontiguousarray(src[y0:y1, x0:x1].copy())
