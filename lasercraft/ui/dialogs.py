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
    QFrame,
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
    compute_target_size,
    export_image,
    format_output_name,
    preview_export_bytes,
)
from lasercraft.ui import animations, icons, preferences, theme
from lasercraft.ui.widgets.common import CollapsibleSection, ColorButton, SliderRow, button, combo, hbox, hint, separator


def _dialog_header(icon_name: str, title: str, subtitle: str) -> QWidget:
    hdr = QWidget()
    hdr.setObjectName("WorkspaceBar")
    lay = QHBoxLayout(hdr)
    lay.setContentsMargins(16, 12, 16, 12)
    lay.setSpacing(10)
    ic = QLabel()
    ic.setPixmap(icons.pixmap(icon_name, 20, theme.current().accent))
    lay.addWidget(ic)
    tb = QVBoxLayout()
    tb.setSpacing(1)
    t = QLabel(title)
    t.setObjectName("SubHeading")
    tb.addWidget(t)
    tb.addWidget(hint(subtitle))
    lay.addLayout(tb, 1)
    return hdr


class NewDocumentDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("New Document")
        self.resize(420, 340)
        p = preferences.current()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("new", "New Document", "Create a crisp raster, vector, or laser-bed artboard."))

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)

        self.ed_name = QLineEdit("Untitled")
        presets = [
            ("Custom", None),
            ("Full HD (1920 × 1080)", (1920, 1080, 96)),
            ("Square Social (1080 × 1080)", (1080, 1080, 96)),
            ("Laser Bed 300×200 mm (96 DPI)", (1134, 756, 96)),
            ("A4 Print (2480 × 3508 @ 300 DPI)", (2480, 3508, 300)),
            ("Icon Canvas (512 × 512)", (512, 512, 96)),
        ]
        cur_tuple = (p.default_doc_width, p.default_doc_height, p.default_doc_dpi)
        initial_preset = cur_tuple if any(v == cur_tuple for _, v in presets) else None
        self.cmb_preset = combo(presets, initial_preset, self._on_preset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(16, 16384)
        self.sp_w.setValue(p.default_doc_width)
        self.sp_w.setSuffix(" px")
        self.sp_h = QSpinBox()
        self.sp_h.setRange(16, 16384)
        self.sp_h.setValue(p.default_doc_height)
        self.sp_h.setSuffix(" px")
        self.sp_dpi = QSpinBox()
        self.sp_dpi.setRange(72, 1200)
        self.sp_dpi.setValue(p.default_doc_dpi)
        self.cmb_bg = combo([("Transparent", None), ("White", (255, 255, 255, 255)), ("Black", (0, 0, 0, 255))], None)

        form.addRow("Name:", self.ed_name)
        form.addRow("Preset:", self.cmb_preset)
        form.addRow("Width:", self.sp_w)
        form.addRow("Height:", self.sp_h)
        form.addRow("DPI:", self.sp_dpi)
        form.addRow("Background:", self.cmb_bg)
        lay.addLayout(form)
        root.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName("DialogFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.addStretch(1)
        fl.addWidget(button("Cancel", on_click=self.reject))
        fl.addWidget(button("Create Canvas", "check", self.accept, primary=True))
        root.addWidget(footer)
        animations.animate_dialog_open(self)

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
        vector_layers: list | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.resize(740, 490)
        self._rgba = rgba
        self._stem = stem
        self._default_dir = default_dir
        self._metadata = metadata or {}
        self._svg_content = svg_content
        self._vector_layers = vector_layers
        self.exported_path: str | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        root = QHBoxLayout(body)
        root.setContentsMargins(16, 16, 16, 14)
        root.setSpacing(18)

        # Left: Clean Live Preview
        left = QVBoxLayout()
        left.setSpacing(8)
        preview_card = QFrame()
        preview_card.setObjectName("SurfaceSubtle")
        pcl = QVBoxLayout(preview_card)
        pcl.setContentsMargins(10, 10, 10, 10)
        self.lbl_preview = QLabel("Preview")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumSize(280, 280)
        pcl.addWidget(self.lbl_preview, 1)
        left.addWidget(preview_card, 1)
        info_row = QHBoxLayout()
        self.lbl_info = hint("")
        info_row.addWidget(self.lbl_info, 1)
        info_row.addWidget(button("Preview Size", "refresh", self._update_preview, tertiary=True))
        left.addLayout(info_row)
        root.addLayout(left, 1)

        # Right: Basic Controls + Collapsible Advanced Options
        right = QVBoxLayout()
        right.setSpacing(10)
        form = QFormLayout()
        form.setSpacing(8)

        self.cmb_preset = combo([("Custom", None)] + [(k, k) for k in EXPORT_PRESETS], None, self._apply_preset)
        form.addRow("Preset", self.cmb_preset)

        self.cmb_fmt = combo([(f"{f.code} ({f.ext})", f.code) for f in EXPORT_FORMATS], "PNG", self._on_format_changed)
        form.addRow("Format", self.cmb_fmt)
        right.addLayout(form)

        self.sl_quality = SliderRow("Quality", 10, 100, 92, suffix="%")
        right.addWidget(self.sl_quality)

        self.chk_resize = QCheckBox("Resize on Export")
        self.chk_resize.toggled.connect(self._on_resize_toggled)
        right.addWidget(self.chk_resize)

        self._resize_box = QWidget()
        rbl = QVBoxLayout(self._resize_box)
        rbl.setContentsMargins(0, 0, 0, 0)
        rbl.setSpacing(6)
        self.cmb_rpreset = combo([(lbl, sz) for lbl, sz in RESIZE_PRESETS], None, self._on_rpreset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(rgba.shape[1])
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(rgba.shape[0])
        self.chk_aspect = QCheckBox("Keep Aspect Ratio")
        self.chk_aspect.setChecked(True)
        rbl.addLayout(hbox(self.sp_w, QLabel("×"), self.sp_h))
        rbl.addWidget(self.cmb_rpreset)
        rbl.addWidget(self.chk_aspect)
        self._resize_box.setVisible(False)
        right.addWidget(self._resize_box)

        # Progressive disclosure: Advanced Export Options
        self.sec_adv = CollapsibleSection("Advanced Options", False)
        self.col_bg = ColorButton("#FFFFFF")
        self._matte_row = QWidget()
        mrl = QHBoxLayout(self._matte_row)
        mrl.setContentsMargins(0, 0, 0, 0)
        mrl.addWidget(QLabel("Matte Background"))
        mrl.addStretch(1)
        mrl.addWidget(self.col_bg)
        self.sec_adv.addWidget(self._matte_row)

        self.chk_meta = QCheckBox("Preserve Metadata (EXIF / ICC)")
        self.chk_meta.setChecked(True)
        self.sec_adv.addWidget(self.chk_meta)

        self.cmb_profile = combo([("Preserve", "preserve"), ("Convert to sRGB", "srgb"), ("Strip", "strip")], "preserve")
        self.sec_adv.addRow("Color Profile", self.cmb_profile)

        self.ed_tpl = QLineEdit("{name}")
        self.sec_adv.addRow("Filename", self.ed_tpl)
        right.addWidget(self.sec_adv)

        right.addStretch(1)
        root.addLayout(right, 1)
        outer.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName("DialogFooter")
        btns = QHBoxLayout(footer)
        btns.setContentsMargins(16, 10, 16, 10)
        btns.addStretch(1)
        btns.addWidget(button("Cancel", on_click=self.reject))
        btns.addWidget(button("Export...", "export", self._do_export, primary=True))
        outer.addWidget(footer)

        self._show_rgba(rgba)
        self._on_format_changed(self.cmb_fmt.currentData())
        self.lbl_info.setText(f"{rgba.shape[1]} × {rgba.shape[0]} px")
        animations.animate_dialog_open(self)

    def _on_format_changed(self, fmt_code: str) -> None:
        spec = FORMAT_BY_CODE.get(fmt_code)
        if spec:
            self.sl_quality.setVisible(bool(spec.supports_quality))
            self._matte_row.setVisible(not bool(spec.supports_alpha))

    def _on_resize_toggled(self, on: bool) -> None:
        self._resize_box.setVisible(on)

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
            decoded, nbytes = preview_export_bytes(
                self._rgba,
                opts,
                self._metadata,
                svg_content=self._svg_content if opts.format == "SVG" else None,
                vector_layers=self._vector_layers,
            )
            self._show_rgba(decoded)
            self.lbl_info.setText(f"Estimated size: {nbytes / 1024:.1f} KB  •  {decoded.shape[1]} × {decoded.shape[0]} px")
        except Exception as exc:
            self.lbl_info.setText(f"Preview error: {exc}")

    def _do_export(self) -> None:
        opts = self.options()
        spec = FORMAT_BY_CODE[opts.format]
        try:
            if opts.resize_enabled:
                tw, th = compute_target_size(self._rgba.shape[1], self._rgba.shape[0], opts.width, opts.height, opts.keep_aspect)
            else:
                tw, th = self._rgba.shape[1], self._rgba.shape[0]
            fname = format_output_name(opts.naming_template, self._stem, opts.format, tw, th)
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Filename Template", str(exc))
            return
        default_path = os.path.join(self._default_dir, fname)
        out_path, _ = QFileDialog.getSaveFileName(self, f"Export {spec.code}", default_path, f"{spec.code} (*{spec.ext});;All Files (*)")
        if not out_path:
            return
        if not out_path.lower().endswith(spec.ext):
            out_path += spec.ext
        try:
            export_image(
                self._rgba,
                out_path,
                opts,
                metadata=self._metadata,
                svg_content=self._svg_content if opts.format == "SVG" else None,
                vector_layers=self._vector_layers,
            )
            self.exported_path = out_path
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))


class ResizeDialog(QDialog):
    def __init__(self, title: str, width: int, height: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(360, 230)
        safe_w = max(1, int(width))
        safe_h = max(1, int(height))
        self._ratio = safe_w / safe_h
        self._sync = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("resize", title, "Enter new dimensions in pixels."))

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
        form = QFormLayout()
        form.setSpacing(8)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(safe_w)
        self.sp_w.setSuffix(" px")
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(safe_h)
        self.sp_h.setSuffix(" px")
        self.chk_lock = QCheckBox("Lock Aspect Ratio")
        self.chk_lock.setChecked(True)
        self.sp_w.valueChanged.connect(self._w_changed)
        self.sp_h.valueChanged.connect(self._h_changed)
        form.addRow("Width:", self.sp_w)
        form.addRow("Height:", self.sp_h)
        form.addRow(self.chk_lock)
        lay.addLayout(form)
        root.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName("DialogFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.addStretch(1)
        fl.addWidget(button("Cancel", on_click=self.reject))
        fl.addWidget(button("Apply", "check", self.accept, primary=True))
        root.addWidget(footer)
        animations.animate_dialog_open(self)

    def _w_changed(self, w: int) -> None:
        if not self._sync and self.chk_lock.isChecked():
            self._sync = True
            h = max(1, min(16384, int(round(w / self._ratio))))
            self.sp_h.setValue(h)
            if int(round(w / self._ratio)) > 16384:
                self.sp_w.setValue(max(1, min(16384, int(round(h * self._ratio)))))
            self._sync = False

    def _h_changed(self, h: int) -> None:
        if not self._sync and self.chk_lock.isChecked():
            self._sync = True
            w = max(1, min(16384, int(round(h * self._ratio))))
            self.sp_w.setValue(w)
            if int(round(h * self._ratio)) > 16384:
                self.sp_h.setValue(max(1, min(16384, int(round(w / self._ratio)))))
            self._sync = False


class RotateStraightenDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Rotate / Straighten")
        self.resize(360, 210)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(_dialog_header("straighten", "Rotate & Straighten", "Fine-tune image angle with optional corner auto-crop."))

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(18, 14, 18, 14)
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
        root.addWidget(body, 1)

        footer = QWidget()
        footer.setObjectName("DialogFooter")
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(16, 10, 16, 10)
        fl.addStretch(1)
        fl.addWidget(button("Cancel", on_click=self.reject))
        fl.addWidget(button("Apply Rotation", "check", self.accept, primary=True))
        root.addWidget(footer)
        animations.animate_dialog_open(self)


class PreferencesDialog(QDialog):
    """Backward-compatible lightweight Preferences dialog wrapper."""

    def __init__(self, current_theme: str, font_px: int, grid_spacing: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.cmb_theme = combo([(p.name, k) for k, p in theme.THEMES.items()], current_theme)
        self.sp_font = QSpinBox()
        self.sp_font.setRange(9, 18)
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
