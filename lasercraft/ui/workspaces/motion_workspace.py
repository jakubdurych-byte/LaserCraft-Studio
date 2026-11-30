"""After Effects-inspired Motion Graphics Workspace: Composition Viewport, Keyframes, Motion Paths & Timeline."""

from __future__ import annotations

import os
from typing import Any

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPixmap, QPolygonF
from PyQt6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.render import qimage_from_rgba
from lasercraft.core.tasks import TaskManager
from lasercraft.motion import (
    ANIM_PROPERTIES,
    EASINGS,
    MotionComposition,
    export_animation_gif,
    export_animation_video,
    export_animation_webp,
    export_png_sequence,
    render_motion_frame,
)
from lasercraft.ui import icons, theme
from lasercraft.ui.tool_preview import get_tool_preview, preview_manager
from lasercraft.ui.widgets.common import (
    CollapsibleSection,
    button,
    combo,
    hbox,
    hint,
    section_title,
    separator,
    tool_button,
    vdivider,
)


def _fmt_timecode(sec: float) -> str:
    sec = max(0.0, float(sec))
    mins = int(sec // 60)
    rem = sec - mins * 60
    return f"{mins:02d}:{rem:05.2f}"


class MotionViewport(QWidget):
    """Live composition monitor with optional motion path trajectory overlay."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 220)
        self._qimg = None
        self._doc_w: int = 1920
        self._doc_h: int = 1080
        self._motion_path: list[tuple[float, float]] = []
        self.show_motion_path: bool = True

    def set_frame(self, rgba: np.ndarray | None, doc_w: int, doc_h: int, motion_path: list[tuple[float, float]] | None = None) -> None:
        self._doc_w = max(1, int(doc_w))
        self._doc_h = max(1, int(doc_h))
        self._qimg = qimage_from_rgba(rgba, premultiplied=True) if rgba is not None else None
        self._motion_path = motion_path or []
        self.update()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(pal.pasteboard))

        if self._qimg is None:
            p.setPen(QColor(pal.text_dim))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Open or create a document to animate layers in Motion Studio.")
            p.end()
            return

        pad = 18.0
        avail_w = max(10.0, self.width() - pad * 2)
        avail_h = max(10.0, self.height() - pad * 2)
        scale = min(avail_w / self._doc_w, avail_h / self._doc_h)
        dw = self._doc_w * scale
        dh = self._doc_h * scale
        ox = (self.width() - dw) * 0.5
        oy = (self.height() - dh) * 0.5
        dest = QRectF(ox, oy, dw, dh)

        # Composition frame backdrop & crisp border
        p.fillRect(dest, QColor("#14161d" if pal.dark else "#f8fafc"))
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(dest, self._qimg)
        p.setPen(QPen(QColor(pal.border_strong), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(dest)

        # Motion path spline overlay for selected layer
        if self.show_motion_path and len(self._motion_path) >= 2:
            pts = [QPointF(ox + x * scale, oy + y * scale) for x, y in self._motion_path]
            p.setPen(QPen(QColor(pal.accent), 1.8, Qt.PenStyle.DashLine))
            p.drawPolyline(QPolygonF(pts))
            p.setBrush(QColor(pal.accent))
            p.setPen(Qt.PenStyle.NoPen)
            for idx in range(0, len(pts), max(1, len(pts) // 10)):
                p.drawEllipse(pts[idx], 2.8, 2.8)
            # Start & End diamond markers
            for ep in (pts[0], pts[-1]):
                p.setBrush(QColor(pal.panel))
                p.setPen(QPen(QColor(pal.accent), 1.8))
                p.drawEllipse(ep, 4.5, 4.5)
        p.end()


class MotionTimelineWidget(QWidget):
    """Interactive layer timeline with ruler, scrubbable playhead, bars, and clickable keyframe diamonds."""

    timeChanged = pyqtSignal(float)
    layerSelected = pyqtSignal(str)

    GUTTER_W = 164
    RULER_H = 26
    ROW_H = 28

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(140)
        self._layers: list[tuple[str, str]] = []  # [(layer_id, name)]
        self._comp: MotionComposition = MotionComposition()
        self._time: float = 0.0
        self._selected_layer: str | None = None
        self._scrubbing = False

    def set_data(self, layers: list[tuple[str, str]], comp: MotionComposition, selected_id: str | None) -> None:
        self._layers = list(layers)
        self._comp = comp
        self._selected_layer = selected_id
        self.setMinimumHeight(max(130, self.RULER_H + max(1, len(self._layers)) * self.ROW_H + 16))
        self.update()

    def set_time(self, t: float) -> None:
        self._time = max(0.0, min(self._comp.duration, float(t)))
        self.update()

    def _x_for_time(self, t: float) -> float:
        track_w = max(40.0, float(self.width() - self.GUTTER_W - 14))
        return self.GUTTER_W + (max(0.0, min(self._comp.duration, t)) / max(0.1, self._comp.duration)) * track_w

    def _time_for_x(self, x: float) -> float:
        track_w = max(40.0, float(self.width() - self.GUTTER_W - 14))
        u = max(0.0, min(1.0, (x - self.GUTTER_W) / track_w))
        return u * self._comp.duration

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        row = int((pos.y() - self.RULER_H) // self.ROW_H)
        if 0 <= row < len(self._layers):
            lid = self._layers[row][0]
            if lid != self._selected_layer:
                self._selected_layer = lid
                self.layerSelected.emit(lid)
                self.update()
        if pos.x() >= self.GUTTER_W - 4:
            # Snap to nearby keyframe diamond on clicked row if within 7px
            if 0 <= row < len(self._layers):
                lid = self._layers[row][0]
                la = self._comp.layers.get(lid)
                if la:
                    for kt in la.all_keyframe_times():
                        if abs(self._x_for_time(kt) - pos.x()) <= 7.0:
                            self._time = kt
                            self.timeChanged.emit(self._time)
                            self.update()
                            return
            self._scrubbing = True
            self._time = self._time_for_x(pos.x())
            self.timeChanged.emit(self._time)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._scrubbing:
            self._time = self._time_for_x(event.position().x())
            self.timeChanged.emit(self._time)
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._scrubbing = False

    def paintEvent(self, event) -> None:
        pal = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(pal.panel))

        w = float(self.width())
        h = float(self.height())
        gw = float(self.GUTTER_W)
        rh = float(self.RULER_H)

        # Ruler header bar
        p.fillRect(QRectF(0, 0, w, rh), QColor(pal.sidebar))
        p.setPen(QPen(QColor(pal.divider), 1.0))
        p.drawLine(QPointF(0, rh), QPointF(w, rh))
        p.drawLine(QPointF(gw, 0), QPointF(gw, h))

        f = QFont()
        f.setPixelSize(10)
        p.setFont(f)
        p.setPen(QColor(pal.text_faint))
        p.drawText(QRectF(10, 0, gw - 16, rh), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "LAYERS")

        # Time ticks
        dur = max(0.5, self._comp.duration)
        step = 0.5 if dur <= 5.0 else (1.0 if dur <= 15.0 else 2.0)
        t = 0.0
        while t <= dur + 1e-4:
            tx = self._x_for_time(t)
            p.setPen(QPen(QColor(pal.border_strong), 1.0))
            p.drawLine(QPointF(tx, rh - 7), QPointF(tx, rh))
            p.setPen(QColor(pal.text_faint))
            p.drawText(QRectF(tx - 16, 2, 34, rh - 8), Qt.AlignmentFlag.AlignCenter, f"{t:.1f}s")
            # Vertical subtle gridline
            gcol = QColor(pal.divider)
            gcol.setAlpha(110)
            p.setPen(QPen(gcol, 1.0))
            p.drawLine(QPointF(tx, rh), QPointF(tx, h))
            t += step

        # Layer track rows
        for idx, (lid, name) in enumerate(self._layers):
            ry = rh + idx * self.ROW_H
            is_sel = lid == self._selected_layer
            if is_sel:
                hl = QColor(pal.accent)
                hl.setAlpha(28)
                p.fillRect(QRectF(0, ry, w, self.ROW_H), hl)
            p.setPen(QPen(QColor(pal.divider), 1.0))
            p.drawLine(QPointF(0, ry + self.ROW_H), QPointF(w, ry + self.ROW_H))

            p.setPen(QColor(pal.text if is_sel else pal.text_dim))
            p.drawText(QRectF(10, ry, gw - 18, self.ROW_H), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, name[:22])

            la = self._comp.layers.get(lid)
            in_t = la.in_time if la else 0.0
            out_t = (la.out_time if (la and la.out_time is not None) else dur)
            x0 = self._x_for_time(in_t)
            x1 = self._x_for_time(out_t)
            bar_r = QRectF(x0, ry + 5, max(8.0, x1 - x0), self.ROW_H - 10)
            bar_col = QColor(pal.accent if is_sel else pal.panel_alt)
            bar_col.setAlpha(68 if is_sel else 190)
            p.setBrush(bar_col)
            p.setPen(QPen(QColor(pal.accent if is_sel else pal.border_strong), 1.0))
            p.drawRoundedRect(bar_r, 4, 4)

            # Keyframe diamonds
            if la:
                for kt in la.all_keyframe_times():
                    kx = self._x_for_time(kt)
                    ky = ry + self.ROW_H * 0.5
                    dia = QPolygonF([
                        QPointF(kx, ky - 5.0),
                        QPointF(kx + 5.0, ky),
                        QPointF(kx, ky + 5.0),
                        QPointF(kx - 5.0, ky),
                    ])
                    on_head = abs(kt - self._time) < 0.03
                    p.setBrush(QColor(pal.warning if on_head else pal.accent))
                    p.setPen(QPen(QColor(pal.panel), 1.2))
                    p.drawPolygon(dia)

        # Playhead line & top handle
        px = self._x_for_time(self._time)
        p.setPen(QPen(QColor(pal.danger), 1.8))
        p.drawLine(QPointF(px, 0), QPointF(px, h))
        head = QPolygonF([QPointF(px - 6, 0), QPointF(px + 6, 0), QPointF(px + 6, 8), QPointF(px, 14), QPointF(px - 6, 8)])
        p.setBrush(QColor(pal.danger))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(head)
        p.end()


class MotionWorkspace(QWidget):
    """After Effects-inspired Motion Graphics workspace integrated with the unified Document model."""

    exported = pyqtSignal(str)
    sendToVideoRequested = pyqtSignal(str)  # emitted with rendered clip path if sent to video
    editCanvasRequested = pyqtSignal()

    def __init__(self, tasks: TaskManager | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.tasks = tasks
        self.ctrl: DocumentController | None = None
        self.comp: MotionComposition = MotionComposition()
        self._time: float = 0.0
        self._selected_layer_id: str | None = None
        self._playing: bool = False
        self._syncing: bool = False
        self._prop_widgets: dict[str, tuple[QDoubleSpinBox, QToolButton]] = {}
        self.tool_buttons: dict[str, QToolButton] = {}

        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._on_tick)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Compact Left Motion Tool Strip (unified 44px rail with interactive hover previews)
        self.tool_strip = self._build_tool_strip()
        root.addWidget(self.tool_strip)

        vsplit = QSplitter(Qt.Orientation.Vertical)
        vsplit.setHandleWidth(2)

        # ==================== Top: Viewport + Layer Keyframe Inspector ====================
        top_split = QSplitter(Qt.Orientation.Horizontal)
        top_split.setHandleWidth(2)

        # Left/Center: Composition Viewport + Transport Controls
        stage = QWidget()
        slay = QVBoxLayout(stage)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(0)

        self.viewport = MotionViewport()
        slay.addWidget(self.viewport, 1)

        # Compact Playback Transport Bar
        tbar = QFrame()
        tbar.setObjectName("InspectorHeader")
        tbar.setFixedHeight(36)
        tbl = QHBoxLayout(tbar)
        tbl.setContentsMargins(10, 0, 10, 0)
        tbl.setSpacing(6)

        self.btn_start = tool_button("skip_start", "Jump to Start", lambda: self.set_time(0.0), size=14)
        self.btn_play = tool_button("play", "Play / Pause Preview (Space)", self.toggle_play, size=15)
        self.btn_end = tool_button("skip_end", "Jump to End", lambda: self.set_time(self.comp.duration), size=14)
        for b in (self.btn_start, self.btn_play, self.btn_end):
            b.setFixedSize(26, 26)
            tbl.addWidget(b)

        self.lbl_time = QLabel("00:00.00 / 00:04.00")
        self.lbl_time.setObjectName("StatusMono")
        tbl.addWidget(self.lbl_time)
        tbl.addWidget(vdivider(16))

        self.cmb_fps = combo([("15 fps", 15.0), ("24 fps", 24.0), ("30 fps", 30.0), ("60 fps", 60.0)], 24.0, self._on_comp_settings)
        self.cmb_fps.setFixedWidth(92)
        tbl.addWidget(self.cmb_fps)

        self.sp_duration = QDoubleSpinBox()
        self.sp_duration.setRange(0.5, 120.0)
        self.sp_duration.setSingleStep(0.5)
        self.sp_duration.setSuffix(" s")
        self.sp_duration.setValue(4.0)
        self.sp_duration.setFixedWidth(72)
        self.sp_duration.valueChanged.connect(self._on_comp_settings)
        tbl.addWidget(self.sp_duration)

        self.chk_loop = QCheckBox("Loop")
        self.chk_loop.setChecked(True)
        self.chk_loop.toggled.connect(self._on_comp_settings)
        tbl.addWidget(self.chk_loop)

        self.chk_path = QCheckBox("Path")
        self.chk_path.setChecked(True)
        self.chk_path.toggled.connect(self._on_path_toggled)
        tbl.addWidget(self.chk_path)

        tbl.addStretch(1)
        self.btn_export = button("Export Animation", "export", self._show_export_menu, primary=True)
        self.btn_export.setFixedHeight(26)
        tbl.addWidget(self.btn_export)
        slay.addWidget(tbar)
        top_split.addWidget(stage)

        # Right: Contextual Layer Animation Properties Inspector
        insp_scroll = QScrollArea()
        insp_scroll.setObjectName("InspectorPane")
        insp_scroll.setWidgetResizable(True)
        insp_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        insp_scroll.setFrameShape(QFrame.Shape.NoFrame)
        insp_scroll.setMinimumWidth(284)
        insp_scroll.setMaximumWidth(380)

        insp_body = QWidget()
        ilay = QVBoxLayout(insp_body)
        ilay.setContentsMargins(10, 10, 10, 10)
        ilay.setSpacing(8)

        self.lbl_layer_name = section_title("No Layer Selected")
        ilay.addWidget(self.lbl_layer_name)

        # Quick Animation Presets
        self.cmb_anim_preset = combo([
            ("Insert Motion Preset...", None),
            ("Fade In (1.0s)", "fade_in"),
            ("Pop Scale Bounce (0.9s)", "pop_scale"),
            ("Slide In Left (0.8s)", "slide_left"),
            ("Spin 360° (1.5s)", "spin_360"),
            ("Float Pulse Loop (2.0s)", "float_pulse"),
            ("Typewriter Text Reveal (1.5s)", "typewriter"),
        ], None, self._apply_preset)
        ilay.addWidget(self.cmb_anim_preset)

        # Keyframeable Transform & Effect Properties
        sec_props = CollapsibleSection("Transform & Keyframes", True)
        self.cmb_easing = combo([(e.replace("_", " ").title(), e) for e in EASINGS], "ease_in_out")
        sec_props.addRow("Easing", self.cmb_easing)

        for key, label, default, lo, hi, suffix in ANIM_PROPERTIES:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(5)
            lbl = QLabel(label)
            lbl.setFixedWidth(74)
            sp = QDoubleSpinBox()
            sp.setRange(lo, hi)
            sp.setDecimals(1)
            sp.setValue(default)
            sp.setSuffix(suffix)
            sp.valueChanged.connect(lambda val, k=key: self._on_prop_edited(k, val))
            btn_kf = tool_button("keyframe", f"Toggle Keyframe for {label}", lambda k=key: self.toggle_keyframe(k), checkable=True, size=13)
            btn_kf.setFixedSize(24, 24)
            row.addWidget(lbl)
            row.addWidget(sp, 1)
            row.addWidget(btn_kf)
            sec_props.addLayout(row)
            self._prop_widgets[key] = (sp, btn_kf)
        ilay.addWidget(sec_props)

        # Collapsible Timing & Transitions
        sec_trans = CollapsibleSection("Timing & Transitions", False)
        self.sp_in = QDoubleSpinBox()
        self.sp_in.setRange(0.0, 120.0)
        self.sp_in.setSingleStep(0.1)
        self.sp_in.setSuffix(" s")
        self.sp_in.valueChanged.connect(self._on_timing_changed)
        self.sp_out = QDoubleSpinBox()
        self.sp_out.setRange(0.1, 120.0)
        self.sp_out.setSingleStep(0.1)
        self.sp_out.setSuffix(" s")
        self.sp_out.setValue(4.0)
        self.sp_out.valueChanged.connect(self._on_timing_changed)
        sec_trans.addRow("In Time", self.sp_in)
        sec_trans.addRow("Out Time", self.sp_out)

        self.cmb_tin = combo([("None", "none"), ("Fade In", "fade"), ("Slide Up", "slide_up"), ("Slide Left", "slide_left"), ("Zoom In", "zoom_in")], "none", self._on_timing_changed)
        self.cmb_tout = combo([("None", "none"), ("Fade Out", "fade"), ("Slide Down", "slide_down"), ("Zoom Out", "zoom_out")], "none", self._on_timing_changed)
        sec_trans.addRow("Enter", self.cmb_tin)
        sec_trans.addRow("Exit", self.cmb_tout)
        ilay.addWidget(sec_trans)

        ilay.addStretch(1)
        insp_scroll.setWidget(insp_body)
        top_split.addWidget(insp_scroll)
        top_split.setStretchFactor(0, 1)
        top_split.setStretchFactor(1, 0)
        top_split.setSizes([960, 304])
        vsplit.addWidget(top_split)

        # ==================== Bottom: Interactive Timeline ====================
        tl_box = QWidget()
        tll = QVBoxLayout(tl_box)
        tll.setContentsMargins(0, 0, 0, 0)
        tll.setSpacing(0)

        tl_hdr = QFrame()
        tl_hdr.setObjectName("InspectorSubHeader")
        tl_hdr.setFixedHeight(30)
        tlhl = QHBoxLayout(tl_hdr)
        tlhl.setContentsMargins(10, 0, 10, 0)
        tlhl.setSpacing(6)
        tlhl.addWidget(section_title("Motion Timeline"))
        tlhl.addStretch(1)
        tlhl.addWidget(button("Key Transform", "keyframe", self.keyframe_transform_now))
        tlhl.addWidget(button("Clear Layer Keys", "trash", self.clear_active_layer_keys, tertiary=True))
        tll.addWidget(tl_hdr)

        tl_scroll = QScrollArea()
        tl_scroll.setWidgetResizable(True)
        tl_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.timeline = MotionTimelineWidget()
        self.timeline.timeChanged.connect(self.set_time)
        self.timeline.layerSelected.connect(self.select_layer)
        tl_scroll.setWidget(self.timeline)
        tll.addWidget(tl_scroll, 1)
        vsplit.addWidget(tl_box)

        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 2)
        vsplit.setSizes([470, 220])
        root.addWidget(vsplit, 1)

    def _build_tool_strip(self) -> QWidget:
        class _AccentStrip(QWidget):
            def paintEvent(self_s, ev):
                super().paintEvent(ev)
                p = QPainter(self_s)
                p.fillRect(QRectF(0, 0, float(self_s.width()), 2.0), QColor("#f43f5e"))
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

        _add_btn("motion:select", lambda _=False: self.tool_buttons["motion:select"].setChecked(True), checkable=True, checked=True)
        _add_btn("motion:keyframe", lambda _=False: self.keyframe_transform_now())
        _add_btn("motion:path", self._toggle_motion_path_from_rail, checkable=True, checked=True)
        _add_btn("motion:preset", self._open_preset_menu)
        lay.addSpacing(3)
        lay.addWidget(separator())
        lay.addSpacing(3)
        _add_btn("motion:edit_canvas", lambda _=False: self.editCanvasRequested.emit())
        lay.addStretch(1)
        return strip

    def _on_path_toggled(self, on: bool) -> None:
        self.viewport.show_motion_path = bool(on)
        btn = self.tool_buttons.get("motion:path")
        if btn is not None and btn.isChecked() != bool(on):
            btn.blockSignals(True)
            btn.setChecked(bool(on))
            btn.blockSignals(False)
        self.render_preview()

    def _toggle_motion_path_from_rail(self, on: bool) -> None:
        self.chk_path.setChecked(bool(on))

    def _open_preset_menu(self) -> None:
        menu = QMenu(self)
        for label, key in [
            ("Fade In (1.0s)", "fade_in"),
            ("Pop Scale Bounce (0.9s)", "pop_scale"),
            ("Slide In Left (0.8s)", "slide_left"),
            ("Spin 360° (1.5s)", "spin_360"),
            ("Float Pulse Loop (2.0s)", "float_pulse"),
            ("Typewriter Text Reveal (1.5s)", "typewriter"),
        ]:
            menu.addAction(icons.icon("sparkle"), label, lambda k=key: self._apply_preset(k))
        btn = self.tool_buttons.get("motion:preset")
        if btn is not None:
            menu.exec(btn.mapToGlobal(btn.rect().topRight()))
        else:
            menu.exec(self.cursor().pos())

    # ------------------------------------------------------------------
    # Document Binding & Persistence
    # ------------------------------------------------------------------
    def set_controller(self, ctrl: DocumentController | None) -> None:
        self.stop_play()
        self.ctrl = ctrl
        if ctrl is None:
            self.comp = MotionComposition()
            self._selected_layer_id = None
            self.timeline.set_data([], self.comp, None)
            self.viewport.set_frame(None, 1920, 1080)
            return

        self.comp = MotionComposition.from_dict(getattr(ctrl.doc, "motion_data", None))
        self._syncing = True
        idx = self.cmb_fps.findData(self.comp.fps)
        if idx >= 0:
            self.cmb_fps.setCurrentIndex(idx)
        self.sp_duration.setValue(self.comp.duration)
        self.chk_loop.setChecked(self.comp.loop)
        self._syncing = False

        layers = self._doc_layers()
        if layers:
            active_id = ctrl.doc.active_id if any(lid == ctrl.doc.active_id for lid, _ in layers) else layers[-1][0]
            self._selected_layer_id = active_id
        else:
            self._selected_layer_id = None
        self._time = min(self._time, self.comp.duration)
        self.refresh_all()

    def _doc_layers(self) -> list[tuple[str, str]]:
        if not self.ctrl:
            return []
        return [(lyr.id, lyr.name) for lyr in reversed(self.ctrl.doc.layers)]

    def _persist(self) -> None:
        if self.ctrl is not None:
            self.ctrl.doc.motion_data = self.comp.to_dict()

    def refresh_all(self) -> None:
        layers = self._doc_layers()
        self.timeline.set_data(layers, self.comp, self._selected_layer_id)
        self.timeline.set_time(self._time)
        self._sync_inspector()
        self.render_preview()

    def select_layer(self, layer_id: str) -> None:
        self._selected_layer_id = layer_id
        self.refresh_all()

    def set_time(self, t: float) -> None:
        self._time = max(0.0, min(self.comp.duration, float(t)))
        self.timeline.set_time(self._time)
        self.lbl_time.setText(f"{_fmt_timecode(self._time)} / {_fmt_timecode(self.comp.duration)}")
        self._sync_inspector()
        self.render_preview()

    def _on_comp_settings(self, *_args) -> None:
        if self._syncing:
            return
        self.comp.fps = float(self.cmb_fps.currentData() or 24.0)
        self.comp.duration = float(self.sp_duration.value())
        self.comp.loop = self.chk_loop.isChecked()
        self._time = min(self._time, self.comp.duration)
        self._persist()
        self.refresh_all()

    def _sync_inspector(self) -> None:
        self._syncing = True
        self.lbl_time.setText(f"{_fmt_timecode(self._time)} / {_fmt_timecode(self.comp.duration)}")
        if not self.ctrl or not self._selected_layer_id:
            self.lbl_layer_name.setText("No Layer Selected")
            self._syncing = False
            return
        lyr = self.ctrl.doc.get(self._selected_layer_id)
        self.lbl_layer_name.setText(f"Layer: {lyr.name}" if lyr else "Layer")
        la = self.comp.for_layer(self._selected_layer_id)
        vals = la.evaluate_all(self._time, self.comp.duration)
        for key, (sp, btn_kf) in self._prop_widgets.items():
            sp.setValue(float(vals.get(key, la.prop(key).default)))
            has_k = la.prop(key).has_keyframe_at(self._time)
            btn_kf.setChecked(has_k)
        self.sp_in.setValue(la.in_time)
        self.sp_out.setValue(la.out_time if la.out_time is not None else self.comp.duration)
        self.cmb_tin.setCurrentIndex(max(0, self.cmb_tin.findData(la.transition_in)))
        self.cmb_tout.setCurrentIndex(max(0, self.cmb_tout.findData(la.transition_out)))
        self._syncing = False

    def _on_prop_edited(self, prop_key: str, val: float) -> None:
        if self._syncing or not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        easing = self.cmb_easing.currentData() or "ease_in_out"
        la.set_value(prop_key, self._time, val, keyframe=la.prop(prop_key).has_keyframe_at(self._time), easing=easing)
        if prop_key in self._prop_widgets:
            _, btn_kf = self._prop_widgets[prop_key]
            btn_kf.blockSignals(True)
            btn_kf.setChecked(la.prop(prop_key).has_keyframe_at(self._time))
            btn_kf.blockSignals(False)
        self._persist()
        self.timeline.update()
        self.render_preview()

    def toggle_keyframe(self, prop_key: str) -> None:
        if not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        ap = la.prop(prop_key)
        if ap.has_keyframe_at(self._time):
            ap.remove_keyframe(self._time)
        else:
            sp, _ = self._prop_widgets[prop_key]
            easing = self.cmb_easing.currentData() or "ease_in_out"
            ap.set_keyframe(self._time, sp.value(), easing=easing)
        self._persist()
        self.refresh_all()

    def keyframe_transform_now(self) -> None:
        if not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        easing = self.cmb_easing.currentData() or "ease_in_out"
        for k in ("x", "y", "scale_x", "scale_y", "rotation", "opacity"):
            sp, _ = self._prop_widgets[k]
            la.prop(k).set_keyframe(self._time, sp.value(), easing=easing)
        self._persist()
        self.refresh_all()

    def clear_active_layer_keys(self) -> None:
        if not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        la.clear_keyframes()
        self._persist()
        self.refresh_all()

    def _on_timing_changed(self, *_args) -> None:
        if self._syncing or not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        la.in_time = float(self.sp_in.value())
        out_v = float(self.sp_out.value())
        la.out_time = None if abs(out_v - self.comp.duration) < 0.05 else max(la.in_time + 0.05, out_v)
        la.transition_in = self.cmb_tin.currentData() or "none"
        la.transition_out = self.cmb_tout.currentData() or "none"
        self._persist()
        self.timeline.update()
        self.render_preview()

    def _apply_preset(self, preset_key: str | None) -> None:
        if not preset_key or not self._selected_layer_id:
            return
        la = self.comp.for_layer(self._selected_layer_id)
        dur = {"fade_in": 1.0, "pop_scale": 0.9, "slide_left": 0.8, "spin_360": 1.5, "float_pulse": 2.0, "typewriter": 1.5}.get(preset_key, 1.0)
        la.apply_preset(preset_key, start_t=self._time, duration=dur)
        self._persist()
        self.cmb_anim_preset.blockSignals(True)
        self.cmb_anim_preset.setCurrentIndex(0)
        self.cmb_anim_preset.blockSignals(False)
        self.refresh_all()

    # ------------------------------------------------------------------
    # Playback & Preview Rendering
    # ------------------------------------------------------------------
    def render_preview(self) -> None:
        if not self.ctrl:
            self.viewport.set_frame(None, 1920, 1080)
            return
        doc = self.ctrl.doc
        scale = min(1.0, 720.0 / max(doc.width, doc.height, 1))
        rgba = render_motion_frame(doc, self.comp, self._time, scale=scale)
        mpath: list[tuple[float, float]] = []
        if self._selected_layer_id:
            lyr = doc.get(self._selected_layer_id)
            b = lyr.bounds() if lyr else None
            cx = (b[0] + b[2] * 0.5) if b else (doc.width * 0.5)
            cy = (b[1] + b[3] * 0.5) if b else (doc.height * 0.5)
            mpath = self.comp.sample_motion_path(self._selected_layer_id, cx, cy)
        self.viewport.set_frame(rgba, doc.width, doc.height, motion_path=mpath)

    def toggle_play(self) -> None:
        if self._playing:
            self.stop_play()
        else:
            self.start_play()

    def start_play(self) -> None:
        if not self.ctrl:
            return
        self._playing = True
        self.btn_play.setIcon(icons.icon("pause"))
        interval = max(16, int(round(1000.0 / max(1.0, self.comp.fps))))
        self._play_timer.start(interval)

    def stop_play(self) -> None:
        self._playing = False
        self._play_timer.stop()
        self.btn_play.setIcon(icons.icon("play"))

    def _on_tick(self) -> None:
        dt = 1.0 / max(1.0, self.comp.fps)
        nxt = self._time + dt
        if nxt > self.comp.duration:
            if self.comp.loop:
                nxt = 0.0
            else:
                nxt = self.comp.duration
                self.stop_play()
        self.set_time(nxt)

    # ------------------------------------------------------------------
    # Animation Export Menu
    # ------------------------------------------------------------------
    def _show_export_menu(self) -> None:
        if not self.ctrl:
            return
        menu = QMenu(self)
        menu.addAction(icons.icon("export"), "Export Animated GIF (.gif)...", lambda: self._export_dialog("gif"))
        menu.addAction(icons.icon("export"), "Export Animated WebP (.webp)...", lambda: self._export_dialog("webp"))
        menu.addAction(icons.icon("folder"), "Export PNG Frame Sequence...", lambda: self._export_dialog("png_seq"))
        menu.addSeparator()
        menu.addAction(icons.icon("mode_video"), "Export MP4 Video (.mp4)...", lambda: self._export_dialog("mp4"))
        menu.addAction(icons.icon("mode_video"), "Export WebM Video (.webm)...", lambda: self._export_dialog("webm"))
        menu.exec(self.btn_export.mapToGlobal(self.btn_export.rect().bottomLeft()))

    def _export_dialog(self, kind: str) -> None:
        if not self.ctrl:
            return
        self.stop_play()
        doc = self.ctrl.doc
        base_dir = os.path.dirname(doc.source_path) if doc.source_path else os.path.expanduser("~")
        if kind == "png_seq":
            out_dir = QFileDialog.getExistingDirectory(self, "Choose Folder for PNG Sequence", base_dir)
            if not out_dir:
                return
            try:
                res = export_png_sequence(doc, self.comp, out_dir, stem=doc.name)
                self.exported.emit(str(res["path"]))
            except Exception as exc:
                QMessageBox.critical(self, "Export Failed", str(exc))
            return

        ext_map = {"gif": (".gif", "Animated GIF (*.gif)"), "webp": (".webp", "Animated WebP (*.webp)"), "mp4": (".mp4", "MP4 Video (*.mp4)"), "webm": (".webm", "WebM Video (*.webm)")}
        ext, flt = ext_map[kind]
        out_path, _ = QFileDialog.getSaveFileName(self, f"Export {kind.upper()}", os.path.join(base_dir, f"{doc.name}{ext}"), flt)
        if not out_path:
            return
        if not out_path.lower().endswith(ext):
            out_path += ext
        try:
            if kind == "gif":
                export_animation_gif(doc, self.comp, out_path)
            elif kind == "webp":
                export_animation_webp(doc, self.comp, out_path)
            else:
                export_animation_video(doc, self.comp, out_path)
            self.exported.emit(out_path)
        except Exception as exc:
            QMessageBox.critical(self, "Animation Export Failed", str(exc))
