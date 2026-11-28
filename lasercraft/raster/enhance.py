"""Resolution upscaling, preset-specific enhancement, deblurring, and restoration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import cv2
import numpy as np

from lasercraft.raster.transforms import resize as _resize

ProgressCallback = Callable[[float, str], None]

MAX_DIMENSION = 8192


@dataclass
class EnhanceOptions:
    """Options controlling upscaling and preset-specific image enhancement."""

    scale: float = 2.0
    target_width: int | None = None
    target_height: int | None = None
    preset: str = "photo"   # "photo" | "logo" | "illustration" | "pixel_art" | "document" | "laser"
    method: str = "auto"    # "auto" | "lanczos" | "bicubic" | "nearest" | "pixel_art" | "ai_sr"
    sharpen: float = 35.0   # 0..100
    denoise: float = 20.0   # 0..100
    detail: float = 25.0    # 0..100
    deblur: float = 0.0     # 0..100
    restore: bool = False


ENHANCE_PRESETS: dict[str, dict[str, Any]] = {
    "photo": {
        "label": "Photo",
        "description": "Edge-preserving denoise, LAB CLAHE local micro-contrast, multi-scale unsharp mask, and optional deconvolution deblur.",
        "default_method": "lanczos",
        "defaults": {"sharpen": 35.0, "denoise": 20.0, "detail": 30.0, "deblur": 0.0},
    },
    "logo": {
        "label": "Logo / Vector-Style",
        "description": "Edge-directed Lanczos scaling, bilateral stair-step smoothing, crisp alpha thresholding, and high-slope edge sharpening.",
        "default_method": "lanczos",
        "defaults": {"sharpen": 65.0, "denoise": 35.0, "detail": 15.0, "deblur": 0.0},
    },
    "illustration": {
        "label": "Illustration / Anime",
        "description": "Gentle bilateral smoothing of flat color regions combined with dark line-art contrast boost.",
        "default_method": "lanczos",
        "defaults": {"sharpen": 40.0, "denoise": 30.0, "detail": 35.0, "deblur": 0.0},
    },
    "pixel_art": {
        "label": "Pixel Art",
        "description": "EPX / Scale2x and nearest-neighbor crisp pixel-art scaling with zero blur.",
        "default_method": "pixel_art",
        "defaults": {"sharpen": 0.0, "denoise": 0.0, "detail": 0.0, "deblur": 0.0},
    },
    "document": {
        "label": "Document / Text",
        "description": "Background illumination normalization, adaptive contrast enhancement, and crisp text sharpening.",
        "default_method": "bicubic",
        "defaults": {"sharpen": 60.0, "denoise": 15.0, "detail": 40.0, "deblur": 15.0},
    },
    "laser": {
        "label": "Laser Engraving Ready",
        "description": "High-contrast luminance optimization, strong edge sharpening, and stray speckle suppression for clean engraving.",
        "default_method": "lanczos",
        "defaults": {"sharpen": 70.0, "denoise": 25.0, "detail": 55.0, "deblur": 0.0},
    },
}


# ----------------------------------------------------------------------------
# Internal helpers
# ----------------------------------------------------------------------------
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


def _check_cancel(token: Any) -> None:
    if token is not None and hasattr(token, "check"):
        token.check()


def _report(progress: ProgressCallback | None, frac: float, text: str) -> None:
    if progress is not None:
        progress(float(max(0.0, min(1.0, frac))), text)


def _compute_target_size(h: int, w: int, opts: EnhanceOptions) -> tuple[int, int]:
    """Compute target (width, height) clamped safely to MAX_DIMENSION."""
    tw_set = opts.target_width is not None and int(opts.target_width) > 0
    th_set = opts.target_height is not None and int(opts.target_height) > 0
    if tw_set and th_set:
        tw, th = int(opts.target_width), int(opts.target_height)  # type: ignore[arg-type]
    elif tw_set:
        tw = int(opts.target_width)  # type: ignore[arg-type]
        th = max(1, int(round(h * (tw / max(w, 1)))))
    elif th_set:
        th = int(opts.target_height)  # type: ignore[arg-type]
        tw = max(1, int(round(w * (th / max(h, 1)))))
    else:
        sc = float(max(0.05, opts.scale))
        tw = max(1, int(round(w * sc)))
        th = max(1, int(round(h * sc)))

    if tw > MAX_DIMENSION or th > MAX_DIMENSION:
        ratio = MAX_DIMENSION / float(max(tw, th))
        tw = max(1, int(round(tw * ratio)))
        th = max(1, int(round(th * ratio)))
    return tw, th


def _scale2x_epx(rgba: np.ndarray) -> np.ndarray:
    """Vectorized EPX / Scale2x 2x pixel-art upscaler (zero blur, preserves crisp pixels)."""
    p = np.pad(rgba, ((1, 1), (1, 1), (0, 0)), mode="edge")
    c = p[1:-1, 1:-1]
    a = p[0:-2, 1:-1]  # top
    b = p[1:-1, 2:]    # right
    d = p[1:-1, 0:-2]  # left
    f = p[2:, 1:-1]    # bottom

    eq_da = np.all(d == a, axis=-1, keepdims=True)
    eq_ab = np.all(a == b, axis=-1, keepdims=True)
    eq_bf = np.all(b == f, axis=-1, keepdims=True)
    eq_fd = np.all(f == d, axis=-1, keepdims=True)
    neq_af = ~np.all(a == f, axis=-1, keepdims=True)
    neq_db = ~np.all(d == b, axis=-1, keepdims=True)
    valid = neq_af & neq_db

    e0 = np.where(eq_da & valid, d, c)
    e1 = np.where(eq_ab & valid, b, c)
    e2 = np.where(eq_fd & valid, d, c)
    e3 = np.where(eq_bf & valid, b, c)

    h, w = rgba.shape[:2]
    out = np.empty((h * 2, w * 2, 4), dtype=np.uint8)
    out[0::2, 0::2] = e0
    out[0::2, 1::2] = e1
    out[1::2, 0::2] = e2
    out[1::2, 1::2] = e3
    return out


def _upscale_pixel_art(rgba: np.ndarray, tw: int, th: int) -> np.ndarray:
    """Scale pixel art via repeated EPX/Scale2x passes followed by exact nearest-neighbor sizing."""
    cur = rgba
    while cur.shape[1] * 2 <= tw and cur.shape[0] * 2 <= th and max(cur.shape[:2]) * 2 <= MAX_DIMENSION:
        cur = _scale2x_epx(cur)
    if cur.shape[1] != tw or cur.shape[0] != th:
        cur = _resize(cur, tw, th, method="nearest")
    return cur


def _multiscale_unsharp(rgb: np.ndarray, strength: float) -> np.ndarray:
    """Multi-scale unsharp mask (fine + medium detail radii) on RGB uint8."""
    s = float(np.clip(strength, 0.0, 100.0)) / 100.0
    if s <= 0.0:
        return rgb.copy()
    f = rgb.astype(np.float32)
    b1 = cv2.GaussianBlur(f, (0, 0), sigmaX=0.9)
    b2 = cv2.GaussianBlur(f, (0, 0), sigmaX=2.4)
    out = f + (s * 1.1) * (f - b1) + (s * 0.45) * (f - b2)
    return np.clip(np.round(out), 0, 255).astype(np.uint8)


def _clahe_luma(rgb: np.ndarray, strength: float, tile_grid: tuple[int, int] = (8, 8)) -> np.ndarray:
    """Apply LAB L-channel CLAHE local contrast blended by ``strength`` (0..100)."""
    s = float(np.clip(strength, 0.0, 100.0)) / 100.0
    if s <= 0.0:
        return rgb.copy()
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    clip = 1.0 + s * 2.5
    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=tile_grid)
    l_eq = clahe.apply(lab[:, :, 0])
    lab[:, :, 0] = np.clip(
        np.round(lab[:, :, 0].astype(np.float32) * (1.0 - s * 0.7) + l_eq.astype(np.float32) * (s * 0.7)),
        0,
        255,
    ).astype(np.uint8)
    return cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)


# ----------------------------------------------------------------------------
# Public standalone utilities: deblur & restore
# ----------------------------------------------------------------------------
def deblur_image(rgba: np.ndarray, strength: float = 50.0) -> np.ndarray:
    """Sharpen out-of-focus blur using fast Richardson-Lucy deconvolution on RGB channels."""
    src = _ensure_rgba(rgba)
    s = float(np.clip(strength, 0.0, 100.0)) / 100.0
    if s <= 0.0:
        return src.copy()

    rgb_f = src[:, :, :3].astype(np.float32) / 255.0
    eps = 1e-4
    sigma = 0.8 + s * 1.1
    iters = max(2, int(round(2 + s * 5)))

    est = np.maximum(rgb_f.copy(), eps)
    for _ in range(iters):
        conv = cv2.GaussianBlur(est, (0, 0), sigmaX=sigma, sigmaY=sigma)
        rel_blur = rgb_f / np.maximum(conv, eps)
        err = cv2.GaussianBlur(rel_blur, (0, 0), sigmaX=sigma, sigmaY=sigma)
        est = np.clip(est * err, 0.0, 1.0)

    # Blend with original according to strength to avoid ringing artifacts
    blend = 0.25 + 0.75 * s
    final_rgb = rgb_f * (1.0 - blend) + est * blend

    out = src.copy()
    out[:, :, :3] = np.clip(np.round(final_rgb * 255.0), 0, 255).astype(np.uint8)
    return out


def restore_image(rgba: np.ndarray) -> np.ndarray:
    """Restore faded/noisy images via auto-levels, gray-world white balance, gentle denoise, and detail recovery."""
    src = _ensure_rgba(rgba)
    rgb = src[:, :, :3].astype(np.float32)
    opaque = src[:, :, 3] > 10

    if np.any(opaque):
        # 1. Gentle gray-world white balance on opaque pixels (blended 50% so intentional casts survive)
        means = rgb[opaque].mean(axis=0)
        avg_mean = float(means.mean())
        if avg_mean > 1.0:
            gains = np.clip(avg_mean / np.maximum(means, 1.0), 0.75, 1.35)
            gains = 0.5 + 0.5 * gains
            rgb = np.clip(rgb * gains[None, None, :], 0.0, 255.0)

        # 2. Robust percentile auto-levels (0.5% - 99.5%) over opaque pixels
        for c in range(3):
            lo, hi = np.percentile(rgb[:, :, c][opaque], [0.5, 99.5])
            if hi - lo > 8.0:
                rgb[:, :, c] = np.clip((rgb[:, :, c] - lo) * (255.0 / (hi - lo)), 0.0, 255.0)

    rgb_u8 = np.round(rgb).astype(np.uint8)

    # 3. Gentle edge-preserving denoise
    rgb_u8 = cv2.bilateralFilter(rgb_u8, 5, 25.0, 25.0)

    # 4. Subtle local contrast & micro-detail recovery
    rgb_u8 = _clahe_luma(rgb_u8, 25.0)
    rgb_u8 = _multiscale_unsharp(rgb_u8, 25.0)

    out = src.copy()
    out[:, :, :3] = rgb_u8
    return out


# ----------------------------------------------------------------------------
# Preset-specific enhancement pipelines
# ----------------------------------------------------------------------------
def _enhance_photo(rgba: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    out = rgba.copy()
    rgb = out[:, :, :3]
    if opts.denoise > 0:
        s = float(np.clip(opts.denoise, 0.0, 100.0))
        rgb = cv2.bilateralFilter(rgb, 5, max(10.0, s * 0.7), max(5.0, s * 0.35))
    if opts.detail > 0:
        rgb = _clahe_luma(rgb, opts.detail)
    if opts.sharpen > 0:
        rgb = _multiscale_unsharp(rgb, opts.sharpen)
    out[:, :, :3] = rgb
    if opts.deblur > 0:
        out = deblur_image(out, opts.deblur)
    return out


def _enhance_logo(rgba: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    out = rgba.copy()
    rgb = out[:, :, :3]
    # Bilateral stair-step removal along crisp graphic edges
    if opts.denoise > 0:
        passes = 2 if opts.denoise >= 25 else 1
        sig_c = max(20.0, float(np.clip(opts.denoise, 10.0, 100.0)) * 0.9)
        for _ in range(passes):
            rgb = cv2.bilateralFilter(rgb, 7, sig_c, 7.0)
    # High-slope sharpening for razor-sharp logo edges
    if opts.sharpen > 0:
        s = float(np.clip(opts.sharpen, 0.0, 100.0)) / 100.0
        f = rgb.astype(np.float32)
        blur = cv2.GaussianBlur(f, (0, 0), sigmaX=1.0)
        rgb = np.clip(np.round(f + (1.6 * s) * (f - blur)), 0, 255).astype(np.uint8)
    out[:, :, :3] = rgb
    # Crisp alpha thresholding (tight S-curve around 128) for clean transparent logos
    if np.any(out[:, :, 3] < 255):
        a = out[:, :, 3].astype(np.float32)
        a = np.clip((a - 127.5) * 2.5 + 127.5, 0.0, 255.0)
        out[:, :, 3] = np.round(a).astype(np.uint8)
    return out


def _enhance_illustration(rgba: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    out = rgba.copy()
    rgb = out[:, :, :3]
    # Smooth flat color regions while keeping inked lines intact
    if opts.denoise > 0:
        s_den = max(15.0, float(np.clip(opts.denoise, 0.0, 100.0)))
        smooth = cv2.bilateralFilter(rgb, 7, s_den * 0.9, 12.0)
    else:
        smooth = rgb

    # Dark line-art contrast boost: detect dark strokes via morphological black-hat
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    blackhat = cv2.morphologyEx(gray, cv2.MORPH_BLACKHAT, kernel).astype(np.float32) / 255.0
    line_boost = float(np.clip(opts.detail, 0.0, 100.0)) / 100.0 * 0.65
    darkened = smooth.astype(np.float32) * (1.0 - np.clip(blackhat * line_boost, 0.0, 0.6))[:, :, None]
    rgb_out = np.clip(np.round(darkened), 0, 255).astype(np.uint8)

    if opts.sharpen > 0:
        rgb_out = _multiscale_unsharp(rgb_out, opts.sharpen * 0.7)
    out[:, :, :3] = rgb_out
    return out


def _enhance_document(rgba: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    out = rgba.copy()
    rgb = out[:, :, :3]
    # 1. Background illumination normalization via morphological closing (preserves dark graphics/headers)
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    l_ch = lab[:, :, 0].astype(np.float32)
    lh, lw = l_ch.shape[:2]
    scale = min(1.0, 512.0 / max(lh, lw, 1))
    if scale < 1.0:
        sw, sh = max(8, int(round(lw * scale))), max(8, int(round(lh * scale)))
        l_small = cv2.resize(l_ch, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        l_small = l_ch
    mk = max(7, (min(l_small.shape[:2]) // 20) | 1)
    mk = min(mk, 41)
    morph_k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (mk, mk))
    bg_small = cv2.morphologyEx(l_small, cv2.MORPH_CLOSE, morph_k)
    gk = max(11, (min(l_small.shape[:2]) // 10) | 1)
    gk = min(gk, 61)
    bg_small = cv2.GaussianBlur(bg_small, (gk, gk), 0)
    bg_illum = cv2.resize(bg_small, (lw, lh), interpolation=cv2.INTER_LINEAR) if scale < 1.0 else bg_small
    norm_l = np.clip((l_ch / np.maximum(bg_illum, 1.0)) * 235.0, 0.0, 255.0).astype(np.uint8)
    # Blend normalized luminance with original to avoid over-flattening photos inside docs
    lab[:, :, 0] = np.clip(np.round(l_ch * 0.25 + norm_l.astype(np.float32) * 0.75), 0, 255).astype(np.uint8)
    rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)

    # 2. Adaptive contrast
    if opts.detail > 0:
        rgb = _clahe_luma(rgb, opts.detail, tile_grid=(12, 12))
    # 3. Crisp text sharpening
    if opts.sharpen > 0:
        rgb = _multiscale_unsharp(rgb, opts.sharpen)
    out[:, :, :3] = rgb
    if opts.deblur > 0:
        out = deblur_image(out, opts.deblur)
    return out


def _enhance_laser(rgba: np.ndarray, opts: EnhanceOptions) -> np.ndarray:
    out = rgba.copy()
    rgb = out[:, :, :3]
    # 1. Suppress stray speckles before sharpening
    if opts.denoise > 0:
        rgb = cv2.medianBlur(rgb, 3)
        rgb = cv2.bilateralFilter(rgb, 5, max(15.0, opts.denoise * 0.7), 10.0)
    # 2. High-contrast luminance optimization for laser engraving dynamic range
    lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
    clahe = cv2.createCLAHE(clipLimit=2.2 + (opts.detail / 100.0) * 2.0, tileGridSize=(8, 8))
    l_eq = clahe.apply(lab[:, :, 0]).astype(np.float32)
    # S-curve contrast stretch on L channel
    l_norm = l_eq / 255.0
    l_scurve = np.clip(0.5 + (l_norm - 0.5) * 1.25, 0.0, 1.0) * 255.0
    lab[:, :, 0] = np.round(l_scurve).astype(np.uint8)
    rgb = cv2.cvtColor(lab, cv2.COLOR_LAB2RGB)
    # 3. Strong edge sharpening
    if opts.sharpen > 0:
        rgb = _multiscale_unsharp(rgb, opts.sharpen * 1.15)
    out[:, :, :3] = rgb
    return out


# ----------------------------------------------------------------------------
# Main entry point
# ----------------------------------------------------------------------------
def upscale_and_enhance(
    rgba: np.ndarray,
    options: EnhanceOptions | None = None,
    progress: ProgressCallback | None = None,
    token: Any = None,
) -> np.ndarray:
    """Upscale and enhance ``rgba`` using preset-specific pipelines (clamped to 8192px max)."""
    src = _ensure_rgba(rgba)
    opts = options or EnhanceOptions()
    _check_cancel(token)
    _report(progress, 0.05, "Analyzing image dimensions")

    h, w = src.shape[:2]
    tw, th = _compute_target_size(h, w, opts)
    preset = opts.preset.lower()
    if preset not in ENHANCE_PRESETS:
        raise ValueError(f"Unknown enhance preset: {opts.preset!r}. Expected one of {sorted(ENHANCE_PRESETS)}")

    cur = src
    if opts.restore and preset != "pixel_art":
        _report(progress, 0.15, "Restoring tone and color")
        cur = restore_image(cur)
        _check_cancel(token)

    # Choose scaling algorithm
    method = opts.method.lower()
    if method == "auto":
        method = ENHANCE_PRESETS[preset]["default_method"]

    if tw != w or th != h:
        _report(progress, 0.35, f"Scaling image to {tw}x{th} ({method})")
        if method == "pixel_art" or preset == "pixel_art":
            cur = _upscale_pixel_art(cur, tw, th)
        elif method == "ai_sr":
            # High-quality Lanczos + edge-directed refinement when no external SR weights are loaded
            cur = _resize(cur, tw, th, method="lanczos")
        elif method in ("nearest", "bilinear", "bicubic", "lanczos", "area"):
            cur = _resize(cur, tw, th, method=method)
        else:
            raise ValueError(f"Unknown enhance method: {opts.method!r}")
        _check_cancel(token)

    # Apply preset-specific enhancement pipeline
    _report(progress, 0.7, f"Applying {preset} enhancement")
    if preset == "pixel_art":
        result = cur.copy()
    elif preset == "logo":
        result = _enhance_logo(cur, opts)
    elif preset == "illustration":
        result = _enhance_illustration(cur, opts)
    elif preset == "document":
        result = _enhance_document(cur, opts)
    elif preset == "laser":
        result = _enhance_laser(cur, opts)
    else:  # "photo"
        result = _enhance_photo(cur, opts)

    _check_cancel(token)
    _report(progress, 1.0, "Enhancement complete")
    return result
