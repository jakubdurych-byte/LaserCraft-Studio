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

    def deactivate(self) -> None:
        self._dragging = False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self.canvas._zoom_anim_active = False
            self.canvas._zoom_timer.stop()
            self._dragging = True
            self._last = event.position()
            self.canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging:
            self.canvas._pan += event.position() - self._last
            self.canvas._target_pan = QPointF(self.canvas._pan)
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
        self._layer: RasterLayer | None = None
        self._start_doc = QPointF()
        self._orig_xy = (0, 0)

    def cursor(self):
        return Qt.CursorShape.SizeAllCursor

    def _cancel(self) -> None:
        if self._dragging and self._layer is not None:
            self._layer.x, self._layer.y = self._orig_xy
        self._dragging = False
        self._layer = None
        self.canvas.update()

    def deactivate(self) -> None:
        if self._dragging:
            self._cancel()

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._dragging:
            self._cancel()
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            return False
        self._dragging = True
        self._layer = lyr
        self._start_doc = doc_pt
        self._orig_xy = (lyr.x, lyr.y)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._dragging or self._layer is None:
            return False
        dx = int(round(doc_pt.x() - self._start_doc.x()))
        dy = int(round(doc_pt.y() - self._start_doc.y()))
        self._layer.x = self._orig_xy[0] + dx
        self._layer.y = self._orig_xy[1] + dy
        self.canvas.update()
        return True

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._dragging or not self.canvas.controller:
            return False
        self._dragging = False
        lyr = self._layer
        self._layer = None
        if lyr is not None and (lyr.x, lyr.y) != self._orig_xy:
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
        from lasercraft.raster.selection import combine_masks, feather_mask

        mask = feather_mask(new_mask, self.feather) if self.feather > 0 else new_mask
        mode = _selection_mode_from_modifiers(mods, self.sel_mode)
        combined = combine_masks(self.canvas.doc.selection, mask, mode=mode)
        if combined is not None and not np.any(combined):
            combined = None
        with self.canvas.controller.edit(label, structure=False):
            self.canvas.doc.selection = combined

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
        self._press_mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._start = self._end = None

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._start is not None:
            self._start = self._end = None
            self.canvas.update()
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = doc_pt
            self._press_mods = event.modifiers()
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
        mods = event.modifiers() if event.modifiers() != Qt.KeyboardModifier.NoModifier else self._press_mods
        if abs(e.x() - s.x()) >= 2 and abs(e.y() - s.y()) >= 2:
            from lasercraft.raster.selection import rect_mask

            m = rect_mask(self.canvas.doc.height, self.canvas.doc.width, s.x(), s.y(), e.x(), e.y())
            self._commit_mask(m, mods, "Rectangle Selection")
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
        mods = event.modifiers() if event.modifiers() != Qt.KeyboardModifier.NoModifier else self._press_mods
        if abs(e.x() - s.x()) >= 2 and abs(e.y() - s.y()) >= 2:
            from lasercraft.raster.selection import ellipse_mask

            m = ellipse_mask(self.canvas.doc.height, self.canvas.doc.width, s.x(), s.y(), e.x(), e.y())
            self._commit_mask(m, mods, "Ellipse Selection")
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
        self._press_mods: Qt.KeyboardModifier = Qt.KeyboardModifier.NoModifier

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._pts.clear()

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._pts:
            self._pts.clear()
            self.canvas.update()
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pts = [(doc_pt.x(), doc_pt.y())]
            self._press_mods = event.modifiers()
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
        mods = event.modifiers() if event.modifiers() != Qt.KeyboardModifier.NoModifier else self._press_mods
        if len(pts) >= 3:
            from lasercraft.raster.selection import polygon_mask

            m = polygon_mask(self.canvas.doc.height, self.canvas.doc.width, pts)
            self._commit_mask(m, mods, "Lasso Selection")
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
    tooltip = "Click vertices to build a polygon selection; double-click, right-click or Enter to close"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._pts: list[tuple[float, float]] = []
        self._hover: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def handles_right_click(self) -> bool:
        return bool(self._pts)

    def deactivate(self) -> None:
        self._pts.clear()
        self._hover = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.RightButton and self._pts:
            if len(self._pts) >= 3:
                self._finish(event.modifiers())
            else:
                self._pts.clear()
                self.canvas.update()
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
        if len(self._pts) >= 4 and math.hypot(self._pts[-1][0] - self._pts[-2][0], self._pts[-1][1] - self._pts[-2][1]) < 2.0:
            self._pts.pop()
        if len(self._pts) >= 3:
            self._finish(event.modifiers())
            return True
        return False

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._pts) >= 3:
            self._finish(event.modifiers())
            return True
        if event.key() == Qt.Key.Key_Backspace and self._pts:
            self._pts.pop()
            self.canvas.update()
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

        m = polygon_mask(self.canvas.doc.height, self.canvas.doc.width, self._pts)
        self._pts.clear()
        self._commit_mask(m, mods, "Polygon Selection")
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._pts:
            return
        verts = [self.canvas.doc_to_widget(QPointF(x, y)) for x, y in self._pts]
        poly_pts = list(verts)
        if self._hover is not None:
            poly_pts.append(self.canvas.doc_to_widget(self._hover))
        painter.setPen(QPen(QColor(theme.current().warning), 1.6, Qt.PenStyle.DashLine))
        painter.drawPolyline(QPolygonF(poly_pts))
        painter.setBrush(QColor(theme.current().warning))
        for p in verts:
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
        ix, iy = math.floor(doc_pt.x()), math.floor(doc_pt.y())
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
        sp.setRange(0, 100)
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
        mods = event.modifiers() if event.modifiers() != Qt.KeyboardModifier.NoModifier else self._press_mods
        if abs(e.x() - s.x()) >= 8 and abs(e.y() - s.y()) >= 8:
            from lasercraft.raster.selection import object_select_mask

            comp = self.canvas.doc.composite()
            rect = (min(s.x(), e.x()), min(s.y(), e.y()), max(s.x(), e.x()), max(s.y(), e.y()))
            m = object_select_mask(comp, rect)
            self._commit_mask(m, mods, "Object Selection")
        self.canvas.update()
        return True


