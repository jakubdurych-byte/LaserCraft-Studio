"""Dedicated Batch Processing & Multi-Step Automation Workspace (V2)."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lasercraft.batch.pipeline import (
    BUILTIN_PRESETS,
    BatchItemResult,
    BatchPreset,
    BatchStep,
    collect_input_files,
    load_preset,
    run_batch,
    save_preset,
)
from lasercraft.core.tasks import TaskHandle, TaskManager
from lasercraft.io.formats import EXPORT_FORMATS, RESIZE_PRESETS, ExportOptions
from lasercraft.ui import icons
from lasercraft.ui.widgets.common import PanelPage, SliderRow, button, combo, hbox, hint, vdivider


def _human_step_label(index: int, step: BatchStep) -> str:
    """Format a BatchStep cleanly for humans instead of dumping raw Python dicts."""
    names = {
        "remove_bg": "Remove Background",
        "auto_trim": "Auto-Trim Borders",
        "resize": "Resize Image",
        "enhance": "AI Upscale & Enhance",
        "laser_prep": "Laser Engraving Dither",
        "trace_svg": "Vectorize to SVG",
        "convert": "Convert & Export",
    }
    title = names.get(step.kind, step.kind.replace("_", " ").title())
    parts: list[str] = []
    p = step.params or {}
    if step.kind == "remove_bg":
        parts.append(str(p.get("mode", "ai")).upper())
        if p.get("feather"):
            parts.append(f"feather {p['feather']}px")
    elif step.kind == "auto_trim" and p.get("padding"):
        parts.append(f"{p['padding']}px pad")
    elif step.kind == "resize":
        parts.append(f"{p.get('width', '—')}×{p.get('height', '—')}")
    elif step.kind == "enhance":
        parts.append(f"{p.get('scale', 2)}× {p.get('preset', 'photo')}")
    elif step.kind == "laser_prep":
        parts.append(str(p.get("method", "dither")).replace("_", " "))
    elif step.kind == "trace_svg":
        parts.append(str(p.get("mode", "silhouette")))
    detail = f"  ·  {', '.join(parts)}" if parts else ""
    return f"{index + 1}. {title}{detail}"


class BatchWorkspace(QWidget):
    """Full-screen studio workspace for batch image conversion & multi-step pipelines."""

    backRequested = pyqtSignal()
    _itemUpdated = pyqtSignal(int, object)

    def __init__(self, tasks: TaskManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.tasks = tasks
        self._files: list[str] = []
        self._steps: list[BatchStep] = []
        self._handle: TaskHandle | None = None
        self._itemUpdated.connect(self._apply_item_row)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Clean Integrated Header Bar
        hdr = QWidget()
        hdr.setObjectName("InspectorHeader")
        hdr.setFixedHeight(40)
        top = QHBoxLayout(hdr)
        top.setContentsMargins(12, 0, 14, 0)
        top.setSpacing(8)

        top.addWidget(button("← Back", None, self.backRequested.emit, tertiary=True))
        title = QLabel("Batch Automation")
        title.setObjectName("SubHeading")
        top.addWidget(title)
        self.lbl_queue_badge = QLabel("0 files")
        self.lbl_queue_badge.setObjectName("Badge")
        top.addWidget(self.lbl_queue_badge)

        top.addWidget(vdivider(18))

        self.btn_add_files = button("Add Files", "file", self._add_files)
        self.btn_add_folder = button("Add Folder", "folder", self._add_folder)
        self.btn_clear = button("Clear", "trash", self._clear_files, tertiary=True)
        top.addWidget(self.btn_add_files)
        top.addWidget(self.btn_add_folder)
        top.addWidget(self.btn_clear)
        top.addStretch(1)

        top.addWidget(hint("Preset:"))
        self.cmb_preset = combo([(p.name, i) for i, p in enumerate(BUILTIN_PRESETS)], 0, self._load_builtin_preset)
        self.cmb_preset.setMinimumWidth(220)
        top.addWidget(self.cmb_preset)
        self.btn_save_preset = button("Save", "save", self._save_preset, tertiary=True)
        self.btn_load_preset = button("Load", "open", self._load_preset_file, tertiary=True)
        top.addWidget(self.btn_save_preset)
        top.addWidget(self.btn_load_preset)
        root.addWidget(hdr)

        # Main Splitter: Queue Table | Pipeline & Export Settings
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(2)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(16, 14, 12, 14)
        ll.setSpacing(8)
        ll.addWidget(hint("Drag & drop images or folders anywhere onto this queue to process them in batch."))
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["File", "Source Folder", "Status", "Output"])
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(2, 110)
        self.table.setColumnWidth(3, 150)
        ll.addWidget(self.table, 1)
        splitter.addWidget(left)

        right = PanelPage()
        right.setMinimumWidth(330)
        right.setMaximumWidth(430)

        s_steps = right.section("1. Pipeline Steps", True)
        self.step_list = QListWidget()
        self.step_list.setObjectName("BorderedList")
        self.step_list.setMaximumHeight(136)
        s_steps.addWidget(self.step_list)
        self.cmb_add_step = combo([
            ("Remove Background", "remove_bg"),
            ("Auto-Trim Borders", "auto_trim"),
            ("Resize Image", "resize"),
            ("Upscale & Enhance (2×)", "enhance"),
            ("Laser Engraving Dither", "laser_prep"),
            ("Vectorize to SVG", "trace_svg"),
        ], "remove_bg")
        self.btn_add_step = button("Add", "plus", self._add_step)
        self.btn_rm_step = button("Remove", "trash", self._remove_step, tertiary=True)
        step_row = QHBoxLayout()
        step_row.setContentsMargins(0, 0, 0, 0)
        step_row.setSpacing(5)
        step_row.addWidget(self.cmb_add_step, 1)
        step_row.addWidget(self.btn_add_step)
        step_row.addWidget(self.btn_rm_step)
        s_steps.addLayout(step_row)

        s_exp = right.section("2. Output", True)
        self.cmb_fmt = combo([(f"{f.code} ({f.ext})", f.code) for f in EXPORT_FORMATS], "WEBP")
        s_exp.addRow("Format", self.cmb_fmt)
        self.sl_qual = SliderRow("Quality", 10, 100, 90, suffix="%")
        s_exp.addWidget(self.sl_qual)
        out_row = QWidget()
        self.ed_outdir = QLineEdit(os.path.expanduser("~/LaserCraft_Export"))
        out_row.setLayout(hbox(self.ed_outdir, button("...", on_click=self._pick_outdir), spacing=5))
        s_exp.addRow("Output Dir", out_row)

        s_adv = right.section("Advanced Output Options", False)
        self.chk_meta = QCheckBox("Preserve Metadata (EXIF / ICC)")
        self.chk_meta.setChecked(True)
        s_adv.addWidget(self.chk_meta)
        self.cmb_profile = combo([("Preserve ICC", "preserve"), ("Convert to sRGB", "srgb"), ("Strip Profile", "strip")], "preserve")
        s_adv.addRow("Color Profile", self.cmb_profile)

        self.chk_resize = QCheckBox("Resize Output")
        s_adv.addWidget(self.chk_resize)
        self.cmb_rpreset = combo([(lbl, sz) for lbl, sz in RESIZE_PRESETS], None, self._on_resize_preset)
        s_adv.addRow("Size Preset", self.cmb_rpreset)
        self.sp_rw = QSpinBox()
        self.sp_rw.setRange(0, 16000)
        self.sp_rw.setValue(1920)
        self.sp_rh = QSpinBox()
        self.sp_rh.setRange(0, 16000)
        self.sp_rh.setValue(1080)
        rw_box = QWidget()
        rw_box.setLayout(hbox(self.sp_rw, QLabel("×"), self.sp_rh, spacing=6))
        s_adv.addRow("W × H", rw_box)
        self.chk_aspect = QCheckBox("Keep Aspect Ratio")
        self.chk_aspect.setChecked(True)
        s_adv.addWidget(self.chk_aspect)

        self.ed_template = QLineEdit("{name}")
        self.ed_template.setToolTip("Tokens: {name}, {fmt}, {ext}, {w}, {h}, {index}, {date}")
        s_adv.addRow("Filename", self.ed_template)

        splitter.addWidget(right)
        splitter.setSizes([720, 360])
        root.addWidget(splitter, 1)

        # Single Sleek Action Footer
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        bot = QHBoxLayout(footer)
        bot.setContentsMargins(16, 10, 16, 10)
        bot.setSpacing(10)
        self.lbl_status = QLabel("Add images or folders to begin batch processing.")
        self.lbl_status.setObjectName("Hint")
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setFixedWidth(180)
        self.btn_cancel = button("Cancel", "stop", self._cancel, danger=True)
        self.btn_cancel.setEnabled(False)
        self.btn_run = button("Run Batch Pipeline", "play", self._run, primary=True)
        bot.addWidget(self.lbl_status, 1)
        bot.addWidget(self.progress)
        bot.addWidget(self.btn_cancel)
        bot.addWidget(self.btn_run)
        root.addWidget(footer)

        self._load_builtin_preset(0)

    def _set_running_ui(self, running: bool) -> None:
        self.btn_run.setEnabled(not running)
        self.btn_cancel.setEnabled(running)
        for w in (
            self.btn_add_files, self.btn_add_folder, self.btn_clear,
            self.cmb_preset, self.btn_save_preset, self.btn_load_preset,
            self.btn_add_step, self.btn_rm_step,
        ):
            w.setEnabled(not running)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if self._handle is None and event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        if self._handle is not None:
            event.ignore()
            return
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        self._enqueue_paths(paths)
        event.acceptProposedAction()

    def _enqueue_paths(self, paths: list[str]) -> None:
        found = collect_input_files(paths, recursive=True)
        existing = set(self._files)
        for f in found:
            if f not in existing:
                self._files.append(f)
                existing.add(f)
                r = self.table.rowCount()
                self.table.insertRow(r)
                self.table.setItem(r, 0, QTableWidgetItem(os.path.basename(f)))
                self.table.setItem(r, 1, QTableWidgetItem(os.path.dirname(f)))
                self.table.setItem(r, 2, QTableWidgetItem("Queued"))
                self.table.setItem(r, 3, QTableWidgetItem("—"))
        n = len(self._files)
        self.lbl_queue_badge.setText(f"{n} file{'s' if n != 1 else ''}")
        self.lbl_status.setText(f"{n} file(s) ready in queue.")

    def _add_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(self, "Add Images to Batch Queue", os.path.expanduser("~"))
        if files:
            self._enqueue_paths(files)

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Folder to Batch Convert", os.path.expanduser("~"))
        if folder:
            self._enqueue_paths([folder])

    def _clear_files(self) -> None:
        self._files.clear()
        self.table.setRowCount(0)
        self.lbl_queue_badge.setText("0 files")
        self.lbl_status.setText("Queue cleared.")

    def _refresh_step_list(self) -> None:
        self.step_list.clear()
        for i, st in enumerate(self._steps):
            self.step_list.addItem(QListWidgetItem(_human_step_label(i, st)))

    def _add_step(self) -> None:
        kind = self.cmb_add_step.currentData()
        defaults = {
            "remove_bg": {"mode": "ai"},
            "auto_trim": {"padding": 6},
            "resize": {"width": self.sp_rw.value(), "height": self.sp_rh.value(), "keep_aspect": True},
            "enhance": {"scale": 2, "preset": "photo"},
            "laser_prep": {"method": "floyd_steinberg", "threshold": 128},
            "trace_svg": {"mode": "silhouette", "threshold": 140},
        }
        self._steps.append(BatchStep(kind=kind, params=defaults.get(kind, {})))
        self._refresh_step_list()

    def _remove_step(self) -> None:
        row = self.step_list.currentRow()
        if 0 <= row < len(self._steps):
            self._steps.pop(row)
            self._refresh_step_list()

    def _on_resize_preset(self, sz) -> None:
        if sz is None:
            self.chk_resize.setChecked(False)
        else:
            self.chk_resize.setChecked(True)
            self.sp_rw.setValue(sz[0])
            self.sp_rh.setValue(sz[1])

    def _pick_outdir(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Select Output Folder", self.ed_outdir.text())
        if d:
            self.ed_outdir.setText(d)

    def _build_export_options(self) -> ExportOptions:
        return ExportOptions(
            format=self.cmb_fmt.currentData(),
            quality=self.sl_qual.int_value(),
            keep_metadata=self.chk_meta.isChecked(),
            color_profile=self.cmb_profile.currentData(),
            resize_enabled=self.chk_resize.isChecked(),
            width=self.sp_rw.value(),
            height=self.sp_rh.value(),
            keep_aspect=self.chk_aspect.isChecked(),
            naming_template=self.ed_template.text().strip() or "{name}",
        )

    def _apply_preset(self, preset: BatchPreset) -> None:
        self._steps = [BatchStep(s.kind, dict(s.params), s.enabled) for s in preset.steps]
        self._refresh_step_list()
        idx = self.cmb_fmt.findData(preset.export.format)
        if idx >= 0:
            self.cmb_fmt.setCurrentIndex(idx)
        self.sl_qual.setValue(preset.export.quality)
        self.chk_meta.setChecked(preset.export.keep_metadata)
        pidx = self.cmb_profile.findData(preset.export.color_profile)
        if pidx >= 0:
            self.cmb_profile.setCurrentIndex(pidx)
        self.chk_resize.setChecked(preset.export.resize_enabled)
        if preset.export.width:
            self.sp_rw.setValue(preset.export.width)
        if preset.export.height:
            self.sp_rh.setValue(preset.export.height)
        self.chk_aspect.setChecked(preset.export.keep_aspect)
        if preset.export.naming_template:
            self.ed_template.setText(preset.export.naming_template)

    def _load_builtin_preset(self, idx: int) -> None:
        if 0 <= idx < len(BUILTIN_PRESETS):
            self._apply_preset(BUILTIN_PRESETS[idx])

    def _save_preset(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save Batch Preset", "batch_preset.json", "JSON (*.json)")
        if path:
            p = BatchPreset(
                name=os.path.splitext(os.path.basename(path))[0],
                description="Custom",
                steps=self._steps,
                export=self._build_export_options(),
            )
            try:
                save_preset(p, path)
                self.lbl_status.setText(f"Saved preset: {os.path.basename(path)}")
            except Exception as exc:
                QMessageBox.warning(self, "Save Preset Failed", str(exc))

    def _load_preset_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Load Batch Preset", "", "JSON (*.json)")
        if path:
            try:
                self._apply_preset(load_preset(path))
                self.lbl_status.setText(f"Loaded preset: {os.path.basename(path)}")
            except Exception as exc:
                QMessageBox.warning(self, "Load Preset Failed", str(exc))

    def _apply_item_row(self, idx: int, res: BatchItemResult) -> None:
        if idx < self.table.rowCount():
            if res.ok:
                self.table.setItem(idx, 2, QTableWidgetItem(f"Done ({res.elapsed_sec:.1f}s)"))
                self.table.setItem(idx, 3, QTableWidgetItem(f"{os.path.basename(res.output_path)} ({res.output_bytes // 1024} KB)"))
            else:
                self.table.setItem(idx, 2, QTableWidgetItem("Failed"))
                self.table.setItem(idx, 3, QTableWidgetItem(res.error[:80]))

    def _run(self) -> None:
        if not self._files:
            QMessageBox.information(self, "Empty Queue", "Add files or a folder before running the batch.")
            return
        outdir = self.ed_outdir.text().strip()
        if not outdir:
            QMessageBox.warning(self, "Missing Output Folder", "Please select an output folder before running the batch.")
            return
        opts = self._build_export_options()
        steps = list(self._steps)
        files = list(self._files)

        self._set_running_ui(True)
        self.progress.setValue(0)
        for r in range(self.table.rowCount()):
            self.table.setItem(r, 2, QTableWidgetItem("Pending"))
            self.table.setItem(r, 3, QTableWidgetItem("—"))

        def _on_progress(frac: float, text: str) -> None:
            self.progress.setValue(int(round(frac * 100)))
            self.lbl_status.setText(text)

        def _on_done(results: list[BatchItemResult]) -> None:
            self._handle = None
            self._set_running_ui(False)
            self.progress.setValue(100)
            ok_cnt = 0
            for idx, res in enumerate(results):
                self._apply_item_row(idx, res)
                if res.ok:
                    ok_cnt += 1
            self.lbl_status.setText(f"Batch complete: {ok_cnt}/{len(results)} succeeded → {outdir}")

        def _on_cancelled() -> None:
            self._handle = None
            self._set_running_ui(False)
            for r in range(self.table.rowCount()):
                item = self.table.item(r, 2)
                if item and item.text() == "Pending":
                    self.table.setItem(r, 2, QTableWidgetItem("Cancelled"))
            self.lbl_status.setText("Batch cancelled.")

        def _on_error(msg: str) -> None:
            self._handle = None
            self._set_running_ui(False)
            QMessageBox.critical(self, "Batch Error", msg)

        item_idx = [0]

        def _on_item(res: BatchItemResult) -> None:
            idx = item_idx[0]
            item_idx[0] += 1
            self._itemUpdated.emit(idx, res)

        self._handle = self.tasks.run(
            run_batch,
            files,
            outdir,
            steps,
            opts,
            on_item=_on_item,
            label="Batch Processing",
            on_progress=_on_progress,
            on_done=_on_done,
            on_cancelled=_on_cancelled,
            on_error=_on_error,
        )

    def _cancel(self) -> None:
        if self._handle:
            self._handle.cancel()
            self.lbl_status.setText("Cancelling batch...")
