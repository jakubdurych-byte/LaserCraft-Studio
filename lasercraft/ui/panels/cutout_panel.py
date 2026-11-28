"""AI Background Removal, Selection Refinement & Background Replacement panel (V2)."""

from __future__ import annotations

import numpy as np
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QCheckBox, QFileDialog, QGridLayout, QMessageBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import ColorButton, PanelPage, SliderRow, button, combo, hbox


class CutoutPanel(PanelPage):
    def __init__(self, canvas: StudioCanvas, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self._bg_image: np.ndarray | None = None
        self._before_rgba: np.ndarray | None = None

        # --- AI Background Removal ---
        s_ai = self.section("AI Background Removal", True)
        self.cmb_mode = combo([
            ("General Subject (RMBG-1.4)", "general"),
            ("Portrait / Hair & Fur", "portrait"),
            ("Product / Studio Object", "product"),
            ("Animal / Fur Preservation", "animal"),
            ("Object / Logo", "object"),
        ], "general")
        s_ai.addRow("Mode", self.cmb_mode)
        self.chk_refine = QCheckBox("Edge Refinement && Alpha Matting")
        self.chk_refine.setChecked(True)
        self.chk_decontam = QCheckBox("Foreground Color Decontamination")
        self.chk_decontam.setChecked(True)
        self.sl_halo = SliderRow("Halo Removal", 0, 8, 1, suffix=" px")
        self.sl_feather = SliderRow("Edge Feather", 0, 15, 0, suffix=" px")
        self.sl_smooth = SliderRow("Edge Smooth", 0, 8, 1)
        for w in (self.chk_refine, self.chk_decontam, self.sl_halo, self.sl_feather, self.sl_smooth):
            s_ai.addWidget(w)

        s_ai.addWidget(button("Remove Background (AI)", "sparkle", self._run_ai_bg, primary=True))
        quick_grid = QGridLayout()
        quick_grid.setSpacing(5)
        quick_grid.addWidget(button("Auto-Border", on_click=self._run_smart_border), 0, 0)
        quick_grid.addWidget(button("White BG", on_click=lambda: self._run_color_bg((255, 255, 255))), 0, 1)
        quick_grid.addWidget(button("Black BG", on_click=lambda: self._run_color_bg((0, 0, 0))), 0, 2)
        s_ai.addLayout(quick_grid)

        self.chk_split = QCheckBox("Before / After Split Curtain")
        self.chk_split.toggled.connect(self._toggle_split)
        s_ai.addWidget(self.chk_split)

        # --- Selection Refinement ---
        s_sel = self.section("Selection & Cutout Refinement", True)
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
            button("Keep Inside", "scissors", lambda: self._apply_sel_cutout(True), primary=True),
            button("Delete Inside", "trash", lambda: self._apply_sel_cutout(False), danger=True),
            spacing=6,
        ))

        # --- Background Replacement ---
        s_bg = self.section("Background Replacement & Shadow", False)
        self.cmb_bg = combo([
            ("Transparent", "transparent"),
            ("Solid Color", "solid"),
            ("Gradient", "gradient"),
            ("Custom Image...", "image"),
            ("Blur Original BG", "blur_original"),
        ], "solid")
        s_bg.addRow("Type", self.cmb_bg)
        self.col_bg1 = ColorButton("#FFFFFF")
        self.col_bg2 = ColorButton("#1E293B")
        s_bg.addRow("Colors", self._color_pair(self.col_bg1, self.col_bg2))
        self.btn_pick_img = button("Choose Background Image...", "open", self._pick_bg_image)
        s_bg.addWidget(self.btn_pick_img)
        self.sl_bg_blur = SliderRow("Original Blur Radius", 1, 50, 15, suffix=" px")
        self.sl_bg_bright = SliderRow("BG Brightness", -100, 100, 0)
        s_bg.addWidget(self.sl_bg_blur)
        s_bg.addWidget(self.sl_bg_bright)

        self.chk_shadow = QCheckBox("Drop Shadow Behind Subject")
        self.sl_sh_blur = SliderRow("Shadow Blur", 1, 60, 18, suffix=" px")
        self.sl_sh_op = SliderRow("Shadow Opacity", 5, 100, 45, suffix="%")
        self.sl_sh_ox = SliderRow("Shadow Offset X", -60, 60, 0, suffix=" px")
        self.sl_sh_oy = SliderRow("Shadow Offset Y", -60, 60, 12, suffix=" px")
        for w in (self.chk_shadow, self.sl_sh_blur, self.sl_sh_op, self.sl_sh_ox, self.sl_sh_oy):
            s_bg.addWidget(w)
        s_bg.addWidget(button("Apply Background Replacement", "check", self._apply_bg_replace, primary=True))

    @staticmethod
    def _color_pair(a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        w.setLayout(hbox(a, b, None, spacing=6))
        return w

    def set_controller(self, ctrl: DocumentController | None) -> None:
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

    def _run_ai_bg(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        from lasercraft.raster.cutout import CutoutOptions, remove_background_ai

        before_snap = lyr.rendered().copy()
        self._before_rgba = before_snap
        opts = CutoutOptions(
            mode=self.cmb_mode.currentData(),
            refine_edges=self.chk_refine.isChecked(),
            decontaminate=self.chk_decontam.isChecked(),
            halo_removal=self.sl_halo.int_value(),
            feather=self.sl_feather.int_value(),
            edge_smooth=self.sl_smooth.int_value(),
        )
        src = before_snap.copy()
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id

        def _done(res: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            tlyr = target_ctrl.doc.get(target_lyr_id)
            if not isinstance(tlyr, RasterLayer) or target_ctrl.doc.is_effectively_locked(tlyr):
                return
            with target_ctrl.edit("AI Background Removal", structure=False):
                tlyr.image = res
                tlyr.mask = None
                tlyr.adjustments.clear()
            if self.chk_split.isChecked() and self._before_rgba is not None:
                self.canvas.set_split_comparison(True, self._before_rgba)

        self.tasks.run(
            remove_background_ai,
            src,
            opts,
            label="AI Background Removal",
            on_done=_done,
            on_error=lambda exc: QMessageBox.warning(self, "AI Background Removal Failed", str(exc)),
        )

    def _run_smart_border(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        from lasercraft.raster.cutout import remove_bg_smart_border

        self._before_rgba = lyr.rendered().copy()
        res = remove_bg_smart_border(self._before_rgba, tolerance=30, feather=max(1, self.sl_feather.int_value()))
        with self.ctrl.edit("Auto-Border BG Remove", structure=False):
            lyr.image = res
            lyr.mask = None
            lyr.adjustments.clear()
        if self.chk_split.isChecked():
            self.canvas.set_split_comparison(True, self._before_rgba)

    def _run_color_bg(self, rgb: tuple[int, int, int]) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl:
            return
        from lasercraft.raster.cutout import remove_bg_color

        self._before_rgba = lyr.rendered().copy()
        res = remove_bg_color(self._before_rgba, target_rgb=rgb, tolerance=30, feather=max(1, self.sl_feather.int_value()))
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
            # Map document-space selection into layer-local coordinates respecting (lyr.x, lyr.y)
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
