"""Interactive raster, navigation, selection, brush, crop, and eyedropper tools."""

from __future__ import annotations

import math

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QWidget

from lasercraft.core.document import RasterLayer
from lasercraft.ui import theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.widgets.common import ColorButton, combo


class HandTool(CanvasTool):
    id = "hand"
    name = "Hand (Pan)"
    icon_name = "hand"
    shortcut = "H"
    group = "general"
    tooltip = "Pan the canvas (H, or hold Space)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._dragging = False
        self._last = QPointF()

    def cursor(self):
        return Qt.CursorShape.ClosedHandCursor if self._dragging else Qt.CursorShape.OpenHandCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._last = event.position()
            self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging:
            self.canvas._pan += event.position() - self._last
            self._last = event.position()
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging:
            self._dragging = False
            self.canvas.setCursor(Qt.CursorShape.OpenHandCursor)
            return True
        return False


class ZoomTool(CanvasTool):
    id = "zoom"
    name = "Zoom"
    icon_name = "zoom"
    shortcut = "Z"
    group = "general"
    tooltip = "Click to zoom in, Alt+Click to zoom out (Z)"

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            zoom_out = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            factor = (1.0 / 1.35) if zoom_out else 1.35
            self.canvas.set_zoom(self.canvas.zoom * factor, event.position())
            return True
        return False


class MoveLayerTool(CanvasTool):
    id = "move_layer"
    name = "Move Layer"
    icon_name = "move"
    shortcut = "M"
    group = "raster"
    tooltip = "Move the active raster layer (M)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._dragging = False
        self._start_doc = QPointF()
        self._orig_xy = (0, 0)

    def cursor(self):
        return Qt.CursorShape.SizeAllCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or lyr.locked:
            return False
        self._dragging = True
        self._start_doc = doc_pt
        self._orig_xy = (lyr.x, lyr.y)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._dragging or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr:
            return False
        dx = int(round(doc_pt.x() - self._start_doc.x()))
        dy = int(round(doc_pt.y() - self._start_doc.y()))
        lyr.x = self._orig_xy[0] + dx
        lyr.y = self._orig_xy[1] + dy
        self.canvas.update()
        return True

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._dragging or not self.canvas.controller:
            return False
        self._dragging = False
        lyr = self.canvas.doc.active_raster()
        if lyr and (lyr.x, lyr.y) != self._orig_xy:
            self.canvas.controller.commit("Move Layer", structure=False)
        return True


def _selection_mode_from_modifiers(mods: Qt.KeyboardModifier, default_mode: str = "replace") -> str:
    shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
    alt = bool(mods & Qt.KeyboardModifier.AltModifier)
    if shift and alt:
        return "intersect"
    if shift:
        return "add"
    if alt:
        return "subtract"
    return default_mode


class _BaseSelectionTool(CanvasTool):
    group = "selection"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.sel_mode: str = "replace"  # replace | add | subtract | intersect
        self.feather: int = 0

    def _commit_mask(self, new_mask: np.ndarray, mods: Qt.KeyboardModifier, label: str) -> None:
        if not self.canvas.controller:
            return
        from lasercraft.raster.selection import combine_masks

        mode = _selection_mode_from_modifiers(mods, self.sel_mode)
        with self.canvas.controller.edit(label, structure=False):
            self.canvas.doc.selection = combine_masks(self.canvas.doc.selection, new_mask, mode=mode)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Mode:"))
        c = combo([("Replace", "replace"), ("Add (Shift)", "add"), ("Subtract (Alt)", "subtract"), ("Intersect", "intersect")],
                  self.sel_mode, lambda v: setattr(self, "sel_mode", v))
        lay.addWidget(c)
        lay.addWidget(QLabel("Feather:"))
        sp = QSpinBox()
        sp.setRange(0, 50)
        sp.setValue(self.feather)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "feather", v))
        lay.addWidget(sp)
        lay.addStretch(1)
        return w


