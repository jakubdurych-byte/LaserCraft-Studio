"""Comprehensive image import, export, conversion, metadata and resizing engine."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageCms, ImageOps, features as pil_features
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer

from lasercraft.core.render import rgba_from_qimage

RAW_EXTENSIONS = {
    ".dng", ".cr2", ".cr3", ".nef", ".arw", ".orf", ".rw2", ".raf", ".pef", ".srw", ".raw",
}

RASTER_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".gif", ".ico", ".avif",
}

VECTOR_EXTENSIONS = {".svg"}

SUPPORTED_INPUT_EXTENSIONS = RASTER_EXTENSIONS | VECTOR_EXTENSIONS | RAW_EXTENSIONS


def avif_supported() -> bool:
    try:
        return bool(pil_features.check("avif"))
    except Exception:
        return False


def raw_supported() -> bool:
    try:
        import rawpy  # noqa: F401
        return True
    except Exception:
        return False


@dataclass(frozen=True)
class FormatSpec:
    code: str
    ext: str
    label: str
    supports_alpha: bool
    supports_quality: bool
    supports_metadata: bool
    vector: bool = False


EXPORT_FORMATS: list[FormatSpec] = [
    FormatSpec("PNG", ".png", "PNG — Lossless with Transparency", True, False, True),
    FormatSpec("JPG", ".jpg", "JPEG — Compact Photo", False, True, True),
    FormatSpec("WEBP", ".webp", "WebP — Modern Web Compression", True, True, True),
    FormatSpec("AVIF", ".avif", "AVIF — Next-Gen High Compression", True, True, True),
    FormatSpec("BMP", ".bmp", "BMP — Uncompressed Bitmap", False, False, False),
    FormatSpec("TIFF", ".tiff", "TIFF — Print & Archival", True, False, True),
    FormatSpec("GIF", ".gif", "GIF — Indexed Palette", True, False, False),
    FormatSpec("ICO", ".ico", "ICO — Multi-Resolution Icon", True, False, False),
    FormatSpec("SVG", ".svg", "SVG — Scalable Vector / Laser Ready", True, False, False, vector=True),
    FormatSpec("PDF", ".pdf", "PDF — Printable Document", False, False, False),
]

FORMAT_BY_CODE: dict[str, FormatSpec] = {f.code: f for f in EXPORT_FORMATS}

RESIZE_PRESETS: list[tuple[str, tuple[int, int] | None]] = [
    ("Original Size", None),
    ("4K UHD (3840 × 2160)", (3840, 2160)),
    ("Full HD (1920 × 1080)", (1920, 1080)),
    ("HD (1280 × 720)", (1280, 720)),
    ("Instagram Square (1080 × 1080)", (1080, 1080)),
    ("Web Banner (1200 × 630)", (1200, 630)),
    ("Thumbnail (512 × 512)", (512, 512)),
    ("Icon (256 × 256)", (256, 256)),
    ("A4 @ 300 DPI (2480 × 3508)", (2480, 3508)),
]


@dataclass
class ExportOptions:
    format: str = "PNG"
    quality: int = 92  # 1..100 (JPG, WEBP, AVIF)
    png_compression: int = 6  # 0..9
    lossless_webp: bool = False
    bg_color: tuple[int, int, int] = (255, 255, 255)
    keep_metadata: bool = True
    color_profile: str = "preserve"  # preserve | srgb | strip
    resize_enabled: bool = False
    width: int = 0
    height: int = 0
    keep_aspect: bool = True
    resample: str = "lanczos"  # lanczos | bicubic | bilinear | nearest
    dpi: int = 300
    ico_sizes: list[int] = field(default_factory=lambda: [16, 32, 48, 64, 128, 256])
    naming_template: str = "{name}"  # tokens: {name}, {ext}, {fmt}, {w}, {h}, {index}, {date}


EXPORT_PRESETS: dict[str, ExportOptions] = {
    "Web Optimized (WebP 85%)": ExportOptions(format="WEBP", quality=85, keep_metadata=False, color_profile="srgb"),
    "Transparent PNG (Lossless)": ExportOptions(format="PNG", png_compression=6, keep_metadata=True),
    "High-Quality Print (TIFF 300 DPI)": ExportOptions(format="TIFF", dpi=300, keep_metadata=True),
    "Compact Photo (JPG 88%)": ExportOptions(format="JPG", quality=88, keep_metadata=False, color_profile="srgb"),
    "App Icon (Multi-Size ICO)": ExportOptions(format="ICO", ico_sizes=[16, 32, 48, 64, 128, 256]),
    "Laser Ready SVG": ExportOptions(format="SVG"),
    "Printable PDF (300 DPI)": ExportOptions(format="PDF", dpi=300),
}


def format_output_name(
    template: str,
    stem: str,
    fmt: str,
    width: int,
    height: int,
    index: int = 1,
) -> str:
    spec = FORMAT_BY_CODE.get(fmt.upper(), FORMAT_BY_CODE["PNG"])
    date_str = datetime.now().strftime("%Y%m%d")
    rendered = template.format(
        name=stem,
        fmt=spec.code.lower(),
        ext=spec.ext.lstrip("."),
        w=width,
        h=height,
        index=f"{index:03d}",
        date=date_str,
    )
    if not rendered.lower().endswith(spec.ext):
        rendered += spec.ext
    return rendered


# ----------------------------------------------------------------------------
# Import
# ----------------------------------------------------------------------------
def load_image(path: str, svg_scale: float = 1.0) -> tuple[np.ndarray, dict[str, Any]]:
    """Load any supported raster, RAW, or SVG file into (RGBA uint8 array, metadata dict)."""
    if not os.path.isfile(path):
        raise FileNotFoundError(f"File not found: {path}")
    ext = os.path.splitext(path)[1].lower()
    meta: dict[str, Any] = {"source_format": ext.lstrip(".").upper(), "source_path": path}

    if ext == ".svg":
        renderer = QSvgRenderer(path)
        if not renderer.isValid():
            raise ValueError(f"Invalid or corrupted SVG file: {path}")
        sz = renderer.defaultSize()
        w = max(1, int(round(max(sz.width(), 512) * svg_scale)))
        h = max(1, int(round(max(sz.height(), 512) * svg_scale)))
        if sz.width() > 0 and sz.height() > 0:
            aspect = sz.width() / sz.height()
            if max(sz.width(), sz.height()) < 800:
                if aspect >= 1.0:
                    w = int(round(1024 * svg_scale))
                    h = max(1, int(round(w / aspect)))
                else:
                    h = int(round(1024 * svg_scale))
                    w = max(1, int(round(h * aspect)))
            else:
                w = int(round(sz.width() * svg_scale))
                h = int(round(sz.height() * svg_scale))
        qimg = QImage(w, h, QImage.Format.Format_RGBA8888)
        qimg.fill(Qt.GlobalColor.transparent)
        painter = QPainter(qimg)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        renderer.render(painter, QRectF(0, 0, w, h))
        painter.end()
        return rgba_from_qimage(qimg), meta

    if ext in RAW_EXTENSIONS:
        try:
            import rawpy
        except ImportError as exc:
            raise RuntimeError(
                "RAW image support requires 'rawpy'. Install it in the virtual environment."
            ) from exc
        with rawpy.imread(path) as raw:
            rgb = raw.postprocess(use_camera_wb=True, output_bps=8)
        h, w = rgb.shape[:2]
        rgba = np.empty((h, w, 4), dtype=np.uint8)
        rgba[:, :, :3] = rgb
        rgba[:, :, 3] = 255
        return rgba, meta

    with Image.open(path) as img:
        if "exif" in img.info:
            meta["exif"] = img.info["exif"]
        if "icc_profile" in img.info:
            meta["icc_profile"] = img.info["icc_profile"]
        if "dpi" in img.info:
            meta["dpi"] = img.info["dpi"]
        img = ImageOps.exif_transpose(img)
        rgba_img = img.convert("RGBA")
        return np.array(rgba_img, dtype=np.uint8), meta


# ----------------------------------------------------------------------------
# Resize & Color Profile Helpers
# ----------------------------------------------------------------------------
_RESAMPLE_MAP = {
    "lanczos": cv2.INTER_LANCZOS4,
    "bicubic": cv2.INTER_CUBIC,
    "bilinear": cv2.INTER_LINEAR,
    "nearest": cv2.INTER_NEAREST,
}


def compute_target_size(src_w: int, src_h: int, target_w: int, target_h: int, keep_aspect: bool) -> tuple[int, int]:
    if target_w <= 0 and target_h <= 0:
        return src_w, src_h
    if not keep_aspect:
        return max(1, target_w or src_w), max(1, target_h or src_h)
    if target_w > 0 and target_h > 0:
        scale = min(target_w / src_w, target_h / src_h)
        return max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))
    if target_w > 0:
        scale = target_w / src_w
        return max(1, target_w), max(1, int(round(src_h * scale)))
    scale = target_h / src_h
    return max(1, int(round(src_w * scale))), max(1, target_h)


def resize_rgba(rgba: np.ndarray, width: int, height: int, method: str = "lanczos") -> np.ndarray:
    h, w = rgba.shape[:2]
    if (w, h) == (width, height):
        return rgba
    interp = _RESAMPLE_MAP.get(method, cv2.INTER_LANCZOS4)
    if width < w and height < h and method in ("lanczos", "bicubic", "bilinear"):
        interp = cv2.INTER_AREA
    return cv2.resize(rgba, (max(1, width), max(1, height)), interpolation=interp)


def _apply_color_profile(pil_img: Image.Image, metadata: dict[str, Any], mode: str) -> bytes | None:
    """Handle ICC profile: 'preserve', 'srgb' (convert to sRGB), or 'strip'."""
    src_icc = metadata.get("icc_profile")
    if mode == "strip":
        return None
    if mode == "srgb":
        srgb = ImageCms.createProfile("sRGB")
        if src_icc:
            try:
                src_prof = ImageCms.ImageCmsProfile(io.BytesIO(src_icc))
                rgb = pil_img.convert("RGB")
                converted = ImageCms.profileToProfile(rgb, src_prof, srgb)
                if pil_img.mode == "RGBA":
                    converted = converted.convert("RGBA")
                    converted.putalpha(pil_img.split()[3])
                pil_img.paste(converted)
            except Exception:
                pass
        try:
            return ImageCms.ImageCmsProfile(srgb).tobytes()
        except Exception:
            return None
    return src_icc if isinstance(src_icc, (bytes, bytearray)) else None


import io  # noqa: E402


# ----------------------------------------------------------------------------
# Export
# ----------------------------------------------------------------------------
def export_image(
    rgba: np.ndarray,
    output_path: str,
    options: ExportOptions | None = None,
    metadata: dict[str, Any] | None = None,
    svg_content: str | None = None,
) -> dict[str, Any]:
    """Export ``rgba`` (or ``svg_content``) to ``output_path`` using ``options``.

    Returns a summary dict: ``{"path", "format", "width", "height", "bytes"}``.
    """
    opts = options or ExportOptions()
    meta = metadata or {}
    fmt = opts.format.upper()
    if fmt == "JPEG":
        fmt = "JPG"

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)

    if fmt == "SVG":
        if not svg_content:
            from lasercraft.vector.tracing import TraceParams, trace_image_to_svg

            svg_content, _ = trace_image_to_svg(rgba, TraceParams())
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(svg_content)
        h, w = rgba.shape[:2]
        return {"path": output_path, "format": "SVG", "width": w, "height": h, "bytes": os.path.getsize(output_path)}

    arr = rgba
    if opts.resize_enabled and (opts.width > 0 or opts.height > 0):
        tw, th = compute_target_size(arr.shape[1], arr.shape[0], opts.width, opts.height, opts.keep_aspect)
        arr = resize_rgba(arr, tw, th, opts.resample)

    h, w = arr.shape[:2]
    pil_img = Image.fromarray(arr, mode="RGBA")
    icc_out = _apply_color_profile(pil_img, meta, opts.color_profile)
    exif_out = meta.get("exif") if opts.keep_metadata else None

    save_kw: dict[str, Any] = {}
    if icc_out:
        save_kw["icc_profile"] = icc_out
    if exif_out and fmt in ("JPG", "WEBP", "TIFF", "PNG", "AVIF"):
        save_kw["exif"] = exif_out

    if fmt in ("JPG", "BMP", "PDF"):
        bg = Image.new("RGB", pil_img.size, opts.bg_color)
        bg.paste(pil_img, mask=pil_img.split()[3])
        if fmt == "JPG":
            bg.save(output_path, "JPEG", quality=opts.quality, optimize=True, subsampling=0 if opts.quality >= 92 else 2, **save_kw)
        elif fmt == "BMP":
            bg.save(output_path, "BMP")
        elif fmt == "PDF":
            bg.save(output_path, "PDF", resolution=float(opts.dpi))
    elif fmt == "PNG":
        pil_img.save(output_path, "PNG", compress_level=opts.png_compression, optimize=True, **save_kw)
    elif fmt == "WEBP":
        pil_img.save(output_path, "WEBP", quality=opts.quality, lossless=opts.lossless_webp, method=4, **save_kw)
    elif fmt == "AVIF":
        if not avif_supported():
            raise RuntimeError("AVIF export is not supported by this Pillow build.")
        pil_img.save(output_path, "AVIF", quality=opts.quality, **save_kw)
    elif fmt in ("TIFF", "TIF"):
        pil_img.save(output_path, "TIFF", compression="tiff_adobe_deflate", dpi=(opts.dpi, opts.dpi), **save_kw)
    elif fmt == "GIF":
        alpha = pil_img.split()[3]
        p_img = pil_img.convert("RGB").convert("P", palette=Image.Palette.ADAPTIVE, colors=255)
        mask = Image.eval(alpha, lambda a: 255 if a < 128 else 0)
        p_img.paste(255, mask)
        p_img.save(output_path, "GIF", transparency=255, optimize=True)
    elif fmt == "ICO":
        sizes = [(s, s) for s in sorted(set(opts.ico_sizes)) if 1 <= s <= 256] or [(256, 256)]
        max_s = max(s[0] for s in sizes)
        ico_src = pil_img.copy()
        if max(w, h) > max_s:
            ico_src.thumbnail((max_s, max_s), Image.Resampling.LANCZOS)
        ico_src.save(output_path, "ICO", sizes=sizes)
    else:
        pil_img.save(output_path)

    return {
        "path": output_path,
        "format": fmt,
        "width": w,
        "height": h,
        "bytes": os.path.getsize(output_path),
    }


def preview_export_bytes(rgba: np.ndarray, options: ExportOptions, metadata: dict[str, Any] | None = None) -> tuple[np.ndarray, int]:
    """Encode to an in-memory buffer and decode back to preview compression & file size."""
    import tempfile

    spec = FORMAT_BY_CODE.get(options.format.upper(), FORMAT_BY_CODE["PNG"])
    with tempfile.NamedTemporaryFile(suffix=spec.ext, delete=False) as tf:
        tmp = tf.name
    try:
        info = export_image(rgba, tmp, options, metadata=metadata)
        if spec.code == "PDF":
            return rgba, info["bytes"]
        decoded, _ = load_image(tmp)
        return decoded, info["bytes"]
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
