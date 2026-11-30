"""Laser Cutting & Engraving preparation panel with clean workflow & progressive disclosure."""

from __future__ import annotations

from PyQt6.QtWidgets import QCheckBox, QFileDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer, VectorLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui import theme
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox


class LaserPanel(PanelPage):
    def __init__(
        self,
        canvas: StudioCanvas,
        parent: QWidget | None = None,
        tasks: TaskManager | None = None,
    ) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self._report = None

        # --- Basic Laser Preparation ---
        s_opt = self.section("Laser Preparation", True)
        from lasercraft.laser.optimizer import LASER_PRESETS
        from lasercraft.ui.workspaces.laser_ops import LaserOperationsWidget

        self.cmb_preset = combo([(p.name, k) for k, p in LASER_PRESETS.items()], on_change=self._on_preset_changed)
        s_opt.addRow("Machine", self.cmb_preset)

        self.ops_widget = LaserOperationsWidget(self.canvas)
        self.ops_widget.operationsChanged.connect(lambda: self._toggle_cut_preview(True) if self.chk_preview.isChecked() else None)
        s_opt.addWidget(self.ops_widget)

        s_opt.addWidget(button("Optimize Paths", "optimize", self._run_optimize, primary=True))
        s_opt.addLayout(hbox(
            button("Check", "warning", self._run_validate),
            button("SVG", "export", self._export_laser_svg),
            button("DXF", "export", self._export_laser_dxf),
            spacing=5,
        ))

        self.chk_preview = QCheckBox("Preview Cut / Score && Travel")
        self.chk_preview.toggled.connect(self._toggle_cut_preview)
        s_opt.addWidget(self.chk_preview)

        self.lbl_summary = QLabel("Run Check Geometry to inspect overlaps and open paths.")
        self.lbl_summary.setObjectName("NumericValue")
        self.lbl_summary.setWordWrap(True)
        s_opt.addWidget(self.lbl_summary)

        self.issue_list = QListWidget()
        self.issue_list.setObjectName("BorderedList")
        self.issue_list.setMaximumHeight(130)
        self.issue_list.currentRowChanged.connect(self._on_issue_selected)
        self.issue_list.setVisible(False)
        s_opt.addWidget(self.issue_list)

        # --- Progressive Disclosure: Detailed Optimization Settings ---
        s_adv = self.section("Optimization Settings", False)
        self.chk_dedup = QCheckBox("Remove Duplicate Lines")
        self.chk_dedup.setChecked(True)
        self.chk_join = QCheckBox("Join Close Endpoints")
        self.chk_join.setChecked(True)
        self.chk_norm = QCheckBox("Normalize Hairline Strokes")
        self.chk_norm.setChecked(True)
        self.chk_order = QCheckBox("Optimize Cut Order (Inner-First)")
        self.chk_order.setChecked(True)
        self.sl_simp = SliderRow("Simplification", 0.0, 3.0, 0.5, decimals=2, suffix=" px")
        for w in (self.chk_dedup, self.chk_join, self.chk_norm, self.chk_order, self.sl_simp):
            s_adv.addWidget(w)
        s_adv.addWidget(button("Split Layers by Color", "layers", self._separate_colors))

        # --- Progressive Disclosure: Raster Engraving Prep ---
        s_ras = self.section("Raster Engraving Prep", False)
        self.cmb_dither = combo([
            ("Floyd-Steinberg Dither", "floyd_steinberg"),
            ("Jarvis-Judice-Ninke", "jarvis"),
            ("Bayer Halftone", "bayer"),
            ("High-Contrast Threshold", "threshold"),
            ("Adaptive Line Art", "adaptive"),
            ("Sketch Edge Art", "line_art"),
        ], "floyd_steinberg")
        s_ras.addRow("Method", self.cmb_dither)
        self.sl_rthresh = SliderRow("Threshold", 1, 254, 128)
        self.sl_rcont = SliderRow("Contrast", 0.5, 2.5, 1.2, decimals=2)
        self.chk_rinv = QCheckBox("Invert Engraving")
        for w in (self.sl_rthresh, self.sl_rcont, self.chk_rinv):
            s_ras.addWidget(w)
        s_ras.addWidget(button("Apply Engraving Prep", "ws_laser", self._run_raster_prep))

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            try:
                self.ctrl.changed.disconnect(self._on_doc_changed)
            except TypeError:
                pass
        self.ctrl = ctrl
        self._report = None
        self.issue_list.clear()
        self.issue_list.setVisible(False)
        self.canvas.set_diagnostic_segments([])
        if self.chk_preview.isChecked():
            self.chk_preview.setChecked(False)
        if ctrl is not None:
            ctrl.changed.connect(self._on_doc_changed)
        self.ops_widget.set_controller(ctrl)

    def _on_doc_changed(self) -> None:
        if self._report is not None:
            self._report = None
            self.issue_list.clear()
            self.issue_list.setVisible(False)
            self.canvas.set_diagnostic_segments([])
        self.ops_widget.refresh()
        if self.chk_preview.isChecked():
            self._toggle_cut_preview(True)

    def _on_preset_changed(self, preset_key: str) -> None:
        from lasercraft.laser.optimizer import LASER_PRESETS

        preset = LASER_PRESETS.get(preset_key)
        if not preset:
            return
        self.chk_dedup.setChecked(preset.remove_duplicates)
        self.chk_join.setChecked(preset.join_open_tol > 0.0)
        self.chk_order.setChecked(preset.order_paths)
        self.sl_simp.setValue(preset.simplify_tol)

    def _vector_layers(self, unlocked_only: bool = False) -> list[VectorLayer]:
        if not self.ctrl:
            return []
        return self.ctrl.doc.visible_vector_layers(unlocked_only=unlocked_only)

    def _run_validate(self) -> None:
        layers = self._vector_layers(unlocked_only=False)
        if not layers:
            self.issue_list.clear()
            self.issue_list.setVisible(False)
            self.lbl_summary.setText("No visible vector layers to check.")
            return
        from lasercraft.laser.validator import validate_layers

        rep = validate_layers(layers)
        self._report = rep
        self.issue_list.clear()
        segs = []
        pal = theme.current()
        color_map = {"error": pal.danger, "warning": pal.warning, "info": pal.info}
        for iss in rep.issues:
            prefix = {"error": "[ERR]", "warning": "[WARN]", "info": "[INFO]"}.get(iss.severity, "")
            self.issue_list.addItem(QListWidgetItem(f"{prefix} {iss.code}: {iss.message}"))
            col = color_map.get(iss.severity, pal.warning)
            for p1, p2 in iss.highlight_segments:
                segs.append((p1, p2, col))
        self.issue_list.setVisible(bool(rep.issues))
        self.canvas.set_diagnostic_segments(segs)
        self.lbl_summary.setText(
            f"Paths: {rep.total_paths} ({rep.closed_paths} closed, {rep.open_paths} open)  ·  Nodes: {rep.total_nodes}\n"
            f"Cut: {rep.cut_length_px:.0f} px  ·  Travel: {rep.travel_length_px:.0f} px  ·  Est: {rep.estimated_seconds:.1f}s\n"
            f"Issues: {len(rep.issues)}"
        )

    def _on_issue_selected(self, row: int) -> None:
        if not self._report or not (0 <= row < len(self._report.issues)):
            return
        iss = self._report.issues[row]
        if iss.highlight_segments:
            self.canvas.set_diagnostic_segments([(p1, p2, theme.current().danger) for p1, p2 in iss.highlight_segments])

    def _run_optimize(self) -> None:
        if not self.ctrl:
            return
        layers = self._vector_layers(unlocked_only=True)
        if not layers:
            self.lbl_summary.setText("No unlocked visible vector layers to optimize.")
            return
        from lasercraft.laser.optimizer import LASER_PRESETS, OptimizeOptions, optimize_for_laser

        preset = LASER_PRESETS.get(self.cmb_preset.currentData())
        simp_tol = float(self.sl_simp.value())
        opts = OptimizeOptions(
            remove_duplicates=self.chk_dedup.isChecked(),
            join_open_paths=self.chk_join.isChecked(),
            join_tolerance=(preset.join_open_tol if (preset and preset.join_open_tol > 0) else 1.5),
            simplify=simp_tol > 0.0,
            simplify_tolerance=simp_tol,
            normalize_strokes=self.chk_norm.isChecked(),
            cut_stroke_mm=preset.cut_stroke_mm if preset else 0.1,
            dpi=preset.dpi if preset else float(self.ctrl.doc.dpi),
            order_paths=self.chk_order.isChecked(),
            inner_first=True,
            separate_by_color=False,
        )
        new_layers, stats = optimize_for_laser(layers, opts)
        with self.ctrl.edit("Optimize Vector for Laser"):
            for orig, opt_lyr in zip(layers, new_layers):
                orig.shapes = opt_lyr.shapes
        self.lbl_summary.setText(
            f"Optimized: -{stats.get('removed_duplicates', 0)} duplicates, "
            f"+{stats.get('joined_paths', 0)} joined, "
            f"nodes {stats.get('nodes_before', 0)} → {stats.get('nodes_after', 0)}"
        )
        self.canvas.set_diagnostic_segments([])
        if self.chk_preview.isChecked():
            self._toggle_cut_preview(True)

    def _separate_colors(self) -> None:
        if not self.ctrl:
            return
        layers = self._vector_layers(unlocked_only=True)
        if not layers:
            return
        from lasercraft.laser.optimizer import separate_by_color

        separated = separate_by_color(layers)
        if not separated:
            self.lbl_summary.setText("No vector shapes found to split by color.")
            return
        with self.ctrl.edit("Separate Laser Layers by Color"):
            for lyr in layers:
                self.ctrl.doc.remove_layer(lyr.id)
            for lyr in separated:
                self.ctrl.doc.add_layer(lyr)

    def _toggle_cut_preview(self, on: bool) -> None:
        if not on or not self.ctrl:
            self.canvas.set_overlay_image(None)
            return
        from lasercraft.laser.optimizer import render_cut_engrave_preview

        layers = self._vector_layers(unlocked_only=False)
        if not layers:
            self.canvas.set_overlay_image(None)
            return
        ov = render_cut_engrave_preview(self.ctrl.doc.width, self.ctrl.doc.height, layers)
        self.canvas.set_overlay_image(ov, opacity=0.9)

    def _export_laser_svg(self) -> None:
        if not self.ctrl:
            return
        layers = self._vector_layers(unlocked_only=False)
        if not layers:
            QMessageBox.information(self, "No Vector Layers", "Create or trace at least one vector layer first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Laser-Ready SVG", "laser_design.svg", "SVG Files (*.svg)")
        if not path:
            return
        if not path.lower().endswith(".svg"):
            path += ".svg"
        from lasercraft.laser.optimizer import LASER_PRESETS
        from lasercraft.vector.svg_io import export_svg

        preset = LASER_PRESETS.get(self.cmb_preset.currentData())
        dpi = preset.dpi if preset else float(self.ctrl.doc.dpi)
        try:
            svg_str = export_svg(self.ctrl.doc.width, self.ctrl.doc.height, layers, laser_friendly=True, dpi=dpi)
            with open(path, "w", encoding="utf-8") as f:
                f.write(svg_str)
            self.lbl_summary.setText(f"Exported: {path}")
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not write laser SVG:\n{exc}")

    def _export_laser_dxf(self) -> None:
        if not self.ctrl:
            return
        layers = self._vector_layers(unlocked_only=False)
        if not layers:
            QMessageBox.information(self, "No Vector Layers", "Create or trace at least one vector layer first.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export Laser-Ready DXF", "laser_design.dxf", "DXF Files (*.dxf)")
        if not path:
            return
        if not path.lower().endswith(".dxf"):
            path += ".dxf"
        from lasercraft.laser.optimizer import LASER_PRESETS
        from lasercraft.vector.exporters import export_dxf

        preset = LASER_PRESETS.get(self.cmb_preset.currentData())
        dpi = preset.dpi if preset else float(self.ctrl.doc.dpi)
        try:
            export_dxf(path, self.ctrl.doc.width, self.ctrl.doc.height, layers, dpi=dpi)
            self.lbl_summary.setText(f"Exported DXF: {path}")
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not write laser DXF:\n{exc}")

    def _run_raster_prep(self) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        from lasercraft.laser.optimizer import prepare_raster_for_engraving

        method = self.cmb_dither.currentData()
        thresh = self.sl_rthresh.int_value()
        cont = self.sl_rcont.value()
        inv = self.chk_rinv.isChecked()
        src = lyr.rendered().copy()
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id

        def _apply(res) -> None:
            if target_ctrl is not self.ctrl:
                return
            tlyr = target_ctrl.doc.get(target_lyr_id)
            if not isinstance(tlyr, RasterLayer) or target_ctrl.doc.is_effectively_locked(tlyr):
                return
            with target_ctrl.edit(f"Laser Raster Prep ({method})", structure=False):
                tlyr.image = res
                tlyr.mask = None
                tlyr.adjustments.clear()

        if self.tasks is not None:
            self.tasks.run(
                prepare_raster_for_engraving,
                src,
                method=method,
                threshold=thresh,
                contrast=cont,
                invert=inv,
                label=f"Preparing Raster ({method})",
                on_done=_apply,
                on_error=lambda exc: QMessageBox.warning(self, "Laser Raster Prep Failed", str(exc)),
            )
        else:
            res = prepare_raster_for_engraving(src, method=method, threshold=thresh, contrast=cont, invert=inv)
            _apply(res)