class BrushSelectTool(_BaseSelectionTool):
    id = "select_brush"
    name = "Selection Brush"
    icon_name = "brush"
    shortcut = "K"
    tooltip = "Paint directly onto the selection mask (Alt to erase, [ / ] to resize)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size: int = 32
        self._painting = False
        self._last: tuple[int, int] | None = None
        self._buf: np.ndarray | None = None
        self._orig_sel: np.ndarray | None = None

    def cursor(self):
        return Qt.CursorShape.BlankCursor

    def _cancel(self) -> None:
        if self._painting and self.canvas.doc is not None:
            self.canvas.doc.selection = self._orig_sel
        self._painting = False
        self._last = None
        self._buf = None
        self._orig_sel = None
        self.canvas.update()

    def deactivate(self) -> None:
        if self._painting:
            self._cancel()

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._painting:
            self._cancel()
            return True
        if event.key() == Qt.Key.Key_BracketLeft:
            self.size = max(2, int(round(self.size * 0.85)) if self.size > 10 else self.size - 1)
            self.optionsChanged.emit()
            self.canvas.update()
            return True
        if event.key() == Qt.Key.Key_BracketRight:
            self.size = min(300, int(round(self.size * 1.18)) if self.size >= 10 else self.size + 1)
            self.optionsChanged.emit()
            self.canvas.update()
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        h, w = self.canvas.doc.height, self.canvas.doc.width
        self._orig_sel = self.canvas.doc.selection.copy() if self.canvas.doc.selection is not None else None
        self._buf = self._orig_sel.copy() if self._orig_sel is not None else np.zeros((h, w), np.uint8)
        self._painting = True
        pt = (math.floor(doc_pt.x()), math.floor(doc_pt.y()))
        self._last = pt
        val = 0 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 255
        self._dab(pt, pt, val)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None:
            pt = (math.floor(doc_pt.x()), math.floor(doc_pt.y()))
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
        buf = self._buf if np.any(self._buf) else None
        self._buf = None
        self._orig_sel = None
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
    tooltip = "Paint on the active raster layer (B, [ / ] to resize)"

    def __init__(self, canvas, eraser: bool = False) -> None:
        super().__init__(canvas)
        self.eraser = eraser
        self.size: int = 24
        self.opacity: int = 100
        self.color: str = "#000000"
        self._painting = False
        self._layer: RasterLayer | None = None
        self._last: tuple[int, int] | None = None
        self._buf: np.ndarray | None = None
        self._orig: np.ndarray | None = None
        self._stroke_mask: np.ndarray | None = None

    def cursor(self):
        return Qt.CursorShape.BlankCursor

    def _cancel_stroke(self) -> None:
        if self._painting and self._layer is not None and self._orig is not None:
            self._layer.image = self._orig
            self._layer.invalidate()
        self._painting = False
        self._layer = None
        self._last = None
        self._buf = None
        self._orig = None
        self._stroke_mask = None
        self.canvas.update()

    def deactivate(self) -> None:
        if self._painting:
            self._cancel_stroke()

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._painting:
            self._cancel_stroke()
            return True
        if event.key() == Qt.Key.Key_BracketLeft:
            self.size = max(1, int(round(self.size * 0.85)) if self.size > 8 else self.size - 1)
            self.optionsChanged.emit()
            self.canvas.update()
            return True
        if event.key() == Qt.Key.Key_BracketRight:
            self.size = min(300, int(round(self.size * 1.18)) if self.size >= 8 else self.size + 1)
            self.optionsChanged.emit()
            self.canvas.update()
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            self.statusMessage.emit("Select an unlocked raster layer to paint.")
            return False
        self._layer = lyr
        self._orig = lyr.image.copy()
        self._buf = lyr.image.copy()
        self._stroke_mask = np.zeros(lyr.image.shape[:2], dtype=np.uint8)
        self._painting = True
        pt = (math.floor(doc_pt.x() - lyr.x), math.floor(doc_pt.y() - lyr.y))
        self._last = pt
        self._dab(lyr, pt, pt)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None and self._layer is not None:
            lyr = self._layer
            pt = (math.floor(doc_pt.x() - lyr.x), math.floor(doc_pt.y() - lyr.y))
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
        lyr = self._layer
        buf = self._buf
        self._layer = None
        self._buf = None
        self._orig = None
        self._stroke_mask = None
        if lyr is not None and buf is not None:
            lyr.image = buf
            lyr.invalidate()
            self.canvas.controller.commit("Eraser Stroke" if self.eraser else "Brush Stroke", structure=False)
        return True

    def _dab(self, lyr: RasterLayer, p1: tuple[int, int], p2: tuple[int, int]) -> None:
        if self._buf is None or self._orig is None or self._stroke_mask is None:
            return
        h, w = self._buf.shape[:2]
        sz = max(1, int(self.size))
        rad = sz // 2
        pad = rad + 3
        x0 = max(0, min(p1[0], p2[0]) - pad)
        y0 = max(0, min(p1[1], p2[1]) - pad)
        x1 = min(w, max(p1[0], p2[0]) + pad + 1)
        y1 = min(h, max(p1[1], p2[1]) + pad + 1)
        if x1 <= x0 or y1 <= y0:
            return

        # Paint dab into a tiny ROI mask and union into stroke_mask so opacity never compounds mid-stroke
        roi_dab = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        lp1 = (p1[0] - x0, p1[1] - y0)
        lp2 = (p2[0] - x0, p2[1] - y0)
        if sz == 1:
            cv2.line(roi_dab, lp1, lp2, 255, thickness=1, lineType=cv2.LINE_8)
        else:
            cv2.line(roi_dab, lp1, lp2, 255, thickness=sz, lineType=cv2.LINE_AA)
            cv2.circle(roi_dab, lp2, rad, 255, thickness=-1, lineType=cv2.LINE_AA)

        stroke_roi = self._stroke_mask[y0:y1, x0:x1]
        np.maximum(stroke_roi, roi_dab, out=stroke_roi)

        alpha_f = (stroke_roi.astype(np.float32) / 255.0) * (self.opacity / 100.0)

        # Respect active document selection (offset by layer position)
        if self.canvas.doc is not None and self.canvas.doc.selection is not None:
            sel = self.canvas.doc.selection
            sh, sw = sel.shape[:2]
            sel_roi = np.zeros((y1 - y0, x1 - x0), dtype=np.float32)
            # Map layer ROI [x0:x1, y0:y1] -> doc coords [x0+lyr.x : x1+lyr.x]
            dx0 = max(0, x0 + lyr.x)
            dy0 = max(0, y0 + lyr.y)
            dx1 = min(sw, x1 + lyr.x)
            dy1 = min(sh, y1 + lyr.y)
            if dx1 > dx0 and dy1 > dy0:
                sel_roi[dy0 - lyr.y - y0 : dy1 - lyr.y - y0, dx0 - lyr.x - x0 : dx1 - lyr.x - x0] = (
                    sel[dy0:dy1, dx0:dx1].astype(np.float32) / 255.0
                )
            alpha_f *= sel_roi

        orig_roi = self._orig[y0:y1, x0:x1]
        if self.eraser:
            out_a = orig_roi[:, :, 3].astype(np.float32) * (1.0 - alpha_f)
            self._buf[y0:y1, x0:x1, :3] = orig_roi[:, :, :3]
            self._buf[y0:y1, x0:x1, 3] = np.clip(np.round(out_a), 0, 255).astype(np.uint8)
        else:
            # True Porter-Duff source-over compositing in straight alpha (zero dark fringe on transparency)
            c = QColor(self.color)
            src_rgb = np.array([c.red(), c.green(), c.blue()], dtype=np.float32)
            dst_a = orig_roi[:, :, 3].astype(np.float32) / 255.0
            out_a = alpha_f + dst_a * (1.0 - alpha_f)
            safe_a = np.where(out_a > 1e-6, out_a, 1.0)
            dst_rgb = orig_roi[:, :, :3].astype(np.float32)
            out_rgb = (
                src_rgb[None, None, :] * alpha_f[:, :, None]
                + dst_rgb * (dst_a * (1.0 - alpha_f))[:, :, None]
            ) / safe_a[:, :, None]
            self._buf[y0:y1, x0:x1, :3] = np.clip(np.round(out_rgb), 0, 255).astype(np.uint8)
            self._buf[y0:y1, x0:x1, 3] = np.clip(np.round(out_a * 255.0), 0, 255).astype(np.uint8)

        lyr.image = self._buf
        lyr.invalidate()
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
            self._start = None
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
    tooltip = "Sample a color from the canvas (I) — click or drag"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._sampling = False

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._sampling = False

    def _sample(self, doc_pt: QPointF) -> bool:
        if not self.canvas.doc:
            return False
        ix, iy = math.floor(doc_pt.x()), math.floor(doc_pt.y())
        if 0 <= ix < self.canvas.doc.width and 0 <= iy < self.canvas.doc.height:
            r, g, b, _a = self.canvas._sample_pixel(ix, iy)
            hx = f"#{r:02X}{g:02X}{b:02X}"
            self.colorSampled.emit(hx, (ix, iy))
            self.statusMessage.emit(f"Sampled {hx} at ({ix}, {iy})")
            return True
        return False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            self._sampling = True
            return self._sample(doc_pt)
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._sampling:
            return self._sample(doc_pt)
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._sampling:
            self._sampling = False
            return True
        return False


