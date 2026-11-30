"""Frame compositor for Motion compositions over multi-layer Raster & Vector Documents."""

from __future__ import annotations

import copy
import math

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter

from lasercraft.core.document import Document, GroupLayer, Layer, RasterLayer, VectorLayer
from lasercraft.core.render import qimage_from_rgba, rgba_from_qimage
from lasercraft.vector.model import GroupShape, TextShape
from lasercraft.vector.render import paint_shapes
from .model import MotionComposition


def _apply_text_reveal(shapes: list, reveal_pct: float) -> list:
    """Clone shapes with TextShape strings sliced to ``reveal_pct``% for typewriter animation."""
    if reveal_pct >= 99.9:
        return shapes
    frac = max(0.0, min(1.0, reveal_pct / 100.0))

    def _clone_shape(s):
        if isinstance(s, TextShape):
            dup = copy.copy(s)
            n = int(round(len(s.text) * frac))
            dup.text = s.text[:n]
            return dup
        if isinstance(s, GroupShape):
            dup = copy.copy(s)
            dup.children = [_clone_shape(c) for c in s.children]
            return dup
        return s

    return [_clone_shape(s) for s in shapes]


def _render_layer_to_rgba(layer: Layer, doc_w: int, doc_h: int, reveal_pct: float = 100.0) -> tuple[np.ndarray, float, float] | None:
    """Render a single layer to an RGBA array plus its center pivot (cx, cy) in document space."""
    if isinstance(layer, RasterLayer):
        arr = layer.rendered()
        cx = float(layer.x) + arr.shape[1] * 0.5
        cy = float(layer.y) + arr.shape[0] * 0.5
        return arr, cx, cy

    if isinstance(layer, VectorLayer):
        qimg = QImage(max(1, doc_w), max(1, doc_h), QImage.Format.Format_RGBA8888_Premultiplied)
        qimg.fill(Qt.GlobalColor.transparent)
        pt = QPainter(qimg)
        pt.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        shapes = _apply_text_reveal(layer.shapes, reveal_pct)
        paint_shapes(pt, shapes, opacity=1.0)
        pt.end()
        b = layer.bounds()
        cx = (b[0] + b[2] * 0.5) if b else (doc_w * 0.5)
        cy = (b[1] + b[3] * 0.5) if b else (doc_h * 0.5)
        return rgba_from_qimage(qimg), cx, cy

    return None


def _paint_animated_layer(
    painter: QPainter,
    layer: Layer,
    doc: Document,
    comp: MotionComposition,
    t: float,
) -> None:
    if not layer.visible:
        return

    la = comp.layers.get(layer.id)
    if la is not None:
        vals = la.evaluate_all(t, comp.duration)
    else:
        vals = {"x": 0.0, "y": 0.0, "scale_x": 100.0, "scale_y": 100.0, "rotation": 0.0, "opacity": 100.0, "blur": 0.0, "text_reveal": 100.0, "active": 1.0}

    if not vals["active"]:
        return

    eff_opacity = max(0.0, min(1.0, layer.opacity * (vals["opacity"] / 100.0)))
    if eff_opacity <= 0.001:
        return

    if isinstance(layer, GroupLayer):
        b = layer.bounds()
        cx = (b[0] + b[2] * 0.5) if b else (doc.width * 0.5)
        cy = (b[1] + b[3] * 0.5) if b else (doc.height * 0.5)
        painter.save()
        painter.setOpacity(painter.opacity() * eff_opacity)
        painter.translate(cx + vals["x"], cy + vals["y"])
        if abs(vals["rotation"]) > 1e-4:
            painter.rotate(vals["rotation"])
        if abs(vals["scale_x"] - 100.0) > 1e-3 or abs(vals["scale_y"] - 100.0) > 1e-3:
            painter.scale(vals["scale_x"] / 100.0, vals["scale_y"] / 100.0)
        painter.translate(-cx, -cy)
        for child in layer.children:
            _paint_animated_layer(painter, child, doc, comp, t)
        painter.restore()
        return

    blur_r = float(vals.get("blur", 0.0))
    reveal = float(vals.get("text_reveal", 100.0))

    if isinstance(layer, RasterLayer):
        arr = layer.rendered()
        if blur_r > 0.2:
            k = max(3, int(round(blur_r * 2.0)) | 1)
            arr = cv2.GaussianBlur(arr, (k, k), sigmaX=blur_r)
        cx = float(layer.x) + arr.shape[1] * 0.5
        cy = float(layer.y) + arr.shape[0] * 0.5
        qimg = qimage_from_rgba(arr, premultiplied=True)
        painter.save()
        painter.setOpacity(painter.opacity() * eff_opacity)
        painter.translate(cx + vals["x"], cy + vals["y"])
        if abs(vals["rotation"]) > 1e-4:
            painter.rotate(vals["rotation"])
        if abs(vals["scale_x"] - 100.0) > 1e-3 or abs(vals["scale_y"] - 100.0) > 1e-3:
            painter.scale(vals["scale_x"] / 100.0, vals["scale_y"] / 100.0)
        painter.translate(-cx, -cy)
        painter.drawImage(QPointF(float(layer.x), float(layer.y)), qimg)
        painter.restore()
        return

    if isinstance(layer, VectorLayer):
        b = layer.bounds()
        cx = (b[0] + b[2] * 0.5) if b else (doc.width * 0.5)
        cy = (b[1] + b[3] * 0.5) if b else (doc.height * 0.5)
        painter.save()
        painter.setOpacity(painter.opacity() * eff_opacity)
        painter.translate(cx + vals["x"], cy + vals["y"])
        if abs(vals["rotation"]) > 1e-4:
            painter.rotate(vals["rotation"])
        if abs(vals["scale_x"] - 100.0) > 1e-3 or abs(vals["scale_y"] - 100.0) > 1e-3:
            painter.scale(vals["scale_x"] / 100.0, vals["scale_y"] / 100.0)
        painter.translate(-cx, -cy)
        if blur_r > 0.2:
            rendered = _render_layer_to_rgba(layer, doc.width, doc.height, reveal_pct=reveal)
            if rendered is not None:
                arr, _, _ = rendered
                k = max(3, int(round(blur_r * 2.0)) | 1)
                arr = cv2.GaussianBlur(arr, (k, k), sigmaX=blur_r)
                painter.drawImage(QPointF(0.0, 0.0), qimage_from_rgba(arr, premultiplied=True))
        else:
            shapes = _apply_text_reveal(layer.shapes, reveal)
            paint_shapes(painter, shapes, opacity=1.0)
        painter.restore()


def render_motion_frame(
    doc: Document,
    comp: MotionComposition,
    t: float,
    *,
    scale: float = 1.0,
    include_background: bool = True,
) -> np.ndarray:
    """Composite ``doc`` animated by ``comp`` at timestamp ``t`` (seconds) -> RGBA uint8 array."""
    s = max(0.05, float(scale))
    out_w = max(1, int(round(doc.width * s)))
    out_h = max(1, int(round(doc.height * s)))

    qimg = QImage(out_w, out_h, QImage.Format.Format_RGBA8888_Premultiplied)
    qimg.fill(Qt.GlobalColor.transparent)
    painter = QPainter(qimg)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    if abs(s - 1.0) > 1e-6:
        painter.scale(s, s)

    if include_background and doc.background is not None:
        r, g, b, a = doc.background
        painter.fillRect(QRectF(0, 0, doc.width, doc.height), QColor(r, g, b, a))

    for layer in doc.layers:
        _paint_animated_layer(painter, layer, doc, comp, float(t))

    painter.end()
    return rgba_from_qimage(qimg)
