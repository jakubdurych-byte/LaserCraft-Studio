"""Non-destructive raster image adjustments for LaserCraft Studio 2.0.

All operations accept an ``(H, W, 4)`` ``uint8`` RGBA array and return a new
``(H, W, 4)`` ``uint8`` RGBA array, preserving the alpha channel unless an
adjustment explicitly modifies it (e.g. ``threshold`` with
``transparent_white=True``).
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

import cv2
import numpy as np

try:
    from scipy.interpolate import PchipInterpolator
except ImportError:  # pragma: no cover - fallback when scipy is absent
    PchipInterpolator = None  # type: ignore[assignment]


# ----------------------------------------------------------------------------
# Adjustment specifications (UI metadata + defaults)
# ----------------------------------------------------------------------------
ADJUSTMENT_SPECS: dict[str, dict[str, Any]] = {
    "basic": {
        "label": "Basic Tone & Color",
        "defaults": {
            "brightness": 0.0,    # -100..100
            "contrast": 0.0,      # -100..100
            "exposure": 0.0,      # -3.0..3.0 EV
            "gamma": 1.0,         # 0.2..3.0
            "saturation": 0.0,    # -100..100
            "vibrance": 0.0,      # -100..100
            "hue": 0.0,           # -180..180 deg
            "temperature": 0.0,   # -100..100
            "tint": 0.0,          # -100..100
        },
    },
    "shadows_highlights": {
        "label": "Shadows & Highlights",
        "defaults": {
            "shadows": 0.0,       # -100..100
            "highlights": 0.0,    # -100..100
        },
    },
    "levels": {
        "label": "Levels",
        "defaults": {
            "black": 0,           # 0..254
            "mid": 1.0,           # 0.1..5.0 gamma
            "white": 255,         # 1..255
            "out_black": 0,       # 0..255
            "out_white": 255,     # 0..255
            "channel": "rgb",     # "rgb" | "r" | "g" | "b"
        },
    },
    "curves": {
        "label": "Curves",
        "defaults": {
            "rgb": [(0, 0), (255, 255)],
            "r": [(0, 0), (255, 255)],
            "g": [(0, 0), (255, 255)],
            "b": [(0, 0), (255, 255)],
        },
    },
    "color_balance": {
        "label": "Color Balance",
        "defaults": {
            "shadows": (0.0, 0.0, 0.0),     # (r, g, b) in -100..100
            "midtones": (0.0, 0.0, 0.0),    # (r, g, b) in -100..100
            "highlights": (0.0, 0.0, 0.0),  # (r, g, b) in -100..100
        },
    },
    "selective_color": {
        "label": "Selective Color (HSL)",
        "defaults": {
            "target_hue": 0.0,    # 0..360 deg
            "hue_range": 40.0,    # 10..120 deg
            "hue_shift": 0.0,     # -180..180 deg
            "sat_shift": 0.0,     # -100..100
            "lum_shift": 0.0,     # -100..100
        },
    },
    "sharpen": {
        "label": "Sharpen (Unsharp Mask)",
        "defaults": {
            "amount": 1.0,        # 0.0..3.0
            "radius": 1.5,        # 0.5..10.0
            "threshold": 0,       # 0..50
        },
    },
    "gaussian_blur": {
        "label": "Gaussian Blur",
        "defaults": {
            "radius": 2.0,        # 0.0..50.0
        },
    },
    "motion_blur": {
        "label": "Motion Blur",
        "defaults": {
            "length": 15,         # 1..100
            "angle": 0.0,         # 0..360 deg
        },
    },
    "noise_reduction": {
        "label": "Noise Reduction",
        "defaults": {
            "strength": 35.0,     # 0..100
            "method": "bilateral",  # "bilateral" | "nlm" | "median"
        },
    },
    "grain": {
        "label": "Film Grain",
        "defaults": {
            "amount": 20.0,       # 0..100
            "monochrome": True,
            "seed": None,
        },
    },
    "lens_correction": {
        "label": "Lens Correction",
        "defaults": {
            "distortion": 0.0,    # -50..50 (negative = barrel fix, positive = pincushion fix)
            "ca_red": 0.0,        # -10..10 px chromatic aberration red radial shift
            "ca_blue": 0.0,       # -10..10 px chromatic aberration blue radial shift
            "vignette_fix": 0.0,  # -50..50 corner brightening/darkening
        },
    },
    "vignette": {
        "label": "Vignette",
        "defaults": {
            "amount": -40.0,      # -100..100 (negative darkens, positive lightens)
            "midpoint": 0.5,      # 0.1..0.9
            "feather": 0.5,       # 0.1..1.0
        },
    },
    "threshold": {
        "label": "Threshold (B&W)",
        "defaults": {
            "value": 128,             # 0..255
            "adaptive": False,
            "transparent_white": False,
            "despeckle": 0,           # 0..10
        },
    },
    "posterize": {
        "label": "Posterize",
        "defaults": {
            "levels": 6,          # 2..32
        },
    },
    "grayscale": {
        "label": "Grayscale",
        "defaults": {
            "weights": (0.2126, 0.7152, 0.0722),
        },
    },
    "sepia": {
        "label": "Sepia",
        "defaults": {
            "strength": 100.0,    # 0..100
        },
    },
    "invert": {
        "label": "Invert",
        "defaults": {},
    },
}


# ----------------------------------------------------------------------------
# Internal helpers
# ----------------------------------------------------------------------------
def _ensure_rgba(img: np.ndarray) -> np.ndarray:
    """Return a contiguous ``(H, W, 4)`` uint8 view/copy of ``img``."""
    arr = np.asarray(img)
    if arr.ndim < 2 or arr.shape[0] == 0 or arr.shape[1] == 0:
        raise ValueError(f"Expected non-empty 2D, RGB, or RGBA image array, got shape {arr.shape}")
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
    raise ValueError(f"Expected 2D, RGB, or RGBA image array, got shape {arr.shape}")


def _pack_rgba(rgb_float01: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Pack a float RGB array in [0, 1] and uint8 alpha into a new RGBA array."""
    h, w = alpha.shape[:2]
    out = np.empty((h, w, 4), dtype=np.uint8)
    np.clip(rgb_float01 * 255.0 + 0.5, 0.0, 255.0, out=rgb_float01)
    out[:, :, :3] = rgb_float01.astype(np.uint8)
    out[:, :, 3] = alpha
    return out