# ----------------------------------------------------------------------------
# Extended Creative Suite Tools (Color Select, Straighten, Perspective Crop,
# Pencil, Airbrush, Background/Object Eraser, Clone/Healing/Spot, Rotate View)
# ----------------------------------------------------------------------------
class ColorSelectTool(_BaseSelectionTool):
    id = "select_color"
    name = "Color Selection"
    icon_name = "color_select"
    tooltip = "Select all matching colors across the active layer (Shift=Add, Alt=Subtract)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.tolerance: int = 32

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr:
            return False
        lx = int(math.floor(doc_pt.x() - lyr.x))
        ly = int(math.floor(doc_pt.y() - lyr.y))
        arr = lyr.rendered()
        if not (0 <= lx < arr.shape[1] and 0 <= ly < arr.shape[0]):
            return False
        from lasercraft.raster.selection import color_range_selection

        target = tuple(int(c) for c in arr[ly, lx, :3])
        local_mask = color_range_selection(arr, target, tolerance=self.tolerance, fuzziness=max(8, self.tolerance // 3))
        doc_mask = np.zeros((self.canvas.doc.height, self.canvas.doc.width), dtype=np.uint8)
        x0 = max(0, lyr.x)
        y0 = max(0, lyr.y)
        x1 = min(self.canvas.doc.width, lyr.x + arr.shape[1])
        y1 = min(self.canvas.doc.height, lyr.y + arr.shape[0])
        if x1 > x0 and y1 > y0:
            doc_mask[y0:y1, x0:x1] = local_mask[y0 - lyr.y : y1 - lyr.y, x0 - lyr.x : x1 - lyr.x]
        self._commit_mask(doc_mask, event.modifiers(), "Color Range Selection")
        self.statusMessage.emit(f"Selected color RGB{target} (tolerance {self.tolerance})")
        return True

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Tolerance:"))
        sp = QSpinBox()
        sp.setRange(1, 180)
        sp.setValue(self.tolerance)
        sp.valueChanged.connect(lambda v: setattr(self, "tolerance", v))
        lay.addWidget(sp)
        lay.addStretch(1)
        return w


class StraightenTool(CanvasTool):
    id = "straighten"
    name = "Straighten"
    icon_name = "straighten"
    group = "raster"
    tooltip = "Drag along a tilted horizon or vertical edge to auto-straighten and crop"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._p0: QPointF | None = None
        self._p1: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._p0 = self._p1 = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            self._p0 = doc_pt
            self._p1 = doc_pt
            self.canvas.update()
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._p0 is not None:
            self._p1 = doc_pt
            ang = self._compute_angle()
            self.statusMessage.emit(f"Straighten angle: {ang:+.1f}°")
            self.canvas.update()
            return True
        return False

    def _compute_angle(self) -> float:
        if self._p0 is None or self._p1 is None:
            return 0.0
        dx = self._p1.x() - self._p0.x()
        dy = self._p1.y() - self._p0.y()
        if math.hypot(dx, dy) < 5.0:
            return 0.0
        ang = math.degrees(math.atan2(dy, dx))
        # Snap near-vertical lines to vertical reference, near-horizontal to horizontal
        while ang > 45.0:
            ang -= 90.0
        while ang < -45.0:
            ang += 90.0
        return ang

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._p0 is None or not self.canvas.controller:
            return False
        self._p1 = doc_pt
        ang = self._compute_angle()
        self._p0 = self._p1 = None
        if abs(ang) < 0.2:
            self.canvas.update()
            return True
        lyr = self.canvas.doc.active_raster()
        if lyr and not self.canvas.doc.is_effectively_locked(lyr):
            from lasercraft.raster.transforms import straighten

            res = straighten(lyr.rendered(), ang)
            with self.canvas.controller.edit(f"Straighten ({ang:+.1f}°)"):
                lyr.image = res
                lyr.mask = None
                lyr.adjustments.clear()
                if len(self.canvas.doc.layers) == 1:
                    self.canvas.doc.height, self.canvas.doc.width = res.shape[:2]
                    self.canvas.doc.selection = None
                    lyr.x = lyr.y = 0
            self.canvas.fit_to_screen(animate=True)
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if self._p0 is None or self._p1 is None:
            return
        w0 = self.canvas.doc_to_widget(self._p0)
        w1 = self.canvas.doc_to_widget(self._p1)
        painter.setPen(QPen(QColor(theme.current().accent), 2.0, Qt.PenStyle.DashLine))
        painter.drawLine(w0, w1)
        painter.setBrush(QColor(theme.current().accent))
        painter.drawEllipse(w0, 4.0, 4.0)
        painter.drawEllipse(w1, 4.0, 4.0)


class PerspectiveCropTool(CanvasTool):
    id = "perspective_crop"
    name = "Perspective Crop"
    icon_name = "perspective"
    group = "raster"
    tooltip = "Drag the 4 corner handles to correct perspective, then press Enter or Apply"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._quad: list[QPointF] = []
        self._drag_idx: int = -1

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def activate(self) -> None:
        self._init_quad()
        self.canvas.update()

    def deactivate(self) -> None:
        self._quad.clear()
        self._drag_idx = -1

    def _init_quad(self) -> None:
        if not self.canvas.doc:
            self._quad = []
            return
        w, h = float(self.canvas.doc.width), float(self.canvas.doc.height)
        m = 0.08
        self._quad = [
            QPointF(w * m, h * m),
            QPointF(w * (1.0 - m), h * m),
            QPointF(w * (1.0 - m), h * (1.0 - m)),
            QPointF(w * m, h * (1.0 - m)),
        ]

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        if len(self._quad) != 4:
            self._init_quad()
        wpos = event.position()
        for i, pt in enumerate(self._quad):
            wpt = self.canvas.doc_to_widget(pt)
            if math.hypot(wpos.x() - wpt.x(), wpos.y() - wpt.y()) <= 14.0:
                self._drag_idx = i
                return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if 0 <= self._drag_idx < len(self._quad) and self.canvas.doc:
            x = float(np.clip(doc_pt.x(), 0, self.canvas.doc.width))
            y = float(np.clip(doc_pt.y(), 0, self.canvas.doc.height))
            self._quad[self._drag_idx] = QPointF(x, y)
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._drag_idx = -1
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.apply_perspective()
            return True
        if event.key() == Qt.Key.Key_Escape:
            self._init_quad()
            self.canvas.update()
            return True
        return False

    def apply_perspective(self) -> None:
        if len(self._quad) != 4 or not self.canvas.controller:
            return
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            return
        from lasercraft.raster.transforms import perspective_correct

        src_pts = [(p.x() - lyr.x, p.y() - lyr.y) for p in self._quad]
        res = perspective_correct(lyr.rendered(), src_pts)
        with self.canvas.controller.edit("Perspective Crop"):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
            if len(self.canvas.doc.layers) == 1:
                self.canvas.doc.height, self.canvas.doc.width = res.shape[:2]
                self.canvas.doc.selection = None
                lyr.x = lyr.y = 0
        self._init_quad()
        self.canvas.fit_to_screen(animate=True)

    def paint_overlay(self, painter: QPainter) -> None:
        if len(self._quad) != 4:
            return
        wpts = [self.canvas.doc_to_widget(p) for p in self._quad]
        pal = theme.current()
        painter.setPen(QPen(QColor(pal.accent), 2.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolygon(QPolygonF(wpts))
        # Subtle 3x3 perspective grid lines
        painter.setPen(QPen(QColor(255, 255, 255, 95), 1.0))
        for t in (1 / 3, 2 / 3):
            top = wpts[0] * (1 - t) + wpts[1] * t
            bot = wpts[3] * (1 - t) + wpts[2] * t
            left = wpts[0] * (1 - t) + wpts[3] * t
            right = wpts[1] * (1 - t) + wpts[2] * t
            painter.drawLine(top, bot)
            painter.drawLine(left, right)
        for p in wpts:
            painter.setBrush(QColor(pal.panel))
            painter.setPen(QPen(QColor(pal.accent), 2.0))
            painter.drawEllipse(p, 6.0, 6.0)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        b_apply = QPushButton("Apply Perspective")
        b_apply.setObjectName("Primary")
        b_apply.clicked.connect(self.apply_perspective)
        lay.addWidget(b_apply)
        b_rst = QPushButton("Reset Corners")
        b_rst.clicked.connect(lambda: (self._init_quad(), self.canvas.update()))
        lay.addWidget(b_rst)
        lay.addStretch(1)
        return w


class PencilTool(BrushTool):
    id = "pencil"
    name = "Pencil"
    icon_name = "pencil"
    shortcut = ""
    group = "raster"
    tooltip = "Draw crisp hard-edged strokes on the active raster layer"

    def __init__(self, canvas) -> None:
        super().__init__(canvas, eraser=False)
        self.size = 6
        self.hardness = 1.0
        self.opacity = 100


class AirbrushTool(BrushTool):
    id = "airbrush"
    name = "Airbrush"
    icon_name = "airbrush"
    shortcut = ""
    group = "raster"
    tooltip = "Paint soft, gradual low-opacity airbrush strokes"

    def __init__(self, canvas) -> None:
        super().__init__(canvas, eraser=False)
        self.size = 44
        self.hardness = 0.08
        self.opacity = 28


class BackgroundEraserTool(CanvasTool):
    id = "bg_eraser"
    name = "Background Eraser"
    icon_name = "bg_eraser"
    group = "raster"
    tooltip = "Sample color on press and selectively erase matching background pixels"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size: int = 34
        self.tolerance: int = 38
        self._painting = False
        self._buf: np.ndarray | None = None
        self._orig: np.ndarray | None = None
        self._target_rgb: np.ndarray | None = None
        self._last: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._painting = False
        self._buf = self._orig = self._target_rgb = self._last = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            return False
        lx = int(math.floor(doc_pt.x() - lyr.x))
        ly = int(math.floor(doc_pt.y() - lyr.y))
        if not (0 <= lx < lyr.width and 0 <= ly < lyr.height):
            return False
        self._orig = lyr.image
        self._buf = lyr.image.copy()
        self._target_rgb = lyr.image[ly, lx, :3].astype(np.float32)
        self._painting = True
        self._last = doc_pt
        self._erase_dab(doc_pt, doc_pt, lyr)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None and self.canvas.doc:
            lyr = self.canvas.doc.active_raster()
            if lyr:
                self._erase_dab(self._last, doc_pt, lyr)
                self._last = doc_pt
                return True
        self.canvas.update()
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller:
            return False
        self._painting = False
        self._last = None
        self.canvas.controller.commit("Background Eraser", structure=False)
        self._buf = self._orig = self._target_rgb = None
        return True

    def _erase_dab(self, p1: QPointF, p2: QPointF, lyr: RasterLayer) -> None:
        if self._buf is None or self._target_rgb is None:
            return
        h, w = self._buf.shape[:2]
        rad = max(2, self.size // 2)
        x0 = max(0, int(math.floor(min(p1.x(), p2.x()) - lyr.x - rad - 1)))
        y0 = max(0, int(math.floor(min(p1.y(), p2.y()) - lyr.y - rad - 1)))
        x1 = min(w, int(math.ceil(max(p1.x(), p2.x()) - lyr.x + rad + 2)))
        y1 = min(h, int(math.ceil(max(p1.y(), p2.y()) - lyr.y + rad + 2)))
        if x1 <= x0 or y1 <= y0:
            return
        roi_m = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
        lp1 = (int(round(p1.x() - lyr.x - x0)), int(round(p1.y() - lyr.y - y0)))
        lp2 = (int(round(p2.x() - lyr.x - x0)), int(round(p2.y() - lyr.y - y0)))
        cv2.line(roi_m, lp1, lp2, 255, thickness=max(1, self.size), lineType=cv2.LINE_AA)
        roi = self._buf[y0:y1, x0:x1]
        diff = np.linalg.norm(roi[:, :, :3].astype(np.float32) - self._target_rgb[None, None, :], axis=-1)
        tol = float(max(4, self.tolerance))
        color_w = np.clip(1.0 - (diff - tol * 0.6) / max(1.0, tol * 0.8), 0.0, 1.0)
        erase_f = (roi_m.astype(np.float32) / 255.0) * color_w
        roi[:, :, 3] = np.clip(np.round(roi[:, :, 3].astype(np.float32) * (1.0 - erase_f)), 0, 255).astype(np.uint8)
        lyr.image = self._buf
        lyr.invalidate()
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if self.canvas._cursor_doc is not None:
            pt = self.canvas.doc_to_widget(self.canvas._cursor_doc)
            rad = max(2.0, (self.size / 2.0) * self.canvas.zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(theme.current().warning), 1.4))
            painter.drawEllipse(pt, rad, rad)
            painter.drawLine(QPointF(pt.x() - 4, pt.y()), QPointF(pt.x() + 4, pt.y()))
            painter.drawLine(QPointF(pt.x(), pt.y() - 4), QPointF(pt.x(), pt.y() + 4))

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Size:"))
        sp = QSpinBox()
        sp.setRange(2, 250)
        sp.setValue(self.size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "size", v))
        lay.addWidget(sp)
        lay.addWidget(QLabel("Tolerance:"))
        st = QSpinBox()
        st.setRange(4, 180)
        st.setValue(self.tolerance)
        st.valueChanged.connect(lambda v: setattr(self, "tolerance", v))
        lay.addWidget(st)
        lay.addStretch(1)
        return w


class ObjectEraserTool(CanvasTool):
    id = "obj_eraser"
    name = "Object Eraser"
    icon_name = "obj_eraser"
    group = "raster"
    tooltip = "Paint over an unwanted object to remove and fill it cleanly (inpainting)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size: int = 32
        self._pts: list[QPointF] = []
        self._painting = False

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._painting = False
        self._pts.clear()

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            return False
        self._painting = True
        self._pts = [doc_pt]
        self.canvas.update()
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting:
            self._pts.append(doc_pt)
            self.canvas.update()
            return True
        self.canvas.update()
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller:
            return False
        self._pts.append(doc_pt)
        self._painting = False
        pts = list(self._pts)
        self._pts.clear()
        lyr = self.canvas.doc.active_raster()
        if lyr and not self.canvas.doc.is_effectively_locked(lyr):
            arr = lyr.image
            h, w = arr.shape[:2]
            mask = np.zeros((h, w), dtype=np.uint8)
            for i in range(len(pts)):
                p1 = (int(round(pts[i].x() - lyr.x)), int(round(pts[i].y() - lyr.y)))
                if i == 0:
                    cv2.circle(mask, p1, max(2, self.size // 2), 255, -1)
                else:
                    p0 = (int(round(pts[i - 1].x() - lyr.x)), int(round(pts[i - 1].y() - lyr.y)))
                    cv2.line(mask, p0, p1, 255, thickness=max(2, self.size), lineType=cv2.LINE_AA)
            if np.any(mask):
                bgr = cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2BGR)
                repaired = cv2.inpaint(bgr, mask, max(3, min(12, self.size // 4)), cv2.INPAINT_TELEA)
                out = arr.copy()
                out[:, :, :3] = cv2.cvtColor(repaired, cv2.COLOR_BGR2RGB)
                with self.canvas.controller.edit("Object Eraser", structure=False):
                    lyr.image = out
                    lyr.invalidate()
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        if len(self._pts) >= 1:
            col = QColor(pal.danger)
            col.setAlpha(135)
            painter.setPen(QPen(col, max(2.0, self.size * self.canvas.zoom), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            if len(self._pts) == 1:
                wpt = self.canvas.doc_to_widget(self._pts[0])
                painter.drawPoint(wpt)
            else:
                for i in range(1, len(self._pts)):
                    painter.drawLine(self.canvas.doc_to_widget(self._pts[i - 1]), self.canvas.doc_to_widget(self._pts[i]))
        if self.canvas._cursor_doc is not None:
            pt = self.canvas.doc_to_widget(self.canvas._cursor_doc)
            rad = max(2.0, (self.size / 2.0) * self.canvas.zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(pal.danger), 1.4))
            painter.drawEllipse(pt, rad, rad)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Size:"))
        sp = QSpinBox()
        sp.setRange(4, 250)
        sp.setValue(self.size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "size", v))
        lay.addWidget(sp)
        lay.addStretch(1)
        return w


class SpotRemovalTool(ObjectEraserTool):
    id = "spot_heal"
    name = "Spot Removal"
    icon_name = "spot_heal"
    group = "raster"
    tooltip = "Click or dab over dust spots and blemishes to heal automatically"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size = 18


class CloneStampTool(CanvasTool):
    id = "clone_stamp"
    name = "Clone Stamp"
    icon_name = "clone_stamp"
    shortcut = "S"
    group = "raster"
    tooltip = "Alt+Click to set clone source, then paint to duplicate texture (S)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.size: int = 28
        self.opacity: int = 100
        self._source: QPointF | None = None
        self._offset: QPointF | None = None
        self._painting = False
        self._buf: np.ndarray | None = None
        self._src_snapshot: np.ndarray | None = None
        self._last: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._painting = False
        self._buf = self._src_snapshot = self._last = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        if event.modifiers() & Qt.KeyboardModifier.AltModifier:
            self._source = QPointF(doc_pt)
            self._offset = None
            self.statusMessage.emit(f"Clone source set at ({int(doc_pt.x())}, {int(doc_pt.y())})")
            self.canvas.update()
            return True
        if self._source is None:
            self.statusMessage.emit("Hold Alt and click to set Clone Stamp source first.")
            return False
        lyr = self.canvas.doc.active_raster()
        if not lyr or self.canvas.doc.is_effectively_locked(lyr):
            return False
        self._src_snapshot = lyr.image.copy()
        self._buf = lyr.image.copy()
        self._offset = self._source - doc_pt
        self._painting = True
        self._last = doc_pt
        self._stamp_at(doc_pt, lyr)
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._painting and self._last is not None and self.canvas.doc:
            lyr = self.canvas.doc.active_raster()
            if lyr:
                dist = math.hypot(doc_pt.x() - self._last.x(), doc_pt.y() - self._last.y())
                step = max(2.0, self.size * 0.22)
                n = max(1, int(math.ceil(dist / step)))
                for i in range(1, n + 1):
                    t = i / n
                    pt = QPointF(self._last.x() + (doc_pt.x() - self._last.x()) * t,
                                 self._last.y() + (doc_pt.y() - self._last.y()) * t)
                    self._stamp_at(pt, lyr)
                self._last = doc_pt
                self.canvas.update()
                return True
        self.canvas.update()
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller:
            return False
        self._painting = False
        self._last = None
        self.canvas.controller.commit("Clone Stamp", structure=False)
        self._buf = self._src_snapshot = None
        return True

    def _stamp_at(self, dst_doc: QPointF, lyr: RasterLayer) -> None:
        if self._buf is None or self._src_snapshot is None or self._offset is None:
            return
        h, w = self._buf.shape[:2]
        rad = max(2, self.size // 2)
        dx = int(round(dst_doc.x() - lyr.x))
        dy = int(round(dst_doc.y() - lyr.y))
        sx = int(round(dst_doc.x() + self._offset.x() - lyr.x))
        sy = int(round(dst_doc.y() + self._offset.y() - lyr.y))
        x0 = max(-rad, -dx, -sx)
        y0 = max(-rad, -dy, -sy)
        x1 = min(rad + 1, w - dx, w - sx)
        y1 = min(rad + 1, h - dy, h - sy)
        if x1 <= x0 or y1 <= y0:
            return
        yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
        r = np.hypot(xx, yy) / max(1.0, float(rad))
        w_mask = np.clip(1.0 - np.clip((r - 0.55) / 0.45, 0.0, 1.0), 0.0, 1.0) * (self.opacity / 100.0)
        w3 = w_mask[:, :, None]
        src_patch = self._src_snapshot[sy + y0 : sy + y1, sx + x0 : sx + x1].astype(np.float32)
        dst_patch = self._buf[dy + y0 : dy + y1, dx + x0 : dx + x1].astype(np.float32)
        blended = src_patch * w3 + dst_patch * (1.0 - w3)
        self._buf[dy + y0 : dy + y1, dx + x0 : dx + x1] = np.clip(np.round(blended), 0, 255).astype(np.uint8)
        lyr.image = self._buf
        lyr.invalidate()

    def paint_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        if self._source is not None:
            sp = self._source
            if self._painting and self._offset is not None and self.canvas._cursor_doc is not None:
                sp = self.canvas._cursor_doc + self._offset
            wsp = self.canvas.doc_to_widget(sp)
            painter.setPen(QPen(QColor(pal.accent), 1.6))
            painter.drawLine(QPointF(wsp.x() - 7, wsp.y()), QPointF(wsp.x() + 7, wsp.y()))
            painter.drawLine(QPointF(wsp.x(), wsp.y() - 7), QPointF(wsp.x(), wsp.y() + 7))
        if self.canvas._cursor_doc is not None:
            pt = self.canvas.doc_to_widget(self.canvas._cursor_doc)
            rad = max(2.0, (self.size / 2.0) * self.canvas.zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(pal.accent_secondary), 1.4))
            painter.drawEllipse(pt, rad, rad)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Size:"))
        sp = QSpinBox()
        sp.setRange(4, 250)
        sp.setValue(self.size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "size", v))
        lay.addWidget(sp)
        lay.addWidget(QLabel("Opacity:"))
        op = QSpinBox()
        op.setRange(10, 100)
        op.setValue(self.opacity)
        op.setSuffix("%")
        op.valueChanged.connect(lambda v: setattr(self, "opacity", v))
        lay.addWidget(op)
        lay.addWidget(QLabel("Alt+Click = set source"))
        lay.addStretch(1)
        return w


class HealingBrushTool(CloneStampTool):
    id = "healing_brush"
    name = "Healing Brush"
    icon_name = "healing"
    shortcut = "J"
    group = "raster"
    tooltip = "Alt+Click source, then paint to seamlessly blend texture and tone (J)"

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._painting or not self.canvas.controller:
            return False
        self._painting = False
        self._last = None
        lyr = self.canvas.doc.active_raster()
        if lyr and self._buf is not None and self._src_snapshot is not None:
            diff_mask = (np.max(np.abs(self._buf.astype(np.int16) - self._src_snapshot.astype(np.int16)), axis=-1) > 1).astype(np.uint8) * 255
            ys, xs = np.nonzero(diff_mask)
            if len(xs) > 12:
                try:
                    cx = int(np.clip(round(xs.mean()), 1, self._buf.shape[1] - 2))
                    cy = int(np.clip(round(ys.mean()), 1, self._buf.shape[0] - 2))
                    src_bgr = cv2.cvtColor(self._buf[:, :, :3], cv2.COLOR_RGB2BGR)
                    dst_bgr = cv2.cvtColor(self._src_snapshot[:, :, :3], cv2.COLOR_RGB2BGR)
                    blended = cv2.seamlessClone(src_bgr, dst_bgr, diff_mask, (cx, cy), cv2.NORMAL_CLONE)
                    out = self._buf.copy()
                    out[:, :, :3] = cv2.cvtColor(blended, cv2.COLOR_BGR2RGB)
                    lyr.image = out
                    lyr.invalidate()
                except Exception:
                    pass
        self.canvas.controller.commit("Healing Brush", structure=False)
        self._buf = self._src_snapshot = None
        self.canvas.update()
        return True


class RotateCanvasTool(CanvasTool):
    id = "rotate_canvas"
    name = "Rotate Canvas View"
    icon_name = "rotate_view"
    shortcut = ""
    group = "general"
    tooltip = "Drag to rotate canvas view preview (double-click to reset to 0°)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._dragging = False
        self._start_ang = 0.0
        self._orig_rot = 0.0

    def cursor(self):
        return Qt.CursorShape.OpenHandCursor

    def deactivate(self) -> None:
        self._dragging = False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            c = self.canvas._doc_center_widget()
            pos = event.position()
            self._start_ang = math.degrees(math.atan2(pos.y() - c.y(), pos.x() - c.x()))
            self._orig_rot = self.canvas.view_rotation
            self._dragging = True
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging and self.canvas.doc:
            c = self.canvas._doc_center_widget()
            pos = event.position()
            ang = math.degrees(math.atan2(pos.y() - c.y(), pos.x() - c.x()))
            rot = self._orig_rot + (ang - self._start_ang)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                rot = round(rot / 15.0) * 15.0
            self.canvas.set_view_rotation(rot)
            self.statusMessage.emit(f"Canvas View Rotation: {self.canvas.view_rotation:+.1f}° (double-click to reset)")
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._dragging = False
        return True

    def mouse_double_click(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self.canvas.reset_view_rotation()
        self.statusMessage.emit("Canvas View Rotation reset to 0°")
        return True

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        b_rst = QPushButton("Reset View 0°")
        b_rst.clicked.connect(self.canvas.reset_view_rotation)
        lay.addWidget(b_rst)
        lay.addStretch(1)
        return w


class MeasureTool(CanvasTool):
    """Precision caliper tool measuring exact pixel, millimeter (at doc DPI), and angle between two points."""

    id = "measure"
    name = "Measure"
    icon_name = "measure"
    shortcut = ""
    group = "general"
    tooltip = "Drag between two points to measure exact distance in px, mm, and angle"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._p0: QPointF | None = None
        self._p1: QPointF | None = None
        self._dragging = False

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._dragging = False
        self._p0 = self._p1 = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            self._p0 = doc_pt
            self._p1 = doc_pt
            self._dragging = True
            self.canvas.update()
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging and self._p0 is not None and self.canvas.doc:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                dx = doc_pt.x() - self._p0.x()
                dy = doc_pt.y() - self._p0.y()
                ang = round(math.degrees(math.atan2(dy, dx)) / 45.0) * 45.0
                dist = math.hypot(dx, dy)
                self._p1 = QPointF(self._p0.x() + dist * math.cos(math.radians(ang)), self._p0.y() + dist * math.sin(math.radians(ang)))
            else:
                self._p1 = doc_pt
            self._emit_measurement()
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._dragging:
            self._dragging = False
            self._emit_measurement()
            self.canvas.update()
            return True
        return False

    def _emit_measurement(self) -> None:
        if self._p0 is None or self._p1 is None or not self.canvas.doc:
            return
        dx = self._p1.x() - self._p0.x()
        dy = self._p1.y() - self._p0.y()
        dist_px = math.hypot(dx, dy)
        dpi = max(1.0, float(self.canvas.doc.dpi))
        dist_mm = dist_px * 25.4 / dpi
        ang = math.degrees(math.atan2(-dy, dx))
        if abs(ang) < 1e-6:
            ang = 0.0
        self.statusMessage.emit(f"Measure: {dist_px:.1f} px  ({dist_mm:.2f} mm @ {dpi:.0f} DPI)  ·  ΔX {dx:+.1f}, ΔY {dy:+.1f}  ·  {ang:.1f}°")

    def paint_overlay(self, painter: QPainter) -> None:
        if self._p0 is None or self._p1 is None or not self.canvas.doc:
            return
        w0 = self.canvas.doc_to_widget(self._p0)
        w1 = self.canvas.doc_to_widget(self._p1)
        pal = theme.current()
        painter.setPen(QPen(QColor(pal.accent), 2.0))
        painter.drawLine(w0, w1)
        for pt in (w0, w1):
            painter.setBrush(QColor(pal.panel))
            painter.drawEllipse(pt, 4.0, 4.0)
        dx = self._p1.x() - self._p0.x()
        dy = self._p1.y() - self._p0.y()
        dist_px = math.hypot(dx, dy)
        if dist_px >= 2.0:
            dpi = max(1.0, float(self.canvas.doc.dpi))
            dist_mm = dist_px * 25.4 / dpi
            mid = QPointF((w0.x() + w1.x()) * 0.5, (w0.y() + w1.y()) * 0.5 - 16)
            tag = f"{dist_px:.0f} px · {dist_mm:.1f} mm"
            rect = QRectF(mid.x() - 62, mid.y() - 10, 124, 20)
            bg = QColor(pal.panel)
            bg.setAlpha(225)
            painter.setBrush(bg)
            painter.setPen(QPen(QColor(pal.accent), 1.0))
            painter.drawRoundedRect(rect, 5, 5)
            painter.setPen(QColor(pal.text))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, tag)
