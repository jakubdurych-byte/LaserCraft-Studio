"""Animation & Micro-Interaction Utilities for LaserCraft Studio.

Designed for smoothness without compromising responsiveness or accessibility:
- Respects theme/preferences animation settings AND OS reduced-motion preferences.
- Zero stylesheet re-parsing during animations (uses GPU-friendly pixmap crossfades
  and QVariantAnimation/QPropertyAnimation on lightweight scalar properties).
"""

from __future__ import annotations

import os
import sys

from PyQt6.QtCore import (
    QEasingCurve,
    QObject,
    QParallelAnimationGroup,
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
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QAbstractButton,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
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
    """Query OS reduced-motion preference where supported (e.g. Windows SPI)."""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return True
    if sys.platform == "win32":
        try:
            import ctypes

            enabled = ctypes.c_int(1)
            # SPI_GETCLIENTAREAANIMATION = 0x1042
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
    """Scale an animation duration by user speed & intensity (returns 0 when disabled)."""
    if not motion_enabled() or base_ms <= 0:
        return 0
    p = preferences.current()
    speed = max(0.3, min(2.5, float(p.animation_speed)))
    intensity_mult = 1.22 if p.animation_intensity == "expressive" else 1.0
    return max(40, int(round(base_ms * intensity_mult / speed)))


def easing_standard() -> QEasingCurve.Type:
    p = preferences.current()
    return QEasingCurve.Type.OutBack if p.animation_intensity == "expressive" else QEasingCurve.Type.OutCubic


# ======================================================================
# Zero-Stutter Theme & Workspace Crossfade Overlay
# ======================================================================
class ThemeCrossfadeOverlay(QWidget):
    """Captures the window before a theme change and smoothly crossfades it out.

    This avoids re-parsing QSS on every frame, delivering silky 60fps transitions
    across every widget, icon, border, and canvas at once.
    """

    def __init__(self, target: QWidget, snapshot: QPixmap, duration_ms: int = 210) -> None:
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


def crossfade_widget(target: QWidget, apply_fn, duration_ms: int = 210) -> None:
    """Capture ``target``, execute ``apply_fn()``, and crossfade smoothly if motion is enabled."""
    dur = effective_duration(duration_ms)
    if dur <= 0 or not target.isVisible() or target.width() < 20 or target.height() < 20:
        apply_fn()
        return
    snap = target.grab()
    apply_fn()
    ThemeCrossfadeOverlay(target, snap, dur)


# ======================================================================
# Animated Sliding Workspace Navigation Bar
# ======================================================================
class AnimatedWorkspaceNav(QWidget):
    """Horizontal workspace switcher with a smooth gliding accent indicator bar."""

    workspaceSelected = pyqtSignal(str)

    def __init__(self, items: list[tuple[str, str, str]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._buttons: dict[str, QToolButton] = {}
        self._order: list[str] = []
        self._active_id: str = ""
        self._ind_x: float = 0.0
        self._ind_w: float = 0.0
        self._anim: QVariantAnimation | None = None

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 4, 0, 6)
        lay.setSpacing(4)

        for wid, label, icon_name in items:
            btn = QToolButton(self)
            btn.setObjectName("WorkspaceTab")
            btn.setText(label)
            btn.setIcon(icons.icon(icon_name))
            btn.setIconSize(QSize(16, 16))
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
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

    def set_active(self, wid: str, animate: bool = True) -> None:
        if wid not in self._buttons:
            return
        self._active_id = wid
        for k, b in self._buttons.items():
            b.setChecked(k == wid)
        btn = self._buttons[wid]
        target_x = float(btn.x()) + 8.0
        target_w = max(16.0, float(btn.width()) - 16.0)

        dur = effective_duration(200) if animate else 0
        if dur <= 0 or self._ind_w <= 1.0:
            self._ind_x = target_x
            self._ind_w = target_w
            self.update()
            return

        if self._anim is not None:
            self._anim.stop()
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
            QTimer.singleShot(0, lambda: self.set_active(self._active_id, animate=False))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._active_id in self._buttons:
            QTimer.singleShot(0, lambda: self.set_active(self._active_id, animate=False))

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if self._ind_w <= 1.0:
            return
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self.height() - 3.5
        rect = QRectF(self._ind_x, y, self._ind_w, 3.0)

        if pal.gradient_enabled:
            grad = QLinearGradient(rect.left(), 0, rect.right(), 0)
            grad.setColorAt(0.0, QColor(pal.gradient_start))
            grad.setColorAt(1.0, QColor(pal.gradient_end))
            painter.setBrush(grad)
        else:
            painter.setBrush(QColor(pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 1.5, 1.5)

        if pal.ambient_glow and preferences.current().ambient_glow:
            glow = QColor(pal.accent)
            glow.setAlpha(42)
            painter.setBrush(glow)
            painter.drawRoundedRect(rect.adjusted(-4, -3, 4, 1), 3.0, 3.0)
        painter.end()


# ======================================================================
# Animated Collapsible Panel Section
# ======================================================================
class AnimatedCollapsibleSection(QWidget):
    """Panel section with smooth height expand/collapse animation."""

    def __init__(self, title: str, expanded: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(parent)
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
        self.header.setIconSize(QSize(14, 14))
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.toggled.connect(self._toggle)
        lay.addWidget(self.header)

        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        sp = theme.current().panel_spacing
        self.body_layout.setContentsMargins(sp + 2, sp, sp + 2, sp + 2)
        self.body_layout.setSpacing(max(4, theme.current().ui_spacing))
        lay.addWidget(self.body)

        self.header.setIcon(icons.icon("chevron_down" if expanded else "chevron_right"))
        self.body.setVisible(expanded)
        if not expanded:
            self.body.setMaximumHeight(0)

    def _toggle(self, on: bool) -> None:
        self._expanded = on
        self.header.setIcon(icons.icon("chevron_down" if on else "chevron_right"))

        dur = effective_duration(180)
        if dur <= 0 or not self.isVisible():
            self.body.setMaximumHeight(16777215 if on else 0)
            self.body.setVisible(on)
            return

        if self._anim is not None:
            self._anim.stop()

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
        dur = effective_duration(170)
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
    """Modern animated pill toggle switch with smooth thumb & track color interpolation."""

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 22)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"thumb_pos", self)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate_to)

    def _get_pos(self) -> float:
        return self._pos

    def _set_pos(self, v: float) -> None:
        self._pos = float(v)
        self.update()

    thumb_pos = pyqtProperty(float, _get_pos, _set_pos)

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        super().setChecked(checked)
        if not self.isVisible():
            self._pos = 1.0 if checked else 0.0
            self.update()

    def _animate_to(self, checked: bool) -> None:
        target = 1.0 if checked else 0.0
        dur = effective_duration(150)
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

    def __init__(self, title: str, message: str = "", level: str = "info", duration_ms: int = 3400, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._level = level
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFixedWidth(330)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 10, 10, 10)
        lay.setSpacing(10)

        icon_map = {"success": "check_circle", "warning": "warning", "error": "error", "info": "info"}
        color_map = {"success": "success", "warning": "warning", "error": "danger", "info": "accent"}
        ic_lbl = QLabel()
        ic_lbl.setPixmap(icons.pixmap(icon_map.get(level, "info"), 18, getattr(theme.current(), color_map.get(level, "accent"))))
        lay.addWidget(ic_lbl, 0, Qt.AlignmentFlag.AlignTop)

        txt = QVBoxLayout()
        txt.setSpacing(2)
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
        btn_x.setIconSize(QSize(13, 13))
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
        self._fade_in()

    def _fade_in(self) -> None:
        dur = effective_duration(200)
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
        dur = effective_duration(180)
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
        r = max(6, pal.corner_radius)
        rect = QRectF(1.0, 1.0, self.width() - 2.0, self.height() - 2.0)

        bg = QColor(pal.panel_alt)
        bg.setAlpha(245)
        painter.setBrush(bg)
        painter.setPen(QPen(QColor(pal.border_strong), 1.0))
        painter.drawRoundedRect(rect, r, r)

        # Left semantic accent bar
        accent_map = {"success": pal.success, "warning": pal.warning, "error": pal.danger, "info": pal.accent}
        bar_col = QColor(accent_map.get(self._level, pal.accent))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bar_col)
        painter.drawRoundedRect(QRectF(2.5, 6.0, 3.5, self.height() - 12.0), 1.75, 1.75)
        painter.end()


class ToastManager(QObject):
    """Stacks smooth non-blocking toast notifications in the bottom-right of a window."""

    def __init__(self, host: QWidget) -> None:
        super().__init__(host)
        self._host = host
        self._toasts: list[_ToastBanner] = []

    def show_toast(self, title: str, message: str = "", level: str = "info", duration_ms: int = 3400) -> None:
        if not preferences.current().toast_notifications or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return
        banner = _ToastBanner(title, message, level, duration_ms, parent=self._host)
        banner.closed.connect(self._remove)
        self._toasts.append(banner)
        if len(self._toasts) > 4:
            self._toasts[0].dismiss()
        banner.show()
        banner.raise_()
        self.reposition()

    def _remove(self, banner: _ToastBanner) -> None:
        if banner in self._toasts:
            self._toasts.remove(banner)
            self.reposition()

    def reposition(self) -> None:
        margin_x = 18
        margin_y = 38  # clear status bar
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
    dur = effective_duration(160)
    if dur <= 0:
        return
    dialog.setWindowOpacity(0.0)
    anim = QPropertyAnimation(dialog, b"windowOpacity", dialog)
    anim.setDuration(dur)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.start()
    dialog._open_anim = anim  # keep reference alive
