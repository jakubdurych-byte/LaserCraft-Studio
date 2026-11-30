"""Background Removal, Mask Refinement & Background Replacement panel with Progressive Disclosure."""

from __future__ import annotations

import numpy as np
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QCheckBox, QFileDialog, QGridLayout, QLabel, QMessageBox, QVBoxLayout, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import ColorButton, PanelPage, SliderRow, button, combo, hbox, hint


class CutoutPanel(PanelPage):
    """Focused Background Removal workflow: choose method -> Preview -> Apply or Cancel, with Advanced collapsed."""

    def __init__(self, canvas: StudioCanvas, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self._bg_image: np.ndarray | None = None
        self._before_rgba: np.ndarray | None = None
        self._preview_rgba: np.ndarray | None = None
        self._preview_lyr_id: str | None = None

        # --- Basic Workflow (immediately accessible) ---
        s_basic = self.section("Background Removal", True)
        self.cmb_mode = combo([
            ("AI Subject (Auto)", "general"),
            ("AI Portrait / Hair", "portrait"),
            ("AI Product / Studio", "product"),
            ("AI Animal / Fur", "animal"),
            ("AI Object / Logo", "object"),
            ("Auto-Border Color", "smart_border"),
            ("Remove White BG", "white_bg"),
            ("Remove Black BG", "black_bg"),
        ], "general", on_change=self._on_mode_changed)
        s_basic.addRow("Method", self.cmb_mode)

        self.lbl_status = hint("Choose a method, preview the result, then Apply.")
        s_basic.addWidget(self.lbl_status)

        self.btn_preview = button("Preview", "eye", self._preview_removal)
        self.btn_apply = button("Apply", "check", self._apply_removal, primary=True)
        self.btn_cancel = button("Cancel", on_click=self._cancel_preview)
        self.btn_cancel.setEnabled(False)
        s_basic.addLayout(hbox(self.btn_preview, self.btn_apply, self.btn_cancel, spacing=5))

        self.chk_split = QCheckBox("Before / After Split")
        self.chk_split.toggled.connect(self._toggle_split)
        s_basic.addWidget(self.chk_split)

        # --- Progressive Disclosure: Advanced Edge & Alpha Options ---
        s_adv = self.section("Advanced Options", False)
        self.chk_refine = QCheckBox("Edge Refinement && Alpha Matting")
        self.chk_refine.setChecked(True)
        self.chk_decontam = QCheckBox("Color Decontamination")
        self.chk_decontam.setChecked(True)
        self.sl_tolerance = SliderRow("Color Tolerance", 1, 100, 30)
        self.sl_halo = SliderRow("Halo Removal", 0, 8, 1, suffix=" px")
        self.sl_feather = SliderRow("Edge Feather", 0, 15, 0, suffix=" px")
        self.sl_smooth = SliderRow("Edge Smooth", 0, 8, 1)
        for w in (self.chk_refine, self.chk_decontam, self.sl_tolerance, self.sl_halo, self.sl_feather, self.sl_smooth):
            s_adv.addWidget(w)

        # --- Progressive Disclosure: Mask & Selection Refinement ---
        s_sel = self.section("Mask & Selection", False)
        grid = QGridLayout()
        grid.setSpacing(5)
        grid.addWidget(button("Select Subject", "subject", self._select_subject), 0, 0)
        grid.addWidget(button("Invert", "selection_invert", lambda: self._mod_sel("invert")), 0, 1)
        grid.addWidget(button("Expand +2px", "selection_expand", lambda: self._mod_sel("expand")), 1, 0)
        grid.addWidget(button("Contract -2px", "selection_contract", lambda: self._mod_sel("contract")), 1, 1)
        grid.addWidget(button("Feather 3px", "feather", lambda: self._mod_sel("feather")), 2, 0)
        grid.addWidget(button("Deselect", "deselect", self._clear_sel), 2, 1)
        s_sel.addLayout(grid)
        s_sel.addLayout(hbox(
            button("Keep Inside", "scissors", lambda: self._apply_sel_cutout(True)),
            button("Delete Inside", "trash", lambda: self._apply_sel_cutout(False), danger=True),
            spacing=5,
        ))

        # --- Progressive Disclosure: Background Replacement & Shadow ---
        s_bg = self.section("Replace Background", False)
        self.cmb_bg = combo([
            ("Transparent", "transparent"),
            ("Solid Color", "solid"),
            ("Gradient", "gradient"),
            ("Custom Image...", "image"),
            ("Blur Original", "blur_original"),
        ], "solid", on_change=self._sync_bg_controls)
        s_bg.addRow("Type", self.cmb_bg)

        self.col_bg1 = ColorButton("#FFFFFF")
        self.col_bg2 = ColorButton("#1E293B")
        self._bg_colors_row = QWidget()
        self._bg_colors_row.setLayout(hbox(QLabel("Color"), self.col_bg1, self.col_bg2, None, spacing=6))
        s_bg.addWidget(self._bg_colors_row)

        self.btn_pick_img = button("Choose Image...", "open", self._pick_bg_image)
        s_bg.addWidget(self.btn_pick_img)

        self.sl_bg_blur = SliderRow("Blur Radius", 1, 50, 15, suffix=" px")
        self.sl_bg_bright = SliderRow("Brightness", -100, 100, 0)
        s_bg.addWidget(self.sl_bg_blur)
        s_bg.addWidget(self.sl_bg_bright)

        self.chk_shadow = QCheckBox("Drop Shadow")
        self.chk_shadow.toggled.connect(self._sync_shadow_controls)
        s_bg.addWidget(self.chk_shadow)

        self._shadow_box = QWidget()
        shl = QVBoxLayout(self._shadow_box)
        shl.setContentsMargins(0, 0, 0, 0)
        shl.setSpacing(4)
        self.sl_sh_blur = SliderRow("Shadow Blur", 1, 60, 18, suffix=" px")
        self.sl_sh_op = SliderRow("Shadow Opacity", 5, 100, 45, suffix="%")
        self.sl_sh_ox = SliderRow("Offset X", -60, 60, 0, suffix=" px")
        self.sl_sh_oy = SliderRow("Offset Y", -60, 60, 12, suffix=" px")
        for w in (self.sl_sh_blur, self.sl_sh_op, self.sl_sh_ox, self.sl_sh_oy):
            shl.addWidget(w)
        s_bg.addWidget(self._shadow_box)

        s_bg.addWidget(button("Apply Background", "check", self._apply_bg_replace))

        self._on_mode_changed(self.cmb_mode.currentData())
        self._sync_bg_controls(self.cmb_bg.currentData())
        self._sync_shadow_controls(False)

    def _on_mode_changed(self, mode: str) -> None:
        is_color_method = mode in ("smart_border", "white_bg", "black_bg")
        self.sl_tolerance.setVisible(is_color_method)
        self.chk_refine.setVisible(not is_color_method)
        self.chk_decontam.setVisible(not is_color_method)
        self.sl_halo.setVisible(not is_color_method)
        self.sl_smooth.setVisible(not is_color_method)

    def _sync_bg_controls(self, kind: str) -> None:
        self._bg_colors_row.setVisible(kind in ("solid", "gradient"))
        self.col_bg2.setVisible(kind == "gradient")
        self.btn_pick_img.setVisible(kind == "image")
        self.sl_bg_blur.setVisible(kind == "blur_original")
        self.sl_bg_bright.setVisible(kind in ("blur_original", "image"))

    def _sync_shadow_controls(self, enabled: bool) -> None:
        self._shadow_box.setVisible(enabled)

    def set_controller(self, ctrl: DocumentController | None) -> None:
        self._cancel_preview()
        self.ctrl = ctrl
        self._before_rgba = None
        self.chk_split.setChecked(False)

    def _active_raster(self) -> RasterLayer | None:
        if not self.ctrl:
            return None
        lyr = self.ctrl.doc.active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return None
        return lyr

    def _compute_removal(self, src: np.ndarray, mode: str) -> np.ndarray:
        if mode == "smart_border":
            from lasercraft.raster.cutout import remove_bg_smart_border

            return remove_bg_smart_border(src, tolerance=self.sl_tolerance.int_value(), feather=max(1, self.sl_feather.int_value()))
        if mode == "white_bg":
            from lasercraft.raster.cutout import remove_bg_color

            return remove_bg_color(src, target_rgb=(255, 255, 255), tolerance=self.sl_tolerance.int_value(), feather=max(1, self.sl_feather.int_value()))
        if mode == "black_bg":
            from lasercraft.raster.cutout import remove_bg_color

            return remove_bg_color(src, target_rgb=(0, 0, 0), tolerance=self.sl_tolerance.int_value(), feather=max(1, self.sl_feather.int_value()))
        from lasercraft.raster.cutout import CutoutOptions, remove_background_ai

        opts = CutoutOptions(
            mode=mode,
            refine_edges=self.chk_refine.isChecked(),
            decontaminate=self.chk_decontam.isChecked(),
            halo_removal=self.sl_halo.int_value(),
            feather=self.sl_feather.int_value(),
            edge_smooth=self.sl_smooth.int_value(),
        )
        return remove_background_ai(src, opts)

    def _preview_removal(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            self.lbl_status.setText("Select an unlocked raster image layer first.")
            return
        mode = self.cmb_mode.currentData()
        before_snap = lyr.rendered().copy()
        self._before_rgba = before_snap
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id

        def _done(res: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            self._preview_rgba = res
            self._preview_lyr_id = target_lyr_id
            self.btn_cancel.setEnabled(True)
            self.lbl_status.setText("Preview ready — adjust options or click Apply.")
            # Show live preview on canvas using temporary composited overlay
            self.canvas.set_overlay_image(res, opacity=1.0)
            if self.chk_split.isChecked() and self._before_rgba is not None:
                self.canvas.set_split_comparison(True, self._before_rgba)

        self.tasks.run(
            self._compute_removal,
            before_snap.copy(),
            mode,
            label="Previewing Background Removal",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "Background Removal Failed", str(exc)),
        )

    def _apply_removal(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            self.lbl_status.setText("Select an unlocked raster image layer first.")
            return
        if self._preview_rgba is not None and self._preview_lyr_id == lyr.id:
            res = self._preview_rgba
            self._preview_rgba = None
            self._preview_lyr_id = None
            self.btn_cancel.setEnabled(False)
            self.canvas.set_overlay_image(None)
            with self.ctrl.edit("Remove Background", structure=False):
                lyr.image = res
                lyr.mask = None
                lyr.adjustments.clear()
            self.lbl_status.setText("Background removed.")
            if self.chk_split.isChecked() and self._before_rgba is not None:
                self.canvas.set_split_comparison(True, self._before_rgba)
            return
        # Direct apply if user didn't preview first
        self._run_ai_bg()

    def _cancel_preview(self) -> None:
        self._preview_rgba = None
        self._preview_lyr_id = None
        self.btn_cancel.setEnabled(False)
        self.canvas.set_overlay_image(None)
        self.canvas.set_split_comparison(False)
        self.chk_split.blockSignals(True)
        self.chk_split.setChecked(False)
        self.chk_split.blockSignals(False)
        self.lbl_status.setText("Choose a method, preview the result, then Apply.")

    def _run_ai_bg(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        mode = self.cmb_mode.currentData()
        before_snap = lyr.rendered().copy()
        self._before_rgba = before_snap
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id

        def _done(res: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            tlyr = target_ctrl.doc.get(target_lyr_id)
            if not isinstance(tlyr, RasterLayer) or target_ctrl.doc.is_effectively_locked(tlyr):
                return
            self._preview_rgba = None
            self._preview_lyr_id = None
            self.btn_cancel.setEnabled(False)
            self.canvas.set_overlay_image(None)
            with target_ctrl.edit("Background Removal", structure=False):
                tlyr.image = res
                tlyr.mask = None
                tlyr.adjustments.clear()
            self.lbl_status.setText("Background removed.")
            if self.chk_split.isChecked() and self._before_rgba is not None:
                self.canvas.set_split_comparison(True, self._before_rgba)

        self.tasks.run(
            self._compute_removal,
            before_snap.copy(),
            mode,
            label="Removing Background",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "Background Removal Failed", str(exc)),
        )

    def _run_smart_border(self) -> None:
        self.cmb_mode.setCurrentIndex(self.cmb_mode.findData("smart_border"))
        self._run_ai_bg()

    def _run_color_bg(self, rgb: tuple[int, int, int]) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        from lasercraft.raster.cutout import remove_bg_color

        self._before_rgba = lyr.rendered().copy()
        res = remove_bg_color(self._before_rgba, target_rgb=rgb, tolerance=self.sl_tolerance.int_value(), feather=max(1, self.sl_feather.int_value()))
        with self.ctrl.edit("Color-Key BG Remove", structure=False):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
        if self.chk_split.isChecked():
            self.canvas.set_split_comparison(True, self._before_rgba)

    def _select_subject(self) -> None:
        if not self.ctrl:
            return
        from lasercraft.raster.selection import select_subject_mask

        comp = self.ctrl.doc.composite()
        target_ctrl = self.ctrl

        def _done(mask: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            with target_ctrl.edit("Select Subject", structure=False):
                target_ctrl.doc.selection = mask

        self.tasks.run(
            select_subject_mask,
            comp,
            label="Select Subject (AI)",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "Select Subject Failed", str(exc)),
        )

    def _mod_sel(self, op: str) -> None:
        if not self.ctrl or self.ctrl.doc.selection is None:
            return
        from lasercraft.raster.selection import contract_mask, expand_mask, feather_mask, invert_mask

        m = self.ctrl.doc.selection
        fn = {
            "invert": invert_mask,
            "expand": lambda x: expand_mask(x, 2),
            "contract": lambda x: contract_mask(x, 2),
            "feather": lambda x: feather_mask(x, 3),
        }[op]
        with self.ctrl.edit(f"Selection {op.title()}", structure=False):
            self.ctrl.doc.selection = fn(m)

    def _clear_sel(self) -> None:
        if not self.ctrl or self.ctrl.doc.selection is None:
            return
        with self.ctrl.edit("Clear Selection", structure=False):
            self.ctrl.doc.selection = None

    def _apply_sel_cutout(self, keep_inside: bool) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl or self.ctrl.doc.selection is None:
            return
        from lasercraft.raster.selection import apply_mask_to_rgba

        sel = self.ctrl.doc.selection
        lh, lw = lyr.image.shape[:2]
        sh, sw = sel.shape[:2]
        if lyr.x == 0 and lyr.y == 0 and (sh, sw) == (lh, lw):
            lyr_sel = sel
        else:
            lyr_sel = np.zeros((lh, lw), dtype=np.uint8)
            dx0 = max(0, lyr.x)
            dy0 = max(0, lyr.y)
            dx1 = min(sw, lyr.x + lw)
            dy1 = min(sh, lyr.y + lh)
            if dx1 > dx0 and dy1 > dy0:
                lyr_sel[dy0 - lyr.y : dy1 - lyr.y, dx0 - lyr.x : dx1 - lyr.x] = sel[dy0:dy1, dx0:dx1]
        res = apply_mask_to_rgba(lyr.rendered(), lyr_sel, keep_inside=keep_inside)
        with self.ctrl.edit("Keep Selection Cutout" if keep_inside else "Delete Selection", structure=False):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
            self.ctrl.doc.selection = None

    def _pick_bg_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Choose Background Image", "", "Images (*.png *.jpg *.jpeg *.webp *.bmp *.tiff)")
        if path:
            from lasercraft.io.formats import load_image

            try:
                self._bg_image, _ = load_image(path)
                self.cmb_bg.setCurrentIndex(self.cmb_bg.findData("image"))
            except Exception as exc:
                QMessageBox.warning(self, "Load Background Failed", str(exc))

    def _apply_bg_replace(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        from lasercraft.raster.cutout import BackgroundOptions, replace_background

        c1 = QColor(self.col_bg1.color() or "#FFFFFF")
        c2 = QColor(self.col_bg2.color() or "#1E293B")
        rgb1 = (c1.red(), c1.green(), c1.blue())
        rgb2 = (c2.red(), c2.green(), c2.blue())
        opts = BackgroundOptions(
            kind=self.cmb_bg.currentData(),
            color=rgb1,
            color1=rgb1,
            color2=rgb2,
            bg_rgba=self._bg_image,
            blur_radius=self.sl_bg_blur.int_value(),
            bg_brightness=self.sl_bg_bright.int_value(),
            shadow_enabled=self.chk_shadow.isChecked(),
            shadow_blur=self.sl_sh_blur.int_value(),
            shadow_opacity=self.sl_sh_op.value() / 100.0,
            shadow_offset_x=self.sl_sh_ox.int_value(),
            shadow_offset_y=self.sl_sh_oy.int_value(),
        )
        res = replace_background(lyr.rendered(), original_rgba=self._before_rgba, options=opts)
        with self.ctrl.edit("Replace Background", structure=False):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()

    def _toggle_split(self, on: bool) -> None:
        if on and self._before_rgba is not None:
            self.canvas.set_split_comparison(True, self._before_rgba)
        else:
            if on:
                self.chk_split.blockSignals(True)
                self.chk_split.setChecked(False)
                self.chk_split.blockSignals(False)
            self.canvas.set_split_comparison(False)
