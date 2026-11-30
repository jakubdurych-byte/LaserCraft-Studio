"""Non-destructive Raster Adjustments panel with clean Basic vs Advanced progressive disclosure."""

from __future__ import annotations

from PyQt6.QtWidgets import QCheckBox, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import AdjustmentEntry, RasterLayer
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, hbox


class AdjustmentsPanel(PanelPage):
    """Live non-destructive adjustments: 4 basic sliders up front, advanced controls neatly collapsed."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctrl: DocumentController | None = None
        self._syncing = False

        # --- Basic Light & Color (only the 4 everyday sliders!) ---
        s_basic = self.section("Tone & Color", True)
        self.sl_bright = SliderRow("Brightness", -100, 100, 0)
        self.sl_contrast = SliderRow("Contrast", -100, 100, 0)
        self.sl_sat = SliderRow("Saturation", -100, 100, 0)
        self.sl_temp = SliderRow("Temperature", -100, 100, 0)
        for sl in (self.sl_bright, self.sl_contrast, self.sl_sat, self.sl_temp):
            s_basic.addWidget(sl)
            sl.valueChanged.connect(self._preview_basic)
            sl.valueCommitted.connect(lambda _v: self._commit("Adjust Tone & Color"))

        s_basic.addLayout(hbox(
            button("Reset", on_click=self._reset_all),
            button("Apply", "check", self._bake, primary=True),
            spacing=6,
        ))

        # --- Progressive Disclosure: Fine Tone & Color ---
        s_fine = self.section("Fine Color & Exposure", False)
        self.sl_exposure = SliderRow("Exposure", -3.0, 3.0, 0.0, decimals=2, suffix=" EV")
        self.sl_gamma = SliderRow("Gamma", 0.2, 3.0, 1.0, decimals=2)
        self.sl_vib = SliderRow("Vibrance", -100, 100, 0)
        self.sl_hue = SliderRow("Hue", -180, 180, 0, suffix="°")
        self.sl_tint = SliderRow("Tint", -100, 100, 0)
        for sl in (self.sl_exposure, self.sl_gamma, self.sl_vib, self.sl_hue, self.sl_tint):
            s_fine.addWidget(sl)
            sl.valueChanged.connect(self._preview_basic)
            sl.valueCommitted.connect(lambda _v: self._commit("Adjust Tone & Color"))

        # --- Shadows & Highlights + Levels ---
        s_sh = self.section("Shadows, Highlights & Levels", False)
        self.sl_shadows = SliderRow("Shadows", -100, 100, 0)
        self.sl_highlights = SliderRow("Highlights", -100, 100, 0)
        self.sl_lvl_black = SliderRow("Black Point", 0, 250, 0)
        self.sl_lvl_mid = SliderRow("Midtone", 0.2, 3.0, 1.0, decimals=2)
        self.sl_lvl_white = SliderRow("White Point", 5, 255, 255)
        for sl in (self.sl_shadows, self.sl_highlights):
            s_sh.addWidget(sl)
            sl.valueChanged.connect(self._preview_sh)
            sl.valueCommitted.connect(lambda _v: self._commit("Shadows & Highlights"))
        for sl in (self.sl_lvl_black, self.sl_lvl_mid, self.sl_lvl_white):
            s_sh.addWidget(sl)
            sl.valueChanged.connect(self._preview_levels)
            sl.valueCommitted.connect(lambda _v: self._commit("Adjust Levels"))

        # --- Detail, Blur & Noise ---
        s_det = self.section("Sharpen, Blur & Noise", False)
        self.sl_sharpen = SliderRow("Sharpen", 0.0, 3.0, 0.0, decimals=2)
        self.sl_gblur = SliderRow("Gaussian Blur", 0.0, 30.0, 0.0, decimals=1, suffix=" px")
        self.sl_mblur = SliderRow("Motion Blur", 0, 60, 0, suffix=" px")
        self.sl_denoise = SliderRow("Noise Reduction", 0, 100, 0)
        self.sl_grain = SliderRow("Film Grain", 0, 100, 0)
        self.sl_vignette = SliderRow("Vignette", -100, 100, 0)
        for sl, fn, lbl in (
            (self.sl_sharpen, lambda: self._set_adj("sharpen", {"amount": self.sl_sharpen.value(), "radius": 1.5}), "Sharpen"),
            (self.sl_gblur, lambda: self._set_adj("gaussian_blur", {"radius": self.sl_gblur.value()}), "Gaussian Blur"),
            (self.sl_mblur, lambda: self._set_adj("motion_blur", {"length": self.sl_mblur.int_value(), "angle": 0}), "Motion Blur"),
            (self.sl_denoise, lambda: self._set_adj("noise_reduction", {"strength": self.sl_denoise.int_value(), "method": "bilateral"}), "Noise Reduction"),
            (self.sl_grain, lambda: self._set_adj("grain", {"amount": self.sl_grain.int_value(), "monochrome": True}), "Grain"),
            (self.sl_vignette, lambda: self._set_adj("vignette", {"amount": self.sl_vignette.int_value()}), "Vignette"),
        ):
            s_det.addWidget(sl)
            sl.valueChanged.connect(lambda _v, f=fn: f())
            sl.valueCommitted.connect(lambda _v, l=lbl: self._commit(l))

        # --- Creative & B&W Threshold ---
        s_fx = self.section("B&W & Effects", False)
        self.chk_bw = QCheckBox("B&&W Threshold")
        self.sl_thresh = SliderRow("Threshold", 0, 255, 140)
        self.chk_adapt = QCheckBox("Adaptive Threshold")
        self.chk_trans_w = QCheckBox("Transparent White")
        self.sl_poster = SliderRow("Posterize", 0, 16, 0)
        self.sl_sepia = SliderRow("Sepia", 0, 100, 0, suffix="%")
        self.chk_gray = QCheckBox("Grayscale")
        self.chk_invert = QCheckBox("Invert Colors")
        for w in (self.chk_bw, self.sl_thresh, self.chk_adapt, self.chk_trans_w,
                  self.sl_poster, self.sl_sepia, self.chk_gray, self.chk_invert):
            s_fx.addWidget(w)
        self.chk_bw.toggled.connect(self._on_bw_toggled)
        self.sl_thresh.valueChanged.connect(self._preview_thresh)
        self.sl_thresh.valueCommitted.connect(self._commit_thresh_slider)
        self.chk_adapt.toggled.connect(self._commit_thresh)
        self.chk_trans_w.toggled.connect(self._commit_thresh)
        self.sl_poster.valueChanged.connect(lambda v: self._set_adj("posterize", {"levels": int(v)} if v >= 2 else None))
        self.sl_poster.valueCommitted.connect(lambda _v: self._commit("Posterize"))
        self.sl_sepia.valueChanged.connect(lambda v: self._set_adj("sepia", {"strength": v} if v > 0 else None))
        self.sl_sepia.valueCommitted.connect(lambda _v: self._commit("Sepia"))
        self.chk_gray.toggled.connect(lambda on: (self._set_adj("grayscale", {} if on else None), self._commit("Grayscale")))
        self.chk_invert.toggled.connect(lambda on: (self._set_adj("invert", {} if on else None), self._commit("Invert Colors")))
        self._sync_thresh_visibility(False)

    def _sync_thresh_visibility(self, enabled: bool) -> None:
        self.sl_thresh.setVisible(enabled)
        self.chk_adapt.setVisible(enabled)
        self.chk_trans_w.setVisible(enabled)

    def _on_bw_toggled(self, on: bool) -> None:
        self._sync_thresh_visibility(on)
        self._commit_thresh()

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            for sig in (self.ctrl.activeLayerChanged, self.ctrl.changed):
                try:
                    sig.disconnect(self.refresh)
                except TypeError:
                    pass
        self.ctrl = ctrl
        if ctrl is not None:
            ctrl.activeLayerChanged.connect(self.refresh)
            ctrl.changed.connect(self.refresh)
        self.refresh()

    def _active_raster(self) -> RasterLayer | None:
        return self.ctrl.doc.active_raster() if self.ctrl else None

    def _find_entry(self, lyr: RasterLayer, kind: str) -> AdjustmentEntry | None:
        for a in lyr.adjustments:
            if a.kind == kind:
                return a
        return None

    def _set_adj(self, kind: str, params: dict | None) -> None:
        if self._syncing or not self.ctrl:
            return
        lyr = self._active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        existing = self._find_entry(lyr, kind)
        if params is None or (kind == "sharpen" and params.get("amount", 0) <= 0) or (
            kind == "gaussian_blur" and params.get("radius", 0) <= 0
        ) or (kind == "motion_blur" and params.get("length", 0) <= 0) or (
            kind == "noise_reduction" and params.get("strength", 0) <= 0
        ) or (kind == "grain" and params.get("amount", 0) <= 0) or (
            kind == "vignette" and params.get("amount", 0) == 0
        ):
            if existing:
                lyr.adjustments.remove(existing)
        elif existing:
            existing.params = dict(params)
            existing.enabled = True
        else:
            lyr.adjustments.append(AdjustmentEntry(kind=kind, params=dict(params)))
        self.ctrl.notify_preview()

    def _commit(self, label: str) -> None:
        if self._syncing or not self.ctrl:
            return
        lyr = self._active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        self.ctrl.commit(label, structure=False)

    def _commit_thresh_slider(self, *_args) -> None:
        if self.chk_bw.isChecked():
            self._commit("Threshold")

    def _preview_basic(self, *_args) -> None:
        p = {
            "brightness": self.sl_bright.value(),
            "contrast": self.sl_contrast.value(),
            "exposure": self.sl_exposure.value(),
            "gamma": self.sl_gamma.value(),
            "saturation": self.sl_sat.value(),
            "vibrance": self.sl_vib.value(),
            "hue": self.sl_hue.value(),
            "temperature": self.sl_temp.value(),
            "tint": self.sl_tint.value(),
        }
        is_id = all(abs(p[k] - (1.0 if k == "gamma" else 0.0)) < 1e-4 for k in p)
        self._set_adj("basic", None if is_id else p)

    def _preview_sh(self, *_args) -> None:
        s, h = self.sl_shadows.value(), self.sl_highlights.value()
        self._set_adj("shadows_highlights", None if (s == 0 and h == 0) else {"shadows": s, "highlights": h})

    def _preview_levels(self, *_args) -> None:
        b, m, w = self.sl_lvl_black.int_value(), self.sl_lvl_mid.value(), self.sl_lvl_white.int_value()
        is_id = b == 0 and abs(m - 1.0) < 1e-3 and w == 255
        self._set_adj("levels", None if is_id else {"black": b, "mid": m, "white": w})

    def _preview_thresh(self, *_args) -> None:
        if not self.chk_bw.isChecked():
            self._set_adj("threshold", None)
        else:
            self._set_adj("threshold", {
                "value": self.sl_thresh.int_value(),
                "adaptive": self.chk_adapt.isChecked(),
                "transparent_white": self.chk_trans_w.isChecked(),
            })

    def _commit_thresh(self, *_args) -> None:
        self._preview_thresh()
        self._commit("B&W Threshold")

    def _reset_all(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl or self.ctrl.doc.is_effectively_locked(lyr):
            return
        with self.ctrl.edit("Reset Adjustments", structure=False):
            lyr.adjustments.clear()
        self.refresh()

    def _bake(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl or not lyr.adjustments or self.ctrl.doc.is_effectively_locked(lyr):
            return
        with self.ctrl.edit("Bake Adjustments", structure=False):
            lyr.image = lyr.rendered().copy()
            lyr.mask = None
            lyr.adjustments.clear()
        self.refresh()

    def refresh(self, *_args) -> None:
        self._syncing = True
        lyr = self._active_raster()
        editable = lyr is not None and self.ctrl is not None and not self.ctrl.doc.is_effectively_locked(lyr)
        if self.widget() is not None:
            self.widget().setEnabled(editable)
        if lyr:
            b = (self._find_entry(lyr, "basic") or AdjustmentEntry("basic")).params
            self.sl_bright.setValue(b.get("brightness", 0))
            self.sl_contrast.setValue(b.get("contrast", 0))
            self.sl_exposure.setValue(b.get("exposure", 0.0))
            self.sl_gamma.setValue(b.get("gamma", 1.0))
            self.sl_sat.setValue(b.get("saturation", 0))
            self.sl_vib.setValue(b.get("vibrance", 0))
            self.sl_hue.setValue(b.get("hue", 0))
            self.sl_temp.setValue(b.get("temperature", 0))
            self.sl_tint.setValue(b.get("tint", 0))

            sh = (self._find_entry(lyr, "shadows_highlights") or AdjustmentEntry("shadows_highlights")).params
            self.sl_shadows.setValue(sh.get("shadows", 0))
            self.sl_highlights.setValue(sh.get("highlights", 0))

            lv = (self._find_entry(lyr, "levels") or AdjustmentEntry("levels")).params
            self.sl_lvl_black.setValue(lv.get("black", 0))
            self.sl_lvl_mid.setValue(lv.get("mid", 1.0))
            self.sl_lvl_white.setValue(lv.get("white", 255))

            self.sl_sharpen.setValue((self._find_entry(lyr, "sharpen") or AdjustmentEntry("sharpen")).params.get("amount", 0.0))
            self.sl_gblur.setValue((self._find_entry(lyr, "gaussian_blur") or AdjustmentEntry("gaussian_blur")).params.get("radius", 0.0))
            self.sl_mblur.setValue((self._find_entry(lyr, "motion_blur") or AdjustmentEntry("motion_blur")).params.get("length", 0))
            self.sl_denoise.setValue((self._find_entry(lyr, "noise_reduction") or AdjustmentEntry("noise_reduction")).params.get("strength", 0))
            self.sl_grain.setValue((self._find_entry(lyr, "grain") or AdjustmentEntry("grain")).params.get("amount", 0))
            self.sl_vignette.setValue((self._find_entry(lyr, "vignette") or AdjustmentEntry("vignette")).params.get("amount", 0))

            th = self._find_entry(lyr, "threshold")
            self.chk_bw.setChecked(th is not None)
            self._sync_thresh_visibility(th is not None)
            if th:
                self.sl_thresh.setValue(th.params.get("value", 140))
                self.chk_adapt.setChecked(bool(th.params.get("adaptive", False)))
                self.chk_trans_w.setChecked(bool(th.params.get("transparent_white", False)))
            else:
                self.sl_thresh.setValue(140)
                self.chk_adapt.setChecked(False)
                self.chk_trans_w.setChecked(False)
            self.sl_poster.setValue((self._find_entry(lyr, "posterize") or AdjustmentEntry("posterize")).params.get("levels", 0))
            self.sl_sepia.setValue((self._find_entry(lyr, "sepia") or AdjustmentEntry("sepia")).params.get("strength", 0))
            self.chk_gray.setChecked(self._find_entry(lyr, "grayscale") is not None)
            self.chk_invert.setChecked(self._find_entry(lyr, "invert") is not None)
        self._syncing = False
