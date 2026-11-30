"""Lightroom-inspired Photo Workspace Panel: Live Histogram, Presets, Before/After, Tone Curve, HSL & Lens Correction."""

from __future__ import annotations

from typing import Any

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import AdjustmentEntry, RasterLayer
from lasercraft.ui import icons, preferences, theme
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox, tool_button


# Built-in curated non-destructive photo grading presets
BUILTIN_PHOTO_PRESETS: dict[str, list[dict[str, Any]]] = {
    "Natural Crisp": [
        {"kind": "basic", "params": {"exposure": 0.12, "contrast": 12, "vibrance": 14, "saturation": 4}},
        {"kind": "shadows_highlights", "params": {"shadows": 15, "highlights": -12}},
        {"kind": "sharpen", "params": {"amount": 0.45, "radius": 1.2}},
    ],
    "Vivid Landscape": [
        {"kind": "basic", "params": {"exposure": 0.15, "contrast": 18, "vibrance": 28, "saturation": 12, "temperature": 6}},
        {"kind": "shadows_highlights", "params": {"shadows": 24, "highlights": -22}},
        {"kind": "sharpen", "params": {"amount": 0.65, "radius": 1.4}},
    ],
    "Golden Hour": [
        {"kind": "basic", "params": {"exposure": 0.18, "contrast": 10, "temperature": 26, "tint": 6, "vibrance": 18}},
        {"kind": "shadows_highlights", "params": {"shadows": 18, "highlights": -15}},
        {"kind": "vignette", "params": {"amount": -18}},
    ],
    "Moody Film": [
        {"kind": "basic", "params": {"exposure": -0.15, "contrast": 22, "saturation": -16, "temperature": -8}},
        {"kind": "shadows_highlights", "params": {"shadows": -10, "highlights": -20}},
        {"kind": "curves", "params": {"rgb": [[0, 18], [64, 56], [192, 204], [255, 240]]}},
        {"kind": "grain", "params": {"amount": 14, "monochrome": True}},
        {"kind": "vignette", "params": {"amount": -26}},
    ],
    "Matte Portrait": [
        {"kind": "basic", "params": {"exposure": 0.2, "contrast": -6, "temperature": 10, "vibrance": 10}},
        {"kind": "shadows_highlights", "params": {"shadows": 26, "highlights": -16}},
        {"kind": "curves", "params": {"rgb": [[0, 22], [128, 134], [255, 246]]}},
    ],
    "High-Contrast B&W": [
        {"kind": "grayscale", "params": {}},
        {"kind": "basic", "params": {"contrast": 34, "exposure": 0.08}},
        {"kind": "shadows_highlights", "params": {"shadows": -12, "highlights": 12}},
        {"kind": "vignette", "params": {"amount": -22}},
    ],
    "Cool Cinema": [
        {"kind": "basic", "params": {"contrast": 16, "temperature": -20, "tint": -4, "saturation": -10, "vibrance": 14}},
        {"kind": "color_balance", "params": {"shadows": [-12, 4, 18], "midtones": [0, 0, 4], "highlights": [14, 6, -10]}},
        {"kind": "vignette", "params": {"amount": -20}},
    ],
}