def _rgb_to_hsv_float(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Convert float32 RGB in [0, 1] to (H in [0, 360), S in [0, 1], V in [0, 1])."""
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc

    zero = np.float32(0.0)
    one = np.float32(1.0)
    h = np.zeros_like(maxc, dtype=np.float32)
    nz = delta > np.float32(1e-6)
    inv_d = np.where(nz, one / np.where(nz, delta, one), zero).astype(np.float32)

    r_max = nz & (maxc == r)
    g_max = nz & (maxc == g) & ~r_max
    b_max = nz & ~r_max & ~g_max

    h = np.where(r_max, np.float32(60.0) * (((g - b) * inv_d) % np.float32(6.0)), h)
    h = np.where(g_max, np.float32(60.0) * (((b - r) * inv_d) + np.float32(2.0)), h)
    h = np.where(b_max, np.float32(60.0) * (((r - g) * inv_d) + np.float32(4.0)), h)
    h = np.mod(h, np.float32(360.0)).astype(np.float32)

    s = np.where(maxc > np.float32(1e-6), delta / np.where(maxc > np.float32(1e-6), maxc, one), zero).astype(np.float32)
    return h, s, maxc


def _hsv_to_rgb_float(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Convert H in [0, 360), S in [0, 1], V in [0, 1] to float32 RGB in [0, 1]."""
    h = np.mod(h, 360.0)
    s = np.clip(s, 0.0, 1.0)
    v = np.clip(v, 0.0, 1.0)

    c = v * s
    hp = h / 60.0
    x = c * (1.0 - np.abs(np.mod(hp, 2.0) - 1.0))
    m = v - c

    sector = np.floor(hp).astype(np.int32) % 6
    z = np.zeros_like(c)

    r = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [c, x, z, z, x, c])
    g = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [x, c, c, x, z, z])
    b = np.select([sector == 0, sector == 1, sector == 2, sector == 3, sector == 4, sector == 5], [z, z, x, c, c, x])

    return np.stack([r + m, g + m, b + m], axis=-1).astype(np.float32)


