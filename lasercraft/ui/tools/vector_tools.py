"""Interactive vector studio tools: Select/Transform, Direct Node Edit, Pen (Bezier),
Freehand, Line, Rectangle, Rounded Rectangle, Ellipse, Polygon, Star, and Text.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QInputDialog, QLabel, QPushButton, QSpinBox, QWidget

from lasercraft.core.document import VectorLayer
from lasercraft.ui import theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.widgets.common import ColorButton
from lasercraft.vector.model import (
    EllipseShape,
    LineShape,
    Node,
    PathShape,
    PolygonShape,
    RectShape,
    Shape,
    StarShape,
    Style,
    SubPath,
    TextShape,
    rotation,
    scaling,
    shapes_bounds,
    translate_shape,
)


def _ensure_vector_layer(canvas) -> VectorLayer | None:
    """Return the active unlocked VectorLayer, or create one if needed."""
    doc = canvas.doc
    if not doc:
        return None
    lyr = doc.active_vector()
    if lyr and not lyr.locked:
        return lyr
    for candidate in reversed(doc.all_layers()):
        if isinstance(candidate, VectorLayer) and candidate.visible and not candidate.locked:
            doc.active_id = candidate.id
            return candidate
    new_lyr = VectorLayer(name=doc.unique_layer_name("Vector Layer"))
    doc.add_layer(new_lyr)
    return new_lyr


# ----------------------------------------------------------------------------
# Vector Select, Move, Scale & Rotate Tool
# ----------------------------------------------------------------------------
class VectorSelectTool(CanvasTool):
    id = "vec_select"
    name = "Select & Transform"
    icon_name = "select"
    shortcut = "V"
    group = "vector"
    tooltip = "Select, move, scale, and rotate vector objects (V)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._mode: str | None = None  # "move" | "scale" | "rotate" | "marquee"
        self._handle: str = ""
        self._start_doc = QPointF()
        self._last_doc = QPointF()
        self._marquee_end = QPointF()
        self._orig_transforms: dict[str, tuple] = {}
        self._orig_bounds: QRectF | None = None

    def cursor(self):
        return Qt.CursorShape.ArrowCursor

    def _hit_shape(self, doc_pt: QPointF) -> tuple[VectorLayer, Shape] | None:
        if not self.canvas.doc:
            return None
        tol = max(4.0, 6.0 / max(self.canvas.zoom, 0.1))
        for lyr in reversed(self.canvas.doc.all_layers()):
            if isinstance(lyr, VectorLayer) and lyr.visible and not lyr.locked:
                for s in reversed(lyr.shapes):
                    if s.visible and not s.locked and s.hit_test(doc_pt.x(), doc_pt.y(), tol):
                        return lyr, s
        return None

    def _handles_for(self, bounds: QRectF) -> dict[str, QPointF]:
        tl, tr = self.canvas.doc_to_widget(bounds.topLeft()), self.canvas.doc_to_widget(bounds.topRight())
        bl, br = self.canvas.doc_to_widget(bounds.bottomLeft()), self.canvas.doc_to_widget(bounds.bottomRight())
        tc = QPointF((tl.x() + tr.x()) / 2, tl.y())
        bc = QPointF((bl.x() + br.x()) / 2, bl.y())
        lc = QPointF(tl.x(), (tl.y() + bl.y()) / 2)
        rc = QPointF(tr.x(), (tr.y() + br.y()) / 2)
        rot = QPointF(tc.x(), tc.y() - 24.0)
        return {"tl": tl, "tc": tc, "tr": tr, "rc": rc, "br": br, "bc": bc, "bl": bl, "lc": lc, "rot": rot}

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        selected = self.canvas.selected_shapes()
        if selected:
            b = shapes_bounds(selected)
            if b:
                handles = self._handles_for(b)
                wpos = event.position()
                for name, hpt in handles.items():
                    if math.hypot(wpos.x() - hpt.x(), wpos.y() - hpt.y()) <= 8.0:
                        self._mode = "rotate" if name == "rot" else "scale"
                        self._handle = name
                        self._start_doc = doc_pt
                        self._orig_bounds = b
                        self._orig_transforms = {s.id: s.transform for s in selected}
                        return True

        hit = self._hit_shape(doc_pt)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if hit:
            lyr, shape = hit
            self.canvas.controller.set_active(lyr.id)
            if shift:
                ids = list(self.canvas.selected_shape_ids)
                if shape.id in ids:
                    ids.remove(shape.id)
                else:
                    ids.append(shape.id)
                self.canvas.set_selected_shapes(ids)
            elif shape.id not in self.canvas.selected_shape_ids:
                self.canvas.set_selected_shapes([shape.id])
            self._mode = "move"
            self._start_doc = self._last_doc = doc_pt
            self._orig_transforms = {s.id: s.transform for s in self.canvas.selected_shapes()}
            return True

        if not shift:
            self.canvas.set_selected_shapes([])
        self._mode = "marquee"
        self._start_doc = self._marquee_end = doc_pt
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._mode:
            return False
        selected = self.canvas.selected_shapes()
        if self._mode == "move":
            snapped = self.canvas.snap_point(doc_pt, exclude_ids=set(self.canvas.selected_shape_ids))
            dx = snapped.x() - self._start_doc.x()
            dy = snapped.y() - self._start_doc.y()
            for s in selected:
                s.transform = self._orig_transforms[s.id]
                translate_shape(s, dx, dy)
            self.canvas.update()
            return True
        if self._mode == "rotate" and self._orig_bounds:
            c = self._orig_bounds.center()
            a0 = math.degrees(math.atan2(self._start_doc.y() - c.y(), self._start_doc.x() - c.x()))
            a1 = math.degrees(math.atan2(doc_pt.y() - c.y(), doc_pt.x() - c.x()))
            deg = a1 - a0
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                deg = round(deg / 15.0) * 15.0
            m = rotation(deg, c.x(), c.y())
            for s in selected:
                s.transform = self._orig_transforms[s.id]
                s.apply_matrix(m)
            self.canvas.update()
            return True
        if self._mode == "scale" and self._orig_bounds:
            b = self._orig_bounds
            cx, cy = b.center().x(), b.center().y()
            if "l" in self._handle:
                cx = b.right()
            elif "r" in self._handle:
                cx = b.left()
            if "t" in self._handle:
                cy = b.bottom()
            elif "b" in self._handle:
                cy = b.top()
            sx = 1.0 if self._handle in ("tc", "bc") else (doc_pt.x() - cx) / max(1.0, self._start_doc.x() - cx)
            sy = 1.0 if self._handle in ("lc", "rc") else (doc_pt.y() - cy) / max(1.0, self._start_doc.y() - cy)
            if abs(sx) < 0.05:
                sx = 0.05 if sx >= 0 else -0.05
            if abs(sy) < 0.05:
                sy = 0.05 if sy >= 0 else -0.05
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self._handle in ("tl", "tr", "bl", "br"):
                u = sx if abs(sx) > abs(sy) else sy
                sx, sy = u, u
            m = scaling(sx, sy, cx, cy)
            for s in selected:
                s.transform = self._orig_transforms[s.id]
                s.apply_matrix(m)
            self.canvas.update()
            return True
        if self._mode == "marquee":
            self._marquee_end = doc_pt
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._mode:
            return False
        mode = self._mode
        self._mode = None
        if mode == "marquee" and self.canvas.doc:
            rect = QRectF(self._start_doc, self._marquee_end).normalized()
            ids = []
            for lyr in self.canvas.doc.all_layers():
                if isinstance(lyr, VectorLayer) and lyr.visible and not lyr.locked:
                    for s in lyr.shapes:
                        if s.visible and not s.locked and rect.intersects(s.bounds()):
                            ids.append(s.id)
            self.canvas.set_selected_shapes(ids)
        elif mode in ("move", "scale", "rotate") and self.canvas.controller:
            changed = any(s.transform != self._orig_transforms.get(s.id) for s in self.canvas.selected_shapes())
            if changed:
                self.canvas.controller.commit(f"{mode.title()} Object", structure=False)
        self.canvas.update()
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if not self.canvas.controller or not self.canvas.selected_shape_ids:
            return False
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            want = set(self.canvas.selected_shape_ids)
            with self.canvas.controller.edit("Delete Vector Objects"):
                for lyr in self.canvas.doc.all_layers():
                    if isinstance(lyr, VectorLayer) and not lyr.locked:
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
            self.canvas.set_selected_shapes([])
            return True
        step = 10.0 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1.0
        nudge = {
            Qt.Key.Key_Left: (-step, 0.0), Qt.Key.Key_Right: (step, 0.0),
            Qt.Key.Key_Up: (0.0, -step), Qt.Key.Key_Down: (0.0, step),
        }.get(event.key())
        if nudge:
            with self.canvas.controller.edit("Nudge Objects", structure=False):
                for s in self.canvas.selected_shapes():
                    translate_shape(s, nudge[0], nudge[1])
            return True
        return False

    def paint_overlay(self, painter: QPainter) -> None:
        accent = QColor(theme.current().accent)
        if self._mode == "marquee":
            r = QRectF(self.canvas.doc_to_widget(self._start_doc), self.canvas.doc_to_widget(self._marquee_end)).normalized()
            painter.setPen(QPen(accent, 1.2, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 35))
            painter.drawRect(r)
            return
        selected = self.canvas.selected_shapes()
        if not selected:
            return
        b = shapes_bounds(selected)
        if not b:
            return
        wr = self.canvas.doc_rect_to_widget(b)
        painter.setPen(QPen(accent, 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(wr)
        handles = self._handles_for(b)
        painter.drawLine(handles["tc"], handles["rot"])
        for name, pt in handles.items():
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(accent, 1.5))
            if name == "rot":
                painter.drawEllipse(pt, 4.5, 4.5)
            else:
                painter.drawRect(QRectF(pt.x() - 4, pt.y() - 4, 8, 8))


# ----------------------------------------------------------------------------
# Direct Node & Bezier Handle Editing Tool
# ----------------------------------------------------------------------------
class NodeEditTool(CanvasTool):
    id = "vec_node"
    name = "Direct Node Edit"
    icon_name = "direct_select"
    shortcut = "A"
    group = "vector"
    tooltip = "Edit path nodes & Bezier handles (A) — double-click segment to add node, Del to remove"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._active: tuple[PathShape, int, int] | None = None  # (shape, sp_idx, node_idx)
        self._drag_part: str | None = None  # "node" | "in" | "out"
        self._last_doc = QPointF()
        self._dirty = False

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def _editable_paths(self) -> list[PathShape]:
        return [s for s in self.canvas.selected_shapes() if isinstance(s, PathShape)]

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        wpos = event.position()

        # Check handles of currently active node first
        if self._active is not None:
            shape, sp_i, n_i = self._active
            if sp_i < len(shape.subpaths) and n_i < len(shape.subpaths[sp_i].nodes):
                node = shape.subpaths[sp_i].nodes[n_i]
                for part, hx, hy in (("in", node.in_x, node.in_y), ("out", node.out_x, node.out_y)):
                    wp = self.canvas.doc_to_widget(QPointF(hx, hy))
                    if math.hypot(wpos.x() - wp.x(), wpos.y() - wp.y()) <= 8.0:
                        self._drag_part = part
                        self._last_doc = doc_pt
                        return True

        # Check all nodes of selected PathShapes
        for shape in self._editable_paths():
            shape.bake_transform()
            for sp_i, sp in enumerate(shape.subpaths):
                for n_i, node in enumerate(sp.nodes):
                    wp = self.canvas.doc_to_widget(QPointF(node.x, node.y))
                    if math.hypot(wpos.x() - wp.x(), wpos.y() - wp.y()) <= 8.0:
                        self._active = (shape, sp_i, n_i)
                        self._drag_part = "node"
                        self._last_doc = doc_pt
                        self.canvas.update()
                        return True

        # Otherwise click to select a shape (auto-convert primitive to PathShape on double-click or selection)
        tol = max(4.0, 6.0 / max(self.canvas.zoom, 0.1))
        for lyr in reversed(self.canvas.doc.all_layers()):
            if isinstance(lyr, VectorLayer) and lyr.visible and not lyr.locked:
                for idx in range(len(lyr.shapes) - 1, -1, -1):
                    s = lyr.shapes[idx]
                    if s.visible and not s.locked and s.hit_test(doc_pt.x(), doc_pt.y(), tol):
                        if not isinstance(s, PathShape):
                            with self.canvas.controller.edit("Convert to Editable Path"):
                                ps = s.to_path_shape()
                                ps.id = s.id
                                lyr.shapes[idx] = ps
                                s = ps
                        self.canvas.set_selected_shapes([s.id])
                        self._active = None
                        self.canvas.update()
                        return True
        self._active = None
        self.canvas.update()
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._drag_part or not self._active:
            return False
        shape, sp_i, n_i = self._active
        node = shape.subpaths[sp_i].nodes[n_i]
        dx = doc_pt.x() - self._last_doc.x()
        dy = doc_pt.y() - self._last_doc.y()
        self._last_doc = doc_pt
        if self._drag_part == "node":
            node.move_by(dx, dy)
        elif self._drag_part == "in":
            node.in_x, node.in_y = doc_pt.x(), doc_pt.y()
            if node.kind in ("smooth", "symmetric"):
                vx, vy = node.x - node.in_x, node.y - node.in_y
                if node.kind == "symmetric":
                    node.out_x, node.out_y = node.x + vx, node.y + vy
                else:
                    olen = math.hypot(node.out_x - node.x, node.out_y - node.y)
                    ilen = max(1e-6, math.hypot(vx, vy))
                    node.out_x, node.out_y = node.x + vx / ilen * olen, node.y + vy / ilen * olen
        elif self._drag_part == "out":
            node.out_x, node.out_y = doc_pt.x(), doc_pt.y()
            if node.kind in ("smooth", "symmetric"):
                vx, vy = node.x - node.out_x, node.y - node.out_y
                if node.kind == "symmetric":
                    node.in_x, node.in_y = node.x + vx, node.y + vy
                else:
                    ilen = math.hypot(node.in_x - node.x, node.in_y - node.y)
                    olen = max(1e-6, math.hypot(vx, vy))
                    node.in_x, node.in_y = node.x + vx / olen * ilen, node.y + vy / olen * ilen
        self._dirty = True
        self.canvas.update()
        return True

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._drag_part and self._dirty and self.canvas.controller:
            self.canvas.controller.commit("Edit Path Node", structure=False)
        self._drag_part = None
        self._dirty = False
        return True

    def mouse_double_click(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        # Insert node on nearest segment of selected PathShape
        for shape in self._editable_paths():
            best = (1e9, -1, -1)
            for sp_i, sp in enumerate(shape.subpaths):
                n = len(sp.nodes)
                seg_count = n if sp.closed else n - 1
                for seg_i in range(seg_count):
                    a = sp.nodes[seg_i]
                    b = sp.nodes[(seg_i + 1) % n]
                    mx, my = (a.x + b.x) / 2, (a.y + b.y) / 2
                    d = math.hypot(doc_pt.x() - mx, doc_pt.y() - my)
                    if d < best[0]:
                        best = (d, sp_i, seg_i)
            if best[1] >= 0 and best[0] < 30.0 / max(self.canvas.zoom, 0.1):
                from lasercraft.vector.ops import insert_node_on_segment

                with self.canvas.controller.edit("Insert Path Node", structure=False):
                    idx = insert_node_on_segment(shape, best[1], best[2], 0.5)
                    self._active = (shape, best[1], idx)
                self.canvas.update()
                return True
        return False

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self._active and self.canvas.controller:
            from lasercraft.vector.ops import delete_node

            shape, sp_i, n_i = self._active
            with self.canvas.controller.edit("Delete Path Node", structure=False):
                delete_node(shape, sp_i, n_i)
            self._active = None
            self.canvas.update()
            return True
        return False

    def _convert_active(self, kind: str) -> None:
        if not self._active or not self.canvas.controller:
            return
        from lasercraft.vector.ops import convert_node_kind

        shape, sp_i, n_i = self._active
        with self.canvas.controller.edit(f"Convert Node ({kind})", structure=False):
            convert_node_kind(shape, sp_i, n_i, kind)
        self.canvas.update()

    def _split_active(self) -> None:
        if not self._active or not self.canvas.controller:
            return
        from lasercraft.vector.ops import split_subpath_at_node

        shape, sp_i, n_i = self._active
        with self.canvas.controller.edit("Split Path", structure=False):
            split_subpath_at_node(shape, sp_i, n_i)
        self._active = None
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        accent = QColor(pal.accent)
        sec = QColor(pal.accent_secondary)
        for shape in self._editable_paths():
            for sp_i, sp in enumerate(shape.subpaths):
                for n_i, node in enumerate(sp.nodes):
                    wp = self.canvas.doc_to_widget(QPointF(node.x, node.y))
                    is_act = self._active == (shape, sp_i, n_i)
                    if is_act or node.has_in or node.has_out:
                        painter.setPen(QPen(QColor(pal.text_dim), 1.0))
                        for hx, hy in ((node.in_x, node.in_y), (node.out_x, node.out_y)):
                            hp = self.canvas.doc_to_widget(QPointF(hx, hy))
                            if math.hypot(hp.x() - wp.x(), hp.y() - wp.y()) > 1.5:
                                painter.drawLine(wp, hp)
                                painter.setBrush(sec)
                                painter.drawEllipse(hp, 3.6, 3.6)
                    painter.setPen(QPen(accent, 1.5))
                    painter.setBrush(accent if is_act else QColor("#FFFFFF"))
                    if node.kind == "corner":
                        painter.drawRect(QRectF(wp.x() - 4, wp.y() - 4, 8, 8))
                    else:
                        painter.drawEllipse(wp, 4.4, 4.4)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        for lbl, k in (("Corner", "corner"), ("Smooth", "smooth"), ("Symmetric", "symmetric")):
            b = QPushButton(lbl)
            b.clicked.connect(lambda _=False, kind=k: self._convert_active(kind))
            lay.addWidget(b)
        b_sp = QPushButton("Split Path")
        b_sp.clicked.connect(self._split_active)
        lay.addWidget(b_sp)
        lay.addStretch(1)
        return w


# ----------------------------------------------------------------------------
# Shared base for Vector Creation Tools (Pen, Freehand, Shapes, Text)
# ----------------------------------------------------------------------------
class _VectorCreateTool(CanvasTool):
    group = "vector"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color: str | None = "#3d8bfd"
        self.stroke_color: str | None = "#000000"
        self.stroke_width: float = 2.0

    def _make_style(self) -> Style:
        return Style(fill=self.fill_color, stroke=self.stroke_color, stroke_width=self.stroke_width)

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addWidget(QLabel("Fill:"))
        cf = ColorButton(self.fill_color, allow_none=True)
        cf.colorChanged.connect(lambda c: setattr(self, "fill_color", c))
        lay.addWidget(cf)
        lay.addWidget(QLabel("Stroke:"))
        cs = ColorButton(self.stroke_color, allow_none=True)
        cs.colorChanged.connect(lambda c: setattr(self, "stroke_color", c))
        lay.addWidget(cs)
        lay.addWidget(QLabel("Width:"))
        sw = QDoubleSpinBox()
        sw.setRange(0.0, 100.0)
        sw.setValue(self.stroke_width)
        sw.setSuffix(" px")
        sw.valueChanged.connect(lambda v: setattr(self, "stroke_width", v))
        lay.addWidget(sw)
        lay.addStretch(1)
        return w


class PenTool(_VectorCreateTool):
    id = "vec_pen"
    name = "Pen (Bézier)"
    icon_name = "pen"
    shortcut = "P"
    tooltip = "Draw Bézier curves (P) — click for corner, drag for curve, click start to close, right-click/Enter to finish"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color = None
        self.stroke_color = "#000000"
        self._nodes: list[Node] = []
        self._dragging = False
        self._hover: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        if len(self._nodes) >= 2:
            self._commit(closed=False)
        self._nodes.clear()

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.RightButton and len(self._nodes) >= 2:
            self._commit(closed=False)
            return True
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        pt = self.canvas.snap_point(doc_pt)
        if len(self._nodes) >= 3:
            w0 = self.canvas.doc_to_widget(QPointF(self._nodes[0].x, self._nodes[0].y))
            if math.hypot(event.position().x() - w0.x(), event.position().y() - w0.y()) <= 10.0:
                self._commit(closed=True)
                return True
        self._nodes.append(Node(pt.x(), pt.y()))
        self._dragging = True
        self.canvas.update()
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._hover = doc_pt
        if self._dragging and self._nodes:
            n = self._nodes[-1]
            n.out_x, n.out_y = doc_pt.x(), doc_pt.y()
            n.in_x, n.in_y = 2 * n.x - doc_pt.x(), 2 * n.y - doc_pt.y()
            n.kind = "symmetric"
        if self._nodes:
            self.canvas.update()
        return self._dragging

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._dragging = False
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._nodes) >= 2:
            self._commit(closed=False)
            return True
        if event.key() == Qt.Key.Key_Escape:
            self._nodes.clear()
            self.canvas.update()
            return True
        return False

    def _commit(self, closed: bool) -> None:
        if not self.canvas.controller or len(self._nodes) < 2:
            self._nodes.clear()
            return
        with self.canvas.controller.edit("Draw Path"):
            lyr = _ensure_vector_layer(self.canvas)
            if lyr:
                shape = PathShape(style=self._make_style(), subpaths=[SubPath(list(self._nodes), closed)], name="Path")
                lyr.shapes.append(shape)
                self.canvas.set_selected_shapes([shape.id])
        self._nodes.clear()
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._nodes:
            return
        accent = QColor(theme.current().accent)
        path = QPainterPath()
        p0 = self.canvas.doc_to_widget(QPointF(self._nodes[0].x, self._nodes[0].y))
        path.moveTo(p0)
        for i in range(len(self._nodes) - 1):
            a, b = self._nodes[i], self._nodes[i + 1]
            pa = self.canvas.doc_to_widget(QPointF(a.out_x, a.out_y))
            pb = self.canvas.doc_to_widget(QPointF(b.in_x, b.in_y))
            pe = self.canvas.doc_to_widget(QPointF(b.x, b.y))
            path.cubicTo(pa, pb, pe)
        if self._hover is not None:
            path.lineTo(self.canvas.doc_to_widget(self._hover))
        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        for n in self._nodes:
            wp = self.canvas.doc_to_widget(QPointF(n.x, n.y))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawRect(QRectF(wp.x() - 3.5, wp.y() - 3.5, 7, 7))


class FreehandTool(_VectorCreateTool):
    id = "vec_freehand"
    name = "Freehand Draw"
    icon_name = "freehand"
    shortcut = "F"
    tooltip = "Draw freehand vector paths with automatic curve smoothing (F)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color = None
        self.stroke_color = "#000000"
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
        if len(self._pts) >= 2 and self.canvas.controller:
            from lasercraft.vector.ops import simplify_path

            closed = len(self._pts) > 5 and math.hypot(self._pts[0][0] - self._pts[-1][0], self._pts[0][1] - self._pts[-1][1]) < 12.0
            sp = SubPath([Node(x, y) for x, y in self._pts], closed=closed)
            shape = simplify_path(PathShape(style=self._make_style(), subpaths=[sp], name="Freehand"), tolerance=1.5)
            with self.canvas.controller.edit("Freehand Draw"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    lyr.shapes.append(shape)
                    self.canvas.set_selected_shapes([shape.id])
        self._pts = []
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if len(self._pts) >= 2:
            painter.setPen(QPen(QColor(theme.current().accent), max(1.5, self.stroke_width * self.canvas.zoom)))
            painter.drawPolyline(QPolygonF([self.canvas.doc_to_widget(QPointF(x, y)) for x, y in self._pts]))


class _DragShapeTool(_VectorCreateTool):
    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self._start: QPointF | None = None
        self._end: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        raise NotImplementedError

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = self.canvas.snap_point(doc_pt)
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is not None:
            self._end = self.canvas.snap_point(doc_pt)
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is None or not self.canvas.controller:
            return False
        s, e = self._start, self.canvas.snap_point(doc_pt)
        self._start = self._end = None
        if math.hypot(e.x() - s.x(), e.y() - s.y()) >= 3.0:
            shape = self._build_shape(s, e, bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            with self.canvas.controller.edit(f"Add {shape.label}"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    lyr.shapes.append(shape)
                    self.canvas.set_selected_shapes([shape.id])
        self.canvas.update()
        return True

    def paint_overlay(self, painter: QPainter) -> None:
        if self._start is not None and self._end is not None:
            shape = self._build_shape(self._start, self._end, False)
            path = shape.path()
            painter.save()
            painter.setPen(QPen(QColor(theme.current().accent), 1.6, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            wpath = QPainterPath()
            for i in range(path.elementCount()):
                el = path.elementAt(i)
                wp = self.canvas.doc_to_widget(QPointF(el.x, el.y))
                if el.isMoveTo():
                    wpath.moveTo(wp)
                else:
                    wpath.lineTo(wp)
            painter.drawPath(wpath)
            painter.restore()


class LineTool(_DragShapeTool):
    id = "vec_line"
    name = "Line"
    icon_name = "line"
    tooltip = "Draw a straight vector line"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color = None
        self.stroke_color = "#000000"

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        return LineShape(style=self._make_style(), x1=p0.x(), y1=p0.y(), x2=p1.x(), y2=p1.y(), name="Line")


class RectTool(_DragShapeTool):
    id = "vec_rect"
    name = "Rectangle"
    icon_name = "rect"
    shortcut = "R"
    tooltip = "Draw a rectangle or rounded rectangle (R, Shift=Square)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.corner_radius: float = 0.0

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        r = QRectF(p0, p1).normalized()
        if shift:
            s = max(r.width(), r.height())
            r.setWidth(s)
            r.setHeight(s)
        return RectShape(style=self._make_style(), x=r.x(), y=r.y(), w=r.width(), h=r.height(),
                         rx=self.corner_radius, ry=self.corner_radius, name="Rectangle")

    def build_options_widget(self) -> QWidget:
        w = super().build_options_widget()
        lay = w.layout()
        lay.insertWidget(lay.count() - 1, QLabel("Radius:"))
        sp = QDoubleSpinBox()
        sp.setRange(0.0, 200.0)
        sp.setValue(self.corner_radius)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "corner_radius", v))
        lay.insertWidget(lay.count() - 1, sp)
        return w


class EllipseTool(_DragShapeTool):
    id = "vec_ellipse"
    name = "Circle / Ellipse"
    icon_name = "ellipse"
    shortcut = "O"
    tooltip = "Draw an ellipse or circle (O, Shift=Circle)"

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        r = QRectF(p0, p1).normalized()
        rx, ry = r.width() / 2.0, r.height() / 2.0
        if shift:
            rx = ry = max(rx, ry)
        return EllipseShape(style=self._make_style(), cx=r.center().x(), cy=r.center().y(), rx=rx, ry=ry, name="Ellipse")


class PolygonTool(_DragShapeTool):
    id = "vec_polygon"
    name = "Polygon"
    icon_name = "polygon"
    tooltip = "Draw a regular polygon"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.sides: int = 6

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        rad = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
        return PolygonShape(style=self._make_style(), cx=p0.x(), cy=p0.y(), radius=rad, sides=self.sides, name=f"{self.sides}-gon")

    def build_options_widget(self) -> QWidget:
        w = super().build_options_widget()
        lay = w.layout()
        lay.insertWidget(lay.count() - 1, QLabel("Sides:"))
        sp = QSpinBox()
        sp.setRange(3, 32)
        sp.setValue(self.sides)
        sp.valueChanged.connect(lambda v: setattr(self, "sides", v))
        lay.insertWidget(lay.count() - 1, sp)
        return w


class StarTool(_DragShapeTool):
    id = "vec_star"
    name = "Star"
    icon_name = "star"
    tooltip = "Draw a star shape"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.points_count: int = 5
        self.inner_ratio: float = 0.45

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        rad = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
        return StarShape(style=self._make_style(), cx=p0.x(), cy=p0.y(), outer=rad,
                         inner=rad * self.inner_ratio, points_count=self.points_count, name="Star")

    def build_options_widget(self) -> QWidget:
        w = super().build_options_widget()
        lay = w.layout()
        lay.insertWidget(lay.count() - 1, QLabel("Points:"))
        sp = QSpinBox()
        sp.setRange(3, 24)
        sp.setValue(self.points_count)
        sp.valueChanged.connect(lambda v: setattr(self, "points_count", v))
        lay.insertWidget(lay.count() - 1, sp)
        return w


class TextTool(_VectorCreateTool):
    id = "vec_text"
    name = "Text"
    icon_name = "text"
    shortcut = "T"
    tooltip = "Click on the canvas to add editable vector text (T)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color = "#000000"
        self.stroke_color = None
        self.font_size: float = 48.0

    def cursor(self):
        return Qt.CursorShape.IBeamCursor

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.controller:
            return False
        text, ok = QInputDialog.getText(self.canvas, "Add Vector Text", "Text:", text="LaserCraft")
        if ok and text:
            with self.canvas.controller.edit("Add Text"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    shape = TextShape(style=self._make_style(), x=doc_pt.x(), y=doc_pt.y(),
                                      text=text, font_size=self.font_size, name=text[:20])
                    lyr.shapes.append(shape)
                    self.canvas.set_selected_shapes([shape.id])
            self.canvas.update()
        return True

    def build_options_widget(self) -> QWidget:
        w = super().build_options_widget()
        lay = w.layout()
        lay.insertWidget(lay.count() - 1, QLabel("Font Size:"))
        sp = QDoubleSpinBox()
        sp.setRange(6.0, 400.0)
        sp.setValue(self.font_size)
        sp.setSuffix(" px")
        sp.valueChanged.connect(lambda v: setattr(self, "font_size", v))
        lay.insertWidget(lay.count() - 1, sp)
        return w
