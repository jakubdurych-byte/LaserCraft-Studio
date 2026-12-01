"""Dedicated Trace Studio — Precision Image-to-Vector Workspace & Live Editor.

Opens as a spacious, clean, focused creative studio window when tracing an image:
- Majority of screen space dedicated to an interactive zoom/pan preview & vector canvas
- 5 instantaneous preview modes: Original, Trace, Overlay (with opacity), Split (draggable
  divider with synchronized zoom/pan), and Difference (accuracy heatmap + % score)
- 7 visual tracing modes with miniature graphic previews & plain-English descriptions
- Clean progressive disclosure: minimal core sliders up front, collapsible Selective Tracing,
  Advanced Precision, and Laser Preparation sections
- Pre-apply interactive editing tools (Select Path, Edit Nodes + Bezier handles, Region Box,
  Include/Exclude Mask Brush, Color Picker, Pan, Zoom) with full local Undo/Redo
- Non-destructive Result Options (default: Keep original & add trace above; plus Separate
  Layers, Layer Group, Undoable Replace, and Confirmed Discard) + Export SVG & Send to Laser
"""

from __future__ import annotations

import copy
import math
from dataclasses import replace
from typing import Any

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QKeyEvent,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
    QWheelEvent,
)
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import GroupLayer, Layer, RasterLayer, VectorLayer
from lasercraft.core.tasks import TaskHandle, TaskManager
from lasercraft.laser.optimizer import render_cut_engrave_preview
from lasercraft.laser.validator import validate_layers
from lasercraft.ui import icons, theme
from lasercraft.ui.widgets.common import (
    CollapsibleSection,
    SegmentedControl,
    SliderRow,
    button,
    combo,
    escape_amp,
    hbox,
    hint,
)
from lasercraft.vector.model import Node, PathShape, Shape, Style, SubPath
from lasercraft.vector.ops import (
    convert_node_kind,
    delete_node,
    insert_node_on_segment,
    join_path_shapes,
    reverse_path,
    simplify_path,
    smooth_path,
)
from lasercraft.vector.svg_io import export_svg
from lasercraft.vector.tracing import (
    STUDIO_TRACE_MODES,
    TraceModeSpec,
    TraceParams,
    compute_trace_difference,
    trace_image,
)

_COLOR_MODES = {"color_separation", "multicolor", "logo", "photo_simplify"}

RESULT_MODES: list[tuple[str, str, str]] = [
    (
        "Keep original & add trace above",
        "keep_above",
        "Non-destructive: keeps your original image untouched beneath the new vector trace.",
    ),
    (
        "Keep both as separate layers",
        "keep_separate",
        "Adds the editable vector trace as a separate top-level layer while keeping the original.",
    ),
    (
        "Add trace as a new layer group",
        "new_group",
        "Places all traced vector layers inside a tidy collapsible Layer Group.",
    ),
    (
        "Replace original image with trace",
        "replace",
        "Replaces the source raster layer with the vector trace (fully undoable via Ctrl+Z).",
    ),
    (
        "Discard original image after applying",
        "discard",
        "Asks for confirmation before removing the original image layer.",
    ),
]


