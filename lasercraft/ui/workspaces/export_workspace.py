"""Dedicated Export & Conversion Workspace — Active Document Export + Batch Converter + Presets."""

from __future__ import annotations

import os
from typing import Any

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QProgressBar,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.render import qimage_from_rgba
from lasercraft.io.formats import (
    EXPORT_FORMATS,
    EXPORT_PRESETS,
    FORMAT_BY_CODE,
    RESIZE_PRESETS,
    SUPPORTED_INPUT_EXTENSIONS,
    ExportOptions,
    export_image,
    format_capabilities,
    format_output_name,
    load_image,
    preview_export_bytes,
)
from lasercraft.ui.widgets.common import (
    CollapsibleSection,
    ColorButton,
    SliderRow,
    button,
    combo,
    hbox,
    hint,
    section_title,
)


def _human_size(nbytes: int) -> str:
    if nbytes < 1024:
        return f"{nbytes} B"
    if nbytes < 1024 * 1024:
        return f"{nbytes / 1024:.1f} KB"
    return f"{nbytes / (1024 * 1024):.2f} MB"


class ExportWorkspace(QWidget):
    """Dedicated Export & Format Conversion Studio (Single Document + Batch Converter)."""

    backRequested = pyqtSignal()
    batchPipelineRequested = pyqtSignal()
    exported = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctrl: DocumentController | None = None
        self._batch_files: list[str] = []
        self._dest_dir: str = os.path.expanduser("~")
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 14)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        hdr.addWidget(button("Back", "chevron_left", self.backRequested.emit, tertiary=True))
        t_lbl = QLabel("Export & Conversion Studio")
        t_lbl.setObjectName("AppTitle")
        hdr.addWidget(t_lbl)
        hdr.addStretch(1)
        hdr.addWidget(button("Batch Automation Pipeline...", "ws_batch", self.batchPipelineRequested.emit))
        root.addLayout(hdr)

        # Clean 2-tab switch: Active Document Export | Batch Format Converter
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_single_export_tab(), "Export Current Document")
        self.tabs.addTab(self._build_batch_convert_tab(), "Batch Format Converter")
        root.addWidget(self.tabs, 1)

        self._on_format_changed(self.cmb_fmt.currentData())

    # ------------------------------------------------------------------
    # Tab 1: Single Active Document Export
    # ------------------------------------------------------------------
    def _build_single_export_tab(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(18)

        # Left: Live Preview & Size Readout
        left = QVBoxLayout()
        left.setSpacing(8)
        card = QFrame()
        card.setObjectName("SurfaceSubtle")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 12, 12, 12)
        self.lbl_preview = QLabel("Open a document to preview and export")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumSize(320, 300)
        cl.addWidget(self.lbl_preview, 1)
        left.addWidget(card, 1)

        info_row = QHBoxLayout()
        self.lbl_info = hint("No active document")
        info_row.addWidget(self.lbl_info, 1)
        info_row.addWidget(button("Update Preview & Size", "refresh", self.update_preview))
        left.addLayout(info_row)

        # Destination + Primary Export CTA
        dest_row = QHBoxLayout()
        dest_row.setSpacing(6)
        self.ed_dest_dir = QLineEdit(self._dest_dir)
        self.ed_dest_dir.setPlaceholderText("Destination folder...")
        dest_row.addWidget(QLabel("Folder:"))
        dest_row.addWidget(self.ed_dest_dir, 1)
        dest_row.addWidget(button("Browse...", "folder", self._pick_dest_dir))
        left.addLayout(dest_row)

        cta_row = QHBoxLayout()
        self.lbl_status = hint("")
        cta_row.addWidget(self.lbl_status, 1)
        self.btn_export_now = button("Export Now", "export", self.export_current_document, primary=True)
        cta_row.addWidget(self.btn_export_now)
        left.addLayout(cta_row)
        lay.addLayout(left, 56)

        # Right: Scrollable Format-Adaptive Export Settings
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumWidth(320)
        scroll.setMaximumWidth(420)
        panel = QWidget()
        right = QVBoxLayout(panel)
        right.setContentsMargins(4, 0, 8, 8)
        right.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self.cmb_preset = combo([("Custom", None)] + [(k, k) for k in EXPORT_PRESETS], None, self._apply_preset)
        form.addRow("Preset", self.cmb_preset)

        self.cmb_fmt = combo([(f"{f.code} ({f.ext}) — {f.category.title()}", f.code) for f in EXPORT_FORMATS], "PNG", self._on_format_changed)
        form.addRow("Format", self.cmb_fmt)

        self.ed_filename = QLineEdit("{name}")
        form.addRow("Filename", self.ed_filename)
        right.addLayout(form)

        # Format-specific controls (auto-shown only when relevant!)
        self.sl_quality = SliderRow("Quality", 10, 100, 92, suffix="%")
        self.sl_png_comp = SliderRow("PNG Compression", 0, 9, 6)
        self.chk_png_alpha = QCheckBox("Keep Transparency (Alpha)")
        self.chk_png_alpha.setChecked(True)
        self.chk_lossless_webp = QCheckBox("Lossless WebP")
        self.sl_gif_colors = SliderRow("GIF Palette Colors", 16, 255, 255)

        self._tiff_box = QWidget()
        tfl = QHBoxLayout(self._tiff_box)
        tfl.setContentsMargins(0, 0, 0, 0)
        self.cmb_tiff_comp = combo([("Deflate (Lossless)", "deflate"), ("LZW", "lzw"), ("Uncompressed", "none")], "deflate")
        tfl.addWidget(QLabel("TIFF Compression"))
        tfl.addWidget(self.cmb_tiff_comp, 1)

        self._matte_row = QWidget()
        mrl = QHBoxLayout(self._matte_row)
        mrl.setContentsMargins(0, 0, 0, 0)
        self.col_bg = ColorButton("#FFFFFF")
        mrl.addWidget(QLabel("Matte Background"))
        mrl.addStretch(1)
        mrl.addWidget(self.col_bg)

        self._svg_box = QWidget()
        svl = QVBoxLayout(self._svg_box)
        svl.setContentsMargins(0, 0, 0, 0)
        svl.setSpacing(4)
        self.chk_svg_laser = QCheckBox("Laser-Friendly Hairline Paths (mm)")
        self.chk_svg_raster = QCheckBox("Embed Raster Background in SVG")
        svl.addWidget(self.chk_svg_laser)
        svl.addWidget(self.chk_svg_raster)

        self._pdf_box = QWidget()
        pfl = QVBoxLayout(self._pdf_box)
        pfl.setContentsMargins(0, 0, 0, 0)
        self.chk_pdf_vec = QCheckBox("Preserve Crisp Vector Paths")
        self.chk_pdf_vec.setChecked(True)
        pfl.addWidget(self.chk_pdf_vec)

        self._dpi_row = QWidget()
        dpl = QHBoxLayout(self._dpi_row)
        dpl.setContentsMargins(0, 0, 0, 0)
        self.sp_dpi = QSpinBox()
        self.sp_dpi.setRange(36, 1200)
        self.sp_dpi.setValue(300)
        self.sp_dpi.setSuffix(" DPI")
        dpl.addWidget(QLabel("Resolution"))
        dpl.addStretch(1)
        dpl.addWidget(self.sp_dpi)

        for w in (
            self.sl_quality,
            self.sl_png_comp,
            self.chk_png_alpha,
            self.chk_lossless_webp,
            self.sl_gif_colors,
            self._tiff_box,
            self._matte_row,
            self._svg_box,
            self._pdf_box,
            self._dpi_row,
        ):
            right.addWidget(w)

        # Resize toggle
        self.chk_resize = QCheckBox("Resize on Export")
        self.chk_resize.toggled.connect(lambda on: self._resize_box.setVisible(on))
        right.addWidget(self.chk_resize)

        self._resize_box = QWidget()
        rbl = QVBoxLayout(self._resize_box)
        rbl.setContentsMargins(0, 0, 0, 0)
        rbl.setSpacing(6)
        self.cmb_rpreset = combo([(lbl, sz) for lbl, sz in RESIZE_PRESETS], None, self._on_rpreset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(1920)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(1080)
        self.chk_aspect = QCheckBox("Keep Aspect Ratio")
        self.chk_aspect.setChecked(True)
        rbl.addLayout(hbox(self.sp_w, QLabel("×"), self.sp_h))
        rbl.addWidget(self.cmb_rpreset)
        rbl.addWidget(self.chk_aspect)
        self._resize_box.setVisible(False)
        right.addWidget(self._resize_box)

        # Collapsible Advanced Options & Honest Format Capabilities
        self.sec_adv = CollapsibleSection("Color Profile & Metadata", False)
        self.chk_meta = QCheckBox("Preserve EXIF / ICC Metadata")
        self.chk_meta.setChecked(True)
        self.sec_adv.addWidget(self.chk_meta)
        self.cmb_profile = combo([("Preserve", "preserve"), ("Convert to sRGB", "srgb"), ("Strip", "strip")], "preserve")
        self.sec_adv.addRow("Color Profile", self.cmb_profile)
        right.addWidget(self.sec_adv)

        self.sec_caps = CollapsibleSection("Installed Format & Codec Support", False)
        for name, info in format_capabilities().items():
            badge = "✓" if info["write"] else ("Read-only" if info["read"] else "Optional")
            lbl = hint(f"{badge}  {name} — {info['note']}")
            lbl.setWordWrap(True)
            self.sec_caps.addWidget(lbl)
        right.addWidget(self.sec_caps)

        right.addStretch(1)
        scroll.setWidget(panel)
        lay.addWidget(scroll, 44)
        return page

    # ------------------------------------------------------------------
    # Tab 2: Batch Format Converter
    # ------------------------------------------------------------------
    def _build_batch_convert_tab(self) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(8)
        left.addLayout(hbox(
            button("Add Files...", "plus", self._add_batch_files, primary=True),
            button("Add Folder...", "folder", self._add_batch_folder),
            button("Clear", "trash", self._clear_batch),
            spacing=6,
        ))
        self.batch_list = QListWidget()
        self.batch_list.setObjectName("BorderedList")
        left.addWidget(self.batch_list, 1)
        self.batch_progress = QProgressBar()
        self.batch_progress.setVisible(False)
        left.addWidget(self.batch_progress)
        self.lbl_batch_status = hint("Add images, SVGs, RAW, or PSD files to batch convert.")
        left.addWidget(self.lbl_batch_status)
        lay.addLayout(left, 55)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(section_title("Batch Output Settings"))
        form = QFormLayout()
        form.setSpacing(8)
        self.cmb_b_fmt = combo([(f"{f.code} ({f.ext})", f.code) for f in EXPORT_FORMATS], "WEBP")
        form.addRow("Target Format", self.cmb_b_fmt)
        self.sl_b_qual = SliderRow("Quality", 10, 100, 88, suffix="%")
        form.addRow(self.sl_b_qual)
        self.ed_b_tpl = QLineEdit("{name}_{fmt}")
        form.addRow("Filename Template", self.ed_b_tpl)
        self.ed_b_out = QLineEdit(os.path.expanduser("~/LaserCraft_Export"))
        form.addRow("Output Folder", self.ed_b_out)
        right.addLayout(form)
        right.addWidget(button("Choose Output Folder...", "folder", self._pick_batch_out))
        right.addWidget(button("Convert All Files", "export", self._run_batch_convert, primary=True))
        right.addStretch(1)
        lay.addLayout(right, 45)
        return page

    # ------------------------------------------------------------------
    # State & Format-Specific Adaptation
    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.ctrl = ctrl
        if ctrl is None:
            self.lbl_preview.setPixmap(QPixmap())
            self.lbl_preview.setText("Open a document to preview and export")
            self.lbl_info.setText("No active document")
            self.btn_export_now.setEnabled(False)
            return
        self.btn_export_now.setEnabled(True)
        self.sp_w.setValue(ctrl.doc.width)
        self.sp_h.setValue(ctrl.doc.height)
        if ctrl.doc.source_path:
            self._dest_dir = os.path.dirname(ctrl.doc.source_path)
            self.ed_dest_dir.setText(self._dest_dir)
        comp = ctrl.doc.composite()
        pm = QPixmap.fromImage(qimage_from_rgba(comp))
        self.lbl_preview.setPixmap(pm.scaled(420, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.lbl_info.setText(f"{ctrl.doc.name}  ·  {ctrl.doc.width} × {ctrl.doc.height} px")

    def _on_format_changed(self, fmt_code: str) -> None:
        code = (fmt_code or "PNG").upper()
        spec = FORMAT_BY_CODE.get(code)
        self.sl_quality.setVisible(bool(spec and spec.supports_quality))
        self.sl_png_comp.setVisible(code == "PNG")
        self.chk_png_alpha.setVisible(code == "PNG")
        self.chk_lossless_webp.setVisible(code == "WEBP")
        self.sl_gif_colors.setVisible(code == "GIF")
        self._tiff_box.setVisible(code in ("TIFF", "TIF"))
        self._matte_row.setVisible(code in ("JPG", "BMP", "PDF", "GIF") or (code == "PNG" and not self.chk_png_alpha.isChecked()))
        self._svg_box.setVisible(code == "SVG")
        self._pdf_box.setVisible(code == "PDF")
        self._dpi_row.setVisible(code in ("PNG", "JPG", "TIFF", "PDF", "SVG", "DXF", "EPS"))
        if code in ("SVG", "DXF", "EPS"):
            self.sp_dpi.setValue(96)
        elif code in ("PDF", "TIFF"):
            self.sp_dpi.setValue(300)

    def _apply_preset(self, key: str | None) -> None:
        if not key or key not in EXPORT_PRESETS:
            return
        p = EXPORT_PRESETS[key]
        idx = self.cmb_fmt.findData(p.format)
        if idx >= 0:
            self.cmb_fmt.setCurrentIndex(idx)
        self.sl_quality.setValue(p.quality)
        self.sl_png_comp.setValue(p.png_compression)
        self.chk_png_alpha.setChecked(p.png_transparent)
        self.chk_meta.setChecked(p.keep_metadata)
        self.chk_svg_laser.setChecked(p.laser_friendly)
        self.chk_pdf_vec.setChecked(p.preserve_vectors)
        self.sp_dpi.setValue(p.dpi)
        self.chk_resize.setChecked(p.resize_enabled)
        if p.resize_enabled and p.width > 0 and p.height > 0:
            self.sp_w.setValue(p.width)
            self.sp_h.setValue(p.height)

    def _on_rpreset(self, sz) -> None:
        if sz is None:
            self.chk_resize.setChecked(False)
        else:
            self.chk_resize.setChecked(True)
            self.sp_w.setValue(sz[0])
            self.sp_h.setValue(sz[1])

    def build_options(self) -> ExportOptions:
        c = QColor(self.col_bg.color() or "#FFFFFF")
        return ExportOptions(
            format=self.cmb_fmt.currentData() or "PNG",
            quality=self.sl_quality.int_value(),
            png_compression=self.sl_png_comp.int_value(),
            png_transparent=self.chk_png_alpha.isChecked(),
            lossless_webp=self.chk_lossless_webp.isChecked(),
            tiff_compression=self.cmb_tiff_comp.currentData() or "deflate",
            gif_colors=self.sl_gif_colors.int_value(),
            bg_color=(c.red(), c.green(), c.blue()),
            keep_metadata=self.chk_meta.isChecked(),
            color_profile=self.cmb_profile.currentData() or "preserve",
            resize_enabled=self.chk_resize.isChecked(),
            width=self.sp_w.value(),
            height=self.sp_h.value(),
            keep_aspect=self.chk_aspect.isChecked(),
            dpi=self.sp_dpi.value(),
            naming_template=self.ed_filename.text() or "{name}",
            preserve_vectors=self.chk_pdf_vec.isChecked(),
            laser_friendly=self.chk_svg_laser.isChecked(),
            include_raster_in_svg=self.chk_svg_raster.isChecked(),
        )

    def update_preview(self) -> None:
        if not self.ctrl:
            return
        try:
            comp = self.ctrl.doc.composite()
            vlayers = self.ctrl.doc.visible_vector_layers(unlocked_only=False)
            opts = self.build_options()
            dec, nbytes = preview_export_bytes(comp, opts, metadata=self.ctrl.doc.metadata, vector_layers=vlayers)
            pm = QPixmap.fromImage(qimage_from_rgba(dec))
            self.lbl_preview.setPixmap(pm.scaled(420, 320, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            self.lbl_info.setText(f"{opts.format}  ·  {dec.shape[1]} × {dec.shape[0]} px  ·  Est. {_human_size(nbytes)}")
        except Exception as exc:
            self.lbl_info.setText(f"Preview error: {exc}")

    def _pick_dest_dir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Choose Export Folder", self.ed_dest_dir.text() or self._dest_dir)
        if d:
            self._dest_dir = d
            self.ed_dest_dir.setText(d)

    def export_current_document(self, output_path: str | None = None) -> str | None:
        if not self.ctrl:
            return None
        opts = self.build_options()
        doc = self.ctrl.doc
        comp = doc.composite()
        vlayers = doc.visible_vector_layers(unlocked_only=False)
        if output_path is None:
            out_dir = self.ed_dest_dir.text().strip() or os.path.expanduser("~")
            fname = format_output_name(opts.naming_template, doc.name, opts.format, doc.width, doc.height)
            output_path = os.path.join(out_dir, fname)
        try:
            res = export_image(comp, output_path, opts, metadata=doc.metadata, vector_layers=vlayers)
            self.lbl_status.setText(f"Exported {os.path.basename(res['path'])} ({_human_size(res['bytes'])})")
            self.exported.emit(res["path"])
            return str(res["path"])
        except Exception as exc:
            QMessageBox.critical(self, "Export Failed", str(exc))
            return None

    # ------------------------------------------------------------------
    # Batch Conversion Helpers
    # ------------------------------------------------------------------
    def _add_batch_files(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_INPUT_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(self, "Select Files to Convert", os.path.expanduser("~"), f"Supported ({exts});;All Files (*)")
        for p in files:
            if p not in self._batch_files:
                self._batch_files.append(p)
                self.batch_list.addItem(os.path.basename(p))
        self.lbl_batch_status.setText(f"{len(self._batch_files)} file(s) queued.")

    def _add_batch_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Folder", os.path.expanduser("~"))
        if not d:
            return
        for fn in sorted(os.listdir(d)):
            fp = os.path.join(d, fn)
            if os.path.isfile(fp) and os.path.splitext(fn)[1].lower() in SUPPORTED_INPUT_EXTENSIONS:
                if fp not in self._batch_files:
                    self._batch_files.append(fp)
                    self.batch_list.addItem(fn)
        self.lbl_batch_status.setText(f"{len(self._batch_files)} file(s) queued.")

    def _clear_batch(self) -> None:
        self._batch_files.clear()
        self.batch_list.clear()
        self.lbl_batch_status.setText("Queue cleared.")

    def _pick_batch_out(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Batch Output Folder", self.ed_b_out.text())
        if d:
            self.ed_b_out.setText(d)

    def _run_batch_convert(self) -> None:
        if not self._batch_files:
            return
        out_dir = self.ed_b_out.text().strip() or os.path.expanduser("~/LaserCraft_Export")
        os.makedirs(out_dir, exist_ok=True)
        fmt = self.cmb_b_fmt.currentData() or "WEBP"
        opts = ExportOptions(format=fmt, quality=self.sl_b_qual.int_value(), naming_template=self.ed_b_tpl.text() or "{name}_{fmt}")
        self.batch_progress.setVisible(True)
        self.batch_progress.setRange(0, len(self._batch_files))
        ok_cnt = 0
        errors: list[str] = []
        for idx, src in enumerate(self._batch_files, start=1):
            try:
                rgba, meta = load_image(src)
                stem = os.path.splitext(os.path.basename(src))[0]
                fname = format_output_name(opts.naming_template, stem, fmt, rgba.shape[1], rgba.shape[0], index=idx)
                export_image(rgba, os.path.join(out_dir, fname), opts, metadata=meta)
                ok_cnt += 1
            except Exception as exc:
                errors.append(f"{os.path.basename(src)}: {exc}")
            self.batch_progress.setValue(idx)
        self.batch_progress.setVisible(False)
        msg = f"Converted {ok_cnt}/{len(self._batch_files)} files to {fmt}."
        if errors:
            msg += f" ({len(errors)} error(s))"
        self.lbl_batch_status.setText(msg)
