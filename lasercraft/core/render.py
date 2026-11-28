"""Document compositing with QPainter (raster layers, vector layers, groups, blend modes)."""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter

from .document import Document, GroupLayer, Layer, RasterLayer, VectorLayer

_MODES = {
    "normal": QPainter.CompositionMode.CompositionMode_SourceOver,
    "multiply": QPainter.CompositionMode.CompositionMode_Multiply,
    "screen": QPainter.CompositionMode.CompositionMode_Screen,
    "overlay": QPainter.CompositionMode.CompositionMode_Overlay,
    "darken": QPainter.CompositionMode.CompositionMode_Darken,
    "lighten": QPainter.CompositionMode.CompositionMode_Lighten,
    "color_dodge": QPainter.CompositionMode.CompositionMode_ColorDodge,
    "color_burn": QPainter.CompositionMode.CompositionMode_ColorBurn,
    "hard_light": QPainter.CompositionMode.CompositionMode_HardLight,
    "soft_light": QPainter.CompositionMode.CompositionMode_SoftLight,
    "difference": QPainter.CompositionMode.CompositionMode_Difference,
    "exclusion": QPainter.CompositionMode.CompositionMode_Exclusion,
}


def composition_mode(name: str) -> QPainter.CompositionMode:
    return _MODES.get(name, QPainter.CompositionMode.CompositionMode_SourceOver)


# ----------------------------------------------------------------------------
# numpy <-> QImage
# ----------------------------------------------------------------------------
def qimage_from_rgba(rgba: np.ndarray, premultiplied: bool = False) -> QImage:
    """Copy an (H, W, 4) uint8 RGBA array into a QImage."""
    arr = np.asarray(rgba)
    if arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) RGBA array, got shape {arr.shape}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    if w == 0 or h == 0:
        return QImage()
    img = QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    if premultiplied:
        return img.convertToFormat(QImage.Format.Format_RGBA8888_Premultiplied)
    return img.copy()


def qimage_from_gray(gray: np.ndarray) -> QImage:
    arr = np.asarray(gray)
    if arr.ndim == 3:
        arr = arr[:, :, 0]
    if arr.ndim != 2:
        raise ValueError(f"Expected 2D grayscale array, got shape {arr.shape}")
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    if w == 0 or h == 0:
        return QImage()
    return QImage(arr.data, w, h, w, QImage.Format.Format_Grayscale8).copy()


def rgba_from_qimage(img: QImage) -> np.ndarray:
    """Convert any QImage into an (H, W, 4) uint8 RGBA (straight alpha) array."""
    if img.isNull() or img.width() <= 0 or img.height() <= 0:
        return np.zeros((0, 0, 4), dtype=np.uint8)
    img = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = img.width(), img.height()
    ptr = img.constBits()
    if ptr is None:
        return np.zeros((h, w, 4), dtype=np.uint8)
    ptr.setsize(img.sizeInBytes())
    arr = np.frombuffer(ptr, np.uint8).reshape((h, img.bytesPerLine()))[:, : w * 4]
    return arr.reshape((h, w, 4)).copy()


def layer_qimage(layer: RasterLayer) -> QImage:
    """Premultiplied QImage of a raster layer's rendered pixels (cached on the layer)."""
    rendered = layer.rendered()
    cache = getattr(layer, "_qimage_cache", None)
    if cache is not None and cache[0] is rendered:
        return cache[1]
    img = qimage_from_rgba(rendered, premultiplied=True)
    layer._qimage_cache = (rendered, img)  # type: ignore[attr-defined]
    return img


