"""AI Creative Tools manager and offline-first smart image processing engine.

All creative tools work 100% offline without paid APIs: they use locally installed
ONNX models when available (e.g. BRIA RMBG-1.4, Real-ESRGAN) and fall back to
high-quality classical computer vision algorithms otherwise.
"""

from __future__ import annotations

import glob
import os
import threading
from dataclasses import dataclass
from typing import Any, Callable

import cv2
import numpy as np

from lasercraft.core.tasks import CancelToken

ProgressFn = Callable[[float, str], None]


@dataclass
class AIModelInfo:
    """Metadata and installation status for a local or optional cloud AI model."""

    key: str
    name: str
    task: str
    description: str
    local_path: str
    installed: bool
    size_mb: float
    requires_internet: bool
    requires_api_key: bool
    offline_fallback: str


@dataclass
class AIConfig:
    """Configuration for local ONNX execution and optional external AI endpoints."""

    external_api_url: str = ""
    external_api_key: str = ""
    prefer_local: bool = True
    device: str = "cpu"


# ----------------------------------------------------------------------------
# Model discovery & status
# ----------------------------------------------------------------------------
def _first_existing(candidates: list[str]) -> str | None:
    """Return the first existing regular file path from ``candidates`` (supports globs)."""
    for pattern in candidates:
        expanded = os.path.expanduser(pattern)
        if any(ch in expanded for ch in ("*", "?", "[")):
            try:
                matches = sorted(p for p in glob.glob(expanded) if os.path.isfile(p))
            except OSError:
                matches = []
            if matches:
                return matches[0]
        elif os.path.isfile(expanded):
            return expanded
    return None


def _file_size_mb(path: str | None) -> float:
    if not path:
        return 0.0
    try:
        return round(os.path.getsize(path) / (1024.0 * 1024.0), 2)
    except OSError:
        return 0.0


def get_model_statuses() -> list[AIModelInfo]:
    """Inspect local model directories and report installed vs. downloadable models.

    Never raises if model directories do not exist.
    """
    specs: list[dict[str, Any]] = [
        {
            "key": "rmbg14",
            "name": "BRIA RMBG-1.4 (Quantized ONNX)",
            "task": "background_removal",
            "description": "High-accuracy general-purpose salient object & background removal.",
            "default_path": "~/.rembg/models/rmbg14/rmbg14_quantized.onnx",
            "candidates": [
                "~/.rembg/models/rmbg14/rmbg14_quantized.onnx",
                "~/.rembg/models/rmbg14/rmbg14.onnx",
                "~/.rembg/models/rmbg14/*.onnx",
            ],
            "requires_api_key": False,
            "offline_fallback": "Smart Border Flood-Fill & GrabCut Segmentation",
        },
        {
            "key": "u2net",
            "name": "U2-Net",
            "task": "background_removal",
            "description": "General-purpose foreground segmentation network.",
            "default_path": "~/.u2net/u2net.onnx",
            "candidates": [
                "~/.u2net/u2net.onnx",
                "~/.rembg/models/u2net.onnx",
                "~/.rembg/models/u2net/u2net.onnx",
            ],
            "requires_api_key": False,
            "offline_fallback": "BRIA RMBG-1.4 or Smart Border GrabCut",
        },
        {
            "key": "u2netp",
            "name": "U2-Net Portable (Fast)",
            "task": "background_removal",
            "description": "Lightweight fast background removal model.",
            "default_path": "~/.u2net/u2netp.onnx",
            "candidates": [
                "~/.u2net/u2netp.onnx",
                "~/.rembg/models/u2netp.onnx",
                "~/.rembg/models/u2netp/u2netp.onnx",
            ],
            "requires_api_key": False,
            "offline_fallback": "BRIA RMBG-1.4 or Smart Border GrabCut",
        },
        {
            "key": "isnet",
            "name": "IS-Net General Use",
            "task": "background_removal",
            "description": "Dichotomous image segmentation for fine hair and product edges.",
            "default_path": "~/.u2net/isnet-general-use.onnx",
            "candidates": [
                "~/.u2net/isnet-general-use.onnx",
                "~/.u2net/isnet-anime.onnx",
                "~/.rembg/models/isnet-general-use.onnx",
                "~/.rembg/models/isnet/*.onnx",
            ],
            "requires_api_key": False,
            "offline_fallback": "BRIA RMBG-1.4 or Smart Border GrabCut",
        },
        {
            "key": "realesrgan",
            "name": "Real-ESRGAN (ONNX Super-Resolution)",
            "task": "super_resolution",
            "description": "Neural 2x/4x upscaling with texture reconstruction.",
            "default_path": "~/.lasercraft/models/realesrgan_x2.onnx",
            "candidates": [
                "~/.lasercraft/models/realesrgan_x2.onnx",
                "~/.lasercraft/models/realesrgan_x4.onnx",
                "~/.lasercraft/models/realesrgan*.onnx",
                "~/.lasercraft/models/*esrgan*.onnx",
            ],
            "requires_api_key": False,
            "offline_fallback": "Multi-step Lanczos + Edge-Preserving Detail Enhancement",
        },
        {
            "key": "external_api",
            "name": "External Cloud AI Endpoint (Optional)",
            "task": "generative",
            "description": "Optional user-configured REST API for cloud generative models.",
            "default_path": "",
            "candidates": [],
            "requires_api_key": True,
            "offline_fallback": "All built-in LaserCraft Studio creative tools run offline",
        },
    ]

    statuses: list[AIModelInfo] = []
    for spec in specs:
        found = _first_existing(spec["candidates"])
        installed = found is not None
        local_path = found or (os.path.expanduser(spec["default_path"]) if spec["default_path"] else "")
        statuses.append(
            AIModelInfo(
                key=spec["key"],
                name=spec["name"],
                task=spec["task"],
                description=spec["description"],
                local_path=local_path,
                installed=installed,
                size_mb=_file_size_mb(found),
                requires_internet=not installed,
                requires_api_key=bool(spec["requires_api_key"]),
                offline_fallback=spec["offline_fallback"],
            )
        )
    return statuses


