"""High-precision interactive graphics canvas with zoom-to-cursor, pan, rulers, grid,
pixel grid, draggable guides, snapping, marching-ants selection, split comparison,
and pluggable raster/vector tools.
"""

from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTransform,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, Guide, RasterLayer, VectorLayer
from lasercraft.core.render import paint_document, qimage_from_rgba
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS
from lasercraft.ui import theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.vector.model import Shape

RULER_SIZE = 22


class StudioCanvas(QWidget):
    """Central document viewport for LaserCraft Studio."""

    fileDropped = pyqtSignal(str)
    emptyClicked = pyqtSignal()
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
        self._space_held: bool = False
        self._panning: bool = False
        self._pan_last: QPointF = QPointF()
        self._cursor_widget: QPointF | None = None
        self._cursor_doc: QPointF | None = None

        # View options
        self.show_rulers: bool = True
        self.show_grid: bool = False
        self.grid_spacing: int = 32
        self.show_pixel_grid: bool = True  # auto-shown when zoom >= 8x
        self.show_guides: bool = True
        self.snap_to_grid: bool = False
        self.snap_to_guides: bool = True
        self.snap_to_objects: bool = True
        self.backdrop: str = "checker"  # checker | white | dark | gray

        # Dragging a guide from a ruler
        self._dragging_guide: Guide | None = None

        # Split-view comparison (optional)
        self.split_enabled: bool = False
        self.split_ratio: float = 0.5
        self._split_before_qimg: QImage | None = None
        self._dragging_split: bool = False

        # Extra overlay (e.g. laser diagnostics or trace preview contours)
        self._overlay_qimg: QImage | None = None
        self._overlay_opacity: float = 1.0
        self._diagnostic_segments: list[tuple[tuple[float, float], tuple[float, float], str]] = []

        # Selected vector shapes (managed by vector select/node tools)
        self.selected_shape_ids: list[str] = []

        # Marching ants animation for raster selection
        self._ants_phase: float = 0.0
        self._selection_cache_id: int | None = None
        self._selection_contours: list[np.ndarray] = []
        self._ants_timer = QTimer(self)
        self._ants_timer.setInterval(120)
        self._ants_timer.timeout.connect(self._tick_ants)
        self._ants_timer.start()

        # Composite cache for fast cursor color readout
        self._probe_rev: int = -1
        self._probe_rgba: np.ndarray | None = None

        self._checker = self._make_checker(10)

    # ------------------------------------------------------------------
    @staticmethod
    def _make_checker(tile: int = 10) -> QPixmap:
        pm = QPixmap(tile * 2, tile * 2)
        pm.fill(QColor("#2c2f36"))
        p = QPainter(pm)
        p.fillRect(0, 0, tile, tile, QColor("#393d46"))
        p.fillRect(tile, tile, tile, tile, QColor("#393d46"))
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
        if ctrl is not None:
            ctrl.changed.connect(self._on_doc_changed)
            ctrl.previewChanged.connect(self.update)
            ctrl.selectionChanged.connect(self._on_doc_changed)
            if fit:
                self.fit_to_screen()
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
        return QPointF((pt.x() - r - self._pan.x()) / max(self._zoom, 1e-6),
                       (pt.y() - r - self._pan.y()) / max(self._zoom, 1e-6))

    def doc_rect_to_widget(self, rect: QRectF) -> QRectF:
        p0 = self.doc_to_widget(rect.topLeft())
        p1 = self.doc_to_widget(rect.bottomRight())
        return QRectF(p0, p1)

    def snap_point(self, pt: QPointF, exclude_ids: set[str] | None = None) -> QPointF:
        """Snap a document coordinate to grid, guides, and/or nearby object edges."""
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
    # Zoom & Fit
    # ------------------------------------------------------------------
    def set_zoom(self, zoom: float, anchor_widget: QPointF | None = None) -> None:
        if not self.doc:
            return
        new_z = float(np.clip(zoom, 0.05, 64.0))
        if anchor_widget is None:
            anchor_widget = QPointF(self.width() / 2.0, self.height() / 2.0)
        doc_pt = self.widget_to_doc(anchor_widget)
        self._zoom = new_z
        r = self.ruler_offset
        self._pan = QPointF(anchor_widget.x() - r - doc_pt.x() * new_z, anchor_widget.y() - r - doc_pt.y() * new_z)
        self.zoomChanged.emit(self._zoom)
        self.update()

    def fit_to_screen(self) -> None:
        if not self.doc:
            return
        r = self.ruler_offset
        avail_w = max(80.0, self.width() - r - 64.0)
        avail_h = max(80.0, self.height() - r - 64.0)
        z = min(avail_w / max(1, self.doc.width), avail_h / max(1, self.doc.height), 4.0)
        self._zoom = max(0.05, z)
        self._pan = QPointF((self.width() - r - self.doc.width * self._zoom) / 2.0,
                            (self.height() - r - self.doc.height * self._zoom) / 2.0)
        self.zoomChanged.emit(self._zoom)
        self.update()

    def fit_rect(self, rect: QRectF) -> None:
        if not self.doc or rect.isEmpty():
            return
        r = self.ruler_offset
        avail_w = max(80.0, self.width() - r - 80.0)
        avail_h = max(80.0, self.height() - r - 80.0)
        self._zoom = float(np.clip(min(avail_w / max(1.0, rect.width()), avail_h / max(1.0, rect.height())), 0.05, 32.0))
        cx, cy = rect.center().x(), rect.center().y()
        self._pan = QPointF((self.width() - r) / 2.0 - cx * self._zoom, (self.height() - r) / 2.0 - cy * self._zoom)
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
        self.fit_to_screen()

    # ------------------------------------------------------------------
    # Drag & drop files onto canvas
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = url.toLocalFile().lower()
                    if p.endswith(".lcproj") or any(p.endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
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
        self.set_zoom(self._zoom * factor, event.position())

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
            return
        doc_pt = self.widget_to_doc(pos)
        self._cursor_doc = doc_pt

        # Emit cursor coordinate & sampled RGBA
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
        self.update()

    def _sample_pixel(self, x: int, y: int) -> tuple[int, int, int, int]:
        if not self.doc:
            return (0, 0, 0, 0)
        # Fast path: single raster layer at (0, 0)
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
    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(pal.pasteboard))

        if not self.doc:
            self._paint_empty(painter)
            painter.end()
            return

        r = self.ruler_offset
        if self.show_rulers:
            painter.save()
            painter.setClipRect(QRectF(r, r, self.width() - r, self.height() - r))

        doc_rect = self.doc_rect_to_widget(QRectF(0, 0, self.doc.width, self.doc.height))

        # Drop shadow & backdrop
        painter.fillRect(doc_rect.translated(4, 4), QColor(0, 0, 0, 55))
        if self.backdrop == "white":
            painter.fillRect(doc_rect, QColor("#FFFFFF"))
        elif self.backdrop == "dark":
            painter.fillRect(doc_rect, QColor("#121316"))
        elif self.backdrop == "gray":
            painter.fillRect(doc_rect, QColor("#808080"))
        else:
            painter.drawTiledPixmap(doc_rect, self._checker)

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

        # Optional overlay image (e.g. laser cut/engrave preview or trace overlay)
        if self._overlay_qimg is not None:
            painter.save()
            painter.setOpacity(self._overlay_opacity)
            painter.drawImage(doc_rect, self._overlay_qimg)
            painter.restore()

        # Canvas border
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

        # Diagnostic segments (e.g. Laser validator highlights)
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

        painter.end()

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
        painter.save()
        pen = QPen(QColor("#38bdf8"), 1.0, Qt.PenStyle.DashLine)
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
        painter.setPen(QPen(QColor("#000000"), 1.2))
        painter.drawPath(path)
        dash_pen = QPen(QColor("#FFFFFF"), 1.2)
        dash_pen.setDashPattern([4, 4])
        dash_pen.setDashOffset(self._ants_phase)
        painter.setPen(dash_pen)
        painter.drawPath(path)
        painter.restore()

    def _paint_rulers(self, painter: QPainter) -> None:
        pal = theme.current()
        r = RULER_SIZE
        painter.save()
        painter.fillRect(0, 0, self.width(), r, QColor(pal.panel_alt))
        painter.fillRect(0, 0, r, self.height(), QColor(pal.panel_alt))
        painter.setPen(QPen(QColor(pal.border), 1.0))
        painter.drawLine(0, r, self.width(), r)
        painter.drawLine(r, 0, r, self.height())

        # Choose nice tick interval in doc pixels
        raw_step = 70.0 / max(self._zoom, 1e-4)
        exp = 10 ** math.floor(math.log10(max(raw_step, 1e-3)))
        step = exp * (1 if raw_step / exp < 2 else (2 if raw_step / exp < 5 else 5))
        step = max(1.0, step)

        font = QFont()
        font.setPixelSize(9)
        painter.setFont(font)
        tick_pen = QPen(QColor(pal.text_faint), 1.0)
        painter.setPen(tick_pen)

        # Horizontal ruler
        start_x = math.floor(self.widget_to_doc(QPointF(r, 0)).x() / step) * step
        end_x = self.widget_to_doc(QPointF(self.width(), 0)).x()
        x = start_x
        while x <= end_x:
            wx = self.doc_to_widget(QPointF(x, 0)).x()
            if wx >= r:
                painter.drawLine(QPointF(wx, r - 7), QPointF(wx, r))
                painter.drawText(QPointF(wx + 2, r - 9), f"{int(round(x))}")
            x += step

        # Vertical ruler
        start_y = math.floor(self.widget_to_doc(QPointF(0, r)).y() / step) * step
        end_y = self.widget_to_doc(QPointF(0, self.height())).y()
        y = start_y
        while y <= end_y:
            wy = self.doc_to_widget(QPointF(0, y)).y()
            if wy >= r:
                painter.drawLine(QPointF(r - 7, wy), QPointF(r, wy))
                painter.save()
                painter.translate(r - 9, wy + 2)
                painter.rotate(-90)
                painter.drawText(QPointF(0, 0), f"{int(round(y))}")
                painter.restore()
            y += step

        # Cursor position indicators on rulers
        if self._cursor_widget is not None:
            painter.setPen(QPen(QColor(pal.accent), 1.5))
            painter.drawLine(QPointF(self._cursor_widget.x(), 0), QPointF(self._cursor_widget.x(), r))
            painter.drawLine(QPointF(0, self._cursor_widget.y()), QPointF(r, self._cursor_widget.y()))

        # Corner square
        painter.fillRect(0, 0, r, r, QColor(pal.panel))
        painter.setPen(QPen(QColor(pal.border), 1.0))
        painter.drawRect(0, 0, r, r)
        painter.restore()

    def _paint_empty(self, painter: QPainter) -> None:
        pal = theme.current()
        w, h = self.width(), self.height()
        cw, ch = min(460, w - 60), min(210, h - 60)
        rect = QRectF((w - cw) / 2.0, (h - ch) / 2.0, cw, ch)
        painter.setBrush(QColor(pal.panel))
        painter.setPen(QPen(QColor(pal.border_strong), 1.5, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 8, 8)
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(pal.text))
        painter.drawText(QRectF(rect.left(), rect.top() + 52, rect.width(), 30), Qt.AlignmentFlag.AlignCenter,
                         "Drop an image, SVG, or .lcproj here")
        f2 = QFont()
        f2.setPointSize(10)
        painter.setFont(f2)
        painter.setPen(QColor(pal.text_dim))
        painter.drawText(QRectF(rect.left() + 16, rect.top() + 92, rect.width() - 32, 24), Qt.AlignmentFlag.AlignCenter,
                         "Or click anywhere to open a file  •  Ctrl+N for a new canvas")
        f3 = QFont()
        f3.setPointSize(9)
        painter.setFont(f3)
        painter.setPen(QColor(pal.text_faint))
        painter.drawText(QRectF(rect.left() + 16, rect.top() + 132, rect.width() - 32, 24), Qt.AlignmentFlag.AlignCenter,
                         "PNG · JPG · WebP · AVIF · TIFF · BMP · GIF · ICO · SVG · RAW · .lcproj")