def _build_curve_lut(points: Sequence[Sequence[float]]) -> np.ndarray:
    """Build a 256-entry uint8 LUT from control points ``[(x, y), ...]`` in 0..255."""
    if not points or len(points) < 2:
        return np.arange(256, dtype=np.uint8)

    pts = sorted(((float(np.clip(p[0], 0.0, 255.0)), float(np.clip(p[1], 0.0, 255.0))) for p in points), key=lambda p: p[0])
    # Deduplicate x values (keep last y for identical x)
    dedup_x: list[float] = []
    dedup_y: list[float] = []
    for x, y in pts:
        if dedup_x and abs(x - dedup_x[-1]) < 1e-6:
            dedup_y[-1] = y
        else:
            dedup_x.append(x)
            dedup_y.append(y)

    if len(dedup_x) < 2:
        return np.full(256, int(round(dedup_y[0])), dtype=np.uint8)

    xs = np.array(dedup_x, dtype=np.float64)
    ys = np.array(dedup_y, dtype=np.float64)
    grid = np.arange(256, dtype=np.float64)

    if PchipInterpolator is not None and len(xs) >= 2:
        interp = PchipInterpolator(xs, ys, extrapolate=True)
        vals = interp(grid)
        # Clamp outside the first/last control points to their endpoint values
        vals = np.where(grid < xs[0], ys[0], vals)
        vals = np.where(grid > xs[-1], ys[-1], vals)
    else:
        vals = np.interp(grid, xs, ys)

    return np.clip(np.round(vals), 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------
# Individual adjustments
# ----------------------------------------------------------------------------
def adjust_basic(
    rgba: np.ndarray,
    *,
    brightness: float = 0.0,
    contrast: float = 0.0,
    exposure: float = 0.0,
    gamma: float = 1.0,
    saturation: float = 0.0,
    vibrance: float = 0.0,
    hue: float = 0.0,
    temperature: float = 0.0,
    tint: float = 0.0,
) -> np.ndarray:
    """Apply basic tonal and color adjustments in a single float32 pass."""
    src = _ensure_rgba(rgba)
    if (
        brightness == 0.0
        and contrast == 0.0
        and exposure == 0.0
        and abs(gamma - 1.0) < 1e-6
        and saturation == 0.0
        and vibrance == 0.0
        and hue == 0.0
        and temperature == 0.0
        and tint == 0.0
    ):
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    alpha = src[:, :, 3]

    # Exposure (EV stops)
    if exposure != 0.0:
        ev = float(np.clip(exposure, -3.0, 3.0))
        rgb *= float(2.0 ** ev)

    # Temperature (warm/cool) & Tint (green/magenta)
    if temperature != 0.0 or tint != 0.0:
        t = float(np.clip(temperature, -100.0, 100.0)) / 100.0
        ti = float(np.clip(tint, -100.0, 100.0)) / 100.0
        rgb[:, :, 0] *= 1.0 + 0.18 * t + 0.08 * ti
        rgb[:, :, 1] *= 1.0 - 0.12 * ti
        rgb[:, :, 2] *= 1.0 - 0.18 * t + 0.08 * ti

    # Brightness (-100..100)
    if brightness != 0.0:
        b = float(np.clip(brightness, -100.0, 100.0)) / 100.0
        rgb += b * 0.5

    # Contrast (-100..100)
    if contrast != 0.0:
        c = float(np.clip(contrast, -100.0, 100.0)) / 100.0
        factor = (1.0 + c) / (1.0 - 0.95 * c) if c >= 0 else (1.0 + c)
        rgb = (rgb - 0.5) * factor + 0.5

    np.clip(rgb, 0.0, 1.0, out=rgb)

    # Gamma (0.2..3.0; >1 brightens midtones, <1 darkens midtones)
    if abs(gamma - 1.0) > 1e-6:
        g = float(np.clip(gamma, 0.2, 3.0))
        rgb = np.power(rgb, 1.0 / g)

    # Hue / Saturation / Vibrance (unified path avoids discontinuity at hue=0)
    if hue != 0.0:
        h, s, v = _rgb_to_hsv_float(rgb)
        h = np.mod(h + np.float32(hue), np.float32(360.0))
        rgb = _hsv_to_rgb_float(h, s, v)
    if saturation != 0.0 or vibrance != 0.0:
        luma = (0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2])[:, :, None]
        if vibrance != 0.0:
            vib = float(np.clip(vibrance, -100.0, 100.0)) / 100.0
            maxc = rgb.max(axis=2, keepdims=True)
            minc = rgb.min(axis=2, keepdims=True)
            cur_sat = maxc - minc
            weight = (1.0 - cur_sat) * vib
            rgb = luma + (rgb - luma) * (1.0 + weight)
        if saturation != 0.0:
            sat_f = 1.0 + float(np.clip(saturation, -100.0, 100.0)) / 100.0
            rgb = luma + (rgb - luma) * sat_f

    return _pack_rgba(rgb, alpha)


