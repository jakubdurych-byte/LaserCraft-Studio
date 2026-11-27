"""Studio dialogs: New Document, Export/Convert (with live preview & size), Resize, Rotate, Preferences."""

from __future__ import annotations

import os

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.render import qimage_from_rgba
from lasercraft.io.formats import (
    EXPORT_FORMATS,
    EXPORT_PRESETS,
    FORMAT_BY_CODE,
    RESIZE_PRESETS,
    ExportOptions,
    export_image,
    format_output_name,
    preview_export_bytes,
)
from lasercraft.ui import theme
from lasercraft.ui.widgets.common import ColorButton, SliderRow, button, combo, hbox, hint


class NewDocumentDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Document")
        self.resize(380, 260)
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.ed_name = QLineEdit("Untitled")
        self.cmb_preset = combo([
            ("Full HD (1920 × 1080)", (1920, 1080, 96)),
            ("Square Social (1080 × 1080)", (1080, 1080, 96)),
            ("Laser Bed 300×200 mm (96 DPI)", (1134, 756, 96)),
            ("A4 Print (2480 × 3508 @ 300 DPI)", (2480, 3508, 300)),
            ("Icon Canvas (512 × 512)", (512, 512, 96)),
        ], (1920, 1080, 96), self._on_preset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(16, 16384)
        self.sp_w.setValue(1920)
        self.sp_w.setSuffix(" px")
        self.sp_h = QSpinBox()
        self.sp_h.setRange(16, 16384)
        self.sp_h.setValue(1080)
        self.sp_h.setSuffix(" px")
        self.sp_dpi = QSpinBox()
        self.sp_dpi.setRange(72, 1200)
        self.sp_dpi.setValue(96)
        self.cmb_bg = combo([("Transparent", None), ("White", (255, 255, 255, 255)), ("Black", (0, 0, 0, 255))], None)

        form.addRow("Name:", self.ed_name)
        form.addRow("Preset:", self.cmb_preset)
        form.addRow("Width:", self.sp_w)
        form.addRow("Height:", self.sp_h)
        form.addRow("DPI:", self.sp_dpi)
        form.addRow("Background:", self.cmb_bg)
        lay.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _on_preset(self, val) -> None:
        if val:
            self.sp_w.setValue(val[0])
            self.sp_h.setValue(val[1])
            self.sp_dpi.setValue(val[2])

    def values(self) -> tuple[str, int, int, int, tuple[int, int, int, int] | None]:
        return (
            self.ed_name.text().strip() or "Untitled",
            self.sp_w.value(),
            self.sp_h.value(),
            self.sp_dpi.value(),
            self.cmb_bg.currentData(),
        )


class ExportDialog(QDialog):
    """Comprehensive export & conversion dialog with presets, resize, metadata, and live preview."""

    def __init__(
        self,
        rgba: np.ndarray,
        stem: str,
        default_dir: str,
        metadata: dict | None = None,
        svg_content: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export & Convert Image")
        self.resize(740, 520)
        self._rgba = rgba
        self._stem = stem
        self._default_dir = default_dir
        self._metadata = metadata or {}
        self._svg_content = svg_content
        self.exported_path: str | None = None

        root = QHBoxLayout(self)

        # Left: Preview
        left = QVBoxLayout()
        self.lbl_preview = QLabel("Preview")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumSize(300, 300)
        self.lbl_preview.setStyleSheet("border: 1px solid #3f424a; background: #1a1b1f;")
        left.addWidget(self.lbl_preview, 1)
        self.lbl_info = hint("")
        left.addWidget(self.lbl_info)
        left.addWidget(button("Refresh Preview & File Size", "refresh", self._update_preview))
        root.addLayout(left, 1)

        # Right: Controls
        right = QVBoxLayout()
        form = QFormLayout()

        self.cmb_preset = combo([("Custom", None)] + [(k, k) for k in EXPORT_PRESETS], None, self._apply_preset)
        form.addRow("Export Preset:", self.cmb_preset)

        self.cmb_fmt = combo([(f"{f.code} ({f.ext}) — {f.label.split('—')[-1].strip()}", f.code) for f in EXPORT_FORMATS], "PNG")
        form.addRow("Format:", self.cmb_fmt)

        self.sl_quality = SliderRow("Quality", 10, 100, 92, suffix="%")
        form.addRow(self.sl_quality)

        self.col_bg = ColorButton("#FFFFFF")
        form.addRow("Matte BG (JPG/BMP/PDF):", self.col_bg)

        self.chk_meta = QCheckBox("Preserve Metadata (EXIF / ICC)")
        self.chk_meta.setChecked(True)
        form.addRow(self.chk_meta)

        self.cmb_profile = combo([("Preserve", "preserve"), ("Convert to sRGB", "srgb"), ("Strip", "strip")], "preserve")
        form.addRow("Color Profile:", self.cmb_profile)

        self.chk_resize = QCheckBox("Resize on Export")
        form.addRow(self.chk_resize)
        self.cmb_rpreset = combo([(lbl, sz) for lbl, sz in RESIZE_PRESETS], None, self._on_rpreset)
        form.addRow("Size Preset:", self.cmb_rpreset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(rgba.shape[1])
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(rgba.shape[0])
        rw = QWidget()
        rw.setLayout(hbox(self.sp_w, QLabel("×"), self.sp_h))
        form.addRow("Dimensions:", rw)
        self.chk_aspect = QCheckBox("Keep Aspect Ratio")
        self.chk_aspect.setChecked(True)
        form.addRow(self.chk_aspect)

        self.ed_tpl = QLineEdit("{name}")
        form.addRow("Filename Template:", self.ed_tpl)

        right.addLayout(form)
        right.addStretch(1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        btns.addWidget(button("Cancel", on_click=self.reject))
        btns.addWidget(button("Export File...", "export", self._do_export, primary=True))
        right.addLayout(btns)
        root.addLayout(right, 1)

        self._show_rgba(rgba)
        self.lbl_info.setText(f"Source: {rgba.shape[1]} × {rgba.shape[0]} px")

    def _show_rgba(self, arr: np.ndarray) -> None:
        pm = QPixmap.fromImage(qimage_from_rgba(arr))
        self.lbl_preview.setPixmap(pm.scaled(320, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def _apply_preset(self, key: str | None) -> None:
        if not key or key not in EXPORT_PRESETS:
            return
        p = EXPORT_PRESETS[key]
        idx = self.cmb_fmt.findData(p.format)
        if idx >= 0:
            self.cmb_fmt.setCurrentIndex(idx)
        self.sl_quality.setValue(p.quality)
        self.chk_meta.setChecked(p.keep_metadata)

    def _on_rpreset(self, sz) -> None:
        if sz is None:
            self.chk_resize.setChecked(False)
        else:
            self.chk_resize.setChecked(True)
            self.sp_w.setValue(sz[0])
            self.sp_h.setValue(sz[1])

    def options(self) -> ExportOptions:
        c = QColor(self.col_bg.color() or "#FFFFFF")
        return ExportOptions(
            format=self.cmb_fmt.currentData(),
            quality=self.sl_quality.int_value(),
            bg_color=(c.red(), c.green(), c.blue()),
            keep_metadata=self.chk_meta.isChecked(),
            color_profile=self.cmb_profile.currentData(),
            resize_enabled=self.chk_resize.isChecked(),
            width=self.sp_w.value(),
            height=self.sp_h.value(),
            keep_aspect=self.chk_aspect.isChecked(),
            naming_template=self.ed_tpl.text().strip() or "{name}",
        )

    def _update_preview(self) -> None:
        opts = self.options()
        try:
            if opts.format == "SVG" and self._svg_content:
                self.lbl_info.setText(f"SVG vector size: {len(self._svg_content.encode()) / 1024:.1f} KB")
                return
            decoded, nbytes = preview_export_bytes(self._rgba, opts, self._metadata)
            self._show_rgba(decoded)
            self.lbl_info.setText(f"Estimated size: {nbytes / 1024:.1f} KB  •  {decoded.shape[1]} × {decoded.shape[0]} px")
        except Exception as exc:
            self.lbl_info.setText(f"Preview error: {exc}")

    def _do_export(self) -> None:
        opts = self.options()
        spec = FORMAT_BY_CODE[opts.format]
        fname = format_output_name(opts.naming_template, self._stem, opts.format, self._rgba.shape[1], self._rgba.shape[0])
        default_path = os.path.join(self._default_dir, fname)
        out_path, _ = QFileDialog.getSaveFileName(self, f"Export {spec.code}", default_path, f"{spec.code} (*{spec.ext});;All Files (*)")
        if not out_path:
            return
        if not out_path.lower().endswith(spec.ext):
            out_path += spec.ext
        try:
            export_image(self._rgba, out_path, opts, metadata=self._metadata, svg_content=self._svg_content if opts.format == "SVG" else None)
            self.exported_path = out_path
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))


class ResizeDialog(QDialog):
    def __init__(self, title: str, width: int, height: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self._ratio = width / max(1, height)
        self._sync = False
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(width)
        self.sp_w.setSuffix(" px")
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(height)
        self.sp_h.setSuffix(" px")
        self.chk_lock = QCheckBox("Lock Aspect Ratio")
        self.chk_lock.setChecked(True)
        self.sp_w.valueChanged.connect(self._w_changed)
        self.sp_h.valueChanged.connect(self._h_changed)
        form.addRow("Width:", self.sp_w)
        form.addRow("Height:", self.sp_h)
        form.addRow(self.chk_lock)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _w_changed(self, w: int) -> None:
        if not self._sync and self.chk_lock.isChecked():
            self._sync = True
            self.sp_h.setValue(max(1, int(round(w / self._ratio))))
            self._sync = False

    def _h_changed(self, h: int) -> None:
        if not self._sync and self.chk_lock.isChecked():
            self._sync = True
            self.sp_w.setValue(max(1, int(round(h * self._ratio))))
            self._sync = False


class RotateStraightenDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rotate / Straighten")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.sp_angle = QDoubleSpinBox()
        self.sp_angle.setRange(-180.0, 180.0)
        self.sp_angle.setDecimals(1)
        self.sp_angle.setSuffix("°")
        self.chk_crop = QCheckBox("Auto-Crop Empty Corners (Straighten)")
        self.chk_crop.setChecked(True)
        form.addRow("Angle:", self.sp_angle)
        form.addRow(self.chk_crop)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)


class PreferencesDialog(QDialog):
    def __init__(self, current_theme: str, font_px: int, grid_spacing: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.cmb_theme = combo([(p.name, k) for k, p in theme.THEMES.items()], current_theme)
        self.sp_font = QSpinBox()
        self.sp_font.setRange(10, 16)
        self.sp_font.setValue(font_px)
        self.sp_font.setSuffix(" px")
        self.sp_grid = QSpinBox()
        self.sp_grid.setRange(4, 256)
        self.sp_grid.setValue(grid_spacing)
        self.sp_grid.setSuffix(" px")
        form.addRow("Theme:", self.cmb_theme)
        form.addRow("UI Font Size:", self.sp_font)
        form.addRow("Grid Spacing:", self.sp_grid)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
