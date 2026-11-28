"""Comprehensive image import, export, conversion, metadata and resizing engine."""

from __future__ import annotations

import io
import os
import re
import tempfile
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


_TOKEN_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_INVALID_FNAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def format_output_name(
    template: str,
    stem: str,
    fmt: str,
    width: int,
    height: int,
    index: int = 1,
) -> str:
    spec = FORMAT_BY_CODE.get(fmt.upper(), FORMAT_BY_CODE["PNG"])
    tokens = {
        "name": stem,
        "fmt": spec.code.lower(),
        "ext": spec.ext.lstrip("."),
        "w": str(int(width)),
        "h": str(int(height)),
        "index": f"{index:03d}",
        "date": datetime.now().strftime("%Y%m%d"),
    }
    tpl = (template or "{name}").strip() or "{name}"
    rendered = _TOKEN_RE.sub(lambda m: tokens.get(m.group(1), m.group(0)), tpl)
    rendered = _INVALID_FNAME_RE.sub("_", rendered).strip(" .")
    if not rendered:
        rendered = _INVALID_FNAME_RE.sub("_", stem).strip(" .") or "export"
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
                    w = max(1, int(round(1024 * svg_scale)))
                    h = max(1, int(round(w / aspect)))
                else:
                    h = max(1, int(round(1024 * svg_scale)))
                    w = max(1, int(round(h * aspect)))
            else:
                w = max(1, int(round(sz.width() * svg_scale)))
                h = max(1, int(round(sz.height() * svg_scale)))
        qimg = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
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
        orig_mode = img.mode
        raw_icc = img.info.get("icc_profile")
        if "dpi" in img.info:
            dpi_val = img.info["dpi"]
            if isinstance(dpi_val, (tuple, list)) and len(dpi_val) >= 2:
                meta["dpi"] = (float(dpi_val[0]), float(dpi_val[1]))
            else:
                meta["dpi"] = dpi_val

        # Apply EXIF orientation BEFORE extracting EXIF bytes so exports never double-rotate
        img = ImageOps.exif_transpose(img)
        if "exif" in img.info:
            try:
                exif_obj = img.getexif()
                if 274 in exif_obj:
                    exif_obj[274] = 1
                meta["exif"] = exif_obj.tobytes()
            except Exception:
                meta["exif"] = img.info["exif"]

        # Convert non-RGB ICC profiles (e.g. CMYK, Grayscale) cleanly to sRGB before RGBA
        if raw_icc and orig_mode not in ("RGB", "RGBA", "P"):
            try:
                src_prof = ImageCms.ImageCmsProfile(io.BytesIO(raw_icc))
                srgb_prof = ImageCms.createProfile("sRGB")
                img = ImageCms.profileToProfile(img, src_prof, srgb_prof, outputMode="RGB")
                meta["icc_profile"] = ImageCms.ImageCmsProfile(srgb_prof).tobytes()
            except Exception:
                pass
        elif raw_icc:
            meta["icc_profile"] = raw_icc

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
    src_w = max(1, int(src_w))
    src_h = max(1, int(src_h))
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