# ----------------------------------------------------------------------------
# Internal helpers & cached ONNX session
# ----------------------------------------------------------------------------
_RMBG_SESSION_LOCK = threading.Lock()
_RMBG_SESSION: Any = None
_RMBG_MODEL_PATH: str | None = None


def _check(token: CancelToken | None) -> None:
    if token is not None:
        token.check()


def _emit(progress: ProgressFn | None, fraction: float, text: str = "") -> None:
    if progress is not None:
        progress(float(max(0.0, min(1.0, fraction))), text)


def _ensure_rgba(img: np.ndarray) -> np.ndarray:
    """Return a contiguous uint8 (H, W, 4) copy of ``img``."""
    arr = np.asarray(img)
    if arr.ndim == 2:
        rgba = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
        u8 = np.clip(arr, 0, 255).astype(np.uint8)
        rgba[:, :, :3] = u8[:, :, None]
        rgba[:, :, 3] = 255
        return rgba
    if arr.ndim == 3 and arr.shape[2] == 3:
        rgba = np.empty((arr.shape[0], arr.shape[1], 4), dtype=np.uint8)
        rgba[:, :, :3] = np.clip(arr, 0, 255).astype(np.uint8)
        rgba[:, :, 3] = 255
        return rgba
    if arr.ndim == 3 and arr.shape[2] >= 4:
        return np.ascontiguousarray(np.clip(arr[:, :, :4], 0, 255).astype(np.uint8))
    raise ValueError(f"Expected 2D/3D image array, got shape {arr.shape}")


def _composite_on_white(rgba: np.ndarray) -> np.ndarray:
    """Alpha-composite RGBA over a white RGB background, returning uint8 (H, W, 3)."""
    rgb = rgba[:, :, :3].astype(np.float32)
    alpha = rgba[:, :, 3:4].astype(np.float32) / 255.0
    comp = rgb * alpha + 255.0 * (1.0 - alpha)
    return np.clip(comp, 0, 255).astype(np.uint8)


