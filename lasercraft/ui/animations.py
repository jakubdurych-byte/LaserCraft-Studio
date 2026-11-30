"""Animation & Micro-Interaction Utilities for LaserCraft Studio V2.

Purposeful, fast, accessible motion:
- Respects theme/preferences motion settings AND OS reduced-motion preferences.
- Zero QSS re-parsing during animations (uses GPU-friendly pixmap crossfades
  and lightweight scalar QVariantAnimation/QPropertyAnimation).
"""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import (
    QEasingCurve,
    QObject,
    QPoint,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    pyqtProperty,
    pyqtSignal,
)
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons, preferences, theme


# ======================================================================
# Global Motion Configuration & OS Accessibility Check
# ======================================================================
def os_prefers_reduced_motion() -> bool:
    """Query OS reduced-motion preference where supported."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return True
    if sys.platform == "win32":
        try:
            import ctypes

            enabled = ctypes.c_int(1)
            if ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0):
                return enabled.value == 0
        except Exception:
            pass
    return False


def motion_enabled() -> bool:
    """Return True if UI transitions & micro-animations should run."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    p = preferences.current()
    t = theme.current()
    if p.minimal_effects_mode or not p.animations_enabled or not t.animations_enabled:
        return False
    if p.reduced_motion or t.reduced_motion or p.animation_intensity == "off" or t.animation_intensity == "off":
        return False
    if p.respect_os_reduced_motion and os_prefers_reduced_motion():
        return False
    return True


def effective_duration(base_ms: int) -> int:
    """Scale animation duration by user speed & intensity (returns 0 when disabled)."""
    if not motion_enabled() or base_ms <= 0:
        return 0
    p = preferences.current()
    speed = max(0.3, min(2.5, float(p.animation_speed)))
    intensity_mult = 1.22 if p.animation_intensity == "expressive" else 1.0
    return max(36, int(round(base_ms * intensity_mult / speed)))


def easing_standard() -> QEasingCurve.Type:
    p = preferences.current()
    return QEasingCurve.Type.OutBack if p.animation_intensity == "expressive" else QEasingCurve.Type.OutCubic


# ======================================================================
# Zero-Stutter Theme & View Crossfade Overlay
# ======================================================================
class ThemeCrossfadeOverlay(QWidget):
    """Captures the target widget before a visual change and crossfades it out cleanly."""

    def __init__(self, target: QWidget, snapshot: QPixmap, duration_ms: int = 190) -> None:
        super().__init__(target)
        self._pixmap = snapshot
        self._opacity = 1.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(target.rect())
        self.show()
        self.raise_()

        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setDuration(duration_ms)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_val)
        self._anim.finished.connect(self.deleteLater)
        self._anim.start()

    def _on_val(self, val: float) -> None:
        self._opacity = float(val)
        self.update()

    def paintEvent(self, event) -> None:
        if self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setOpacity(self._opacity)
        painter.drawPixmap(0, 0, self._pixmap)
        painter.end()


def crossfade_widget(target: QWidget, apply_fn, duration_ms: int = 190) -> None:
    """Capture ``target``, execute ``apply_fn()``, and crossfade smoothly if motion is enabled."""
    dur = effective_duration(duration_ms)
    if dur <= 0 or not target.isVisible() or target.width() < 20 or target.height() < 20:
        apply_fn()
        return
    snap = target.grab()
    apply_fn()
    ThemeCrossfadeOverlay(target, snap, dur)


