"""Interactive vector studio tools: Select/Transform, Direct Node Edit, Pen (Bezier),
Freehand, Line, Rectangle, Rounded Rectangle, Ellipse, Polygon, Star, and Text.
"""

from __future__ import annotations

import copy
import math

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PyQt6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QInputDialog, QLabel, QPushButton, QSpinBox, QWidget

from lasercraft.core.document import VectorLayer
from lasercraft.ui import theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.widgets.common import ColorButton
from lasercraft.vector.model import (
    EllipseShape,
    GroupShape,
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
    is_identity,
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
    if lyr and doc.is_effectively_visible(lyr) and not doc.is_effectively_locked(lyr):
        return lyr
    for candidate in reversed(doc.visible_vector_layers(unlocked_only=True)):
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
        self._marquee_additive: bool = False
        self._marquee_base_ids: list[str] = []
        self._orig_transforms: dict[str, tuple] = {}
        self._orig_bounds: QRectF | None = None

    def cursor(self):
        return Qt.CursorShape.ArrowCursor

    def _cancel_drag(self) -> None:
        if self._mode in ("move", "scale", "rotate") and self._orig_transforms:
            for s in self.canvas.selected_shapes():
                if s.id in self._orig_transforms:
                    s.transform = self._orig_transforms[s.id]
        self._mode = None
        self._orig_transforms.clear()
        self._orig_bounds = None
        self._marquee_additive = False
        self._marquee_base_ids = []
        self.canvas.update()

    def deactivate(self) -> None:
        if self._mode is not None:
            self._cancel_drag()

    def _hit_shape(self, doc_pt: QPointF) -> tuple[VectorLayer, Shape] | None:
        if not self.canvas.doc:
            return None
        tol = max(4.0, 6.0 / max(self.canvas.zoom, 0.1))
        for lyr in reversed(self.canvas.doc.visible_vector_layers(unlocked_only=True)):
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
        selected = [s for s in self.canvas.selected_shapes() if not s.locked]
        if selected:
            b = shapes_bounds(selected)
            if b is not None and not b.isNull():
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
                    self.canvas.set_selected_shapes(ids)
                    return True
                ids.append(shape.id)
                self.canvas.set_selected_shapes(ids)
            elif shape.id not in self.canvas.selected_shape_ids:
                self.canvas.set_selected_shapes([shape.id])
            movable = [s for s in self.canvas.selected_shapes() if not s.locked]
            if not movable:
                return True
            self._mode = "move"
            self._start_doc = self._last_doc = doc_pt
            self._orig_bounds = shapes_bounds(movable)
            self._orig_transforms = {s.id: s.transform for s in movable}
            return True

        self._marquee_additive = shift
        self._marquee_base_ids = list(self.canvas.selected_shape_ids) if shift else []
        if not shift:
            self.canvas.set_selected_shapes([])
        self._mode = "marquee"
        self._start_doc = self._marquee_end = doc_pt
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if not self._mode:
            return False
        selected = [s for s in self.canvas.selected_shapes() if s.id in self._orig_transforms]
        if self._mode == "move":
            dx = doc_pt.x() - self._start_doc.x()
            dy = doc_pt.y() - self._start_doc.y()
            excl = set(self.canvas.selected_shape_ids)
            if self._orig_bounds is not None and not self._orig_bounds.isNull():
                b = self._orig_bounds
                # Snap moved left/center/right and top/center/bottom edges
                best_sx, best_sy = dx, dy
                best_ex = best_ey = float("inf")
                for ref_x in (b.left(), b.center().x(), b.right()):
                    cand = ref_x + dx
                    sn = self.canvas.snap_point(QPointF(cand, b.center().y() + dy), exclude_ids=excl).x()
                    err = abs(sn - cand)
                    if err > 0 and err < best_ex:
                        best_ex = err
                        best_sx = sn - ref_x
                for ref_y in (b.top(), b.center().y(), b.bottom()):
                    cand = ref_y + dy
                    sn = self.canvas.snap_point(QPointF(b.center().x() + dx, cand), exclude_ids=excl).y()
                    err = abs(sn - cand)
                    if err > 0 and err < best_ey:
                        best_ey = err
                        best_sy = sn - ref_y
                dx, dy = best_sx, best_sy
            else:
                snapped = self.canvas.snap_point(doc_pt, exclude_ids=excl)
                dx = snapped.x() - self._start_doc.x()
                dy = snapped.y() - self._start_doc.y()
            for s in selected:
                s.transform = self._orig_transforms[s.id]
                translate_shape(s, dx, dy)
            self.canvas.update()
            return True
        if self._mode == "rotate" and self._orig_bounds is not None:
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
        if self._mode == "scale" and self._orig_bounds is not None:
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
            dx0 = self._start_doc.x() - cx
            dy0 = self._start_doc.y() - cy
            if abs(dx0) < 1.0:
                dx0 = math.copysign(1.0, dx0) if dx0 != 0.0 else 1.0
            if abs(dy0) < 1.0:
                dy0 = math.copysign(1.0, dy0) if dy0 != 0.0 else 1.0
            sx = 1.0 if self._handle in ("tc", "bc") else (doc_pt.x() - cx) / dx0
            sy = 1.0 if self._handle in ("lc", "rc") else (doc_pt.y() - cy) / dy0
            if abs(sx) < 0.05:
                sx = math.copysign(0.05, sx)
            if abs(sy) < 0.05:
                sy = math.copysign(0.05, sy)
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self._handle in ("tl", "tr", "bl", "br"):
                mag = max(abs(sx), abs(sy))
                sx = math.copysign(mag, sx)
                sy = math.copysign(mag, sy)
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
            ids = list(self._marquee_base_ids) if self._marquee_additive else []
            for lyr in self.canvas.doc.visible_vector_layers(unlocked_only=True):
                for s in lyr.shapes:
                    b = s.bounds()
                    if s.visible and not s.locked and not b.isNull() and rect.intersects(b):
                        if s.id not in ids:
                            ids.append(s.id)
            self.canvas.set_selected_shapes(ids)
        elif mode in ("move", "scale", "rotate") and self.canvas.controller:
            changed = any(
                s.id in self._orig_transforms and s.transform != self._orig_transforms[s.id]
                for s in self.canvas.selected_shapes()
            )
            if changed:
                self.canvas.controller.commit(f"{mode.title()} Object", structure=False)
        self._orig_transforms.clear()
        self._orig_bounds = None
        self._marquee_additive = False
        self._marquee_base_ids = []
        self.canvas.update()
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._mode is not None:
            self._cancel_drag()
            return True
        if not self.canvas.controller or not self.canvas.selected_shape_ids:
            return False
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            want = set(self.canvas.selected_shape_ids)
            with self.canvas.controller.edit("Delete Vector Objects"):
                for lyr in self.canvas.doc.all_layers():
                    if isinstance(lyr, VectorLayer) and not self.canvas.doc.is_effectively_locked(lyr):
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want or s.locked]
            self.canvas.set_selected_shapes([])
            return True
        step = 10.0 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 1.0
        nudge = {
            Qt.Key.Key_Left: (-step, 0.0), Qt.Key.Key_Right: (step, 0.0),
            Qt.Key.Key_Up: (0.0, -step), Qt.Key.Key_Down: (0.0, step),
        }.get(event.key())
        if nudge:
            movable = []
            want = set(self.canvas.selected_shape_ids)
            for lyr in self.canvas.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.canvas.doc.is_effectively_locked(lyr):
                    for s in lyr.shapes:
                        if s.id in want and not s.locked:
                            movable.append(s)
            if movable:
                with self.canvas.controller.edit("Nudge Objects", structure=False):
                    for s in movable:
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
        if b is None or b.isNull():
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
        self._active: tuple[str, int, int] | None = None  # (shape_id, sp_idx, node_idx)
        self._drag_part: str | None = None  # "node" | "in" | "out"
        self._last_doc = QPointF()
        self._dirty = False
        self._drag_backup: tuple[str, tuple, list[SubPath]] | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def _editable_paths(self) -> list[PathShape]:
        return [s for s in self.canvas.selected_shapes() if isinstance(s, PathShape) and not s.locked]

    def _resolve_active(self) -> tuple[PathShape, int, int] | None:
        if self._active is None:
            return None
        sid, sp_i, n_i = self._active
        for sh in self._editable_paths():
            if sh.id == sid:
                if 0 <= sp_i < len(sh.subpaths) and 0 <= n_i < len(sh.subpaths[sp_i].nodes):
                    return sh, sp_i, n_i
                return None
        return None

    def _cancel_drag(self) -> None:
        if self._drag_backup is not None:
            sid, orig_tf, orig_sps = self._drag_backup
            for sh in self._editable_paths():
                if sh.id == sid:
                    sh.transform = orig_tf
                    sh.subpaths = orig_sps
                    break
        self._drag_part = None
        self._dirty = False
        self._drag_backup = None
        self.canvas.update()

    def deactivate(self) -> None:
        if self._drag_part is not None:
            self._cancel_drag()

    def _begin_drag(self, shape: PathShape, sp_i: int, n_i: int, part: str, doc_pt: QPointF) -> None:
        self._drag_backup = (shape.id, shape.transform, copy.deepcopy(shape.subpaths))
        if not is_identity(shape.transform):
            shape.bake_transform()
        self._active = (shape.id, sp_i, n_i)
        self._drag_part = part
        self._last_doc = doc_pt
        self._dirty = False

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.doc:
            return False
        wpos = event.position()

        # Check handles of currently active node first (mapped through shape transform)
        resolved = self._resolve_active()
        if resolved is not None:
            shape, sp_i, n_i = resolved
            node = shape.subpaths[sp_i].nodes[n_i]
            tf = shape.qtransform()
            for part, hx, hy in (("in", node.in_x, node.in_y), ("out", node.out_x, node.out_y)):
                dp = tf.map(QPointF(hx, hy))
                wp = self.canvas.doc_to_widget(dp)
                if math.hypot(wpos.x() - wp.x(), wpos.y() - wp.y()) <= 8.0:
                    self._begin_drag(shape, sp_i, n_i, part, doc_pt)
                    return True

        # Check all nodes of selected PathShapes (without mutating transforms on read)
        for shape in self._editable_paths():
            tf = shape.qtransform()
            for sp_i, sp in enumerate(shape.subpaths):
                for n_i, node in enumerate(sp.nodes):
                    wp = self.canvas.doc_to_widget(tf.map(QPointF(node.x, node.y)))
                    if math.hypot(wpos.x() - wp.x(), wpos.y() - wp.y()) <= 8.0:
                        self._begin_drag(shape, sp_i, n_i, "node", doc_pt)
                        self.canvas.update()
                        return True

        # Otherwise click to select a shape (auto-convert primitive to PathShape)
        tol = max(4.0, 6.0 / max(self.canvas.zoom, 0.1))
        for lyr in reversed(self.canvas.doc.visible_vector_layers(unlocked_only=True)):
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
        if not self._drag_part:
            return False
        resolved = self._resolve_active()
        if resolved is None:
            self._drag_part = None
            return False
        shape, sp_i, n_i = resolved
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
                    ilen = math.hypot(vx, vy)
                    if ilen > 1e-6:
                        olen = math.hypot(node.out_x - node.x, node.out_y - node.y)
                        node.out_x, node.out_y = node.x + vx / ilen * olen, node.y + vy / ilen * olen
        elif self._drag_part == "out":
            node.out_x, node.out_y = doc_pt.x(), doc_pt.y()
            if node.kind in ("smooth", "symmetric"):
                vx, vy = node.x - node.out_x, node.y - node.out_y
                if node.kind == "symmetric":
                    node.in_x, node.in_y = node.x + vx, node.y + vy
                else:
                    olen = math.hypot(vx, vy)
                    if olen > 1e-6:
                        ilen = math.hypot(node.in_x - node.x, node.in_y - node.y)
                        node.in_x, node.in_y = node.x + vx / olen * ilen, node.y + vy / olen * ilen
        self._dirty = True
        self.canvas.update()
        return True

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._drag_part:
            if self._dirty and self.canvas.controller:
                self.canvas.controller.commit("Edit Path Node", structure=False)
            elif self._drag_backup is not None:
                # Restore unbaked transform if user just clicked without dragging
                sid, orig_tf, orig_sps = self._drag_backup
                for sh in self._editable_paths():
                    if sh.id == sid:
                        sh.transform = orig_tf
                        sh.subpaths = orig_sps
                        break
        self._drag_part = None
        self._dirty = False
        self._drag_backup = None
        return True

    def mouse_double_click(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        # Insert node on nearest point along any segment (sampling cubics accurately)
        for shape in self._editable_paths():
            tf = shape.qtransform()
            best = (1e9, -1, -1, 0.5)
            for sp_i, sp in enumerate(shape.subpaths):
                n = len(sp.nodes)
                seg_count = n if sp.closed else n - 1
                for seg_i in range(seg_count):
                    a = sp.nodes[seg_i]
                    b = sp.nodes[(seg_i + 1) % n]
                    p0 = tf.map(QPointF(a.x, a.y))
                    p3 = tf.map(QPointF(b.x, b.y))
                    if a.has_out or b.has_in:
                        p1 = tf.map(QPointF(a.out_x, a.out_y))
                        p2 = tf.map(QPointF(b.in_x, b.in_y))
                        steps = 16
                        for k in range(1, steps):
                            t = k / steps
                            u = 1.0 - t
                            qx = u * u * u * p0.x() + 3 * u * u * t * p1.x() + 3 * u * t * t * p2.x() + t * t * t * p3.x()
                            qy = u * u * u * p0.y() + 3 * u * u * t * p1.y() + 3 * u * t * t * p2.y() + t * t * t * p3.y()
                            d = math.hypot(doc_pt.x() - qx, doc_pt.y() - qy)
                            if d < best[0]:
                                best = (d, sp_i, seg_i, t)
                    else:
                        dx, dy = p3.x() - p0.x(), p3.y() - p0.y()
                        l2 = dx * dx + dy * dy
                        t = max(0.05, min(0.95, ((doc_pt.x() - p0.x()) * dx + (doc_pt.y() - p0.y()) * dy) / l2)) if l2 > 1e-6 else 0.5
                        qx, qy = p0.x() + t * dx, p0.y() + t * dy
                        d = math.hypot(doc_pt.x() - qx, doc_pt.y() - qy)
                        if d < best[0]:
                            best = (d, sp_i, seg_i, t)
            if best[1] >= 0 and best[0] < 24.0 / max(self.canvas.zoom, 0.1):
                from lasercraft.vector.ops import insert_node_on_segment

                with self.canvas.controller.edit("Insert Path Node", structure=False):
                    idx = insert_node_on_segment(shape, best[1], best[2], best[3])
                    self._active = (shape.id, best[1], idx)
                self.canvas.update()
                return True
        return False

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape:
            if self._drag_part is not None:
                self._cancel_drag()
                return True
            if self._active is not None:
                self._active = None
                self.canvas.update()
                return True
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.canvas.controller:
            resolved = self._resolve_active()
            if resolved is not None:
                from lasercraft.vector.ops import delete_node

                shape, sp_i, n_i = resolved
                with self.canvas.controller.edit("Delete Path Node", structure=False):
                    delete_node(shape, sp_i, n_i)
                self._active = None
                self.canvas.update()
                return True
        return False

    def _convert_active(self, kind: str) -> None:
        resolved = self._resolve_active()
        if resolved is None or not self.canvas.controller:
            return
        from lasercraft.vector.ops import convert_node_kind

        shape, sp_i, n_i = resolved
        with self.canvas.controller.edit(f"Convert Node ({kind})", structure=False):
            convert_node_kind(shape, sp_i, n_i, kind)
        self.canvas.update()

    def _split_active(self) -> None:
        resolved = self._resolve_active()
        if resolved is None or not self.canvas.controller:
            return
        from lasercraft.vector.ops import split_subpath_at_node

        shape, sp_i, n_i = resolved
        with self.canvas.controller.edit("Split Path", structure=False):
            split_subpath_at_node(shape, sp_i, n_i)
        self._active = None
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        accent = QColor(pal.accent)
        sec = QColor(pal.accent_secondary)
        for shape in self._editable_paths():
            tf = shape.qtransform()
            for sp_i, sp in enumerate(shape.subpaths):
                for n_i, node in enumerate(sp.nodes):
                    wp = self.canvas.doc_to_widget(tf.map(QPointF(node.x, node.y)))
                    is_act = self._active == (shape.id, sp_i, n_i)
                    if is_act or node.has_in or node.has_out:
                        painter.setPen(QPen(QColor(pal.text_dim), 1.0))
                        for hx, hy in ((node.in_x, node.in_y), (node.out_x, node.out_y)):
                            hp = self.canvas.doc_to_widget(tf.map(QPointF(hx, hy)))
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
        self._drag_started = False
        self._press_widget = QPointF()
        self._hover: QPointF | None = None

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def handles_right_click(self) -> bool:
        return bool(self._nodes)

    def deactivate(self) -> None:
        if len(self._nodes) >= 2:
            self._commit(closed=False)
        self._nodes.clear()
        self._dragging = False
        self._drag_started = False
        self._hover = None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.RightButton and self._nodes:
            if len(self._nodes) >= 2:
                self._commit(closed=False)
            else:
                self._nodes.clear()
                self.canvas.update()
            return True
        if event.button() != Qt.MouseButton.LeftButton:
            return False
        pt = self.canvas.snap_point(doc_pt)
        can_close = len(self._nodes) >= 3 or (
            len(self._nodes) == 2 and any(n.has_in or n.has_out for n in self._nodes)
        )
        if can_close:
            w0 = self.canvas.doc_to_widget(QPointF(self._nodes[0].x, self._nodes[0].y))
            if math.hypot(event.position().x() - w0.x(), event.position().y() - w0.y()) <= 10.0:
                self._commit(closed=True)
                return True
        self._nodes.append(Node(pt.x(), pt.y()))
        self._dragging = True
        self._drag_started = False
        self._press_widget = event.position()
        self.canvas.update()
        return True

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._hover = doc_pt
        if self._dragging and self._nodes:
            if not self._drag_started:
                if math.hypot(event.position().x() - self._press_widget.x(), event.position().y() - self._press_widget.y()) >= 4.0:
                    self._drag_started = True
            if self._drag_started:
                n = self._nodes[-1]
                n.out_x, n.out_y = doc_pt.x(), doc_pt.y()
                n.in_x, n.in_y = 2 * n.x - doc_pt.x(), 2 * n.y - doc_pt.y()
                n.kind = "symmetric"
        if self._nodes:
            self.canvas.update()
        return self._dragging

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        self._dragging = False
        self._drag_started = False
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and len(self._nodes) >= 2:
            self._commit(closed=False)
            return True
        if event.key() == Qt.Key.Key_Backspace and self._nodes:
            self._nodes.pop()
            self._dragging = False
            self._drag_started = False
            self.canvas.update()
            return True
        if event.key() == Qt.Key.Key_Escape and self._nodes:
            self._nodes.clear()
            self._dragging = False
            self._drag_started = False
            self._hover = None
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
        self._dragging = False
        self._drag_started = False
        self.canvas.update()

    def paint_overlay(self, painter: QPainter) -> None:
        if not self._nodes:
            return
        pal = theme.current()
        accent = QColor(pal.accent)
        sec = QColor(pal.accent_secondary)
        path = QPainterPath()
        p0 = self.canvas.doc_to_widget(QPointF(self._nodes[0].x, self._nodes[0].y))
        path.moveTo(p0)
        for i in range(len(self._nodes) - 1):
            a, b = self._nodes[i], self._nodes[i + 1]
            pa = self.canvas.doc_to_widget(QPointF(a.out_x, a.out_y))
            pb = self.canvas.doc_to_widget(QPointF(b.in_x, b.in_y))
            pe = self.canvas.doc_to_widget(QPointF(b.x, b.y))
            path.cubicTo(pa, pb, pe)
        if self._hover is not None and not self._dragging:
            last = self._nodes[-1]
            wh = self.canvas.doc_to_widget(self._hover)
            if last.has_out:
                pa = self.canvas.doc_to_widget(QPointF(last.out_x, last.out_y))
                path.cubicTo(pa, wh, wh)
            else:
                path.lineTo(wh)
        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        # Draw handle arms for the active last node
        last = self._nodes[-1]
        if last.has_in or last.has_out:
            wl = self.canvas.doc_to_widget(QPointF(last.x, last.y))
            painter.setPen(QPen(QColor(pal.text_dim), 1.0))
            for hx, hy in ((last.in_x, last.in_y), (last.out_x, last.out_y)):
                hp = self.canvas.doc_to_widget(QPointF(hx, hy))
                if math.hypot(hp.x() - wl.x(), hp.y() - wl.y()) > 1.5:
                    painter.drawLine(wl, hp)
                    painter.setBrush(sec)
                    painter.drawEllipse(hp, 3.5, 3.5)

        painter.setPen(QPen(accent, 1.5))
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
            shape = simplify_path(
                PathShape(style=self._make_style(), subpaths=[sp], name="Freehand"),
                tolerance=1.5,
                fit_curves=True,
                force_fit=True,
            )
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
        self._shift: bool = False

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def deactivate(self) -> None:
        self._start = self._end = None
        self._shift = False

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        raise NotImplementedError

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = self._end = self.canvas.snap_point(doc_pt)
            self._shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            return True
        return False

    def mouse_move(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is not None:
            self._end = self.canvas.snap_point(doc_pt)
            self._shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self.canvas.update()
            return True
        return False

    def mouse_release(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if self._start is None or not self.canvas.controller:
            return False
        s, e = self._start, self.canvas.snap_point(doc_pt)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        self._start = self._end = None
        self._shift = False
        if math.hypot(e.x() - s.x(), e.y() - s.y()) >= 3.0:
            shape = self._build_shape(s, e, shift)
            with self.canvas.controller.edit(f"Add {shape.label}"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    lyr.shapes.append(shape)
                    self.canvas.set_selected_shapes([shape.id])
        self.canvas.update()
        return True

    def key_press(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Escape and self._start is not None:
            self._start = self._end = None
            self._shift = False
            self.canvas.update()
            return True
        if event.key() == Qt.Key.Key_Shift and self._start is not None:
            self._shift = True
            self.canvas.update()
            return True
        return False

    def key_release(self, event: QKeyEvent) -> bool:
        if event.key() == Qt.Key.Key_Shift and self._start is not None:
            self._shift = False
            self.canvas.update()
            return True
        return False

    def paint_overlay(self, painter: QPainter) -> None:
        if self._start is not None and self._end is not None:
            shape = self._build_shape(self._start, self._end, self._shift)
            path = shape.path()
            r = self.canvas.ruler_offset
            tr = QTransform()
            tr.translate(self.canvas._pan.x() + r, self.canvas._pan.y() + r)
            tr.scale(self.canvas._zoom, self.canvas._zoom)
            wpath = tr.map(path)
            painter.save()
            painter.setPen(QPen(QColor(theme.current().accent), 1.6, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(wpath)
            painter.restore()


class LineTool(_DragShapeTool):
    id = "vec_line"
    name = "Line"
    icon_name = "line"
    tooltip = "Draw a straight vector line (Shift=45° snap)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.fill_color = None
        self.stroke_color = "#000000"

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        x2, y2 = p1.x(), p1.y()
        if shift:
            dx, dy = x2 - p0.x(), y2 - p0.y()
            dist = math.hypot(dx, dy)
            ang = round(math.atan2(dy, dx) / (math.pi / 4.0)) * (math.pi / 4.0)
            x2 = p0.x() + dist * math.cos(ang)
            y2 = p0.y() + dist * math.sin(ang)
        return LineShape(style=self._make_style(), x1=p0.x(), y1=p0.y(), x2=x2, y2=y2, name="Line")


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
        dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
        if shift:
            s = max(abs(dx), abs(dy))
            dx = math.copysign(s, dx) if dx != 0.0 else s
            dy = math.copysign(s, dy) if dy != 0.0 else s
        r = QRectF(p0, QPointF(p0.x() + dx, p0.y() + dy)).normalized()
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
    shortcut = "E"
    tooltip = "Draw an ellipse or circle (E, Shift=Circle)"

    def _build_shape(self, p0: QPointF, p1: QPointF, shift: bool) -> Shape:
        dx, dy = p1.x() - p0.x(), p1.y() - p0.y()
        if shift:
            s = max(abs(dx), abs(dy))
            dx = math.copysign(s, dx) if dx != 0.0 else s
            dy = math.copysign(s, dy) if dy != 0.0 else s
        r = QRectF(p0, QPointF(p0.x() + dx, p0.y() + dy)).normalized()
        return EllipseShape(style=self._make_style(), cx=r.center().x(), cy=r.center().y(),
                            rx=r.width() / 2.0, ry=r.height() / 2.0, name="Ellipse")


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


class TraceTool(CanvasTool):
    """Dedicated toolbar entry point for the contextual Image-to-Vector Trace Studio."""

    openStudioRequested = pyqtSignal()

    id = "trace_tool"
    name = "Trace"
    icon_name = "ws_trace"
    shortcut = "X"
    group = "trace"
    tooltip = "Open Trace Studio to trace an image into editable vector paths (X)"

    def cursor(self):
        return Qt.CursorShape.CrossCursor

    def build_options_widget(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        btn = QPushButton("Open Trace Studio…")
        btn.setObjectName("PrimaryBtn")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(self.openStudioRequested.emit)
        lay.addWidget(btn)
        lbl = QLabel("Click the image or press Ctrl+Alt+T to trace in dedicated Trace Studio")
        lbl.setObjectName("MutedLabel")
        lay.addWidget(lbl)
        lay.addStretch(1)
        return w

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() == Qt.MouseButton.LeftButton and self.canvas.doc:
            self.statusMessage.emit("Opening Trace Studio…")
            self.openStudioRequested.emit()
            return True
        return False


class RoundedRectTool(RectTool):
    id = "vec_rounded_rect"
    name = "Rounded Rectangle"
    icon_name = "rounded_rect"
    shortcut = ""
    tooltip = "Draw a rounded rectangle (Shift=Square)"

    def __init__(self, canvas) -> None:
        super().__init__(canvas)
        self.corner_radius = 18.0


class VerticalTextTool(TextTool):
    id = "vec_vtext"
    name = "Vertical Text"
    icon_name = "text_vertical"
    shortcut = ""
    tooltip = "Click to place vertically stacked editable vector text"

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.controller:
            return False
        text, ok = QInputDialog.getText(self.canvas, "Add Vertical Text", "Text:", text="STUDIO")
        if ok and text:
            vertical = "\n".join(list(text))
            with self.canvas.controller.edit("Add Vertical Text"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    shape = TextShape(
                        style=self._make_style(),
                        x=doc_pt.x(),
                        y=doc_pt.y(),
                        text=vertical,
                        font_size=self.font_size,
                        line_height=1.05,
                        name=f"VText: {text[:16]}",
                    )
                    lyr.shapes.append(shape)
                    self.canvas.set_selected_shapes([shape.id])
            self.canvas.update()
        return True


class TextOnPathTool(TextTool):
    id = "vec_text_path"
    name = "Text on Path"
    icon_name = "text_path"
    shortcut = ""
    tooltip = "Click any vector shape or path to place editable text along its contour"

    def _find_target_shape(self, doc_pt: QPointF) -> Shape | None:
        if not self.canvas.doc:
            return None
        tol = max(8.0, 12.0 / max(self.canvas.zoom, 0.1))
        for lyr in reversed(self.canvas.doc.visible_vector_layers(unlocked_only=False)):
            for s in reversed(lyr.shapes):
                if s.visible and s.hit_test(doc_pt.x(), doc_pt.y(), tol):
                    return s
        # Fallback: nearest visible vector shape
        for lyr in reversed(self.canvas.doc.visible_vector_layers(unlocked_only=False)):
            for s in reversed(lyr.shapes):
                if s.visible:
                    return s
        return None

    def mouse_press(self, doc_pt: QPointF, event: QMouseEvent) -> bool:
        if event.button() != Qt.MouseButton.LeftButton or not self.canvas.controller:
            return False
        target = self._find_target_shape(doc_pt)
        if target is None:
            self.statusMessage.emit("Draw a vector path or shape first, then click it with Text on Path.")
            return False
        text, ok = QInputDialog.getText(self.canvas, "Text on Path", "Text along path:", text="LASERCRAFT STUDIO")
        if not (ok and text.strip()):
            return True
        path = target.path()
        length = path.length()
        if length < 10.0:
            return True
        chars = list(text)
        step = min(self.font_size * 0.68, (length * 0.86) / max(1, len(chars)))
        start_d = max(0.0, (length - step * len(chars)) * 0.5)
        glyphs: list[Shape] = []
        for idx, ch in enumerate(chars):
            if ch.isspace():
                continue
            d = start_d + (idx + 0.5) * step
            t = max(0.0, min(1.0, path.percentAtLength(min(length, d))))
            pt = path.pointAtPercent(t)
            ang = -path.angleAtPercent(t)
            g = TextShape(
                style=self._make_style(),
                x=pt.x(),
                y=pt.y(),
                text=ch,
                font_size=self.font_size,
                name=ch,
            )
            g.transform = rotation(ang, pt.x(), pt.y())
            glyphs.append(g)
        if glyphs:
            with self.canvas.controller.edit("Text on Path"):
                lyr = _ensure_vector_layer(self.canvas)
                if lyr:
                    grp = GroupShape(children=glyphs, name=f"PathText: {text[:16]}")
                    lyr.shapes.append(grp)
                    self.canvas.set_selected_shapes([grp.id])
            self.canvas.update()
        return True
