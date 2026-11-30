"""Dedicated Quick Image Converter & Format Studio Workflow."""

from __future__ import annotations

import os

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QDragEnterEvent, QDropEvent, QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import VectorLayer
from lasercraft.core.render import qimage_from_rgba
from lasercraft.io.formats import (
    EXPORT_FORMATS,
    EXPORT_PRESETS,
    FORMAT_BY_CODE,
    RESIZE_PRESETS,
    SUPPORTED_INPUT_EXTENSIONS,
    ExportOptions,
    compute_target_size,
    export_image,
    format_output_name,
    load_image,
    preview_export_bytes,
)
from lasercraft.ui import icons, theme
from lasercraft.ui.widgets.common import (
    ColorButton,
    PanelPage,
    SegmentedControl,
    SliderRow,
    button,
    combo,
    escape_amp,
    hbox,
    hint,
    section_title,
    separator,
)


class ConvertWorkspace(QWidget):
    """Streamlined single-image converter with live preview, format pills & file-size estimation."""

    backRequested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self._ctrl: DocumentController | None = None
        self._rgba: np.ndarray | None = None
        self._stem: str = "Untitled"
        self._source_dir: str = os.path.expanduser("~")
        self._metadata: dict = {}
        self._svg_content: str | None = None
        self._fmt_code: str = "WEBP"
        self._fmt_buttons: dict[str, QPushButton] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Clean top header strip
        hdr = QWidget()
        hdr.setObjectName("InspectorHeader")
        hdr.setFixedHeight(40)
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(12, 0, 14, 0)
        hlay.setSpacing(8)
        hlay.addWidget(button("← Back", None, self.backRequested.emit, tertiary=True))
        t = QLabel("Quick Converter")
        t.setObjectName("SubHeading")
        hlay.addWidget(t)
        self.lbl_source_badge = QLabel("No image loaded")
        self.lbl_source_badge.setObjectName("Badge")
        hlay.addWidget(self.lbl_source_badge)
        hlay.addStretch(1)
        hlay.addWidget(button("Open Image...", "open", self._pick_source))
        hlay.addWidget(button("Use Active Document", "image", self._sync_from_active, tertiary=True))
        root.addWidget(hdr)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(2)

        # Left: Visual Preview Stage
        stage = QWidget()
        slay = QVBoxLayout(stage)
        slay.setContentsMargins(20, 18, 20, 18)
        slay.setSpacing(12)

        self.preview_frame = QFrame()
        self.preview_frame.setObjectName("SurfaceSubtle")
        pfl = QVBoxLayout(self.preview_frame)
        pfl.setContentsMargins(16, 16, 16, 16)
        self.lbl_preview = QLabel("Drop an image here, click 'Open Image...',\nor switch from an open canvas document.")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setObjectName("Hint")
        self.lbl_preview.setMinimumSize(320, 320)
        pfl.addWidget(self.lbl_preview, 1)
        slay.addWidget(self.preview_frame, 1)

        info_row = QHBoxLayout()
        info_row.setSpacing(10)
        self.lbl_stats = QLabel("Select a target format on the right to preview size & quality.")
        self.lbl_stats.setObjectName("NumericValue")
        info_row.addWidget(self.lbl_stats, 1)
        info_row.addWidget(button("Refresh Preview", "refresh", self._refresh_preview))
        slay.addLayout(info_row)
        splitter.addWidget(stage)

        # Right: Format & Output Inspector
        right = PanelPage()
        right.setMinimumWidth(320)
        right.setMaximumWidth(420)

        s_fmt = right.section("Target Format", True)
        grid = QGridLayout()
        grid.setSpacing(5)
        for idx, spec in enumerate(EXPORT_FORMATS):
            b = QPushButton(spec.code)
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(spec.label)
            b.clicked.connect(lambda _=False, c=spec.code: self._set_format(c))
            grid.addWidget(b, idx // 4, idx % 4)
            self._fmt_buttons[spec.code] = b
        s_fmt.addLayout(grid)

        self.cmb_preset = combo([("Custom Settings", None)] + [(k, k) for k in EXPORT_PRESETS], None, self._apply_preset)
        s_fmt.addRow("Preset", self.cmb_preset)

        self.sl_quality = SliderRow("Quality", 10, 100, 90, suffix="%", show_reset=True)
        self.sl_quality.valueCommitted.connect(lambda _v: self._refresh_preview())
        s_fmt.addWidget(self.sl_quality)

        self.btn_export = button("Convert && Save As...", "export", self._do_convert, primary=True)
        s_fmt.addWidget(self.btn_export)

        s_dim = right.section("Advanced Output Options", False)
        self.col_matte = ColorButton("#FFFFFF")
        s_dim.addRow("Matte BG", self.col_matte)
        self.chk_resize = QCheckBox("Resize on Convert")
        s_dim.addWidget(self.chk_resize)
        self.cmb_rpreset = combo([(lbl, sz) for lbl, sz in RESIZE_PRESETS], None, self._on_rpreset)
        s_dim.addRow("Size Preset", self.cmb_rpreset)
        self.sp_w = QSpinBox()
        self.sp_w.setRange(1, 16384)
        self.sp_w.setValue(1920)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(1, 16384)
        self.sp_h.setValue(1080)
        rw = QWidget()
        rw.setLayout(hbox(self.sp_w, QLabel("×"), self.sp_h))
        s_dim.addRow("W × H", rw)
        self.chk_aspect = QCheckBox("Keep Aspect Ratio")
        self.chk_aspect.setChecked(True)
        s_dim.addWidget(self.chk_aspect)
        self.cmb_profile = combo([("Preserve ICC", "preserve"), ("Convert to sRGB", "srgb"), ("Strip Profile", "strip")], "preserve")
        s_dim.addRow("Color Profile", self.cmb_profile)
        self.chk_meta = QCheckBox("Preserve Metadata (EXIF / ICC)")
        self.chk_meta.setChecked(True)
        s_dim.addWidget(self.chk_meta)
        self.ed_tpl = QLineEdit("{name}")
        self.ed_tpl.setToolTip("Tokens: {name}, {fmt}, {w}, {h}, {date}")
        s_dim.addRow("Filename", self.ed_tpl)

        splitter.addWidget(right)
        splitter.setSizes([720, 350])
        root.addWidget(splitter, 1)

        self._set_format("WEBP")

    def set_controller(self, ctrl: DocumentController | None) -> None:
        self._ctrl = ctrl
        if ctrl is not None:
            self._sync_from_active()
        else:
            self._rgba = None
            self._svg_content = None
            self._metadata = {}
            self._stem = "Untitled"
            self.lbl_source_badge.setText("No image loaded")
            self.lbl_preview.setPixmap(QPixmap())
            self.lbl_preview.setText("Drop an image here, click 'Open Image...',\nor switch from an open canvas document.")
            self.lbl_stats.setText("Select a target format on the right to preview size & quality.")

    def _sync_from_active(self) -> None:
        if not self._ctrl:
            return
        doc = self._ctrl.doc
        self._rgba = doc.composite()
        self._stem = doc.name
        self._source_dir = os.path.dirname(doc.source_path) if doc.source_path else os.path.expanduser("~")
        self._metadata = dict(doc.metadata)
        vlayers = doc.visible_vector_layers()
        if vlayers:
            from lasercraft.vector.svg_io import export_svg

            self._svg_content = export_svg(doc.width, doc.height, vlayers)
        else:
            self._svg_content = None
        self.sp_w.setValue(doc.width)
        self.sp_h.setValue(doc.height)
        self.lbl_source_badge.setText(f"{doc.name}  ·  {doc.width} × {doc.height} px")
        self._refresh_preview()

    def load_file(self, path: str) -> None:
        try:
            rgba, meta = load_image(path)
            self._rgba = rgba
            self._stem = os.path.splitext(os.path.basename(path))[0]
            self._source_dir = os.path.dirname(path)
            self._metadata = meta
            self._svg_content = None
            h, w = rgba.shape[:2]
            self.sp_w.setValue(w)
            self.sp_h.setValue(h)
            self.lbl_source_badge.setText(f"{os.path.basename(path)}  ·  {w} × {h} px")
            self._refresh_preview()
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Load Image", str(exc))

    def _pick_source(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select Image to Convert", self._source_dir)
        if path:
            self.load_file(path)

    def _set_format(self, code: str) -> None:
        self._fmt_code = code
        for k, b in self._fmt_buttons.items():
            b.setChecked(k == code)
        if self._rgba is not None:
            self._refresh_preview()

    def _apply_preset(self, key: str | None) -> None:
        if not key or key not in EXPORT_PRESETS:
            return
        p = EXPORT_PRESETS[key]
        self._set_format(p.format)
        self.sl_quality.setValue(p.quality)
        self.chk_meta.setChecked(p.keep_metadata)
        self._refresh_preview()

    def _on_rpreset(self, sz) -> None:
        if sz is None:
            self.chk_resize.setChecked(False)
        else:
            self.chk_resize.setChecked(True)
            self.sp_w.setValue(sz[0])
            self.sp_h.setValue(sz[1])

    def _options(self) -> ExportOptions:
        c = QColor(self.col_matte.color() or "#FFFFFF")
        return ExportOptions(
            format=self._fmt_code,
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

    def _refresh_preview(self) -> None:
        if self._rgba is None:
            return
        opts = self._options()
        try:
            decoded, nbytes = preview_export_bytes(
                self._rgba,
                opts,
                self._metadata,
                svg_content=self._svg_content if opts.format == "SVG" else None,
            )
            pm = QPixmap.fromImage(qimage_from_rgba(decoded))
            self.lbl_preview.setPixmap(pm.scaled(460, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            if opts.format == "SVG" and self._svg_content:
                self.lbl_stats.setText(f"Vector SVG  ·  {decoded.shape[1]} × {decoded.shape[0]} px  ·  Est. {nbytes / 1024:.1f} KB")
            else:
                self.lbl_stats.setText(f"{opts.format}  ·  {decoded.shape[1]} × {decoded.shape[0]} px  ·  Est. {nbytes / 1024:.1f} KB")
        except Exception as exc:
            self.lbl_stats.setText(f"Preview unavailable: {exc}")

    def _do_convert(self) -> None:
        if self._rgba is None:
            QMessageBox.information(self, "No Image Loaded", "Open an image or select an open canvas document first.")
            return
        opts = self._options()
        spec = FORMAT_BY_CODE[opts.format]
        try:
            tw, th = compute_target_size(self._rgba.shape[1], self._rgba.shape[0], opts)
            fname = format_output_name(opts.naming_template, self._stem, opts.format, tw, th)
        except Exception as exc:
            QMessageBox.critical(self, "Invalid Filename Template", str(exc))
            return
        out_path, _ = QFileDialog.getSaveFileName(
            self,
            f"Save Converted {spec.code}",
            os.path.join(self._source_dir, fname),
            f"{spec.code} (*{spec.ext});;All Files (*)",
        )
        if not out_path:
            return
        if not out_path.lower().endswith(spec.ext):
            out_path += spec.ext
        try:
            export_image(self._rgba, out_path, opts, metadata=self._metadata, svg_content=self._svg_content if opts.format == "SVG" else None)
            self.lbl_stats.setText(f"Saved: {os.path.basename(out_path)}")
        except Exception as exc:
            QMessageBox.critical(self, "Conversion Failed", str(exc))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if url.isLocalFile():
                    p = url.toLocalFile().lower()
                    if any(p.endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                        event.acceptProposedAction()
                        return
        event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            if url.isLocalFile():
                p = url.toLocalFile()
                if any(p.lower().endswith(e) for e in SUPPORTED_INPUT_EXTENSIONS):
                    self.load_file(p)
                    event.acceptProposedAction()
                    return