def adjust_shadows_highlights(
    rgba: np.ndarray,
    *,
    shadows: float = 0.0,
    highlights: float = 0.0,
) -> np.ndarray:
    """Recover or deepen shadows and highlights smoothly via luminance masks."""
    src = _ensure_rgba(rgba)
    if shadows == 0.0 and highlights == 0.0:
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    alpha = src[:, :, 3]

    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    # Smooth local luminance for halo-free tonal recovery
    ksize = max(3, int(min(src.shape[:2]) * 0.03) | 1)
    ksize = min(ksize, 51)
    smooth_luma = cv2.GaussianBlur(luma, (ksize, ksize), 0)

    s_val = float(np.clip(shadows, -100.0, 100.0)) / 100.0
    h_val = float(np.clip(highlights, -100.0, 100.0)) / 100.0

    shadow_mask = np.power(1.0 - np.clip(smooth_luma, 0.0, 1.0), 2.0)
    highlight_mask = np.power(np.clip(smooth_luma, 0.0, 1.0), 2.0)

    gain = np.ones_like(luma)
    if s_val != 0.0:
        # Lift shadows with a gentle gamma-like curve
        gain += s_val * 0.65 * shadow_mask
    if h_val != 0.0:
        gain += h_val * 0.55 * highlight_mask

    rgb = rgb * gain[:, :, None]
    if s_val > 0.0:
        # Slight black-floor lift for deep shadows
        rgb += (s_val * 0.06 * shadow_mask)[:, :, None]
    if h_val < 0.0:
        # Pull bright highlights back smoothly
        rgb += (h_val * 0.08 * highlight_mask)[:, :, None]

    return _pack_rgba(rgb, alpha)


def adjust_levels(
    rgba: np.ndarray,
    *,
    black: int = 0,
    mid: float = 1.0,
    white: int = 255,
    out_black: int = 0,
    out_white: int = 255,
    channel: str = "rgb",
) -> np.ndarray:
    """Remap tonal levels (input black/mid/white and output black/white)."""
    src = _ensure_rgba(rgba)
    b_in = int(np.clip(black, 0, 254))
    w_in = int(np.clip(white, b_in + 1, 255))
    gamma = float(np.clip(mid, 0.1, 5.0))
    b_out = int(np.clip(out_black, 0, 255))
    w_out = int(np.clip(out_white, 0, 255))

    x = np.arange(256, dtype=np.float32)
    norm = np.clip((x - b_in) / float(w_in - b_in), 0.0, 1.0)
    norm = np.power(norm, 1.0 / gamma)
    lut = np.clip(np.round(b_out + norm * (w_out - b_out)), 0, 255).astype(np.uint8)

    out = src.copy()
    ch = channel.lower()
    if ch == "rgb":
        out[:, :, :3] = lut[src[:, :, :3]]
    elif ch == "r":
        out[:, :, 0] = lut[src[:, :, 0]]
    elif ch == "g":
        out[:, :, 1] = lut[src[:, :, 1]]
    elif ch == "b":
        out[:, :, 2] = lut[src[:, :, 2]]
    else:
        raise ValueError(f"Unknown levels channel: {channel!r}")
    return out


def adjust_curves(
    rgba: np.ndarray,
    *,
    rgb: Sequence[Sequence[float]] | None = None,
    r: Sequence[Sequence[float]] | None = None,
    g: Sequence[Sequence[float]] | None = None,
    b: Sequence[Sequence[float]] | None = None,
    points: Sequence[Sequence[float]] | None = None,
) -> np.ndarray:
    """Apply smooth monotone cubic tone curves to RGB and/or individual channels."""
    src = _ensure_rgba(rgba)
    out = src.copy()

    master = rgb if rgb is not None else points
    if master is not None:
        lut = _build_curve_lut(master)
        out[:, :, :3] = lut[out[:, :, :3]]
    if r is not None:
        out[:, :, 0] = _build_curve_lut(r)[out[:, :, 0]]
    if g is not None:
        out[:, :, 1] = _build_curve_lut(g)[out[:, :, 1]]
    if b is not None:
        out[:, :, 2] = _build_curve_lut(b)[out[:, :, 2]]
    return out


