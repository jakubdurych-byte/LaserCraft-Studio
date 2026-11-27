"""High-precision interactive graphics canvas with smooth animated zoom, pan, rulers,
grid, pixel grid, draggable guides, snapping, marching-ants selection, split comparison,
atmospheric welcome state, drag-and-drop feedback, and pluggable raster/vector tools.
"""

from __future__ import annotations

import math
import os
from typing import Any

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDropEvent,
    QFont,
    QImage,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QTransform,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, Guide, RasterLayer, VectorLayer
from lasercraft.core.render import paint_document, qimage_from_rgba
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS
from lasercraft.ui import animations, icons, preferences, theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.vector.model import Shape

RULER_SIZE = 24


class StudioCanvas(QWidget):
    """Central document viewport for LaserCraft Studio."""

    fileDropped = pyqtSignal(str)
    emptyClicked = pyqtSignal()
    newDocumentRequested = pyqtSignal()
    themeStudioRequested = pyqtSignal()
    recentFileClicked = pyqtSignal(str)
    zoomChanged = pyqtSignal(float)
    cursorMoved = pyqtSignal(int, int, tuple)  # x, y, (r, g, b, a)
    selectionShapesChanged = pyqtSignal(list)  # list[Shape]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(400, 300)

        self.controller: DocumentController | None = None
        self._tool: CanvasTool | None = None

        # Viewport transform: widget_pt = doc_pt * zoom + pan + (ruler_offset)
        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(40.0, 40.0)
        self._target_zoom: float = 1.0
        self._target_pan: QPointF = QPointF(40.0, 40.0)
        self._zoom_anim_active: bool = False
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setInterval(16)
        self._zoom_timer.timeout.connect(self._tick_smooth_zoom)

        self._space_held: bool = False
        self._panning: bool = False
        self._pan_last: QPointF = QPointF()
        self._cursor_widget: QPointF | None = None
        self._cursor_doc: QPointF | None = None

        # View options
        p = preferences.current()
        self.show_rulers: bool = p.show_rulers
        self.show_grid: bool = p.show_grid
        self.grid_spacing: int = p.grid_spacing
        self.show_pixel_grid: bool = p.show_pixel_grid
        self.show_guides: bool = p.show_guides
        self.snap_to_grid: bool = p.snap_to_grid
        self.snap_to_guides: bool = p.snap_to_guides
        self.snap_to_objects: bool = p.snap_to_objects
        self.backdrop: str = p.canvas_backdrop  # checker | white | dark | gray

        # Drag-and-drop visual feedback
        self._drag_hover: bool = False

        # Welcome screen interactive buttons & ambient clock
        self._welcome_hits: list[tuple[QRectF, str, Any]] = []
        self._hover_hit: str | None = None
        self._ambient_phase: float = 0.0
        self._ambient_timer = QTimer(self)
        self._ambient_timer.setInterval(45)
        self._ambient_timer.timeout.connect(self._tick_ambient)

        # Dragging a guide from a ruler
        self._dragging_guide: Guide | None = None

        # Split-view comparison
        self.split_enabled: bool = False
        self.split_ratio: float = 0.5
        self._split_before_qimg: QImage | None = None
        self._dragging_split: bool = False

        # Extra overlays
        self._overlay_qimg: QImage | None = None
        self._overlay_opacity: float = 1.0
        self._diagnostic_segments: list[tuple[tuple[float, float], tuple[float, float], str]] = []

        # Selected vector shapes
        self.selected_shape_ids: list[str] = []

        # Marching ants animation for raster selection
        self._ants_phase: float = 0.0
        self._selection_cache_id: int | None = None
        self._selection_contours: list[np.ndarray] = []
        self._ants_timer = QTimer(self)
        self._ants_timer.setInterval(110)
        self._ants_timer.timeout.connect(self._tick_ants)
        self._ants_timer.start()

        # Composite cache for fast cursor color readout
        self._probe_rev: int = -1
        self._probe_rgba: np.ndarray | None = None

        self._checker_dark = self._make_checker(10, True)
        self._checker_light = self._make_checker(10, False)
        self._sync_ambient_timer()

    # ------------------------------------------------------------------
    @staticmethod
    def _make_checker(tile: int = 10, dark: bool = True) -> QPixmap:
        c1 = QColor("#242730" if dark else "#e6e8ee")
        c2 = QColor("#303440" if dark else "#f7f8fb")
        pm = QPixmap(tile * 2, tile * 2)
        pm.fill(c1)
        p = QPainter(pm)
        p.fillRect(0, 0, tile, tile, c2)
        p.fillRect(tile, tile, tile, tile, c2)
        p.end()
        return pm

    @property
    def doc(self) -> Document | None:
        return self.controller.doc if self.controller else None

    @property
    def zoom(self) -> float:
        return self._zoom

    @property
    def ruler_offset(self) -> float:
        return float(RULER_SIZE) if self.show_rulers else 0.0

    def _sync_ambient_timer(self) -> None:
        """Run the subtle welcome-screen animation ONLY when empty and motion is enabled."""
        p = preferences.current()
        pal = theme.current()
        want = (
            self.doc is None
            and p.animated_welcome
            and not p.minimal_effects_mode
            and pal.background_effect != "none"
            and animations.motion_enabled()
        )
        if want and not self._ambient_timer.isActive():
            self._ambient_timer.start()
        elif not want and self._ambient_timer.isActive():
            self._ambient_timer.stop()

    def refresh_theme(self) -> None:
        self._sync_ambient_timer()
        self.update()

    def _tick_ambient(self) -> None:
        if self.doc is not None or not self.isVisible():
            self._ambient_timer.stop()
            return
        speed = max(0.3, min(2.5, preferences.current().animation_speed))
        self._ambient_phase = (self._ambient_phase + 0.018 * speed) % (math.tau * 100)
        self.update()

    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None, fit: bool = True) -> None:
        if self.controller is not None:
            for sig in (self.controller.changed, self.controller.previewChanged, self.controller.selectionChanged):
                try:
                    sig.disconnect(self._on_doc_changed)
                except TypeError:
                    pass
        self.controller = ctrl
        self.selected_shape_ids.clear()
        self._probe_rev = -1
        self._probe_rgba = None
        self._selection_cache_id = None
        self._selection_contours = []
        self._zoom_anim_active = False
        self._zoom_timer.stop()
        if ctrl is not None:
            ctrl.changed.connect(self._on_doc_changed)
            ctrl.previewChanged.connect(self.update)
            ctrl.selectionChanged.connect(self._on_doc_changed)
            if fit:
                self.fit_to_screen()
        self._sync_ambient_timer()
        self.update()

    def _on_doc_changed(self) -> None:
        self._probe_rev = -1
        self.update()

    def set_tool(self, tool: CanvasTool | None) -> None:
        if self._tool is not None:
            self._tool.deactivate()
        self._tool = tool
        if tool is not None:
            tool.activate()
            self.setCursor(tool.cursor())
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def set_selected_shapes(self, shape_ids: list[str]) -> None:
        self.selected_shape_ids = list(dict.fromkeys(shape_ids))
        self.selectionShapesChanged.emit(self.selected_shapes())
        self.update()

    def selected_shapes(self) -> list[Shape]:
        if not self.doc or not self.selected_shape_ids:
            return []
        want = set(self.selected_shape_ids)
        out: list[Shape] = []
        for layer in self.doc.all_layers():
            if isinstance(layer, VectorLayer):
                for s in layer.shapes:
                    if s.id in want:
                        out.append(s)
        return out

    def set_split_comparison(self, enabled: bool, before_rgba: np.ndarray | None = None) -> None:
        self.split_enabled = enabled
        self._split_before_qimg = qimage_from_rgba(before_rgba, premultiplied=True) if before_rgba is not None else None
        self.update()

    def set_overlay_image(self, rgba: np.ndarray | None, opacity: float = 1.0) -> None:
        self._overlay_qimg = qimage_from_rgba(rgba, premultiplied=True) if rgba is not None else None
        self._overlay_opacity = opacity
        self.update()

    def set_diagnostic_segments(self, segments: list[tuple[tuple[float, float], tuple[float, float], str]]) -> None:
        self._diagnostic_segments = segments
        self.update()

    # ------------------------------------------------------------------
    # Coordinate transforms & Snapping
    # ------------------------------------------------------------------
    def doc_to_widget(self, pt: QPointF) -> QPointF:
        r = self.ruler_offset
        return QPointF(pt.x() * self._zoom + self._pan.x() + r, pt.y() * self._zoom + self._pan.y() + r)

    def widget_to_doc(self, pt: QPointF) -> QPointF:
        r = self.ruler_offset
        return QPointF(
            (pt.x() - r - self._pan.x()) / max(self._zoom, 1e-6),
            (pt.y() - r - self._pan.y()) / max(self._zoom, 1e-6),
        )

    def doc_rect_to_widget(self, rect: QRectF) -> QRectF:
        p0 = self.doc_to_widget(rect.topLeft())
        p1 = self.doc_to_widget(rect.bottomRight())
        return QRectF(p0, p1)

    def snap_point(self, pt: QPointF, exclude_ids: set[str] | None = None) -> QPointF:
        x, y = pt.x(), pt.y()
        tol = 8.0 / max(self._zoom, 1e-4)
        best_dx, best_dy = tol, tol
        snapped_x, snapped_y = x, y

        if self.snap_to_grid and self.grid_spacing > 0:
            gx = round(x / self.grid_spacing) * self.grid_spacing
            gy = round(y / self.grid_spacing) * self.grid_spacing
            if abs(gx - x) < best_dx:
                best_dx, snapped_x = abs(gx - x), gx
            if abs(gy - y) < best_dy:
                best_dy, snapped_y = abs(gy - y), gy

        if self.doc and self.snap_to_guides and self.show_guides:
            for g in self.doc.guides:
                if g.orientation == "v" and abs(g.position - x) < best_dx:
                    best_dx, snapped_x = abs(g.position - x), g.position
                elif g.orientation == "h" and abs(g.position - y) < best_dy:
                    best_dy, snapped_y = abs(g.position - y), g.position

        if self.doc and self.snap_to_objects:
            excl = exclude_ids or set()
            xs: list[float] = [0.0, self.doc.width / 2.0, float(self.doc.width)]
            ys: list[float] = [0.0, self.doc.height / 2.0, float(self.doc.height)]
            for layer in self.doc.all_layers():
                if isinstance(layer, VectorLayer) and layer.visible:
                    for s in layer.shapes:
                        if s.id in excl or not s.visible:
                            continue
                        b = s.bounds()
                        xs.extend([b.left(), b.center().x(), b.right()])
                        ys.extend([b.top(), b.center().y(), b.bottom()])
            for cx in xs:
                if abs(cx - x) < best_dx:
                    best_dx, snapped_x = abs(cx - x), cx
            for cy in ys:
                if abs(cy - y) < best_dy:
                    best_dy, snapped_y = abs(cy - y), cy

        return QPointF(snapped_x, snapped_y)

    # ------------------------------------------------------------------
    # Smooth Animated Zoom & Fit
    # ------------------------------------------------------------------
    def _tick_smooth_zoom(self) -> None:
        if not self._zoom_anim_active:
            self._zoom_timer.stop()
            return
        alpha = min(0.45, 0.28 * preferences.current().animation_speed)
        dz = self._target_zoom - self._zoom
        dp = self._target_pan - self._pan
        if abs(dz) < 1e-3 and abs(dp.x()) < 0.35 and abs(dp.y()) < 0.35:
            self._zoom = self._target_zoom
            self._pan = QPointF(self._target_pan)
            self._zoom_anim_active = False
            self._zoom_timer.stop()
        else:
            self._zoom += dz * alpha
            self._pan = QPointF(self._pan.x() + dp.x() * alpha, self._pan.y() + dp.y() * alpha)
        self.zoomChanged.emit(self._zoom)
        self.update()

    def set_zoom(self, zoom: float, anchor_widget: QPointF | None = None, animate: bool = False) -> None:
        if not self.doc:
            return
        new_z = float(np.clip(zoom, 0.05, 64.0))
        if anchor_widget is None:
            anchor_widget = QPointF(self.width() / 2.0, self.height() / 2.0)

        r = self.ruler_offset
        base_z = self._target_zoom if self._zoom_anim_active else self._zoom
        base_pan = self._target_pan if self._zoom_anim_active else self._pan
        doc_pt = QPointF(
            (anchor_widget.x() - r - base_pan.x()) / max(base_z, 1e-6),
            (anchor_widget.y() - r - base_pan.y()) / max(base_z, 1e-6),
        )
        target_pan = QPointF(anchor_widget.x() - r - doc_pt.x() * new_z, anchor_widget.y() - r - doc_pt.y() * new_z)

        if animate and preferences.current().smooth_canvas_zoom and animations.motion_enabled():
            self._target_zoom = new_z
            self._target_pan = target_pan
            self._zoom_anim_active = True
            if not self._zoom_timer.isActive():
                self._zoom_timer.start()
        else:
            self._zoom_anim_active = False
            self._zoom_timer.stop()
            self._zoom = self._target_zoom = new_z
            self._pan = self._target_pan = target_pan
            self.zoomChanged.emit(self._zoom)
            self.update()

    def fit_to_screen(self, animate: bool = False) -> None:
        if not self.doc:
            return
        r = self.ruler_offset
        avail_w = max(80.0, self.width() - r - 72.0)
        avail_h = max(80.0, self.height() - r - 72.0)
        z = max(0.05, min(avail_w / max(1, self.doc.width), avail_h / max(1, self.doc.height), 4.0))
        pan = QPointF((self.width() - r - self.doc.width * z) / 2.0, (self.height() - r - self.doc.height * z) / 2.0)
        if animate and preferences.current().smooth_canvas_zoom and animations.motion_enabled():
            self._target_zoom = z
            self._target_pan = pan
            self._zoom_anim_active = True
            if not self._zoom_timer.isActive():
                self._zoom_timer.start()
        else:
            self._zoom_anim_active = False
            self._zoom_timer.stop()
            self._zoom = self._target_zoom = z
            self._pan = self._target_pan = pan
            self.zoomChanged.emit(self._zoom)
            self.update()

    def fit_rect(self, rect: QRectF) -> None:
        if not self.doc or rect.isEmpty():
            return
        r = self.ruler_offset
        avail_w = max(80.0, self.width() - r - 80.0)
        avail_h = max(80.0, self.height() - r - 80.0)
        z = float(np.clip(min(avail_w / max(1.0, rect.width()), avail_h / max(1.0, rect.height())), 0.05, 32.0))
        cx, cy = rect.center().x(), rect.center().y()
        self._zoom = self._target_zoom = z
        self._pan = self._target_pan = QPointF((self.width() - r) / 2.0 - cx * z, (self.height() - r) / 2.0 - cy * z)
        self.zoomChanged.emit(self._zoom)
        self.update()

    def fit_selection(self) -> None:
        if not self.doc:
            return
        shapes = self.selected_shapes()
        if shapes:
            rect = shapes[0].bounds()
            for s in shapes[1:]:
                rect = rect.united(s.bounds())
            self.fit_rect(rect)
            return
        if self.doc.selection is not None:
            pts = cv2.findNonZero((self.doc.selection > 10).astype(np.uint8))
            if pts is not None:
                x, y, w, h = cv2.boundingRect(pts)
                self.fit_rect(QRectF(x, y, w, h))
                return
        self.fit_to_screen(animate=True)

    # ------------------------------------------------------------------
    # Drag & drop files onto canvas (with visual feedback!)
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = url.toLocalFile().lower()
                    if p.endswith(".lcproj") or any(p.endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                        self._drag_hover = True
                        self.update()
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._drag_hover = False
        self.update()

    def dropEvent(self, event: QDropEvent) -> None:
        self._drag_hover = False
        self.update()
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if p.lower().endswith(".lcproj") or any(p.lower().endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                    self.fileDropped.emit(p)
                    event.acceptProposedAction()
                    return

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self.doc:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = math.pow(1.0015, delta)
        base_z = self._target_zoom if self._zoom_anim_active else self._zoom
        self.set_zoom(base_z * factor, event.position(), animate=True)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            return
        if self._tool and self._tool.key_press(event):
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning and self._tool:
                self.setCursor(self._tool.cursor())
            return
        super().keyReleaseEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        pos = event.position()
        if not self.doc:
            if event.button() == Qt.MouseButton.LeftButton:
                for rect, action, payload in self._welcome_hits:
                    if rect.contains(pos):
                        if action == "new":
                            self.newDocumentRequested.emit()
                        elif action == "open":
                            self.emptyClicked.emit()
                        elif action == "themes":
                            self.themeStudioRequested.emit()
                        elif action == "recent":
                            self.recentFileClicked.emit(str(payload))
                        return
                self.emptyClicked.emit()
            return

        # Dragging a new guide from rulers
        if self.show_rulers and event.button() == Qt.MouseButton.LeftButton:
            if pos.y() < RULER_SIZE and pos.x() > RULER_SIZE:
                doc_pt = self.widget_to_doc(pos)
                self._dragging_guide = Guide("h", doc_pt.y())
                self.show_guides = True
                self.update()
                return
            if pos.x() < RULER_SIZE and pos.y() > RULER_SIZE:
                doc_pt = self.widget_to_doc(pos)
                self._dragging_guide = Guide("v", doc_pt.x())
                self.show_guides = True
                self.update()
                return

        # Split curtain drag
        if self.split_enabled and event.button() == Qt.MouseButton.LeftButton:
            sx = self.doc_to_widget(QPointF(self.doc.width * self.split_ratio, 0)).x()
            if abs(pos.x() - sx) <= 10:
                self._dragging_split = True
                return

        # Middle button or Space+Left -> Pan
        if event.button() == Qt.MouseButton.MiddleButton or (
            self._space_held and event.button() == Qt.MouseButton.LeftButton
        ):
            self._zoom_anim_active = False
            self._zoom_timer.stop()
            self._panning = True
            self._pan_last = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        doc_pt = self.widget_to_doc(pos)
        if self._tool:
            self._tool.mouse_press(doc_pt, event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._cursor_widget = pos
        if not self.doc:
            hit_id = None
            for rect, action, payload in self._welcome_hits:
                if rect.contains(pos):
                    hit_id = f"{action}:{payload}"
                    break
            if hit_id != self._hover_hit:
                self._hover_hit = hit_id
                self.setCursor(Qt.CursorShape.PointingHandCursor if hit_id else Qt.CursorShape.ArrowCursor)
                self.update()
            return

        doc_pt = self.widget_to_doc(pos)
        self._cursor_doc = doc_pt

        ix, iy = int(math.floor(doc_pt.x())), int(math.floor(doc_pt.y()))
        if 0 <= ix < self.doc.width and 0 <= iy < self.doc.height:
            rgba = self._sample_pixel(ix, iy)
            self.cursorMoved.emit(ix, iy, rgba)

        if self._dragging_guide is not None:
            self._dragging_guide.position = doc_pt.y() if self._dragging_guide.orientation == "h" else doc_pt.x()
            self.update()
            return

        if self._dragging_split:
            left = self.doc_to_widget(QPointF(0, 0)).x()
            w_px = max(1.0, self.doc.width * self._zoom)
            self.split_ratio = float(np.clip((pos.x() - left) / w_px, 0.02, 0.98))
            self.update()
            return

        if self._panning:
            self._pan += pos - self._pan_last
            self._target_pan = QPointF(self._pan)
            self._pan_last = pos
            self.update()
            return

        if self._tool:
            self._tool.mouse_move(doc_pt, event)
        if self.show_rulers:
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._dragging_guide is not None:
            g = self._dragging_guide
            self._dragging_guide = None
            if self.controller and ((g.orientation == "h" and pos.y() > RULER_SIZE) or (g.orientation == "v" and pos.x() > RULER_SIZE)):
                with self.controller.edit("Add Guide", structure=False):
                    self.controller.doc.guides.append(g)
            self.update()
            return

        if self._dragging_split:
            self._dragging_split = False
            return

        if self._panning:
            self._panning = False
            if self._space_held:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
            elif self._tool:
                self.setCursor(self._tool.cursor())
            return

        if self.doc and self._tool:
            self._tool.mouse_release(self.widget_to_doc(pos), event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.doc and self._tool:
            self._tool.mouse_double_click(self.widget_to_doc(event.position()), event)

    def leaveEvent(self, event) -> None:
        self._cursor_widget = None
        self._cursor_doc = None
        self._hover_hit = None
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_ambient_timer()

    def _sample_pixel(self, x: int, y: int) -> tuple[int, int, int, int]:
        if not self.doc:
            return (0, 0, 0, 0)
        if len(self.doc.layers) == 1 and isinstance(self.doc.layers[0], RasterLayer):
            lyr = self.doc.layers[0]
            arr = lyr.rendered()
            lx, ly = x - lyr.x, y - lyr.y
            if 0 <= lx < arr.shape[1] and 0 <= ly < arr.shape[0]:
                r, g, b, a = arr[ly, lx]
                return (int(r), int(g), int(b), int(a))
        if self.controller and self._probe_rev != self.controller.revision:
            self._probe_rgba = self.doc.composite()
            self._probe_rev = self.controller.revision
        if self._probe_rgba is not None and 0 <= y < self._probe_rgba.shape[0] and 0 <= x < self._probe_rgba.shape[1]:
            r, g, b, a = self._probe_rgba[y, x]
            return (int(r), int(g), int(b), int(a))
        return (0, 0, 0, 0)

    def _tick_ants(self) -> None:
        if self.doc and self.doc.selection is not None:
            self._ants_phase = (self._ants_phase + 1.5) % 12.0
            self.update()

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def _paint_pasteboard_texture(self, painter: QPainter, pal: theme.ThemeSpec) -> None:
        """Draw an ultra-subtle tactile texture on the outer pasteboard (never on the artwork)."""
        p = preferences.current()
        if p.minimal_effects_mode or not p.surface_textures or pal.surface_texture == "none":
            return
        w, h = self.width(), self.height()
        painter.save()
        if pal.surface_texture == "dots":
            col = QColor(pal.text_faint)
            col.setAlpha(30 if pal.dark else 42)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            step = 26
            for y in range(step // 2, h, step):
                for x in range(step // 2, w, step):
                    painter.drawEllipse(QPointF(x, y), 1.0, 1.0)
        elif pal.surface_texture == "grid":
            col = QColor(pal.accent if pal.dark else pal.border_strong)
            col.setAlpha(18 if pal.dark else 26)
            painter.setPen(QPen(col, 1.0))
            step = 32
            for x in range(0, w, step):
                painter.drawLine(x, 0, x, h)
            for y in range(0, h, step):
                painter.drawLine(0, y, w, y)
        elif pal.surface_texture == "grain":
            # Soft studio vignette feel (fast, zero per-pixel noise overhead)
            rad = QRadialGradient(w * 0.5, h * 0.45, max(w, h) * 0.72)
            c_mid = QColor(pal.panel)
            c_mid.setAlpha(38 if pal.dark else 30)
            c_out = QColor(pal.pasteboard)
            c_out.setAlpha(0)
            rad.setColorAt(0.0, c_mid)
            rad.setColorAt(1.0, c_out)
            painter.fillRect(self.rect(), rad)
        painter.restore()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(pal.pasteboard))
        self._paint_pasteboard_texture(painter, pal)

        if not self.doc:
            self._paint_empty(painter)
            if self._drag_hover:
                self._paint_drop_overlay(painter)
            painter.end()
            return

        r = self.ruler_offset
        if self.show_rulers:
            painter.save()
            painter.setClipRect(QRectF(r, r, self.width() - r, self.height() - r))

        doc_rect = self.doc_rect_to_widget(QRectF(0, 0, self.doc.width, self.doc.height))

        # Soft layered artboard elevation shadow (scaled by theme shadow_intensity)
        sh = max(0, min(100, pal.shadow_intensity))
        if sh > 0 and not preferences.current().minimal_effects_mode:
            for spread, alpha_scale in ((14, 0.16), (7, 0.28), (3, 0.42)):
                c = QColor(0, 0, 0, int(sh * alpha_scale))
                painter.fillRect(doc_rect.adjusted(-spread // 2, 2, spread, spread), c)

        # Document backdrop
        if self.backdrop == "white":
            painter.fillRect(doc_rect, QColor("#FFFFFF"))
        elif self.backdrop == "dark":
            painter.fillRect(doc_rect, QColor("#121316"))
        elif self.backdrop == "gray":
            painter.fillRect(doc_rect, QColor("#808080"))
        else:
            painter.drawTiledPixmap(doc_rect, self._checker_dark if pal.dark else self._checker_light)

        # Document transform
        t = QTransform()
        t.translate(self._pan.x() + r, self._pan.y() + r)
        t.scale(self._zoom, self._zoom)

        if self.split_enabled and self._split_before_qimg is not None:
            split_x = doc_rect.left() + doc_rect.width() * self.split_ratio
            painter.save()
            painter.setClipRect(QRectF(doc_rect.left(), doc_rect.top(), split_x - doc_rect.left(), doc_rect.height()))
            painter.drawImage(doc_rect, self._split_before_qimg)
            painter.restore()

            painter.save()
            painter.setClipRect(QRectF(split_x, doc_rect.top(), doc_rect.right() - split_x, doc_rect.height()))
            painter.setWorldTransform(t, True)
            paint_document(painter, self.doc, smooth=self._zoom < 3.0)
            painter.restore()

            painter.setPen(QPen(QColor(pal.accent), 2.0))
            painter.drawLine(QPointF(split_x, doc_rect.top()), QPointF(split_x, doc_rect.bottom()))
        else:
            painter.save()
            painter.setClipRect(doc_rect)
            painter.setWorldTransform(t, True)
            paint_document(painter, self.doc, smooth=self._zoom < 3.0)
            painter.restore()

        # Optional overlay image
        if self._overlay_qimg is not None:
            painter.save()
            painter.setOpacity(self._overlay_opacity)
            painter.drawImage(doc_rect, self._overlay_qimg)
            painter.restore()

        # Crisp artboard outline
        painter.setPen(QPen(QColor(pal.border_strong), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(doc_rect)

        # Grid & Pixel Grid
        if self.show_grid and self.grid_spacing * self._zoom >= 6.0:
            self._paint_grid(painter, doc_rect, self.grid_spacing, QColor(255, 255, 255, 32 if pal.dark else 45))
        if self.show_pixel_grid and self._zoom >= 8.0:
            self._paint_grid(painter, doc_rect, 1, QColor(128, 128, 128, 55))

        # Guides
        if self.show_guides:
            self._paint_guides(painter)

        # Diagnostic segments
        if self._diagnostic_segments:
            for p1, p2, col in self._diagnostic_segments:
                painter.setPen(QPen(QColor(col), 2.4))
                painter.drawLine(self.doc_to_widget(QPointF(*p1)), self.doc_to_widget(QPointF(*p2)))

        # Raster selection marching ants
        if self.doc.selection is not None:
            self._paint_selection(painter)

        # Active tool overlay
        if self._tool:
            self._tool.paint_overlay(painter)

        if self.show_rulers:
            painter.restore()
            self._paint_rulers(painter)

        if self._drag_hover:
            self._paint_drop_overlay(painter)

        painter.end()

    def _paint_drop_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        veil = QColor(pal.window)
        veil.setAlpha(180)
        painter.fillRect(self.rect(), veil)

        margin = 28
        rect = QRectF(margin, margin, self.width() - margin * 2, self.height() - margin * 2)
        accent_bg = QColor(pal.accent)
        accent_bg.setAlpha(28)
        painter.setBrush(accent_bg)
        pen = QPen(QColor(pal.accent), 2.2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, max(10, pal.corner_radius + 4), max(10, pal.corner_radius + 4))

        f = QFont()
        f.setPointSize(14)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(pal.text))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Drop Image, SVG, or .lcproj to Open")
        painter.restore()

    def _paint_grid(self, painter: QPainter, doc_rect: QRectF, step: int, color: QColor) -> None:
        assert self.doc is not None
        painter.save()
        painter.setPen(QPen(color, 1.0))
        x = step
        while x < self.doc.width:
            wx = self.doc_to_widget(QPointF(x, 0)).x()
            if 0 <= wx <= self.width():
                painter.drawLine(QPointF(wx, doc_rect.top()), QPointF(wx, doc_rect.bottom()))
            x += step
        y = step
        while y < self.doc.height:
            wy = self.doc_to_widget(QPointF(0, y)).y()
            if 0 <= wy <= self.height():
                painter.drawLine(QPointF(doc_rect.left(), wy), QPointF(doc_rect.right(), wy))
            y += step
        painter.restore()

    def _paint_guides(self, painter: QPainter) -> None:
        assert self.doc is not None
        guides = list(self.doc.guides)
        if self._dragging_guide is not None:
            guides.append(self._dragging_guide)
        if not guides:
            return
        pal = theme.current()
        painter.save()
        pen = QPen(QColor(pal.accent_secondary), 1.1, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        r = self.ruler_offset
        for g in guides:
            if g.orientation == "v":
                wx = self.doc_to_widget(QPointF(g.position, 0)).x()
                painter.drawLine(QPointF(wx, r), QPointF(wx, self.height()))
            else:
                wy = self.doc_to_widget(QPointF(0, g.position)).y()
                painter.drawLine(QPointF(r, wy), QPointF(self.width(), wy))
        painter.restore()

    def _paint_selection(self, painter: QPainter) -> None:
        assert self.doc is not None and self.doc.selection is not None
        sel = self.doc.selection
        if self._selection_cache_id != id(sel):
            self._selection_cache_id = id(sel)
            binary = (sel >= 128).astype(np.uint8) * 255
            cnts, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            self._selection_contours = [c.reshape(-1, 2) for c in cnts if len(c) >= 2]
        if not self._selection_contours:
            return
        path = QPainterPath()
        for cnt in self._selection_contours:
            p0 = self.doc_to_widget(QPointF(float(cnt[0][0]), float(cnt[0][1])))
            path.moveTo(p0)
            for pt in cnt[1:]:
                path.lineTo(self.doc_to_widget(QPointF(float(pt[0]), float(pt[1]))))
            path.closeSubpath()
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#000000"), 1.3))
        painter.drawPath(path)
        dash_pen = QPen(QColor("#FFFFFF"), 1.3)
        dash_pen.setDashPattern([4, 4])
        dash_pen.setDashOffset(self._ants_phase)
        painter.setPen(dash_pen)
        painter.drawPath(path)
        painter.restore()

    def _paint_rulers(self, painter: QPainter) -> None:
        pal = theme.current()
        r = RULER_SIZE
        painter.save()
        painter.fillRect(0, 0, self.width(), r, QColor(pal.sidebar))
        painter.fillRect(0, 0, r, self.height(), QColor(pal.sidebar))
        painter.setPen(QPen(QColor(pal.divider), 1.0))
        painter.drawLine(0, r, self.width(), r)
        painter.drawLine(r, 0, r, self.height())

        raw_step = 70.0 / max(self._zoom, 1e-4)
        exp = 10 ** math.floor(math.log10(max(raw_step, 1e-3)))
        step = max(1.0, exp * (1 if raw_step / exp < 2 else (2 if raw_step / exp < 5 else 5)))

        font = QFont()
        font.setPixelSize(9)
        painter.setFont(font)
        painter.setPen(QPen(QColor(pal.text_faint), 1.0))

        start_x = math.floor(self.widget_to_doc(QPointF(r, 0)).x() / step) * step
        end_x = self.widget_to_doc(QPointF(self.width(), 0)).x()
        x = start_x
        while x <= end_x:
            wx = self.doc_to_widget(QPointF(x, 0)).x()
            if wx >= r:
                painter.drawLine(QPointF(wx, r - 7), QPointF(wx, r))
                painter.drawText(QPointF(wx + 3, r - 10), f"{int(round(x))}")
            x += step

        start_y = math.floor(self.widget_to_doc(QPointF(0, r)).y() / step) * step
        end_y = self.widget_to_doc(QPointF(0, self.height())).y()
        y = start_y
        while y <= end_y:
            wy = self.doc_to_widget(QPointF(0, y)).y()
            if wy >= r:
                painter.drawLine(QPointF(r - 7, wy), QPointF(r, wy))
                painter.save()
                painter.translate(r - 10, wy + 3)
                painter.rotate(-90)
                painter.drawText(QPointF(0, 0), f"{int(round(y))}")
                painter.restore()
            y += step

        if self._cursor_widget is not None:
            painter.setPen(QPen(QColor(pal.accent), 1.6))
            painter.drawLine(QPointF(self._cursor_widget.x(), 0), QPointF(self._cursor_widget.x(), r))
            painter.drawLine(QPointF(0, self._cursor_widget.y()), QPointF(r, self._cursor_widget.y()))

        painter.fillRect(0, 0, r, r, QColor(pal.panel))
        painter.setPen(QPen(QColor(pal.divider), 1.0))
        painter.drawRect(0, 0, r, r)
        painter.restore()

    # ------------------------------------------------------------------
    # Atmospheric Studio Empty / Welcome Screen
    # ------------------------------------------------------------------
    def _paint_welcome_atmosphere(self, painter: QPainter, pal: theme.ThemeSpec) -> None:
        p = preferences.current()
        if p.minimal_effects_mode or pal.background_effect == "none" or not (pal.ambient_glow or p.background_gradients):
            return
        w, h = float(self.width()), float(self.height())
        t = self._ambient_phase
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        eff = pal.background_effect
        if eff == "ambient_mesh":
            # Two gentle slow-breathing radial accent orbs
            x1 = w * (0.28 + 0.06 * math.sin(t))
            y1 = h * (0.34 + 0.05 * math.cos(t * 0.8))
            rad1 = QRadialGradient(x1, y1, max(w, h) * 0.45)
            c1 = QColor(pal.accent)
            c1.setAlpha(46 if pal.dark else 26)
            c1_out = QColor(pal.accent)
            c1_out.setAlpha(0)
            rad1.setColorAt(0.0, c1)
            rad1.setColorAt(1.0, c1_out)
            painter.fillRect(self.rect(), rad1)

            x2 = w * (0.72 + 0.06 * math.cos(t * 0.7))
            y2 = h * (0.66 + 0.05 * math.sin(t * 0.9))
            rad2 = QRadialGradient(x2, y2, max(w, h) * 0.44)
            c2 = QColor(pal.accent_secondary)
            c2.setAlpha(38 if pal.dark else 22)
            c2_out = QColor(pal.accent_secondary)
            c2_out.setAlpha(0)
            rad2.setColorAt(0.0, c2)
            rad2.setColorAt(1.0, c2_out)
            painter.fillRect(self.rect(), rad2)

        elif eff == "aurora_wave":
            for idx, (col_hex, amp, y_off) in enumerate(
                ((pal.gradient_start, 36.0, 0.36), (pal.gradient_end, 28.0, 0.62))
            ):
                path = QPainterPath()
                base_y = h * y_off
                path.moveTo(0, base_y)
                steps = 24
                for i in range(steps + 1):
                    px = (w / steps) * i
                    py = base_y + math.sin(i * 0.45 + t * (1.0 + idx * 0.35)) * amp
                    path.lineTo(px, py)
                path.lineTo(w, h)
                path.lineTo(0, h)
                path.closeSubpath()
                g = QLinearGradient(0, base_y - amp, 0, base_y + h * 0.25)
                c_top = QColor(col_hex)
                c_top.setAlpha(34 if pal.dark else 20)
                c_bot = QColor(col_hex)
                c_bot.setAlpha(0)
                g.setColorAt(0.0, c_top)
                g.setColorAt(1.0, c_bot)
                painter.fillPath(path, g)

        elif eff == "constellation":
            pts: list[QPointF] = []
            for i in range(14):
                ang = i * 2.39996 + t * 0.14
                rad = min(w, h) * (0.16 + (i % 5) * 0.085)
                pts.append(QPointF(w * 0.5 + math.cos(ang) * rad * 1.35, h * 0.5 + math.sin(ang) * rad * 0.9))
            line_col = QColor(pal.accent_secondary)
            line_col.setAlpha(34 if pal.dark else 28)
            painter.setPen(QPen(line_col, 1.0))
            for i in range(len(pts)):
                for j in range(i + 1, len(pts)):
                    dx = pts[i].x() - pts[j].x()
                    dy = pts[i].y() - pts[j].y()
                    if dx * dx + dy * dy < 32000:
                        painter.drawLine(pts[i], pts[j])
            dot_col = QColor(pal.accent)
            dot_col.setAlpha(110)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dot_col)
            for pt in pts:
                painter.drawEllipse(pt, 2.5, 2.5)

        elif eff == "dot_field":
            # Subtle central glow behind dots
            rad = QRadialGradient(w * 0.5, h * 0.46, max(w, h) * 0.36)
            c = QColor(pal.accent)
            c.setAlpha(28 if pal.dark else 16)
            c0 = QColor(pal.accent)
            c0.setAlpha(0)
            rad.setColorAt(0.0, c)
            rad.setColorAt(1.0, c0)
            painter.fillRect(self.rect(), rad)

        painter.restore()

    def _paint_empty(self, painter: QPainter) -> None:
        pal = theme.current()
        self._paint_welcome_atmosphere(painter, pal)
        self._welcome_hits.clear()

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = float(self.width()), float(self.height())
        recent = [r for r in preferences.current().recent_files if os.path.isfile(r)][:4]
        cw = min(560.0, max(340.0, w - 64.0))
        ch = min(400.0 if recent else 310.0, max(250.0, h - 48.0))
        rect = QRectF((w - cw) / 2.0, (h - ch) / 2.0, cw, ch)
        rad = max(10, pal.corner_radius + 4)

        # Ambient halo behind card
        if pal.ambient_glow and preferences.current().ambient_glow and not preferences.current().minimal_effects_mode:
            halo = QRadialGradient(rect.center(), cw * 0.65)
            hc = QColor(pal.accent)
            hc.setAlpha(38 if pal.dark else 20)
            hc0 = QColor(pal.accent)
            hc0.setAlpha(0)
            halo.setColorAt(0.0, hc)
            halo.setColorAt(1.0, hc0)
            painter.fillRect(rect.adjusted(-80, -80, 80, 80), halo)

        # Card surface
        bg = QColor(pal.panel)
        bg.setAlpha(232 if pal.dark else 246)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(pal.border_strong), 1.0))
        painter.drawRoundedRect(rect, rad, rad)

        # Top subtle gradient accent stripe
        if pal.gradient_enabled and preferences.current().background_gradients:
            stripe_grad = QLinearGradient(rect.left() + 24, 0, rect.right() - 24, 0)
            stripe_grad.setColorAt(0.0, QColor(pal.gradient_start))
            stripe_grad.setColorAt(1.0, QColor(pal.gradient_end))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(stripe_grad)
            painter.drawRoundedRect(QRectF(rect.left() + 24, rect.top() + 1, rect.width() - 48, 2.5), 1.25, 1.25)

        # Studio Emblem badge
        emblem_rect = QRectF(rect.center().x() - 28, rect.top() + 24, 56, 56)
        emblem_bg = QColor(pal.accent)
        emblem_bg.setAlpha(26)
        painter.setBrush(emblem_bg)
        painter.setPen(QPen(QColor(pal.accent), 1.2))
        painter.drawRoundedRect(emblem_rect, 14, 14)
        pm = icons.pixmap("brand_laser", 30, pal.accent)
        painter.drawPixmap(int(emblem_rect.center().x() - 15), int(emblem_rect.center().y() - 15), pm)

        # Heading
        f = QFont()
        f.setPointSize(15)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(pal.text))
        painter.drawText(QRectF(rect.left() + 20, rect.top() + 90, rect.width() - 40, 28), Qt.AlignmentFlag.AlignCenter,
                         "Welcome to LaserCraft Studio")

        f2 = QFont()
        f2.setPointSize(10)
        painter.setFont(f2)
        painter.setPen(QColor(pal.text_dim))
        painter.drawText(QRectF(rect.left() + 24, rect.top() + 120, rect.width() - 48, 22), Qt.AlignmentFlag.AlignCenter,
                         "Drop an image, SVG, or .lcproj project here — or start fresh below")

        # 3 Interactive Action Buttons
        btn_y = rect.top() + 158
        btn_h = 38.0
        gap = 10.0
        total_w = rect.width() - 56.0
        btn_w = (total_w - gap * 2) / 3.0
        actions = [
            ("new", "New Canvas", "new", True),
            ("open", "Open File", "open", False),
            ("themes", "Theme Studio", "palette", False),
        ]
        f_btn = QFont()
        f_btn.setPointSize(9)
        f_btn.setBold(True)
        painter.setFont(f_btn)
        br = max(5, pal.corner_radius)

        for idx, (act_id, label, ic_name, is_primary) in enumerate(actions):
            bx = rect.left() + 28.0 + idx * (btn_w + gap)
            brect = QRectF(bx, btn_y, btn_w, btn_h)
            self._welcome_hits.append((brect, act_id, ""))
            hovered = self._hover_hit == f"{act_id}:"
            if is_primary:
                if pal.gradient_enabled:
                    g = QLinearGradient(brect.left(), brect.top(), brect.right(), brect.bottom())
                    g.setColorAt(0.0, QColor(theme.lighten(pal.gradient_start, 0.08) if hovered else pal.gradient_start))
                    g.setColorAt(1.0, QColor(theme.lighten(pal.gradient_end, 0.08) if hovered else pal.gradient_end))
                    painter.setBrush(g)
                else:
                    painter.setBrush(QColor(pal.accent_hover if hovered else pal.accent))
                painter.setPen(Qt.PenStyle.NoPen)
                txt_col = pal.accent_text
            else:
                painter.setBrush(QColor(pal.button_hover if hovered else pal.button))
                painter.setPen(QPen(QColor(pal.accent if hovered else pal.border_strong), 1.0))
                txt_col = pal.text
            painter.drawRoundedRect(brect, br, br)

            ic_pm = icons.pixmap(ic_name, 15, txt_col)
            painter.drawPixmap(int(brect.left() + 12), int(brect.center().y() - 7.5), ic_pm)
            painter.setPen(QColor(txt_col))
            painter.drawText(brect.adjusted(30, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

        # Supported formats caption
        f3 = QFont()
        f3.setPointSize(8)
        painter.setFont(f3)
        painter.setPen(QColor(pal.text_faint))
        painter.drawText(
            QRectF(rect.left() + 20, btn_y + btn_h + 16, rect.width() - 40, 20),
            Qt.AlignmentFlag.AlignCenter,
            "PNG · JPG · WebP · AVIF · TIFF · BMP · GIF · ICO · SVG · RAW · .lcproj",
        )

        # Recent files list (if available)
        if recent:
            ry = btn_y + btn_h + 44
            painter.setPen(QPen(QColor(pal.divider), 1.0))
            painter.drawLine(QPointF(rect.left() + 28, ry - 6), QPointF(rect.right() - 28, ry - 6))
            f_hdr = QFont()
            f_hdr.setPointSize(8)
            f_hdr.setBold(True)
            painter.setFont(f_hdr)
            painter.setPen(QColor(pal.text_faint))
            painter.drawText(QRectF(rect.left() + 28, ry, rect.width() - 56, 16), Qt.AlignmentFlag.AlignLeft, "RECENT FILES")
            ry += 20
            f_rec = QFont()
            f_rec.setPointSize(9)
            painter.setFont(f_rec)
            for path in recent:
                rrect = QRectF(rect.left() + 28, ry, rect.width() - 56, 24)
                if rrect.bottom() > rect.bottom() - 10:
                    break
                self._welcome_hits.append((rrect, "recent", path))
                hov = self._hover_hit == f"recent:{path}"
                if hov:
                    painter.setBrush(QColor(pal.field_hover))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.drawRoundedRect(rrect, 4, 4)
                painter.setPen(QColor(pal.accent if hov else pal.text))
                painter.drawText(rrect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                                 os.path.basename(path))
                ry += 26

        painter.restore()
