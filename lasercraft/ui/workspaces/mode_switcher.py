"""Signature Creative Suite Mode Switcher Bar with Animated Gliding Capsule & Workspace Personality."""

from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QToolButton,
    QWidget,
)

from lasercraft.ui import animations, icons, preferences, theme
from lasercraft.ui.widgets.common import tool_button
from .registry import MODE_BY_ID, WORKSPACE_MODES


class _ModeCapsuleWidget(QFrame):
    """Recessed segmented capsule with a gliding luminous active pill & workspace laser-beam accent."""

    modeClicked = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ModeCapsule")
        self.setFixedHeight(28)
        self._buttons: dict[str, QToolButton] = {}
        self._active_id: str = "raster"
        self._accent_color: str = "#8b7bff"
        self._pill_x: float = 0.0
        self._pill_w: float = 0.0
        self._anim: QVariantAnimation | None = None

        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(lambda: self.set_active(self._active_id, animate=False))

        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 2, 3, 2)
        lay.setSpacing(2)

        for mode in WORKSPACE_MODES:
            btn = QToolButton(self)
            btn.setObjectName("ModeTabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setIcon(icons.icon(mode.icon))
            btn.setIconSize(QSize(13, 13))
            btn.setText(mode.label)
            btn.setFixedHeight(23)
            btn.setToolTip(f"{mode.label} · {mode.tagline} ({mode.shortcut})\n{mode.description}")
            btn.clicked.connect(lambda _=False, mid=mode.id: self.modeClicked.emit(mid))
            lay.addWidget(btn)
            self._buttons[mode.id] = btn

    @property
    def buttons(self) -> dict[str, QToolButton]:
        return self._buttons

    def set_active(self, mode_id: str, *, animate: bool = True) -> None:
        if mode_id not in self._buttons:
            return
        spec = MODE_BY_ID.get(mode_id)
        self._active_id = mode_id
        if spec is not None:
            self._accent_color = spec.accent_color
        for mid, b in self._buttons.items():
            b.blockSignals(True)
            b.setChecked(mid == mode_id)
            b.blockSignals(False)

        btn = self._buttons[mode_id]
        tx, tw = float(btn.x()), float(btn.width())
        if tw <= 2.0:
            self._sync_timer.start()
            return

        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

        dur = animations.effective_duration(175) if animate else 0
        if dur <= 0 or self._pill_w <= 2.0:
            self._pill_x, self._pill_w = tx, tw
            self.update()
            return

        sx, sw = self._pill_x, self._pill_w
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(dur)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(t: float) -> None:
            self._pill_x = sx + (tx - sx) * t
            self._pill_w = sw + (tw - sw) * t
            self.update()

        anim.valueChanged.connect(_step)
        self._anim = anim
        anim.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_timer.start()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._pill_w <= 2.0:
            return
        pal = theme.current()
        acc = QColor(self._accent_color)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pill_r = QRectF(self._pill_x + 0.5, 2.5, self._pill_w - 1.0, float(self.height()) - 5.0)
        # Subtle elevated pill fill + tinted top sheen
        fill = QColor(pal.panel_alt if pal.dark else pal.panel)
        painter.setBrush(fill)
        border = QColor(acc)
        border.setAlpha(115 if pal.dark else 135)
        painter.setPen(QPen(border, 1.0))
        painter.drawRoundedRect(pill_r, 5.5, 5.5)

        tint = QColor(acc)
        tint.setAlpha(28 if pal.dark else 18)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(pill_r.adjusted(1, 1, -1, -1), 4.5, 4.5)

        # Signature razor-sharp 2px glowing laser beam underline at bottom of active pill
        beam_w = max(16.0, pill_r.width() * 0.56)
        bx = pill_r.center().x() - beam_w * 0.5
        by = pill_r.bottom() - 2.0
        beam_rect = QRectF(bx, by, beam_w, 2.0)
        painter.setBrush(acc)
        painter.drawRoundedRect(beam_rect, 1.0, 1.0)
        if pal.ambient_glow and preferences.current().ambient_glow:
            glow = QColor(acc)
            glow.setAlpha(58 if pal.dark else 28)
            painter.setBrush(glow)
            painter.drawRoundedRect(beam_rect.adjusted(-3, -1.5, 3, 1.5), 2.5, 2.5)
        painter.end()


class _ModeDot(QWidget):
    """Crisp glowing 7px workspace personality indicator dot."""

    def __init__(self, color: str = "#f59f1f", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(10, 10)

    def set_color(self, color: str) -> None:
        self._color = color
        self.update()

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        c = QColor(self._color)
        glow = QColor(c)
        glow.setAlpha(70)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawEllipse(QPointF(5.0, 5.0), 4.6, 4.6)
        p.setBrush(c)
        p.drawEllipse(QPointF(5.0, 5.0), 2.6, 2.6)
        p.end()


class WorkspaceModeBar(QFrame):
    """Sleek 36px top mode bar with gliding segmented capsule, mood badge & Send To handoff."""

    modeSelected = pyqtSignal(str)
    previousModeRequested = pyqtSignal()
    sendToRequested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ModeSwitcherBar")
        self.setFixedHeight(36)
        self._active_mode: str = "raster"
        self._active_accent: str = "#8b7bff"
        self._compact: bool = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(6)

        # Quick return to previous workspace button
        self.btn_back = tool_button("chevron_left", "Return to Previous Workspace (Alt+Left)", self.previousModeRequested.emit, size=13)
        self.btn_back.setFixedSize(24, 24)
        self.btn_back.setEnabled(False)
        lay.addWidget(self.btn_back)

        # Subtle workspace craft mood badge (auto-hidden when compact)
        self._mood_host = QWidget(self)
        self._mood_host.setStyleSheet("background: transparent;")
        mlay = QHBoxLayout(self._mood_host)
        mlay.setContentsMargins(2, 0, 2, 0)
        mlay.setSpacing(5)
        self._mood_dot = _ModeDot("#8b7bff", self._mood_host)
        self._lbl_mood = QLabel("PIXEL STUDIO")
        self._lbl_mood.setObjectName("ModeTagPill")
        self._lbl_mood.setMinimumWidth(98)
        self._lbl_mood.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mlay.addWidget(self._mood_dot)
        mlay.addWidget(self._lbl_mood)
        lay.addWidget(self._mood_host)

        lay.addStretch(1)

        # Signature gliding segmented capsule
        self._capsule = _ModeCapsuleWidget(self)
        self._capsule.modeClicked.connect(self.modeSelected.emit)
        self._buttons = self._capsule.buttons
        self._seg_host = self._capsule
        lay.addWidget(self._capsule)

        # Compact dropdown switcher (auto-shown on narrow windows < 1020px)
        self.btn_compact = QPushButton("Raster")
        self.btn_compact.setObjectName("ThemePill")
        self.btn_compact.setIcon(icons.icon("mode_raster"))
        self.btn_compact.setIconSize(QSize(13, 13))
        self.btn_compact.setFixedHeight(26)
        self.btn_compact.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_compact.setToolTip("Switch Creative Workspace Mode")
        self.btn_compact.clicked.connect(self._show_compact_menu)
        self.btn_compact.setVisible(False)
        lay.addWidget(self.btn_compact)

        lay.addStretch(1)

        # Cross-workspace "Send To..." contextual handoff menu
        self.btn_send_to = QPushButton("Send to")
        self.btn_send_to.setObjectName("ModeSendBtn")
        self.btn_send_to.setIcon(icons.icon("send"))
        self.btn_send_to.setIconSize(QSize(12, 12))
        self.btn_send_to.setFixedHeight(25)
        self.btn_send_to.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_to.setToolTip("Continue editing or send current artwork to another workspace")
        self.btn_send_to.clicked.connect(self._show_send_to_menu)
        lay.addWidget(self.btn_send_to)

        self.set_active_mode("raster")

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        # Subtle atmospheric gradient underline centered along the bottom edge of the mode bar
        p = QPainter(self)
        w, h = float(self.width()), float(self.height())
        acc = QColor(self._active_accent)
        grad = QLinearGradient(w * 0.15, h - 1.0, w * 0.85, h - 1.0)
        c0 = QColor(acc)
        c0.setAlpha(0)
        c1 = QColor(acc)
        c1.setAlpha(115 if theme.current().dark else 95)
        grad.setColorAt(0.0, c0)
        grad.setColorAt(0.5, c1)
        grad.setColorAt(1.0, c0)
        p.fillRect(QRectF(0.0, h - 1.5, w, 1.5), grad)
        p.end()

    def set_active_mode(self, mode_id: str) -> None:
        self._active_mode = mode_id
        spec = MODE_BY_ID.get(mode_id)
        if spec:
            self._active_accent = spec.accent_color
            self._mood_dot.set_color(spec.accent_color)
            self._lbl_mood.setText(spec.tagline.upper())
            self._lbl_mood.adjustSize()
            self._mood_host.updateGeometry()
            self.btn_compact.setText(f"{spec.label} ▾")
            self.btn_compact.setIcon(icons.icon(spec.icon, spec.accent_color))
        self._capsule.set_active(mode_id, animate=True)
        self.refresh_icons()
        self.update()

    def set_can_go_back(self, enabled: bool, prev_label: str = "") -> None:
        self.btn_back.setEnabled(enabled)
        if enabled and prev_label:
            self.btn_back.setToolTip(f"Return to {prev_label} Workspace (Alt+Left)")
        else:
            self.btn_back.setToolTip("Return to Previous Workspace (Alt+Left)")

    def set_compact(self, compact: bool) -> None:
        if compact == self._compact:
            return
        self._compact = compact
        self._capsule.setVisible(not compact)
        self._mood_host.setVisible(not compact)
        self.btn_compact.setVisible(compact)

    def refresh_icons(self) -> None:
        self.btn_back.setIcon(icons.icon("chevron_left"))
        self.btn_send_to.setIcon(icons.icon("send"))
        for mode in WORKSPACE_MODES:
            btn = self._buttons.get(mode.id)
            if btn:
                btn.setIcon(icons.icon(mode.icon, mode.accent_color if mode.id == self._active_mode else None))
        spec = MODE_BY_ID.get(self._active_mode)
        if spec:
            self.btn_compact.setIcon(icons.icon(spec.icon, spec.accent_color))
        self._capsule.update()
        self.update()

    def _show_compact_menu(self) -> None:
        menu = QMenu(self)
        for mode in WORKSPACE_MODES:
            act = menu.addAction(icons.icon(mode.icon, mode.accent_color), f"{mode.label}   ({mode.shortcut})")
            act.setCheckable(True)
            act.setChecked(mode.id == self._active_mode)
            act.triggered.connect(lambda _=False, mid=mode.id: self.modeSelected.emit(mid))
        menu.exec(self.btn_compact.mapToGlobal(self.btn_compact.rect().bottomLeft()))

    def _show_send_to_menu(self) -> None:
        menu = QMenu(self)
        handoffs: list[tuple[str, str, str]] = [
            ("photo", "Continue in Photo Grading", "mode_photo"),
            ("raster", "Edit Pixels / Cutout in Raster", "mode_raster"),
            ("trace", "Trace Image to Vector Paths", "mode_trace"),
            ("vector", "Edit Paths & Shapes in Vector", "mode_vector"),
            ("laser", "Prepare for Laser Cutting / Engraving", "mode_laser"),
            ("motion", "Animate Artwork in Motion", "mode_motion"),
            ("video", "Send Artwork as Overlay to Video", "mode_video"),
            ("export", "Export / Convert in Export Studio", "mode_export"),
        ]
        for target_id, label, ic in handoffs:
            if target_id == self._active_mode:
                continue
            spec = MODE_BY_ID.get(target_id)
            col = spec.accent_color if spec else None
            menu.addAction(icons.icon(ic, col), label, lambda _=False, tid=target_id: self.sendToRequested.emit(tid))
        menu.exec(self.btn_send_to.mapToGlobal(self.btn_send_to.rect().bottomLeft()))