def _get_rmbg14_session() -> Any | None:
    """Load and cache the local BRIA RMBG-1.4 ONNX session if present."""
    global _RMBG_SESSION, _RMBG_MODEL_PATH
    model_path = _first_existing(
        [
            "~/.rembg/models/rmbg14/rmbg14_quantized.onnx",
            "~/.rembg/models/rmbg14/rmbg14.onnx",
        ]
    )
    if not model_path:
        return None
    with _RMBG_SESSION_LOCK:
        if _RMBG_SESSION is not None and _RMBG_MODEL_PATH == model_path:
            return _RMBG_SESSION
        try:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
            _RMBG_SESSION = ort.InferenceSession(
                model_path,
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
            _RMBG_MODEL_PATH = model_path
            return _RMBG_SESSION
        except Exception:
            return None


def _run_rmbg14_mask(rgba: np.ndarray) -> np.ndarray | None:
    """Run local BRIA RMBG-1.4 ONNX inference and return a uint8 (H, W) alpha mask."""
    session = _get_rmbg14_session()
    if session is None:
        return None
    h, w = rgba.shape[:2]
    rgb = _composite_on_white(rgba)
    resized = cv2.resize(rgb, (1024, 1024), interpolation=cv2.INTER_LINEAR)
    inp = resized.astype(np.float32) / 255.0
    inp = (inp - 0.5)  # RMBG-1.4 mean=0.5, std=1.0
    inp = np.transpose(inp, (2, 0, 1))[None, :, :, :]

    input_name = session.get_inputs()[0].name
    output_name = session.get_outputs()[0].name
    pred = session.run([output_name], {input_name: inp})[0]
    mask = np.squeeze(pred).astype(np.float32)
    mn, mx = float(mask.min()), float(mask.max())
    if mx - mn > 1e-6:
        mask = (mask - mn) / (mx - mn)
    else:
        mask = np.clip(mask, 0.0, 1.0)
    mask_u8 = np.clip(mask * 255.0, 0, 255).astype(np.uint8)
    return cv2.resize(mask_u8, (w, h), interpolation=cv2.INTER_LINEAR)


def _classical_salient_mask(rgba: np.ndarray, bbox: tuple[int, int, int, int] | None = None) -> np.ndarray:
    """Offline classical GrabCut salient object segmentation returning uint8 (H, W) mask."""
    h, w = rgba.shape[:2]
    if h < 4 or w < 4:
        return np.full((h, w), 255, dtype=np.uint8)

    rgb = _composite_on_white(rgba)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)

    # Downscale very large images for fast GrabCut then upscale mask
    max_dim = 640
    scale = 1.0
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        sw, sh = max(4, int(round(w * scale))), max(4, int(round(h * scale)))
        work = cv2.resize(bgr, (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        sw, sh = w, h
        work = bgr

    if bbox is not None:
        bx, by, bw, bh = bbox
        x0 = max(0, min(sw - 2, int(round(bx * scale))))
        y0 = max(0, min(sh - 2, int(round(by * scale))))
        x1 = max(x0 + 2, min(sw - 1, int(round((bx + bw) * scale))))
        y1 = max(y0 + 2, min(sh - 1, int(round((by + bh) * scale))))
        rect = (x0, y0, x1 - x0, y1 - y0)
    else:
        margin_x = max(1, int(sw * 0.06))
        margin_y = max(1, int(sh * 0.06))
        rect = (margin_x, margin_y, max(2, sw - 2 * margin_x), max(2, sh - 2 * margin_y))

    gc_mask = np.zeros((sh, sw), dtype=np.uint8)
    bgd_model = np.zeros((1, 65), dtype=np.float64)
    fgd_model = np.zeros((1, 65), dtype=np.float64)
    try:
        cv2.grabCut(work, gc_mask, rect, bgd_model, fgd_model, 5, cv2.GC_INIT_WITH_RECT)
        fg = np.where((gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    except cv2.error:
        fg = np.full((sh, sw), 255, dtype=np.uint8)

    # Smooth mask slightly and remove tiny specks
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    fg = cv2.morphologyEx(fg, cv2.MORPH_OPEN, kernel)
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, kernel)
    fg = cv2.GaussianBlur(fg, (3, 3), 0)

    if (sw, sh) != (w, h):
        fg = cv2.resize(fg, (w, h), interpolation=cv2.INTER_LINEAR)
    return fg


# ----------------------------------------------------------------------------
# Creative AI & Local Smart-Processing Tools
# ----------------------------------------------------------------------------
def ai_remove_background(
    rgba: np.ndarray,
    mode: str = "general",
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Remove image background using local AI (RMBG-1.4 ONNX) or classical fallback.

    Parameters
    ----------
    rgba:
        Input image array (RGBA uint8).
    mode:
        Tuning preset: ``"general"``, ``"portrait"``, ``"product"``, ``"anime"``, or ``"fast"``.
    """
    _check(token)
    src = _ensure_rgba(rgba)
    _emit(progress, 0.1, f"Preparing AI background removal ({mode})...")

    # Try lasercraft.raster.cutout lazily first (respecting mode & never swallowing Cancelled)
    if mode != "fast":
        try:
            from lasercraft.raster.cutout import CutoutOptions, remove_background_ai

            _check(token)
            opts = CutoutOptions(mode=mode if mode in ("general", "portrait", "product", "animal", "object") else "general")
            out = remove_background_ai(src, options=opts, progress=progress, token=token)
            out = _ensure_rgba(out)
            _emit(progress, 1.0, "Background removed")
            return out
        except Cancelled:
            raise
        except ImportError:
            pass
        except Exception:
            pass

    _check(token)
    mask: np.ndarray | None = None
    if mode != "fast":
        _emit(progress, 0.35, "Running local BRIA RMBG-1.4 ONNX...")
        mask = _run_rmbg14_mask(src)

    _check(token)
    if mask is None:
        _emit(progress, 0.5, "Running offline GrabCut segmentation...")
        mask = _classical_salient_mask(src)

    _check(token)
    _emit(progress, 0.85, "Refining alpha edges...")
    if mode in ("product", "logo"):
        # Slightly crisper edges for products/logos
        mask = np.clip((mask.astype(np.float32) - 128.0) * 1.25 + 128.0, 0, 255).astype(np.uint8)
    elif mode == "portrait":
        mask = cv2.GaussianBlur(mask, (3, 3), 0.7)

    out = src.copy()
    orig_alpha = src[:, :, 3].astype(np.float32) / 255.0
    out[:, :, 3] = np.clip(mask.astype(np.float32) * orig_alpha, 0, 255).astype(np.uint8)
    _emit(progress, 1.0, "Background removed")
    return out


def ai_select_object(
    rgba: np.ndarray,
    bbox: tuple[int, int, int, int] | None = None,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Segment the primary subject (or object inside ``bbox``) and return a uint8 mask ``(H, W)``."""
    _check(token)
    src = _ensure_rgba(rgba)
    _emit(progress, 0.15, "Analyzing object region...")

    if bbox is not None:
        mask = _classical_salient_mask(src, bbox=bbox)
        _check(token)
        _emit(progress, 1.0, "Object selected")
        return mask

    # No bbox: prefer local RMBG-1.4 ONNX, else classical GrabCut
    mask = _run_rmbg14_mask(src)
    _check(token)
    if mask is None:
        _emit(progress, 0.5, "Segmenting salient object...")
        mask = _classical_salient_mask(src, bbox=None)

    _emit(progress, 1.0, "Object selected")
    return mask


def ai_enhance_image(
    rgba: np.ndarray,
    strength: float = 0.6,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Smart exposure, white balance, LAB micro-contrast, denoise, and subtle sharpening."""
    _check(token)
    src = _ensure_rgba(rgba)
    s = float(np.clip(strength, 0.0, 1.0))
    if s <= 0.0:
        _emit(progress, 1.0, "No enhancement applied")
        return src

    _emit(progress, 0.15, "Balancing white point and exposure...")
    rgb = src[:, :, :3].astype(np.float32)
    opaque = src[:, :, 3] > 16

    # Gentle gray-world white balance over opaque pixels to avoid transparent-pixel color shift
    means = (rgb[opaque].mean(axis=0) if np.any(opaque) else rgb.mean(axis=(0, 1))) + 1e-6
    gray_mean = float(means.mean())
    gains = np.clip(gray_mean / means, 0.85, 1.18)
    wb = np.clip(rgb * gains[None, None, :], 0, 255).astype(np.uint8)

    _check(token)
    _emit(progress, 0.4, "Enhancing micro-contrast...")
    lab = cv2.cvtColor(wb, cv2.COLOR_RGB2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.5 + 1.5 * s, tileGridSize=(8, 8))
    l_enh = clahe.apply(l_ch)
    enhanced = cv2.cvtColor(cv2.merge([l_enh, a_ch, b_ch]), cv2.COLOR_LAB2RGB)

    _check(token)
    _emit(progress, 0.65, "Edge-preserving denoise and sharpening...")
    # Mild edge-preserving denoise
    denoised = cv2.bilateralFilter(enhanced, d=5, sigmaColor=20, sigmaSpace=20)
    # Subtle unsharp mask for clarity
    blurred = cv2.GaussianBlur(denoised, (0, 0), sigmaX=1.2)
    sharpened = cv2.addWeighted(denoised, 1.0 + 0.35 * s, blurred, -0.35 * s, 0)

    _check(token)
    _emit(progress, 0.9, "Blending enhanced result...")
    blended = cv2.addWeighted(src[:, :, :3], 1.0 - s, sharpened, s, 0)
    out = src.copy()
    out[:, :, :3] = blended
    _emit(progress, 1.0, "Image enhanced")
    return out


def ai_restore_image(
    rgba: np.ndarray,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Restore faded/damaged photos: color cast removal, scratch/speckle cleanup, dynamic range."""
    _check(token)
    src = _ensure_rgba(rgba)
    rgb = src[:, :, :3]

    _emit(progress, 0.2, "Removing dust speckles and fine scratches...")
    # Median-guided impulse removal: replace only pixels deviating sharply from local median
    med = cv2.medianBlur(rgb, 5)
    diff = np.abs(rgb.astype(np.int16) - med.astype(np.int16)).max(axis=2)
    impulse_mask = diff > 28
    cleaned = rgb.copy()
    cleaned[impulse_mask] = med[impulse_mask]

    _check(token)
    _emit(progress, 0.45, "Correcting color cast...")
    opaque = src[:, :, 3] > 16
    has_opaque = bool(np.any(opaque))
    # Per-channel robust percentile stretch (1%..99%) over opaque pixels to neutralize faded casts
    restored = np.empty_like(cleaned, dtype=np.float32)
    for c in range(3):
        ch = cleaned[:, :, c].astype(np.float32)
        sample = ch[opaque] if has_opaque else ch
        lo, hi = np.percentile(sample, (1.0, 99.0))
        if hi - lo > 8.0:
            ch = (ch - lo) * (255.0 / (hi - lo))
        restored[:, :, c] = np.clip(ch, 0, 255)
    restored_u8 = restored.astype(np.uint8)

    _check(token)
    _emit(progress, 0.75, "Restoring dynamic range and detail...")
    # Neutralize residual LAB a/b cast slightly and lift midtone contrast
    lab = cv2.cvtColor(restored_u8, cv2.COLOR_RGB2LAB).astype(np.float32)
    a_mean = float(lab[:, :, 1][opaque].mean()) if has_opaque else float(lab[:, :, 1].mean())
    b_mean = float(lab[:, :, 2][opaque].mean()) if has_opaque else float(lab[:, :, 2].mean())
    a_shift = (a_mean - 128.0) * 0.35
    b_shift = (b_mean - 128.0) * 0.35
    lab[:, :, 1] = np.clip(lab[:, :, 1] - a_shift, 0, 255)
    lab[:, :, 2] = np.clip(lab[:, :, 2] - b_shift, 0, 255)
    lab_u8 = lab.astype(np.uint8)

    l_ch, a_ch, b_ch = cv2.split(lab_u8)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    l_ch = clahe.apply(l_ch)
    final_rgb = cv2.cvtColor(cv2.merge([l_ch, a_ch, b_ch]), cv2.COLOR_LAB2RGB)

    # Gentle edge-preserving smoothing + crispness
    final_rgb = cv2.bilateralFilter(final_rgb, d=5, sigmaColor=18, sigmaSpace=18)

    out = src.copy()
    out[:, :, :3] = final_rgb
    _emit(progress, 1.0, "Image restored")
    return out


def ai_super_resolution(
    rgba: np.ndarray,
    scale: int = 2,
    preset: str = "photo",
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Upscale an image with detail preservation using local enhancer or multi-step Lanczos."""
    _check(token)
    src = _ensure_rgba(rgba)
    factor = max(1, min(4, int(round(scale))))
    _emit(progress, 0.1, f"Preparing {factor}x super-resolution ({preset})...")

    # Try lasercraft.raster.enhance lazily first
    try:
        from lasercraft.raster.enhance import EnhanceOptions, upscale_and_enhance

        _check(token)
        opts = EnhanceOptions(scale=factor, preset=preset)
        out = upscale_and_enhance(src, opts, progress=progress, token=token)
        out = _ensure_rgba(out)
        _emit(progress, 1.0, f"Upscaled {factor}x")
        return out
    except Cancelled:
        raise
    except ImportError:
        pass
    except Exception:
        pass

    _check(token)
    if factor == 1:
        _emit(progress, 1.0, "Scale is 1x")
        return src

    h, w = src.shape[:2]
    target_w, target_h = w * factor, h * factor
    rgb = src[:, :, :3]
    alpha = src[:, :, 3]

    # Multi-step progressive Lanczos upscale for cleaner edges
    _check(token)
    _emit(progress, 0.35, "Upscaling geometry...")
    cur = rgb
    steps = 2 if factor >= 3 else 1
    for i in range(steps):
        _check(token)
        frac = (i + 1) / steps
        sw = max(1, int(round(w + (target_w - w) * frac)))
        sh = max(1, int(round(h + (target_h - h) * frac)))
        cur = cv2.resize(cur, (sw, sh), interpolation=cv2.INTER_LANCZOS4)

    _check(token)
    _emit(progress, 0.7, "Reconstructing fine detail...")
    if preset in ("line_art", "logo", "illustration"):
        # Stronger edge-preserving smoothing + crisp unsharp
        smooth = cv2.bilateralFilter(cur, d=5, sigmaColor=25, sigmaSpace=25)
        blur = cv2.GaussianBlur(smooth, (0, 0), sigmaX=1.0)
        cur = cv2.addWeighted(smooth, 1.55, blur, -0.55, 0)
    else:
        # Photo preset: balanced detail sharpening
        blur = cv2.GaussianBlur(cur, (0, 0), sigmaX=1.1)
        cur = cv2.addWeighted(cur, 1.35, blur, -0.35, 0)

    alpha_up = cv2.resize(alpha, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
    out = np.empty((target_h, target_w, 4), dtype=np.uint8)
    out[:, :, :3] = np.clip(cur, 0, 255).astype(np.uint8)
    out[:, :, 3] = alpha_up
    _emit(progress, 1.0, f"Upscaled {factor}x")
    return out


def ai_auto_cleanup(
    rgba: np.ndarray,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Remove JPEG compression artifacts, dust speckles, and stray transparent edge noise."""
    _check(token)
    src = _ensure_rgba(rgba)
    rgb = src[:, :, :3]
    alpha = src[:, :, 3].copy()

    _emit(progress, 0.25, "Removing JPEG artifacts and chroma noise...")
    # Edge-preserving denoise (fast bilateral + gentle NLM on smaller images)
    if max(rgb.shape[:2]) <= 1200:
        clean_rgb = cv2.fastNlMeansDenoisingColored(rgb, None, h=5, hColor=5, templateWindowSize=7, searchWindowSize=15)
    else:
        clean_rgb = cv2.bilateralFilter(rgb, d=7, sigmaColor=28, sigmaSpace=28)

    _check(token)
    _emit(progress, 0.55, "Removing dust speckles...")
    med = cv2.medianBlur(clean_rgb, 3)
    diff = np.abs(clean_rgb.astype(np.int16) - med.astype(np.int16)).max(axis=2)
    clean_rgb[diff > 32] = med[diff > 32]

    _check(token)
    _emit(progress, 0.8, "Cleaning alpha noise...")
    # Zero out near-transparent fringe noise and remove tiny isolated alpha specks
    alpha[alpha < 12] = 0
    if np.any(alpha == 0) and np.any(alpha > 0):
        fg_bin = (alpha > 0).astype(np.uint8)
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(fg_bin, connectivity=8)
        min_area = max(4, int(alpha.size * 0.00005))
        keep = stats[:, cv2.CC_STAT_AREA] >= min_area
        keep[0] = False
        alpha[~keep[labels]] = 0

    out = np.empty_like(src)
    out[:, :, :3] = clean_rgb
    out[:, :, 3] = alpha
    _emit(progress, 1.0, "Auto-cleanup complete")
    return out


def ai_sketch_to_line_art(
    rgba: np.ndarray,
    thickness: int = 1,
    clean_level: int = 50,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Convert a pencil/rough sketch into crisp black-on-transparent clean line art.

    Uses adaptive illumination normalization to remove uneven paper lighting, followed
    by adaptive thresholding, speckle removal, and morphological thickness control.
    """
    _check(token)
    src = _ensure_rgba(rgba)
    clean = int(np.clip(clean_level, 0, 100))
    thick = int(np.clip(thickness, 1, 8))

    _emit(progress, 0.15, "Normalizing paper illumination...")
    rgb = _composite_on_white(src)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)

    # Illumination normalization: divide by smooth background estimate
    bg_sigma = max(11, int(min(gray.shape[:2]) * 0.04) | 1)
    bg = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), sigmaX=bg_sigma)
    norm = np.clip((gray.astype(np.float32) / np.maximum(bg, 1.0)) * 255.0, 0, 255).astype(np.uint8)

    _check(token)
    _emit(progress, 0.45, "Extracting clean ink strokes...")
    # Combine adaptive threshold with clean_level-tuned C offset
    block_size = max(11, (min(gray.shape[:2]) // 32) | 1)
    if block_size % 2 == 0:
        block_size += 1
    c_offset = 4.0 + (clean / 100.0) * 18.0
    ink = cv2.adaptiveThreshold(
        norm,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY_INV,
        block_size,
        c_offset,
    )

    _check(token)
    _emit(progress, 0.7, "Removing speckles and smoothing strokes...")
    # Remove tiny noise specks via vectorized connected-components LUT
    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(ink, connectivity=8)
    min_speck = max(2, int(2 + (clean / 100.0) * 18))
    keep = stats[:, cv2.CC_STAT_AREA] >= min_speck
    keep[0] = False
    ink[~keep[labels]] = 0

    # Morphological thickness adjustment & smoothing
    if thick > 1:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (thick, thick))
        ink = cv2.dilate(ink, k, iterations=1)
    k_smooth = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, k_smooth)
    ink_alpha = cv2.GaussianBlur(ink, (3, 3), 0.6)

    # Respect original alpha mask
    orig_alpha = src[:, :, 3].astype(np.float32) / 255.0
    final_alpha = np.clip(ink_alpha.astype(np.float32) * orig_alpha, 0, 255).astype(np.uint8)

    out = np.zeros_like(src)
    out[:, :, 3] = final_alpha  # Crisp black (0, 0, 0) on transparent
    _emit(progress, 1.0, "Line art extracted")
    return out


def ai_photo_to_illustration(
    rgba: np.ndarray,
    num_colors: int = 12,
    edge_strength: float = 0.7,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> np.ndarray:
    """Stylize a photo into a flat-color illustration with crisp ink edges."""
    _check(token)
    src = _ensure_rgba(rgba)
    k = max(2, min(64, int(num_colors)))
    edge_s = float(np.clip(edge_strength, 0.0, 1.0))

    _emit(progress, 0.15, "Smoothing textures with bilateral filter...")
    rgb = src[:, :, :3]
    smooth = rgb.copy()
    for _ in range(3):
        _check(token)
        smooth = cv2.bilateralFilter(smooth, d=7, sigmaColor=45, sigmaSpace=45)

    _check(token)
    _emit(progress, 0.45, f"Quantizing palette to {k} colors...")
    h, w = smooth.shape[:2]
    # Subsample pixels if large for fast k-means, then assign all pixels to nearest center
    flat = smooth.reshape(-1, 3).astype(np.float32)
    max_samples = 25000
    if flat.shape[0] > max_samples:
        step = max(1, flat.shape[0] // max_samples)
        samples = flat[::step]
    else:
        samples = flat

    k_eff = min(k, samples.shape[0])
    if k_eff < 2:
        quantized = smooth.copy()
    else:
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
        _, _, centers = cv2.kmeans(samples, k_eff, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
        # Chunked nearest-center assignment (prevents multi-GB allocation on large photos)
        n_pix = flat.shape[0]
        nearest = np.empty(n_pix, dtype=np.int32)
        chunk_sz = 150_000
        for start in range(0, n_pix, chunk_sz):
            _check(token)
            end = min(n_pix, start + chunk_sz)
            diff = flat[start:end, None, :] - centers[None, :, :]
            sq_dists = np.einsum("ijk,ijk->ij", diff, diff)
            nearest[start:end] = np.argmin(sq_dists, axis=1)
        quantized = np.clip(centers[nearest].reshape(h, w, 3), 0, 255).astype(np.uint8)

    _check(token)
    _emit(progress, 0.75, "Drawing crisp ink outlines...")
    if edge_s > 0.0:
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        gray_med = cv2.medianBlur(gray, 5)
        edges = cv2.adaptiveThreshold(
            gray_med, 255, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 9, 6
        )
        edge_mask = (255 - edges).astype(np.float32) / 255.0  # 1 on edges, 0 elsewhere
        darken = 1.0 - edge_mask * edge_s * 0.88
        quantized = np.clip(quantized.astype(np.float32) * darken[:, :, None], 0, 255).astype(np.uint8)

    out = src.copy()
    out[:, :, :3] = quantized
    _emit(progress, 1.0, "Illustration created")
    return out


def ai_segment_regions(
    rgba: np.ndarray,
    num_regions: int = 5,
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> tuple[np.ndarray, list[np.ndarray]]:
    """Segment an image into ``num_regions`` coherent regions using LAB + spatial K-means.

    Returns ``(preview_rgba, region_masks)`` where ``region_masks`` is a list of uint8
    binary masks (values 0 or 255, shape ``(H, W)``).
    """
    _check(token)
    src = _ensure_rgba(rgba)
    h, w = src.shape[:2]
    k = max(2, min(16, int(num_regions)))

    _emit(progress, 0.15, f"Extracting LAB + spatial features ({k} regions)...")
    max_dim = 320
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        sw, sh = max(2, int(round(w * scale))), max(2, int(round(h * scale)))
        small = cv2.resize(src[:, :, :3], (sw, sh), interpolation=cv2.INTER_AREA)
    else:
        sw, sh = w, h
        small = src[:, :, :3]

    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).astype(np.float32)
    yy, xx = np.mgrid[0:sh, 0:sw].astype(np.float32)
    spatial_weight = 35.0
    features = np.stack(
        [
            lab[:, :, 0],
            lab[:, :, 1],
            lab[:, :, 2],
            (xx / max(1.0, float(sw - 1))) * spatial_weight,
            (yy / max(1.0, float(sh - 1))) * spatial_weight,
        ],
        axis=-1,
    ).reshape(-1, 5)

    _check(token)
    _emit(progress, 0.5, "Clustering image regions...")
    k_eff = min(k, features.shape[0])
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 25, 1.0)
    _, labels, _ = cv2.kmeans(features, k_eff, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    label_map = labels.reshape(sh, sw).astype(np.uint8)

    if (sw, sh) != (w, h):
        label_map = cv2.resize(label_map, (w, h), interpolation=cv2.INTER_NEAREST)

    _check(token)
    _emit(progress, 0.8, "Building region masks and preview...")
    palette = [
        (231, 76, 60),
        (52, 152, 219),
        (46, 204, 113),
        (241, 196, 15),
        (155, 89, 182),
        (230, 126, 34),
        (26, 188, 156),
        (236, 112, 99),
        (93, 173, 226),
        (88, 214, 141),
        (244, 208, 63),
        (175, 122, 197),
        (235, 152, 78),
        (72, 201, 176),
        (149, 165, 166),
        (52, 73, 94),
    ]

    preview_rgb = np.zeros((h, w, 3), dtype=np.uint8)
    masks: list[np.ndarray] = []
    for idx in range(k_eff):
        mask = np.where(label_map == idx, 255, 0).astype(np.uint8)
        masks.append(mask)
        color = palette[idx % len(palette)]
        preview_rgb[label_map == idx] = color

    # Blend 60% colorized regions with 40% original for visual clarity
    blended = cv2.addWeighted(src[:, :, :3], 0.4, preview_rgb, 0.6, 0)
    # Highlight ALL region boundaries via morphological gradient (works for every k_eff up to 16)
    k3 = np.ones((3, 3), dtype=np.uint8)
    edges = cv2.dilate(label_map, k3) != cv2.erode(label_map, k3)
    blended[edges] = (20, 20, 20)

    preview = src.copy()
    preview[:, :, :3] = blended
    _emit(progress, 1.0, f"Segmented {len(masks)} regions")
    return preview, masks


def ai_vector_assist(
    rgba: np.ndarray,
    style: str = "logo",
    progress: ProgressFn | None = None,
    token: CancelToken | None = None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Pre-process an image for optimal SVG vectorization and recommend ``TraceParams``.

    Parameters
    ----------
    rgba:
        Input RGBA image.
    style:
        Target tracing style: ``"logo"``, ``"sketch"``, ``"photo"``, ``"silhouette"``, or ``"laser"``.

    Returns
    -------
    tuple[np.ndarray, dict[str, Any]]
        ``(preprocessed_rgba, recommended_trace_params)``
    """
    _check(token)
    src = _ensure_rgba(rgba)
    st = (style or "logo").lower().strip()
    _emit(progress, 0.15, f"Optimizing image for '{st}' vector tracing...")

    if st == "sketch":
        prepped = ai_sketch_to_line_art(src, thickness=1, clean_level=55, progress=None, token=token)
        params: dict[str, Any] = {
            "mode": "sketch",
            "threshold": 128,
            "noise_filter": 3,
            "smoothing": 0.65,
            "stroke_width": 1.0,
            "invert": False,
        }
    elif st == "silhouette":
        cut = ai_remove_background(src, mode="product", progress=None, token=token)
        alpha = cut[:, :, 3]
        _, bin_a = cv2.threshold(alpha, 127, 255, cv2.THRESH_BINARY)
        prepped = np.zeros_like(cut)
        prepped[:, :, 3] = bin_a
        params = {
            "mode": "silhouette",
            "threshold": 128,
            "noise_filter": 4,
            "smoothing": 0.75,
            "stroke_width": 0.5,
            "invert": False,
        }
    elif st == "laser":
        rgb = _composite_on_white(src)
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        blur = cv2.bilateralFilter(gray, d=5, sigmaColor=30, sigmaSpace=30)
        _, otsu = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        prepped = np.empty_like(src)
        prepped[:, :, 0] = otsu
        prepped[:, :, 1] = otsu
        prepped[:, :, 2] = otsu
        prepped[:, :, 3] = src[:, :, 3]
        params = {
            "mode": "outlines",
            "threshold": 128,
            "noise_filter": 4,
            "smoothing": 0.7,
            "stroke_width": 0.1,
            "invert": False,
        }
    elif st == "photo":
        prepped = ai_photo_to_illustration(src, num_colors=8, edge_strength=0.45, progress=None, token=token)
        params = {
            "mode": "photo_simplify",
            "threshold": 128,
            "noise_filter": 5,
            "smoothing": 0.6,
            "stroke_width": 0.5,
            "num_colors": 8,
            "invert": False,
        }
    else:  # "logo" (default)
        cleaned = ai_auto_cleanup(src, progress=None, token=token)
        prepped = ai_photo_to_illustration(cleaned, num_colors=6, edge_strength=0.2, progress=None, token=token)
        params = {
            "mode": "logo",
            "threshold": 128,
            "noise_filter": 3,
            "smoothing": 0.8,
            "stroke_width": 0.5,
            "num_colors": 6,
            "invert": False,
        }

    _check(token)
    _emit(progress, 1.0, "Vector pre-processing complete")
    return prepped, params
