"""DaVinci Resolve-inspired Video Workspace: Media Bin, Preview Monitor, Multi-Track Timeline & Render."""

from __future__ import annotations

import os
import tempfile
from typing import Any

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.paths import user_config_dir
from lasercraft.core.render import qimage_from_rgba
from lasercraft.core.tasks import TaskManager
from lasercraft.io.formats import SUPPORTED_INPUT_EXTENSIONS, ExportOptions, export_image
from lasercraft.ui import icons, theme
from lasercraft.ui.tool_preview import get_tool_preview, preview_manager
from lasercraft.ui.widgets.common import (
    CollapsibleSection,
    ColorButton,
    SliderRow,
    button,
    combo,
    hbox,
    hint,
    section_title,
    separator,
    tool_button,
    vdivider,
)
from lasercraft.video import (
    AUDIO_EXTENSIONS,
    VIDEO_EXTENSIONS,
    AudioClip,
    FrameReaderCache,
    MediaAsset,
    VideoClip,
    VideoProject,
    export_video_project,
    probe_media,
    render_video_frame,
    video_codec_capabilities,
)


def _fmt_tc(sec: float) -> str:
    sec = max(0.0, float(sec))
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins:02d}:{rem:05.2f}"


class VideoMonitor(QWidget):
    """Clean letterboxed video preview monitor."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 200)
        self._qimg = None
        self._w = 1280
        self._h = 720

    def set_frame(self, rgba: np.ndarray | None, w: int, h: int) -> None:
        self._w = max(2, int(w))
        self._h = max(2, int(h))
        self._qimg = qimage_from_rgba(rgba, premultiplied=True) if rgba is not None else None
        self.update()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(pal.pasteboard))
        pad = 14.0
        aw = max(10.0, self.width() - pad * 2)
        ah = max(10.0, self.height() - pad * 2)
        scale = min(aw / self._w, ah / self._h)
        dw, dh = self._w * scale, self._h * scale
        dest = QRectF((self.width() - dw) * 0.5, (self.height() - dh) * 0.5, dw, dh)
        p.fillRect(dest, QColor("#0d0f14"))
        if self._qimg is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            p.drawImage(dest, self._qimg)
        else:
            p.setPen(QColor(pal.text_faint))
            p.drawText(dest, Qt.AlignmentFlag.AlignCenter, "Import media or add a Title / Canvas Graphic to start editing.")
        p.setPen(QPen(QColor(pal.border_strong), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(dest)
        p.end()


class VideoTimelineWidget(QWidget):
    """Multi-track interactive timeline supporting scrubbing, clip selection, moving, blade-splitting & right-edge trimming."""

    timeChanged = pyqtSignal(float)
    clipSelected = pyqtSignal(object)  # clip_id str or None
    clipSplitRequested = pyqtSignal(str, float)  # (clip_id, split_time_s)
    projectModified = pyqtSignal()

    GUTTER_W = 132
    RULER_H = 26
    TRACK_H = 38

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(165)
        self._project: VideoProject = VideoProject()
        self._time: float = 0.0
        self._px_per_sec: float = 64.0
        self._selected_id: str | None = None
        self._tool_mode: str = "select"  # "select" | "blade"
        self._drag_mode: str | None = None  # "scrub" | "move" | "trim_right"
        self._drag_clip_id: str | None = None
        self._drag_start_x: float = 0.0
        self._drag_orig_start: float = 0.0
        self._drag_orig_dur: float = 0.0
        self._clip_rects: list[tuple[QRectF, str, bool]] = []  # (rect, clip_id, is_audio)

    def set_tool_mode(self, mode: str) -> None:
        self._tool_mode = "blade" if mode == "blade" else "select"
        self.setCursor(
            Qt.CursorShape.SplitHCursor if self._tool_mode == "blade" else Qt.CursorShape.ArrowCursor
        )

    def set_project(self, project: VideoProject, selected_id: str | None = None) -> None:
        self._project = project
        self._selected_id = selected_id
        self._update_size()
        self.update()

    def set_time(self, t: float) -> None:
        self._time = max(0.0, float(t))
        self.update()

    def set_zoom(self, px_per_sec: float) -> None:
        self._px_per_sec = max(16.0, min(220.0, float(px_per_sec)))
        self._update_size()
        self.update()

    def _update_size(self) -> None:
        rows = len(self._project.video_tracks) + len(self._project.audio_tracks)
        h = max(150, self.RULER_H + rows * self.TRACK_H + 18)
        w = max(680, int(self.GUTTER_W + (self._project.total_duration() + 4.0) * self._px_per_sec))
        self.setMinimumSize(w, h)

    def _x_for_time(self, t: float) -> float:
        return self.GUTTER_W + max(0.0, t) * self._px_per_sec

    def _time_for_x(self, x: float) -> float:
        return max(0.0, (x - self.GUTTER_W) / max(1.0, self._px_per_sec))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        # Ruler click -> scrub playhead
        if pos.y() <= self.RULER_H and pos.x() >= self.GUTTER_W:
            self._drag_mode = "scrub"
            self._time = self._time_for_x(pos.x())
            self.timeChanged.emit(self._time)
            self.update()
            return

        # Hit test clips (topmost first)
        for rect, cid, _is_audio in reversed(self._clip_rects):
            if rect.contains(pos):
                if self._tool_mode == "blade":
                    t_cut = self._time_for_x(pos.x())
                    self._time = t_cut
                    self.timeChanged.emit(t_cut)
                    self.clipSplitRequested.emit(cid, t_cut)
                    return
                self._selected_id = cid
                self.clipSelected.emit(cid)
                clip = self._project.find_clip(cid)
                if clip is not None:
                    self._drag_clip_id = cid
                    self._drag_start_x = pos.x()
                    self._drag_orig_start = clip.start
                    self._drag_orig_dur = clip.duration
                    if abs(pos.x() - rect.right()) <= 8.0:
                        self._drag_mode = "trim_right"
                    else:
                        self._drag_mode = "move"
                self.update()
                return

        if pos.x() >= self.GUTTER_W:
            self._selected_id = None
            self.clipSelected.emit(None)
            self._drag_mode = "scrub"
            self._time = self._time_for_x(pos.x())
            self.timeChanged.emit(self._time)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        if self._drag_mode == "scrub":
            self._time = self._time_for_x(pos.x())
            self.timeChanged.emit(self._time)
            self.update()
        elif self._drag_mode == "move" and self._drag_clip_id:
            dt = (pos.x() - self._drag_start_x) / max(1.0, self._px_per_sec)
            self._project.move_clip(self._drag_clip_id, max(0.0, self._drag_orig_start + dt))
            self.projectModified.emit()
            self.update()
        elif self._drag_mode == "trim_right" and self._drag_clip_id:
            dt = (pos.x() - self._drag_start_x) / max(1.0, self._px_per_sec)
            self._project.trim_clip(self._drag_clip_id, new_duration=max(0.2, self._drag_orig_dur + dt))
            self.projectModified.emit()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_mode in ("move", "trim_right"):
            self._update_size()
            self.projectModified.emit()
        self._drag_mode = None
        self._drag_clip_id = None

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(pal.panel))
        self._clip_rects.clear()

        w = float(self.width())
        h = float(self.height())
        gw = float(self.GUTTER_W)
        rh = float(self.RULER_H)

        # Ruler
        p.fillRect(QRectF(0, 0, w, rh), QColor(pal.sidebar))
        p.setPen(QPen(QColor(pal.divider), 1.0))
        p.drawLine(QPointF(0, rh), QPointF(w, rh))
        p.drawLine(QPointF(gw, 0), QPointF(gw, h))

        f = QFont()
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor(pal.text_faint))
        p.drawText(QRectF(10, 0, gw - 14, rh), Qt.AlignmentFlag.AlignVCenter, "TRACKS")

        max_t = max(self._project.total_duration() + 2.0, (w - gw) / max(1.0, self._px_per_sec))
        step = 1.0 if self._px_per_sec >= 40 else 2.0
        t = 0.0
        while t <= max_t:
            tx = self._x_for_time(t)
            p.setPen(QPen(QColor(pal.border_strong), 1.0))
            p.drawLine(QPointF(tx, rh - 7), QPointF(tx, rh))
            p.setPen(QColor(pal.text_faint))
            p.drawText(QRectF(tx + 2, 2, 34, rh - 8), Qt.AlignmentFlag.AlignVCenter, f"{t:.0f}s")
            t += step

        # Build visual row list: Video tracks top-down (V2, V1), then Audio tracks (A1, A2...)
        rows: list[tuple[str, bool, int]] = []
        for idx in range(len(self._project.video_tracks) - 1, -1, -1):
            rows.append((self._project.video_tracks[idx], False, idx))
        for idx, name in enumerate(self._project.audio_tracks):
            rows.append((name, True, idx))

        for r_i, (label, is_audio, tr_idx) in enumerate(rows):
            ry = rh + r_i * self.TRACK_H
            p.setPen(QPen(QColor(pal.divider), 1.0))
            p.drawLine(QPointF(0, ry + self.TRACK_H), QPointF(w, ry + self.TRACK_H))
            p.setPen(QColor(pal.info if is_audio else pal.text_dim))
            p.drawText(QRectF(10, ry, gw - 14, self.TRACK_H), Qt.AlignmentFlag.AlignVCenter, label[:18])

            clips = [c for c in (self._project.audio_clips if is_audio else self._project.video_clips) if c.track_index == tr_idx]
            for clip in clips:
                x0 = self._x_for_time(clip.start)
                cw = max(14.0, clip.duration * self._px_per_sec)
                crect = QRectF(x0, ry + 4, cw, self.TRACK_H - 8)
                self._clip_rects.append((crect, clip.id, is_audio))
                is_sel = clip.id == self._selected_id

                if is_audio:
                    base_c = QColor("#0d9488")
                elif getattr(clip, "kind", "") == "title":
                    base_c = QColor("#8b5cf6")
                elif getattr(clip, "kind", "") == "image":
                    base_c = QColor("#d97706")
                else:
                    base_c = QColor("#2563eb")
                fill_c = QColor(base_c)
                fill_c.setAlpha(185 if is_sel else 125)
                p.setBrush(fill_c)
                p.setPen(QPen(QColor("#ffffff" if is_sel else base_c.lighter(135).name()), 1.8 if is_sel else 1.0))
                p.drawRoundedRect(crect, 5, 5)

                # Audio waveform peaks inside audio clips
                if is_audio and clip.asset_id and clip.asset_id in self._project.assets:
                    wf = self._project.assets[clip.asset_id].waveform
                    if wf:
                        wcol = QColor("#ffffff")
                        wcol.setAlpha(90)
                        p.setPen(QPen(wcol, 1.2))
                        mid_y = crect.center().y()
                        half_h = crect.height() * 0.36
                        for wi, peak in enumerate(wf):
                            wx = crect.left() + 4 + (wi / max(1, len(wf) - 1)) * max(1.0, crect.width() - 8)
                            ph = peak * half_h
                            p.drawLine(QPointF(wx, mid_y - ph), QPointF(wx, mid_y + ph))

                # Clip name
                p.setPen(QColor("#ffffff"))
                p.drawText(crect.adjusted(6, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, clip.name[:24])

        # Playhead
        px = self._x_for_time(self._time)
        p.setPen(QPen(QColor(pal.danger), 1.8))
        p.drawLine(QPointF(px, 0), QPointF(px, h))
        head = QPolygonF([QPointF(px - 6, 0), QPointF(px + 6, 0), QPointF(px + 6, 8), QPointF(px, 14), QPointF(px - 6, 8)])
        p.setBrush(QColor(pal.danger))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(head)
        p.end()


class VideoRenderDialog(QDialog):
    """Focused export dialog for Video Workspace (MP4 / MOV / WebM + Codec Capabilities)."""

    def __init__(self, project: VideoProject, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Render Video")
        self.resize(420, 320)
        self.project = project
        caps = video_codec_capabilities()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 14)
        lay.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self.cmb_fmt = combo([("MP4 (H.264 / AAC)", "mp4"), ("MOV (QuickTime)", "mov"), ("WebM (VP9 / Opus)", "webm")], "mp4")
        form.addRow("Format", self.cmb_fmt)

        self.cmb_res = combo([
            (f"Project ({project.width} × {project.height})", (project.width, project.height)),
            ("1080p Full HD (1920 × 1080)", (1920, 1080)),
            ("720p HD (1280 × 720)", (1280, 720)),
            ("480p SD (854 × 480)", (854, 480)),
        ], (project.width, project.height))
        form.addRow("Resolution", self.cmb_res)

        self.cmb_fps = combo([("24 fps", 24.0), ("30 fps", 30.0), ("60 fps", 60.0)], project.fps if project.fps in (24.0, 30.0, 60.0) else 30.0)
        form.addRow("Frame Rate", self.cmb_fps)

        self.cmb_qual = combo([("Fast", "veryfast"), ("Balanced", "medium"), ("High Quality", "slow")], "medium")
        form.addRow("Quality Preset", self.cmb_qual)

        self.sp_bitrate = QSpinBox()
        self.sp_bitrate.setRange(500, 50000)
        self.sp_bitrate.setSingleStep(500)
        self.sp_bitrate.setValue(5000)
        self.sp_bitrate.setSuffix(" kbps")
        form.addRow("Bitrate", self.sp_bitrate)
        lay.addLayout(form)

        self.chk_audio = QCheckBox("Include Audio Tracks")
        self.chk_audio.setChecked(caps["audio_mix"])
        self.chk_audio.setEnabled(caps["audio_mix"])
        lay.addWidget(self.chk_audio)

        cap_lbl = hint(caps["summary"])
        cap_lbl.setWordWrap(True)
        lay.addWidget(cap_lbl)

        lay.addStretch(1)
        lay.addLayout(hbox(
            button("Cancel", on_click=self.reject),
            button("Render & Save...", "export", self.accept, primary=True),
            spacing=8,
        ))


class VideoWorkspace(QWidget):
    """DaVinci Resolve-inspired Video Editing workspace."""

    exported = pyqtSignal(str)

    def __init__(self, tasks: TaskManager | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self.project: VideoProject = VideoProject()
        self._cache = FrameReaderCache()
        self._time: float = 0.0
        self._selected_clip_id: str | None = None
        self._playing: bool = False
        self._syncing: bool = False
        self.tool_buttons: dict[str, QToolButton] = {}

        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._on_tick)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Compact Left Video Tool Strip (unified 44px rail with interactive hover previews)
        self.tool_strip = self._build_tool_strip()
        root.addWidget(self.tool_strip)

        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.setHandleWidth(2)

        # ==================== Top 3-Pane Row: Media Bin | Monitor | Clip Inspector ====================
        top_split = QSplitter(Qt.Orientation.Horizontal)
        top_split.setHandleWidth(2)

        # 1. Media Library Bin
        bin_w = QWidget()
        bin_w.setObjectName("InspectorPane")
        bin_w.setMinimumWidth(205)
        bin_w.setMaximumWidth(310)
        blay = QVBoxLayout(bin_w)
        blay.setContentsMargins(10, 10, 10, 10)
        blay.setSpacing(6)
        blay.addWidget(section_title("Media Library"))
        blay.addLayout(hbox(
            button("Import", "import", self.import_media_dialog, primary=True),
            button("Title", "text", self.add_title_clip),
            spacing=4,
        ))
        blay.addWidget(button("Add Canvas Graphic", "image", self.import_active_canvas_graphic))
        self.media_list = QListWidget()
        self.media_list.setObjectName("BorderedList")
        self.media_list.itemDoubleClicked.connect(self._add_selected_asset_to_timeline)
        blay.addWidget(self.media_list, 1)
        blay.addWidget(button("Add to Timeline", "plus", self._add_selected_asset_to_timeline))
        top_split.addWidget(bin_w)

        # 2. Preview Monitor + Transport Bar
        mon_w = QWidget()
        mlay = QVBoxLayout(mon_w)
        mlay.setContentsMargins(0, 0, 0, 0)
        mlay.setSpacing(0)
        self.monitor = VideoMonitor()
        mlay.addWidget(self.monitor, 1)

        tbar = QFrame()
        tbar.setObjectName("InspectorHeader")
        tbar.setFixedHeight(36)
        tbl = QHBoxLayout(tbar)
        tbl.setContentsMargins(10, 0, 10, 0)
        tbl.setSpacing(6)

        self.btn_start = tool_button("skip_start", "Jump to Start", lambda: self.set_time(0.0), size=14)
        self.btn_play = tool_button("play", "Play / Pause", self.toggle_play, size=15)
        self.btn_end = tool_button("skip_end", "Jump to End", lambda: self.set_time(self.project.total_duration()), size=14)
        for b in (self.btn_start, self.btn_play, self.btn_end):
            b.setFixedSize(26, 26)
            tbl.addWidget(b)

        self.lbl_tc = QLabel("00:00.00 / 00:04.00")
        self.lbl_tc.setObjectName("StatusMono")
        tbl.addWidget(self.lbl_tc)
        tbl.addStretch(1)
        self.btn_render = button("Render Video", "export", self.open_render_dialog, primary=True)
        self.btn_render.setFixedHeight(26)
        tbl.addWidget(self.btn_render)
        mlay.addWidget(tbar)
        top_split.addWidget(mon_w)

        # 3. Contextual Clip Inspector
        insp_scroll = QScrollArea()
        insp_scroll.setObjectName("InspectorPane")
        insp_scroll.setWidgetResizable(True)
        insp_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        insp_scroll.setFrameShape(QFrame.Shape.NoFrame)
        insp_scroll.setMinimumWidth(292)
        insp_scroll.setMaximumWidth(370)
        insp_body = QWidget()
        ilay = QVBoxLayout(insp_body)
        ilay.setContentsMargins(8, 8, 8, 8)
        ilay.setSpacing(8)

        self.lbl_clip_title = section_title("No Clip Selected")
        ilay.addWidget(self.lbl_clip_title)

        # Timing & Speed
        self.sec_timing = CollapsibleSection("Clip Timing & Speed", True)
        self.sp_start = QDoubleSpinBox()
        self.sp_start.setRange(0.0, 3600.0)
        self.sp_start.setSingleStep(0.1)
        self.sp_start.setSuffix(" s")
        self.sp_start.valueChanged.connect(self._on_clip_edited)
        self.sp_dur = QDoubleSpinBox()
        self.sp_dur.setRange(0.15, 3600.0)
        self.sp_dur.setSingleStep(0.1)
        self.sp_dur.setSuffix(" s")
        self.sp_dur.valueChanged.connect(self._on_clip_edited)
        self.sp_speed = QDoubleSpinBox()
        self.sp_speed.setRange(0.25, 4.0)
        self.sp_speed.setSingleStep(0.25)
        self.sp_speed.setSuffix("×")
        self.sp_speed.setValue(1.0)
        self.sp_speed.valueChanged.connect(self._on_clip_edited)
        self.sec_timing.addRow("Start", self.sp_start)
        self.sec_timing.addRow("Duration", self.sp_dur)
        self.sec_timing.addRow("Speed", self.sp_speed)
        ilay.addWidget(self.sec_timing)

        # Video Transform, Transitions & Keyframes
        self.sec_vprops = CollapsibleSection("Transform & Transitions", True)
        self.sl_opacity = SliderRow("Opacity", 0, 100, 100, suffix="%")
        self.sl_scale = SliderRow("Scale", 10, 300, 100, suffix="%")
        self.sl_posx = SliderRow("Pos X", -1200, 1200, 0, suffix=" px")
        self.sl_posy = SliderRow("Pos Y", -1200, 1200, 0, suffix=" px")
        for sl in (self.sl_opacity, self.sl_scale, self.sl_posx, self.sl_posy):
            self.sec_vprops.addWidget(sl)
            sl.valueChanged.connect(self._on_clip_edited)
        self.btn_key_clip = button("Keyframe Clip Transform", "keyframe", self.keyframe_selected_clip)
        self.sec_vprops.addWidget(self.btn_key_clip)

        self.cmb_tin = combo([("None", "none"), ("Fade In", "fade"), ("Dissolve", "dissolve"), ("Wipe Left", "wipe_left"), ("Slide Up", "slide_up")], "none", self._on_clip_edited)
        self.cmb_tout = combo([("None", "none"), ("Fade Out", "fade")], "none", self._on_clip_edited)
        self.sec_vprops.addRow("Transition In", self.cmb_tin)
        self.sec_vprops.addRow("Transition Out", self.cmb_tout)
        ilay.addWidget(self.sec_vprops)

        # Contextual Title Editor (shown only for title clips)
        self.sec_title = CollapsibleSection("Title Overlay", True)
        self.ed_title_txt = QLineEdit("LaserCraft Title")
        self.ed_title_txt.textChanged.connect(self._on_clip_edited)
        self.sp_title_sz = QSpinBox()
        self.sp_title_sz.setRange(14, 180)
        self.sp_title_sz.setValue(56)
        self.sp_title_sz.setSuffix(" px")
        self.sp_title_sz.valueChanged.connect(self._on_clip_edited)
        self.col_title = ColorButton("#FFFFFF")
        self.col_title.colorChanged.connect(lambda _c: self._on_clip_edited())
        self.sec_title.addRow("Text", self.ed_title_txt)
        self.sec_title.addRow("Font Size", self.sp_title_sz)
        self.sec_title.addRow("Color", self.col_title)
        ilay.addWidget(self.sec_title)

        # Collapsible Basic Color Correction
        self.sec_color = CollapsibleSection("Color Correction", False)
        self.sl_cb_bright = SliderRow("Brightness", -100, 100, 0)
        self.sl_cb_cont = SliderRow("Contrast", -100, 100, 0)
        self.sl_cb_sat = SliderRow("Saturation", -100, 100, 0)
        self.sl_cb_temp = SliderRow("Temp", -100, 100, 0)
        for sl in (self.sl_cb_bright, self.sl_cb_cont, self.sl_cb_sat, self.sl_cb_temp):
            self.sec_color.addWidget(sl)
            sl.valueChanged.connect(self._on_clip_edited)
        ilay.addWidget(self.sec_color)

        # Audio Settings
        self.sec_audio = CollapsibleSection("Audio", True)
        self.sl_vol = SliderRow("Volume", 0, 200, 100, suffix="%")
        self.sl_vol.valueChanged.connect(self._on_clip_edited)
        self.chk_mute = QCheckBox("Mute Clip")
        self.chk_mute.toggled.connect(self._on_clip_edited)
        self.sp_fade_in = QDoubleSpinBox()
        self.sp_fade_in.setRange(0.0, 10.0)
        self.sp_fade_in.setSingleStep(0.1)
        self.sp_fade_in.setSuffix(" s")
        self.sp_fade_in.valueChanged.connect(self._on_clip_edited)
        self.sp_fade_out = QDoubleSpinBox()
        self.sp_fade_out.setRange(0.0, 10.0)
        self.sp_fade_out.setSingleStep(0.1)
        self.sp_fade_out.setSuffix(" s")
        self.sp_fade_out.valueChanged.connect(self._on_clip_edited)
        self.sec_audio.addWidget(self.sl_vol)
        self.sec_audio.addWidget(self.chk_mute)
        self.sec_audio.addRow("Fade In", self.sp_fade_in)
        self.sec_audio.addRow("Fade Out", self.sp_fade_out)
        ilay.addWidget(self.sec_audio)

        ilay.addStretch(1)
        insp_scroll.setWidget(insp_body)
        top_split.addWidget(insp_scroll)

        top_split.setStretchFactor(0, 0)
        top_split.setStretchFactor(1, 1)
        top_split.setStretchFactor(2, 0)
        top_split.setSizes([220, 730, 318])
        vsplit.addWidget(top_split)

        # ==================== Bottom: Multi-Track Timeline ====================
        tl_box = QWidget()
        tll = QVBoxLayout(tl_box)
        tll.setContentsMargins(0, 0, 0, 0)
        tll.setSpacing(0)

        tl_bar = QFrame()
        tl_bar.setObjectName("InspectorSubHeader")
        tl_bar.setFixedHeight(32)
        tlbl = QHBoxLayout(tl_bar)
        tlbl.setContentsMargins(10, 0, 10, 0)
        tlbl.setSpacing(6)
        tlbl.addWidget(section_title("Timeline"))
        tlbl.addWidget(vdivider(14))
        tlbl.addWidget(button("Split", "split_clip", self.split_selected_clip))
        tlbl.addWidget(button("Delete", "trash", self.delete_selected_clip))
        tlbl.addWidget(vdivider(14))
        tlbl.addWidget(button("+ Video Track", "film", self.add_video_track, tertiary=True))
        tlbl.addWidget(button("+ Audio Track", "audio", self.add_audio_track, tertiary=True))
        tlbl.addStretch(1)
        tlbl.addWidget(tool_button("minus", "Zoom Out Timeline", lambda: self.timeline.set_zoom(self.timeline._px_per_sec * 0.78), size=13))
        tlbl.addWidget(tool_button("plus", "Zoom In Timeline", lambda: self.timeline.set_zoom(self.timeline._px_per_sec * 1.28), size=13))
        tll.addWidget(tl_bar)

        tl_scroll = QScrollArea()
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.timeline = VideoTimelineWidget()
        self.timeline.timeChanged.connect(self.set_time)
        self.timeline.clipSelected.connect(self.select_clip)
        self.timeline.clipSplitRequested.connect(self._split_clip_at)
        self.timeline.projectModified.connect(self._on_timeline_modified)
        tl_scroll.setWidget(self.timeline)
        tll.addWidget(tl_scroll, 1)
        vsplit.addWidget(tl_box)

        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 2)
        vsplit.setSizes([450, 230])
        root.addWidget(vsplit, 1)
        self._sync_inspector()

    def _build_tool_strip(self) -> QWidget:
        class _AccentStrip(QWidget):
            def paintEvent(self_s, ev):
                super().paintEvent(ev)
                p = QPainter(self_s)
                p.fillRect(QRectF(0, 0, float(self_s.width()), 2.0), QColor("#0ea5e9"))
                p.end()

        strip = _AccentStrip(self)
        strip.setObjectName("ToolRailSurface")
        strip.setFixedWidth(44)
        lay = QVBoxLayout(strip)
        lay.setContentsMargins(5, 8, 5, 8)
        lay.setSpacing(4)

        pmgr = preview_manager()

        def _add_btn(spec_id: str, on_click, *, checkable: bool = False, checked: bool = False) -> QToolButton:
            spec = get_tool_preview(spec_id)
            b = QToolButton(strip)
            b.setIcon(icons.icon(spec.icon))
            b.setIconSize(QSize(17, 17))
            b.setFixedSize(32, 32)
            b.setCheckable(checkable)
            b.setChecked(checked)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(on_click)
            pmgr.attach(b, spec)
            lay.addWidget(b, 0, Qt.AlignmentFlag.AlignHCenter)
            self.tool_buttons[spec_id] = b
            return b

        _add_btn("video:select", lambda _=False: self.set_edit_tool("select"), checkable=True, checked=True)
        _add_btn("video:blade", lambda _=False: self.set_edit_tool("blade", split_now=True), checkable=True, checked=False)
        lay.addSpacing(3)
        lay.addWidget(separator())
        lay.addSpacing(3)
        _add_btn("video:import", lambda _=False: self.import_media_dialog())
        _add_btn("video:title", lambda _=False: self.add_title_clip())
        _add_btn("video:canvas", lambda _=False: self.import_active_canvas_graphic())
        lay.addSpacing(3)
        lay.addWidget(separator())
        lay.addSpacing(3)
        _add_btn("video:transition", lambda _=False: self._quick_focus_transition())
        _add_btn("video:color", lambda _=False: self._quick_focus_section(self.sec_color))
        _add_btn("video:audio", lambda _=False: self._quick_focus_section(self.sec_audio))
        lay.addStretch(1)
        return strip

    def set_edit_tool(self, mode: str, *, split_now: bool = False) -> None:
        is_blade = mode == "blade"
        self.timeline.set_tool_mode("blade" if is_blade else "select")
        b_sel = self.tool_buttons.get("video:select")
        b_bld = self.tool_buttons.get("video:blade")
        if b_sel is not None:
            b_sel.setChecked(not is_blade)
        if b_bld is not None:
            b_bld.setChecked(is_blade)
        if is_blade and split_now:
            # If the playhead is currently inside the selected clip, split it immediately too
            self.split_selected_clip()

    def _split_clip_at(self, clip_id: str, t_sec: float) -> None:
        res = self.project.split_clip(clip_id, t_sec)
        if res is not None:
            self._selected_clip_id = res[1].id
            self._persist()
            self.refresh_all()

    def _quick_focus_transition(self) -> None:
        clip = self.project.find_clip(self._selected_clip_id)
        if isinstance(clip, VideoClip) and clip.transition_in == "none":
            clip.transition_in = "fade"
            clip.transition_out = "fade"
            self._persist()
            self._sync_inspector()
            self.render_preview()
        self._quick_focus_section(self.sec_vprops)

    def _quick_focus_section(self, sec: CollapsibleSection) -> None:
        if sec.isVisible():
            sec.setExpanded(True)

    # ------------------------------------------------------------------
    # Document Binding & Persistence
    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.stop_play()
        self.ctrl = ctrl
        if ctrl is not None and getattr(ctrl.doc, "video_data", None):
            self.project = VideoProject.from_dict(ctrl.doc.video_data)
        elif ctrl is not None:
            self.project = VideoProject(width=max(320, min(1920, ctrl.doc.width)), height=max(240, min(1080, ctrl.doc.height)))
        else:
            self.project = VideoProject()
        self._selected_clip_id = self.project.video_clips[0].id if self.project.video_clips else None
        self._time = 0.0
        self.refresh_all()

    def _persist(self) -> None:
        if self.ctrl is not None:
            self.ctrl.doc.video_data = self.project.to_dict()

    def refresh_all(self) -> None:
        self.media_list.clear()
        for asset in self.project.assets.values():
            tag = {"video": "VID", "image": "IMG", "audio": "AUD"}.get(asset.kind, "MED")
            item = QListWidgetItem(f"[{tag}] {asset.name} ({asset.duration:.1f}s)")
            item.setData(Qt.ItemDataRole.UserRole, asset.id)
            self.media_list.addItem(item)
        self.timeline.set_project(self.project, self._selected_clip_id)
        self.timeline.set_time(self._time)
        self._sync_inspector()
        self.render_preview()

    def _on_timeline_modified(self) -> None:
        self._persist()
        self._sync_inspector()
        self.render_preview()

    # ------------------------------------------------------------------
    # Media & Timeline Operations
    # ------------------------------------------------------------------
    def import_media_path(self, path: str, *, auto_add: bool = True) -> MediaAsset:
        asset = probe_media(path)
        self.project.add_asset(asset)
        if auto_add:
            self.add_asset_to_timeline(asset.id)
        else:
            self._persist()
            self.refresh_all()
        return asset

    def import_media_dialog(self) -> None:
        exts = " ".join(f"*{e}" for e in sorted(VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | SUPPORTED_INPUT_EXTENSIONS))
        files, _ = QFileDialog.getOpenFileNames(self, "Import Video, Audio, or Image", os.path.expanduser("~"), f"Media ({exts});;All Files (*)")
        for p in files:
            try:
                self.import_media_path(p, auto_add=True)
            except Exception as exc:
                QMessageBox.warning(self, "Import Failed", f"Could not import {os.path.basename(p)}:\n{exc}")

    def import_active_canvas_graphic(self) -> VideoClip | None:
        """Cross-workspace bridge: capture the current LaserCraft document as a crisp RGBA overlay clip."""
        if not self.ctrl:
            return None
        comp = self.ctrl.doc.composite()
        cache_dir = os.path.join(user_config_dir(), "video_overlays")
        os.makedirs(cache_dir, exist_ok=True)
        out_path = os.path.join(cache_dir, f"{self.ctrl.doc.name}_{self.ctrl.doc.id}.png")
        export_image(comp, out_path, ExportOptions(format="PNG"))
        asset = probe_media(out_path)
        asset.name = f"{self.ctrl.doc.name} (Graphic)"
        self.project.add_asset(asset)
        has_v1 = any(c.track_index == 0 for c in self.project.video_clips)
        track = min(1, len(self.project.video_tracks) - 1) if has_v1 else 0
        clip = self.add_asset_to_timeline(asset.id, track_index=track)
        return clip if isinstance(clip, VideoClip) else None

    def add_asset_to_timeline(self, asset_id: str, track_index: int | None = None) -> VideoClip | AudioClip | None:
        asset = self.project.assets.get(asset_id)
        if not asset:
            return None
        if asset.kind == "audio":
            tr = 0 if track_index is None else track_index
            st = self.project.next_free_time(tr, is_audio=True)
            ac = AudioClip(asset_id=asset.id, name=asset.name, track_index=tr, start=st, duration=asset.duration)
            self.project.audio_clips.append(ac)
            self._selected_clip_id = ac.id
            self._persist()
            self.refresh_all()
            return ac
        tr = (1 if (asset.kind == "image" and len(self.project.video_tracks) > 1 and any(c.track_index == 0 for c in self.project.video_clips)) else 0) if track_index is None else track_index
        st = self.project.next_free_time(tr, is_audio=False)
        vc = VideoClip(asset_id=asset.id, name=asset.name, kind=asset.kind, track_index=tr, start=st, duration=asset.duration)
        self.project.video_clips.append(vc)
        self._selected_clip_id = vc.id
        self._persist()
        self.refresh_all()
        return vc

    def _add_selected_asset_to_timeline(self) -> None:
        item = self.media_list.currentItem()
        if item is not None:
            aid = item.data(Qt.ItemDataRole.UserRole)
            if aid:
                self.add_asset_to_timeline(aid)

    def add_title_clip(self, text: str = "LaserCraft Title") -> VideoClip:
        tr = min(1, len(self.project.video_tracks) - 1)
        vc = VideoClip(
            name="Title",
            kind="title",
            track_index=tr,
            start=self._time,
            duration=3.0,
            title_text=text,
            transition_in="fade",
            transition_out="fade",
        )
        self.project.video_clips.append(vc)
        self._selected_clip_id = vc.id
        self._persist()
        self.refresh_all()
        return vc

    def split_selected_clip(self) -> bool:
        if not self._selected_clip_id:
            return False
        res = self.project.split_clip(self._selected_clip_id, self._time)
        if res is None:
            return False
        self._selected_clip_id = res[1].id
        self._persist()
        self.refresh_all()
        return True

    def delete_selected_clip(self) -> bool:
        if not self._selected_clip_id:
            return False
        ok = self.project.delete_clip(self._selected_clip_id)
        if ok:
            self._selected_clip_id = None
            self._persist()
            self.refresh_all()
        return ok

    def add_video_track(self) -> None:
        n = len(self.project.video_tracks) + 1
        self.project.video_tracks.append(f"V{n} Track")
        self._persist()
        self.refresh_all()

    def add_audio_track(self) -> None:
        n = len(self.project.audio_tracks) + 1
        self.project.audio_tracks.append(f"A{n} Audio")
        self._persist()
        self.refresh_all()

    def select_clip(self, clip_id: str | None) -> None:
        self._selected_clip_id = clip_id
        self._sync_inspector()
        self.timeline.set_project(self.project, clip_id)

    def keyframe_selected_clip(self) -> None:
        clip = self.project.find_clip(self._selected_clip_id)
        if not isinstance(clip, VideoClip):
            return
        local_t = max(0.0, self._time - clip.start)
        clip.set_keyframe("opacity", local_t, self.sl_opacity.value())
        clip.set_keyframe("scale", local_t, self.sl_scale.value())
        clip.set_keyframe("pos_x", local_t, self.sl_posx.value())
        clip.set_keyframe("pos_y", local_t, self.sl_posy.value())
        self._persist()
        self.render_preview()

    # ------------------------------------------------------------------
    # Inspector Sync
    # ------------------------------------------------------------------
    def _sync_inspector(self) -> None:
        self._syncing = True
        clip = self.project.find_clip(self._selected_clip_id)
        if clip is None:
            self.lbl_clip_title.setText("No Clip Selected")
            for sec in (self.sec_timing, self.sec_vprops, self.sec_title, self.sec_color, self.sec_audio):
                sec.setVisible(False)
            self._syncing = False
            return

        self.lbl_clip_title.setText(f"Clip: {clip.name}")
        self.sec_timing.setVisible(True)
        self.sp_start.setValue(clip.start)
        self.sp_dur.setValue(clip.duration)
        self.sp_speed.setValue(clip.speed)

        if isinstance(clip, VideoClip):
            local_t = max(0.0, self._time - clip.start)
            self.sec_vprops.setVisible(True)
            self.sl_opacity.setValue(clip.eval_prop("opacity", local_t))
            self.sl_scale.setValue(clip.eval_prop("scale", local_t))
            self.sl_posx.setValue(clip.eval_prop("pos_x", local_t))
            self.sl_posy.setValue(clip.eval_prop("pos_y", local_t))
            self.cmb_tin.setCurrentIndex(max(0, self.cmb_tin.findData(clip.transition_in)))
            self.cmb_tout.setCurrentIndex(max(0, self.cmb_tout.findData(clip.transition_out)))

            is_title = clip.kind == "title"
            self.sec_title.setVisible(is_title)
            if is_title:
                self.ed_title_txt.setText(clip.title_text)
                self.sp_title_sz.setValue(clip.title_size)
                self.col_title.setColor(clip.title_color)

            self.sec_color.setVisible(not is_title)
            self.sl_cb_bright.setValue(clip.color.brightness)
            self.sl_cb_cont.setValue(clip.color.contrast)
            self.sl_cb_sat.setValue(clip.color.saturation)
            self.sl_cb_temp.setValue(clip.color.temperature)

            has_aud = clip.kind == "video"
            self.sec_audio.setVisible(has_aud)
            self.sp_fade_in.setVisible(False)
            self.sp_fade_out.setVisible(False)
            if has_aud:
                self.sl_vol.setValue(clip.volume)
                self.chk_mute.setChecked(clip.muted)
        else:
            self.sec_vprops.setVisible(False)
            self.sec_title.setVisible(False)
            self.sec_color.setVisible(False)
            self.sec_audio.setVisible(True)
            self.sp_fade_in.setVisible(True)
            self.sp_fade_out.setVisible(True)
            self.sl_vol.setValue(clip.volume)
            self.chk_mute.setChecked(clip.muted)
            self.sp_fade_in.setValue(clip.fade_in)
            self.sp_fade_out.setValue(clip.fade_out)
        self._syncing = False

    def _on_clip_edited(self, *_args) -> None:
        if self._syncing:
            return
        clip = self.project.find_clip(self._selected_clip_id)
        if clip is None:
            return
        clip.start = self.sp_start.value()
        clip.duration = self.sp_dur.value()
        clip.speed = self.sp_speed.value()
        if isinstance(clip, VideoClip):
            clip.opacity = self.sl_opacity.value()
            clip.scale = self.sl_scale.value()
            clip.pos_x = self.sl_posx.value()
            clip.pos_y = self.sl_posy.value()
            clip.transition_in = self.cmb_tin.currentData() or "none"
            clip.transition_out = self.cmb_tout.currentData() or "none"
            if clip.kind == "title":
                clip.title_text = self.ed_title_txt.text()
                clip.title_size = self.sp_title_sz.value()
                clip.title_color = self.col_title.color() or "#FFFFFF"
            else:
                clip.color.brightness = self.sl_cb_bright.value()
                clip.color.contrast = self.sl_cb_cont.value()
                clip.color.saturation = self.sl_cb_sat.value()
                clip.color.temperature = self.sl_cb_temp.value()
            if clip.kind == "video":
                clip.volume = self.sl_vol.value()
                clip.muted = self.chk_mute.isChecked()
        else:
            clip.volume = self.sl_vol.value()
            clip.muted = self.chk_mute.isChecked()
            clip.fade_in = self.sp_fade_in.value()
            clip.fade_out = self.sp_fade_out.value()
        self._persist()
        self.timeline.update()
        self.render_preview()

    # ------------------------------------------------------------------
    # Playback & Rendering
    # ------------------------------------------------------------------
    def set_time(self, t: float) -> None:
        self._time = max(0.0, min(self.project.total_duration(), float(t)))
        self.timeline.set_time(self._time)
        self.lbl_tc.setText(f"{_fmt_tc(self._time)} / {_fmt_tc(self.project.total_duration())}")
        self.render_preview()

    def render_preview(self) -> None:
        self.lbl_tc.setText(f"{_fmt_tc(self._time)} / {_fmt_tc(self.project.total_duration())}")
        if not self.project.video_clips:
            self.monitor.set_frame(None, self.project.width, self.project.height)
            return
        scale = min(1.0, 640.0 / max(self.project.width, self.project.height, 1))
        rgba = render_video_frame(self.project, self._time, scale=scale, reader_cache=self._cache)
        self.monitor.set_frame(rgba, self.project.width, self.project.height)

    def toggle_play(self) -> None:
        if self._playing:
            self.stop_play()
        else:
            self.start_play()

    def start_play(self) -> None:
        self._playing = True
        self.btn_play.setIcon(icons.icon("pause"))
        self._play_timer.start(max(20, int(round(1000.0 / max(1.0, min(30.0, self.project.fps))))))

    def stop_play(self) -> None:
        self._playing = False
        self._play_timer.stop()
        self.btn_play.setIcon(icons.icon("play"))

    def _on_tick(self) -> None:
        dt = 1.0 / max(1.0, min(30.0, self.project.fps))
        nxt = self._time + dt
        if nxt > self.project.total_duration():
            nxt = 0.0
        self.set_time(nxt)

    def open_render_dialog(self) -> None:
        self.stop_play()
        dlg = VideoRenderDialog(self.project, self)
        if not dlg.exec():
            return
        fmt = dlg.cmb_fmt.currentData() or "mp4"
        w, h = dlg.cmb_res.currentData()
        fps = float(dlg.cmb_fps.currentData() or 30.0)
        qual = dlg.cmb_qual.currentData() or "medium"
        bitrate = dlg.sp_bitrate.value()
        inc_aud = dlg.chk_audio.isChecked()
        stem = self.ctrl.doc.name if self.ctrl else "video_project"
        out_path, _ = QFileDialog.getSaveFileName(self, f"Export {fmt.upper()}", os.path.expanduser(f"~/{stem}.{fmt}"), f"{fmt.upper()} (*.{fmt})")
        if not out_path:
            return
        if not out_path.lower().endswith(f".{fmt}"):
            out_path += f".{fmt}"
        try:
            export_video_project(
                self.project,
                out_path,
                fmt=fmt,
                width=w,
                height=h,
                fps=fps,
                bitrate_kbps=bitrate,
                quality_preset=qual,
                include_audio=inc_aud,
            )
            self.exported.emit(out_path)
        except Exception as exc:
            QMessageBox.critical(self, "Video Render Failed", str(exc))

    def shutdown(self) -> None:
        self.stop_play()
        self._cache.close()