def _paint_isolated(painter: QPainter, draw_fn) -> None:
    """Render into a HiDPI-aware transparent offscreen buffer, then composite as a single unit."""
    dev = painter.device()
    if dev is None or dev.width() <= 0 or dev.height() <= 0:
        draw_fn(painter)
        return
    dpr = max(1.0, float(dev.devicePixelRatioF()))
    pw = max(1, int(round(dev.width() * dpr)))
    ph = max(1, int(round(dev.height() * dpr)))
    buf = QImage(pw, ph, QImage.Format.Format_RGBA8888_Premultiplied)
    buf.setDevicePixelRatio(dpr)
    buf.fill(Qt.GlobalColor.transparent)
    bp = QPainter(buf)
    bp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    bp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    bp.setWorldTransform(painter.worldTransform())
    draw_fn(bp)
    bp.end()
    painter.resetTransform()
    painter.drawImage(0, 0, buf)


# ----------------------------------------------------------------------------
# Painting
# ----------------------------------------------------------------------------
def paint_layer(
    painter: QPainter,
    layer: Layer,
    doc_w: int,
    doc_h: int,
    smooth: bool = True,
    ignore_visibility: bool = False,
) -> None:
    if (not ignore_visibility and not layer.visible) or layer.opacity <= 0:
        return
    painter.save()
    painter.setOpacity(painter.opacity() * layer.opacity)
    painter.setCompositionMode(composition_mode(layer.blend_mode))
    if isinstance(layer, RasterLayer):
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, smooth)
        qimg = layer_qimage(layer)
        if not qimg.isNull():
            painter.drawImage(QRectF(layer.x, layer.y, layer.width, layer.height), qimg)
    elif isinstance(layer, VectorLayer):
        from lasercraft.vector.render import paint_shapes

        if layer.blend_mode == "normal" and layer.opacity >= 1.0:
            paint_shapes(painter, layer.shapes)
        else:
            _paint_isolated(painter, lambda bp: paint_shapes(bp, layer.shapes))
    elif isinstance(layer, GroupLayer):
        if layer.blend_mode == "normal" and layer.opacity >= 1.0:
            for child in layer.children:
                paint_layer(painter, child, doc_w, doc_h, smooth)
        else:
            def _draw_children(bp: QPainter) -> None:
                for child in layer.children:
                    paint_layer(bp, child, doc_w, doc_h, smooth)

            _paint_isolated(painter, _draw_children)
    painter.restore()


def paint_document(painter: QPainter, doc: Document, include_background: bool = True, smooth: bool = True) -> None:
    """Paint all visible layers with the painter's current transform (doc coordinates)."""
    if include_background and doc.background is not None:
        painter.fillRect(QRectF(0, 0, doc.width, doc.height), QColor(*doc.background))
    for layer in doc.layers:
        paint_layer(painter, layer, doc.width, doc.height, smooth)


def composite_document(
    doc: Document,
    scale: float = 1.0,
    include_background: bool = True,
    layers: list[Layer] | None = None,
    ignore_visibility: bool = False,
) -> np.ndarray:
    """Render the document (or a subset of top-level layers) to an RGBA uint8 array."""
    w = max(1, int(round(doc.width * scale)))
    h = max(1, int(round(doc.height * scale)))
    img = QImage(w, h, QImage.Format.Format_RGBA8888_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    p.scale(scale, scale)
    if include_background and doc.background is not None:
        p.fillRect(QRectF(0, 0, doc.width, doc.height), QColor(*doc.background))
    for layer in (doc.layers if layers is None else layers):
        paint_layer(p, layer, doc.width, doc.height, ignore_visibility=ignore_visibility)
    p.end()
    return rgba_from_qimage(img)


def render_layer_alone(doc: Document, layer: Layer, scale: float = 1.0) -> np.ndarray:
    """Render a single layer (ignoring its visibility flag) to a document-sized RGBA array."""
    return composite_document(doc, scale, include_background=False, layers=[layer], ignore_visibility=True)


def thumbnail(doc: Document, max_side: int = 256) -> QImage:
    s = min(1.0, max_side / max(doc.width, doc.height, 1))
    return qimage_from_rgba(composite_document(doc, scale=s))