class HistogramWidget(QWidget):
    """Crisp live RGB + Luminance histogram widget for the Photo workspace."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(86)
        self._r: np.ndarray | None = None
        self._g: np.ndarray | None = None
        self._b: np.ndarray | None = None
        self._l: np.ndarray | None = None
        self._clip_low = False
        self._clip_high = False

    def set_image(self, rgba: np.ndarray | None) -> None:
        if rgba is None or rgba.size == 0:
            self._r = self._g = self._b = self._l = None
            self.update()
            return
        # Fast subsample for large images so live slider dragging stays 60fps
        h, w = rgba.shape[:2]
        step = max(1, int(max(h, w) // 320))
        sub = rgba[::step, ::step]
        rgb = sub[:, :, :3]
        alpha = sub[:, :, 3] if sub.shape[2] == 4 else None
        if alpha is not None:
            mask = alpha > 8
            if np.any(mask):
                rgb = rgb[mask]
            else:
                rgb = rgb.reshape(-1, 3)
        else:
            rgb = rgb.reshape(-1, 3)
        if rgb.shape[0] == 0:
            self._r = self._g = self._b = self._l = None
            self.update()
            return

        bins = 64
        r_h, _ = np.histogram(rgb[:, 0], bins=bins, range=(0, 256))
        g_h, _ = np.histogram(rgb[:, 1], bins=bins, range=(0, 256))
        b_h, _ = np.histogram(rgb[:, 2], bins=bins, range=(0, 256))
        luma = (0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]).astype(np.float32)
        l_h, _ = np.histogram(luma, bins=bins, range=(0, 256))

        peak = float(max(r_h.max(), g_h.max(), b_h.max(), l_h.max(), 1))
        self._r = r_h.astype(np.float32) / peak
        self._g = g_h.astype(np.float32) / peak
        self._b = b_h.astype(np.float32) / peak
        self._l = l_h.astype(np.float32) / peak
        self._clip_low = bool(l_h[0] > rgb.shape[0] * 0.025)
        self._clip_high = bool(l_h[-1] > rgb.shape[0] * 0.025)
        self.update()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(pal.input_bg))
        p.setPen(QPen(QColor(pal.border), 1.0))
        p.drawRoundedRect(r, 6, 6)

        inner = r.adjusted(4, 6, -4, -4)
        # Subtle quartile guides
        gcol = QColor(pal.border_strong)
        gcol.setAlpha(90)
        p.setPen(QPen(gcol, 1.0))
        for q in (0.25, 0.5, 0.75):
            gx = inner.left() + inner.width() * q
            p.drawLine(QPointF(gx, inner.top()), QPointF(gx, inner.bottom()))

        if self._l is None:
            p.setPen(QColor(pal.text_faint))
            p.drawText(inner, Qt.AlignmentFlag.AlignCenter, "No Raster Layer")
            p.end()
            return

        def _draw_curve(vals: np.ndarray, col: QColor, alpha_fill: int) -> None:
            n = len(vals)
            path = QPainterPath()
            path.moveTo(inner.left(), inner.bottom())
            for i, v in enumerate(vals):
                x = inner.left() + (i / max(1, n - 1)) * inner.width()
                y = inner.bottom() - float(np.clip(v, 0.0, 1.0)) * inner.height()
                path.lineTo(x, y)
            path.lineTo(inner.right(), inner.bottom())
            path.closeSubpath()
            fc = QColor(col)
            fc.setAlpha(alpha_fill)
            p.setBrush(fc)
            sc = QColor(col)
            sc.setAlpha(min(220, alpha_fill + 90))
            p.setPen(QPen(sc, 1.1))
            p.drawPath(path)

        assert self._r is not None and self._g is not None and self._b is not None
        _draw_curve(self._r, QColor("#ef4444"), 55)
        _draw_curve(self._g, QColor("#22c55e"), 55)
        _draw_curve(self._b, QColor("#3b82f6"), 55)
        _draw_curve(self._l, QColor(pal.text), 48)

        # Shadow / Highlight clipping warning dots
        if self._clip_low:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#38bdf8"))
            p.drawEllipse(QPointF(inner.left() + 4, inner.top() + 3), 3.0, 3.0)
        if self._clip_high:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#ef4444"))
            p.drawEllipse(QPointF(inner.right() - 4, inner.top() + 3), 3.0, 3.0)
        p.end()


class ToneCurveWidget(QWidget):
    """Interactive draggable tone curve editor (click to add/drag, right-click to remove)."""

    curveChanged = pyqtSignal(list)
    curveCommitted = pyqtSignal(list)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(132)
        self._points: list[tuple[int, int]] = [(0, 0), (255, 255)]
        self._channel: str = "rgb"
        self._drag_idx: int = -1

    def set_channel(self, ch: str, points: list[tuple[int, int]]) -> None:
        self._channel = ch
        self._points = sorted((int(np.clip(x, 0, 255)), int(np.clip(y, 0, 255))) for x, y in points) or [(0, 0), (255, 255)]
        self.update()

    def points(self) -> list[tuple[int, int]]:
        return list(self._points)

    def _box(self) -> QRectF:
        return QRectF(self.rect()).adjusted(8, 8, -8, -8)

    def _to_widget(self, x: float, y: float) -> QPointF:
        b = self._box()
        return QPointF(b.left() + (x / 255.0) * b.width(), b.bottom() - (y / 255.0) * b.height())

    def _from_widget(self, pt: QPointF) -> tuple[int, int]:
        b = self._box()
        x = int(round(np.clip((pt.x() - b.left()) / max(1.0, b.width()), 0.0, 1.0) * 255.0))
        y = int(round(np.clip((b.bottom() - pt.y()) / max(1.0, b.height()), 0.0, 1.0) * 255.0))
        return x, y

    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hit = -1
        for i, (px, py) in enumerate(self._points):
            wp = self._to_widget(px, py)
            if (wp.x() - pos.x()) ** 2 + (wp.y() - pos.y()) ** 2 <= 100.0:
                hit = i
                break
        if event.button() == Qt.MouseButton.RightButton:
            if 0 < hit < len(self._points) - 1:
                self._points.pop(hit)
                self.update()
                self.curveChanged.emit(list(self._points))
                self.curveCommitted.emit(list(self._points))
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if hit >= 0:
                self._drag_idx = hit
            else:
                nx, ny = self._from_widget(pos)
                self._points.append((nx, ny))
                self._points.sort(key=lambda p: p[0])
                self._drag_idx = self._points.index((nx, ny))
                self.update()
                self.curveChanged.emit(list(self._points))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if 0 <= self._drag_idx < len(self._points):
            nx, ny = self._from_widget(event.position())
            if self._drag_idx == 0:
                nx = 0
            elif self._drag_idx == len(self._points) - 1:
                nx = 255
            else:
                lo = self._points[self._drag_idx - 1][0] + 2
                hi = self._points[self._drag_idx + 1][0] - 2
                nx = max(lo, min(hi, nx))
            self._points[self._drag_idx] = (nx, ny)
            self.update()
            self.curveChanged.emit(list(self._points))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_idx >= 0:
            self._drag_idx = -1
            self.curveCommitted.emit(list(self._points))

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        outer = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(pal.input_bg))
        p.setPen(QPen(QColor(pal.border), 1.0))
        p.drawRoundedRect(outer, 6, 6)

        b = self._box()
        grid = QColor(pal.border_strong)
        grid.setAlpha(85)
        p.setPen(QPen(grid, 1.0))
        for k in (0.25, 0.5, 0.75):
            p.drawLine(QPointF(b.left() + b.width() * k, b.top()), QPointF(b.left() + b.width() * k, b.bottom()))
            p.drawLine(QPointF(b.left(), b.top() + b.height() * k), QPointF(b.right(), b.top() + b.height() * k))
        # Diagonal identity line
        p.setPen(QPen(grid, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(b.bottomLeft(), b.topRight())

        # Curve preview using exact adjustments LUT
        from lasercraft.raster.adjustments import _build_curve_lut

        lut = _build_curve_lut(self._points)
        ch_color = {"rgb": pal.accent, "r": "#ef4444", "g": "#22c55e", "b": "#3b82f6"}.get(self._channel, pal.accent)
        poly = QPolygonF()
        for x in range(0, 256, 4):
            poly.append(self._to_widget(x, float(lut[x])))
        poly.append(self._to_widget(255, float(lut[255])))
        p.setPen(QPen(QColor(ch_color), 2.0))
        p.drawPolyline(poly)

        for px, py in self._points:
            wp = self._to_widget(px, py)
            p.setBrush(QColor(pal.panel))
            p.setPen(QPen(QColor(ch_color), 1.8))
            p.drawEllipse(wp, 4.5, 4.5)
        p.end()


class PhotoPanel(PanelPage):
    """Lightroom-inspired non-destructive Photo Editing workspace panel."""

    toolRequested = pyqtSignal(str)
    batchRequested = pyqtSignal()

    def __init__(self, canvas: StudioCanvas, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.ctrl: DocumentController | None = None
        self._syncing = False
        self._curves_data: dict[str, list[tuple[int, int]]] = {
            "rgb": [(0, 0), (255, 255)],
            "r": [(0, 0), (255, 255)],
            "g": [(0, 0), (255, 255)],
            "b": [(0, 0), (255, 255)],
        }

        # --- Histogram & Quick Photo Bar ---
        s_hist = self.section("Histogram & Presets", True)
        self.histogram = HistogramWidget()
        s_hist.addWidget(self.histogram)

        self.cmb_preset = combo([], on_change=self._apply_selected_preset)
        self._reload_presets_combo()
        btn_save_p = tool_button("plus", "Save Current Adjustments as Photo Preset", self._save_custom_preset, size=14)
        btn_save_p.setFixedSize(26, 26)
        s_hist.addLayout(hbox(self.cmb_preset, btn_save_p, spacing=4))

        # Before/After Split + Compact Crop/Straighten/Batch bar
        self.chk_compare = QCheckBox("Before / After Split")
        self.chk_compare.toggled.connect(self._toggle_before_after)
        s_hist.addWidget(self.chk_compare)

        s_hist.addLayout(hbox(
            button("Crop", "crop", lambda: self.toolRequested.emit("crop")),
            button("Straighten", "straighten", lambda: self.toolRequested.emit("straighten")),
            button("Batch", "ws_batch", self.batchRequested.emit),
            spacing=4,
        ))

        # --- Basic Light & White Balance (Immediate Access) ---
        s_light = self.section("Light & Color", True)
        self.sl_exposure = SliderRow("Exposure", -3.0, 3.0, 0.0, decimals=2, suffix=" EV")
        self.sl_contrast = SliderRow("Contrast", -100, 100, 0)
        self.sl_highlights = SliderRow("Highlights", -100, 100, 0)
        self.sl_shadows = SliderRow("Shadows", -100, 100, 0)
        self.sl_temp = SliderRow("Temp", -100, 100, 0)
        self.sl_tint = SliderRow("Tint", -100, 100, 0)
        self.sl_vibrance = SliderRow("Vibrance", -100, 100, 0)
        self.sl_sat = SliderRow("Saturation", -100, 100, 0)

        for sl in (self.sl_exposure, self.sl_contrast, self.sl_temp, self.sl_tint, self.sl_vibrance, self.sl_sat):
            s_light.addWidget(sl)
            sl.valueChanged.connect(self._preview_basic)
            sl.valueCommitted.connect(lambda _v: self._commit("Photo Light & Color"))
        for sl in (self.sl_highlights, self.sl_shadows):
            s_light.addWidget(sl)
            sl.valueChanged.connect(self._preview_sh)
            sl.valueCommitted.connect(lambda _v: self._commit("Highlights & Shadows"))

        s_light.addLayout(hbox(
            button("Reset", "reset", self._reset_all),
            button("Bake", "check", self._bake, primary=True),
            spacing=6,
        ))

        # --- Progressive Disclosure: Tone Curve & Levels ---
        s_curves = self.section("Curves & Levels", False)
        self.cmb_curve_ch = combo([("RGB", "rgb"), ("Red", "r"), ("Green", "g"), ("Blue", "b")], "rgb", self._on_curve_channel)
        btn_rst_c = button("Reset Curve", on_click=self._reset_curve)
        s_curves.addLayout(hbox(self.cmb_curve_ch, btn_rst_c, spacing=4))
        self.curve_widget = ToneCurveWidget()
        self.curve_widget.curveChanged.connect(self._preview_curve)
        self.curve_widget.curveCommitted.connect(self._commit_curve)
        s_curves.addWidget(self.curve_widget)

        self.sl_lvl_black = SliderRow("Blacks", 0, 250, 0)
        self.sl_lvl_mid = SliderRow("Midtones", 0.2, 3.0, 1.0, decimals=2)
        self.sl_lvl_white = SliderRow("Whites", 5, 255, 255)
        for sl in (self.sl_lvl_black, self.sl_lvl_mid, self.sl_lvl_white):
            s_curves.addWidget(sl)
            sl.valueChanged.connect(self._preview_levels)
            sl.valueCommitted.connect(lambda _v: self._commit("Levels"))

        # --- Progressive Disclosure: HSL & Color Grading ---
        s_hsl = self.section("HSL & Color Grading", False)
        self.cmb_hsl_range = combo([
            ("Reds (0°)", 0.0),
            ("Oranges (30°)", 30.0),
            ("Yellows (60°)", 60.0),
            ("Greens (120°)", 120.0),
            ("Cyans (180°)", 180.0),
            ("Blues (230°)", 230.0),
            ("Purples (280°)", 280.0),
            ("Magentas (320°)", 320.0),
        ], 0.0, lambda _v: self._preview_hsl())
        s_hsl.addRow("Color", self.cmb_hsl_range)
        self.sl_hsl_h = SliderRow("Hue", -90, 90, 0, suffix="°")
        self.sl_hsl_s = SliderRow("Saturation", -100, 100, 0)
        self.sl_hsl_l = SliderRow("Luminance", -100, 100, 0)
        for sl in (self.sl_hsl_h, self.sl_hsl_s, self.sl_hsl_l):
            s_hsl.addWidget(sl)
            sl.valueChanged.connect(self._preview_hsl)
            sl.valueCommitted.connect(lambda _v: self._commit("HSL Adjustment"))

        self.sl_cb_sh_b = SliderRow("Shadow Cool/Warm", -60, 60, 0)
        self.sl_cb_hi_w = SliderRow("Highlight Warm/Cool", -60, 60, 0)
        for sl in (self.sl_cb_sh_b, self.sl_cb_hi_w):
            s_hsl.addWidget(sl)
            sl.valueChanged.connect(self._preview_color_grade)
            sl.valueCommitted.connect(lambda _v: self._commit("Color Grading"))

        # --- Progressive Disclosure: Lens Correction ---
        s_lens = self.section("Lens Correction", False)
        self.sl_lens_dist = SliderRow("Distortion", -50, 50, 0)
        self.sl_lens_car = SliderRow("CA Red/Cyan", -10, 10, 0, decimals=1)
        self.sl_lens_cab = SliderRow("CA Blue/Yellow", -10, 10, 0, decimals=1)
        self.sl_lens_vig = SliderRow("Vignette Fix", -50, 50, 0)
        for sl in (self.sl_lens_dist, self.sl_lens_car, self.sl_lens_cab, self.sl_lens_vig):
            s_lens.addWidget(sl)
            sl.valueChanged.connect(self._preview_lens)
            sl.valueCommitted.connect(lambda _v: self._commit("Lens Correction"))

        # --- Progressive Disclosure: Detail, Noise & Vignette ---
        s_det = self.section("Detail & Effects", False)
        self.sl_sharpen = SliderRow("Sharpen", 0.0, 3.0, 0.0, decimals=2)
        self.sl_denoise = SliderRow("Noise Reduction", 0, 100, 0)
        self.sl_grain = SliderRow("Film Grain", 0, 100, 0)
        self.sl_vignette = SliderRow("Vignette", -100, 100, 0)
        for sl, fn, lbl in (
            (self.sl_sharpen, lambda: self._set_adj("sharpen", {"amount": self.sl_sharpen.value(), "radius": 1.4}), "Sharpen"),
            (self.sl_denoise, lambda: self._set_adj("noise_reduction", {"strength": self.sl_denoise.int_value(), "method": "bilateral"}), "Noise Reduction"),
            (self.sl_grain, lambda: self._set_adj("grain", {"amount": self.sl_grain.int_value(), "monochrome": True}), "Film Grain"),
            (self.sl_vignette, lambda: self._set_adj("vignette", {"amount": self.sl_vignette.int_value()}), "Vignette"),
        ):
            s_det.addWidget(sl)
            sl.valueChanged.connect(lambda _v, f=fn: f())
            sl.valueCommitted.connect(lambda _v, l=lbl: self._commit(l))

    # ------------------------------------------------------------------
    # Presets
    # ------------------------------------------------------------------
    def _reload_presets_combo(self) -> None:
        self.cmb_preset.blockSignals(True)
        self.cmb_preset.clear()
        self.cmb_preset.addItem("Preset: Custom / Manual", None)
        for name in BUILTIN_PHOTO_PRESETS:
            self.cmb_preset.addItem(name, f"builtin:{name}")
        custom = getattr(preferences.current(), "photo_presets", {}) or {}
        for name in sorted(custom.keys()):
            self.cmb_preset.addItem(f"★ {name}", f"custom:{name}")
        self.cmb_preset.blockSignals(False)

    def _apply_selected_preset(self, key: str | None) -> None:
        if self._syncing or not key or not self.ctrl:
            return
        lyr = self._active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        if key.startswith("builtin:"):
            entries = BUILTIN_PHOTO_PRESETS.get(key[8:], [])
            label = key[8:]
        elif key.startswith("custom:"):
            custom = getattr(preferences.current(), "photo_presets", {}) or {}
            entries = custom.get(key[7:], [])
            label = key[7:]
        else:
            return
        with self.ctrl.edit(f"Photo Preset: {label}", structure=False):
            lyr.adjustments = [
                AdjustmentEntry(kind=str(e["kind"]), params=dict(e.get("params", {})), enabled=True)
                for e in entries
            ]
        self.refresh()

    def _save_custom_preset(self) -> None:
        lyr = self._active_raster()
        if not lyr or not lyr.adjustments:
            return
        name, ok = QInputDialog.getText(self, "Save Photo Preset", "Preset Name:")
        if not (ok and name.strip()):
            return
        name = name.strip()
        p = preferences.current()
        if not hasattr(p, "photo_presets") or p.photo_presets is None:
            p.photo_presets = {}
        p.photo_presets[name] = [
            {"kind": a.kind, "params": dict(a.params)}
            for a in lyr.adjustments
            if a.enabled
        ]
        preferences.manager().save(emit=False)
        self._reload_presets_combo()

    # ------------------------------------------------------------------
    # Controller Sync & Non-Destructive Adjustments
    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            for sig in (self.ctrl.activeLayerChanged, self.ctrl.changed, self.ctrl.previewChanged):
                try:
                    sig.disconnect(self._on_ctrl_update)
                except TypeError:
                    pass
        self.ctrl = ctrl
        if self.chk_compare.isChecked():
            self.chk_compare.setChecked(False)
        if ctrl is not None:
            ctrl.activeLayerChanged.connect(self._on_ctrl_update)
            ctrl.changed.connect(self._on_ctrl_update)
            ctrl.previewChanged.connect(self._update_histogram_only)
        self.refresh()

    def _on_ctrl_update(self, *_args) -> None:
        self.refresh()

    def _active_raster(self) -> RasterLayer | None:
        if not self.ctrl:
            return None
        lyr = self.ctrl.doc.active_raster()
        if lyr is not None:
            return lyr
        # Photo convenience: fall back to topmost visible raster layer
        for cand in reversed(self.ctrl.doc.all_layers()):
            if isinstance(cand, RasterLayer) and self.ctrl.doc.is_effectively_visible(cand):
                return cand
        return None

    def _update_histogram_only(self) -> None:
        lyr = self._active_raster()
        self.histogram.set_image(lyr.rendered() if lyr is not None else None)
        if self.chk_compare.isChecked() and lyr is not None:
            self.canvas.set_split_comparison(True, lyr.image)

    def _toggle_before_after(self, enabled: bool) -> None:
        lyr = self._active_raster()
        if enabled and lyr is not None:
            self.canvas.set_split_comparison(True, lyr.image)
        else:
            self.canvas.set_split_comparison(False, None)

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
        remove = params is None
        if not remove and params is not None:
            if kind == "sharpen" and params.get("amount", 0) <= 0:
                remove = True
            elif kind == "noise_reduction" and params.get("strength", 0) <= 0:
                remove = True
            elif kind == "grain" and params.get("amount", 0) <= 0:
                remove = True
            elif kind == "vignette" and params.get("amount", 0) == 0:
                remove = True
        if remove:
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

    def _preview_basic(self, *_args) -> None:
        lyr = self._active_raster()
        prev = (self._find_entry(lyr, "basic").params if (lyr and self._find_entry(lyr, "basic")) else {})
        p = {
            "brightness": prev.get("brightness", 0.0),
            "contrast": self.sl_contrast.value(),
            "exposure": self.sl_exposure.value(),
            "gamma": prev.get("gamma", 1.0),
            "saturation": self.sl_sat.value(),
            "vibrance": self.sl_vibrance.value(),
            "hue": prev.get("hue", 0.0),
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

    def _on_curve_channel(self, ch: str) -> None:
        self.curve_widget.set_channel(ch, self._curves_data.get(ch, [(0, 0), (255, 255)]))

    def _reset_curve(self) -> None:
        ch = self.cmb_curve_ch.currentData() or "rgb"
        self._curves_data[ch] = [(0, 0), (255, 255)]
        self.curve_widget.set_channel(ch, self._curves_data[ch])
        self._preview_curve(self._curves_data[ch])
        self._commit("Reset Tone Curve")

    def _preview_curve(self, pts: list[tuple[int, int]]) -> None:
        ch = self.cmb_curve_ch.currentData() or "rgb"
        self._curves_data[ch] = list(pts)
        is_id = all(v == [(0, 0), (255, 255)] for v in self._curves_data.values())
        self._set_adj("curves", None if is_id else {k: [list(pt) for pt in v] for k, v in self._curves_data.items()})

    def _commit_curve(self, pts: list[tuple[int, int]]) -> None:
        self._preview_curve(pts)
        self._commit("Tone Curve")

    def _preview_hsl(self, *_args) -> None:
        dh, ds, dl = self.sl_hsl_h.value(), self.sl_hsl_s.value(), self.sl_hsl_l.value()
        if abs(dh) < 1e-3 and abs(ds) < 1e-3 and abs(dl) < 1e-3:
            self._set_adj("selective_color", None)
        else:
            self._set_adj("selective_color", {
                "target_hue": float(self.cmb_hsl_range.currentData() or 0.0),
                "hue_range": 42.0,
                "hue_shift": dh,
                "sat_shift": ds,
                "lum_shift": dl,
            })

    def _preview_color_grade(self, *_args) -> None:
        sh = self.sl_cb_sh_b.value()
        hi = self.sl_cb_hi_w.value()
        if abs(sh) < 1e-3 and abs(hi) < 1e-3:
            self._set_adj("color_balance", None)
        else:
            self._set_adj("color_balance", {
                "shadows": (sh * 0.5, 0.0, -sh * 0.6),
                "midtones": (0.0, 0.0, 0.0),
                "highlights": (hi * 0.6, hi * 0.2, -hi * 0.5),
            })

    def _preview_lens(self, *_args) -> None:
        d = self.sl_lens_dist.value()
        cr = self.sl_lens_car.value()
        cb = self.sl_lens_cab.value()
        vf = self.sl_lens_vig.value()
        if abs(d) < 1e-3 and abs(cr) < 1e-3 and abs(cb) < 1e-3 and abs(vf) < 1e-3:
            self._set_adj("lens_correction", None)
        else:
            self._set_adj("lens_correction", {
                "distortion": d,
                "ca_red": cr,
                "ca_blue": cb,
                "vignette_fix": vf,
            })

    def _reset_all(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl or self.ctrl.doc.is_effectively_locked(lyr):
            return
        with self.ctrl.edit("Reset Photo Adjustments", structure=False):
            lyr.adjustments.clear()
        self.refresh()

    def _bake(self) -> None:
        lyr = self._active_raster()
        if not lyr or not self.ctrl or not lyr.adjustments or self.ctrl.doc.is_effectively_locked(lyr):
            return
        with self.ctrl.edit("Bake Photo Adjustments", structure=False):
            lyr.image = lyr.rendered().copy()
            lyr.adjustments.clear()
        self.refresh()

    def refresh(self, *_args) -> None:
        self._syncing = True
        lyr = self._active_raster()
        editable = lyr is not None and self.ctrl is not None and not self.ctrl.doc.is_effectively_locked(lyr)
        self.histogram.set_image(lyr.rendered() if lyr is not None else None)
        if self.chk_compare.isChecked():
            self.canvas.set_split_comparison(lyr is not None, lyr.image if lyr is not None else None)
        if self.widget() is not None:
            self.widget().setEnabled(editable)
        if lyr:
            b = (self._find_entry(lyr, "basic") or AdjustmentEntry("basic")).params
            self.sl_exposure.setValue(b.get("exposure", 0.0))
            self.sl_contrast.setValue(b.get("contrast", 0.0))
            self.sl_temp.setValue(b.get("temperature", 0.0))
            self.sl_tint.setValue(b.get("tint", 0.0))
            self.sl_vibrance.setValue(b.get("vibrance", 0.0))
            self.sl_sat.setValue(b.get("saturation", 0.0))

            sh = (self._find_entry(lyr, "shadows_highlights") or AdjustmentEntry("shadows_highlights")).params
            self.sl_highlights.setValue(sh.get("highlights", 0.0))
            self.sl_shadows.setValue(sh.get("shadows", 0.0))

            lv = (self._find_entry(lyr, "levels") or AdjustmentEntry("levels")).params
            self.sl_lvl_black.setValue(lv.get("black", 0))
            self.sl_lvl_mid.setValue(lv.get("mid", 1.0))
            self.sl_lvl_white.setValue(lv.get("white", 255))

            cv_entry = self._find_entry(lyr, "curves")
            for ch in ("rgb", "r", "g", "b"):
                raw_pts = (cv_entry.params.get(ch) if cv_entry else None) or [(0, 0), (255, 255)]
                self._curves_data[ch] = [(int(pt[0]), int(pt[1])) for pt in raw_pts]
            cur_ch = self.cmb_curve_ch.currentData() or "rgb"
            self.curve_widget.set_channel(cur_ch, self._curves_data[cur_ch])

            hsl = (self._find_entry(lyr, "selective_color") or AdjustmentEntry("selective_color")).params
            self.sl_hsl_h.setValue(hsl.get("hue_shift", 0.0))
            self.sl_hsl_s.setValue(hsl.get("sat_shift", 0.0))
            self.sl_hsl_l.setValue(hsl.get("lum_shift", 0.0))

            lens = (self._find_entry(lyr, "lens_correction") or AdjustmentEntry("lens_correction")).params
            self.sl_lens_dist.setValue(lens.get("distortion", 0.0))
            self.sl_lens_car.setValue(lens.get("ca_red", 0.0))
            self.sl_lens_cab.setValue(lens.get("ca_blue", 0.0))
            self.sl_lens_vig.setValue(lens.get("vignette_fix", 0.0))

            self.sl_sharpen.setValue((self._find_entry(lyr, "sharpen") or AdjustmentEntry("sharpen")).params.get("amount", 0.0))
            self.sl_denoise.setValue((self._find_entry(lyr, "noise_reduction") or AdjustmentEntry("noise_reduction")).params.get("strength", 0))
            self.sl_grain.setValue((self._find_entry(lyr, "grain") or AdjustmentEntry("grain")).params.get("amount", 0))
            self.sl_vignette.setValue((self._find_entry(lyr, "vignette") or AdjustmentEntry("vignette")).params.get("amount", 0))
        self._syncing = False
