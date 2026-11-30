"""High-precision interactive Studio Canvas V2.

Features:
- Multi-environment pasteboard (Studio Matte, Micro-Dots, Blueprint, Vignette, Clean)
- Crisp layered artboard elevation shadow + Figma-style artboard header tag
- Upgraded rulers with minor/major ticks & active artboard span highlight
- Draggable Before/After split curtain with circular handle & floating labels
- Floating Bottom-Center Viewport HUD (zoom, fit, grid, guides, rulers, snap, backdrop)
- Floating Top-Center Contextual Quick-Action Bar for active vector/raster selections
- Non-blocking Processing Pill indicator for background tasks
- Canvas right-click context menu & smooth animated zoom/pan
"""

from __future__ import annotations

import math
import os
from typing import Any

import cv2
import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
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
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import Document, Guide, RasterLayer, VectorLayer
from lasercraft.core.render import paint_document, qimage_from_rgba
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS
from lasercraft.ui import animations, icons, preferences, theme
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.widgets.common import vdivider
from lasercraft.vector.model import Shape

RULER_SIZE = 22


class StudioCanvas(QWidget):
    """Central document viewport for LaserCraft Studio V2."""

    fileDropped = pyqtSignal(str)
    emptyClicked = pyqtSignal()
    newDocumentRequested = pyqtSignal()
    themeStudioRequested = pyqtSignal()
    homeRequested = pyqtSignal()
    recentFileClicked = pyqtSignal(str)
    zoomChanged = pyqtSignal(float)
    cursorMoved = pyqtSignal(int, int, tuple)
    selectionShapesChanged = pyqtSignal(list)
    exportRequested = pyqtSignal()
    quickActionRequested = pyqtSignal(str)  # align_center | flip_h | rotate_cw | duplicate | delete | group | sel_invert | sel_feather | sel_keep | sel_clear
    viewFlagsChanged = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(320, 260)

        self.controller: DocumentController | None = None
        self._tool: CanvasTool | None = None

        self._zoom: float = 1.0
        self._pan: QPointF = QPointF(40.0, 40.0)
        self._view_rotation: float = 0.0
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

        p = preferences.current()
        self.show_rulers: bool = p.show_rulers
        self.show_grid: bool = p.show_grid
        self.grid_spacing: int = p.grid_spacing
        self.show_pixel_grid: bool = p.show_pixel_grid
        self.show_guides: bool = p.show_guides
        self.snap_to_grid: bool = p.snap_to_grid
        self.snap_to_guides: bool = p.snap_to_guides
        self.snap_to_objects: bool = p.snap_to_objects
        self.backdrop: str = p.canvas_backdrop
        self.show_hud: bool = p.show_floating_hud
        self.show_floating_selection_bar: bool = False

        self._drag_hover: bool = False
        self._welcome_hits: list[tuple[QRectF, str, Any]] = []
        self._hover_hit: str | None = None
        self._dragging_guide: Guide | None = None

        self.split_enabled: bool = False
        self.split_ratio: float = 0.5
        self._split_before_qimg: QImage | None = None
        self._dragging_split: bool = False

        self._overlay_qimg: QImage | None = None
        self._overlay_opacity: float = 1.0
        self._diagnostic_segments: list[tuple[tuple[float, float], tuple[float, float], str]] = []
        self.selected_shape_ids: list[str] = []

        self._ants_phase: float = 0.0
        self._selection_cache_ref: np.ndarray | None = None
        self._selection_cache_rev: int = -1
        self._selection_contours: list[np.ndarray] = []
        self._ants_timer = QTimer(self)
        self._ants_timer.setInterval(110)
        self._ants_timer.timeout.connect(self._tick_ants)

        self._probe_rev: int = -1
        self._probe_rgba: np.ndarray | None = None
        self._env_tile_cache: tuple[str, str, bool, QPixmap] | None = None
        self._hud_icon_buttons: list[tuple[QToolButton, str]] = []
        self._hover_over_split: bool = False
        self._hover_over_ruler: bool = False
        self._workspace_mode: str = "raster"
        self._workspace_accent: str | None = None

        self._checker_dark = self._make_checker(10, True)
        self._checker_light = self._make_checker(10, False)

        self._build_floating_hud()
        self._build_floating_context_bar()
        self._build_processing_pill()
        self._build_shortcut_hud_pill()
        self._sync_overlays()

    # ------------------------------------------------------------------
    # Floating Canvas HUD, Contextual Selection Bar & Processing Badge
    # ------------------------------------------------------------------
    def _build_floating_hud(self) -> None:
        self.hud = QFrame(self)
        self.hud.setObjectName("FloatingHUD")
        lay = QHBoxLayout(self.hud)
        lay.setContentsMargins(5, 2, 5, 2)
        lay.setSpacing(1)

        def _hud_btn(ic: str, tip: str, fn, checkable: bool = False) -> QToolButton:
            b = QToolButton(self.hud)
            b.setObjectName("Flat")
            b.setIcon(icons.icon(ic))
            b.setIconSize(QSize(13, 13))
            b.setFixedSize(24, 24)
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            self._hud_icon_buttons.append((b, ic))
            return b

        def _zoom_step(mult: float) -> None:
            base = self._target_zoom if self._zoom_anim_active else self._zoom
            self.set_zoom(base * mult, animate=True)

        lay.addWidget(_hud_btn("minus", "Zoom Out (Ctrl+-)", lambda: _zoom_step(1.0 / 1.25)))

        self.hud_zoom_btn = QToolButton(self.hud)
        self.hud_zoom_btn.setObjectName("Flat")
        self.hud_zoom_btn.setText("100%")
        self.hud_zoom_btn.setFixedHeight(24)
        self.hud_zoom_btn.setMinimumWidth(44)
        self.hud_zoom_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hud_zoom_btn.setToolTip("Zoom Level")
        self.hud_zoom_btn.clicked.connect(self._show_zoom_popup)
        lay.addWidget(self.hud_zoom_btn)

        lay.addWidget(_hud_btn("plus", "Zoom In (Ctrl+=)", lambda: _zoom_step(1.25)))
        lay.addWidget(_hud_btn("fit", "Fit to Screen (Ctrl+0)", lambda: self.fit_to_screen(animate=True)))

        lay.addWidget(vdivider(14))

        self.hud_view_btn = _hud_btn("grid", "Canvas View Options (Grid, Guides, Rulers, Snap, Backdrop)", self._show_view_options_popup)
        lay.addWidget(self.hud_view_btn)

        self.hud.adjustSize()

    def _build_floating_context_bar(self) -> None:
        self.ctx_bar = QFrame(self)
        self.ctx_bar.setObjectName("FloatingContextBar")
        self._ctx_lay = QHBoxLayout(self.ctx_bar)
        self._ctx_lay.setContentsMargins(8, 4, 8, 4)
        self._ctx_lay.setSpacing(3)
        self.ctx_bar.setVisible(False)

    def _build_processing_pill(self) -> None:
        self.proc_pill = QFrame(self)
        self.proc_pill.setObjectName("FloatingHUD")
        pl = QHBoxLayout(self.proc_pill)
        pl.setContentsMargins(12, 5, 12, 5)
        pl.setSpacing(7)
        self._proc_icon_lbl = QLabel()
        self._proc_icon_lbl.setPixmap(icons.pixmap("sparkle", 14, theme.current().accent))
        pl.addWidget(self._proc_icon_lbl)
        self.lbl_proc = QLabel("Processing...")
        self.lbl_proc.setStyleSheet("font-weight: 600;")
        pl.addWidget(self.lbl_proc)
        self.proc_pill.setVisible(False)

    def set_processing_state(self, active: bool, message: str = "Processing...") -> None:
        self.lbl_proc.setText(message)
        self.proc_pill.setVisible(active)
        if active:
            self.proc_pill.adjustSize()
            self._reposition_overlays()
            self.proc_pill.raise_()

    def _rebuild_context_bar(self) -> None:
        self.ctx_bar.hide()
        while self._ctx_lay.count():
            it = self._ctx_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not self.doc:
            return

        shapes = self.selected_shapes()
        has_raster_sel = self.doc.selection is not None

        def _cbtn(ic: str, tip: str, action: str, text: str = "") -> QToolButton:
            b = QToolButton(self.ctx_bar)
            b.setObjectName("Flat")
            b.setIcon(icons.icon(ic))
            b.setIconSize(QSize(14, 14))
            if text:
                b.setText(text)
                b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setToolTip(tip)
            b.setFixedHeight(24)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, a=action: self.quickActionRequested.emit(a))
            return b

        if shapes and self.show_floating_selection_bar:
            lbl = QLabel(f"{len(shapes)} selected" if len(shapes) > 1 else shapes[0].display_name())
            lbl.setObjectName("AccentBadge")
            self._ctx_lay.addWidget(lbl)
            self._ctx_lay.addWidget(vdivider(14))
            self._ctx_lay.addWidget(_cbtn("align_hcenter", "Center on Canvas", "align_center"))
            self._ctx_lay.addWidget(_cbtn("flip_h", "Flip Horizontal", "flip_h"))
            self._ctx_lay.addWidget(_cbtn("rotate_cw", "Rotate 90° CW", "rotate_cw"))
            self._ctx_lay.addWidget(_cbtn("duplicate", "Duplicate Selected", "duplicate"))
            if len(shapes) >= 2:
                self._ctx_lay.addWidget(_cbtn("group", "Group Shapes", "group"))
            self._ctx_lay.addWidget(vdivider(14))
            self._ctx_lay.addWidget(_cbtn("trash", "Delete Selected", "delete"))
            self._ctx_lay.activate()
            self.ctx_bar.adjustSize()
            self.ctx_bar.setVisible(True)
            self._reposition_overlays()
            self.ctx_bar.raise_()
        elif has_raster_sel:
            lbl = QLabel("Selection")
            lbl.setObjectName("AccentBadge")
            self._ctx_lay.addWidget(lbl)
            self._ctx_lay.addWidget(vdivider(14))
            self._ctx_lay.addWidget(_cbtn("scissors", "Keep Selected Cutout", "sel_keep", "Cutout"))
            self._ctx_lay.addWidget(_cbtn("selection_invert", "Invert Selection", "sel_invert"))
            self._ctx_lay.addWidget(_cbtn("feather", "Feather 3px", "sel_feather"))
            self._ctx_lay.addWidget(_cbtn("deselect", "Deselect (Ctrl+Shift+A)", "sel_clear"))
            self._ctx_lay.activate()
            self.ctx_bar.adjustSize()
            self.ctx_bar.setVisible(True)
            self._reposition_overlays()
            self.ctx_bar.raise_()
        else:
            self.ctx_bar.setVisible(False)

    def _sync_overlays(self) -> None:
        has_doc = self.doc is not None
        self.hud.setVisible(has_doc and self.show_hud)
        if has_doc:
            self.hud_zoom_btn.setText(f"{int(round(self._zoom * 100))}%")
            self.hud.resize(self.hud.sizeHint())
        self._rebuild_context_bar()
        self._reposition_overlays()

    def _reposition_overlays(self) -> None:
        w, h = self.width(), self.height()
        r = int(self.ruler_offset)
        if self.hud.isVisible():
            self.hud.resize(self.hud.sizeHint())
            hx = max(r + 12, w - self.hud.width() - 14)
            hy = max(r + 12, h - self.hud.height() - 12)
            self.hud.move(hx, hy)
            self.hud.raise_()
        if self.ctx_bar.isVisible():
            self.ctx_bar.resize(self.ctx_bar.sizeHint())
            cx = max(r + 10, (w + r - self.ctx_bar.width()) // 2)
            cy = r + 10
            self.ctx_bar.move(cx, cy)
            self.ctx_bar.raise_()
        if self.proc_pill.isVisible():
            self.proc_pill.resize(self.proc_pill.sizeHint())
            px = max(r + 10, (w + r - self.proc_pill.width()) // 2)
            py = (r + 48) if self.ctx_bar.isVisible() else (r + 12)
            self.proc_pill.move(px, py)
            self.proc_pill.raise_()
        if hasattr(self, "shortcut_hud") and self.shortcut_hud.isVisible():
            self.shortcut_hud.resize(self.shortcut_hud.sizeHint())
            sx = max(r + 10, (w + r - self.shortcut_hud.width()) // 2)
            sy = max(r + 16, h - self.shortcut_hud.height() - 48)
            self.shortcut_hud.move(sx, sy)
            self.shortcut_hud.raise_()

    def _build_shortcut_hud_pill(self) -> None:
        self.shortcut_hud = QFrame(self)
        self.shortcut_hud.setObjectName("ShortcutHudPill")
        self.shortcut_hud.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        sl = QHBoxLayout(self.shortcut_hud)
        sl.setContentsMargins(12, 6, 12, 6)
        sl.setSpacing(8)
        self._shud_icon = QLabel(self.shortcut_hud)
        self._shud_icon.setFixedSize(15, 15)
        self._shud_label = QLabel("", self.shortcut_hud)
        self._shud_label.setObjectName("Hint")
        self._shud_val = QLabel("", self.shortcut_hud)
        self._shud_val.setObjectName("AccentBadge")
        sl.addWidget(self._shud_icon)
        sl.addWidget(self._shud_label)
        sl.addWidget(self._shud_val)
        self.shortcut_hud.setVisible(False)
        self._shud_timer = QTimer(self)
        self._shud_timer.setSingleShot(True)
        self._shud_timer.setInterval(1150)
        self._shud_timer.timeout.connect(lambda: self.shortcut_hud.setVisible(False))

    def show_hud_feedback(self, title: str, value: str = "", icon_name: str = "sliders") -> None:
        """Briefly display a sleek tactile on-canvas pill (e.g. 'Brush Size: 42 px')."""
        pal = theme.current()
        self._shud_icon.setPixmap(icons.pixmap(icon_name, 14, self._workspace_accent or pal.accent))
        self._shud_label.setText(title)
        self._shud_val.setText(value)
        self._shud_val.setVisible(bool(value))
        self.shortcut_hud.adjustSize()
        self.shortcut_hud.setVisible(True)
        self._reposition_overlays()
        self._shud_timer.start()

    def set_workspace_atmosphere(self, mode_id: str, accent_hex: str | None = None) -> None:
        """Adapt subtle canvas surroundings & artboard registration marks to the active workspace."""
        self._workspace_mode = mode_id or "raster"
        self._workspace_accent = accent_hex
        self._env_tile_cache = None
        if hasattr(self, "shortcut_hud"):
            self._shud_timer.stop()
            self.shortcut_hud.setVisible(False)
        self.update()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._reposition_overlays()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._reposition_overlays()
        QTimer.singleShot(0, self._reposition_overlays)

    def _show_zoom_popup(self) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("fit"), "Fit to Screen (Ctrl+0)", lambda: self.fit_to_screen(animate=True))
        menu.addAction(icons.icon("actual_size"), "Actual Size (100%)", lambda: self.set_zoom(1.0, animate=True))
        menu.addSeparator()
        for pct in (25, 50, 75, 100, 150, 200, 400, 800):
            menu.addAction(f"{pct}%", lambda p=pct: self.set_zoom(p / 100.0, animate=True))
        menu.exec(self.hud_zoom_btn.mapToGlobal(self.hud_zoom_btn.rect().topLeft()))

    def _toggle_grid(self, checked: bool) -> None:
        self.show_grid = checked
        preferences.current().show_grid = checked
        preferences.manager().save(emit=False)
        self.viewFlagsChanged.emit()
        self.update()

    def _toggle_guides(self, checked: bool) -> None:
        self.show_guides = checked
        preferences.current().show_guides = checked
        preferences.manager().save(emit=False)
        self.viewFlagsChanged.emit()
        self.update()

    def _toggle_rulers(self, checked: bool) -> None:
        self.show_rulers = checked
        preferences.current().show_rulers = checked
        preferences.manager().save(emit=False)
        self._reposition_overlays()
        self.viewFlagsChanged.emit()
        self.update()

    def _toggle_snap(self, checked: bool) -> None:
        self.snap_to_objects = checked
        preferences.current().snap_to_objects = checked
        preferences.manager().save(emit=False)
        self.viewFlagsChanged.emit()

    def _cycle_backdrop(self) -> None:
        order = ("checker", "dark", "gray", "white")
        nxt = order[(order.index(self.backdrop) + 1) % len(order)] if self.backdrop in order else "checker"
        self.backdrop = nxt
        preferences.current().canvas_backdrop = nxt
        preferences.manager().save(emit=False)
        self.viewFlagsChanged.emit()
        self.update()

    def _show_view_options_popup(self) -> None:
        menu = QMenu(self)
        for label, ic, checked, fn in (
            ("Show Grid", "grid", self.show_grid, self._toggle_grid),
            ("Show Guides", "guides", self.show_guides, self._toggle_guides),
            ("Show Rulers", "ruler", self.show_rulers, self._toggle_rulers),
            ("Snap to Objects", "magnet", self.snap_to_objects, self._toggle_snap),
        ):
            act = menu.addAction(icons.icon(ic), label)
            act.setCheckable(True)
            act.setChecked(checked)
            act.toggled.connect(fn)
        menu.addSeparator()
        m_bg = menu.addMenu(icons.icon("checker"), "Artboard Backdrop")
        for label, key in (("Checkerboard", "checker"), ("Dark Matte", "dark"), ("Neutral Gray", "gray"), ("Pure White", "white")):
            act = m_bg.addAction(label)
            act.setCheckable(True)
            act.setChecked(self.backdrop == key)
            act.triggered.connect(lambda _=False, k=key: self._set_backdrop(k))
        m_env = menu.addMenu(icons.icon("canvas_env"), "Canvas Surround")
        cur_env = preferences.current().canvas_environment
        for label, key in (
            ("Match Theme", "theme"),
            ("Studio Matte", "studio_matte"),
            ("Micro-Dots", "micro_dots"),
            ("Blueprint Grid", "blueprint"),
            ("Vignette", "vignette"),
            ("Pure Clean", "clean"),
        ):
            act = m_env.addAction(label)
            act.setCheckable(True)
            act.setChecked(cur_env == key)
            act.triggered.connect(lambda _=False, k=key: self._set_canvas_env(k))
        menu.exec(self.hud_view_btn.mapToGlobal(self.hud_view_btn.rect().topLeft()))

    def _show_env_popup(self) -> None:
        self._show_view_options_popup()

    def _set_canvas_env(self, key: str) -> None:
        preferences.current().canvas_environment = key
        preferences.manager().save(emit=False)
        self._env_tile_cache = None
        self.update()

    def _set_backdrop(self, key: str) -> None:
        self.backdrop = key
        preferences.current().canvas_backdrop = key
        preferences.manager().save(emit=False)
        self.viewFlagsChanged.emit()
        self.update()

    # ------------------------------------------------------------------
    @staticmethod
    def _make_checker(tile: int = 10, dark: bool = True) -> QPixmap:
        c1 = QColor("#21242d" if dark else "#e5e7ee")
        c2 = QColor("#2c303c" if dark else "#f7f8fb")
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

    def refresh_theme(self) -> None:
        self._env_tile_cache = None
        for btn, ic in self._hud_icon_buttons:
            btn.setIcon(icons.icon(ic))
        self._proc_icon_lbl.setPixmap(icons.pixmap("sparkle", 14, theme.current().accent))
        self._sync_overlays()
        self.update()

    def _sync_ants_timer(self) -> None:
        has_sel = self.doc is not None and self.doc.selection is not None
        if has_sel and not self._ants_timer.isActive():
            self._ants_timer.start()
        elif not has_sel and self._ants_timer.isActive():
            self._ants_timer.stop()

    def _apply_effective_cursor(self) -> None:
        if not self.doc:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if self._panning:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_held:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._dragging_split or self._hover_over_split:
            self.setCursor(Qt.CursorShape.SplitHCursor)
        elif self._hover_over_ruler:
            self.setCursor(Qt.CursorShape.ArrowCursor)
        elif self._tool is not None:
            self.setCursor(self._tool.cursor())
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None, fit: bool = True) -> None:
        if self._tool is not None:
            self._tool.deactivate()
        if self.controller is not None:
            for sig, slot in (
                (self.controller.changed, self._on_doc_changed),
                (self.controller.previewChanged, self._on_preview_changed),
                (self.controller.selectionChanged, self._on_doc_changed),
            ):
                try:
                    sig.disconnect(slot)
                except TypeError:
                    pass
        self.controller = ctrl
        self.selected_shape_ids.clear()
        self._probe_rev = -1
        self._probe_rgba = None
        self._selection_cache_ref = None
        self._selection_cache_rev = -1
        self._selection_contours = []
        self._dragging_guide = None
        self._dragging_split = False
        self.split_enabled = False
        self._split_before_qimg = None
        self._overlay_qimg = None
        self._diagnostic_segments = []
        self._zoom_anim_active = False
        self._zoom_timer.stop()
        if ctrl is not None:
            ctrl.changed.connect(self._on_doc_changed)
            ctrl.previewChanged.connect(self._on_preview_changed)
            ctrl.selectionChanged.connect(self._on_doc_changed)
            if fit:
                self.fit_to_screen()
            if self._tool is not None:
                self._tool.activate()
        self.selectionShapesChanged.emit([])
        self._sync_ants_timer()
        self._apply_effective_cursor()
        self._sync_overlays()
        self.update()

    def _on_preview_changed(self) -> None:
        self._probe_rev = -1
        self.update()

    def _on_doc_changed(self) -> None:
        self._probe_rev = -1
        self._sync_ants_timer()
        self._rebuild_context_bar()
        self.update()

    def set_tool(self, tool: CanvasTool | None) -> None:
        if self._tool is not None:
            self._tool.deactivate()
        self._tool = tool
        if tool is not None:
            tool.activate()
        self._apply_effective_cursor()
        self.update()

    def set_selected_shapes(self, shape_ids: list[str]) -> None:
        self.selected_shape_ids = list(dict.fromkeys(shape_ids))
        self.selectionShapesChanged.emit(self.selected_shapes())
        self._rebuild_context_bar()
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
    @property
    def view_rotation(self) -> float:
        return self._view_rotation

    def set_view_rotation(self, angle_deg: float) -> None:
        self._view_rotation = float(angle_deg) % 360.0
        if self._view_rotation > 180.0:
            self._view_rotation -= 360.0
        self.update()

    def reset_view_rotation(self) -> None:
        if abs(self._view_rotation) > 1e-4:
            self._view_rotation = 0.0
            self.update()

    def _doc_center_widget(self) -> QPointF:
        r = self.ruler_offset
        if not self.doc:
            return QPointF(self.width() * 0.5, self.height() * 0.5)
        return QPointF(
            self.doc.width * 0.5 * self._zoom + self._pan.x() + r,
            self.doc.height * 0.5 * self._zoom + self._pan.y() + r,
        )

    def doc_to_widget(self, pt: QPointF) -> QPointF:
        r = self.ruler_offset
        return QPointF(pt.x() * self._zoom + self._pan.x() + r, pt.y() * self._zoom + self._pan.y() + r)

    def widget_to_doc(self, pt: QPointF) -> QPointF:
        r = self.ruler_offset
        wpt = pt
        if abs(self._view_rotation) > 1e-4 and self.doc is not None:
            c = self._doc_center_widget()
            rad = math.radians(-self._view_rotation)
            ca, sa = math.cos(rad), math.sin(rad)
            dx, dy = pt.x() - c.x(), pt.y() - c.y()
            wpt = QPointF(c.x() + dx * ca - dy * sa, c.y() + dx * sa + dy * ca)
        return QPointF(
            (wpt.x() - r - self._pan.x()) / max(self._zoom, 1e-6),
            (wpt.y() - r - self._pan.y()) / max(self._zoom, 1e-6),
        )

    def doc_rect_to_widget(self, rect: QRectF) -> QRectF:
        return QRectF(self.doc_to_widget(rect.topLeft()), self.doc_to_widget(rect.bottomRight()))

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
        self.hud_zoom_btn.setText(f"{int(round(self._zoom * 100))}%")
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
            self.hud_zoom_btn.setText(f"{int(round(self._zoom * 100))}%")
            self.zoomChanged.emit(self._zoom)
            self.update()

    def fit_to_screen(self, animate: bool = False) -> None:
        if not self.doc:
            return
        r = self.ruler_offset
        pad_x = 64.0
        pad_y = 76.0
        avail_w = max(80.0, self.width() - r - pad_x)
        avail_h = max(80.0, self.height() - r - pad_y)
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
            self.hud_zoom_btn.setText(f"{int(round(self._zoom * 100))}%")
            self.zoomChanged.emit(self._zoom)
            self.update()

    def fit_rect(self, rect: QRectF) -> None:
        if not self.doc or rect.isNull():
            return
        self._zoom_anim_active = False
        self._zoom_timer.stop()
        r = self.ruler_offset
        avail_w = max(80.0, self.width() - r - 96.0)
        avail_h = max(80.0, self.height() - r - 110.0)
        z = float(np.clip(min(avail_w / max(10.0, rect.width()), avail_h / max(10.0, rect.height())), 0.05, 32.0))
        cx, cy = rect.center().x(), rect.center().y()
        self._zoom = self._target_zoom = z
        self._pan = self._target_pan = QPointF((self.width() - r) / 2.0 - cx * z, (self.height() - r) / 2.0 - cy * z)
        self.hud_zoom_btn.setText(f"{int(round(self._zoom * 100))}%")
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
    # Drag & Drop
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
    # Input Events & Context Menu
    # ------------------------------------------------------------------
    def contextMenuEvent(self, event) -> None:
        if not self.doc:
            return
        if self._tool and self._tool.handles_right_click():
            event.accept()
            return
        menu = QMenu(self)
        menu.addAction(icons.icon("fit"), "Fit to Screen (Ctrl+0)", lambda: self.fit_to_screen(animate=True))
        menu.addAction(icons.icon("actual_size"), "Actual Size (100%)", lambda: self.set_zoom(1.0, animate=True))
        menu.addSeparator()
        if self.selected_shapes():
            menu.addAction(icons.icon("align_hcenter"), "Center on Canvas", lambda: self.quickActionRequested.emit("align_center"))
            menu.addAction(icons.icon("flip_h"), "Flip Horizontal", lambda: self.quickActionRequested.emit("flip_h"))
            menu.addAction(icons.icon("rotate_cw"), "Rotate 90° CW", lambda: self.quickActionRequested.emit("rotate_cw"))
            menu.addAction(icons.icon("duplicate"), "Duplicate Selected", lambda: self.quickActionRequested.emit("duplicate"))
            if len(self.selected_shapes()) >= 2:
                menu.addAction(icons.icon("group"), "Group Selected", lambda: self.quickActionRequested.emit("group"))
            menu.addAction(icons.icon("trash"), "Delete Selected", lambda: self.quickActionRequested.emit("delete"))
            menu.addSeparator()
        elif self.doc.selection is not None:
            menu.addAction(icons.icon("scissors"), "Keep Selection Cutout", lambda: self.quickActionRequested.emit("sel_keep"))
            menu.addAction(icons.icon("selection_invert"), "Invert Selection", lambda: self.quickActionRequested.emit("sel_invert"))
            menu.addAction(icons.icon("deselect"), "Deselect (Ctrl+Shift+A)", lambda: self.quickActionRequested.emit("sel_clear"))
            menu.addSeparator()
        elif isinstance(self.doc.active_layer, RasterLayer):
            menu.addAction(icons.icon("ws_cutout"), "Remove Background...", lambda: self.quickActionRequested.emit("open_cutout"))
            menu.addAction(icons.icon("adjust"), "Adjust Tone & Color...", lambda: self.quickActionRequested.emit("open_adjust"))
            menu.addAction(icons.icon("ws_trace"), "Trace to Vector...", lambda: self.quickActionRequested.emit("open_trace"))
            menu.addAction(icons.icon("ws_enhance"), "Upscale & Enhance...", lambda: self.quickActionRequested.emit("open_enhance"))
            menu.addSeparator()
        m_view = menu.addMenu(icons.icon("grid"), "View Options")
        a_grid = m_view.addAction(icons.icon("grid"), "Show Grid")
        a_grid.setCheckable(True)
        a_grid.setChecked(self.show_grid)
        a_grid.toggled.connect(self._toggle_grid)
        a_guides = m_view.addAction(icons.icon("guides"), "Show Guides")
        a_guides.setCheckable(True)
        a_guides.setChecked(self.show_guides)
        a_guides.toggled.connect(self._toggle_guides)
        a_rulers = m_view.addAction(icons.icon("ruler"), "Show Rulers")
        a_rulers.setCheckable(True)
        a_rulers.setChecked(self.show_rulers)
        a_rulers.toggled.connect(self._toggle_rulers)
        a_snap = m_view.addAction(icons.icon("magnet"), "Snap to Objects")
        a_snap.setCheckable(True)
        a_snap.setChecked(self.snap_to_objects)
        a_snap.toggled.connect(self._toggle_snap)
        menu.addSeparator()
        menu.addAction(icons.icon("export"), "Export Artwork...", self.exportRequested.emit)
        menu.exec(event.globalPos())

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
            self._apply_effective_cursor()
            return
        if self._tool and self._tool.key_press(event):
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace) and self.doc:
            if self.selected_shape_ids:
                self.quickActionRequested.emit("delete")
                return
            if self.doc.selection is not None:
                self.quickActionRequested.emit("sel_clear")
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            self._apply_effective_cursor()
            return
        if self._tool and self._tool.key_release(event):
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        if self._space_held or self._panning:
            self._space_held = False
            self._panning = False
            self._apply_effective_cursor()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.setFocus()
        pos = event.position()
        if not self.doc:
            if event.button() == Qt.MouseButton.LeftButton:
                for rect, action, _payload in self._welcome_hits:
                    if rect.contains(pos):
                        if action == "new":
                            self.newDocumentRequested.emit()
                        elif action == "open":
                            self.emptyClicked.emit()
                        elif action == "home":
                            self.homeRequested.emit()
                        return
            return

        if self.show_rulers and event.button() == Qt.MouseButton.LeftButton:
            if pos.y() < RULER_SIZE and pos.x() > RULER_SIZE:
                self._dragging_guide = Guide("h", self.widget_to_doc(pos).y())
                self.show_guides = True
                self.viewFlagsChanged.emit()
                self.update()
                return
            if pos.x() < RULER_SIZE and pos.y() > RULER_SIZE:
                self._dragging_guide = Guide("v", self.widget_to_doc(pos).x())
                self.show_guides = True
                self.viewFlagsChanged.emit()
                self.update()
                return

        if self.split_enabled and self._split_before_qimg is not None and event.button() == Qt.MouseButton.LeftButton:
            doc_rect = self.doc_rect_to_widget(QRectF(0, 0, self.doc.width, self.doc.height))
            sx = doc_rect.left() + doc_rect.width() * self.split_ratio
            if abs(pos.x() - sx) <= 14 and doc_rect.top() - 8 <= pos.y() <= doc_rect.bottom() + 8:
                self._dragging_split = True
                self._apply_effective_cursor()
                return

        if event.button() == Qt.MouseButton.MiddleButton or (
            self._space_held and event.button() == Qt.MouseButton.LeftButton
        ):
            self._zoom_anim_active = False
            self._zoom_timer.stop()
            self._panning = True
            self._pan_last = pos
            self._apply_effective_cursor()
            return

        if self._tool:
            if event.button() == Qt.MouseButton.LeftButton:
                self._tool.mouse_press(self.widget_to_doc(pos), event)
            elif event.button() == Qt.MouseButton.RightButton and self._tool.handles_right_click():
                self._tool.mouse_press(self.widget_to_doc(pos), event)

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
            self.cursorMoved.emit(ix, iy, self._sample_pixel(ix, iy))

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

        # Dynamic hover cursor feedback over rulers and split curtain divider
        over_ruler = self.show_rulers and (pos.x() < RULER_SIZE or pos.y() < RULER_SIZE)
        over_split = False
        if self.split_enabled and self._split_before_qimg is not None and not over_ruler:
            doc_rect = self.doc_rect_to_widget(QRectF(0, 0, self.doc.width, self.doc.height))
            sx = doc_rect.left() + doc_rect.width() * self.split_ratio
            over_split = abs(pos.x() - sx) <= 14 and doc_rect.top() - 8 <= pos.y() <= doc_rect.bottom() + 8
        if over_ruler != self._hover_over_ruler or over_split != self._hover_over_split:
            self._hover_over_ruler = over_ruler
            self._hover_over_split = over_split
            self._apply_effective_cursor()

        if self._tool:
            self._tool.mouse_move(doc_pt, event)
        if self.show_rulers:
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._dragging_guide is not None and event.button() == Qt.MouseButton.LeftButton:
            g = self._dragging_guide
            self._dragging_guide = None
            if self.controller and ((g.orientation == "h" and pos.y() > RULER_SIZE) or (g.orientation == "v" and pos.x() > RULER_SIZE)):
                with self.controller.edit("Add Guide", structure=False):
                    self.controller.doc.guides.append(g)
            self.update()
            return

        if self._dragging_split and event.button() == Qt.MouseButton.LeftButton:
            self._dragging_split = False
            self._apply_effective_cursor()
            return

        if self._panning and event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.LeftButton):
            self._panning = False
            self._apply_effective_cursor()
            return

        if self.doc and self._tool and event.button() == Qt.MouseButton.LeftButton:
            self._tool.mouse_release(self.widget_to_doc(pos), event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self.doc and self._tool:
            self._tool.mouse_double_click(self.widget_to_doc(event.position()), event)

    def leaveEvent(self, event) -> None:
        self._cursor_widget = None
        self._cursor_doc = None
        self._hover_hit = None
        self._hover_over_ruler = False
        self._hover_over_split = False
        self.update()

    def _sample_pixel(self, x: int, y: int) -> tuple[int, int, int, int]:
        if not self.doc:
            return (0, 0, 0, 0)
        if (
            len(self.doc.layers) == 1
            and isinstance(self.doc.layers[0], RasterLayer)
            and self.doc.layers[0].visible
            and self.doc.layers[0].opacity >= 0.999
            and self.doc.background is None
        ):
            lyr = self.doc.layers[0]
            arr = lyr.rendered()
            lx, ly = x - lyr.x, y - lyr.y
            if 0 <= lx < arr.shape[1] and 0 <= ly < arr.shape[0]:
                r, g, b, a = arr[ly, lx]
                return (int(r), int(g), int(b), int(a))
            return (0, 0, 0, 0)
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
        else:
            self._ants_timer.stop()

    # ------------------------------------------------------------------
    # Painting — Calm Studio Environment & Crisp Artboard Presence
    # ------------------------------------------------------------------
    def _effective_env(self, pal: theme.ThemeSpec) -> str:
        pref_env = preferences.current().canvas_environment
        if pref_env and pref_env != "theme":
            return pref_env
        mode_envs = {
            "photo": "vignette",
            "vector": "blueprint",
            "laser": "blueprint",
            "trace": "micro_dots",
        }
        return mode_envs.get(self._workspace_mode, getattr(pal, "canvas_style", "studio_matte"))

    def _get_env_tile(self, env: str, pal: theme.ThemeSpec) -> QPixmap:
        ws_col = self._workspace_accent or pal.accent
        key_col = pal.text_faint if env == "micro_dots" else (ws_col if pal.dark else pal.border_strong)
        if self._env_tile_cache is not None:
            c_env, c_col, c_dark, c_pm = self._env_tile_cache
            if c_env == env and c_col == key_col and c_dark == pal.dark:
                return c_pm
        if env == "micro_dots":
            step = 24
            pm = QPixmap(step, step)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            col = QColor(key_col)
            col.setAlpha(28 if pal.dark else 38)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(col)
            p.drawEllipse(QPointF(step / 2.0, step / 2.0), 0.9, 0.9)
            p.end()
        else:
            step = 32
            pm = QPixmap(step, step)
            pm.fill(Qt.GlobalColor.transparent)
            p = QPainter(pm)
            col = QColor(key_col)
            col.setAlpha(15 if pal.dark else 24)
            p.setPen(QPen(col, 1.0))
            p.drawLine(0, 0, 0, step)
            p.drawLine(0, 0, step, 0)
            p.end()
        self._env_tile_cache = (env, key_col, pal.dark, pm)
        return pm

    def _paint_pasteboard_environment(self, painter: QPainter, pal: theme.ThemeSpec) -> None:
        p = preferences.current()
        env = self._effective_env(pal)
        if p.minimal_effects_mode or env == "clean":
            return
        w, h = self.width(), self.height()
        painter.save()
        if env in ("micro_dots", "blueprint") and p.surface_textures:
            painter.drawTiledPixmap(self.rect(), self._get_env_tile(env, pal))
        elif env in ("vignette", "studio_matte"):
            rad = QRadialGradient(w * 0.5, h * 0.46, max(w, h) * 0.68)
            c_mid = QColor(pal.panel if pal.dark else "#ffffff")
            c_mid.setAlpha(34 if env == "vignette" else 18)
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
        self._paint_pasteboard_environment(painter, pal)

        if not self.doc:
            self._paint_empty_canvas(painter)
            if self._drag_hover:
                self._paint_drop_overlay(painter)
            painter.end()
            return

        r = self.ruler_offset
        if self.show_rulers:
            painter.save()
            painter.setClipRect(QRectF(r, r, self.width() - r, self.height() - r))

        doc_rect = self.doc_rect_to_widget(QRectF(0, 0, self.doc.width, self.doc.height))
        rotated = abs(self._view_rotation) > 1e-4
        if rotated:
            painter.save()
            c = self._doc_center_widget()
            painter.translate(c.x(), c.y())
            painter.rotate(self._view_rotation)
            painter.translate(-c.x(), -c.y())

        # Subtle Figma-like artboard title whisper above top-left edge (shows physical mm in Laser mode!)
        if doc_rect.top() > r + 18 and doc_rect.width() > 140:
            painter.save()
            f = QFont()
            f.setPixelSize(10)
            f.setWeight(QFont.Weight.Medium)
            painter.setFont(f)
            painter.setPen(QColor(pal.text_faint))
            if self._workspace_mode == "laser":
                dpi = max(1.0, float(self.doc.dpi))
                w_mm = self.doc.width * 25.4 / dpi
                h_mm = self.doc.height * 25.4 / dpi
                tag = f"{self.doc.name}   ·   {w_mm:.1f} × {h_mm:.1f} mm  ({self.doc.width} × {self.doc.height} px)"
            else:
                tag = f"{self.doc.name}   ·   {self.doc.width} × {self.doc.height} px"
            painter.drawText(QPointF(doc_rect.left() + 1, doc_rect.top() - 7), tag)
            painter.restore()

        # Layered soft studio elevation shadow around artboard
        sh = max(0, min(100, pal.shadow_intensity))
        if sh > 0 and not preferences.current().minimal_effects_mode:
            for spread, dy, alpha_scale in ((20, 6, 0.11), (11, 4, 0.18), (5, 2, 0.28), (2, 1, 0.36)):
                c = QColor(0, 0, 0, int(sh * alpha_scale))
                painter.fillRect(doc_rect.adjusted(-spread // 2, dy, spread // 2, spread // 2 + dy), c)

        # Document transparency backdrop
        if self.backdrop == "white":
            painter.fillRect(doc_rect, QColor("#FFFFFF"))
        elif self.backdrop == "dark":
            painter.fillRect(doc_rect, QColor("#121316"))
        elif self.backdrop == "gray":
            painter.fillRect(doc_rect, QColor("#808080"))
        else:
            painter.drawTiledPixmap(doc_rect, self._checker_dark if pal.dark else self._checker_light)

        # Render document
        t = QTransform()
        t.translate(self._pan.x() + r, self._pan.y() + r)
        t.scale(self._zoom, self._zoom)

        if self.split_enabled and self._split_before_qimg is not None:
            split_x = doc_rect.left() + doc_rect.width() * self.split_ratio
            painter.save()
            painter.setClipRect(QRectF(doc_rect.left(), doc_rect.top(), split_x - doc_rect.left(), doc_rect.height()))
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 3.0)
            painter.drawImage(doc_rect, self._split_before_qimg)
            painter.restore()

            painter.save()
            painter.setClipRect(QRectF(split_x, doc_rect.top(), doc_rect.right() - split_x, doc_rect.height()))
            painter.setWorldTransform(t, True)
            paint_document(painter, self.doc, smooth=self._zoom < 3.0)
            painter.restore()

            # Tactile split divider with circular drag handle & Before/After tags
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(pal.accent), 2.0))
            painter.drawLine(QPointF(split_x, doc_rect.top()), QPointF(split_x, doc_rect.bottom()))
            mid_y = doc_rect.center().y()
            painter.setBrush(QColor(pal.panel))
            painter.setPen(QPen(QColor(pal.accent), 2.0))
            painter.drawEllipse(QPointF(split_x, mid_y), 13.0, 13.0)
            painter.setPen(QPen(QColor(pal.text), 1.5))
            painter.drawLine(QPointF(split_x - 4, mid_y - 3), QPointF(split_x - 7, mid_y))
            painter.drawLine(QPointF(split_x - 7, mid_y), QPointF(split_x - 4, mid_y + 3))
            painter.drawLine(QPointF(split_x + 4, mid_y - 3), QPointF(split_x + 7, mid_y))
            painter.drawLine(QPointF(split_x + 7, mid_y), QPointF(split_x + 4, mid_y + 3))
            f_tag = QFont()
            f_tag.setPixelSize(9)
            f_tag.setBold(True)
            painter.setFont(f_tag)
            for tag_txt, tx in (("BEFORE", split_x - 62), ("AFTER", split_x + 10)):
                tr = QRectF(tx, doc_rect.top() + 10, 52, 18)
                pill_bg = QColor(pal.panel)
                pill_bg.setAlpha(215)
                painter.setPen(QPen(QColor(pal.border_strong), 1.0))
                painter.setBrush(pill_bg)
                painter.drawRoundedRect(tr, 4, 4)
                painter.setPen(QColor(pal.text))
                painter.drawText(tr, Qt.AlignmentFlag.AlignCenter, tag_txt)
            painter.restore()
        else:
            painter.save()
            painter.setClipRect(doc_rect)
            painter.setWorldTransform(t, True)
            paint_document(painter, self.doc, smooth=self._zoom < 3.0)
            painter.restore()

        if self._overlay_qimg is not None:
            painter.save()
            painter.setOpacity(self._overlay_opacity)
            painter.drawImage(doc_rect, self._overlay_qimg)
            painter.restore()

        # Crisp 1px artboard boundary + subtle workspace-specific corner registration marks
        ws_col = QColor(self._workspace_accent or pal.accent)
        frame_col = QColor(ws_col)
        frame_col.setAlpha(120 if self._workspace_mode == "laser" else 0)
        painter.setPen(QPen(frame_col if self._workspace_mode == "laser" else QColor(pal.border_strong), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(doc_rect)
        if self._workspace_mode in ("photo", "vector", "trace", "laser") and doc_rect.width() > 80 and doc_rect.height() > 80:
            painter.save()
            tick_col = QColor(ws_col)
            tick_col.setAlpha(135 if pal.dark else 155)
            painter.setPen(QPen(tick_col, 1.25))
            arm = 9.0
            off = 5.0
            l, tp, rt, bt = doc_rect.left(), doc_rect.top(), doc_rect.right(), doc_rect.bottom()
            # Four crisp exterior L-bracket registration marks
            for cx, cy, sx, sy in ((l - off, tp - off, 1, 1), (rt + off, tp - off, -1, 1), (l - off, bt + off, 1, -1), (rt + off, bt + off, -1, -1)):
                painter.drawLine(QPointF(cx, cy), QPointF(cx + sx * arm, cy))
                painter.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * arm))
            # Laser fabrication origin crosshair (0,0 mm)
            if self._workspace_mode == "laser":
                painter.setPen(QPen(tick_col, 1.0))
                painter.drawEllipse(QPointF(l, tp), 3.5, 3.5)
            painter.restore()

        if self.show_grid and self.grid_spacing * self._zoom >= 6.0:
            grid_col = QColor(0, 0, 0, 34) if (self.backdrop == "white" or (self.backdrop == "checker" and not pal.dark)) else QColor(255, 255, 255, 32)
            self._paint_grid(painter, doc_rect, self.grid_spacing, grid_col)
        if self.show_pixel_grid and self._zoom >= 8.0:
            self._paint_grid(painter, doc_rect, 1, QColor(128, 128, 128, 52))

        if self.show_guides:
            self._paint_guides(painter)

        if self._diagnostic_segments:
            for p1, p2, col in self._diagnostic_segments:
                painter.setPen(QPen(QColor(col), 2.2))
                painter.drawLine(self.doc_to_widget(QPointF(*p1)), self.doc_to_widget(QPointF(*p2)))

        if self.doc.selection is not None:
            self._paint_selection(painter)

        if self._tool:
            painter.save()
            self._tool.paint_overlay(painter)
            painter.restore()

        if rotated:
            painter.restore()
            # Subtle view rotation pill top-right
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            badge_r = QRectF(self.width() - 104, r + 10, 92, 22)
            bg = QColor(pal.panel)
            bg.setAlpha(215)
            painter.setBrush(bg)
            painter.setPen(QPen(QColor(pal.border_strong), 1.0))
            painter.drawRoundedRect(badge_r, 6, 6)
            f_rot = QFont()
            f_rot.setPixelSize(10)
            f_rot.setBold(True)
            painter.setFont(f_rot)
            painter.setPen(QColor(pal.accent))
            painter.drawText(badge_r, Qt.AlignmentFlag.AlignCenter, f"View {self._view_rotation:+.0f}°")
            painter.restore()

        if self.show_rulers:
            painter.restore()
            self._paint_rulers(painter, doc_rect)

        if self._drag_hover:
            self._paint_drop_overlay(painter)

        painter.end()

    def _paint_drop_overlay(self, painter: QPainter) -> None:
        pal = theme.current()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        veil = QColor(pal.window)
        veil.setAlpha(185)
        painter.fillRect(self.rect(), veil)
        margin = 24
        rect = QRectF(margin, margin, self.width() - margin * 2, self.height() - margin * 2)
        bg = QColor(pal.accent)
        bg.setAlpha(24)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(pal.accent), 2.0, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, max(10, pal.corner_radius + 4), max(10, pal.corner_radius + 4))
        f = QFont()
        f.setPointSize(13)
        f.setBold(True)
        painter.setFont(f)
        painter.setPen(QColor(pal.text))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "Drop Image, SVG, RAW, or .lcproj to Open")
        painter.restore()

    def _paint_grid(self, painter: QPainter, doc_rect: QRectF, step: int, color: QColor) -> None:
        assert self.doc is not None
        if step <= 0:
            return
        painter.save()
        painter.setPen(QPen(color, 1.0))
        vis_tl = self.widget_to_doc(QPointF(self.ruler_offset, self.ruler_offset))
        vis_br = self.widget_to_doc(QPointF(float(self.width()), float(self.height())))
        x0 = max(step, int(math.floor(max(0.0, vis_tl.x()) / step)) * step)
        x1 = min(self.doc.width, int(math.ceil(min(float(self.doc.width), vis_br.x()))))
        y0 = max(step, int(math.floor(max(0.0, vis_tl.y()) / step)) * step)
        y1 = min(self.doc.height, int(math.ceil(min(float(self.doc.height), vis_br.y()))))
        top_y = max(self.ruler_offset, doc_rect.top())
        bot_y = min(float(self.height()), doc_rect.bottom())
        left_x = max(self.ruler_offset, doc_rect.left())
        right_x = min(float(self.width()), doc_rect.right())
        for x in range(x0, x1, step):
            wx = self.doc_to_widget(QPointF(float(x), 0.0)).x()
            if left_x <= wx <= right_x:
                painter.drawLine(QPointF(wx, top_y), QPointF(wx, bot_y))
        for y in range(y0, y1, step):
            wy = self.doc_to_widget(QPointF(0.0, float(y))).y()
            if top_y <= wy <= bot_y:
                painter.drawLine(QPointF(left_x, wy), QPointF(right_x, wy))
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
        painter.setPen(QPen(QColor(pal.accent_secondary), 1.1, Qt.PenStyle.DashLine))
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
        cur_rev = self.controller.revision if self.controller else -1
        if self._selection_cache_ref is not sel or self._selection_cache_rev != cur_rev:
            self._selection_cache_ref = sel
            self._selection_cache_rev = cur_rev
            binary = (sel >= 128).astype(np.uint8) * 255
            cnts, _ = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            self._selection_contours = [c.reshape(-1, 2) for c in cnts if len(c) >= 2]
        if not self._selection_contours:
            return
        path = QPainterPath()
        for cnt in self._selection_contours:
            path.moveTo(self.doc_to_widget(QPointF(float(cnt[0][0]), float(cnt[0][1]))))
            for pt in cnt[1:]:
                path.lineTo(self.doc_to_widget(QPointF(float(pt[0]), float(pt[1]))))
            path.closeSubpath()
        painter.save()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#000000"), 1.25))
        painter.drawPath(path)
        dash_pen = QPen(QColor("#FFFFFF"), 1.25)
        dash_pen.setDashPattern([4, 4])
        dash_pen.setDashOffset(self._ants_phase)
        painter.setPen(dash_pen)
        painter.drawPath(path)
        painter.restore()

    def _paint_rulers(self, painter: QPainter, doc_rect: QRectF) -> None:
        pal = theme.current()
        r = RULER_SIZE
        painter.save()
        painter.fillRect(0, 0, self.width(), r, QColor(pal.sidebar))
        painter.fillRect(0, 0, r, self.height(), QColor(pal.sidebar))

        # Active artboard span highlight along rulers
        span_col = QColor(pal.accent)
        span_col.setAlpha(24 if pal.dark else 20)
        painter.fillRect(QRectF(max(float(r), doc_rect.left()), 0, max(0.0, doc_rect.right() - max(float(r), doc_rect.left())), r), span_col)
        painter.fillRect(QRectF(0, max(float(r), doc_rect.top()), r, max(0.0, doc_rect.bottom() - max(float(r), doc_rect.top()))), span_col)

        painter.setPen(QPen(QColor(pal.divider), 1.0))
        painter.drawLine(0, r, self.width(), r)
        painter.drawLine(r, 0, r, self.height())

        raw_step = 75.0 / max(self._zoom, 1e-4)
        exp = 10 ** math.floor(math.log10(max(raw_step, 1e-3)))
        step = max(1.0, exp * (1 if raw_step / exp < 2 else (2 if raw_step / exp < 5 else 5)))
        sub_step = step / 5.0

        font = QFont()
        font.setPixelSize(9)
        painter.setFont(font)

        tick_col = QColor(pal.text_faint)
        sub_col = QColor(pal.divider)

        start_x = math.floor(self.widget_to_doc(QPointF(r, 0)).x() / step) * step
        end_x = self.widget_to_doc(QPointF(self.width(), 0)).x()
        x = start_x
        while x <= end_x:
            wx = self.doc_to_widget(QPointF(x, 0)).x()
            if wx >= r:
                painter.setPen(QPen(tick_col, 1.0))
                painter.drawLine(QPointF(wx, r - 7), QPointF(wx, r))
                painter.drawText(QPointF(wx + 3, r - 9), f"{int(round(x))}")
            # Minor sub-ticks
            painter.setPen(QPen(sub_col, 1.0))
            for k in range(1, 5):
                swx = self.doc_to_widget(QPointF(x + k * sub_step, 0)).x()
                if r <= swx <= self.width():
                    painter.drawLine(QPointF(swx, r - 3), QPointF(swx, r))
            x += step

        start_y = math.floor(self.widget_to_doc(QPointF(0, r)).y() / step) * step
        end_y = self.widget_to_doc(QPointF(0, self.height())).y()
        y = start_y
        while y <= end_y:
            wy = self.doc_to_widget(QPointF(0, y)).y()
            if wy >= r:
                painter.setPen(QPen(tick_col, 1.0))
                painter.drawLine(QPointF(r - 7, wy), QPointF(r, wy))
                painter.save()
                painter.translate(r - 9, wy + 3)
                painter.rotate(-90)
                painter.drawText(QPointF(0, 0), f"{int(round(y))}")
                painter.restore()
            painter.setPen(QPen(sub_col, 1.0))
            for k in range(1, 5):
                swy = self.doc_to_widget(QPointF(0, y + k * sub_step)).y()
                if r <= swy <= self.height():
                    painter.drawLine(QPointF(r - 3, swy), QPointF(r, swy))
            y += step

        if self._cursor_widget is not None:
            painter.setPen(QPen(QColor(pal.accent), 1.5))
            painter.drawLine(QPointF(self._cursor_widget.x(), 0), QPointF(self._cursor_widget.x(), r))
            painter.drawLine(QPointF(0, self._cursor_widget.y()), QPointF(r, self._cursor_widget.y()))

        painter.fillRect(0, 0, r, r, QColor(pal.panel))
        painter.setPen(QPen(QColor(pal.divider), 1.0))
        painter.drawRect(0, 0, r, r)
        painter.restore()

    def _paint_empty_canvas(self, painter: QPainter) -> None:
        """Minimal, calm open empty state when all editor document tabs are closed."""
        pal = theme.current()
        self._welcome_hits.clear()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        cx, cy = self.width() / 2.0, self.height() / 2.0

        pm = icons.pixmap("brand_laser", 34, pal.text_faint)
        painter.drawPixmap(int(cx - 17), int(cy - 68), pm)

        f1 = QFont()
        f1.setPointSize(13)
        f1.setBold(True)
        painter.setFont(f1)
        painter.setPen(QColor(pal.text))
        painter.drawText(QRectF(cx - 220, cy - 22, 440, 26), Qt.AlignmentFlag.AlignCenter, "No Active Document")

        f2 = QFont()
        f2.setPointSize(9)
        painter.setFont(f2)
        painter.setPen(QColor(pal.text_faint))
        painter.drawText(QRectF(cx - 240, cy + 6, 480, 20), Qt.AlignmentFlag.AlignCenter, "Drop a file onto this canvas, create a new artboard, or visit the Studio Home.")

        btn_w, btn_h, gap = 122.0, 32.0, 8.0
        total = btn_w * 3 + gap * 2
        bx0 = cx - total / 2.0
        by = cy + 38.0
        br = max(5, pal.corner_radius)
        f_btn = QFont()
        f_btn.setPointSize(9)
        f_btn.setBold(True)
        painter.setFont(f_btn)
        for i, (aid, lbl, prim) in enumerate((("new", "New Canvas", True), ("open", "Open File", False), ("home", "Studio Home", False))):
            brect = QRectF(bx0 + i * (btn_w + gap), by, btn_w, btn_h)
            self._welcome_hits.append((brect, aid, ""))
            hov = self._hover_hit == f"{aid}:"
            if prim:
                painter.setBrush(QColor(pal.accent_hover if hov else pal.accent))
                painter.setPen(Qt.PenStyle.NoPen)
                tcol = pal.accent_text
            else:
                painter.setBrush(QColor(pal.button_hover if hov else pal.button))
                painter.setPen(QPen(QColor(pal.accent if hov else pal.border_strong), 1.0))
                tcol = pal.text
            painter.drawRoundedRect(brect, br, br)
            painter.setPen(QColor(tcol))
            painter.drawText(brect, Qt.AlignmentFlag.AlignCenter, lbl)

        painter.restore()