def _rgba_to_qimage(rgba: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(rgba)
    h, w = arr.shape[:2]
    qimg = QImage(arr.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
    return qimg.copy()


def _clone_layers(layers: list[VectorLayer]) -> list[VectorLayer]:
    return [lyr.clone(fresh_id=False) for lyr in layers]


def _count_paths_and_nodes(layers: list[VectorLayer]) -> tuple[int, int, int, int]:
    """Return ``(shapes_count, subpaths_count, nodes_count, open_subpaths_count)``."""
    shapes_n = 0
    sp_n = 0
    nodes_n = 0
    open_n = 0
    for lyr in layers:
        for sh in lyr.shapes:
            shapes_n += 1
            nodes_n += sh.node_count()
            if isinstance(sh, PathShape):
                sp_n += len(sh.subpaths)
                open_n += sum(1 for sp in sh.subpaths if not sp.closed)
            else:
                sp_n += 1
    return shapes_n, sp_n, nodes_n, open_n


# ============================================================================
# Visual Tracing Mode Card with Procedural Mini Preview Icon
# ============================================================================
class TraceModeCard(QPushButton):
    """Compact visual card displaying a procedural mini vector preview + mode name."""

    def __init__(self, spec: TraceModeSpec, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.spec = spec
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(34)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{spec.title} ({spec.badge}) — {spec.subtitle}")

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pal = theme.current()
        r = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        checked = self.isChecked()
        hovered = self.underMouse()

        if checked:
            bg = QColor(theme.mix_colors(pal.panel_alt, pal.accent, 0.22))
            border = QColor(pal.accent)
            border_w = 1.6
        elif hovered:
            bg = QColor(theme.mix_colors(pal.panel_alt, pal.text, 0.06))
            border = QColor(pal.border_strong)
            border_w = 1.0
        else:
            bg = QColor(pal.field)
            border = QColor(pal.border)
            border_w = 1.0

        p.setBrush(QBrush(bg))
        p.setPen(QPen(border, border_w))
        p.drawRoundedRect(r, 7.0, 7.0)

        # Left procedural vector graphic box (22x22)
        icon_r = QRectF(r.left() + 6.0, r.center().y() - 11.0, 22.0, 22.0)
        p.setBrush(QBrush(QColor(pal.panel)))
        p.setPen(QPen(QColor(pal.border), 0.9))
        p.drawRoundedRect(icon_r, 5.0, 5.0)
        self._draw_mode_glyph(p, icon_r.adjusted(3.0, 3.0, -3.0, -3.0), pal, checked)

        # Crisp single-line label cleanly vertically centered
        tx = icon_r.right() + 7.0
        tw = max(20.0, r.right() - tx - 6.0)
        f_title = QFont(self.font())
        f_title.setPointSizeF(max(8.5, f_title.pointSizeF()))
        f_title.setBold(checked)
        p.setFont(f_title)
        p.setPen(QColor(pal.text))
        p.drawText(
            QRectF(tx, r.top(), tw, r.height()),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.spec.title,
        )
        p.end()

    def _draw_mode_glyph(self, p: QPainter, box: QRectF, pal: theme.ThemeSpec, active: bool) -> None:
        key = self.spec.key
        stroke_c = QColor(pal.accent if active else pal.text)
        dim_c = QColor(pal.text_dim)
        cx, cy = box.center().x(), box.center().y()
        w, h = box.width(), box.height()

        if key == "outlines":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(stroke_c, 1.7))
            p.drawEllipse(QPointF(cx, cy), w * 0.40, h * 0.40)
            p.setPen(QPen(dim_c, 1.0, Qt.PenStyle.DashLine))
            p.drawEllipse(QPointF(cx, cy), w * 0.18, h * 0.18)
        elif key == "silhouette":
            path = QPainterPath()
            path.setFillRule(Qt.FillRule.OddEvenFill)
            path.addEllipse(QPointF(cx, cy), w * 0.42, h * 0.42)
            path.addEllipse(QPointF(cx, cy), w * 0.16, h * 0.16)
            p.setBrush(QBrush(stroke_c))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPath(path)
        elif key == "line_art":
            path = QPainterPath()
            path.moveTo(box.left() + 1, box.bottom() - 2)
            path.cubicTo(cx - 2, box.top(), cx + 2, box.bottom(), box.right() - 1, box.top() + 2)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(stroke_c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
            p.setPen(QPen(dim_c, 1.0))
            p.drawLine(QPointF(box.left() + 2, cy - 3), QPointF(cx, cy + 4))
        elif key == "color_separation":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#EF4444"))
            p.drawEllipse(QPointF(cx - 3.5, cy - 2.5), w * 0.25, h * 0.25)
            p.setBrush(QColor("#3B82F6"))
            p.drawEllipse(QPointF(cx + 3.5, cy - 2.5), w * 0.25, h * 0.25)
            p.setBrush(QColor("#F59E0B"))
            p.drawEllipse(QPointF(cx, cy + 3.5), w * 0.25, h * 0.25)
        elif key == "centerline":
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(dim_c, 5.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.setOpacity(0.28)
            p.drawLine(QPointF(box.left() + 2, box.bottom() - 3), QPointF(box.right() - 2, box.top() + 3))
            p.setOpacity(1.0)
            p.setPen(QPen(stroke_c, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(QPointF(box.left() + 2, box.bottom() - 3), QPointF(box.right() - 2, box.top() + 3))
        elif key == "high_precision":
            # Crisp 6-point star with anchor dots
            star = QPainterPath()
            for i in range(12):
                ang = math.radians(i * 30.0 - 90.0)
                rad = w * 0.44 if i % 2 == 0 else w * 0.20
                pt = QPointF(cx + math.cos(ang) * rad, cy + math.sin(ang) * rad)
                if i == 0:
                    star.moveTo(pt)
                else:
                    star.lineTo(pt)
            star.closeSubpath()
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(stroke_c, 1.35))
            p.drawPath(star)
        else:  # simplified
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(stroke_c, 1.6))
            p.drawRoundedRect(box.adjusted(2, 3, -2, -3), 4.0, 4.0)
            p.setBrush(QBrush(stroke_c))
            p.setPen(Qt.PenStyle.NoPen)
            for pt in (box.topLeft() + QPointF(2, 3), box.bottomRight() - QPointF(2, 3)):
                p.drawRect(QRectF(pt.x() - 1.5, pt.y() - 1.5, 3.0, 3.0))


# ============================================================================
# Interactive Trace Studio Viewport (5 Preview Modes + Path/Node/Mask Tools)
# ============================================================================
class TraceStudioCanvas(QWidget):
    """Spacious interactive vectorization viewport with synchronized zoom/pan & live vector editing."""

    zoomChanged = pyqtSignal(float)
    selectionChanged = pyqtSignal()
    layersEdited = pyqtSignal(str)  # emitted after a direct vector edit (for undo/stats)
    regionChanged = pyqtSignal()
    maskChanged = pyqtSignal()
    colorPicked = pyqtSignal(str)  # hex "#RRGGBB"
    toolHintChanged = pyqtSignal(str)

    def __init__(self, source_rgba: np.ndarray, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(480, 360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._src_rgba = np.ascontiguousarray(source_rgba)
        self._img_h, self._img_w = self._src_rgba.shape[:2]
        self._src_pixmap = QPixmap.fromImage(_rgba_to_qimage(self._src_rgba))

        self._layers: list[VectorLayer] = []
        self._diff_pixmap: QPixmap | None = None
        self._laser_pixmap: QPixmap | None = None
        self._show_laser_preview: bool = False

        # View state
        self._preview_mode: str = "overlay"  # original | trace | overlay | split | diff
        self._overlay_opacity: float = 0.88
        self._split_ratio: float = 0.5  # 0..1 across image width
        self._show_nodes: bool = True
        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(0.0, 0.0)
        self._has_fitted: bool = False

        # Active interactive tool inside Trace Studio
        # select | node | region | brush_include | brush_exclude | pick_color | hand | zoom
        self._tool: str = "select"
        self._space_held: bool = False
        self._brush_radius: float = max(6.0, min(32.0, max(self._img_w, self._img_h) * 0.035))

        # Selection state: shape IDs & active node (shape_id, sp_idx, node_idx)
        self._selected_shape_ids: list[str] = []
        self._hovered_shape_id: str | None = None
        self._active_node: tuple[str, int, int] | None = None

        # Selective tracing state in image coordinates
        self._region_rect: tuple[int, int, int, int] | None = None
        self._region_mask: np.ndarray = np.zeros((self._img_h, self._img_w), dtype=np.uint8)
        self._mask_overlay_pixmap: QPixmap | None = None
        self._mask_dirty: bool = False

        # Drag interaction state
        self._drag_mode: str | None = None  # pan | split | region | brush | node | handle_in | handle_out
        self._drag_last_view: QPointF = QPointF()
        self._drag_start_doc: QPointF = QPointF()
        self._drag_node_ref: tuple[PathShape, int, int] | None = None
        self._drag_snapshot_taken: bool = False
        self._temp_region: QRectF | None = None
        self._cursor_doc: QPointF | None = None

    # --- Public State API ------------------------------------------------
    @property
    def image_size(self) -> tuple[int, int]:
        return self._img_w, self._img_h

    @property
    def preview_mode(self) -> str:
        return self._preview_mode

    def set_preview_mode(self, mode: str) -> None:
        if mode in ("original", "trace", "overlay", "split", "diff"):
            self._preview_mode = mode
            self.update()

    def set_overlay_opacity(self, alpha: float) -> None:
        self._overlay_opacity = max(0.0, min(1.0, float(alpha)))
        self.update()

    def set_show_nodes(self, show: bool) -> None:
        self._show_nodes = bool(show)
        self.update()

    def set_show_laser_preview(self, show: bool) -> None:
        self._show_laser_preview = bool(show)
        self._rebuild_laser_pixmap()
        self.update()

    def set_tool(self, tool_id: str) -> None:
        self._tool = tool_id
        self._update_cursor()
        hints = {
            "select": "Click a path to select · Shift+Click multi-select · Delete to remove",
            "node": "Drag anchor nodes or Bézier handles · Double-click segment to insert node · Delete removes node",
            "region": "Drag a box on the image to trace only that region",
            "brush_include": "Paint green over areas to include in selective tracing",
            "brush_exclude": "Paint red over areas to exclude from tracing",
            "pick_color": "Click on the source image to sample a color",
            "hand": "Drag to pan viewport · Scroll wheel to zoom",
            "zoom": "Click to zoom in · Alt+Click to zoom out",
        }
        self.toolHintChanged.emit(hints.get(tool_id, ""))
        self.update()

    def set_brush_radius(self, radius_px: float) -> None:
        self._brush_radius = max(2.0, min(200.0, float(radius_px)))
        self.update()

    def set_layers(self, layers: list[VectorLayer], *, preserve_selection: bool = False) -> None:
        self._layers = layers
        if not preserve_selection:
            self._selected_shape_ids = []
            self._active_node = None
            self.selectionChanged.emit()
        else:
            valid = {sh.id for lyr in self._layers for sh in lyr.shapes}
            self._selected_shape_ids = [sid for sid in self._selected_shape_ids if sid in valid]
            if self._active_node and self._active_node[0] not in valid:
                self._active_node = None
            self.selectionChanged.emit()
        self._rebuild_laser_pixmap()
        self.update()

    def layers(self) -> list[VectorLayer]:
        return self._layers

    def set_diff_image(self, diff_rgba: np.ndarray | None) -> None:
        if diff_rgba is None:
            self._diff_pixmap = None
        else:
            self._diff_pixmap = QPixmap.fromImage(_rgba_to_qimage(diff_rgba))
        if self._preview_mode == "diff":
            self.update()

    def _rebuild_laser_pixmap(self) -> None:
        if not self._show_laser_preview or not self._layers:
            self._laser_pixmap = None
            return
        try:
            scale = 1.0
            max_side = max(self._img_w, self._img_h)
            if max_side > 900:
                scale = 900.0 / float(max_side)
            pw = max(16, int(round(self._img_w * scale)))
            ph = max(16, int(round(self._img_h * scale)))
            if scale < 1.0:
                scaled_lyrs = _clone_layers(self._layers)
                mat = (scale, 0.0, 0.0, scale, 0.0, 0.0)
                for lyr in scaled_lyrs:
                    for sh in lyr.shapes:
                        sh.apply_matrix(mat)
                        if isinstance(sh, PathShape):
                            sh.bake_transform()
            else:
                scaled_lyrs = self._layers
            rgba = render_cut_engrave_preview(pw, ph, scaled_lyrs)
            self._laser_pixmap = QPixmap.fromImage(_rgba_to_qimage(rgba))
        except Exception:
            self._laser_pixmap = None

    def selected_shapes(self) -> list[tuple[VectorLayer, Shape]]:
        sel = set(self._selected_shape_ids)
        out: list[tuple[VectorLayer, Shape]] = []
        for lyr in self._layers:
            for sh in lyr.shapes:
                if sh.id in sel:
                    out.append((lyr, sh))
        return out

    def active_node_ref(self) -> tuple[PathShape, int, int] | None:
        if self._active_node is None:
            return None
        sid, sp_idx, nd_idx = self._active_node
        for lyr in self._layers:
            for sh in lyr.shapes:
                if sh.id == sid and isinstance(sh, PathShape):
                    if 0 <= sp_idx < len(sh.subpaths) and 0 <= nd_idx < len(sh.subpaths[sp_idx].nodes):
                        return (sh, sp_idx, nd_idx)
        return None

    def select_shape_ids(self, ids: list[str]) -> None:
        self._selected_shape_ids = list(ids)
        if not self._selected_shape_ids:
            self._active_node = None
        self.selectionChanged.emit()
        self.update()

    def region_rect(self) -> tuple[int, int, int, int] | None:
        return self._region_rect

    def set_region_rect(self, rect: tuple[int, int, int, int] | None) -> None:
        self._region_rect = rect
        self.regionChanged.emit()
        self.update()

    def region_mask(self) -> np.ndarray | None:
        if np.any(self._region_mask > 0):
            return self._region_mask.copy()
        return None

    def clear_region_and_mask(self) -> None:
        had = self._region_rect is not None or bool(np.any(self._region_mask > 0))
        self._region_rect = None
        self._region_mask.fill(0)
        self._mask_overlay_pixmap = None
        self._mask_dirty = False
        if had:
            self.regionChanged.emit()
            self.maskChanged.emit()
        self.update()

    # --- Coordinate Transforms & Zoom/Pan --------------------------------
    def fit_view(self) -> None:
        vw = max(40.0, float(self.width()) - 48.0)
        vh = max(40.0, float(self.height()) - 48.0)
        zx = vw / max(1.0, float(self._img_w))
        zy = vh / max(1.0, float(self._img_h))
        self._zoom = max(0.08, min(16.0, min(zx, zy)))
        self._pan = QPointF(
            (self.width() - self._img_w * self._zoom) * 0.5,
            (self.height() - self._img_h * self._zoom) * 0.5,
        )
        self._has_fitted = True
        self.zoomChanged.emit(self._zoom)
        self.update()

    def set_zoom(self, zoom: float, anchor_view: QPointF | None = None) -> None:
        new_z = max(0.1, min(32.0, float(zoom)))
        if anchor_view is None:
            anchor_view = QPointF(self.width() * 0.5, self.height() * 0.5)
        doc_before = self.view_to_doc(anchor_view)
        self._zoom = new_z
        self._pan = QPointF(
            anchor_view.x() - doc_before.x() * self._zoom,
            anchor_view.y() - doc_before.y() * self._zoom,
        )
        self.zoomChanged.emit(self._zoom)
        self.update()

    def zoom_factor(self) -> float:
        return self._zoom

    def doc_to_view(self, pt: QPointF) -> QPointF:
        return QPointF(pt.x() * self._zoom + self._pan.x(), pt.y() * self._zoom + self._pan.y())

    def view_to_doc(self, pt: QPointF) -> QPointF:
        z = max(self._zoom, 1e-6)
        return QPointF((pt.x() - self._pan.x()) / z, (pt.y() - self._pan.y()) / z)

    def _doc_rect_in_view(self) -> QRectF:
        return QRectF(
            self._pan.x(),
            self._pan.y(),
            self._img_w * self._zoom,
            self._img_h * self._zoom,
        )

    def _split_x_in_view(self) -> float:
        dr = self._doc_rect_in_view()
        return dr.left() + dr.width() * self._split_ratio

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if not self._has_fitted and self.width() > 60 and self.height() > 60:
            self.fit_view()

    # --- Hit Testing for Paths, Nodes & Handles --------------------------
    def _hit_test_shape(self, doc_pt: QPointF) -> Shape | None:
        tol = max(4.0, 9.0 / max(self._zoom, 0.1))
        for lyr in reversed(self._layers):
            if not getattr(lyr, "visible", True):
                continue
            for sh in reversed(lyr.shapes):
                if getattr(sh, "visible", True) and sh.hit_test(doc_pt.x(), doc_pt.y(), tol):
                    return sh
        return None

    def _hit_test_node_or_handle(
        self, doc_pt: QPointF
    ) -> tuple[str, PathShape, int, int] | None:
        """Return ``('handle_in'|'handle_out'|'node', PathShape, sp_idx, node_idx)``."""
        tol = max(3.5, 9.0 / max(self._zoom, 0.1))
        # Check handles of currently active node first
        active_ref = self.active_node_ref()
        if active_ref is not None:
            sh, sp_i, nd_i = active_ref
            nd = sh.subpaths[sp_i].nodes[nd_i]
            if nd.has_in and math.hypot(doc_pt.x() - nd.in_x, doc_pt.y() - nd.in_y) <= tol:
                return ("handle_in", sh, sp_i, nd_i)
            if nd.has_out and math.hypot(doc_pt.x() - nd.out_x, doc_pt.y() - nd.out_y) <= tol:
                return ("handle_out", sh, sp_i, nd_i)

        # Check all nodes of selected shapes (or all shapes if none selected in Node mode)
        candidates: list[PathShape] = []
        sel = set(self._selected_shape_ids)
        for lyr in reversed(self._layers):
            for sh in reversed(lyr.shapes):
                if isinstance(sh, PathShape) and (not sel or sh.id in sel):
                    candidates.append(sh)
        for sh in candidates:
            for sp_i, sp in enumerate(sh.subpaths):
                for nd_i, nd in enumerate(sp.nodes):
                    if math.hypot(doc_pt.x() - nd.x, doc_pt.y() - nd.y) <= tol:
                        return ("node", sh, sp_i, nd_i)
        return None

    def _hit_test_segment(self, doc_pt: QPointF) -> tuple[PathShape, int, int, float] | None:
        """Find nearest segment on selected PathShape(s) for inserting a node."""
        tol = max(4.0, 9.0 / max(self._zoom, 0.1))
        best: tuple[float, PathShape, int, int, float] | None = None
        sel = set(self._selected_shape_ids)
        for lyr in self._layers:
            for sh in lyr.shapes:
                if not isinstance(sh, PathShape) or (sel and sh.id not in sel):
                    continue
                for sp_i, sp in enumerate(sh.subpaths):
                    n = len(sp.nodes)
                    seg_count = n if sp.closed else n - 1
                    for seg_i in range(max(0, seg_count)):
                        a = sp.nodes[seg_i]
                        b = sp.nodes[(seg_i + 1) % n]
                        # Sample cubic or line
                        steps = 12 if (a.has_out or b.has_in) else 4
                        for k in range(steps + 1):
                            t = k / float(steps)
                            u = 1.0 - t
                            if a.has_out or b.has_in:
                                px = u**3 * a.x + 3 * u**2 * t * a.out_x + 3 * u * t**2 * b.in_x + t**3 * b.x
                                py = u**3 * a.y + 3 * u**2 * t * a.out_y + 3 * u * t**2 * b.in_y + t**3 * b.y
                            else:
                                px = a.x + (b.x - a.x) * t
                                py = a.y + (b.y - a.y) * t
                            d = math.hypot(doc_pt.x() - px, doc_pt.y() - py)
                            if d <= tol and (best is None or d < best[0]):
                                best = (d, sh, sp_i, seg_i, max(0.05, min(0.95, t)))
        if best is None:
            return None
        return best[1], best[2], best[3], best[4]

    # --- Brush Mask Painting ---------------------------------------------
    def _paint_mask_dab(self, doc_pt: QPointF, value: int) -> None:
        cx = int(round(doc_pt.x()))
        cy = int(round(doc_pt.y()))
        rad = max(2, int(round(self._brush_radius)))
        cv2.circle(self._region_mask, (cx, cy), rad, int(value), -1)
        self._mask_dirty = True
        self._rebuild_mask_pixmap()
        self.update()

    def _rebuild_mask_pixmap(self) -> None:
        if not np.any(self._region_mask > 0):
            self._mask_overlay_pixmap = None
            return
        rgba = np.zeros((self._img_h, self._img_w, 4), dtype=np.uint8)
        inc = self._region_mask == 1
        exc = self._region_mask == 2
        rgba[inc] = (34, 211, 168, 96)   # Luminous mint include
        rgba[exc] = (244, 63, 94, 108)   # Vivid crimson exclude
        self._mask_overlay_pixmap = QPixmap.fromImage(_rgba_to_qimage(rgba))

    # --- Cursor & Keyboard/Mouse Events ----------------------------------
    def _update_cursor(self) -> None:
        if self._space_held or self._tool == "hand":
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._tool == "zoom":
            self.setCursor(Qt.CursorShape.CrossCursor)
        elif self._tool in ("region", "pick_color", "brush_include", "brush_exclude"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self._update_cursor()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self._tool == "node" and self.active_node_ref() is not None:
                sh, sp_i, nd_i = self.active_node_ref()  # type: ignore[misc]
                delete_node(sh, sp_i, nd_i)
                self._active_node = None
                self.layersEdited.emit("Delete Node")
                self.selectionChanged.emit()
                self.update()
                event.accept()
                return
            if self._selected_shape_ids:
                self._delete_selected_shapes()
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self._update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def _delete_selected_shapes(self) -> None:
        if not self._selected_shape_ids:
            return
        sel = set(self._selected_shape_ids)
        changed = False
        for lyr in self._layers:
            before = len(lyr.shapes)
            lyr.shapes = [sh for sh in lyr.shapes if sh.id not in sel]
            if len(lyr.shapes) != before:
                changed = True
        if changed:
            self._selected_shape_ids = []
            self._active_node = None
            self.layersEdited.emit("Delete Path")
            self.selectionChanged.emit()
            self._rebuild_laser_pixmap()
            self.update()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else 1.0 / 1.15
        self.set_zoom(self._zoom * factor, event.position())
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self.setFocus()
        pos = event.position()
        doc_pt = self.view_to_doc(pos)
        self._cursor_doc = doc_pt
        self._drag_last_view = pos
        self._drag_start_doc = doc_pt
        self._drag_snapshot_taken = False

        # Middle button or Space+Left or Hand tool -> Pan
        if (
            event.button() == Qt.MouseButton.MiddleButton
            or (event.button() == Qt.MouseButton.LeftButton and (self._space_held or self._tool == "hand"))
        ):
            self._drag_mode = "pan"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        if event.button() != Qt.MouseButton.LeftButton:
            return

        # Split divider grab in Split Comparison mode
        if self._preview_mode == "split" and abs(pos.x() - self._split_x_in_view()) <= 12.0:
            self._drag_mode = "split"
            self.setCursor(Qt.CursorShape.SplitHCursor)
            event.accept()
            return

        if self._tool == "zoom":
            alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            self.set_zoom(self._zoom * (0.72 if alt else 1.38), pos)
            event.accept()
            return

        if self._tool == "pick_color":
            ix = int(round(doc_pt.x()))
            iy = int(round(doc_pt.y()))
            if 0 <= ix < self._img_w and 0 <= iy < self._img_h:
                r, g, b = self._src_rgba[iy, ix, :3]
                self.colorPicked.emit(f"#{int(r):02X}{int(g):02X}{int(b):02X}")
            event.accept()
            return

        if self._tool == "region":
            self._drag_mode = "region"
            self._temp_region = QRectF(doc_pt, doc_pt)
            self.update()
            event.accept()
            return

        if self._tool in ("brush_include", "brush_exclude"):
            self._drag_mode = self._tool
            self._paint_mask_dab(doc_pt, 1 if self._tool == "brush_include" else 2)
            event.accept()
            return

        if self._tool == "node":
            hit = self._hit_test_node_or_handle(doc_pt)
            if hit is not None:
                kind, sh, sp_i, nd_i = hit
                if sh.id not in self._selected_shape_ids:
                    self._selected_shape_ids = [sh.id]
                self._active_node = (sh.id, sp_i, nd_i)
                self._drag_mode = kind
                self._drag_node_ref = (sh, sp_i, nd_i)
                self.selectionChanged.emit()
                self.update()
                event.accept()
                return
            # Clicking on another shape in Node tool selects it for node editing
            sh = self._hit_test_shape(doc_pt)
            if sh is not None:
                self._selected_shape_ids = [sh.id]
                self._active_node = None
            else:
                self._selected_shape_ids = []
                self._active_node = None
            self.selectionChanged.emit()
            self.update()
            event.accept()
            return

        # Default: Select Path tool
        sh = self._hit_test_shape(doc_pt)
        shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if sh is not None:
            if shift:
                if sh.id in self._selected_shape_ids:
                    self._selected_shape_ids.remove(sh.id)
                else:
                    self._selected_shape_ids.append(sh.id)
            else:
                self._selected_shape_ids = [sh.id]
        elif not shift:
            self._selected_shape_ids = []
        self._active_node = None
        self.selectionChanged.emit()
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        doc_pt = self.view_to_doc(event.position())
        if self._tool == "node":
            seg = self._hit_test_segment(doc_pt)
            if seg is not None:
                sh, sp_i, seg_i, t = seg
                new_idx = insert_node_on_segment(sh, sp_i, seg_i, t)
                self._selected_shape_ids = [sh.id]
                self._active_node = (sh.id, sp_i, new_idx)
                self.layersEdited.emit("Insert Node")
                self.selectionChanged.emit()
                self.update()
                event.accept()
                return
        elif self._tool == "select":
            sh = self._hit_test_shape(doc_pt)
            if sh is not None:
                self._selected_shape_ids = [sh.id]
                self.set_tool("node")
                self.selectionChanged.emit()
                event.accept()
                return
        self.fit_view()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        doc_pt = self.view_to_doc(pos)
        self._cursor_doc = doc_pt

        if self._drag_mode == "pan":
            delta = pos - self._drag_last_view
            self._pan += delta
            self._drag_last_view = pos
            self.update()
            return

        if self._drag_mode == "split":
            dr = self._doc_rect_in_view()
            if dr.width() > 2.0:
                self._split_ratio = max(0.02, min(0.98, (pos.x() - dr.left()) / dr.width()))
                self.update()
            return

        if self._drag_mode == "region" and self._temp_region is not None:
            self._temp_region = QRectF(self._drag_start_doc, doc_pt).normalized()
            self.update()
            return

        if self._drag_mode in ("brush_include", "brush_exclude"):
            self._paint_mask_dab(doc_pt, 1 if self._drag_mode == "brush_include" else 2)
            return

        if self._drag_mode in ("node", "handle_in", "handle_out") and self._drag_node_ref is not None:
            sh, sp_i, nd_i = self._drag_node_ref
            if 0 <= sp_i < len(sh.subpaths) and 0 <= nd_i < len(sh.subpaths[sp_i].nodes):
                sh.bake_transform()
                nd = sh.subpaths[sp_i].nodes[nd_i]
                if self._drag_mode == "node":
                    dx = doc_pt.x() - nd.x
                    dy = doc_pt.y() - nd.y
                    nd.x += dx
                    nd.y += dy
                    nd.in_x += dx
                    nd.in_y += dy
                    nd.out_x += dx
                    nd.out_y += dy
                elif self._drag_mode == "handle_in":
                    nd.in_x = doc_pt.x()
                    nd.in_y = doc_pt.y()
                    if nd.kind in ("smooth", "symmetric"):
                        vx, vy = nd.x - nd.in_x, nd.y - nd.in_y
                        L_in = math.hypot(vx, vy)
                        if L_in > 1e-4:
                            L_out = L_in if nd.kind == "symmetric" else math.hypot(nd.out_x - nd.x, nd.out_y - nd.y)
                            nd.out_x = nd.x + (vx / L_in) * L_out
                            nd.out_y = nd.y + (vy / L_in) * L_out
                elif self._drag_mode == "handle_out":
                    nd.out_x = doc_pt.x()
                    nd.out_y = doc_pt.y()
                    if nd.kind in ("smooth", "symmetric"):
                        vx, vy = nd.x - nd.out_x, nd.y - nd.out_y
                        L_out = math.hypot(vx, vy)
                        if L_out > 1e-4:
                            L_in = L_out if nd.kind == "symmetric" else math.hypot(nd.in_x - nd.x, nd.in_y - nd.y)
                            nd.in_x = nd.x + (vx / L_out) * L_in
                            nd.in_y = nd.y + (vy / L_out) * L_in
                self._drag_snapshot_taken = True
                self.update()
            return

        # Hover feedback
        if self._preview_mode == "split" and abs(pos.x() - self._split_x_in_view()) <= 10.0:
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif self._tool in ("select", "node"):
            sh = self._hit_test_shape(doc_pt)
            new_hov = sh.id if sh is not None else None
            if new_hov != self._hovered_shape_id:
                self._hovered_shape_id = new_hov
                self.update()
            self._update_cursor()
        elif self._tool in ("brush_include", "brush_exclude"):
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        mode = self._drag_mode
        self._drag_mode = None
        self._drag_node_ref = None
        self._update_cursor()

        if mode == "region" and self._temp_region is not None:
            r = self._temp_region
            self._temp_region = None
            x0 = max(0, min(self._img_w, int(round(r.left()))))
            y0 = max(0, min(self._img_h, int(round(r.top()))))
            x1 = max(0, min(self._img_w, int(round(r.right()))))
            y1 = max(0, min(self._img_h, int(round(r.bottom()))))
            if (x1 - x0) >= 6 and (y1 - y0) >= 6:
                self._region_rect = (x0, y0, x1 - x0, y1 - y0)
                self.regionChanged.emit()
            self.update()
            return

        if mode in ("brush_include", "brush_exclude") and self._mask_dirty:
            self._mask_dirty = False
            self.maskChanged.emit()
            return

        if mode in ("node", "handle_in", "handle_out") and self._drag_snapshot_taken:
            self._drag_snapshot_taken = False
            self._rebuild_laser_pixmap()
            self.layersEdited.emit("Edit Node")
            self.update()

    # --- Custom High-DPI Rendering ---------------------------------------
    def _draw_checkerboard(self, p: QPainter, rect: QRectF, dark: bool) -> None:
        c1 = QColor("#272B35") if dark else QColor("#EAECEF")
        c2 = QColor("#1F232C") if dark else QColor("#F8F9FB")
        p.fillRect(rect, c1)
        tile = 12
        x0 = int(math.floor(rect.left()))
        y0 = int(math.floor(rect.top()))
        x1 = int(math.ceil(rect.right()))
        y1 = int(math.ceil(rect.bottom()))
        p.save()
        p.setClipRect(rect)
        p.setBrush(c2)
        p.setPen(Qt.PenStyle.NoPen)
        for y in range(y0, y1, tile):
            row = (y - y0) // tile
            for x in range(x0, x1, tile):
                col = (x - x0) // tile
                if (row + col) % 2 == 1:
                    p.drawRect(x, y, tile, tile)
        p.restore()

    def _draw_vector_layers(self, p: QPainter, opacity: float = 1.0) -> None:
        p.save()
        p.translate(self._pan)
        p.scale(self._zoom, self._zoom)
        for lyr in self._layers:
            if not getattr(lyr, "visible", True):
                continue
            p.setOpacity(max(0.0, min(1.0, opacity * float(getattr(lyr, "opacity", 1.0)))))
            for sh in lyr.shapes:
                if not getattr(sh, "visible", True):
                    continue
                path = sh.path()
                st = sh.style
                if st.fill:
                    fc = QColor(st.fill)
                    fc.setAlphaF(max(0.0, min(1.0, float(st.fill_opacity))))
                    p.setBrush(QBrush(fc))
                else:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                if st.stroke and st.stroke_width > 0:
                    sc = QColor(st.stroke)
                    sc.setAlphaF(max(0.0, min(1.0, float(st.stroke_opacity))))
                    pen = QPen(sc, max(0.4, float(st.stroke_width)))
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                    p.setPen(pen)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                p.drawPath(path)
        p.restore()

    def _draw_selection_and_nodes(self, p: QPainter, pal: theme.ThemeSpec) -> None:
        if self._preview_mode == "original":
            return
        accent = QColor(pal.accent)
        secondary = QColor(pal.accent_secondary)
        inv_z = 1.0 / max(self._zoom, 1e-4)

        p.save()
        p.translate(self._pan)
        p.scale(self._zoom, self._zoom)

        # Hover outline
        if self._hovered_shape_id and self._hovered_shape_id not in self._selected_shape_ids:
            for lyr in self._layers:
                for sh in lyr.shapes:
                    if sh.id == self._hovered_shape_id:
                        pen = QPen(accent, 1.4 * inv_z)
                        pen.setStyle(Qt.PenStyle.DashLine)
                        p.setPen(pen)
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.drawPath(sh.path())

        # Selected paths & anchor nodes/handles
        sel = set(self._selected_shape_ids)
        for lyr in self._layers:
            for sh in lyr.shapes:
                is_sel = sh.id in sel
                if not is_sel and not (self._show_nodes and self._tool == "node"):
                    continue
                if is_sel:
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.setPen(QPen(QColor("#FFFFFF"), 2.6 * inv_z))
                    p.drawPath(sh.path())
                    p.setPen(QPen(accent, 1.5 * inv_z))
                    p.drawPath(sh.path())
                if isinstance(sh, PathShape) and (self._show_nodes or self._tool == "node"):
                    if not is_sel and self._tool != "node":
                        continue
                    node_r = 3.6 * inv_z if is_sel else 2.4 * inv_z
                    for sp_i, sp in enumerate(sh.subpaths):
                        # Draw handles for active node or all nodes of selected shape in Node mode
                        for nd_i, nd in enumerate(sp.nodes):
                            is_active = self._active_node == (sh.id, sp_i, nd_i)
                            if is_active or (is_sel and self._tool == "node" and len(sp.nodes) <= 60):
                                hpen = QPen(secondary, 1.1 * inv_z)
                                p.setPen(hpen)
                                if nd.has_in:
                                    p.drawLine(QPointF(nd.x, nd.y), QPointF(nd.in_x, nd.in_y))
                                    p.setBrush(QColor("#FFFFFF"))
                                    p.drawEllipse(QPointF(nd.in_x, nd.in_y), 2.8 * inv_z, 2.8 * inv_z)
                                if nd.has_out:
                                    p.drawLine(QPointF(nd.x, nd.y), QPointF(nd.out_x, nd.out_y))
                                    p.setBrush(QColor("#FFFFFF"))
                                    p.drawEllipse(QPointF(nd.out_x, nd.out_y), 2.8 * inv_z, 2.8 * inv_z)

                            # Anchor dot/square
                            p.setPen(QPen(accent if is_active else QColor("#0F172A"), 1.2 * inv_z))
                            p.setBrush(accent if is_active else QColor("#FFFFFF"))
                            if nd.kind == "corner":
                                p.drawRect(QRectF(nd.x - node_r, nd.y - node_r, node_r * 2, node_r * 2))
                            else:
                                p.drawEllipse(QPointF(nd.x, nd.y), node_r, node_r)
        p.restore()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 4.0)
        pal = theme.current()

        # Studio pasteboard surround
        p.fillRect(self.rect(), QColor(pal.pasteboard))
        dr = self._doc_rect_in_view()

        # Subtle artboard drop shadow
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 72 if pal.dark else 26))
        p.drawRoundedRect(dr.adjusted(4, 6, 4, 6), 4.0, 4.0)

        # Clip content strictly inside artboard
        p.save()
        p.setClipRect(dr)

        if self._preview_mode == "original":
            self._draw_checkerboard(p, dr, pal.dark)
            p.drawPixmap(dr, self._src_pixmap, QRectF(self._src_pixmap.rect()))

        elif self._preview_mode == "trace":
            p.fillRect(dr, QColor("#FFFFFF"))
            if self._show_laser_preview and self._laser_pixmap is not None:
                p.drawPixmap(dr, self._laser_pixmap, QRectF(self._laser_pixmap.rect()))
            else:
                self._draw_vector_layers(p, opacity=1.0)

        elif self._preview_mode == "overlay":
            self._draw_checkerboard(p, dr, pal.dark)
            p.drawPixmap(dr, self._src_pixmap, QRectF(self._src_pixmap.rect()))
            if self._show_laser_preview and self._laser_pixmap is not None:
                p.setOpacity(self._overlay_opacity)
                p.drawPixmap(dr, self._laser_pixmap, QRectF(self._laser_pixmap.rect()))
                p.setOpacity(1.0)
            else:
                self._draw_vector_layers(p, opacity=self._overlay_opacity)

        elif self._preview_mode == "split":
            sx = self._split_x_in_view()
            left_clip = QRectF(dr.left(), dr.top(), max(0.0, sx - dr.left()), dr.height())
            right_clip = QRectF(sx, dr.top(), max(0.0, dr.right() - sx), dr.height())

            # Left: Original
            p.save()
            p.setClipRect(left_clip)
            self._draw_checkerboard(p, dr, pal.dark)
            p.drawPixmap(dr, self._src_pixmap, QRectF(self._src_pixmap.rect()))
            p.restore()

            # Right: Traced Vector
            p.save()
            p.setClipRect(right_clip)
            p.fillRect(dr, QColor("#FFFFFF"))
            if self._show_laser_preview and self._laser_pixmap is not None:
                p.drawPixmap(dr, self._laser_pixmap, QRectF(self._laser_pixmap.rect()))
            else:
                self._draw_vector_layers(p, opacity=1.0)
            p.restore()

        elif self._preview_mode == "diff":
            if self._diff_pixmap is not None:
                p.drawPixmap(dr, self._diff_pixmap, QRectF(self._diff_pixmap.rect()))
            else:
                p.fillRect(dr, QColor("#181C24"))
                p.drawPixmap(dr, self._src_pixmap, QRectF(self._src_pixmap.rect()))

        # Selective Brush Mask Overlay
        if self._mask_overlay_pixmap is not None and self._preview_mode != "original":
            p.drawPixmap(dr, self._mask_overlay_pixmap, QRectF(self._mask_overlay_pixmap.rect()))

        # Selective Region Box Overlay
        active_reg: QRectF | None = self._temp_region
        if active_reg is None and self._region_rect is not None:
            rx, ry, rw, rh = self._region_rect
            active_reg = QRectF(rx, ry, rw, rh)
        if active_reg is not None:
            rv = QRectF(self.doc_to_view(active_reg.topLeft()), self.doc_to_view(active_reg.bottomRight()))
            # Dim outside selected region
            veil = QPainterPath()
            veil.addRect(dr)
            inner = QPainterPath()
            inner.addRect(rv)
            p.fillPath(veil.subtracted(inner), QColor(0, 0, 0, 88))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor("#FFFFFF"), 2.0))
            p.drawRect(rv)
            dash_pen = QPen(QColor(pal.accent), 1.6, Qt.PenStyle.DashLine)
            p.setPen(dash_pen)
            p.drawRect(rv)

        p.restore()

        # Crisp Artboard Frame
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(pal.border_strong), 1.0))
        p.drawRect(dr)

        # Selection highlights, anchor nodes & Bézier handles
        self._draw_selection_and_nodes(p, pal)

        # Split comparison divider handle + badges
        if self._preview_mode == "split":
            sx = self._split_x_in_view()
            p.setPen(QPen(QColor(pal.accent), 2.0))
            p.drawLine(QPointF(sx, dr.top()), QPointF(sx, dr.bottom()))
            cy = dr.center().y()
            p.setBrush(QColor(pal.panel))
            p.setPen(QPen(QColor(pal.accent), 2.0))
            p.drawEllipse(QPointF(sx, cy), 13.0, 13.0)
            p.setPen(QColor(pal.text))
            f_sym = QFont(self.font())
            f_sym.setBold(True)
            f_sym.setPointSize(8)
            p.setFont(f_sym)
            p.drawText(QRectF(sx - 13, cy - 10, 26, 20), Qt.AlignmentFlag.AlignCenter, "◀▶")
            self._draw_hud_pill(p, QPointF(dr.left() + 10, dr.top() + 10), "ORIGINAL", pal)
            self._draw_hud_pill(p, QPointF(dr.right() - 72, dr.top() + 10), "TRACE", pal)

        elif self._preview_mode == "diff":
            self._draw_hud_pill(
                p,
                QPointF(12.0, self.height() - 34.0),
                "Match: Teal  ·  Missed: Magenta  ·  Extra: Amber",
                pal,
            )

        # Brush cursor circle when painting include/exclude mask
        if self._tool in ("brush_include", "brush_exclude") and self._cursor_doc is not None and self.underMouse():
            vp = self.doc_to_view(self._cursor_doc)
            rad_v = max(4.0, self._brush_radius * self._zoom)
            bc = QColor("#22D3A8") if self._tool == "brush_include" else QColor("#F43F5E")
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(bc, 1.6))
            p.drawEllipse(vp, rad_v, rad_v)

        p.end()

    def _draw_hud_pill(self, p: QPainter, top_left: QPointF, text: str, pal: theme.ThemeSpec) -> None:
        f = QFont(self.font())
        f.setPointSize(8)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 16
        rect = QRectF(top_left.x(), top_left.y(), float(tw), 22.0)
        bg = QColor(pal.panel)
        bg.setAlpha(215)
        p.setBrush(bg)
        p.setPen(QPen(QColor(pal.border_strong), 1.0))
        p.drawRoundedRect(rect, 11.0, 11.0)
        p.setPen(QColor(pal.text))
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