# ======================================================================
# Vertical Primary Workflow Navigation Rail (Gliding Pill Indicator)
# ======================================================================
class VerticalWorkflowRail(QWidget):
    """Signature left-edge creative workflow rail with gliding vertical accent indicator."""

    workflowSelected = pyqtSignal(str)

    def __init__(
        self,
        items: list[tuple[str, str, str, str]],  # (id, label, icon_name, tooltip)
        footer_items: list[tuple[str, str, str, str]] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("WorkflowRail")
        self._buttons: dict[str, QToolButton] = {}
        self._footer_buttons: dict[str, QToolButton] = {}
        self._active_id: str = ""
        self._compact: bool = False
        self._ind_y: float = 0.0
        self._ind_h: float = 0.0
        self._anim: QVariantAnimation | None = None
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self._sync_indicator)

        self.setFixedWidth(64)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(6, 8, 6, 8)
        self._lay.setSpacing(3)

        for wid, label, ic_name, tip in items:
            if wid == "---":
                sep = QWidget()
                sep.setFixedHeight(9)
                self._lay.addWidget(sep)
                continue
            btn = self._make_btn(wid, label, ic_name, tip, checkable=True)
            btn.clicked.connect(lambda _=False, w=wid: self._on_click(w))
            self._lay.addWidget(btn)
            self._buttons[wid] = btn

        self._lay.addStretch(1)

        for fid, label, ic_name, tip in (footer_items or []):
            btn = self._make_btn(fid, label, ic_name, tip, checkable=False)
            self._lay.addWidget(btn)
            self._footer_buttons[fid] = btn

    def _make_btn(self, wid: str, label: str, ic_name: str, tip: str, checkable: bool) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("RailButton")
        btn.setText(label)
        btn.setIcon(icons.icon(ic_name))
        btn.setIconSize(QSize(18, 18))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        btn.setCheckable(checkable)
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setFixedHeight(48)
        btn.setProperty("rail_label", label)
        return btn

    def _sync_indicator(self) -> None:
        if self._active_id in self._buttons:
            self.set_active(self._active_id, animate=False)

    def set_compact(self, compact: bool) -> None:
        if self._compact == compact:
            return
        self._compact = compact
        self.setFixedWidth(48 if compact else 64)
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if compact else Qt.ToolButtonStyle.ToolButtonTextUnderIcon
        bh = 36 if compact else 48
        for b in list(self._buttons.values()) + list(self._footer_buttons.values()):
            b.setToolButtonStyle(style)
            b.setFixedHeight(bh)
        if self._active_id:
            self._sync_timer.start()

    def button(self, wid: str) -> QToolButton | None:
        return self._buttons.get(wid) or self._footer_buttons.get(wid)

    def buttons(self) -> dict[str, QToolButton]:
        return self._buttons

    def _on_click(self, wid: str) -> None:
        self.set_active(wid, animate=True)
        self.workflowSelected.emit(wid)

    def set_active(self, wid: str, animate: bool = True) -> None:
        if wid not in self._buttons:
            return
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None
        self._active_id = wid
        for k, b in self._buttons.items():
            b.setChecked(k == wid)
        btn = self._buttons[wid]
        target_y = float(btn.y()) + 9.0
        target_h = max(16.0, float(btn.height()) - 18.0)

        dur = effective_duration(180) if animate else 0
        if dur <= 0 or self._ind_h <= 1.0:
            self._ind_y = target_y
            self._ind_h = target_h
            self.update()
            return

        sy, sh = self._ind_y, self._ind_h
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(dur)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(t: float) -> None:
            self._ind_y = sy + (target_y - sy) * t
            self._ind_h = sh + (target_h - sh) * t
            self.update()

        anim.valueChanged.connect(_step)
        self._anim = anim
        anim.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._active_id in self._buttons:
            self._sync_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._active_id in self._buttons:
            self._sync_timer.start()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._ind_h <= 1.0:
            return
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1.5, self._ind_y, 3.0, self._ind_h)
        if pal.gradient_enabled:
            grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
            grad.setColorAt(0.0, QColor(pal.gradient_start))
            grad.setColorAt(1.0, QColor(pal.gradient_end))
            painter.setBrush(grad)
        else:
            painter.setBrush(QColor(pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 1.5, 1.5)

        if pal.ambient_glow and preferences.current().ambient_glow:
            glow = QColor(pal.accent)
            glow.setAlpha(48)
            painter.setBrush(glow)
            painter.drawRoundedRect(rect.adjusted(-1, -3, 3, 3), 3.0, 3.0)
        painter.end()


# ======================================================================
# Animated Sliding Horizontal Workspace/Tab Strip (Inspector & Legacy)
# ======================================================================
class AnimatedWorkspaceNav(QWidget):
    """Horizontal tab/workspace switcher with a smooth gliding accent indicator bar."""

    workspaceSelected = pyqtSignal(str)

    def __init__(self, items: list[tuple[str, str, str]], compact: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: dict[str, QToolButton] = {}
        self._order: list[str] = []
        self._active_id: str = ""
        self._ind_x: float = 0.0
        self._ind_w: float = 0.0
        self._anim: QVariantAnimation | None = None
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self._sync_indicator)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(2 if compact else 4)

        for wid, label, icon_name in items:
            btn = QToolButton(self)
            btn.setObjectName("InspectorTab" if compact else "WorkspaceTab")
            btn.setText(label)
            if icon_name:
                btn.setIcon(icons.icon(icon_name))
                btn.setIconSize(QSize(14 if compact else 15, 14 if compact else 15))
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            else:
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, w=wid: self._on_click(w))
            lay.addWidget(btn)
            self._buttons[wid] = btn
            self._order.append(wid)

    def button(self, wid: str) -> QToolButton | None:
        return self._buttons.get(wid)

    def buttons(self) -> dict[str, QToolButton]:
        return self._buttons

    def _on_click(self, wid: str) -> None:
        self.set_active(wid, animate=True)
        self.workspaceSelected.emit(wid)

    def _sync_indicator(self) -> None:
        if self._active_id in self._buttons:
            self.set_active(self._active_id, animate=False)

    def set_visible_ids(self, visible_ids: set[str]) -> None:
        for wid, btn in self._buttons.items():
            btn.setVisible(wid in visible_ids)
        if self._active_id in self._buttons:
            self._sync_timer.start()

    def set_active(self, wid: str, animate: bool = True) -> None:
        if wid not in self._buttons:
            return
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None
        self._active_id = wid
        for k, b in self._buttons.items():
            b.setChecked(k == wid)
        btn = self._buttons[wid]
        if not btn.isVisible():
            self._ind_w = 0.0
            self.update()
            return
        target_x = float(btn.x()) + 6.0
        target_w = max(14.0, float(btn.width()) - 12.0)

        dur = effective_duration(175) if animate else 0
        if dur <= 0 or self._ind_w <= 1.0:
            self._ind_x = target_x
            self._ind_w = target_w
            self.update()
            return

        start_x, start_w = self._ind_x, self._ind_w
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(dur)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _step(t: float) -> None:
            self._ind_x = start_x + (target_x - start_x) * t
            self._ind_w = start_w + (target_w - start_w) * t
            self.update()

        anim.valueChanged.connect(_step)
        self._anim = anim
        anim.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._active_id in self._buttons:
            self._sync_timer.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._active_id in self._buttons:
            self._sync_timer.start()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._ind_w <= 1.0:
            return
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.height() - 2.5
        rect = QRectF(self._ind_x, y, self._ind_w, 2.0)
        painter.setBrush(QColor(pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 1.0, 1.0)
        painter.end()


# ======================================================================
# Animated Collapsible Panel Section (Open Editorial Style)
# ======================================================================
class AnimatedCollapsibleSection(QWidget):
    """Editorial panel section with hairline separator and smooth expand/collapse."""

    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._title_raw = title
        self._expanded = expanded
        self._anim: QPropertyAnimation | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.header = QToolButton()
        self.header.setObjectName("SectionHeader")
        self.header.setText(title.upper().replace("&", "&&"))
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setIconSize(QSize(13, 13))
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.toggled.connect(self._toggle)
        lay.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        sp = max(6, min(10, theme.current().panel_spacing))
        self.body_layout.setContentsMargins(sp + 2, 3, sp + 2, sp + 2)
        self.body_layout.setSpacing(max(5, min(7, theme.current().ui_spacing)))
        lay.addWidget(self.body)

        self.header.setIcon(icons.icon("chevron_down" if expanded else "chevron_right"))
        self.body.setVisible(expanded)
        if not expanded:
            self.body.setMaximumHeight(0)

    @property
    def title(self) -> str:
        return self._title_raw

    def set_expanded(self, expanded: bool) -> None:
        if self.header.isChecked() != expanded:
            self.header.setChecked(expanded)

    def _toggle(self, on: bool) -> None:
        self._expanded = on
        self.header.setIcon(icons.icon("chevron_down" if on else "chevron_right"))

        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None

        dur = effective_duration(165)
        if dur <= 0 or not self.isVisible():
            self.body.setMaximumHeight(16777215 if on else 0)
            self.body.setVisible(on)
            return

        if on:
            self.body.setVisible(True)
            self.body.setMaximumHeight(16777215)
            target_h = max(1, self.body.sizeHint().height())
            self.body.setMaximumHeight(0)
            start_h, end_h = 0, target_h
        else:
            start_h, end_h = self.body.height(), 0

        anim = QPropertyAnimation(self.body, b"maximumHeight", self)
        anim.setDuration(dur)
        anim.setStartValue(start_h)
        anim.setEndValue(end_h)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)

        def _finish() -> None:
            if self._expanded:
                self.body.setMaximumHeight(16777215)
            else:
                self.body.setVisible(False)

        anim.finished.connect(_finish)
        self._anim = anim
        anim.start()

    def addWidget(self, w: QWidget, stretch: int = 0) -> QWidget:  # noqa: N802
        self.body_layout.addWidget(w, stretch)
        return w

    def addLayout(self, layout) -> None:  # noqa: N802
        self.body_layout.addLayout(layout)

    def addRow(self, label: str, widget: QWidget) -> QWidget:  # noqa: N802
        from .widgets.common import form_row

        self.body_layout.addLayout(form_row(label, widget))
        return widget