def adjust_color_balance(
    rgba: np.ndarray,
    *,
    shadows: Sequence[float] = (0.0, 0.0, 0.0),
    midtones: Sequence[float] = (0.0, 0.0, 0.0),
    highlights: Sequence[float] = (0.0, 0.0, 0.0),
) -> np.ndarray:
    """Shift RGB color balance independently in shadows, midtones, and highlights."""
    src = _ensure_rgba(rgba)
    sh = np.clip(np.asarray(shadows, dtype=np.float32), -100.0, 100.0) / 100.0
    md = np.clip(np.asarray(midtones, dtype=np.float32), -100.0, 100.0) / 100.0
    hi = np.clip(np.asarray(highlights, dtype=np.float32), -100.0, 100.0) / 100.0
    if not (np.any(sh) or np.any(md) or np.any(hi)):
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    alpha = src[:, :, 3]

    luma = 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]
    w_sh = np.clip(1.0 - luma * 2.0, 0.0, 1.0)
    w_hi = np.clip((luma - 0.5) * 2.0, 0.0, 1.0)
    w_md = 1.0 - np.abs(luma - 0.5) * 2.0
    w_md = np.clip(w_md, 0.0, 1.0)

    delta = (
        w_sh[:, :, None] * sh[None, None, :]
        + w_md[:, :, None] * md[None, None, :]
        + w_hi[:, :, None] * hi[None, None, :]
    ) * 0.35

    rgb = rgb + delta
    return _pack_rgba(rgb, alpha)


def adjust_selective_color(
    rgba: np.ndarray,
    *,
    target_hue: float = 0.0,
    hue_range: float = 40.0,
    hue_shift: float = 0.0,
    sat_shift: float = 0.0,
    lum_shift: float = 0.0,
) -> np.ndarray:
    """Shift hue, saturation, and luminance within a selected hue band."""
    src = _ensure_rgba(rgba)
    if hue_shift == 0.0 and sat_shift == 0.0 and lum_shift == 0.0:
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    alpha = src[:, :, 3]

    h, s, v = _rgb_to_hsv_float(rgb)
    t_hue = float(target_hue) % 360.0
    half_range = float(np.clip(hue_range, 10.0, 120.0)) * 0.5

    # Circular angular distance in [0, 180]
    dist = np.abs(((h - t_hue + 180.0) % 360.0) - 180.0)
    # Smooth cosine falloff
    weight = np.where(dist < half_range, 0.5 * (1.0 + np.cos(np.pi * dist / half_range)), 0.0)
    # Suppress near-achromatic pixels so grays are untouched
    weight *= np.clip(s * 4.0, 0.0, 1.0)

    h_new = np.mod(h + weight * float(np.clip(hue_shift, -180.0, 180.0)), 360.0)
    s_new = np.clip(s * (1.0 + weight * float(np.clip(sat_shift, -100.0, 100.0)) / 100.0), 0.0, 1.0)
    v_new = np.clip(v + weight * float(np.clip(lum_shift, -100.0, 100.0)) / 100.0 * 0.5, 0.0, 1.0)

    rgb_out = _hsv_to_rgb_float(h_new, s_new, v_new)
    return _pack_rgba(rgb_out, alpha)


def adjust_sharpen(
    rgba: np.ndarray,
    *,
    amount: float = 1.0,
    radius: float = 1.5,
    threshold: int = 0,
) -> np.ndarray:
    """Unsharp-mask sharpening with optional edge threshold."""
    src = _ensure_rgba(rgba)
    amt = float(np.clip(amount, 0.0, 3.0))
    rad = float(np.clip(radius, 0.5, 10.0))
    thr = int(np.clip(threshold, 0, 50))
    if amt <= 0.0:
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32)
    blurred = cv2.GaussianBlur(rgb, (0, 0), sigmaX=rad, sigmaY=rad)
    diff = rgb - blurred
    if thr > 0:
        mask = (np.abs(diff) >= float(thr)).astype(np.float32)
        diff *= mask
    sharpened = np.clip(rgb + amt * diff, 0.0, 255.0).astype(np.uint8)

    out = src.copy()
    out[:, :, :3] = sharpened
    return out


def adjust_gaussian_blur(rgba: np.ndarray, *, radius: float = 2.0) -> np.ndarray:
    """Apply Gaussian blur to RGB channels while preserving alpha."""
    src = _ensure_rgba(rgba)
    rad = float(np.clip(radius, 0.0, 50.0))
    if rad <= 0.0:
        return src.copy()

    out = src.copy()
    out[:, :, :3] = cv2.GaussianBlur(src[:, :, :3], (0, 0), sigmaX=rad, sigmaY=rad)
    return out