# ============================================================================
# Dedicated Trace Studio Window
# ============================================================================
class TraceStudioDialog(QDialog):
    """Dedicated precision vectorization studio window for LaserCraft Studio."""

    traceApplied = pyqtSignal(list, str, bool)  # (layers, result_mode, open_in_laser)

    def __init__(
        self,
        source_rgba: np.ndarray,
        *,
        source_name: str = "Image",
        source_layer_id: str | None = None,
        controller: DocumentController | None = None,
        tasks: TaskManager | None = None,
        dpi: float = 96.0,
        initial_mode: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Trace Studio — {source_name}")
        self.setWindowFlags(
            self.windowFlags()
            | Qt.WindowType.Window
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.resize(1280, 820)
        self.setMinimumSize(980, 640)

        self._src_rgba = np.ascontiguousarray(source_rgba)
        self._img_h, self._img_w = self._src_rgba.shape[:2]
        self._source_name = source_name
        self._source_layer_id = source_layer_id
        self._ctrl = controller
        self._tasks = tasks
        self._dpi = max(1.0, float(dpi))

        self._active_mode: str = (
            initial_mode if initial_mode in {m.key for m in STUDIO_TRACE_MODES} else "outlines"
        )
        self._bg_color_hex: str = "#FFFFFF"
        self._include_colors: list[str] = []
        self._exclude_colors: list[str] = []
        self._pick_target: str = "include"  # include | exclude | bg

        self._layers: list[VectorLayer] = []
        self._last_svg: str = ""
        self._last_stats: dict[str, Any] = {}
        self._last_accuracy: float = 0.0
        self._last_was_scaled_preview: bool = False
        self._has_manual_edits: bool = False

        # Local Undo / Redo stack for edits inside Trace Studio
        self._undo_stack: list[list[VectorLayer]] = []
        self._redo_stack: list[list[VectorLayer]] = []
        self._last_committed_layers: list[VectorLayer] = []

        # Async background preview orchestration
        self._active_handle: TaskHandle | None = None
        self._trace_seq: int = 0
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(170)
        self._debounce.timeout.connect(self._run_trace_async)

        self._build_ui()
        self._bind_shortcuts()
        self._sync_mode_visibility()
        self._update_result_hint()
        self._update_undo_buttons()

        # Run initial live trace synchronously for fast images, asynchronously for huge images
        if max(self._img_w, self._img_h) <= 720 or self._tasks is None:
            self.run_trace_sync(full_res=False)
        else:
            self._schedule_trace()

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # === TOP STUDIO HEADER BAR ===
        top_bar = QFrame()
        top_bar.setObjectName("StudioTopBar")
        top_bar.setFixedHeight(48)
        tb = QHBoxLayout(top_bar)
        tb.setContentsMargins(12, 6, 12, 6)
        tb.setSpacing(10)

        # Brand title + source info
        lbl_icon = QLabel()
        lbl_icon.setPixmap(icons.icon("ws_trace").pixmap(18, 18))
        tb.addWidget(lbl_icon)

        title_lbl = QLabel("Trace Studio")
        title_lbl.setObjectName("StudioTitle")
        f_t = title_lbl.font()
        f_t.setBold(True)
        f_t.setPointSizeF(f_t.pointSizeF() + 1.0)
        title_lbl.setFont(f_t)
        tb.addWidget(title_lbl)

        mm_w = (self._img_w / self._dpi) * 25.4
        mm_h = (self._img_h / self._dpi) * 25.4
        self.lbl_source_meta = QLabel(
            f"{self._source_name}  ·  {self._img_w}×{self._img_h} px ({mm_w:.1f}×{mm_h:.1f} mm)"
        )
        self.lbl_source_meta.setObjectName("MutedLabel")
        tb.addWidget(self.lbl_source_meta)

        self.lbl_progress = QLabel("")
        self.lbl_progress.setObjectName("AccentBadge")
        self.lbl_progress.hide()
        tb.addWidget(self.lbl_progress)

        tb.addStretch(1)

        # Instant Preview Mode Switcher
        self.seg_preview = SegmentedControl(
            [
                ("Original", "original"),
                ("Trace", "trace"),
                ("Overlay", "overlay"),
                ("Split", "split"),
                ("Diff", "diff"),
            ],
            current="overlay",
        )
        self.seg_preview.setMinimumWidth(330)
        self.seg_preview.valueChanged.connect(self._on_preview_mode_changed)
        tb.addWidget(self.seg_preview)

        # Inline Overlay Opacity control (visible only in Overlay mode)
        self.overlay_opacity_wrap = QWidget()
        o_lay = QHBoxLayout(self.overlay_opacity_wrap)
        o_lay.setContentsMargins(4, 0, 0, 0)
        o_lay.setSpacing(5)
        o_lay.addWidget(QLabel("Opacity"))
        self.sl_overlay_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_overlay_opacity.setRange(10, 100)
        self.sl_overlay_opacity.setValue(88)
        self.sl_overlay_opacity.setFixedWidth(74)
        self.sl_overlay_opacity.valueChanged.connect(
            lambda v: self.canvas.set_overlay_opacity(v / 100.0)
        )
        o_lay.addWidget(self.sl_overlay_opacity)
        tb.addWidget(self.overlay_opacity_wrap)

        self.btn_show_nodes = QToolButton()
        self.btn_show_nodes.setIcon(icons.icon("node"))
        self.btn_show_nodes.setCheckable(True)
        self.btn_show_nodes.setChecked(True)
        self.btn_show_nodes.setToolTip("Show / hide anchor nodes on selected paths")
        self.btn_show_nodes.toggled.connect(lambda c: self.canvas.set_show_nodes(c))
        tb.addWidget(self.btn_show_nodes)

        tb.addStretch(1)

        # Local Undo / Redo
        self.btn_undo = QToolButton()
        self.btn_undo.setIcon(icons.icon("undo"))
        self.btn_undo.setToolTip("Undo trace edit (Ctrl+Z)")
        self.btn_undo.clicked.connect(self.undo)
        tb.addWidget(self.btn_undo)

        self.btn_redo = QToolButton()
        self.btn_redo.setIcon(icons.icon("redo"))
        self.btn_redo.setToolTip("Redo trace edit (Ctrl+Shift+Z)")
        self.btn_redo.clicked.connect(self.redo)
        tb.addWidget(self.btn_redo)

        # Zoom controls
        btn_zout = QToolButton()
        btn_zout.setIcon(icons.icon("zoom_out"))
        btn_zout.setToolTip("Zoom Out (-)")
        btn_zout.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom_factor() / 1.25))
        tb.addWidget(btn_zout)

        self.btn_zoom_pct = QPushButton("100%")
        self.btn_zoom_pct.setFixedWidth(54)
        self.btn_zoom_pct.setToolTip("Reset zoom to 100%")
        self.btn_zoom_pct.clicked.connect(lambda: self.canvas.set_zoom(1.0))
        tb.addWidget(self.btn_zoom_pct)

        btn_zin = QToolButton()
        btn_zin.setIcon(icons.icon("zoom_in"))
        btn_zin.setToolTip("Zoom In (+)")
        btn_zin.clicked.connect(lambda: self.canvas.set_zoom(self.canvas.zoom_factor() * 1.25))
        tb.addWidget(btn_zin)

        btn_fit = QToolButton()
        btn_fit.setIcon(icons.icon("fit"))
        btn_fit.setToolTip("Fit to View (0)")
        btn_fit.clicked.connect(lambda: self.canvas.fit_view())
        tb.addWidget(btn_fit)

        root.addWidget(top_bar)

        # === MAIN WORKSPACE BODY (Left Tool Strip | Spacious Canvas | Right Settings Panel) ===
        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)

        # --- Left Compact Editing Tool Rail (46px) ---
        tool_rail = QFrame()
        tool_rail.setObjectName("StudioToolRail")
        tool_rail.setFixedWidth(48)
        tr_lay = QVBoxLayout(tool_rail)
        tr_lay.setContentsMargins(5, 10, 5, 10)
        tr_lay.setSpacing(6)

        self._tool_group = QButtonGroup(self)
        self._tool_group.setExclusive(True)
        self._tool_buttons: dict[str, QToolButton] = {}
        tools_spec = [
            ("select", "select", "Select Path (V) — click to select or delete paths"),
            ("node", "direct_select", "Edit Nodes (A) — drag nodes/handles, double-click segment to add"),
            ("region", "marquee_rect", "Region Box (M) — trace only inside drawn rectangle"),
            ("brush_include", "brush", "Include Mask Brush (B) — paint areas to include"),
            ("brush_exclude", "eraser", "Exclude Mask Brush (E) — paint areas to exclude"),
            ("pick_color", "eyedropper", "Pick Color (I) — sample color to include/exclude/background"),
            ("hand", "hand", "Hand / Pan (H) — drag viewport"),
            ("zoom", "zoom", "Zoom Tool (Z) — click to zoom in, Alt+click out"),
        ]
        for tid, ic_name, tip in tools_spec:
            b = QToolButton()
            b.setObjectName("ToolRailBtn")
            b.setIcon(icons.icon(ic_name))
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(36, 36)
            b.setCheckable(True)
            b.setToolTip(tip)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, t=tid: self.set_active_tool(t))
            self._tool_group.addButton(b)
            self._tool_buttons[tid] = b
            tr_lay.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
        tr_lay.addStretch(1)
        body_lay.addWidget(tool_rail)

        # --- Center Viewport + Live Telemetry Footer ---
        center_col = QWidget()
        cc_lay = QVBoxLayout(center_col)
        cc_lay.setContentsMargins(0, 0, 0, 0)
        cc_lay.setSpacing(0)

        self.canvas = TraceStudioCanvas(self._src_rgba)
        self.canvas.zoomChanged.connect(lambda z: self.btn_zoom_pct.setText(f"{int(round(z * 100))}%"))
        self.canvas.selectionChanged.connect(self._refresh_selection_inspector)
        self.canvas.layersEdited.connect(self._on_canvas_direct_edit)
        self.canvas.regionChanged.connect(self._on_selective_changed)
        self.canvas.maskChanged.connect(self._on_selective_changed)
        self.canvas.colorPicked.connect(self._on_color_picked)
        self.canvas.toolHintChanged.connect(lambda txt: self.lbl_tool_hint.setText(txt))
        cc_lay.addWidget(self.canvas, 1)

        # Bottom Telemetry Strip
        status_bar = QFrame()
        status_bar.setObjectName("StudioStatusBar")
        status_bar.setFixedHeight(28)
        sb_lay = QHBoxLayout(status_bar)
        sb_lay.setContentsMargins(12, 2, 12, 2)
        sb_lay.setSpacing(12)

        self.lbl_tool_hint = QLabel("Click a path to select · Shift+Click multi-select · Delete to remove")
        self.lbl_tool_hint.setObjectName("MutedLabel")
        sb_lay.addWidget(self.lbl_tool_hint, 1)

        self.lbl_telemetry = QLabel("Ready")
        self.lbl_telemetry.setObjectName("MutedLabel")
        sb_lay.addWidget(self.lbl_telemetry)
        cc_lay.addWidget(status_bar)

        body_lay.addWidget(center_col, 1)

        # --- Right Clean Settings & Result Panel (344px) ---
        right_panel = QFrame()
        right_panel.setObjectName("StudioSidePanel")
        right_panel.setFixedWidth(348)
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(0, 0, 0, 0)
        rp_lay.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_inner = QWidget()
        self._right_lay = QVBoxLayout(scroll_inner)
        self._right_lay.setContentsMargins(12, 10, 12, 12)
        self._right_lay.setSpacing(10)

        # 1. Visual Tracing Mode Selector (compact 2-col cards)
        lbl_m = QLabel("Tracing Mode")
        lbl_m.setObjectName("SectionHeading")
        self._right_lay.addWidget(lbl_m)

        mode_grid = QGridLayout()
        mode_grid.setContentsMargins(0, 0, 0, 0)
        mode_grid.setSpacing(6)
        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_cards: dict[str, TraceModeCard] = {}
        for i, spec in enumerate(STUDIO_TRACE_MODES):
            card = TraceModeCard(spec)
            card.setChecked(spec.key == self._active_mode)
            card.clicked.connect(lambda _=False, k=spec.key: self.set_trace_mode(k))
            self._mode_group.addButton(card)
            self._mode_cards[spec.key] = card
            row, col = divmod(i, 2)
            # Last odd card spans both columns cleanly
            if i == len(STUDIO_TRACE_MODES) - 1 and len(STUDIO_TRACE_MODES) % 2 == 1:
                mode_grid.addWidget(card, row, 0, 1, 2)
            else:
                mode_grid.addWidget(card, row, col)
        self._right_lay.addLayout(mode_grid)

        self.lbl_mode_desc = hint("")
        self._right_lay.addWidget(self.lbl_mode_desc)

        # 2. Core Intuitive Controls (always visible, minimal)
        lbl_basic = QLabel("Core Controls")
        lbl_basic.setObjectName("SectionHeading")
        self._right_lay.addWidget(lbl_basic)

        self.sl_detail = SliderRow("Detail", 10, 100, 72, suffix="%")
        self.sl_smooth = SliderRow("Smoothness", 0.0, 1.34, 0.85, decimals=2)
        self.sl_noise = SliderRow("Noise Filter", 0, 30, 4, suffix=" px")
        self.sl_colors = SliderRow("Colors", 2, 24, 6)
        self.sl_color_merge = SliderRow("Color Merge", 0, 40, 16)

        for sl in (self.sl_detail, self.sl_smooth, self.sl_noise, self.sl_colors, self.sl_color_merge):
            self._right_lay.addWidget(sl)
            sl.valueChanged.connect(self._on_param_changed)

        # Background handling row (always clean & non-destructive)
        bg_row = QHBoxLayout()
        bg_row.setSpacing(6)
        bg_row.addWidget(QLabel("Background"))
        self.cmb_bg_mode = combo(
            [
                ("Auto-Detect", "auto"),
                ("Ignore Transparent", "transparent"),
                ("Remove Background", "remove"),
                ("Pick Background Color", "color"),
                ("Foreground Only", "foreground"),
                ("Preserve Background", "preserve"),
            ],
            "auto",
            on_change=self._on_bg_mode_changed,
        )
        bg_row.addWidget(self.cmb_bg_mode, 1)
        self._right_lay.addLayout(bg_row)

        # Contextual background color picker (shown ONLY when bg_mode == "color")
        self.bg_color_wrap = QWidget()
        bc_lay = QVBoxLayout(self.bg_color_wrap)
        bc_lay.setContentsMargins(0, 2, 0, 2)
        bc_lay.setSpacing(4)
        bc_top = QHBoxLayout()
        bc_top.setSpacing(6)
        self.btn_bg_swatch = QPushButton("  #FFFFFF")
        self.btn_bg_swatch.clicked.connect(self._choose_bg_color_dialog)
        self.btn_bg_pick = button("Eyedrop", "eyedropper", lambda: self._activate_eyedropper("bg"))
        bc_top.addWidget(self.btn_bg_swatch, 1)
        bc_top.addWidget(self.btn_bg_pick)
        bc_lay.addLayout(bc_top)
        self.sl_bg_tol = SliderRow("BG Tolerance", 5, 100, 32)
        self.sl_bg_tol.valueChanged.connect(self._on_param_changed)
        bc_lay.addWidget(self.sl_bg_tol)
        self._right_lay.addWidget(self.bg_color_wrap)

        # 3. Contextual Selected Path / Node Editing Card (hidden until a path is selected!)
        self.selection_card = QFrame()
        self.selection_card.setObjectName("StudioContextCard")
        sc_lay = QVBoxLayout(self.selection_card)
        sc_lay.setContentsMargins(10, 8, 10, 8)
        sc_lay.setSpacing(6)

        self.lbl_sel_title = QLabel("Selected Path")
        self.lbl_sel_title.setObjectName("SectionHeading")
        sc_lay.addWidget(self.lbl_sel_title)

        row_ops1 = QHBoxLayout()
        row_ops1.setSpacing(4)
        self.btn_path_smooth = button("Smooth", "node_smooth", self._op_smooth_selected)
        self.btn_path_simplify = button("Simplify", "path_cleanup", self._op_simplify_selected)
        self.btn_path_reverse = button("Reverse", "swap", self._op_reverse_selected)
        row_ops1.addWidget(self.btn_path_smooth)
        row_ops1.addWidget(self.btn_path_simplify)
        row_ops1.addWidget(self.btn_path_reverse)
        sc_lay.addLayout(row_ops1)

        row_ops2 = QHBoxLayout()
        row_ops2.setSpacing(4)
        self.btn_path_join = button("Join", "path_join", self._op_join_selected)
        self.btn_path_split = button("Split Node", "path_split", self._op_split_selected_node)
        self.btn_path_delete = button("Delete", "trash", self._op_delete_selected)
        row_ops2.addWidget(self.btn_path_join)
        row_ops2.addWidget(self.btn_path_split)
        row_ops2.addWidget(self.btn_path_delete)
        sc_lay.addLayout(row_ops2)

        # Node corner/smooth buttons (shown when a specific node is active)
        self.node_kind_wrap = QWidget()
        nk_lay = QHBoxLayout(self.node_kind_wrap)
        nk_lay.setContentsMargins(0, 0, 0, 0)
        nk_lay.setSpacing(4)
        self.btn_node_corner = button("Corner", "node_corner", lambda: self._op_node_kind("corner"))
        self.btn_node_smooth = button("Smooth Pt", "node_smooth", lambda: self._op_node_kind("smooth"))
        self.btn_node_del = button("Del Node", "node_delete", self._op_delete_active_node)
        nk_lay.addWidget(self.btn_node_corner)
        nk_lay.addWidget(self.btn_node_smooth)
        nk_lay.addWidget(self.btn_node_del)
        sc_lay.addWidget(self.node_kind_wrap)

        # Fill / Stroke quick editors for selected path(s)
        row_style = QHBoxLayout()
        row_style.setSpacing(5)
        self.btn_sel_fill = QPushButton("Fill")
        self.btn_sel_fill.clicked.connect(self._edit_selected_fill)
        self.btn_sel_stroke = QPushButton("Stroke")
        self.btn_sel_stroke.clicked.connect(self._edit_selected_stroke)
        self.sp_sel_stroke_w = QDoubleSpinBox()
        self.sp_sel_stroke_w.setObjectName("CleanSpin")
        self.sp_sel_stroke_w.setRange(0.0, 24.0)
        self.sp_sel_stroke_w.setSingleStep(0.25)
        self.sp_sel_stroke_w.setSuffix(" px")
        self.sp_sel_stroke_w.setFixedWidth(74)
        self.sp_sel_stroke_w.valueChanged.connect(self._edit_selected_stroke_width)
        row_style.addWidget(self.btn_sel_fill, 1)
        row_style.addWidget(self.btn_sel_stroke, 1)
        row_style.addWidget(self.sp_sel_stroke_w)
        sc_lay.addLayout(row_style)

        self.selection_card.hide()
        self._right_lay.addWidget(self.selection_card)

        # 4. Collapsible: Selective Tracing (collapsed by default)
        self.sec_selective = CollapsibleSection("Selective Tracing", expanded=False)
        sel_btns = hbox(
            button("Region Box", "marquee_rect", lambda: self.set_active_tool("region")),
            button("Include", "brush", lambda: self.set_active_tool("brush_include")),
            button("Exclude", "eraser", lambda: self.set_active_tool("brush_exclude")),
            spacing=4,
        )
        self.sec_selective.addLayout(sel_btns)
        self.sl_brush_size = SliderRow("Brush Size", 4, 120, int(round(self.canvas._brush_radius)), suffix=" px")
        self.sl_brush_size.valueChanged.connect(lambda v: self.canvas.set_brush_radius(v))
        self.sec_selective.addWidget(self.sl_brush_size)

        col_pick_row = hbox(
            button("+ Include Color", "eyedropper", lambda: self._activate_eyedropper("include")),
            button("- Exclude Color", "eyedropper", lambda: self._activate_eyedropper("exclude")),
            spacing=4,
        )
        self.sec_selective.addLayout(col_pick_row)
        self.sl_color_tol = SliderRow("Color Tolerance", 8, 90, 36)
        self.sl_color_tol.valueChanged.connect(self._on_param_changed)
        self.sec_selective.addWidget(self.sl_color_tol)

        self.lbl_selective_summary = hint("Tracing entire image.")
        self.sec_selective.addWidget(self.lbl_selective_summary)

        self.btn_clear_selective = button("Clear Region, Mask & Color Filters", "refresh", self._clear_all_selective)
        self.sec_selective.addWidget(self.btn_clear_selective)
        self._right_lay.addWidget(self.sec_selective)

        # 5. Collapsible: Advanced Precision Settings (collapsed by default)
        self.sec_advanced = CollapsibleSection("Advanced Settings", expanded=False)
        self.chk_auto_thresh = QCheckBox("Auto Threshold (Otsu)")
        self.chk_adaptive = QCheckBox("Adaptive Lighting (Sketches)")
        self.sl_thresh = SliderRow("Threshold", 1, 254, 140)
        self.sl_corner = SliderRow("Corner Preservation", 0.0, 1.0, 0.55, decimals=2)
        self.sl_simplify = SliderRow("Simplification", 0.0, 5.0, 0.8, decimals=1)
        self.sl_min_path = SliderRow("Min Path Size", 1, 40, 4, suffix=" px")
        self.sl_gap = SliderRow("Gap Closing", 0, 4, 0, suffix=" px")
        self.sl_stroke = SliderRow("Stroke Width", 0.2, 8.0, 1.2, decimals=1, suffix=" px")
        self.chk_curves = QCheckBox("Smooth Cubic Curve Fitting")
        self.chk_curves.setChecked(True)
        self.chk_shapes = QCheckBox(escape_amp("Recognize Clean Circles & Rectangles"))
        self.chk_invert = QCheckBox("Invert Foreground / Background")

        for w in (
            self.chk_auto_thresh,
            self.chk_adaptive,
            self.sl_thresh,
            self.sl_corner,
            self.sl_simplify,
            self.sl_min_path,
            self.sl_gap,
            self.sl_stroke,
            self.chk_curves,
            self.chk_shapes,
            self.chk_invert,
        ):
            self.sec_advanced.addWidget(w)
            if isinstance(w, QCheckBox):
                w.toggled.connect(self._on_param_changed)
            elif isinstance(w, SliderRow):
                w.valueChanged.connect(self._on_param_changed)
        self.chk_auto_thresh.toggled.connect(self._sync_threshold_enabled)
        self.chk_adaptive.toggled.connect(self._sync_threshold_enabled)
        self._right_lay.addWidget(self.sec_advanced)

        # 6. Collapsible: Laser Preparation (optional & transparently previewed!)
        self.sec_laser = CollapsibleSection("Laser Preparation", expanded=False)
        self.chk_laser_prep = QCheckBox("Optimize Trace for Laser Cutting")
        self.chk_laser_dedup = QCheckBox(escape_amp("Remove Duplicate & Overlapping Paths"))
        self.chk_laser_dedup.setChecked(True)
        self.chk_laser_join = QCheckBox("Join Nearby Open Endpoints")
        self.chk_laser_join.setChecked(True)
        self.chk_laser_order = QCheckBox("Optimize Inner-First Cut Order")
        self.chk_laser_order.setChecked(True)
        self.chk_laser_outline = QCheckBox("Outline-Only Hairline Cut Paths")
        self.chk_laser_preview = QCheckBox("Show Cut / Engrave / Travel Preview")

        for cb in (
            self.chk_laser_prep,
            self.chk_laser_dedup,
            self.chk_laser_join,
            self.chk_laser_order,
            self.chk_laser_outline,
        ):
            self.sec_laser.addWidget(cb)
            cb.toggled.connect(self._on_param_changed)
        self.sec_laser.addWidget(self.chk_laser_preview)
        self.chk_laser_preview.toggled.connect(lambda c: self.canvas.set_show_laser_preview(c))

        self.lbl_laser_diag = hint("Laser check runs live on your current vector paths.")
        self.sec_laser.addWidget(self.lbl_laser_diag)
        self._right_lay.addWidget(self.sec_laser)

        self._right_lay.addStretch(1)
        scroll.setWidget(scroll_inner)
        rp_lay.addWidget(scroll, 1)

        # === PINNED NON-DESTRUCTIVE RESULT & ACTION FOOTER ===
        footer = QFrame()
        footer.setObjectName("StudioFooter")
        ft_lay = QVBoxLayout(footer)
        ft_lay.setContentsMargins(12, 10, 12, 12)
        ft_lay.setSpacing(7)

        res_row = QHBoxLayout()
        res_row.setSpacing(6)
        res_lbl = QLabel("Result")
        res_lbl.setFixedWidth(44)
        self.cmb_result = QComboBox()
        for label, key, _desc in RESULT_MODES:
            self.cmb_result.addItem(label, key)
        self.cmb_result.setCurrentIndex(0)  # Default = keep_above (non-destructive!)
        self.cmb_result.currentIndexChanged.connect(self._update_result_hint)
        res_row.addWidget(res_lbl)
        res_row.addWidget(self.cmb_result, 1)
        ft_lay.addLayout(res_row)

        self.lbl_result_hint = hint("")
        ft_lay.addWidget(self.lbl_result_hint)

        # Clean uncluttered action row
        act_row1 = QHBoxLayout()
        act_row1.setSpacing(6)
        self.btn_export_svg = button("Export SVG", "export", self.export_svg_dialog)
        self.btn_send_laser = button("Send to Laser", "ws_laser", lambda: self.apply_trace(open_in_laser=True))
        act_row1.addWidget(self.btn_export_svg, 1)
        act_row1.addWidget(self.btn_send_laser, 1)
        ft_lay.addLayout(act_row1)

        act_row2 = QHBoxLayout()
        act_row2.setSpacing(6)
        self.btn_cancel = button("Cancel", "close", self.reject)
        self.btn_apply = button("Apply Trace", "check", lambda: self.apply_trace(open_in_laser=False), primary=True)
        act_row2.addWidget(self.btn_cancel, 1)
        act_row2.addWidget(self.btn_apply, 2)
        ft_lay.addLayout(act_row2)

        rp_lay.addWidget(footer)
        body_lay.addWidget(right_panel)
        root.addWidget(body, 1)

        self.set_active_tool("select")
        self._apply_studio_chrome_style()

    def _apply_studio_chrome_style(self) -> None:
        pal = theme.current()
        self.setStyleSheet(
            f"""
            QFrame#StudioTopBar {{
                background: {pal.panel};
                border-bottom: 1px solid {pal.border};
            }}
            QFrame#StudioToolRail {{
                background: {pal.panel};
                border-right: 1px solid {pal.border};
            }}
            QFrame#StudioSidePanel {{
                background: {pal.panel};
                border-left: 1px solid {pal.border};
            }}
            QFrame#StudioStatusBar {{
                background: {pal.panel};
                border-top: 1px solid {pal.border};
            }}
            QFrame#StudioFooter {{
                background: {pal.panel_alt};
                border-top: 1px solid {pal.border_strong};
            }}
            QFrame#StudioContextCard {{
                background: {pal.panel_alt};
                border: 1px solid {pal.accent};
                border-radius: 8px;
            }}
            QLabel#SectionHeading {{
                color: {pal.text};
                font-weight: 600;
                font-size: 12px;
                padding-top: 2px;
            }}
            QLabel#MutedLabel {{
                color: {pal.text_dim};
                font-size: 11px;
            }}
            QLabel#AccentBadge {{
                color: {pal.accent};
                background: {theme.mix_colors(pal.panel, pal.accent, 0.16)};
                border: 1px solid {pal.accent};
                border-radius: 9px;
                padding: 2px 8px;
                font-size: 11px;
                font-weight: 600;
            }}
            QToolButton#ToolRailBtn {{
                background: transparent;
                border: 1px solid transparent;
                border-radius: 7px;
            }}
            QToolButton#ToolRailBtn:hover {{
                background: {pal.field};
                border: 1px solid {pal.border};
            }}
            QToolButton#ToolRailBtn:checked {{
                background: {theme.mix_colors(pal.panel, pal.accent, 0.22)};
                border: 1px solid {pal.accent};
            }}
            """
        )

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+Z"), self).activated.connect(self.undo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self).activated.connect(self.redo)
        QShortcut(QKeySequence("Ctrl+Y"), self).activated.connect(self.redo)
        QShortcut(QKeySequence("V"), self).activated.connect(lambda: self.set_active_tool("select"))
        QShortcut(QKeySequence("A"), self).activated.connect(lambda: self.set_active_tool("node"))
        QShortcut(QKeySequence("M"), self).activated.connect(lambda: self.set_active_tool("region"))
        QShortcut(QKeySequence("B"), self).activated.connect(lambda: self.set_active_tool("brush_include"))
        QShortcut(QKeySequence("E"), self).activated.connect(lambda: self.set_active_tool("brush_exclude"))
        QShortcut(QKeySequence("I"), self).activated.connect(lambda: self.set_active_tool("pick_color"))
        QShortcut(QKeySequence("H"), self).activated.connect(lambda: self.set_active_tool("hand"))
        QShortcut(QKeySequence("Z"), self).activated.connect(lambda: self.set_active_tool("zoom"))
        QShortcut(QKeySequence("0"), self).activated.connect(self.canvas.fit_view)
        QShortcut(QKeySequence("1"), self).activated.connect(lambda: self.set_preview_mode("original"))
        QShortcut(QKeySequence("2"), self).activated.connect(lambda: self.set_preview_mode("trace"))
        QShortcut(QKeySequence("3"), self).activated.connect(lambda: self.set_preview_mode("overlay"))
        QShortcut(QKeySequence("4"), self).activated.connect(lambda: self.set_preview_mode("split"))
        QShortcut(QKeySequence("5"), self).activated.connect(lambda: self.set_preview_mode("diff"))

    # ------------------------------------------------------------------
    # Mode, Preview & Parameter Building
    # ------------------------------------------------------------------
    def set_active_tool(self, tool_id: str) -> None:
        if tool_id in self._tool_buttons:
            self._tool_buttons[tool_id].setChecked(True)
        self.canvas.set_tool(tool_id)

    def set_preview_mode(self, mode: str) -> None:
        self.seg_preview.setValue(mode)
        self._on_preview_mode_changed(mode)

    def _on_preview_mode_changed(self, mode: str) -> None:
        self.canvas.set_preview_mode(str(mode))
        self.overlay_opacity_wrap.setVisible(mode == "overlay")
        if mode == "diff" and self._layers:
            self._refresh_diff_map()

    def set_trace_mode(self, mode_key: str) -> None:
        if mode_key not in self._mode_cards:
            return
        self._active_mode = mode_key
        self._mode_cards[mode_key].setChecked(True)
        self._sync_mode_visibility()
        self._schedule_trace()

    def _sync_mode_visibility(self) -> None:
        is_color = self._active_mode in _COLOR_MODES
        self.sl_colors.setVisible(is_color)
        self.sl_color_merge.setVisible(is_color)
        spec = next((s for s in STUDIO_TRACE_MODES if s.key == self._active_mode), None)
        if spec is not None:
            self.lbl_mode_desc.setText(spec.subtitle)
        bg_mode = str(self.cmb_bg_mode.currentData() or "auto")
        self.bg_color_wrap.setVisible(bg_mode == "color")
        self._sync_threshold_enabled()

    def _sync_threshold_enabled(self) -> None:
        auto_on = self.chk_auto_thresh.isChecked() or self.chk_adaptive.isChecked()
        self.sl_thresh.setEnabled(not auto_on)

    def _on_bg_mode_changed(self) -> None:
        bg_mode = str(self.cmb_bg_mode.currentData() or "auto")
        self.bg_color_wrap.setVisible(bg_mode == "color")
        self._on_param_changed()

    def _update_result_hint(self) -> None:
        key = str(self.cmb_result.currentData() or "keep_above")
        for _lbl, k, desc in RESULT_MODES:
            if k == key:
                self.lbl_result_hint.setText(desc)
                return

    def build_params(self, *, full_res: bool = False) -> TraceParams:
        bg_mode = str(self.cmb_bg_mode.currentData() or "auto")
        preview_dim = None
        if not full_res and max(self._img_w, self._img_h) > 960:
            preview_dim = 840
        return TraceParams(
            mode=self._active_mode,
            threshold=self.sl_thresh.int_value(),
            detail_level=self.sl_detail.value() / 100.0,
            num_colors=self.sl_colors.int_value(),
            noise_filter=self.sl_noise.int_value(),
            smoothing=self.sl_smooth.value(),
            corner_preservation=self.sl_corner.value(),
            min_path_size=self.sl_min_path.value(),
            curve_fitting=self.chk_curves.isChecked(),
            simplification=self.sl_simplify.value(),
            stroke_width=self.sl_stroke.value(),
            invert=self.chk_invert.isChecked(),
            remove_bg_first=(bg_mode == "remove"),
            cleanup_paths=True,
            auto_threshold=self.chk_auto_thresh.isChecked(),
            adaptive_threshold=self.chk_adaptive.isChecked(),
            bg_mode=bg_mode,
            bg_color=self._bg_color_hex if bg_mode == "color" else None,
            bg_tolerance=self.sl_bg_tol.int_value(),
            color_merge_tol=self.sl_color_merge.value(),
            gap_closing=self.sl_gap.int_value(),
            recognize_shapes=self.chk_shapes.isChecked(),
            include_colors=tuple(self._include_colors),
            exclude_colors=tuple(self._exclude_colors),
            color_tolerance=self.sl_color_tol.int_value(),
            region_rect=self.canvas.region_rect(),
            region_mask=self.canvas.region_mask(),
            preview_max_dim=preview_dim,
            laser_prep=self.chk_laser_prep.isChecked(),
            laser_dedup=self.chk_laser_dedup.isChecked(),
            laser_join_open=self.chk_laser_join.isChecked(),
            laser_order_paths=self.chk_laser_order.isChecked(),
            laser_outline_only=self.chk_laser_outline.isChecked(),
        )

    def _on_param_changed(self, *_args) -> None:
        self._schedule_trace()

    def _schedule_trace(self) -> None:
        self._debounce.start()

    # ------------------------------------------------------------------
    # Fast Responsive Tracing Execution (Debounced + Cancellable)
    # ------------------------------------------------------------------
    def run_trace_sync(self, *, full_res: bool = False) -> list[VectorLayer]:
        """Run tracing synchronously and refresh the studio preview immediately."""
        self._debounce.stop()
        if self._active_handle is not None:
            self._active_handle.cancel()
            self._active_handle = None
        params = self.build_params(full_res=full_res)
        layers, svg_str, stats = trace_image(self._src_rgba, params)
        self._apply_trace_result(layers, svg_str, stats)
        return layers

    def _run_trace_async(self) -> None:
        if self._tasks is None:
            self.run_trace_sync(full_res=False)
            return

        if self._active_handle is not None:
            self._active_handle.cancel()
            self._active_handle = None

        self._trace_seq += 1
        seq = self._trace_seq
        params = self.build_params(full_res=False)
        rgba = self._src_rgba
        self.lbl_progress.setText("Tracing…")
        self.lbl_progress.show()

        def _work(progress=None, token=None):
            return trace_image(rgba, params, progress=progress, token=token)

        def _done(result):
            if seq != self._trace_seq:
                return
            self._active_handle = None
            self.lbl_progress.hide()
            layers, svg_str, stats = result
            self._apply_trace_result(layers, svg_str, stats)

        def _err(_msg):
            if seq == self._trace_seq:
                self._active_handle = None
                self.lbl_progress.hide()

        def _prog(frac: float, text: str) -> None:
            if seq == self._trace_seq:
                pct = int(round(max(0.0, min(1.0, frac)) * 100))
                self.lbl_progress.setText(f"{text or 'Tracing'} {pct}%")

        def _cancelled() -> None:
            if seq == self._trace_seq:
                self._active_handle = None
                self.lbl_progress.hide()

        self._active_handle = self._tasks.run(
            _work,
            label="Trace Studio Preview",
            on_done=_done,
            on_error=_err,
            on_cancel=_cancelled,
            on_progress=_prog,
        )

    def _apply_trace_result(
        self, layers: list[VectorLayer], svg_str: str, stats: dict[str, Any]
    ) -> None:
        self._layers = layers
        self._last_svg = svg_str
        self._last_stats = stats
        self._last_was_scaled_preview = bool(stats.get("scaled_preview", False))
        self._has_manual_edits = False
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._last_committed_layers = _clone_layers(self._layers)
        self._update_undo_buttons()

        self.canvas.set_layers(self._layers, preserve_selection=False)
        self._refresh_diff_map()
        self._refresh_telemetry_and_laser_diag()

    def _refresh_diff_map(self) -> None:
        try:
            diff_rgba, acc = compute_trace_difference(self._src_rgba, self._layers, max_dim=640)
            self._last_accuracy = acc
            self.canvas.set_diff_image(diff_rgba)
        except Exception:
            self._last_accuracy = 0.0
            self.canvas.set_diff_image(None)

    def _refresh_telemetry_and_laser_diag(self) -> None:
        shapes_n, sp_n, nodes_n, open_n = _count_paths_and_nodes(self._layers)
        closed_n = max(0, sp_n - open_n)
        mm_w = (self._img_w / self._dpi) * 25.4
        mm_h = (self._img_h / self._dpi) * 25.4
        parts = [
            f"{shapes_n} paths",
            f"{nodes_n} nodes",
            f"{self._last_accuracy:.1f}% match",
            f"{mm_w:.1f}×{mm_h:.1f} mm",
        ]
        if self._has_manual_edits:
            parts.append("Edited")
        self.lbl_telemetry.setText("  ·  ".join(parts))

        # Live laser diagnostics
        try:
            rep = validate_layers(self._layers)
            dups = sum(1 for i in rep.issues if i.code == "duplicate_line")
            overlaps = sum(1 for i in rep.issues if i.code in ("self_intersection", "overlap"))
            diag = (
                f"Closed: {closed_n} · Open: {open_n} · Duplicates: {dups} · "
                f"Overlaps: {overlaps} · Size: {mm_w:.1f}×{mm_h:.1f} mm"
            )
            self.lbl_laser_diag.setText(diag)
        except Exception:
            self.lbl_laser_diag.setText(f"Closed: {closed_n} · Open: {open_n}")

    # ------------------------------------------------------------------
    # Selective Tracing & Eyedropper
    # ------------------------------------------------------------------
    def _activate_eyedropper(self, target: str) -> None:
        self._pick_target = target
        self.set_active_tool("pick_color")
        labels = {
            "include": "Click image to ADD an included color filter",
            "exclude": "Click image to ADD an excluded color filter",
            "bg": "Click image to pick the Background Color to ignore",
        }
        self.lbl_tool_hint.setText(labels.get(target, "Click image to sample color"))

    def _choose_bg_color_dialog(self) -> None:
        col = QColorDialog.getColor(QColor(self._bg_color_hex), self, "Background Color")
        if col.isValid():
            self._set_bg_color(col.name().upper())

    def _set_bg_color(self, hex_col: str) -> None:
        self._bg_color_hex = hex_col.upper()
        self.btn_bg_swatch.setText(f"  {self._bg_color_hex}")
        self.btn_bg_swatch.setStyleSheet(
            f"border-left: 14px solid {self._bg_color_hex}; text-align: left; padding-left: 6px;"
        )
        self._schedule_trace()

    def _on_color_picked(self, hex_col: str) -> None:
        hx = hex_col.upper()
        if self._pick_target == "bg":
            idx = self.cmb_bg_mode.findData("color")
            if idx >= 0:
                self.cmb_bg_mode.setCurrentIndex(idx)
            self._set_bg_color(hx)
        elif self._pick_target == "exclude":
            if hx not in self._exclude_colors:
                self._exclude_colors.append(hx)
            self._on_selective_changed()
        else:
            if hx not in self._include_colors:
                self._include_colors.append(hx)
            self._on_selective_changed()

    def _on_selective_changed(self) -> None:
        bits: list[str] = []
        reg = self.canvas.region_rect()
        if reg is not None:
            bits.append(f"Box {reg[2]}×{reg[3]}")
        rm = self.canvas.region_mask()
        if rm is not None:
            has_i = bool(np.any(rm == 1))
            has_e = bool(np.any(rm == 2))
            if has_i and has_e:
                bits.append("Include+Exclude mask")
            elif has_i:
                bits.append("Include mask")
            elif has_e:
                bits.append("Exclude mask")
        if self._include_colors:
            bits.append(f"+{len(self._include_colors)} color(s)")
        if self._exclude_colors:
            bits.append(f"-{len(self._exclude_colors)} color(s)")
        self.lbl_selective_summary.setText("Active: " + " · ".join(bits) if bits else "Tracing entire image.")
        self._schedule_trace()

    def _clear_all_selective(self) -> None:
        self._include_colors.clear()
        self._exclude_colors.clear()
        self.canvas.clear_region_and_mask()
        self._on_selective_changed()

    # ------------------------------------------------------------------
    # Local Undo / Redo & Interactive Pre-Apply Path Editing
    # ------------------------------------------------------------------
    def _push_undo_snapshot(self) -> None:
        self._undo_stack.append(_clone_layers(self._layers))
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._has_manual_edits = True
        self._update_undo_buttons()

    def _update_undo_buttons(self) -> None:
        self.btn_undo.setEnabled(bool(self._undo_stack))
        self.btn_redo.setEnabled(bool(self._redo_stack))

    def undo(self) -> None:
        if not self._undo_stack:
            return
        self._redo_stack.append(_clone_layers(self._layers))
        self._layers = self._undo_stack.pop()
        self._last_committed_layers = _clone_layers(self._layers)
        self.canvas.set_layers(self._layers, preserve_selection=True)
        self._refresh_diff_map()
        self._refresh_telemetry_and_laser_diag()
        self._refresh_selection_inspector()
        self._update_undo_buttons()

    def redo(self) -> None:
        if not self._redo_stack:
            return
        self._undo_stack.append(_clone_layers(self._layers))
        self._layers = self._redo_stack.pop()
        self._last_committed_layers = _clone_layers(self._layers)
        self.canvas.set_layers(self._layers, preserve_selection=True)
        self._refresh_diff_map()
        self._refresh_telemetry_and_laser_diag()
        self._refresh_selection_inspector()
        self._update_undo_buttons()

    def _on_canvas_direct_edit(self, _label: str) -> None:
        if self._last_committed_layers:
            self._undo_stack.append(_clone_layers(self._last_committed_layers))
            if len(self._undo_stack) > 40:
                self._undo_stack.pop(0)
            self._redo_stack.clear()
        self._last_committed_layers = _clone_layers(self._layers)
        self._has_manual_edits = True
        self._refresh_diff_map()
        self._refresh_telemetry_and_laser_diag()
        self._refresh_selection_inspector()
        self._update_undo_buttons()

    def _commit_manual_mutation(self, mutate_fn) -> None:
        """Snapshot before mutating ``self._layers`` so local Undo/Redo is 100% exact."""
        self._push_undo_snapshot()
        mutate_fn()
        self._last_committed_layers = _clone_layers(self._layers)
        self.canvas.set_layers(self._layers, preserve_selection=True)
        self._refresh_diff_map()
        self._refresh_telemetry_and_laser_diag()
        self._refresh_selection_inspector()

    def _refresh_selection_inspector(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            self.selection_card.hide()
            return
        self.selection_card.show()
        total_nodes = sum(sh.node_count() for _, sh in sel)
        self.lbl_sel_title.setText(
            f"{len(sel)} Path{'s' if len(sel) != 1 else ''} Selected · {total_nodes} nodes"
        )
        node_ref = self.canvas.active_node_ref()
        self.node_kind_wrap.setVisible(node_ref is not None)
        self.btn_path_split.setEnabled(node_ref is not None)
        self.btn_path_join.setEnabled(len(sel) >= 2 or any(
            isinstance(sh, PathShape) and sum(1 for sp in sh.subpaths if not sp.closed) >= 2
            for _, sh in sel
        ))
        first_st = sel[0][1].style
        self.btn_sel_fill.setText(f"Fill: {first_st.fill or 'None'}")
        self.btn_sel_stroke.setText(f"Stroke: {first_st.stroke or 'None'}")
        self.sp_sel_stroke_w.blockSignals(True)
        self.sp_sel_stroke_w.setValue(float(first_st.stroke_width))
        self.sp_sel_stroke_w.blockSignals(False)

    def _replace_selected_shape(self, lyr: VectorLayer, old_id: str, new_sh: PathShape) -> None:
        new_sh.id = old_id
        for i, sh in enumerate(lyr.shapes):
            if sh.id == old_id:
                lyr.shapes[i] = new_sh
                return

    def _op_smooth_selected(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return

        def _do():
            for lyr, sh in sel:
                ps = sh.to_path_shape()
                sm = smooth_path(ps, iterations=1, factor=0.25)
                self._replace_selected_shape(lyr, sh.id, sm)

        self._commit_manual_mutation(_do)

    def _op_simplify_selected(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return

        def _do():
            for lyr, sh in sel:
                ps = sh.to_path_shape()
                sp = simplify_path(ps, tolerance=1.4, fit_curves=True)
                self._replace_selected_shape(lyr, sh.id, sp)

        self._commit_manual_mutation(_do)

    def _op_reverse_selected(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return

        def _do():
            for lyr, sh in sel:
                ps = sh.to_path_shape()
                rv = reverse_path(ps)
                self._replace_selected_shape(lyr, sh.id, rv)

        self._commit_manual_mutation(_do)

    def _op_join_selected(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return

        def _do():
            path_shapes = [sh.to_path_shape() for _, sh in sel]
            joined = join_path_shapes(path_shapes, tolerance=0.0)
            if joined is None:
                return
            first_lyr, first_sh = sel[0]
            joined.id = first_sh.id
            sel_ids = {sh.id for _, sh in sel}
            for lyr in self._layers:
                lyr.shapes = [sh for sh in lyr.shapes if sh.id not in sel_ids]
            first_lyr.shapes.append(joined)
            self.canvas.select_shape_ids([joined.id])

        self._commit_manual_mutation(_do)

    def _op_split_selected_node(self) -> None:
        ref = self.canvas.active_node_ref()
        if ref is None:
            return
        sh, sp_i, nd_i = ref
        from lasercraft.vector.ops import split_subpath_at_node

        def _do():
            split_subpath_at_node(sh, sp_i, nd_i)

        self._commit_manual_mutation(_do)

    def _op_node_kind(self, kind: str) -> None:
        ref = self.canvas.active_node_ref()
        if ref is None:
            return
        sh, sp_i, nd_i = ref

        def _do():
            convert_node_kind(sh, sp_i, nd_i, kind)

        self._commit_manual_mutation(_do)

    def _op_delete_active_node(self) -> None:
        ref = self.canvas.active_node_ref()
        if ref is None:
            return
        sh, sp_i, nd_i = ref

        def _do():
            delete_node(sh, sp_i, nd_i)

        self._commit_manual_mutation(_do)

    def _op_delete_selected(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return
        sel_ids = {sh.id for _, sh in sel}

        def _do():
            for lyr in self._layers:
                lyr.shapes = [sh for sh in lyr.shapes if sh.id not in sel_ids]

        self._commit_manual_mutation(_do)
        self.canvas.select_shape_ids([])

    def _edit_selected_fill(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return
        cur = sel[0][1].style.fill or "#000000"
        col = QColorDialog.getColor(QColor(cur), self, "Select Path Fill Color")
        if col.isValid():
            hx = col.name().upper()

            def _do():
                for _, sh in sel:
                    sh.style.fill = hx

            self._commit_manual_mutation(_do)

    def _edit_selected_stroke(self) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return
        cur = sel[0][1].style.stroke or "#000000"
        col = QColorDialog.getColor(QColor(cur), self, "Select Path Stroke Color")
        if col.isValid():
            hx = col.name().upper()

            def _do():
                for _, sh in sel:
                    sh.style.stroke = hx
                    if sh.style.stroke_width <= 0:
                        sh.style.stroke_width = 1.0

            self._commit_manual_mutation(_do)

    def _edit_selected_stroke_width(self, width: float) -> None:
        sel = self.canvas.selected_shapes()
        if not sel:
            return

        def _do():
            for _, sh in sel:
                sh.style.stroke_width = float(width)
                if width > 0 and not sh.style.stroke:
                    sh.style.stroke = "#000000"

        self._commit_manual_mutation(_do)

    # ------------------------------------------------------------------
    # Export SVG & Non-Destructive Finalization
    # ------------------------------------------------------------------
    def current_svg(self, *, laser_friendly: bool = False) -> str:
        return export_svg(
            float(self._img_w),
            float(self._img_h),
            self._layers,
            laser_friendly=laser_friendly or self.chk_laser_prep.isChecked(),
            precision=2,
        )

    def export_svg_dialog(self) -> str | None:
        if not self._layers or not any(lyr.shapes for lyr in self._layers):
            QMessageBox.information(self, "Export SVG", "There are no traced paths to export yet.")
            return None
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export Traced SVG",
            f"{self._source_name}_trace.svg",
            "SVG Vector (*.svg)",
        )
        if not path:
            return None
        if not path.lower().endswith(".svg"):
            path += ".svg"
        svg = self.current_svg()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(svg)
        self.lbl_tool_hint.setText(f"Exported SVG → {path}")
        return path

    def result_mode(self) -> str:
        return str(self.cmb_result.currentData() or "keep_above")

    def set_result_mode(self, mode_key: str) -> None:
        idx = self.cmb_result.findData(mode_key)
        if idx >= 0:
            self.cmb_result.setCurrentIndex(idx)

    def apply_trace(
        self,
        *,
        open_in_laser: bool = False,
        confirm_discard: bool = True,
    ) -> bool:
        """Finalize and apply the traced vectors to the active Document (non-destructive by default)."""
        # If preview was downscaled and user didn't hand-edit paths, trace at crisp full resolution!
        if self._last_was_scaled_preview and not self._has_manual_edits:
            self.run_trace_sync(full_res=True)

        non_empty = [lyr.clone(fresh_id=True) for lyr in self._layers if lyr.shapes]
        if not non_empty:
            QMessageBox.information(
                self,
                "Trace Studio",
                "No vector paths were generated with the current settings. Try adjusting Detail or Threshold.",
            )
            return False

        res_mode = self.result_mode()
        if res_mode == "discard" and confirm_discard:
            ans = QMessageBox.question(
                self,
                "Discard Original Image?",
                f"Apply the vector trace and remove the original raster layer '{self._source_name}'?\n\n"
                "You can still undo this action in the main editor with Ctrl+Z.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return False

        if self._ctrl is not None:
            self._apply_to_controller(self._ctrl, non_empty, res_mode)

        self.traceApplied.emit(non_empty, res_mode, bool(open_in_laser))
        self.accept()
        return True

    def _apply_to_controller(
        self, ctrl: DocumentController, new_layers: list[VectorLayer], res_mode: str
    ) -> None:
        doc = ctrl.doc
        with ctrl.edit(f"Trace Studio ({self._active_mode})"):
            src_hit = doc.find(self._source_layer_id) if self._source_layer_id else None
            if res_mode == "new_group":
                grp = GroupLayer(
                    name=f"Trace Group ({self._source_name})",
                    children=new_layers,
                    expanded=True,
                )
                if src_hit is not None:
                    _src_lyr, container, idx = src_hit
                    container.insert(idx + 1, grp)
                else:
                    doc.layers.append(grp)
                doc.active_id = new_layers[-1].id
            elif res_mode == "keep_above":
                if src_hit is not None:
                    _src_lyr, container, idx = src_hit
                    for offset, lyr in enumerate(new_layers, start=1):
                        container.insert(idx + offset, lyr)
                else:
                    doc.layers.extend(new_layers)
                doc.active_id = new_layers[-1].id
            elif res_mode == "keep_separate":
                doc.layers.extend(new_layers)
                doc.active_id = new_layers[-1].id
            elif res_mode in ("replace", "discard"):
                if src_hit is not None:
                    _src_lyr, container, idx = src_hit
                    container.pop(idx)
                    for offset, lyr in enumerate(new_layers):
                        container.insert(idx + offset, lyr)
                else:
                    doc.layers.extend(new_layers)
                doc.active_id = new_layers[-1].id
            else:
                doc.layers.extend(new_layers)
                doc.active_id = new_layers[-1].id

    def closeEvent(self, event) -> None:  # noqa: N802
        self._debounce.stop()
        if self._active_handle is not None:
            self._active_handle.cancel()
            self._active_handle = None
        super().closeEvent(event)