# ======================================================================
# Animated Stacked Widget (Smooth Crossfade Between Views/Pages)
# ======================================================================
class AnimatedStackedWidget(QStackedWidget):
    """QStackedWidget with optional smooth crossfade transition when switching pages."""

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        if index == self.currentIndex() or index < 0 or index >= self.count():
            super().setCurrentIndex(index)
            return
        dur = effective_duration(160)
        if dur <= 0 or not self.isVisible() or self.width() < 20 or self.height() < 20:
            super().setCurrentIndex(index)
            return
        snap = self.grab()
        super().setCurrentIndex(index)
        ThemeCrossfadeOverlay(self, snap, dur)


# ======================================================================
# Modern Animated Toggle Switch
# ======================================================================
class ToggleSwitch(QAbstractButton):
    """Sleek animated pill toggle switch with smooth thumb & track interpolation."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"thumb_pos", self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(36, 20)
        self.toggled.connect(self._animate_to)

    def _get_pos(self) -> float:
        return self._pos

    def _set_pos(self, v: float) -> None:
        self._pos = float(v)
        self.update()

    thumb_pos = pyqtProperty(float, _get_pos, _set_pos)

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self.isVisible() or self.signalsBlocked():
            if hasattr(self, "_anim"):
                self._anim.stop()
            self._pos = 1.0 if checked else 0.0
            self.update()

    def _animate_to(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        dur = effective_duration(140)
        if dur <= 0 or not self.isVisible():
            self._pos = target
            self.update()
            return
        self._anim.stop()
        self._anim.setDuration(dur)
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(target)
        self._anim.start()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        track_col = QColor(theme.mix_colors(pal.field_hover, pal.accent, self._pos))
        border_col = QColor(theme.mix_colors(pal.border_strong, pal.accent, self._pos))

        if not self.isEnabled():
            track_col.setAlpha(110)

        painter.setPen(QPen(border_col, 1.0))
        painter.setBrush(track_col)
        painter.drawRoundedRect(QRectF(1.0, 1.0, w - 2.0, h - 2.0), (h - 2.0) / 2.0, (h - 2.0) / 2.0)

        knob_d = h - 6.0
        knob_x = 3.0 + self._pos * (w - knob_d - 6.0)
        knob_col = QColor(pal.accent_text if self._pos > 0.5 else pal.text)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(knob_col)
        painter.drawEllipse(QRectF(knob_x, 3.0, knob_d, knob_d))
        painter.end()


# ======================================================================
# Floating Animated Toast Notification System
# ======================================================================
class _ToastBanner(QWidget):
    closed = pyqtSignal(object)

    def __init__(self, title: str, message: str = "", level: str = "info", duration_ms: int = 3200, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._level = level
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFixedWidth(316)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)

        icon_map = {"success": "check_circle", "warning": "warning", "error": "error", "info": "info"}
        color_map = {"success": "success", "warning": "warning", "error": "danger", "info": "accent"}
        ic_lbl = QLabel()
        ic_lbl.setPixmap(icons.pixmap(icon_map.get(level, "info"), 16, getattr(theme.current(), color_map.get(level, "accent"))))
        lay.addWidget(ic_lbl, 0, Qt.AlignmentFlag.AlignTop)

        txt = QVBoxLayout()
        txt.setSpacing(1)
        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-weight: 600;")
        t_lbl.setWordWrap(True)
        txt.addWidget(t_lbl)
        if message:
            m_lbl = QLabel(message)
            m_lbl.setObjectName("Hint")
            m_lbl.setWordWrap(True)
            txt.addWidget(m_lbl)
        lay.addLayout(txt, 1)

        btn_x = QToolButton()
        btn_x.setObjectName("Flat")
        btn_x.setIcon(icons.icon("close"))
        btn_x.setIconSize(QSize(12, 12))
        btn_x.setFixedSize(20, 20)
        btn_x.clicked.connect(self.dismiss)
        lay.addWidget(btn_x, 0, Qt.AlignmentFlag.AlignTop)

        self.adjustSize()

        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0.0)
        self.setGraphicsEffect(self._effect)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._timer.start(duration_ms)

        self._closing = False
        self._anim: QPropertyAnimation | None = None
        self._fade_in()

    def _fade_in(self) -> None:
        dur = effective_duration(180)
        if dur <= 0:
            self._effect.setOpacity(1.0)
            return
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(dur)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.start()

    def dismiss(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._timer.stop()
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
            self._anim = None
        dur = effective_duration(160)
        if dur <= 0:
            self.closed.emit(self)
            self.deleteLater()
            return
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(dur)
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        self._anim.setEasingCurve(QEasingCurve.Type.InCubic)
        self._anim.finished.connect(self._on_done)
        self._anim.start()

    def _on_done(self) -> None:
        self.closed.emit(self)
        self.deleteLater()

    def paintEvent(self, event) -> None:
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = max(6, min(12, pal.corner_radius + 2))
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        bg = QColor(pal.panel_alt)
        bg.setAlpha(246)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(pal.border_strong), 1.0))
        painter.drawRoundedRect(rect, r, r)

        accent_map = {"success": pal.success, "warning": pal.warning, "error": pal.danger, "info": pal.accent}
        bar_col = QColor(accent_map.get(self._level, pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bar_col)
        painter.drawRoundedRect(QRectF(2.5, 7.0, 3.0, self.height() - 14.0), 1.5, 1.5)
        painter.end()


class ToastManager(QObject):
    """Stacks unobtrusive animated toast notifications in the bottom-right of a window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._toasts: list[_ToastBanner] = []

    def show_toast(self, title: str, message: str = "", level: str = "info", duration_ms: int = 3200) -> None:
        if not preferences.current().toast_notifications or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        banner = _ToastBanner(title, message, level, duration_ms, parent=self._host)
        banner.closed.connect(self._remove)
        self._toasts.append(banner)
        active = [b for b in self._toasts if not b._closing]
        if len(active) > 4:
            active[0].dismiss()
        banner.show()
        banner.raise_()
        self.reposition()

    def _remove(self, banner: _ToastBanner) -> None:
        if banner in self._toasts:
            self._toasts.remove(banner)
            self.reposition()

    def reposition(self) -> None:
        margin_x = 18
        margin_y = 38
        y = self._host.height() - margin_y
        for b in reversed(self._toasts):
            b.adjustSize()
            y -= b.height()
            x = self._host.width() - b.width() - margin_x
            b.move(max(10, x), max(10, y))
            b.raise_()
            y -= 8


# ======================================================================
# Soft Dialog Open Transition
# ======================================================================
def animate_dialog_open(dialog: QWidget) -> None:
    """Apply a subtle fade-in transition when opening a modal dialog."""
    dur = effective_duration(150)
    if dur <= 0:
        return
    dialog.setWindowOpacity(0.0)
    anim = QPropertyAnimation(dialog, b"windowOpacity", dialog)
    anim.setDuration(dur)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.start()
    dialog._open_anim = anim
