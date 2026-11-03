"""Core image processing, PhotoRoom-grade AI background removal, cutout, super-resolution, and SVG tracing."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
import shutil
import subprocess
import tempfile

import cv2
import numpy as np
from PIL import Image
from PyQt6.QtCore import QByteArray, QRectF, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer


SUPPORTED_INPUT_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".ico", ".gif", ".svg"
}

EXPORT_FORMATS = [
    ("SVG", ".svg", "Scalable Vector Graphics (Laser & Cut Ready)"),
    ("PNG", ".png", "PNG Image (Supports Transparency)"),
    ("JPG", ".jpg", "JPEG Image (Compact Photo Format)"),
    ("WEBP", ".webp", "WebP Image (Modern High Compression)"),
    ("BMP", ".bmp", "Bitmap Image (Uncompressed)"),
    ("TIFF", ".tiff", "TIFF Image (Print & Archival)"),
    ("ICO", ".ico", "Icon File (Multi-resolution Icon)"),
    ("PDF", ".pdf", "PDF Document (Printable / Vector Ready)"),
]

RMBG14_MODEL_PATH = os.path.expanduser("~/.rembg/models/rmbg14/rmbg14_quantized.onnx")


@dataclass
class AdjustmentParams:
    """Non-destructive live adjustments for image & laser preparation."""
    brightness: int = 0          # -100 to +100
    contrast: int = 0            # -100 to +100
    blur: int = 0                # 0 to 10
    despeckle: int = 0           # 0 to 10 (morphological noise cleanup)
    invert: bool = False
    bw_mode: bool = False        # Laser B&W threshold preview mode
    threshold: int = 140         # 0 to 255
    adaptive_threshold: bool = False
    transparent_white_in_bw: bool = False

    def is_identity(self) -> bool:
        return (
            self.brightness == 0
            and self.contrast == 0
            and self.blur == 0
            and self.despeckle == 0
            and not self.invert
            and not self.bw_mode
        )


@dataclass
class SvgParams:
    """Parameters for SVG vectorization & laser engraving line generation."""
    trace_mode: str = "silhouette"  # silhouette | outlines | centerline | edges | color
    threshold: int = 140            # 0 to 255 (used when image is not already B&W)
    turdsize: int = 4               # 0 to 100 (ignore speckles smaller than N px)
    smoothness: float = 1.0         # 0.0 to 1.34 (potrace alphamax corner smoothing)
    stroke_width: float = 1.2       # Stroke width for outline/centerline modes
    edge_low: int = 60              # Canny edge lower threshold
    edge_high: int = 160            # Canny edge upper threshold
    invert_trace: bool = False      # Trace light areas instead of dark areas
    manual_paths: list[tuple[list[tuple[float, float]], bool]] = field(default_factory=list)


def load_image_rgba(path: str) -> np.ndarray:
    """Load any supported raster or SVG file into an RGBA uint8 numpy array (H, W, 4)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".svg":
        renderer = QSvgRenderer(path)
        if not renderer.isValid():
            raise ValueError(f"Invalid or corrupted SVG file: {path}")
        default_size = renderer.defaultSize()
        w = max(default_size.width(), 800)
        h = max(default_size.height(), 800)
        if w < 800 and h < 800:
            scale = 1200.0 / max(w, h, 1)
            w = int(w * scale)
            h = int(h * scale)
        qimg = QImage(w, h, QImage.Format.Format_RGBA8888)
        qimg.fill(Qt.GlobalColor.transparent)
        painter = QPainter(qimg)
        renderer.render(painter, QRectF(0, 0, w, h))
        painter.end()
        ptr = qimg.bits()
        ptr.setsize(h * w * 4)
        arr = np.frombuffer(ptr, np.uint8).reshape((h, w, 4)).copy()
        return arr

    with Image.open(path) as img:
        img_rgba = img.convert("RGBA")
        return np.array(img_rgba, dtype=np.uint8)


