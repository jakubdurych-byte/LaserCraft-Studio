"""Upscaling, Image Enhancement & Offline AI Tools panel with Progressive Disclosure."""

from __future__ import annotations

import numpy as np
from PyQt6.QtWidgets import QCheckBox, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QSpinBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox, hint


class EnhancePanel(PanelPage):
    def __init__(self, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tasks = tasks
        self.ctrl: DocumentController | None = None

        # --- Basic Upscale & Enhance ---
        s_up = self.section("Upscale & Enhance", True)
        self.cmb_preset = combo([
            ("Photograph", "photo"),
            ("Logo & Graphics", "logo"),
            ("Illustration", "illustration"),
            ("Pixel Art", "pixel_art"),
            ("Text & Document", "document"),
            ("Laser Prep", "laser"),
        ], "photo", on_change=self._on_preset_changed)
        s_up.addRow("Preset", self.cmb_preset)

        self.cmb_scale = combo([
            ("1× Enhance Only", 1.0),
            ("2× Upscale", 2.0),
            ("4× Upscale", 4.0),
            ("Custom Size", 0.0),
        ], 2.0, on_change=self._on_scale_changed)
        s_up.addRow("Scale", self.cmb_scale)

        self.sp_w = QSpinBox()
        self.sp_w.setRange(16, 8192)
        self.sp_w.setValue(1920)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(16, 8192)
        self.sp_h.setValue(1080)
        self._custom_size_row = QWidget()
        cs_lay = QHBoxLayout(self._custom_size_row)
        cs_lay.setContentsMargins(0, 0, 0, 0)
        cs_lay.setSpacing(6)
        lbl_sz = QLabel("Size")
        lbl_sz.setFixedWidth(86)
        lbl_sz.setObjectName("FormLabel")
        cs_lay.addWidget(lbl_sz)
        cs_lay.addWidget(self.sp_w, 1)
        cs_lay.addWidget(QLabel("×"))
        cs_lay.addWidget(self.sp_h, 1)
        self._custom_size_row.setEnabled(False)
        self._custom_size_row.setVisible(False)
        s_up.addWidget(self._custom_size_row)

        s_up.addWidget(button("Upscale && Enhance", "ws_enhance", self._run_enhance, primary=True))

        # --- Progressive Disclosure: Fine-Tune Enhancement ---
        s_adv = self.section("Fine-Tune Parameters", False)
        self.cmb_method = combo([
            ("Auto", "auto"),
            ("Lanczos4", "lanczos"),
            ("Bicubic", "bicubic"),
            ("Nearest Neighbor", "nearest"),
            ("Pixel-Art EPX", "pixel_art"),
        ], "auto")
        s_adv.addRow("Resample", self.cmb_method)

        self.sl_sharp = SliderRow("Sharpen", 0, 100, 35)
        self.sl_denoise = SliderRow("Noise Reduction", 0, 100, 20)
        self.sl_detail = SliderRow("Detail Boost", 0, 100, 30)
        self.sl_deblur = SliderRow("Deblur", 0, 100, 0)
        self.chk_restore = QCheckBox("Auto Tone && Restoration")
        for w in (self.sl_sharp, self.sl_denoise, self.sl_detail, self.sl_deblur, self.chk_restore):
            s_adv.addWidget(w)

        # --- Quick Offline AI Tools ---
        s_ai = self.section("Quick AI Tools", False)
        grid = QGridLayout()
        grid.setSpacing(5)
        tools = [
            ("Smart Enhance", "ai_enhance"),
            ("Restore", "ai_restore"),
            ("Auto Cleanup", "ai_cleanup"),
            ("Sketch → Lines", "ai_sketch"),
            ("Illustration", "ai_illust"),
            ("Segment", "ai_segment"),
        ]
        for i, (lbl, key) in enumerate(tools):
            grid.addWidget(button(lbl, on_click=lambda k=key: self._run_ai_tool(k)), i // 2, i % 2)
        s_ai.addLayout(grid)

        # --- Local Model Status ---
        s_mod = self.section("Model Status", False)
        self.lbl_models = hint("Checking local models...")
        s_mod.addWidget(self.lbl_models)
        s_mod.addWidget(button("Refresh", "refresh", self._refresh_models))
        self._refresh_models()

    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.ctrl = ctrl

    def _on_preset_changed(self, preset_key: str) -> None:
        from lasercraft.raster.enhance import ENHANCE_PRESETS

        spec = ENHANCE_PRESETS.get(preset_key)
        if not spec:
            return
        defs = spec.get("defaults", {})
        self.sl_sharp.setValue(float(defs.get("sharpen", 35.0)))
        self.sl_denoise.setValue(float(defs.get("denoise", 20.0)))
        self.sl_detail.setValue(float(defs.get("detail", 25.0)))
        self.sl_deblur.setValue(float(defs.get("deblur", 0.0)))

    def _on_scale_changed(self, scale_val: float) -> None:
        is_custom = float(scale_val) == 0.0
        self._custom_size_row.setEnabled(is_custom)
        self._custom_size_row.setVisible(is_custom)

    def _refresh_models(self) -> None:
        try:
            from lasercraft.ai.manager import get_model_statuses

            lines = []
            for m in get_model_statuses():
                status = f"Installed ({m.size_mb:.1f} MB)" if m.installed else ("Optional API" if m.requires_api_key else "Offline fallback ready")
                lines.append(f"• {m.name}: {status}")
            self.lbl_models.setText("\n".join(lines))
        except Exception as exc:
            self.lbl_models.setText(f"Status unavailable: {exc}")

    def _run_enhance(self) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        from lasercraft.raster.enhance import EnhanceOptions, upscale_and_enhance

        scale = float(self.cmb_scale.currentData())
        opts = EnhanceOptions(
            scale=scale if scale > 0 else 1.0,
            target_width=self.sp_w.value() if scale == 0 else None,
            target_height=self.sp_h.value() if scale == 0 else None,
            preset=self.cmb_preset.currentData(),
            method=self.cmb_method.currentData(),
            sharpen=self.sl_sharp.int_value(),
            denoise=self.sl_denoise.int_value(),
            detail=self.sl_detail.int_value(),
            deblur=self.sl_deblur.int_value(),
            restore=self.chk_restore.isChecked(),
        )
        src = lyr.rendered().copy()
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id

        def _done(res: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            tlyr = target_ctrl.doc.get(target_lyr_id)
            if not isinstance(tlyr, RasterLayer) or target_ctrl.doc.is_effectively_locked(tlyr):
                return
            nh, nw = res.shape[:2]
            with target_ctrl.edit(f"Enhance ({opts.preset}, {nw}×{nh})"):
                tlyr.image = res
                tlyr.mask = None
                tlyr.adjustments.clear()
                if len(target_ctrl.doc.layers) == 1:
                    if (target_ctrl.doc.width, target_ctrl.doc.height) != (nw, nh):
                        target_ctrl.doc.selection = None
                    target_ctrl.doc.width, target_ctrl.doc.height = nw, nh
                    tlyr.x = tlyr.y = 0

        def _err(exc: Exception) -> None:
            QMessageBox.warning(self, "Enhancement Failed", str(exc))

        self.tasks.run(upscale_and_enhance, src, opts, label=f"Enhancing ({opts.preset})", on_done=_done, on_error=_err)

    def _run_ai_tool(self, key: str) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        from lasercraft.ai import manager

        src = lyr.rendered().copy()
        target_ctrl = self.ctrl
        target_lyr_id = lyr.id
        fn_map = {
            "ai_enhance": (manager.ai_enhance_image, "AI Smart Enhance"),
            "ai_restore": (manager.ai_restore_image, "AI Image Restore"),
            "ai_cleanup": (manager.ai_auto_cleanup, "AI Auto Cleanup"),
            "ai_sketch": (manager.ai_sketch_to_line_art, "Sketch to Clean Line Art"),
            "ai_illust": (manager.ai_photo_to_illustration, "Photo to Illustration"),
            "ai_segment": (lambda img, **kw: manager.ai_segment_regions(img, **kw)[0], "AI Region Segmentation"),
        }
        fn, label = fn_map[key]

        def _done(res: np.ndarray) -> None:
            if target_ctrl is not self.ctrl:
                return
            tlyr = target_ctrl.doc.get(target_lyr_id)
            if not isinstance(tlyr, RasterLayer) or target_ctrl.doc.is_effectively_locked(tlyr):
                return
            with target_ctrl.edit(label, structure=False):
                tlyr.image = res
                tlyr.mask = None
                tlyr.adjustments.clear()

        def _err(exc: Exception) -> None:
            QMessageBox.warning(self, label, str(exc))

        self.tasks.run(fn, src, label=label, on_done=_done, on_error=_err)
