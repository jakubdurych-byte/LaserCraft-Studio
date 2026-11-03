"""Interactive image & vector preview canvas with zoom, pan, cutout lasso, vector trace, brushes, and crop."""

from __future__ import annotations

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QFont,
    QImage,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from .processor import SUPPORTED_INPUT_EXTENSIONS, qimage_from_rgba


class EditorCanvas(QWidget):
    """Interactive canvas supporting zoom/pan, split comparison, cutout lasso, vector tracing, brushes, and crop."""

    fileDropped = pyqtSignal(str)
    emptyClicked = pyqtSignal()
    strokeCommitted = pyqtSignal(np.ndarray, str)       # (updated_base_rgba, description)
    colorPicked = pyqtSignal(tuple, tuple)              # ((r, g, b), (x, y))
    cropSelected = pyqtSignal(tuple)                    # (x0, y0, x1, y1)
    cutoutSelected = pyqtSignal(list)                   # list of (x, y) float tuples
    manualTraceAdded = pyqtSignal(list, bool)           # (list of (x, y), closed)
    magicTraceClicked = pyqtSignal(tuple)               # (x, y) int tuple
    cursorInfoChanged = pyqtSignal(int, int, tuple)     # (x, y, (r, g, b, a))
    zoomChanged = pyqtSignal(float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(480, 380)

        # Image data
        self._original_rgba: np.ndarray | None = None
        self._working_base_rgba: np.ndarray | None = None
        self._display_rgba: np.ndarray | None = None
        self._display_qimg: QImage | None = None
        self._original_qimg: QImage | None = None
        self._svg_qimg: QImage | None = None

        # View state
        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(0.0, 0.0)
        self._view_mode: str = "edited"  # "edited" | "svg" | "split"
        self._split_ratio: float = 0.5
        self._dragging_split: bool = False
        self._backdrop_mode: str = "checker"  # "checker" | "white" | "dark"
        self._workspace_bg_color: QColor = QColor("#181818")
        self._show_trace_overlay: bool = False

        # Tool state:
        # "pan" | "cutout" | "trace_draw" | "trace_wand" | "eraser" | "restore" | "pen_black" | "pen_white" | "picker" | "crop"
        self._tool: str = "pan"
        self._brush_size: int = 24
        self._is_panning: bool = False
        self._last_mouse_pos: QPointF = QPointF()
        self._cursor_img_pos: QPointF | None = None
        self._is_painting: bool = False
        self._last_paint_pt: tuple[int, int] | None = None
        self._stroke_buffer_rgba: np.ndarray | None = None

        # Crop box in image coordinates
        self._crop_start: QPointF | None = None
        self._crop_end: QPointF | None = None
        self._is_cropping: bool = False

        # Cutout Lasso / Polygon points in image coordinates
        self._cutout_pts: list[tuple[float, float]] = []
        self._is_drawing_cutout: bool = False

        # Interactive Tracing state
        self._active_trace_pts: list[tuple[float, float]] = []
        self._is_drawing_trace: bool = False
        self._manual_trace_paths: list[tuple[list[tuple[float, float]], bool]] = []
        self._auto_trace_contours: list[np.ndarray] = []

        self._checker_pixmap = self._build_checker_tile(16)

    @staticmethod
    def _build_checker_tile(size: int = 16) -> QPixmap:
        pix = QPixmap(size * 2, size * 2)
        pix.fill(QColor("#23262E"))
        painter = QPainter(pix)
        painter.fillRect(0, 0, size, size, QColor("#2E323D"))
        painter.fillRect(size, size, size, size, QColor("#2E323D"))
        painter.end()
        return pix

    def has_image(self) -> bool:
        return self._display_rgba is not None

    def set_images(
        self,
        original_rgba: np.ndarray | None,
        working_base_rgba: np.ndarray | None,
        display_rgba: np.ndarray | None,
        svg_qimg: QImage | None = None,
        reset_view: bool = False,
    ) -> None:
        self._original_rgba = original_rgba
        self._working_base_rgba = working_base_rgba
        self._display_rgba = display_rgba
        self._display_qimg = qimage_from_rgba(display_rgba) if display_rgba is not None else None
        self._original_qimg = qimage_from_rgba(original_rgba) if original_rgba is not None else None
        self._svg_qimg = svg_qimg

        if reset_view and self._display_rgba is not None:
            self._crop_start = None
            self._crop_end = None
            self._cutout_pts.clear()
            self._active_trace_pts.clear()
            self.fit_to_view()
        else:
            self.update()

    def set_svg_preview_image(self, svg_qimg: QImage | None) -> None:
        self._svg_qimg = svg_qimg
        self.update()

    def set_trace_overlay_data(
        self,
        show_overlay: bool,
        auto_contours: list[np.ndarray] | None = None,
        manual_paths: list[tuple[list[tuple[float, float]], bool]] | None = None,
    ) -> None:
        self._show_trace_overlay = show_overlay
        if auto_contours is not None:
            self._auto_trace_contours = auto_contours
        if manual_paths is not None:
            self._manual_trace_paths = manual_paths
        self.update()

    def set_view_mode(self, mode: str) -> None:
        self._view_mode = mode
        self.update()

    def set_backdrop_mode(self, mode: str) -> None:
        self._backdrop_mode = mode
        self.update()

    def set_workspace_bg_color(self, hex_color: str) -> None:
        self._workspace_bg_color = QColor(hex_color)
        self.update()

    def set_tool(self, tool: str) -> None:
        self._tool = tool
        if tool != "crop":
            self._crop_start = None
            self._crop_end = None
        if tool != "cutout":
            self._is_drawing_cutout = False
        if tool != "trace_draw":
            self._finish_active_trace(closed=False)

        if tool == "pan":
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif tool in ("picker", "crop", "cutout", "trace_draw", "trace_wand"):
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.BlankCursor)
        self.update()

    def set_brush_size(self, size: int) -> None:
        self._brush_size = max(1, min(200, size))
        self.update()

    def get_crop_rect(self) -> tuple[int, int, int, int] | None:
        if self._crop_start is None or self._crop_end is None or self._display_rgba is None:
            return None
        h, w = self._display_rgba.shape[:2]
        x0 = int(np.clip(min(self._crop_start.x(), self._crop_end.x()), 0, w))
        y0 = int(np.clip(min(self._crop_start.y(), self._crop_end.y()), 0, h))
        x1 = int(np.clip(max(self._crop_start.x(), self._crop_end.x()), 0, w))
        y1 = int(np.clip(max(self._crop_start.y(), self._crop_end.y()), 0, h))
        if (x1 - x0) < 4 or (y1 - y0) < 4:
            return None
        return (x0, y0, x1, y1)

    def clear_crop_rect(self) -> None:
        self._crop_start = None
        self._crop_end = None
        self.update()

    def get_cutout_points(self) -> list[tuple[float, float]]:
        return list(self._cutout_pts)

    def clear_cutout_points(self) -> None:
        self._cutout_pts.clear()
        self._is_drawing_cutout = False
        self.update()

    def _finish_active_trace(self, closed: bool = False) -> None:
        if len(self._active_trace_pts) >= 2:
            pts = list(self._active_trace_pts)
            self._active_trace_pts.clear()
            self._is_drawing_trace = False
            self.manualTraceAdded.emit(pts, closed)
        else:
            self._active_trace_pts.clear()
            self._is_drawing_trace = False
        self.update()

    def fit_to_view(self) -> None:
        if self._display_rgba is None:
            return
        img_h, img_w = self._display_rgba.shape[:2]
        avail_w = max(100, self.width() - 64)
        avail_h = max(100, self.height() - 64)
        scale_x = avail_w / max(1, img_w)
        scale_y = avail_h / max(1, img_h)
        self._zoom = min(scale_x, scale_y, 4.0)
        self._pan = QPointF(
            (self.width() - img_w * self._zoom) / 2.0,
            (self.height() - img_h * self._zoom) / 2.0,
        )
        self.zoomChanged.emit(self._zoom)
        self.update()

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        if self._display_rgba is None:
            return
        new_zoom = float(np.clip(zoom, 0.08, 25.0))
        if anchor is None:
            anchor = QPointF(self.width() / 2.0, self.height() / 2.0)
        img_pt = self.widget_to_image(anchor)
        self._zoom = new_zoom
        self._pan = QPointF(
            anchor.x() - img_pt.x() * self._zoom,
            anchor.y() - img_pt.y() * self._zoom,
        )
        self.zoomChanged.emit(self._zoom)
        self.update()

    def widget_to_image(self, pt: QPointF) -> QPointF:
        return QPointF(
            (pt.x() - self._pan.x()) / max(self._zoom, 1e-5),
            (pt.y() - self._pan.y()) / max(self._zoom, 1e-5),
        )

    def image_to_widget(self, pt: QPointF) -> QPointF:
        return QPointF(
            pt.x() * self._zoom + self._pan.x(),
            pt.y() * self._zoom + self._pan.y(),
        )

    # --- Drag & Drop ---
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    path = url.toLocalFile().lower()
                    if any(path.endswith(ext) for ext in SUPPORTED_INPUT_EXTENSIONS):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if any(path.lower().endswith(ext) for ext in SUPPORTED_INPUT_EXTENSIONS):
                    self.fileDropped.emit(path)
                    event.acceptProposedAction()
                    return

    # --- Painting & Brush Strokes ---
    def _apply_brush_dab(self, pt1: tuple[int, int], pt2: tuple[int, int]) -> None:
        if self._stroke_buffer_rgba is None:
            return
        h, w = self._stroke_buffer_rgba.shape[:2]
        radius = max(1, self._brush_size // 2)

        if self._tool == "eraser":
            mask = np.zeros((h, w), dtype=np.uint8)
            cv2.line(mask, pt1, pt2, 255, thickness=radius * 2, lineType=cv2.LINE_AA)
            cv2.circle(mask, pt2, radius, 255, thickness=-1, lineType=cv2.LINE_AA)
            alpha = self._stroke_buffer_rgba[:, :, 3].astype(np.int32)
            alpha = np.clip(alpha - mask.astype(np.int32), 0, 255).astype(np.uint8)
            self._stroke_buffer_rgba[:, :, 3] = alpha

        elif self._tool == "restore" and self._original_rgba is not None:
            if self._original_rgba.shape[:2] == (h, w):
                mask = np.zeros((h, w), dtype=np.uint8)
                cv2.line(mask, pt1, pt2, 255, thickness=radius * 2, lineType=cv2.LINE_AA)
                cv2.circle(mask, pt2, radius, 255, thickness=-1, lineType=cv2.LINE_AA)
                blend = (mask.astype(np.float32) / 255.0)[:, :, None]
                restored = (
                    self._original_rgba.astype(np.float32) * blend
                    + self._stroke_buffer_rgba.astype(np.float32) * (1.0 - blend)
                ).astype(np.uint8)
                self._stroke_buffer_rgba = restored

        elif self._tool in ("pen_black", "pen_white"):
            color_val = 0 if self._tool == "pen_black" else 255
            mask = np.zeros((h, w), dtype=np.uint8)
            cv2.line(mask, pt1, pt2, 255, thickness=radius * 2, lineType=cv2.LINE_AA)
            cv2.circle(mask, pt2, radius, 255, thickness=-1, lineType=cv2.LINE_AA)
            hit = mask > 127
            self._stroke_buffer_rgba[hit, 0] = color_val
            self._stroke_buffer_rgba[hit, 1] = color_val
            self._stroke_buffer_rgba[hit, 2] = color_val
            self._stroke_buffer_rgba[hit, 3] = 255

        self._display_qimg = qimage_from_rgba(self._stroke_buffer_rgba)
        self.update()

    # --- Mouse & Wheel Events ---
    def wheelEvent(self, event: QWheelEvent) -> None:
        if self._display_rgba is None:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        self.set_zoom(self._zoom * factor, event.position())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._tool == "trace_draw" and self._is_drawing_trace:
            self._finish_active_trace(closed=True)
            return
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._display_rgba is None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.emptyClicked.emit()
            return

        pos = event.position()
        img_pt = self.widget_to_image(pos)
        h, w = self._display_rgba.shape[:2]

        # Right-click finishes active manual trace path
        if self._tool == "trace_draw" and event.button() == Qt.MouseButton.RightButton and self._is_drawing_trace:
            self._finish_active_trace(closed=False)
            return

        # Check if clicking split slider handle in split mode
        if self._view_mode == "split" and event.button() == Qt.MouseButton.LeftButton:
            split_x = self._pan.x() + (w * self._zoom) * self._split_ratio
            if abs(pos.x() - split_x) <= 12:
                self._dragging_split = True
                return

        # Middle mouse button or right mouse button or pan tool -> pan
        if (
            event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton)
            or (event.button() == Qt.MouseButton.LeftButton and self._tool == "pan")
        ):
            self._is_panning = True
            self._last_mouse_pos = pos
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return

        if event.button() == Qt.MouseButton.LeftButton:
            ix, iy = int(img_pt.x()), int(img_pt.y())
            cx = float(np.clip(img_pt.x(), 0, w))
            cy = float(np.clip(img_pt.y(), 0, h))

            if self._tool == "picker":
                if 0 <= ix < w and 0 <= iy < h:
                    r, g, b, _ = self._display_rgba[iy, ix]
                    self.colorPicked.emit((int(r), int(g), int(b)), (ix, iy))
                return

            if self._tool == "trace_wand":
                if 0 <= ix < w and 0 <= iy < h:
                    self.magicTraceClicked.emit((ix, iy))
                return

            if self._tool == "trace_draw":
                self._is_drawing_trace = True
                # If clicking near start point and at least 3 points, close loop
                if len(self._active_trace_pts) >= 3:
                    sx, sy = self._active_trace_pts[0]
                    dist_px = np.hypot((cx - sx) * self._zoom, (cy - sy) * self._zoom)
                    if dist_px < 12.0:
                        self._finish_active_trace(closed=True)
                        return
                self._active_trace_pts.append((cx, cy))
                self.update()
                return

            if self._tool == "cutout":
                self._is_drawing_cutout = True
                self._cutout_pts = [(cx, cy)]
                self.update()
                return

            if self._tool == "crop":
                self._is_cropping = True
                self._crop_start = QPointF(cx, cy)
                self._crop_end = self._crop_start
                self.update()
                return

            if self._tool in ("eraser", "restore", "pen_black", "pen_white"):
                self._is_painting = True
                self._stroke_buffer_rgba = (
                    self._display_rgba.copy()
                    if self._working_base_rgba is None
                    else self._working_base_rgba.copy()
                )
                self._last_paint_pt = (ix, iy)
                self._apply_brush_dab((ix, iy), (ix, iy))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._cursor_img_pos = self.widget_to_image(pos)

        if self._display_rgba is None:
            return

        h, w = self._display_rgba.shape[:2]
        ix, iy = int(self._cursor_img_pos.x()), int(self._cursor_img_pos.y())
        if 0 <= ix < w and 0 <= iy < h:
            r, g, b, a = self._display_rgba[iy, ix]
            self.cursorInfoChanged.emit(ix, iy, (int(r), int(g), int(b), int(a)))

        if self._dragging_split:
            img_left = self._pan.x()
            img_width = max(1.0, w * self._zoom)
            self._split_ratio = float(np.clip((pos.x() - img_left) / img_width, 0.02, 0.98))
            self.update()
            return

        if self._is_panning:
            delta = pos - self._last_mouse_pos
            self._pan += delta
            self._last_mouse_pos = pos
            self.update()
            return

        if self._is_drawing_cutout:
            cx = float(np.clip(self._cursor_img_pos.x(), 0, w))
            cy = float(np.clip(self._cursor_img_pos.y(), 0, h))
            if not self._cutout_pts or np.hypot(cx - self._cutout_pts[-1][0], cy - self._cutout_pts[-1][1]) >= 2.0:
                self._cutout_pts.append((cx, cy))
                self.update()
            return

        if self._tool == "trace_draw" and self._is_drawing_trace:
            if event.buttons() & Qt.MouseButton.LeftButton:
                cx = float(np.clip(self._cursor_img_pos.x(), 0, w))
                cy = float(np.clip(self._cursor_img_pos.y(), 0, h))
                if not self._active_trace_pts or np.hypot(cx - self._active_trace_pts[-1][0], cy - self._active_trace_pts[-1][1]) >= 3.0:
                    self._active_trace_pts.append((cx, cy))
            self.update()
            return

        if self._is_cropping and self._crop_start is not None:
            img_pt = self.widget_to_image(pos)
            self._crop_end = QPointF(np.clip(img_pt.x(), 0, w), np.clip(img_pt.y(), 0, h))
            self.update()
            return

        if self._is_painting and self._last_paint_pt is not None:
            ix = int(self._cursor_img_pos.x())
            iy = int(self._cursor_img_pos.y())
            self._apply_brush_dab(self._last_paint_pt, (ix, iy))
            self._last_paint_pt = (ix, iy)
            return

        if self._tool in ("eraser", "restore", "pen_black", "pen_white", "trace_draw"):
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging_split:
            self._dragging_split = False
            return

        if self._is_panning:
            self._is_panning = False
            self.set_tool(self._tool)
            return

        if self._is_drawing_cutout:
            self._is_drawing_cutout = False
            if len(self._cutout_pts) >= 3:
                self.cutoutSelected.emit(list(self._cutout_pts))
            self.update()
            return

        if self._is_cropping:
            self._is_cropping = False
            rect = self.get_crop_rect()
            if rect is not None:
                self.cropSelected.emit(rect)
            self.update()
            return

        if self._is_painting and self._stroke_buffer_rgba is not None:
            self._is_painting = False
            self._last_paint_pt = None
            desc_map = {
                "eraser": "Eraser Stroke",
                "restore": "Restore Brush",
                "pen_black": "Draw Black Line",
                "pen_white": "Draw White Mask",
            }
            committed = self._stroke_buffer_rgba.copy()
            self._stroke_buffer_rgba = None
            self.strokeCommitted.emit(committed, desc_map.get(self._tool, "Brush Edit"))

    def leaveEvent(self, event) -> None:
        self._cursor_img_pos = None
        self.update()

    # --- Rendering ---
    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 2.0)

        painter.fillRect(self.rect(), self._workspace_bg_color)

        if self._display_qimg is None or self._display_rgba is None:
            self._draw_empty_dropzone(painter)
            painter.end()
            return

        img_h, img_w = self._display_rgba.shape[:2]
        dest_rect = QRectF(
            self._pan.x(),
            self._pan.y(),
            img_w * self._zoom,
            img_h * self._zoom,
        )

        # Draw backdrop inside image bounds
        if self._view_mode == "svg" or self._backdrop_mode == "white":
            painter.fillRect(dest_rect, QColor("#FFFFFF"))
        elif self._backdrop_mode == "dark":
            painter.fillRect(dest_rect, QColor("#101216"))
        else:
            painter.drawTiledPixmap(dest_rect, self._checker_pixmap)

        painter.setPen(QPen(QColor("#2F3441"), 1.0))
        painter.drawRect(dest_rect)

        # Render content based on view mode
        if self._view_mode == "svg" and self._svg_qimg is not None:
            painter.drawImage(dest_rect, self._svg_qimg)
        elif self._view_mode == "split":
            split_x = dest_rect.left() + dest_rect.width() * self._split_ratio
            left_img = (
                self._display_qimg
                if self._svg_qimg is not None
                else (self._original_qimg or self._display_qimg)
            )
            right_img = self._svg_qimg if self._svg_qimg is not None else self._display_qimg

            painter.save()
            painter.setClipRect(
                QRectF(dest_rect.left(), dest_rect.top(), split_x - dest_rect.left(), dest_rect.height())
            )
            if left_img is not None:
                painter.drawImage(dest_rect, left_img)
            painter.restore()

            painter.save()
            painter.setClipRect(
                QRectF(split_x, dest_rect.top(), dest_rect.right() - split_x, dest_rect.height())
            )
            if self._svg_qimg is not None:
                painter.fillRect(dest_rect, QColor("#FFFFFF"))
            if right_img is not None:
                painter.drawImage(dest_rect, right_img)
            painter.restore()

            painter.setPen(QPen(QColor("#38BDF8"), 2.0))
            painter.drawLine(QPointF(split_x, dest_rect.top()), QPointF(split_x, dest_rect.bottom()))
            handle_center = QPointF(split_x, dest_rect.center().y())
            painter.setBrush(QColor("#0F172A"))
            painter.drawEllipse(handle_center, 13, 13)
            painter.setPen(QPen(QColor("#E2E8F0"), 1.5))
            painter.drawText(
                QRectF(split_x - 13, handle_center.y() - 13, 26, 26),
                Qt.AlignmentFlag.AlignCenter,
                "↔",
            )
        else:
            painter.drawImage(dest_rect, self._display_qimg)

        # Draw Live Vector Trace Overlay on top of image if enabled
        if self._show_trace_overlay or self._manual_trace_paths or self._active_trace_pts:
            self._draw_trace_overlays(painter)

        # Draw active Cutout Lasso polygon if present
        if len(self._cutout_pts) >= 2:
            poly = QPolygonF([self.image_to_widget(QPointF(x, y)) for x, y in self._cutout_pts])
            if not self._is_drawing_cutout and len(self._cutout_pts) >= 3:
                dim_path = QPainterPath()
                dim_path.addRect(dest_rect)
                sel_path = QPainterPath()
                sel_path.addPolygon(poly)
                sel_path.closeSubpath()
                painter.fillPath(dim_path.subtracted(sel_path), QColor(0, 0, 0, 125))

            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#0F172A"), 3.0))
            painter.drawPolygon(poly)
            painter.setPen(QPen(QColor("#FACC15"), 1.8, Qt.PenStyle.DashLine))
            painter.drawPolygon(poly)

        # Draw active Crop overlay if present
        crop_rect = self.get_crop_rect()
        if crop_rect is not None:
            x0, y0, x1, y1 = crop_rect
            p0 = self.image_to_widget(QPointF(x0, y0))
            p1 = self.image_to_widget(QPointF(x1, y1))
            crect = QRectF(p0, p1)

            dim_path = QPainterPath()
            dim_path.addRect(dest_rect)
            crop_path = QPainterPath()
            crop_path.addRect(crect)
            painter.fillPath(dim_path.subtracted(crop_path), QColor(0, 0, 0, 145))

            painter.setPen(QPen(QColor("#38BDF8"), 1.8, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(crect)

            badge_text = f"{x1 - x0} × {y1 - y0} px"
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(15, 23, 42, 210))
            badge_rect = QRectF(crect.left(), max(dest_rect.top(), crect.top() - 24), 110, 20)
            painter.drawRoundedRect(badge_rect, 4, 4)
            painter.setPen(QColor("#38BDF8"))
            font = painter.font()
            font.setPointSize(8)
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, badge_text)

        # Draw Brush / Eraser cursor ring
        if (
            self._tool in ("eraser", "restore", "pen_black", "pen_white")
            and self._cursor_img_pos is not None
        ):
            screen_pt = self.image_to_widget(self._cursor_img_pos)
            radius_px = max(2.0, (self._brush_size / 2.0) * self._zoom)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(0, 0, 0, 180), 2.5))
            painter.drawEllipse(screen_pt, radius_px, radius_px)
            ring_color = QColor("#F43F5E") if self._tool == "eraser" else QColor("#38BDF8")
            painter.setPen(QPen(ring_color, 1.5))
            painter.drawEllipse(screen_pt, radius_px, radius_px)

        painter.end()

    def _draw_trace_overlays(self, painter: QPainter) -> None:
        painter.save()
        # 1. Auto-traced vector contours in emerald green
        if self._show_trace_overlay and self._auto_trace_contours:
            pen_auto = QPen(QColor("#10B981"), 1.6)
            painter.setPen(pen_auto)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for cnt in self._auto_trace_contours:
                if len(cnt) < 2:
                    continue
                poly = QPolygonF([self.image_to_widget(QPointF(float(pt[0]), float(pt[1]))) for pt in cnt])
                painter.drawPolygon(poly)

        # 2. User manual traced paths in cyan
        if self._manual_trace_paths:
            pen_manual = QPen(QColor("#38BDF8"), 2.2)
            painter.setPen(pen_manual)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for pts, closed in self._manual_trace_paths:
                if len(pts) < 2:
                    continue
                poly = QPolygonF([self.image_to_widget(QPointF(x, y)) for x, y in pts])
                if closed:
                    painter.drawPolygon(poly)
                else:
                    painter.drawPolyline(poly)

        # 3. Active in-progress manual trace path
        if self._active_trace_pts:
            pen_active = QPen(QColor("#F43F5E"), 2.2)
            painter.setPen(pen_active)
            screen_pts = [self.image_to_widget(QPointF(x, y)) for x, y in self._active_trace_pts]
            if self._cursor_img_pos is not None:
                screen_pts.append(self.image_to_widget(self._cursor_img_pos))
            if len(screen_pts) >= 2:
                painter.drawPolyline(QPolygonF(screen_pts))
            painter.setBrush(QColor("#F43F5E"))
            for pt in screen_pts[:-1]:
                painter.drawEllipse(pt, 3.5, 3.5)

        painter.restore()

    def _draw_empty_dropzone(self, painter: QPainter) -> None:
        w, h = self.width(), self.height()
        card_w = min(500, w - 60)
        card_h = min(260, h - 60)
        rect = QRectF((w - card_w) / 2.0, (h - card_h) / 2.0, card_w, card_h)

        painter.setBrush(QColor("#1A1D24"))
        pen = QPen(QColor("#334155"), 2.0, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 14, 14)

        title_font = QFont()
        title_font.setPointSize(13)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor("#F1F5F9"))
        painter.drawText(
            QRectF(rect.left(), rect.top() + 55, rect.width(), 34),
            Qt.AlignmentFlag.AlignCenter,
            "Drop an Image Here or Click to Import",
        )

        sub_font = QFont()
        sub_font.setPointSize(10)
        painter.setFont(sub_font)
        painter.setPen(QColor("#94A3B8"))
        painter.drawText(
            QRectF(rect.left() + 20, rect.top() + 98, rect.width() - 40, 26),
            Qt.AlignmentFlag.AlignCenter,
            "Supports PNG, JPG, WEBP, SVG, BMP, TIFF, ICO",
        )

        pill_font = QFont()
        pill_font.setPointSize(9)
        painter.setFont(pill_font)
        painter.setPen(QColor("#38BDF8"))
        painter.drawText(
            QRectF(rect.left() + 16, rect.top() + 145, rect.width() - 32, 28),
            Qt.AlignmentFlag.AlignCenter,
            "Studio AI BG Remover  •  Cutout Lasso  •  Super-Resolution  •  Laser SVG Trace",
        )