def qimage_from_rgba(rgba: np.ndarray) -> QImage:
    """Convert an RGBA uint8 numpy array (H, W, 4) into a QImage."""
    if not rgba.flags["C_CONTIGUOUS"]:
        rgba = np.ascontiguousarray(rgba)
    h, w, _ = rgba.shape
    qimg = QImage(rgba.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def apply_adjustments(base_rgba: np.ndarray, params: AdjustmentParams) -> np.ndarray:
    """Apply live non-destructive adjustments (brightness, contrast, blur, despeckle, B&W threshold)."""
    if params.is_identity():
        return base_rgba.copy()

    out = base_rgba.copy()
    rgb = out[:, :, :3].astype(np.float32)
    alpha = out[:, :, 3].copy()

    # 1. Brightness & Contrast
    if params.brightness != 0 or params.contrast != 0:
        c = params.contrast * 2.55
        factor = (259.0 * (c + 255.0)) / (255.0 * (259.0 - c + 1e-5))
        rgb = factor * (rgb - 128.0) + 128.0 + (params.brightness * 2.0)
        rgb = np.clip(rgb, 0, 255)

    rgb_u8 = rgb.astype(np.uint8)

    # 2. Invert RGB
    if params.invert:
        rgb_u8 = 255 - rgb_u8

    # 3. Blur / Smooth
    if params.blur > 0:
        k = params.blur * 2 + 1
        rgb_u8 = cv2.GaussianBlur(rgb_u8, (k, k), 0)

    # 4. B&W Laser Threshold Mode
    if params.bw_mode:
        alpha_f = (alpha.astype(np.float32) / 255.0)[:, :, None]
        comp_rgb = (rgb_u8.astype(np.float32) * alpha_f + 255.0 * (1.0 - alpha_f)).astype(np.uint8)
        gray = cv2.cvtColor(comp_rgb, cv2.COLOR_RGB2GRAY)

        if params.adaptive_threshold:
            block_size = max(11, (min(gray.shape[:2]) // 20) | 1)
            if block_size % 2 == 0:
                block_size += 1
            c_offset = max(2, (255 - params.threshold) // 10)
            bw = cv2.adaptiveThreshold(
                gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, block_size, c_offset
            )
        else:
            _, bw = cv2.threshold(gray, params.threshold, 255, cv2.THRESH_BINARY)

        bw[alpha < 20] = 255

        if params.despeckle > 0:
            k_size = params.despeckle * 2 + 1
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_size, k_size))
            bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, kernel)
            bw = cv2.morphologyEx(bw, cv2.MORPH_OPEN, kernel)

        rgb_u8 = np.stack([bw, bw, bw], axis=-1)
        if params.transparent_white_in_bw:
            new_alpha = np.where(bw == 0, 255, 0).astype(np.uint8)
            alpha = np.minimum(alpha, new_alpha)
    else:
        if params.despeckle > 0:
            k_size = params.despeckle * 2 + 1
            rgb_u8 = cv2.medianBlur(rgb_u8, k_size)

    out[:, :, :3] = rgb_u8
    out[:, :, 3] = alpha
    return out


# ------------------------------------------------------------------
# PhotoRoom-Grade AI Background Removal (BRIA RMBG-1.4 + Edge Matting)
# ------------------------------------------------------------------
_RMBG14_ORT_SESSION = None
_REMBG_FALLBACK_SESSION = None


def refine_alpha_and_decontaminate(rgba: np.ndarray, raw_alpha: np.ndarray) -> np.ndarray:
    """
    PhotoRoom-style edge refinement & foreground color decontamination (defringing).
    Eliminates background color halos along semi-transparent edges.
    """
    out = rgba.copy()
    rgb = out[:, :, :3]
    existing_alpha = out[:, :, 3].astype(np.float32) / 255.0

    # Smooth staircase artifacts on raw mask while keeping steep transitions crisp
    alpha_f = raw_alpha.astype(np.float32) / 255.0
    # Contrast stretch soft boundary slightly for clean studio cutout edges
    alpha_f = np.clip((alpha_f - 0.04) / 0.92, 0.0, 1.0)
    alpha_u8 = (alpha_f * 255.0).astype(np.uint8)

    # Foreground color decontamination: propagate pure interior foreground RGB into edge fringe
    interior_mask = alpha_u8 >= 235
    edge_fringe_mask = (alpha_u8 > 5) & (alpha_u8 < 235)

    if np.any(interior_mask) and np.any(edge_fringe_mask):
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        # Zero out non-interior pixels and dilate pure foreground colors outward
        fg_only = np.where(interior_mask[:, :, None], rgb, 0)
        mask_u8 = interior_mask.astype(np.uint8) * 255
        dilated_fg = fg_only.copy()
        dilated_mask = mask_u8.copy()
        for _ in range(3):
            next_fg = cv2.dilate(dilated_fg, kernel, iterations=1)
            next_mask = cv2.dilate(dilated_mask, kernel, iterations=1)
            newly_filled = (dilated_mask == 0) & (next_mask > 0)
            dilated_fg[newly_filled] = next_fg[newly_filled]
            dilated_mask = next_mask

        # Blend decontaminated foreground color into semi-transparent border pixels
        edge_weight = (1.0 - (alpha_u8.astype(np.float32) / 255.0))[:, :, None]
        has_valid_fg = (dilated_mask > 0) & edge_fringe_mask
        blended_rgb = (
            rgb.astype(np.float32) * (1.0 - edge_weight * 0.75)
            + dilated_fg.astype(np.float32) * (edge_weight * 0.75)
        ).astype(np.uint8)
        rgb = np.where(has_valid_fg[:, :, None], blended_rgb, rgb)

    final_alpha = np.clip(alpha_f * existing_alpha * 255.0, 0, 255).astype(np.uint8)
    out[:, :, :3] = rgb
    out[:, :, 3] = final_alpha
    return out


def remove_bg_ai(rgba: np.ndarray) -> np.ndarray:
    """
    Studio-quality AI background removal powered by BRIA RMBG-1.4 (1024x1024)
    with PhotoRoom-style edge refinement & color decontamination.
    """
    global _RMBG14_ORT_SESSION, _REMBG_FALLBACK_SESSION
    h, w, _ = rgba.shape

    # Composite onto white if image already has partial transparency before feeding to AI
    alpha_f = (rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
    rgb_comp = (rgba[:, :, :3].astype(np.float32) * alpha_f + 255.0 * (1.0 - alpha_f)).astype(np.uint8)

    # 1. Use BRIA RMBG-1.4 (1024x1024 Studio Model) if present
    if os.path.isfile(RMBG14_MODEL_PATH) and os.path.getsize(RMBG14_MODEL_PATH) > 40_000_000:
        try:
            import onnxruntime as ort

            if _RMBG14_ORT_SESSION is None:
                _RMBG14_ORT_SESSION = ort.InferenceSession(
                    RMBG14_MODEL_PATH, providers=["CPUExecutionProvider"]
                )

            # Preprocess to 1024x1024
            resized = cv2.resize(rgb_comp, (1024, 1024), interpolation=cv2.INTER_LINEAR)
            tensor = resized.astype(np.float32) / 255.0
            tensor = (tensor - 0.5) / 1.0
            tensor = np.transpose(tensor, (2, 0, 1))[None, :, :, :]  # (1, 3, 1024, 1024)

            input_name = _RMBG14_ORT_SESSION.get_inputs()[0].name
            outputs = _RMBG14_ORT_SESSION.run(None, {input_name: tensor})
            pred = np.squeeze(outputs[0])  # (1024, 1024)
            p_min, p_max = float(pred.min()), float(pred.max())
            if p_max - p_min > 1e-6:
                pred = (pred - p_min) / (p_max - p_min)
            else:
                pred = np.zeros_like(pred)

            mask_u8 = (np.clip(pred, 0.0, 1.0) * 255.0).astype(np.uint8)
            mask_full = cv2.resize(mask_u8, (w, h), interpolation=cv2.INTER_CUBIC)
            res = refine_alpha_and_decontaminate(rgba, mask_full)
            if np.max(res[:, :, 3]) >= 15:
                return res
        except Exception:
            pass

    # 2. Fallback to u2netp + edge decontamination
    try:
        from rembg import new_session, remove

        if _REMBG_FALLBACK_SESSION is None:
            _REMBG_FALLBACK_SESSION = new_session("u2netp")

        pil_in = Image.fromarray(rgb_comp, mode="RGB")
        pil_out = remove(pil_in, session=_REMBG_FALLBACK_SESSION)
        raw_alpha = np.array(pil_out.convert("RGBA"), dtype=np.uint8)[:, :, 3]
        res = refine_alpha_and_decontaminate(rgba, raw_alpha)
        if np.max(res[:, :, 3]) < 15:
            return remove_bg_smart_border(rgba, tolerance=32, feather=1)
        return res
    except Exception:
        return remove_bg_smart_border(rgba, tolerance=32, feather=1)


def remove_bg_smart_border(
    rgba: np.ndarray, tolerance: int = 32, feather: int = 1
) -> np.ndarray:
    """Automatically detect background color from image borders/corners and remove it instantly."""
    h, w, _ = rgba.shape
    rgb = rgba[:, :, :3]
    top = rgb[0, :, :]
    bottom = rgb[h - 1, :, :]
    left = rgb[:, 0, :]
    right = rgb[:, w - 1, :]
    border_pixels = np.concatenate([top, bottom, left, right], axis=0)
    median_rgb = tuple(int(v) for v in np.median(border_pixels, axis=0))
    return remove_bg_color(
        rgba,
        target_rgb=median_rgb,
        tolerance=tolerance,
        feather=feather,
        contiguous_only=True,
        seed_point=None,
    )


def remove_bg_color(
    rgba: np.ndarray,
    target_rgb: tuple[int, int, int] = (255, 255, 255),
    tolerance: int = 35,
    feather: int = 2,
    contiguous_only: bool = True,
    seed_point: tuple[int, int] | None = None,
) -> np.ndarray:
    """Remove background by color similarity (with optional contiguous flood-fill)."""
    h, w, _ = rgba.shape
    out = rgba.copy()
    rgb = out[:, :, :3].astype(np.float32)
    alpha = out[:, :, 3].astype(np.float32)

    target = np.array(target_rgb, dtype=np.float32).reshape((1, 1, 3))
    dist = np.linalg.norm(rgb - target, axis=2)
    thresh_dist = (tolerance / 100.0) * 441.67

    color_match = (dist <= thresh_dist).astype(np.uint8)

    if contiguous_only:
        num_labels, labels = cv2.connectedComponents(color_match, connectivity=8)
        remove_mask = np.zeros((h, w), dtype=bool)

        if seed_point is not None:
            sx, sy = seed_point
            if 0 <= sx < w and 0 <= sy < h:
                seed_label = labels[sy, sx]
                if seed_label > 0:
                    remove_mask |= (labels == seed_label)
        else:
            border_labels = set()
            border_labels.update(np.unique(labels[0, :]).tolist())
            border_labels.update(np.unique(labels[h - 1, :]).tolist())
            border_labels.update(np.unique(labels[:, 0]).tolist())
            border_labels.update(np.unique(labels[:, w - 1]).tolist())
            border_labels.discard(0)
            if border_labels:
                remove_mask = np.isin(labels, list(border_labels))

        if feather > 0:
            keep_mask = (~remove_mask).astype(np.float32)
            k = feather * 2 + 1
            keep_mask = cv2.GaussianBlur(keep_mask, (k, k), 0)
            keep_mask[remove_mask] = 0.0
            new_alpha = alpha * keep_mask
        else:
            new_alpha = np.where(remove_mask, 0.0, alpha)
    else:
        if feather > 0:
            ramp = max(feather * 6.0, 4.0)
            factor = np.clip((dist - thresh_dist) / ramp, 0.0, 1.0)
            new_alpha = alpha * factor
        else:
            new_alpha = np.where(color_match > 0, 0.0, alpha)

    out[:, :, 3] = np.clip(new_alpha, 0, 255).astype(np.uint8)
    return out


# ------------------------------------------------------------------
# Interactive Cutout Tools (Lasso / Polygon / Smart Object GrabCut)
# ------------------------------------------------------------------
def apply_cutout_polygon(
    rgba: np.ndarray,
    points: list[tuple[float, float]],
    mode: str = "keep",
    feather: int = 1,
) -> np.ndarray:
    """
    Cut out a region defined by polygon/lasso points.
    mode="keep": Keep inside selection, make outside transparent.
    mode="remove": Delete inside selection (punch hole), keep outside.
    """
    if len(points) < 3:
        return rgba.copy()

    h, w, _ = rgba.shape
    mask = np.zeros((h, w), dtype=np.uint8)
    pts_arr = np.array([[int(round(x)), int(round(y))] for x, y in points], dtype=np.int32)
    cv2.fillPoly(mask, [pts_arr], 255)

    if feather > 0:
        k = feather * 2 + 1
        mask_f = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (k, k), 0)
    else:
        mask_f = mask.astype(np.float32) / 255.0

    out = rgba.copy()
    alpha_f = out[:, :, 3].astype(np.float32) / 255.0

    if mode == "keep":
        new_alpha = alpha_f * mask_f
    else:
        new_alpha = alpha_f * (1.0 - mask_f)

    out[:, :, 3] = np.clip(new_alpha * 255.0, 0, 255).astype(np.uint8)
    return out


def apply_smart_object_cutout(
    rgba: np.ndarray,
    points: list[tuple[float, float]],
) -> np.ndarray:
    """
    Smart Object Cutout: Uses GrabCut + Edge Refinement inside the user's drawn lasso/box
    to automatically snap to the object's exact contours.
    """
    if len(points) < 3:
        return rgba.copy()

    h, w, _ = rgba.shape
    pts_arr = np.array([[int(np.clip(x, 0, w - 1)), int(np.clip(y, 0, h - 1))] for x, y in points], dtype=np.int32)
    x, y, bw, bh = cv2.boundingRect(pts_arr)
    if bw < 8 or bh < 8:
        return apply_cutout_polygon(rgba, points, mode="keep", feather=1)

    # Composite onto white for GrabCut RGB analysis
    alpha_f = (rgba[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
    rgb = (rgba[:, :, :3].astype(np.float32) * alpha_f + 255.0 * (1.0 - alpha_f)).astype(np.uint8)

    gc_mask = np.full((h, w), cv2.GC_BGD, dtype=np.uint8)
    poly_mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillPoly(poly_mask, [pts_arr], 255)

    # Mark inside polygon as probable foreground, and inner core as definite foreground
    gc_mask[poly_mask > 0] = cv2.GC_PR_FGD
    erode_k = max(3, min(bw, bh) // 8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (erode_k, erode_k))
    core_mask = cv2.erode(poly_mask, kernel, iterations=1)
    if np.any(core_mask > 0):
        gc_mask[core_mask > 0] = cv2.GC_FGD

    bgd_model = np.zeros((1, 65), np.float64)
    fgd_model = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(rgb, gc_mask, (x, y, bw, bh), bgd_model, fgd_model, 4, cv2.GC_INIT_WITH_MASK)
        fg_mask = np.where(
            (gc_mask == cv2.GC_FGD) | (gc_mask == cv2.GC_PR_FGD), 255, 0
        ).astype(np.uint8)
        # Constrain strictly to user's polygon
        fg_mask = np.minimum(fg_mask, poly_mask)
        if np.max(fg_mask) == 0:
            return apply_cutout_polygon(rgba, points, mode="keep", feather=1)
        return refine_alpha_and_decontaminate(rgba, fg_mask)
    except Exception:
        return apply_cutout_polygon(rgba, points, mode="keep", feather=1)


# ------------------------------------------------------------------
# Resolution Upgrading / Super-Resolution & Crisp Enhancement
# ------------------------------------------------------------------
def upscale_and_enhance(
    rgba: np.ndarray,
    scale: int = 2,
    mode: str = "photo",
) -> np.ndarray:
    """
    Upgrade image resolution (1x clarify, 2x HD, 4x Ultra HD) with edge-preserving super-resolution.
    mode="photo": Natural photo & portrait enhancement (denoise + edge-preserving + CLAHE + unsharp mask).
    mode="art": Crisp vector-like upscaling for logos, text, line-art, and laser engraving prep.
    """
    h, w, _ = rgba.shape
    scale = max(1, min(4, int(scale)))
    # Cap maximum dimension at 6000px to prevent out-of-memory on huge 4x upscales
    if max(h * scale, w * scale) > 6000:
        scale = max(1, 6000 // max(h, w))

    target_w, target_h = w * scale, h * scale
    rgb = rgba[:, :, :3]
    alpha = rgba[:, :, 3]

    # Step 1: High-order Lanczos4 interpolation
    if scale > 1:
        up_rgb = cv2.resize(rgb, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
        up_alpha = cv2.resize(alpha, (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
    else:
        up_rgb = rgb.copy()
        up_alpha = alpha.copy()

    if mode == "art":
        # Vector-like edge reconstruction for logos, text, and laser graphics:
        # Bilateral filter removes pixelation stair-stepping while keeping color boundaries steep
        smooth = cv2.bilateralFilter(up_rgb, d=7, sigmaColor=45, sigmaSpace=45)
        # Strong high-slope unsharp mask to make edges razor-sharp
        gaussian = cv2.GaussianBlur(smooth, (0, 0), sigmaX=1.4)
        crisp_rgb = cv2.addWeighted(smooth, 1.85, gaussian, -0.85, 0)
        # Anti-alias and sharpen alpha contour
        if scale > 1:
            up_alpha_blur = cv2.GaussianBlur(up_alpha, (3, 3), 0)
            up_alpha = np.clip((up_alpha_blur.astype(np.float32) - 96.0) * (255.0 / 64.0), 0, 255).astype(np.uint8)
        return np.dstack([crisp_rgb, up_alpha])

    # Photo & Subject Super-Resolution pipeline:
    # 1. Edge-preserving bilateral filter removes compression blockiness
    denoised = cv2.bilateralFilter(up_rgb, d=5, sigmaColor=28, sigmaSpace=28)

    # 2. Subtle local micro-contrast enhancement in LAB luminance channel
    lab = cv2.cvtColor(denoised, cv2.COLOR_RGB2LAB)
    l_chan, a_chan, b_chan = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=1.4, tileGridSize=(8, 8))
    l_enhanced = clahe.apply(l_chan)
    l_blended = cv2.addWeighted(l_chan, 0.65, l_enhanced, 0.35, 0)
    enhanced_rgb = cv2.cvtColor(cv2.merge([l_blended, a_chan, b_chan]), cv2.COLOR_LAB2RGB)

    # 3. Multi-scale unsharp mask for fine detail recovery
    fine_blur = cv2.GaussianBlur(enhanced_rgb, (0, 0), sigmaX=1.0)
    sharpened = cv2.addWeighted(enhanced_rgb, 1.55, fine_blur, -0.55, 0)

    # 4. Clean smooth alpha border
    if scale > 1:
        up_alpha = cv2.GaussianBlur(up_alpha, (3, 3), 0)

    return np.dstack([sharpened, up_alpha])


def auto_trim_transparent(rgba: np.ndarray, padding: int = 8) -> np.ndarray:
    """Trim transparent borders around the non-transparent content."""
    alpha = rgba[:, :, 3]
    coords = cv2.findNonZero((alpha > 10).astype(np.uint8))
    if coords is None:
        return rgba.copy()
    x, y, w, h = cv2.boundingRect(coords)
    img_h, img_w = rgba.shape[:2]
    x0 = max(0, x - padding)
    y0 = max(0, y - padding)
    x1 = min(img_w, x + w + padding)
    y1 = min(img_h, y + h + padding)
    return rgba[y0:y1, x0:x1].copy()


# ------------------------------------------------------------------
# Interactive Vector Tracing & SVG Generation
# ------------------------------------------------------------------
def extract_interactive_trace_contours(
    rgba: np.ndarray, svg_params: SvgParams
) -> list[np.ndarray]:
    """
    Extract vector contours as a list of (N, 2) point arrays so the user can view
    the live trace overlay on top of the image or click individual contours.
    """
    binary = _prepare_binary_for_trace(rgba, svg_params)
    fg = (binary == 0).astype(np.uint8) * 255
    contours, _ = cv2.findContours(fg, cv2.RETR_LIST, cv2.CHAIN_APPROX_TC89_KCOS)
    result = []
    for cnt in contours:
        if len(cnt) < 2:
            continue
        area = cv2.contourArea(cnt)
        if area < svg_params.turdsize and svg_params.trace_mode != "centerline":
            continue
        epsilon = max(0.4, (1.35 - svg_params.smoothness) * 1.2)
        approx = cv2.approxPolyDP(cnt, epsilon, svg_params.trace_mode != "centerline").reshape(-1, 2)
        if len(approx) >= 2:
            result.append(approx)
    return result


def magic_wand_trace_region(
    rgba: np.ndarray, seed_pt: tuple[int, int], tolerance: int = 32
) -> list[tuple[float, float]]:
    """
    Click any spot on the image to automatically trace the boundary contour of that contiguous region!
    """
    h, w, _ = rgba.shape
    sx, sy = seed_pt
    if not (0 <= sx < w and 0 <= sy < h):
        return []

    target_rgba = rgba[sy, sx].astype(np.float32)
    diff = np.linalg.norm(rgba.astype(np.float32) - target_rgba.reshape((1, 1, 4)), axis=2)
    thresh = (tolerance / 100.0) * 441.67
    match = (diff <= thresh).astype(np.uint8)

    num_labels, labels = cv2.connectedComponents(match, connectivity=8)
    lbl = labels[sy, sx]
    if lbl == 0:
        return []
    region_mask = (labels == lbl).astype(np.uint8) * 255
    contours, _ = cv2.findContours(region_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    if not contours:
        return []
    largest = max(contours, key=cv2.contourArea)
    approx = cv2.approxPolyDP(largest, 1.2, True).reshape(-1, 2)
    return [(float(pt[0]), float(pt[1])) for pt in approx]


def _prepare_binary_for_trace(rgba: np.ndarray, svg_params: SvgParams) -> np.ndarray:
    """Prepare a binary mask (0 = foreground to trace, 255 = background) from RGBA."""
    alpha = rgba[:, :, 3].astype(np.float32) / 255.0
    rgb = rgba[:, :, :3].astype(np.float32)
    comp = (rgb * alpha[:, :, None] + 255.0 * (1.0 - alpha[:, :, None])).astype(np.uint8)
    gray = cv2.cvtColor(comp, cv2.COLOR_RGB2GRAY)

    if svg_params.trace_mode == "edges":
        blurred = cv2.GaussianBlur(gray, (3, 3), 0)
        edges = cv2.Canny(blurred, svg_params.edge_low, svg_params.edge_high)
        edges[rgba[:, :, 3] < 25] = 0
        kernel = np.ones((2, 2), np.uint8)
        edges = cv2.dilate(edges, kernel, iterations=1)
        binary = np.where(edges > 0, 0, 255).astype(np.uint8)
        return binary

    _, binary = cv2.threshold(gray, svg_params.threshold, 255, cv2.THRESH_BINARY)
    if svg_params.invert_trace:
        binary = 255 - binary
    binary[rgba[:, :, 3] < 25] = 255

    if svg_params.trace_mode == "centerline":
        from skimage.morphology import skeletonize

        fg = binary == 0
        if svg_params.turdsize > 0:
            num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(
                fg.astype(np.uint8), connectivity=8
            )
            for lbl in range(1, num_labels):
                if stats[lbl, cv2.CC_STAT_AREA] < svg_params.turdsize:
                    fg[labels == lbl] = False
        skel = skeletonize(fg)
        binary = np.where(skel, 0, 255).astype(np.uint8)

    return binary


def _format_manual_paths_svg(
    manual_paths: list[tuple[list[tuple[float, float]], bool]],
    stroke_width: float = 1.2,
) -> list[str]:
    """Format user-traced manual paths as SVG <path> elements."""
    elements = []
    for pts, closed in manual_paths:
        if len(pts) < 2:
            continue
        d_parts = [f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"]
        for x, y in pts[1:]:
            d_parts.append(f"L {x:.1f},{y:.1f}")
        if closed:
            d_parts.append("Z")
        elements.append(
            f'  <path d="{" ".join(d_parts)}" fill="none" stroke="#000000" '
            f'stroke-width="{stroke_width:.2f}" stroke-linecap="round" stroke-linejoin="round" />'
        )
    return elements


def _inject_manual_paths_into_svg(
    svg_str: str,
    manual_paths: list[tuple[list[tuple[float, float]], bool]],
    stroke_width: float,
) -> str:
    if not manual_paths:
        return svg_str
    extra = "\n".join(_format_manual_paths_svg(manual_paths, stroke_width))
    idx = svg_str.rfind("</svg>")
    if idx != -1:
        return svg_str[:idx] + f"\n<g id=\"manual-trace\">\n{extra}\n</g>\n" + svg_str[idx:]
    return svg_str


def _skeleton_to_svg(
    binary: np.ndarray,
    stroke_width: float = 1.2,
    manual_paths: list[tuple[list[tuple[float, float]], bool]] | None = None,
) -> tuple[str, dict]:
    """Convert a 1px skeleton binary mask (0 = foreground, 255 = background) into single-line SVG paths."""
    h, w = binary.shape
    fg = (binary == 0).astype(np.uint8) * 255
    contours, _ = cv2.findContours(fg, cv2.RETR_LIST, cv2.CHAIN_APPROX_TC89_KCOS)

    path_elements = []
    total_nodes = 0
    for cnt in contours:
        if len(cnt) < 2:
            continue
        pts = cnt.reshape(-1, 2)
        epsilon = 0.75
        approx = cv2.approxPolyDP(pts, epsilon, False).reshape(-1, 2)
        if len(approx) < 2:
            continue
        d_parts = [f"M {int(approx[0][0])},{int(approx[0][1])}"]
        for pt in approx[1:]:
            d_parts.append(f"L {int(pt[0])},{int(pt[1])}")
        total_nodes += len(approx)
        path_elements.append(f'  <path d="{" ".join(d_parts)}" />')

    manual_elems = _format_manual_paths_svg(manual_paths or [], stroke_width)
    svg_lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<g fill="none" stroke="#000000" stroke-width="{stroke_width:.2f}" stroke-linecap="round" stroke-linejoin="round">',
        *path_elements,
        "</g>",
        *manual_elems,
        "</svg>",
    ]
    svg_str = "\n".join(svg_lines)
    return svg_str, {
        "paths": len(path_elements) + len(manual_elems),
        "nodes": total_nodes + sum(len(p[0]) for p in (manual_paths or [])),
        "width": w,
        "height": h,
    }


def _count_svg_stats(svg_str: str, w: int, h: int) -> dict:
    """Count paths and curve/line commands in an SVG string."""
    paths = len(re.findall(r"<path\b", svg_str, re.IGNORECASE))
    d_attrs = re.findall(r'\bd="([^"]+)"', svg_str)
    nodes = sum(len(re.findall(r"[MLCQSTAZmlcqstaz]", d)) for d in d_attrs)
    return {"paths": paths, "nodes": nodes, "width": w, "height": h}


def generate_svg(rgba: np.ndarray, svg_params: SvgParams) -> tuple[str, dict]:
    """Vectorize an RGBA image into an SVG string tailored for laser engraving or cutting."""
    h, w, _ = rgba.shape

    # Pure manual trace mode if user selected "manual_only"
    if svg_params.trace_mode == "manual_only":
        manual_elems = _format_manual_paths_svg(svg_params.manual_paths, svg_params.stroke_width)
        svg_lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="no"?>',
            f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            *manual_elems,
            "</svg>",
        ]
        svg_str = "\n".join(svg_lines)
        return svg_str, _count_svg_stats(svg_str, w, h)

    if svg_params.trace_mode == "color":
        import vtracer

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_in, \
             tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp_out:
            in_path = tmp_in.name
            out_path = tmp_out.name
        try:
            Image.fromarray(rgba, mode="RGBA").save(in_path, "PNG")
            vtracer.convert_image_to_svg_py(
                in_path,
                out_path,
                colormode="color",
                hierarchical="stacked",
                mode="spline",
                filter_speckle=max(1, svg_params.turdsize),
                color_precision=6,
                layer_difference=16,
                corner_threshold=int(svg_params.smoothness * 45),
                length_threshold=4.0,
                max_iterations=10,
                splice_threshold=45,
                path_precision=2,
            )
            with open(out_path, "r", encoding="utf-8") as f:
                svg_str = f.read()
            svg_str = _inject_manual_paths_into_svg(svg_str, svg_params.manual_paths, svg_params.stroke_width)
            return svg_str, _count_svg_stats(svg_str, w, h)
        finally:
            for p in (in_path, out_path):
                if os.path.exists(p):
                    os.remove(p)

    binary = _prepare_binary_for_trace(rgba, svg_params)

    if svg_params.trace_mode == "centerline":
        return _skeleton_to_svg(
            binary,
            stroke_width=svg_params.stroke_width,
            manual_paths=svg_params.manual_paths,
        )

    potrace_bin = shutil.which("potrace")
    if potrace_bin:
        with tempfile.NamedTemporaryFile(suffix=".pgm", delete=False) as tmp_pgm, \
             tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp_svg:
            pgm_path = tmp_pgm.name
            svg_path = tmp_svg.name
        try:
            Image.fromarray(binary, mode="L").save(pgm_path)
            cmd = [
                potrace_bin,
                pgm_path,
                "-s",
                "-o", svg_path,
                "-t", str(svg_params.turdsize),
                "-a", f"{svg_params.smoothness:.2f}",
                "--flat",
            ]
            subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with open(svg_path, "r", encoding="utf-8") as f:
                svg_str = f.read()

            if svg_params.trace_mode in ("outlines", "edges"):
                scaled_sw = svg_params.stroke_width * 10.0
                svg_str = re.sub(
                    r'fill="#000000"\s+stroke="none"',
                    f'fill="none" stroke="#000000" stroke-width="{scaled_sw:.1f}" stroke-linecap="round" stroke-linejoin="round"',
                    svg_str,
                )
            svg_str = _inject_manual_paths_into_svg(svg_str, svg_params.manual_paths, svg_params.stroke_width)
            return svg_str, _count_svg_stats(svg_str, w, h)
        finally:
            for p in (pgm_path, svg_path):
                if os.path.exists(p):
                    os.remove(p)

    import vtracer

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp_in, \
         tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tmp_out:
        in_path = tmp_in.name
        out_path = tmp_out.name
    try:
        trace_rgba = np.zeros((h, w, 4), dtype=np.uint8)
        trace_rgba[binary == 0] = [0, 0, 0, 255]
        Image.fromarray(trace_rgba, mode="RGBA").save(in_path, "PNG")
        vtracer.convert_image_to_svg_py(
            in_path,
            out_path,
            colormode="binary",
            mode="spline",
            filter_speckle=max(1, svg_params.turdsize),
            corner_threshold=int(svg_params.smoothness * 45),
        )
        with open(out_path, "r", encoding="utf-8") as f:
            svg_str = f.read()
        if svg_params.trace_mode in ("outlines", "edges"):
            svg_str = re.sub(
                r'fill="[^"]*"',
                f'fill="none" stroke="#000000" stroke-width="{svg_params.stroke_width:.2f}"',
                svg_str,
            )
        svg_str = _inject_manual_paths_into_svg(svg_str, svg_params.manual_paths, svg_params.stroke_width)
        return svg_str, _count_svg_stats(svg_str, w, h)
    finally:
        for p in (in_path, out_path):
            if os.path.exists(p):
                os.remove(p)


def render_svg_to_qimage(svg_str: str, target_w: int, target_h: int) -> QImage:
    """Render an SVG string into a transparent QImage for high-resolution canvas preview."""
    data = QByteArray(svg_str.encode("utf-8"))
    renderer = QSvgRenderer(data)
    qimg = QImage(target_w, target_h, QImage.Format.Format_RGBA8888)
    qimg.fill(Qt.GlobalColor.transparent)
    if renderer.isValid():
        painter = QPainter(qimg)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter, QRectF(0, 0, target_w, target_h))
        painter.end()
    return qimg


def export_converted_file(
    rgba: np.ndarray,
    output_path: str,
    fmt: str,
    svg_params: SvgParams | None = None,
    quality: int = 92,
    bg_color: tuple[int, int, int] = (255, 255, 255),
    cached_svg: str | None = None,
) -> None:
    """Export the processed image to the selected target format."""
    fmt_upper = fmt.upper()
    if fmt_upper == "SVG":
        svg_content = cached_svg
        if not svg_content:
            svg_content, _ = generate_svg(rgba, svg_params or SvgParams())
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(svg_content)
        return

    pil_img = Image.fromarray(rgba, mode="RGBA")

    if fmt_upper in ("JPG", "JPEG", "BMP", "PDF"):
        bg = Image.new("RGB", pil_img.size, bg_color)
        bg.paste(pil_img, mask=pil_img.split()[3])
        if fmt_upper in ("JPG", "JPEG"):
            bg.save(output_path, "JPEG", quality=quality, optimize=True)
        elif fmt_upper == "BMP":
            bg.save(output_path, "BMP")
        elif fmt_upper == "PDF":
            bg.save(output_path, "PDF", resolution=300.0)
        return

    if fmt_upper == "PNG":
        pil_img.save(output_path, "PNG", optimize=True)
    elif fmt_upper == "WEBP":
        pil_img.save(output_path, "WEBP", quality=quality)
    elif fmt_upper in ("TIFF", "TIF"):
        pil_img.save(output_path, "TIFF")
    elif fmt_upper == "ICO":
        w, h = pil_img.size
        max_dim = max(w, h)
        if max_dim > 256:
            scale = 256.0 / max_dim
            pil_img = pil_img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        pil_img.save(output_path, "ICO")
    else:
        pil_img.save(output_path)
