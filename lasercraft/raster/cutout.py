"""AI & algorithmic background removal, alpha refinement, and background replacement."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any, Callable

import cv2
import numpy as np

ProgressCallback = Callable[[float, str], None]

_RMBG14_PATH = os.path.expanduser("~/.rembg/models/rmbg14/rmbg14_quantized.onnx")
_SESSION_LOCK = threading.Lock()
_RMBG14_SESSION: Any = None
_REMBG_SESSIONS: dict[str, Any] = {}

# Preferred local rembg model per mode (only used if already cached locally — never downloads)
_MODE_TO_REMBG_MODEL: dict[str, str] = {
    "portrait": "u2net_human_seg",
    "product": "isnet-general-use",
    "animal": "isnet-general-use",
    "object": "u2net",
    "general": "rmbg14",
}


@dataclass
class CutoutOptions:
    """Configuration for AI background removal and alpha matte refinement."""

    mode: str = "general"  # "general" | "portrait" | "product" | "animal" | "object"
    refine_edges: bool = True
    decontaminate: bool = True
    decontaminate_strength: float = 0.7  # 0..1
    halo_removal: int = 1                # 0..10 px
    feather: float = 0.5                 # 0..20 px
    edge_smooth: float = 1.0             # 0..10
    alpha_contrast: float = 1.0          # 0.5..2.0


@dataclass
class BackgroundOptions:
    """Configuration for compositing a cut-out subject onto a new background."""

    kind: str = "transparent"  # "transparent" | "solid" | "gradient" | "image" | "blur_original"
    # Solid color
    color: tuple[int, int, int] = (255, 255, 255)
    # Gradient
    color1: tuple[int, int, int] = (240, 244, 250)
    color2: tuple[int, int, int] = (180, 198, 224)
    angle: float = 90.0
    gradient_type: str = "linear"  # "linear" | "radial"
    # Replacement image
    bg_rgba: np.ndarray | None = None
    image_fit: str = "cover"  # "cover" | "contain" | "stretch"
    # Blurred original background
    blur_radius: float = 18.0
    bg_brightness: float = 0.0   # -100..100
    bg_saturation: float = 0.0   # -100..100
    bg_tint: tuple[int, int, int] | None = None
    bg_tint_strength: float = 0.0  # 0..1
    # Drop shadow behind extracted subject
    shadow_enabled: bool = False
    shadow_color: tuple[int, int, int] = (0, 0, 0)
    shadow_opacity: float = 0.45   # 0..1
    shadow_blur: float = 16.0
    shadow_offset_x: int = 0
    shadow_offset_y: int = 12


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


def _get_rmbg14_session() -> Any | None:
    """Thread-safe lazy loader for the local BRIA RMBG-1.4 quantized ONNX model."""
    global _RMBG14_SESSION
    if _RMBG14_SESSION is not None:
        return _RMBG14_SESSION
    if not os.path.isfile(_RMBG14_PATH):
        return None
    with _SESSION_LOCK:
        if _RMBG14_SESSION is not None:
            return _RMBG14_SESSION
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            providers = ["CPUExecutionProvider"]
            avail = ort.get_available_providers()
            if "CUDAExecutionProvider" in avail:
                providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
            _RMBG14_SESSION = ort.InferenceSession(_RMBG14_PATH, sess_options=opts, providers=providers)
            return _RMBG14_SESSION
        except Exception:
            return None


def _run_rmbg14(rgb: np.ndarray) -> np.ndarray | None:
    """Run BRIA RMBG-1.4 ONNX inference and return a ``(H, W)`` uint8 alpha matte."""
    sess = _get_rmbg14_session()
    if sess is None:
        return None

    h, w = rgb.shape[:2]
    inp_size = 1024
    resized = cv2.resize(rgb, (inp_size, inp_size), interpolation=cv2.INTER_LINEAR)
    tensor = (resized.astype(np.float32) / 255.0 - 0.5)  # mean=0.5, std=1.0
    tensor = np.ascontiguousarray(np.transpose(tensor, (2, 0, 1))[None, :, :, :], dtype=np.float32)  # (1, 3, 1024, 1024)

    input_name = sess.get_inputs()[0].name
    outputs = sess.run(None, {input_name: tensor})
    matte = np.squeeze(outputs[0]).astype(np.float32)

    m_min, m_max = float(matte.min()), float(matte.max())
    if m_max - m_min > 0.05:
        matte = (matte - m_min) / (m_max - m_min)
    else:
        matte = np.clip(matte, 0.0, 1.0)

    matte_resized = cv2.resize(matte, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(np.round(matte_resized * 255.0), 0, 255).astype(np.uint8)


def _local_rembg_model_exists(model_name: str) -> bool:
    """Check whether a rembg ONNX weight file is already cached locally (prevents network hangs)."""
    u2net_home = os.path.expanduser(os.environ.get("U2NET_HOME", "~/.u2net"))
    candidate = os.path.join(u2net_home, f"{model_name}.onnx")
    return os.path.isfile(candidate) and os.path.getsize(candidate) > 1024


def _run_rembg_local(rgb: np.ndarray, model_name: str) -> np.ndarray | None:
    """Run rembg only if the requested model is already cached locally on disk."""
    if not _local_rembg_model_exists(model_name):
        return None
    try:
        from PIL import Image
        from rembg import new_session, remove

        with _SESSION_LOCK:
            sess = _REMBG_SESSIONS.get(model_name)
            if sess is None:
                sess = new_session(model_name)
                _REMBG_SESSIONS[model_name] = sess

        pil_in = Image.fromarray(rgb, mode="RGB")
        pil_out = remove(pil_in, session=sess, only_mask=True)
        mask = np.asarray(pil_out)
        if mask.ndim == 3:
            mask = mask[:, :, 0]
        return np.ascontiguousarray(mask.astype(np.uint8))
    except Exception:
        return None


def _guided_filter_gray(guide: np.ndarray, src: np.ndarray, radius: int, eps: float) -> np.ndarray:
    """Fast box-filter guided filter for edge-aligned alpha refinement."""
    ksize = (radius * 2 + 1, radius * 2 + 1)
    mean_i = cv2.boxFilter(guide, cv2.CV_32F, ksize)
    mean_p = cv2.boxFilter(src, cv2.CV_32F, ksize)
    mean_ip = cv2.boxFilter(guide * src, cv2.CV_32F, ksize)
    cov_ip = mean_ip - mean_i * mean_p

    mean_ii = cv2.boxFilter(guide * guide, cv2.CV_32F, ksize)
    var_i = mean_ii - mean_i * mean_i

    a = cov_ip / (var_i + eps)
    b = mean_p - a * mean_i

    mean_a = cv2.boxFilter(a, cv2.CV_32F, ksize)
    mean_b = cv2.boxFilter(b, cv2.CV_32F, ksize)
    return mean_a * guide + mean_b


def _decontaminate_foreground(rgb: np.ndarray, alpha_f: np.ndarray, strength: float) -> np.ndarray:
    """Reduce background color spill along semi-transparent edges."""
    s = float(np.clip(strength, 0.0, 1.0))
    if s <= 0.0:
        return rgb.copy()

    # Edge band where color bleeding happens
    edge_band = (alpha_f > 0.02) & (alpha_f < 0.96)
    if not np.any(edge_band):
        return rgb.copy()

    solid_fg = (alpha_f >= 0.92).astype(np.float32)
    rgb_f = rgb.astype(np.float32)

    # Spread known interior foreground colors outward into the edge band
    ksize = 15
    num = cv2.GaussianBlur(rgb_f * solid_fg[:, :, None], (ksize, ksize), 4.0)
    den = cv2.GaussianBlur(solid_fg, (ksize, ksize), 4.0)
    fg_est = np.where(den[:, :, None] > 1e-4, num / np.maximum(den[:, :, None], 1e-4), rgb_f)

    # Blend strength peaks at semi-transparent pixels
    blend = np.where(edge_band, (1.0 - alpha_f) * s, 0.0)[:, :, None]
    out_rgb = rgb_f * (1.0 - blend) + fg_est * blend
    return np.clip(np.round(out_rgb), 0, 255).astype(np.uint8)


# ----------------------------------------------------------------------------
# Public cutout API
# ----------------------------------------------------------------------------
def refine_alpha(
    rgba: np.ndarray,
    raw_alpha: np.ndarray,
    options: CutoutOptions | None = None,
) -> np.ndarray:
    """Refine ``raw_alpha`` against ``rgba`` and return a new RGBA image with refined alpha & colors."""
    src = _ensure_rgba(rgba)
    opts = options or CutoutOptions()
    alpha = np.asarray(raw_alpha)
    if alpha.ndim == 3:
        alpha = alpha[:, :, 0]
    if alpha.shape != src.shape[:2]:
        alpha = cv2.resize(alpha.astype(np.uint8), (src.shape[1], src.shape[0]), interpolation=cv2.INTER_LINEAR)

    alpha_f = alpha.astype(np.float32) / 255.0

    # 1. Alpha contrast adjustment
    ac = float(np.clip(opts.alpha_contrast, 0.5, 2.0))
    if abs(ac - 1.0) > 1e-4:
        alpha_f = np.clip((alpha_f - 0.5) * ac + 0.5, 0.0, 1.0)

    # 2. Halo removal (slight erosion of the matte boundary)
    halo_px = int(np.clip(opts.halo_removal, 0, 10))
    if halo_px > 0:
        k = halo_px * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        alpha_f = cv2.erode(alpha_f, kernel)

    # 3. Edge refinement using guided filter aligned to image luminance
    if opts.refine_edges:
        guide = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2GRAY).astype(np.float32) / 255.0
        refined = _guided_filter_gray(guide, alpha_f, radius=4, eps=1e-3)
        # Apply guided refinement primarily near edges so solid interior/exterior stay pure
        edge_zone = np.clip(4.0 * alpha_f * (1.0 - alpha_f) * 2.5, 0.0, 1.0)
        alpha_f = np.clip(alpha_f * (1.0 - edge_zone) + refined * edge_zone, 0.0, 1.0)

    # 4. Edge smoothing
    es = float(np.clip(opts.edge_smooth, 0.0, 10.0))
    if es > 0.0:
        alpha_u8 = np.clip(np.round(alpha_f * 255.0), 0, 255).astype(np.uint8)
        alpha_u8 = cv2.bilateralFilter(alpha_u8, max(3, int(round(es * 2)) | 1), 35.0, es * 1.5)
        alpha_f = alpha_u8.astype(np.float32) / 255.0

    # 5. Feathering
    ft = float(np.clip(opts.feather, 0.0, 20.0))
    if ft > 0.0:
        alpha_f = cv2.GaussianBlur(alpha_f, (0, 0), sigmaX=ft, sigmaY=ft)

    # Combine with original input alpha so already-transparent pixels stay transparent
    orig_a = src[:, :, 3].astype(np.float32) / 255.0
    final_a = np.clip(alpha_f * orig_a, 0.0, 1.0)

    # 6. Foreground color decontamination
    rgb_out = (
        _decontaminate_foreground(src[:, :, :3], final_a, opts.decontaminate_strength)
        if opts.decontaminate
        else src[:, :, :3].copy()
    )

    out = np.empty_like(src)
    out[:, :, :3] = rgb_out
    out[:, :, 3] = np.clip(np.round(final_a * 255.0), 0, 255).astype(np.uint8)
    return out


def remove_background_ai(
    rgba: np.ndarray,
    options: CutoutOptions | None = None,
    progress: ProgressCallback | None = None,
    token: Any = None,
) -> np.ndarray:
    """Remove background using local BRIA RMBG-1.4 ONNX (or cached rembg model), with smart fallback."""
    src = _ensure_rgba(rgba)
    opts = options or CutoutOptions()
    _check_cancel(token)
    _report(progress, 0.05, "Preparing image for AI cutout")

    rgb = src[:, :, :3]
    raw_alpha: np.ndarray | None = None

    # Try mode-specific cached rembg model first if requested & locally available
    preferred = _MODE_TO_REMBG_MODEL.get(opts.mode.lower(), "rmbg14")
    if preferred != "rmbg14":
        _report(progress, 0.2, f"Running local {preferred} model")
        raw_alpha = _run_rembg_local(rgb, preferred)
        _check_cancel(token)

    # Primary high-quality local model: BRIA RMBG-1.4
    if raw_alpha is None:
        _report(progress, 0.25, "Running BRIA RMBG-1.4 segmentation")
        raw_alpha = _run_rmbg14(rgb)
        _check_cancel(token)

    # Final offline fallback: smart border background removal
    if raw_alpha is None:
        _report(progress, 0.5, "Falling back to smart border cutout")
        opaque_copy = src.copy()
        opaque_copy[:, :, 3] = 255
        fallback = remove_bg_smart_border(opaque_copy, tolerance=32, feather=0.0)
        raw_alpha = fallback[:, :, 3]
        _check_cancel(token)

    _report(progress, 0.75, "Refining cutout edges")
    result = refine_alpha(src, raw_alpha, opts)
    _check_cancel(token)
    _report(progress, 1.0, "Background removed")
    return result


def remove_bg_smart_border(
    rgba: np.ndarray,
    tolerance: float = 32.0,
    feather: float = 1.0,
) -> np.ndarray:
    """Remove a uniform or gently varying background connected to the image border."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    lab = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2LAB).astype(np.float32)

    # Sample border pixels to estimate background color(s)
    border_pixels = np.concatenate(
        [lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]],
        axis=0,
    )
    bg_median = np.median(border_pixels, axis=0)
    dist = np.linalg.norm(lab - bg_median[None, None, :], axis=2)

    tol = float(max(1.0, tolerance))
    candidate_bg = (dist <= tol).astype(np.uint8)

    # Keep only background components touching the image border
    num_labels, labels = cv2.connectedComponents(candidate_bg, connectivity=4)
    _ = num_labels
    border_labels = np.unique(
        np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]])
    )
    border_labels = border_labels[border_labels != 0]

    bg_mask = np.isin(labels, border_labels)
    alpha = np.where(bg_mask, 0, 255).astype(np.uint8)

    ft = float(max(0.0, feather))
    if ft > 0.0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), sigmaX=ft, sigmaY=ft)

    out = src.copy()
    out[:, :, 3] = ((src[:, :, 3].astype(np.uint16) * alpha.astype(np.uint16)) // 255).astype(np.uint8)
    return out


def remove_bg_color(
    rgba: np.ndarray,
    target_rgb: tuple[int, int, int],
    tolerance: float = 35.0,
    feather: float = 2.0,
    contiguous_only: bool = True,
    seed_point: tuple[int, int] | None = None,
) -> np.ndarray:
    """Remove pixels matching ``target_rgb`` within ``tolerance`` (optionally contiguous only)."""
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]

    lab = cv2.cvtColor(src[:, :, :3], cv2.COLOR_RGB2LAB).astype(np.float32)
    target_patch = np.array([[target_rgb[:3]]], dtype=np.uint8)
    target_lab = cv2.cvtColor(target_patch, cv2.COLOR_RGB2LAB).astype(np.float32)[0, 0]
    dist = np.linalg.norm(lab - target_lab[None, None, :], axis=2)

    tol = float(max(0.0, tolerance))
    candidate = (dist <= tol).astype(np.uint8)

    if contiguous_only:
        num_labels, labels = cv2.connectedComponents(candidate, connectivity=4)
        _ = num_labels
        if seed_point is not None:
            sx = int(np.clip(round(seed_point[0]), 0, w - 1))
            sy = int(np.clip(round(seed_point[1]), 0, h - 1))
            lbl = labels[sy, sx]
            bg_mask = (labels == lbl) if lbl != 0 else np.zeros((h, w), dtype=bool)
        else:
            border_labels = np.unique(
                np.concatenate([labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]])
            )
            border_labels = border_labels[border_labels != 0]
            bg_mask = np.isin(labels, border_labels)
    else:
        bg_mask = candidate.astype(bool)

    alpha = np.where(bg_mask, 0, 255).astype(np.uint8)
    ft = float(max(0.0, feather))
    if ft > 0.0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), sigmaX=ft, sigmaY=ft)

    out = src.copy()
    out[:, :, 3] = ((src[:, :, 3].astype(np.uint16) * alpha.astype(np.uint16)) // 255).astype(np.uint8)
    return out


# ----------------------------------------------------------------------------
# Background replacement
# ----------------------------------------------------------------------------
def _render_gradient(
    h: int,
    w: int,
    c1: tuple[int, int, int],
    c2: tuple[int, int, int],
    angle: float,
    gradient_type: str,
) -> np.ndarray:
    nx = (np.arange(w, dtype=np.float32) / max(w - 1, 1) - 0.5)[None, :]
    ny = (np.arange(h, dtype=np.float32) / max(h - 1, 1) - 0.5)[:, None]
    if gradient_type.lower() == "radial":
        t = np.clip(np.sqrt(nx * nx + ny * ny) * 2.0, 0.0, 1.0)
    else:
        rad = np.deg2rad(float(angle))
        dx, dy = float(np.cos(rad)), float(np.sin(rad))
        span = max(abs(dx) + abs(dy), 1e-6)
        proj = nx * dx + ny * dy
        t = np.clip(proj / span + 0.5, 0.0, 1.0)

    col1 = np.array(c1[:3], dtype=np.float32)[None, None, :]
    col2 = np.array(c2[:3], dtype=np.float32)[None, None, :]
    rgb = np.clip(np.round(col1 * (1.0 - t[:, :, None]) + col2 * t[:, :, None]), 0, 255).astype(np.uint8)
    bg = np.empty((h, w, 4), dtype=np.uint8)
    bg[:, :, :3] = rgb
    bg[:, :, 3] = 255
    return bg


def _fit_bg_image(bg_rgba: np.ndarray, h: int, w: int, fit: str) -> np.ndarray:
    src = _ensure_rgba(bg_rgba)
    sh, sw = src.shape[:2]
    mode = fit.lower()
    if mode == "stretch":
        return cv2.resize(src, (w, h), interpolation=cv2.INTER_LANCZOS4)
    if mode == "contain":
        scale = min(w / max(sw, 1), h / max(sh, 1))
        nw, nh = max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))
        resized = cv2.resize(src, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
        canvas = np.zeros((h, w, 4), dtype=np.uint8)
        ox, oy = (w - nw) // 2, (h - nh) // 2
        canvas[oy : oy + nh, ox : ox + nw] = resized
        return canvas
    # Default: cover
    scale = max(w / max(sw, 1), h / max(sh, 1))
    nw, nh = max(w, int(round(sw * scale))), max(h, int(round(sh * scale)))
    resized = cv2.resize(src, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    ox, oy = (nw - w) // 2, (nh - h) // 2
    return np.ascontiguousarray(resized[oy : oy + h, ox : ox + w])


def _alpha_over(fg: np.ndarray, bg: np.ndarray) -> np.ndarray:
    """Porter-Duff source-over composite of ``fg`` over ``bg``."""
    fa = fg[:, :, 3:4].astype(np.float32) / 255.0
    ba = bg[:, :, 3:4].astype(np.float32) / 255.0
    out_a = fa + ba * (1.0 - fa)
    safe_a = np.where(out_a > 1e-6, out_a, 1.0)
    rgb = (fg[:, :, :3].astype(np.float32) * fa + bg[:, :, :3].astype(np.float32) * ba * (1.0 - fa)) / safe_a
    out = np.empty_like(fg)
    out[:, :, :3] = np.clip(np.round(rgb), 0, 255).astype(np.uint8)
    out[:, :, 3] = np.clip(np.round(out_a[:, :, 0] * 255.0), 0, 255).astype(np.uint8)
    return out


def replace_background(
    fg_rgba: np.ndarray,
    original_rgba: np.ndarray | None = None,
    options: BackgroundOptions | None = None,
) -> np.ndarray:
    """Composite ``fg_rgba`` onto a transparent, solid, gradient, image, or blurred-original background."""
    fg = _ensure_rgba(fg_rgba)
    opts = options or BackgroundOptions()
    h, w = fg.shape[:2]
    kind = opts.kind.lower()

    if kind == "transparent":
        bg = np.zeros((h, w, 4), dtype=np.uint8)
    elif kind == "solid":
        bg = np.empty((h, w, 4), dtype=np.uint8)
        bg[:, :, 0] = int(np.clip(opts.color[0], 0, 255))
        bg[:, :, 1] = int(np.clip(opts.color[1], 0, 255))
        bg[:, :, 2] = int(np.clip(opts.color[2], 0, 255))
        bg[:, :, 3] = 255
    elif kind == "gradient":
        bg = _render_gradient(h, w, opts.color1, opts.color2, opts.angle, opts.gradient_type)
    elif kind == "image":
        if opts.bg_rgba is None:
            bg = np.zeros((h, w, 4), dtype=np.uint8)
        else:
            bg = _fit_bg_image(opts.bg_rgba, h, w, opts.image_fit)
    elif kind == "blur_original":
        base = _ensure_rgba(original_rgba) if original_rgba is not None else fg.copy()
        if base.shape[:2] != (h, w):
            base = cv2.resize(base, (w, h), interpolation=cv2.INTER_LANCZOS4)
        rad = float(max(0.0, opts.blur_radius))
        bg = base.copy()
        if rad > 0.0:
            bg[:, :, :3] = cv2.GaussianBlur(base[:, :, :3], (0, 0), sigmaX=rad, sigmaY=rad)
        if opts.bg_brightness != 0.0 or opts.bg_saturation != 0.0:
            from lasercraft.raster.adjustments import adjust_basic

            bg = adjust_basic(bg, brightness=opts.bg_brightness, saturation=opts.bg_saturation)
        if opts.bg_tint is not None and opts.bg_tint_strength > 0.0:
            ts = float(np.clip(opts.bg_tint_strength, 0.0, 1.0))
            tint = np.array(opts.bg_tint[:3], dtype=np.float32)[None, None, :]
            bg[:, :, :3] = np.clip(
                np.round(bg[:, :, :3].astype(np.float32) * (1.0 - ts) + tint * ts), 0, 255
            ).astype(np.uint8)
        bg[:, :, 3] = 255
    else:
        raise ValueError(f"Unknown background kind: {opts.kind!r}")

    # Optional drop shadow behind the extracted subject
    if opts.shadow_enabled and opts.shadow_opacity > 0.0:
        sh_alpha = fg[:, :, 3].astype(np.float32)
        ox, oy = int(opts.shadow_offset_x), int(opts.shadow_offset_y)
        if ox != 0 or oy != 0:
            trans = np.array([[1.0, 0.0, float(ox)], [0.0, 1.0, float(oy)]], dtype=np.float32)
            sh_alpha = cv2.warpAffine(sh_alpha, trans, (w, h), borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)
        sb = float(max(0.0, opts.shadow_blur))
        if sb > 0.0:
            sh_alpha = cv2.GaussianBlur(sh_alpha, (0, 0), sigmaX=sb, sigmaY=sb)
        sh_alpha = np.clip(sh_alpha * float(np.clip(opts.shadow_opacity, 0.0, 1.0)), 0.0, 255.0)
        shadow = np.empty((h, w, 4), dtype=np.uint8)
        shadow[:, :, 0] = int(np.clip(opts.shadow_color[0], 0, 255))
        shadow[:, :, 1] = int(np.clip(opts.shadow_color[1], 0, 255))
        shadow[:, :, 2] = int(np.clip(opts.shadow_color[2], 0, 255))
        shadow[:, :, 3] = np.round(sh_alpha).astype(np.uint8)
        bg = _alpha_over(shadow, bg)

    return _alpha_over(fg, bg)