def adjust_motion_blur(rgba: np.ndarray, *, length: int = 15, angle: float = 0.0) -> np.ndarray:
    """Apply directional linear motion blur to RGB channels."""
    src = _ensure_rgba(rgba)
    klen = int(np.clip(length, 1, 100))
    if klen <= 1:
        return src.copy()

    ksize = klen if (klen % 2 == 1) else klen + 1
    kernel = np.zeros((ksize, ksize), dtype=np.float32)
    kernel[ksize // 2, :] = 1.0
    if angle % 360.0 != 0.0:
        center = (ksize / 2.0 - 0.5, ksize / 2.0 - 0.5)
        rot = cv2.getRotationMatrix2D(center, float(angle), 1.0)
        kernel = cv2.warpAffine(kernel, rot, (ksize, ksize), flags=cv2.INTER_LINEAR)
    ksum = float(kernel.sum())
    if ksum > 0:
        kernel /= ksum

    out = src.copy()
    out[:, :, :3] = cv2.filter2D(src[:, :, :3], -1, kernel, borderType=cv2.BORDER_REPLICATE)
    return out


def adjust_noise_reduction(
    rgba: np.ndarray,
    *,
    strength: float = 35.0,
    method: str = "bilateral",
) -> np.ndarray:
    """Reduce noise using bilateral, non-local means (``nlm``), or ``median`` filtering."""
    src = _ensure_rgba(rgba)
    s = float(np.clip(strength, 0.0, 100.0))
    if s <= 0.0:
        return src.copy()

    rgb = src[:, :, :3]
    m = method.lower()
    if m == "bilateral":
        d = max(5, int(round(5 + s * 0.08)) | 1)
        sigma_color = max(10.0, s * 1.2)
        sigma_space = max(5.0, s * 0.5)
        denoised = cv2.bilateralFilter(rgb, d, sigma_color, sigma_space)
    elif m == "nlm":
        h_luma = max(1.0, s * 0.18)
        h_color = max(1.0, s * 0.18)
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        denoised_bgr = cv2.fastNlMeansDenoisingColored(bgr, None, h_luma, h_color, 7, 21)
        denoised = cv2.cvtColor(denoised_bgr, cv2.COLOR_BGR2RGB)
    elif m == "median":
        k = max(3, int(round(3 + (s / 100.0) * 8)) | 1)
        denoised = cv2.medianBlur(rgb, k)
    else:
        raise ValueError(f"Unknown noise_reduction method: {method!r}")

    out = src.copy()
    out[:, :, :3] = denoised
    return out


def adjust_grain(
    rgba: np.ndarray,
    *,
    amount: float = 20.0,
    monochrome: bool = True,
    seed: int | None = None,
) -> np.ndarray:
    """Add film-style Gaussian grain to RGB channels."""
    src = _ensure_rgba(rgba)
    amt = float(np.clip(amount, 0.0, 100.0))
    if amt <= 0.0:
        return src.copy()

    rng = np.random.default_rng(seed)
    h, w = src.shape[:2]
    sigma = amt * 0.65
    if monochrome:
        noise = rng.normal(0.0, sigma, size=(h, w, 1)).astype(np.float32)
    else:
        noise = rng.normal(0.0, sigma, size=(h, w, 3)).astype(np.float32)

    out = src.copy()
    rgb = np.clip(src[:, :, :3].astype(np.float32) + noise, 0.0, 255.0).astype(np.uint8)
    out[:, :, :3] = rgb
    return out


def adjust_vignette(
    rgba: np.ndarray,
    *,
    amount: float = -40.0,
    midpoint: float = 0.5,
    feather: float = 0.5,
) -> np.ndarray:
    """Apply a radial vignette (negative darkens edges, positive lightens edges)."""
    src = _ensure_rgba(rgba)
    amt = float(np.clip(amount, -100.0, 100.0)) / 100.0
    if amt == 0.0:
        return src.copy()

    mp = float(np.clip(midpoint, 0.1, 0.9))
    ft = float(np.clip(feather, 0.1, 1.0))

    h, w = src.shape[:2]
    nx = (np.arange(w, dtype=np.float32) - (w - 1) * 0.5) / max(w * 0.5, 1.0)
    ny = (np.arange(h, dtype=np.float32) - (h - 1) * 0.5) / max(h * 0.5, 1.0)
    r = np.sqrt(nx[None, :] * nx[None, :] + ny[:, None] * ny[:, None]) / np.float32(np.sqrt(2.0))  # 0 at center, 1 at corners

    # Smooth transition centered at midpoint with width controlled by feather
    lo = max(0.0, mp - ft * 0.5)
    hi = min(1.2, mp + ft * 0.5)
    t = np.clip((r - lo) / max(hi - lo, 1e-5), 0.0, 1.0)
    falloff = t * t * (3.0 - 2.0 * t)  # smoothstep

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    if amt < 0.0:
        rgb *= (1.0 + amt * falloff)[:, :, None]
    else:
        rgb = rgb + (1.0 - rgb) * (amt * falloff)[:, :, None]

    return _pack_rgba(rgb, src[:, :, 3])


def adjust_threshold(
    rgba: np.ndarray,
    *,
    value: int = 128,
    adaptive: bool = False,
    transparent_white: bool = False,
    despeckle: int = 0,
) -> np.ndarray:
    """Convert image to crisp black-and-white with optional adaptive threshold & despeckle."""
    src = _ensure_rgba(rgba)
    gray = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2GRAY)

    if adaptive:
        block = max(11, (min(src.shape[:2]) // 20) | 1)
        block = min(block, 99)
        c_offset = (128 - int(np.clip(value, 0, 255))) * 0.15
        bw = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block, c_offset
        )
    else:
        thr = int(np.clip(value, 0, 255))
        _, bw = cv2.threshold(gray, thr, 255, cv2.THRESH_BINARY)

    dsp = int(np.clip(despeckle, 0, 10))
    if dsp > 0:
        k = (dsp * 2) + 1
        bw = cv2.medianBlur(bw, k)

    out = np.empty_like(src)
    out[:, :, 0] = bw
    out[:, :, 1] = bw
    out[:, :, 2] = bw
    if transparent_white:
        out[:, :, 3] = np.where(bw > 127, 0, src[:, :, 3]).astype(np.uint8)
    else:
        out[:, :, 3] = src[:, :, 3]
    return out


def adjust_posterize(rgba: np.ndarray, *, levels: int = 6) -> np.ndarray:
    """Quantize RGB channels to ``levels`` discrete tonal steps (2..32)."""
    src = _ensure_rgba(rgba)
    lv = int(np.clip(levels, 2, 32))
    x = np.arange(256, dtype=np.float32)
    lut = np.round(np.floor(x / 256.0 * lv) * (255.0 / (lv - 1))).astype(np.uint8)

    out = src.copy()
    out[:, :, :3] = lut[src[:, :, :3]]
    return out


def adjust_grayscale(
    rgba: np.ndarray,
    *,
    weights: Sequence[float] | None = None,
) -> np.ndarray:
    """Convert RGB to luminance grayscale using optional ``(wr, wg, wb)`` weights."""
    src = _ensure_rgba(rgba)
    if weights is None:
        wr, wg, wb = 0.2126, 0.7152, 0.0722
    else:
        wr, wg, wb = (float(weights[0]), float(weights[1]), float(weights[2]))
        total = wr + wg + wb
        if abs(total) > 1e-6:
            wr, wg, wb = wr / total, wg / total, wb / total

    rgb = src[:, :, :3].astype(np.float32)
    gray = np.clip(np.round(rgb[:, :, 0] * wr + rgb[:, :, 1] * wg + rgb[:, :, 2] * wb), 0, 255).astype(np.uint8)

    out = src.copy()
    out[:, :, 0] = gray
    out[:, :, 1] = gray
    out[:, :, 2] = gray
    return out


def adjust_sepia(rgba: np.ndarray, *, strength: float = 100.0) -> np.ndarray:
    """Apply classic warm sepia toning blended by ``strength`` (0..100)."""
    src = _ensure_rgba(rgba)
    s = float(np.clip(strength, 0.0, 100.0)) / 100.0
    if s <= 0.0:
        return src.copy()

    rgb = src[:, :, :3].astype(np.float32) / 255.0
    mat = np.array(
        [
            [0.393, 0.769, 0.189],
            [0.349, 0.686, 0.168],
            [0.272, 0.534, 0.131],
        ],
        dtype=np.float32,
    )
    sepia = np.clip(rgb @ mat.T, 0.0, 1.0)
    blended = rgb * (1.0 - s) + sepia * s
    return _pack_rgba(blended, src[:, :, 3])


def adjust_invert(rgba: np.ndarray) -> np.ndarray:
    """Invert RGB channels while leaving alpha untouched."""
    src = _ensure_rgba(rgba)
    out = src.copy()
    out[:, :, :3] = 255 - src[:, :, :3]
    return out


def adjust_lens_correction(
    rgba: np.ndarray,
    *,
    distortion: float = 0.0,
    ca_red: float = 0.0,
    ca_blue: float = 0.0,
    vignette_fix: float = 0.0,
) -> np.ndarray:
    """Non-destructive radial lens distortion, chromatic aberration, and corner falloff correction."""
    src = _ensure_rgba(rgba)
    dist = float(np.clip(distortion, -50.0, 50.0))
    car = float(np.clip(ca_red, -10.0, 10.0))
    cab = float(np.clip(ca_blue, -10.0, 10.0))
    vfix = float(np.clip(vignette_fix, -50.0, 50.0))
    if abs(dist) < 1e-4 and abs(car) < 1e-4 and abs(cab) < 1e-4 and abs(vfix) < 1e-4:
        return src.copy()

    h, w = src.shape[:2]
    cx, cy = (w - 1) * 0.5, (h - 1) * 0.5
    norm_r = max(1.0, float(np.hypot(cx, cy)))
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    dx = (xx - cx) / norm_r
    dy = (yy - cy) / norm_r
    r2 = dx * dx + dy * dy

    out = src.copy()
    if abs(dist) >= 1e-4:
        k1 = dist / 120.0
        scale = 1.0 + k1 * r2
        map_x = (cx + dx * scale * norm_r).astype(np.float32)
        map_y = (cy + dy * scale * norm_r).astype(np.float32)
        out = cv2.remap(out, map_x, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)

    if abs(car) >= 1e-4:
        s_r = 1.0 + (car / max(w, h, 100)) * 2.0
        mx = (cx + (xx - cx) * s_r).astype(np.float32)
        my = (cy + (yy - cy) * s_r).astype(np.float32)
        out[:, :, 0] = cv2.remap(out[:, :, 0], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    if abs(cab) >= 1e-4:
        s_b = 1.0 + (cab / max(w, h, 100)) * 2.0
        mx = (cx + (xx - cx) * s_b).astype(np.float32)
        my = (cy + (yy - cy) * s_b).astype(np.float32)
        out[:, :, 2] = cv2.remap(out[:, :, 2], mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    if abs(vfix) >= 1e-4:
        gain = np.clip(1.0 + (vfix / 100.0) * r2, 0.25, 2.5)[:, :, None]
        rgb = np.clip(out[:, :, :3].astype(np.float32) * gain, 0.0, 255.0).astype(np.uint8)
        out[:, :, :3] = rgb

    return np.ascontiguousarray(out)


# ----------------------------------------------------------------------------
# Dispatch table & stack runner
# ----------------------------------------------------------------------------
_DISPATCH = {
    "basic": adjust_basic,
    "shadows_highlights": adjust_shadows_highlights,
    "levels": adjust_levels,
    "curves": adjust_curves,
    "color_balance": adjust_color_balance,
    "selective_color": adjust_selective_color,
    "sharpen": adjust_sharpen,
    "gaussian_blur": adjust_gaussian_blur,
    "motion_blur": adjust_motion_blur,
    "noise_reduction": adjust_noise_reduction,
    "grain": adjust_grain,
    "lens_correction": adjust_lens_correction,
    "vignette": adjust_vignette,
    "threshold": adjust_threshold,
    "posterize": adjust_posterize,
    "grayscale": adjust_grayscale,
    "sepia": adjust_sepia,
    "invert": adjust_invert,
}


def apply_adjustment(rgba: np.ndarray, kind: str, params: dict[str, Any] | None = None) -> np.ndarray:
    """Apply a single named adjustment to ``rgba`` and return a new RGBA array."""
    fn = _DISPATCH.get(kind)
    if fn is None:
        raise ValueError(f"Unknown adjustment kind: {kind!r}. Valid kinds: {sorted(_DISPATCH)}")
    spec_defaults = ADJUSTMENT_SPECS.get(kind, {}).get("defaults", {})
    merged: dict[str, Any] = dict(spec_defaults)
    if params:
        merged.update(params)
    if kind == "invert":
        return adjust_invert(rgba)
    # Filter to accepted kwargs so extra UI metadata keys never break execution
    if kind == "curves":
        if params and "points" in params and "rgb" not in params:
            merged.pop("rgb", None)
        allowed = {"rgb", "r", "g", "b", "points"}
        filtered = {k: v for k, v in merged.items() if k in allowed}
        return adjust_curves(rgba, **filtered)
    allowed = set(spec_defaults.keys())
    filtered = {k: v for k, v in merged.items() if k in allowed}
    return fn(rgba, **filtered)  # type: ignore[misc]


def apply_stack(rgba: np.ndarray, entries: Iterable[Any]) -> np.ndarray:
    """Apply a sequence of adjustment entries (each having ``.kind``, ``.params``, ``.enabled``)."""
    out = _ensure_rgba(rgba)
    applied = False
    for entry in entries:
        if not getattr(entry, "enabled", True):
            continue
        kind = getattr(entry, "kind", None)
        params = getattr(entry, "params", None) or {}
        if not kind:
            continue
        out = apply_adjustment(out, kind, params)
        applied = True
    return out if applied else out.copy()