class RectSelectTool(_BaseSelectionTool):
    id = "select_rect"
    name = "Rectangle Select"
    icon_name = "marquee_rect"
    shortcut = "U"
    tooltip = "Rectangular marquee selection (Shift=Add, Alt=Subtract)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._start: QPointF | None = None
        self._end: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = doc_pt
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is not None:
            self._end = doc_pt
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is None or not self.canvas.doc:
            return False
        s, e = self._start, doc_pt
        self._start = self._end = None
        if abs(e.x() - s.x()) >= 2 and abs(e.y() - s.y()) >= 2:
            from lasercraft.raster.selection import rect_mask

            m = rect_mask(self.canvas.doc.height, self.canvas.doc.width, s.x(), s.y(), e.x(), e.y(), feather=self.feather)
            self._commit_mask(m, event.modifiers(), "Rectangle Selection")
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if self._start is not None and self._end is not None:
            r = QRectF(self.canvas.doc_to_widget(self._start), self.canvas.doc_to_widget(self._end)).normalized()
            painter.setPen(QPen(QColor(theme.current().accent), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(theme.current().accent).lighter(150))
            painter.setOpacity(0.2)
            painter.drawRect(r)
            painter.setOpacity(1.0)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(r)


class EllipseSelectTool(RectSelectTool):
    id = "select_ellipse"
    name = "Ellipse Select"
    icon_name = "marquee_ellipse"
    shortcut = ""
    tooltip = "Elliptical marquee selection"

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is None or not self.canvas.doc:
            return False
        s, e = self._start, doc_pt
        self._start = self._end = None
        if abs(e.x() - s.x()) >= 2 and abs(e.y() - s.y()) >= 2:
            from lasercraft.raster.selection import ellipse_mask

            m = ellipse_mask(self.canvas.doc.height, self.canvas.doc.width, s.x(), s.y(), e.x(), e.y(), feather=self.feather)
            self._commit_mask(m, event.modifiers(), "Ellipse Selection")
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if self._start is not None and self._end is not None:
            r = QRectF(self.canvas.doc_to_widget(self._start), self.canvas.doc_to_widget(self._end)).normalized()
            painter.setPen(QPen(QColor(theme.current().accent), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(r)


class LassoSelectTool(_BaseSelectionTool):
    id = "select_lasso"
    name = "Freehand Lasso"
    icon_name = "lasso"
    shortcut = "L"
    tooltip = "Freehand lasso selection (L)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._pts: list[tuple[float, float]] = []

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pts = [(doc_pt.x(), doc_pt.y())]
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._pts:
            if math.hypot(doc_pt.x() - self._pts[-1][0], doc_pt.y() - self._pts[-1][1]) >= 2.0:
                self._pts.append((doc_pt.x(), doc_pt.y()))
                self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._pts or not self.canvas.doc:
            return False
        pts = self._pts
        self._pts = []
        if len(pts) >= 3:
            from lasercraft.raster.selection import polygon_mask

            m = polygon_mask(self.canvas.doc.height, self.canvas.doc.width, pts, feather=self.feather)
            self._commit_mask(m, event.modifiers(), "Lasso Selection")
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if len(self._pts) >= 2:
            poly = QPolygonF([self.canvas.doc_to_widget(QPointF(x, y)) for x, y in self._pts])
            painter.setPen(QPen(QColor(theme.current().warning), 1.6, Qt.PenStyle.DashLine))
            painter.drawPolyline(poly)


class PolygonSelectTool(_BaseSelectionTool):
    id = "select_polygon"
    name = "Polygon Select"
    icon_name = "polygon_lasso"
    shortcut = ""
    tooltip = "Click vertices to build a polygon selection; double-click or Enter to close"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._pts: list[tuple[float, float]] = []
        self._hover: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._pts.clear()
        self._hover = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.RightButton and len(self._pts) >= 3:
            self._finish(event.modifiers())
            return True
        if event.button() == Qt.MouseButton.LeftButton:
            if len(self._pts) >= 3:
                w0 = self.canvas.doc_to_widget(QPointF(*self._pts[0]))
                if math.hypot(event.position().x() - w0.x(), event.position().y() - w0.y()) < 10:
                    self._finish(event.modifiers())
                    return True
            self._pts.append((doc_pt.x(), doc_pt.y()))
            self.canvas.update()
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._hover = doc_pt
        if self._pts:
            self.canvas.update()
        return False

    def mouse_double_click(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if len(self._pts) >= 3:
            self._finish(event.modifiers())
            return True
        return False

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._pts) >= 3:
            self._finish(event.modifiers())
            return True
        if event.key() == Qt.Key.Key_Escape and self._pts:
            self._pts.clear()
            self.canvas.update()
            return True
        return False

    def _finish(self, mods: Qt.KeyboardModifier) -> None:
        if not self.canvas.doc:
            return
        from lasercraft.raster.selection import polygon_mask

        m = polygon_mask(self.canvas.doc.height, self.canvas.doc.width, self._pts, feather=self.feather)
        self._pts.clear()
        self._commit_mask(m, mods, "Polygon Selection")
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._pts:
            return
        pts = [self.canvas.doc_to_widget(QPointF(x, y)) for x, y in self._pts]
        if self._hover is not None:
            pts.append(self.canvas.doc_to_widget(self._hover))
        painter.setPen(QPen(QColor(theme.current().warning), 1.6, Qt.PenStyle.DashLine))
        painter.drawPolyline(QPolygonF(pts))
        painter.setBrush(QColor(theme.current().warning))
        for p in pts[:-1]:
            painter.drawEllipse(p, 3.0, 3.0)


class MagicWandTool(_BaseSelectionTool):
    id = "select_wand"
    name = "Magic Wand"
    icon_name = "wand"
    shortcut = "W"
    tooltip = "Select pixels of similar color (W)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.tolerance: int = 30
        self.contiguous: bool = True

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        ix, iy = int(doc_pt.x()), int(doc_pt.y())
        if not (0 <= ix < self.canvas.doc.width and 0 <= iy < self.canvas.doc.height):
            return False
        from lasercraft.raster.selection import magic_wand_mask

        comp = self.canvas.doc.composite()
        m = magic_wand_mask(comp, (ix, iy), tolerance=self.tolerance, contiguous=self.contiguous)
        self._commit_mask(m, event.modifiers(), "Magic Wand Selection")
        return True

    def build_options_widget(self) -> QWidget:
        w = super().build_options_widget()
        lay = w.layout()
        lay.insertWidget(lay.count() - 1, QLabel("Tolerance:"))
        sp = QSpinBox()
        sp.setRange(1, 100)
        sp.setValue(self.tolerance)
        sp.setSuffix("%")
        sp.valueChanged.connect(lambda v: setattr(self, "tolerance", v))
        lay.insertWidget(lay.count() - 1, sp)
        chk = QCheckBox("Contiguous")
        chk.setChecked(self.contiguous)
        chk.toggled.connect(lambda v: setattr(self, "contiguous", v))
        lay.insertWidget(lay.count() - 1, chk)
        return w


class ObjectSelectTool(RectSelectTool):
    id = "select_object"
    name = "Object Selection"
    icon_name = "object_select"
    shortcut = "Q"
    tooltip = "Drag a rectangle around an object to snap selection to its edges (Q)"

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is None or not self.canvas.doc:
            return False
        s, e = self._start, doc_pt
        self._start = self._end = None
        if abs(e.x() - s.x()) >= 8 and abs(e.y() - s.y()) >= 8:
            from lasercraft.raster.selection import object_select_mask

            comp = self.canvas.doc.composite()
            rect = (min(s.x(), e.x()), min(s.y(), e.y()), max(s.x(), e.x()), max(s.y(), e.y()))
            m = object_select_mask(comp, rect)
            self._commit_mask(m, event.modifiers(), "Object Selection")
        self.canvas.update()
        return True


class BrushSelectTool(_BaseSelectionTool):
    id = "select_brush"
    name = "Selection Brush"
    icon_name = "brush"
    shortcut = "K"
    tooltip = "Paint directly onto the selection mask (Alt to erase from selection)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size: int = 32
        self._painting = False
        self._last: tuple[int, int] | None = None
        self._buf: np.ndarray | None = None

    def cursor(self):
        return Qt.CursorShape.BlankCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        h, w = self.canvas.doc.height, self.canvas.doc.width
        self._buf = self.canvas.doc.selection.copy() if self.canvas.doc.selection is not None else np.zeros((h, w), np.uint8)
        self._painting = True
        pt = (int(doc_pt.x()), int(doc_pt.y()))
        self._last = pt
        val = 0 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 255
        self._dab(pt, pt, val)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None:
            pt = (int(doc_pt.x()), int(doc_pt.y()))
            val = 0 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 255
            self._dab(self._last, pt, val)
            self._last = pt
            return True
        self.canvas.update()
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller or self._buf is None:
            return False
        self._painting = False
        self._last = None
        buf = self._buf
        self._buf = None
        with self.canvas.controller.edit("Selection Brush", structure=False):
            self.canvas.doc.selection = buf
        return True

    def _dab(self, p1: tuple[int, int], p2: tuple[int, int], val: int) -> None:
        if self._buf is None or not self.canvas.doc:
            return
        from lasercraft.raster.selection import brush_dab_mask

        self._buf = brush_dab_mask(self._buf, p1, p2, max(1, self.size // 2), value=val)
        self.canvas.doc.selection = self._buf
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if self.canvas._cursor_doc is not None:
            pt = self.canvas.doc_to_widget(self.canvas._cursor_doc)
            rad = max(2.0, (self.size / 2.0) * self.canvas.zoom)
            painter.setPen(QPen(QColor(theme.current().warning), 1.4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(pt, rad, rad)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Brush Size:"))
        sp = QSpinBox()
        sp.setRange(2, 300)
        sp.setValue(self.size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "size", v))
        lay.addWidget(sp)
        lay.addWidget(QLabel("(Hold Alt to subtract from selection)"))
        lay.addStretch(1)
        return w


class BrushTool(CanvasTool):
    id = "brush"
    name = "Paint Brush"
    icon_name = "brush"
    shortcut = "B"
    group = "raster"
    tooltip = "Paint on the active raster layer (B)"

    def __init__(self, canvas, eraser: bool = False) -> None:
        super().__init__(canvas)
        self.eraser = eraser
        self.size: int = 24
        self.opacity: int = 100
        self.color: str = "#000000"
        self._painting = False
        self._last: tuple[int, int] | None = None
        self._buf: np.ndarray | None = None
        self._orig: np.ndarray | None = None

    def cursor(self):
        return Qt.CursorShape.BlankCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or lyr.locked:
            self.statusMessage.emit("Select an unlocked raster layer to paint.")
            return False
        self._orig = lyr.image
        self._buf = lyr.image.copy()
        self._painting = True
        pt = (int(doc_pt.x() - lyr.x), int(doc_pt.y() - lyr.y))
        self._last = pt
        self._dab(lyr, pt, pt)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None and self.canvas.doc:
            lyr = self.canvas.doc.active_raster()
            if lyr:
                pt = (int(doc_pt.x() - lyr.x), int(doc_pt.y() - lyr.y))
                self._dab(lyr, self._last, pt)
                self._last = pt
                return True
        self.canvas.update()
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller:
            return False
        self._painting = False
        self._last = None
        lyr = self.canvas.doc.active_raster()
        if lyr and self._buf is not None:
            lyr.image = self._buf
            self._buf = None
            self._orig = None
            self.canvas.controller.commit("Eraser Stroke" if self.eraser else "Brush Stroke", structure=False)
        return True

    def _dab(self, lyr: RasterLayer, p1: tuple[int, int], p2: tuple[int, int]) -> None:
        if self._buf is None:
            return
        h, w = self._buf.shape[:2]
        rad = max(1, self.size // 2)
        mask = np.zeros((h, w), np.uint8)
        cv2.line(mask, p1, p2, 255, thickness=rad * 2, lineType=cv2.LINE_AA)
        cv2.circle(mask, p2, rad, 255, thickness=-1, lineType=cv2.LINE_AA)
        alpha_f = (mask.astype(np.float32) / 255.0) * (self.opacity / 100.0)
        if self.eraser:
            a = self._buf[:, :, 3].astype(np.float32) * (1.0 - alpha_f)
            self._buf[:, :, 3] = np.clip(a, 0, 255).astype(np.uint8)
        else:
            c = QColor(self.color)
            rgb = np.array([c.red(), c.green(), c.blue()], dtype=np.float32)
            a3 = alpha_f[:, :, None]
            self._buf[:, :, :3] = np.clip(
                self._buf[:, :, :3].astype(np.float32) * (1.0 - a3) + rgb * a3, 0, 255
            ).astype(np.uint8)
            self._buf[:, :, 3] = np.clip(
                self._buf[:, :, 3].astype(np.float32) + (255.0 - self._buf[:, :, 3].astype(np.float32)) * alpha_f,
                0, 255,
            ).astype(np.uint8)
        lyr.image = self._buf.copy()
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if self.canvas._cursor_doc is not None:
            pt = self.canvas.doc_to_widget(self.canvas._cursor_doc)
            rad = max(2.0, (self.size / 2.0) * self.canvas.zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 180), 2.2))
            painter.drawEllipse(pt, rad, rad)
            pal = theme.current()
            painter.setPen(QPen(QColor(pal.danger if self.eraser else pal.accent_secondary), 1.3))
            painter.drawEllipse(pt, rad, rad)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Size:"))
        sp = QSpinBox()
        sp.setRange(1, 300)
        sp.setValue(self.size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "size", v))
        lay.addWidget(sp)
        lay.addWidget(QLabel("Opacity:"))
        op = QSpinBox()
        op.setRange(1, 100)
        op.setValue(self.opacity)
        op.setSuffix("%")
        op.valueChanged.connect(lambda v: setattr(self, "opacity", v))
        lay.addWidget(op)
        if not self.eraser:
            lay.addWidget(QLabel("Color:"))
            cb = ColorButton(self.color)
            cb.colorChanged.connect(lambda c: setattr(self, "color", c or "#000000"))
            lay.addWidget(cb)
        lay.addStretch(1)
        return w


class EraserTool(BrushTool):
    id = "eraser"
    name = "Eraser"
    icon_name = "eraser"
    shortcut = "E"
    group = "raster"
    tooltip = "Erase pixels to transparent on the active raster layer (E)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas, eraser=True)


class CropTool(CanvasTool):
    id = "crop"
    name = "Crop"
    icon_name = "crop"
    shortcut = "C"
    group = "raster"
    tooltip = "Drag a crop region and click Apply Crop (C)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._rect: QRectF | None = None
        self._start: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._rect = None
        self._start = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            self._start = QPointF(np.clip(doc_pt.x(), 0, self.canvas.doc.width),
                                  np.clip(doc_pt.y(), 0, self.canvas.doc.height))
            self._rect = QRectF(self._start, self._start)
            self.canvas.update()
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is not None and self.canvas.doc:
            end = QPointF(np.clip(doc_pt.x(), 0, self.canvas.doc.width),
                          np.clip(doc_pt.y(), 0, self.canvas.doc.height))
            self._rect = QRectF(self._start, end).normalized()
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._start = None
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.apply_crop()
            return True
        if event.key() == Qt.Key.Key_Escape:
            self._rect = None
            self.canvas.update()
            return True
        return False

    def apply_crop(self) -> None:
        if not self._rect or not self.canvas.controller or self._rect.width() < 2 or self._rect.height() < 2:
            return
        x0, y0 = int(round(self._rect.left())), int(round(self._rect.top()))
        x1, y1 = int(round(self._rect.right())), int(round(self._rect.bottom()))
        nw, nh = max(1, x1 - x0), max(1, y1 - y0)
        with self.canvas.controller.edit(f"Crop ({nw}×{nh})"):
            doc = self.canvas.doc
            doc.offset_content(-x0, -y0)
            doc.width, doc.height = nw, nh
            doc.selection = None
            for lyr in doc.all_layers():
                if isinstance(lyr, RasterLayer):
                    # Clip raster layer to new canvas if it was aligned
                    rx0 = max(0, -lyr.x)
                    ry0 = max(0, -lyr.y)
                    rx1 = min(lyr.width, nw - lyr.x)
                    ry1 = min(lyr.height, nh - lyr.y)
                    if rx1 > rx0 and ry1 > ry0:
                        lyr.image = np.ascontiguousarray(lyr.image[ry0:ry1, rx0:rx1])
                        if lyr.mask is not None:
                            lyr.mask = np.ascontiguousarray(lyr.mask[ry0:ry1, rx0:rx1])
                        lyr.x += rx0
                        lyr.y += ry0
        self._rect = None
        self.canvas.fit_to_screen()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._rect or not self.canvas.doc or self._rect.isEmpty():
            return
        doc_w = self.canvas.doc_rect_to_widget(QRectF(0, 0, self.canvas.doc.width, self.canvas.doc.height))
        cr = self.canvas.doc_rect_to_widget(self._rect)
        from PyQt6.QtGui import QPainterPath

        dim = QPainterPath()
        dim.addRect(doc_w)
        hole = QPainterPath()
        hole.addRect(cr)
        painter.fillPath(dim.subtracted(hole), QColor(0, 0, 0, 130))
        painter.setPen(QPen(QColor(theme.current().accent), 1.8, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(cr)
        # Rule of thirds
        painter.setPen(QPen(QColor(255, 255, 255, 90), 1.0))
        for k in (1 / 3, 2 / 3):
            painter.drawLine(QPointF(cr.left() + cr.width() * k, cr.top()), QPointF(cr.left() + cr.width() * k, cr.bottom()))
            painter.drawLine(QPointF(cr.left(), cr.top() + cr.height() * k), QPointF(cr.right(), cr.top() + cr.height() * k))

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        b_apply = QPushButton("Apply Crop")
        b_apply.setObjectName("Primary")
        b_apply.clicked.connect(self.apply_crop)
        lay.addWidget(b_apply)
        b_clr = QPushButton("Cancel")
        b_clr.clicked.connect(lambda: (setattr(self, "_rect", None), self.canvas.update()))
        lay.addWidget(b_clr)
        lay.addStretch(1)
        return w


class EyedropperTool(CanvasTool):
    colorSampled = pyqtSignal(str, tuple)  # ("#RRGGBB", (x, y))

    id = "eyedropper"
    name = "Eyedropper"
    icon_name = "eyedropper"
    shortcut = "I"
    group = "raster"
    tooltip = "Sample a color from the canvas (I)"

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            ix, iy = int(doc_pt.x()), int(doc_pt.y())
            if 0 <= ix < self.canvas.doc.width and 0 <= iy < self.canvas.doc.height:
                r, g, b, _a = self.canvas._sample_pixel(ix, iy)
                hx = f"#{r:02X}{g:02X}{b:02X}"
                self.colorSampled.emit(hx, (ix, iy))
                self.statusMessage.emit(f"Sampled {hx} at ({ix}, {iy})")
                return True
        return False
