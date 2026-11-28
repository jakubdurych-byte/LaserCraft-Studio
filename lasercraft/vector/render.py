"""QPainter rendering of vector shapes (shared by canvas, export and thumbnails)."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QGradient, QLinearGradient, QPainter, QPen, QRadialGradient

from .model import Gradient, GroupShape, Shape, Style, TextShape

_CAPS = {"butt": Qt.PenCapStyle.FlatCap, "round": Qt.PenCapStyle.RoundCap, "square": Qt.PenCapStyle.SquareCap}
_JOINS = {"miter": Qt.PenJoinStyle.MiterJoin, "round": Qt.PenJoinStyle.RoundJoin, "bevel": Qt.PenJoinStyle.BevelJoin}


def parse_color(value: str | None, opacity: float = 1.0) -> QColor:
    if not value:
        return QColor(0, 0, 0, 0)
    c = QColor(value)
    if not c.isValid():
        c = QColor(0, 0, 0)
    c.setAlphaF(max(0.0, min(1.0, c.alphaF() * opacity)))
    return c


def make_brush(paint, opacity: float, bounds: QRectF) -> QBrush:
    if paint is None:
        return QBrush(Qt.BrushStyle.NoBrush)
    if isinstance(paint, Gradient):
        if paint.kind == "radial":
            g: QGradient = QRadialGradient(QPointF(paint.x1, paint.y1), paint.r)
        else:
            g = QLinearGradient(QPointF(paint.x1, paint.y1), QPointF(paint.x2, paint.y2))
        g.setCoordinateMode(QGradient.CoordinateMode.ObjectBoundingMode)
        for s in paint.stops:
            g.setColorAt(max(0.0, min(1.0, s.offset)), parse_color(s.color, s.opacity * opacity))
        return QBrush(g)
    return QBrush(parse_color(paint, opacity))


def make_pen(style: Style, bounds: QRectF, cosmetic: bool = False) -> QPen:
    if style.stroke is None or style.stroke_width <= 0:
        return QPen(Qt.PenStyle.NoPen)
    pen = QPen(make_brush(style.stroke, style.stroke_opacity, bounds), style.stroke_width)
    pen.setCapStyle(_CAPS.get(style.line_cap, Qt.PenCapStyle.RoundCap))
    pen.setJoinStyle(_JOINS.get(style.line_join, Qt.PenJoinStyle.RoundJoin))
    pen.setMiterLimit(style.miter_limit)
    if style.dash:
        w = max(style.stroke_width, 1e-3)
        raw = [max(0.01, d / w) for d in style.dash]
        if len(raw) % 2 == 1:
            raw = raw + raw
        pen.setDashPattern(raw)
    pen.setCosmetic(cosmetic or style.non_scaling_stroke)
    return pen


def paint_shape(painter: QPainter, shape: Shape, opacity: float = 1.0) -> None:
    if not shape.visible:
        return
    painter.save()
    painter.setTransform(shape.qtransform(), True)
    eff_opacity = opacity * shape.style.opacity
    if isinstance(shape, GroupShape):
        for child in shape.children:
            paint_shape(painter, child, eff_opacity)
        painter.restore()
        return
    path = shape.local_path()
    bounds = path.boundingRect()
    painter.setOpacity(painter.opacity() * eff_opacity)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    if shape.style.fill is not None:
        painter.fillPath(path, make_brush(shape.style.fill, shape.style.fill_opacity, bounds))
    if shape.style.stroke is not None and shape.style.stroke_width > 0:
        painter.strokePath(path, make_pen(shape.style, bounds))
    painter.restore()


def paint_shapes(painter: QPainter, shapes: list[Shape], opacity: float = 1.0) -> None:
    for s in shapes:
        paint_shape(painter, s, opacity)
