"""Image-to-Vector Tracing panel with clean workflow & progressive disclosure."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QCheckBox, QMessageBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import VectorLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox, hint

_COLOR_MODES = {"color_separation", "multicolor", "photo_simplify"}


class TracePanel(PanelPage):
    """Focused Vector Trace workflow with quick preview controls + dedicated Trace Studio launcher."""

    sendToVectorRequested = pyqtSignal()
    openStudioRequested = pyqtSignal(str)

    def __init__(self, canvas: StudioCanvas, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self._last_layers: list[VectorLayer] = []
        self._last_svg: str | None = None

        # --- Basic Trace Controls ---
        s_mode = self.section("Vector Trace", True)
        self.btn_open_studio = button(
            "Open Trace Studio…",
            "ws_trace",
            lambda: self.openStudioRequested.emit(str(self.cmb_mode.currentData() or "outlines")),
            primary=True,
        )
        self.btn_open_studio.setToolTip(
            "Open the dedicated Trace Studio window with side-by-side Split/Diff preview, node editing, selective tracing & laser prep (Ctrl+Alt+T)"
        )
        s_mode.addWidget(self.btn_open_studio)

        self.cmb_mode = combo([
            ("B&W Silhouette", "silhouette"),
            ("Laser Outlines", "outlines"),
            ("Line Art (Adaptive)", "line_art"),
            ("Single-Line Centerline", "centerline"),
            ("Edge Contours", "edges"),
            ("Color Separation", "color_separation"),
            ("Multi-Color", "multicolor"),
            ("High Precision", "high_precision"),
            ("Simplified Clean", "simplified"),
            ("Sketch", "sketch"),
            ("Crisp Logo", "logo"),
            ("Photo Simplify", "photo_simplify"),
        ], "silhouette", on_change=self._on_mode_changed)
        s_mode.addRow("Method", self.cmb_mode)

        self.sl_thresh = SliderRow("Threshold", 1, 254, 140)
        self.sl_colors = SliderRow("Colors", 2, 24, 6)
        self.sl_detail = SliderRow("Detail", 10, 100, 70, suffix="%")
        for w in (self.sl_thresh, self.sl_colors, self.sl_detail):
            s_mode.addWidget(w)
            w.valueChanged.connect(self._invalidate_cache)
        self.cmb_mode.currentIndexChanged.connect(self._invalidate_cache)

        self.lbl_stats = hint("Preview the vector trace before applying to a new layer.")
        s_mode.addWidget(self.lbl_stats)

        self.btn_preview = button("Preview", "eye", self._preview_trace)
        self.btn_apply = button("Apply", "check", self._commit_trace, primary=True)
        self.btn_cancel = button("Cancel", on_click=self._clear_overlay)
        self.btn_cancel.setEnabled(False)
        s_mode.addLayout(hbox(self.btn_preview, self.btn_apply, self.btn_cancel, spacing=5))
        s_mode.addWidget(button("Edit Paths in Vector Mode", "mode_vector", self.sendToVectorRequested.emit, tertiary=True))

        # --- Progressive Disclosure: Advanced Parameters ---
        s_adv = self.section("Advanced Options", False)
        self.sl_noise = SliderRow("Noise Filter", 0, 80, 4, suffix=" px")
        self.sl_smooth = SliderRow("Smoothing", 0.0, 1.34, 1.0, decimals=2)
        self.sl_corner = SliderRow("Corner Keep", 0, 100, 50, suffix="%")
        self.sl_minpath = SliderRow("Min Path Size", 0.0, 50.0, 4.0, decimals=1, suffix=" px")
        self.sl_simplify = SliderRow("Simplification", 0.0, 5.0, 0.8, decimals=2)
        self.sl_stroke = SliderRow("Stroke Width", 0.2, 10.0, 1.2, decimals=1, suffix=" px")
        for w in (self.sl_noise, self.sl_smooth, self.sl_corner, self.sl_minpath, self.sl_simplify, self.sl_stroke):
            s_adv.addWidget(w)
            w.valueChanged.connect(self._invalidate_cache)

        self.chk_curves = QCheckBox("Fit Smooth Bézier Curves")
        self.chk_curves.setChecked(True)
        self.chk_invert = QCheckBox("Invert Trace (Light Areas)")
        self.chk_rmbg = QCheckBox("Remove Background First")
        self.chk_cleanup = QCheckBox("Auto Path Cleanup")
        self.chk_cleanup.setChecked(True)
        for w in (self.chk_curves, self.chk_invert, self.chk_rmbg, self.chk_cleanup):
            s_adv.addWidget(w)
            w.toggled.connect(self._invalidate_cache)

        self._on_mode_changed(self.cmb_mode.currentData())

    def _on_mode_changed(self, mode: str) -> None:
        is_color = mode in _COLOR_MODES
        self.sl_colors.setVisible(is_color)
        self.sl_thresh.setVisible(not is_color)

    def _invalidate_cache(self, *_args) -> None:
        self._last_layers = []
        self._last_svg = None

    def _clear_overlay(self) -> None:
        self._invalidate_cache()
        self.canvas.set_overlay_image(None)
        self.btn_cancel.setEnabled(False)
        self.lbl_stats.setText("Preview cleared.")

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            try:
                self.ctrl.changed.disconnect(self._invalidate_cache)
            except TypeError:
                pass
        self.ctrl = ctrl
        self._last_layers = []
        self._last_svg = None
        self.btn_cancel.setEnabled(False)
        self.lbl_stats.setText("Preview the vector trace before applying to a new layer.")
        self.canvas.set_overlay_image(None)
        if ctrl is not None:
            ctrl.changed.connect(self._invalidate_cache)

    def _params(self):
        from lasercraft.vector.tracing import TraceParams

        return TraceParams(
            mode=self.cmb_mode.currentData(),
            threshold=self.sl_thresh.int_value(),
            detail_level=self.sl_detail.value() / 100.0,
            num_colors=self.sl_colors.int_value(),
            noise_filter=self.sl_noise.int_value(),
            smoothing=self.sl_smooth.value(),
            corner_preservation=self.sl_corner.value() / 100.0,
            min_path_size=self.sl_minpath.value(),
            curve_fitting=self.chk_curves.isChecked(),
            simplification=self.sl_simplify.value(),
            stroke_width=self.sl_stroke.value(),
            invert=self.chk_invert.isChecked(),
            remove_bg_first=self.chk_rmbg.isChecked(),
            cleanup_paths=self.chk_cleanup.isChecked(),
        )

    def _preview_trace(self) -> None:
        if not self.ctrl:
            return
        from lasercraft.vector.tracing import trace_image

        target_ctrl = self.ctrl
        comp = target_ctrl.doc.composite()
        params = self._params()

        def _done(result) -> None:
            if not target_ctrl or target_ctrl is not self.ctrl:
                return
            layers, svg_str, stats = result
            self._last_layers = layers
            self._last_svg = svg_str
            self.btn_cancel.setEnabled(True)
            self.lbl_stats.setText(
                f"{stats.get('paths', 0)} paths  ·  {stats.get('nodes', 0)} nodes  ·  {len(layers)} layer(s)"
            )
            from lasercraft.core.render import composite_document
            from lasercraft.core.document import Document

            tmp = Document(target_ctrl.doc.width, target_ctrl.doc.height)
            tmp.layers = list(layers)
            ov = composite_document(tmp, include_background=False)
            self.canvas.set_overlay_image(ov, opacity=0.85)

        self.tasks.run(
            trace_image,
            comp,
            params,
            label="Tracing Image to Vector",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "Trace Failed", str(exc)),
        )

    def _commit_trace(self) -> None:
        if not self.ctrl:
            return
        if self._last_layers:
            self._add_layers(self._last_layers)
            return
        from lasercraft.vector.tracing import trace_image

        target_ctrl = self.ctrl
        comp = target_ctrl.doc.composite()
        params = self._params()

        def _done(result) -> None:
            if not target_ctrl or target_ctrl is not self.ctrl:
                return
            layers, _svg, stats = result
            self.lbl_stats.setText(f"Created {len(layers)} layer(s) ({stats.get('paths', 0)} paths).")
            self._add_layers(layers)

        self.tasks.run(
            trace_image,
            comp,
            params,
            label="Tracing to Vector Layer",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "Trace Failed", str(exc)),
        )

    def _add_layers(self, layers: list[VectorLayer]) -> None:
        if not self.ctrl:
            return
        self.canvas.set_overlay_image(None)
        self.btn_cancel.setEnabled(False)
        with self.ctrl.edit("Trace Image to Vector"):
            for lyr in layers:
                clone = lyr.clone(fresh_id=True)
                clone.name = self.ctrl.doc.unique_layer_name(clone.name)
                self.ctrl.doc.add_layer(clone)
        self._last_layers = []