def _save_pil_to_target(
    pil_img: Image.Image,
    target: Any,
    fmt: str,
    opts: ExportOptions,
    save_kw: dict[str, Any],
) -> None:
    w, h = pil_img.size
    dpi_pair = (float(opts.dpi), float(opts.dpi))
    if fmt in ("JPG", "BMP", "PDF"):
        bg = Image.new("RGB", pil_img.size, opts.bg_color)
        bg.paste(pil_img, mask=pil_img.split()[3])
        if fmt == "JPG":
            bg.save(target, "JPEG", quality=opts.quality, optimize=True, subsampling=0 if opts.quality >= 92 else 2, dpi=dpi_pair, **save_kw)
        elif fmt == "BMP":
            bg.save(target, "BMP")
        elif fmt == "PDF":
            bg.save(target, "PDF", resolution=float(opts.dpi))
    elif fmt == "PNG":
        pil_img.save(target, "PNG", compress_level=opts.png_compression, dpi=dpi_pair, **save_kw)
    elif fmt == "WEBP":
        pil_img.save(target, "WEBP", quality=opts.quality, lossless=opts.lossless_webp, method=4, **save_kw)
    elif fmt == "AVIF":
        if not avif_supported():
            raise RuntimeError("AVIF export is not supported by this Pillow build.")
        pil_img.save(target, "AVIF", quality=opts.quality, **save_kw)
    elif fmt in ("TIFF", "TIF"):
        pil_img.save(target, "TIFF", compression="tiff_adobe_deflate", dpi=dpi_pair, **save_kw)
    elif fmt == "GIF":
        alpha = pil_img.split()[3]
        matte = Image.new("RGB", pil_img.size, opts.bg_color)
        matte.paste(pil_img, mask=alpha)
        p_img = matte.convert("P", palette=Image.Palette.ADAPTIVE, colors=255)
        mask = Image.eval(alpha, lambda a: 255 if a < 128 else 0)
        p_img.paste(255, mask)
        p_img.save(target, "GIF", transparency=255, optimize=True)
    elif fmt == "ICO":
        sizes = [(s, s) for s in sorted(set(opts.ico_sizes)) if 1 <= s <= 256] or [(256, 256)]
        max_s = max(s[0] for s in sizes)
        # Pad non-square inputs onto a transparent square canvas so every ICO size stays square
        side = max(w, h, 1)
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.paste(pil_img, ((side - w) // 2, (side - h) // 2))
        if side != max_s:
            sq = sq.resize((max_s, max_s), Image.Resampling.LANCZOS)
        sq.save(target, "ICO", sizes=sizes)
    else:
        pil_img.save(target)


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
    """Export ``rgba`` (or ``svg_content``) atomically to ``output_path`` using ``options``.

    Returns a summary dict: ``{"path", "format", "width", "height", "bytes"}``.
    """
    opts = options or ExportOptions()
    meta = metadata or {}
    fmt = opts.format.upper()
    if fmt == "JPEG":
        fmt = "JPG"

    parent = os.path.dirname(os.path.abspath(output_path))
    os.makedirs(parent, exist_ok=True)

    if fmt == "SVG":
        if not svg_content:
            from lasercraft.vector.tracing import TraceParams, trace_image_to_svg

            svg_content, _ = trace_image_to_svg(rgba, TraceParams())
        fd, tmp = tempfile.mkstemp(prefix=".lc_exp_", suffix=".svg", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(svg_content)
            os.replace(tmp, output_path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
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

    spec = FORMAT_BY_CODE.get(fmt, FORMAT_BY_CODE["PNG"])
    fd, tmp = tempfile.mkstemp(prefix=".lc_exp_", suffix=spec.ext, dir=parent)
    os.close(fd)
    try:
        _save_pil_to_target(pil_img, tmp, fmt, opts, save_kw)
        os.replace(tmp, output_path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass

    return {
        "path": output_path,
        "format": fmt,
        "width": w,
        "height": h,
        "bytes": os.path.getsize(output_path),
    }


def preview_export_bytes(
    rgba: np.ndarray,
    options: ExportOptions,
    metadata: dict[str, Any] | None = None,
    svg_content: str | None = None,
) -> tuple[np.ndarray, int]:
    """Encode in-memory and decode back to preview compression & file size without disk churn."""
    fmt = options.format.upper()
    if fmt == "JPEG":
        fmt = "JPG"

    if fmt == "SVG":
        if not svg_content:
            from lasercraft.vector.tracing import TraceParams, trace_image_to_svg

            svg_content, _ = trace_image_to_svg(rgba, TraceParams())
        data = svg_content.encode("utf-8")
        return rgba, len(data)

    arr = rgba
    if options.resize_enabled and (options.width > 0 or options.height > 0):
        tw, th = compute_target_size(arr.shape[1], arr.shape[0], options.width, options.height, options.keep_aspect)
        arr = resize_rgba(arr, tw, th, options.resample)

    pil_img = Image.fromarray(arr, mode="RGBA")
    meta = metadata or {}
    icc_out = _apply_color_profile(pil_img, meta, options.color_profile)
    exif_out = meta.get("exif") if options.keep_metadata else None
    save_kw: dict[str, Any] = {}
    if icc_out:
        save_kw["icc_profile"] = icc_out
    if exif_out and fmt in ("JPG", "WEBP", "TIFF", "PNG", "AVIF"):
        save_kw["exif"] = exif_out

    buf = io.BytesIO()
    _save_pil_to_target(pil_img, buf, fmt, options, save_kw)
    raw = buf.getvalue()
    if fmt == "PDF":
        bg = Image.new("RGB", pil_img.size, options.bg_color)
        bg.paste(pil_img, mask=pil_img.split()[3])
        return np.array(bg.convert("RGBA"), dtype=np.uint8), len(raw)
    with Image.open(io.BytesIO(raw)) as dec:
        return np.array(dec.convert("RGBA"), dtype=np.uint8), len(raw)
