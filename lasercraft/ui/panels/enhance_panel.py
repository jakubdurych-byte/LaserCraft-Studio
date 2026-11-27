"""Upscaling, Image Enhancement & Offline/Local AI Creative Tools panel."""

from __future__ import annotations

import numpy as np
from PyQt6.QtWidgets import QCheckBox, QGridLayout, QLabel, QSpinBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer
from lasercraft.core.tasks import TaskManager
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox, hint


class EnhancePanel(PanelPage):
    def __init__(self, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tasks = tasks
        self.ctrl: DocumentController | None = None

        # --- Upscaling & Enhancement Suite ---
        s_up = self.section("Upscaling & Enhancement", True)
        self.cmb_preset = combo([
            ("Photograph (HD Super-Res)", "photo"),
            ("Logo & Clean Graphics", "logo"),
            ("Illustration / Anime", "illustration"),
            ("Pixel Art (EPX / Crisp)", "pixel_art"),
            ("Text & Documents", "document"),
            ("Laser Engraving Prep", "laser"),
        ], "photo")
        s_up.addRow("Preset", self.cmb_preset)

        self.cmb_scale = combo([
            ("1× (Enhance Only)", 1.0),
            ("2× Upscale", 2.0),
            ("4× Upscale", 4.0),
            ("Custom Dimensions", 0.0),
        ], 2.0)
        s_up.addRow("Scale", self.cmb_scale)

        self.sp_w = QSpinBox()
        self.sp_w.setRange(16, 8192)
        self.sp_w.setValue(1920)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(16, 8192)
        self.sp_h.setValue(1080)
        s_up.addRow("Custom W × H", self._pair(self.sp_w, self.sp_h))

        self.cmb_method = combo([
            ("Auto (Best for Preset)", "auto"),
            ("Lanczos4", "lanczos"),
            ("Bicubic", "bicubic"),
            ("Nearest Neighbor", "nearest"),
            ("Pixel-Art EPX", "pixel_art"),
        ], "auto")
        s_up.addRow("Resample", self.cmb_method)

        self.sl_sharp = SliderRow("Sharpen", 0, 100, 35)
        self.sl_denoise = SliderRow("Noise Reduction", 0, 100, 20)
        self.sl_detail = SliderRow("Detail Enhancement", 0, 100, 30)
        self.sl_deblur = SliderRow("Deblur", 0, 100, 0)
        self.chk_restore = QCheckBox("Auto Tone && Restoration")
        for w in (self.sl_sharp, self.sl_denoise, self.sl_detail, self.sl_deblur, self.chk_restore):
            s_up.addWidget(w)

        s_up.addWidget(button("Run Upscale & Enhance", "ws_enhance", self._run_enhance, primary=True))

        # --- AI Creative Tools (Offline-First) ---
        s_ai = self.section("AI & Smart Creative Tools (Offline Ready)", True)
        s_ai.addWidget(hint("All tools below work 100% locally without internet or paid API keys."))
        grid = QGridLayout()
        tools = [
            ("Smart Enhance", "ai_enhance"),
            ("Image Restore", "ai_restore"),
            ("Auto Cleanup", "ai_cleanup"),
            ("Sketch → Line Art", "ai_sketch"),
            ("Photo → Illustration", "ai_illust"),
            ("Smart Segment", "ai_segment"),
        ]
        for i, (lbl, key) in enumerate(tools):
            grid.addWidget(button(lbl, "sparkle", lambda k=key: self._run_ai_tool(k)), i // 2, i % 2)
        s_ai.addLayout(grid)

        # --- Local Model Status ---
        s_mod = self.section("AI Model & Backend Status", False)
        self.lbl_models = hint("Checking local models...")
        s_mod.addWidget(self.lbl_models)
        s_mod.addWidget(button("Refresh Model Status", "refresh", self._refresh_models))
        self._refresh_models()

    @staticmethod
    def _pair(a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        w.setLayout(hbox(a, QLabel("×"), b))
        return w

    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.ctrl = ctrl

    def _refresh_models(self) -> None:
        try:
            from lasercraft.ai.manager import get_model_statuses

            lines = []
            for m in get_model_statuses():
                status = f"Installed ({m.size_mb:.1f} MB)" if m.installed else ("API key optional" if m.requires_api_key else "Not installed (offline fallback ready)")
                lines.append(f"• {m.name}: {status}")
            self.lbl_models.setText("\n".join(lines))
        except Exception as exc:
            self.lbl_models.setText(f"Status unavailable: {exc}")

    def _run_enhance(self) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr:
            return
        from lasercraft.raster.enhance import EnhanceOptions, upscale_and_enhance

        scale = float(self.cmb_scale.currentData())
        opts = EnhanceOptions(
            scale=scale if scale > 0 else 1.0,
            target_width=self.sp_w.value() if scale == 0 else 0,
            target_height=self.sp_h.value() if scale == 0 else 0,
            preset=self.cmb_preset.currentData(),
            method=self.cmb_method.currentData(),
            sharpen=self.sl_sharp.int_value(),
            denoise=self.sl_denoise.int_value(),
            detail=self.sl_detail.int_value(),
            deblur=self.sl_deblur.int_value(),
            restore=self.chk_restore.isChecked(),
        )
        src = lyr.rendered().copy()

        def _done(res: np.ndarray) -> None:
            if not self.ctrl:
                return
            nh, nw = res.shape[:2]
            with self.ctrl.edit(f"Enhance ({opts.preset}, {nw}×{nh})"):
                lyr.image = res
                lyr.adjustments.clear()
                if len(self.ctrl.doc.layers) == 1:
                    self.ctrl.doc.width, self.ctrl.doc.height = nw, nh
                    lyr.x = lyr.y = 0

        self.tasks.run(upscale_and_enhance, src, opts, label=f"Enhancing ({opts.preset})", on_done=_done)

    def _run_ai_tool(self, key: str) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr:
            return
        from lasercraft.ai import manager

        src = lyr.rendered().copy()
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
            if not self.ctrl:
                return
            with self.ctrl.edit(label, structure=False):
                lyr.image = res
                lyr.adjustments.clear()

        self.tasks.run(fn, src, label=label, on_done=_done)
