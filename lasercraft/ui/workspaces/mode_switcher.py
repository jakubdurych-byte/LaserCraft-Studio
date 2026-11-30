"""Compact Creative Suite Mode Switcher Bar (Photo | Raster | Vector | Trace | Laser | Motion | Video | Export)."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QToolButton,
    QWidget,
)

from lasercraft.ui import icons
from lasercraft.ui.widgets.common import tool_button, vdivider
from .registry import MODE_BY_ID, WORKSPACE_MODES


class WorkspaceModeBar(QFrame):
    """Sleek 32px top mode navigation bar with responsive compact dropdown + Send To handoff."""

    modeSelected = pyqtSignal(str)
    previousModeRequested = pyqtSignal()
    sendToRequested = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ModeSwitcherBar")
        self.setFixedHeight(32)
        self._active_mode: str = "raster"
        self._compact: bool = False
        self._buttons: dict[str, QToolButton] = {}

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 0, 10, 0)
        lay.setSpacing(4)

        # Quick return to previous workspace button
        self.btn_back = tool_button("chevron_left", "Return to Previous Workspace (Alt+Left)", self.previousModeRequested.emit, size=13)
        self.btn_back.setFixedSize(24, 24)
        self.btn_back.setEnabled(False)
        lay.addWidget(self.btn_back)

        lay.addStretch(1)

        # Full segmented mode bar (visible on standard/wide windows)
        self._seg_host = QWidget()
        self._seg_host.setStyleSheet("background: transparent;")
        slay = QHBoxLayout(self._seg_host)
        slay.setContentsMargins(0, 0, 0, 0)
        slay.setSpacing(2)

        for mode in WORKSPACE_MODES:
            btn = QToolButton()
            btn.setObjectName("ModeTabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setIcon(icons.icon(mode.icon))
            btn.setIconSize(QSize(13, 13))
            btn.setText(mode.label)
            btn.setFixedHeight(25)
            btn.setToolTip(f"{mode.label} Workspace ({mode.shortcut})\n{mode.description}")
            btn.clicked.connect(lambda _=False, mid=mode.id: self.modeSelected.emit(mid))
            slay.addWidget(btn)
            self._buttons[mode.id] = btn
        lay.addWidget(self._seg_host)

        # Compact dropdown switcher (auto-shown on narrow windows < 960px)
        self.btn_compact = QPushButton("Raster")
        self.btn_compact.setObjectName("ThemePill")
        self.btn_compact.setIcon(icons.icon("mode_raster"))
        self.btn_compact.setIconSize(QSize(13, 13))
        self.btn_compact.setFixedHeight(25)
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
        self.btn_send_to.setFixedHeight(24)
        self.btn_send_to.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send_to.setToolTip("Continue editing or send current artwork to another workspace")
        self.btn_send_to.clicked.connect(self._show_send_to_menu)
        lay.addWidget(self.btn_send_to)

        self.set_active_mode("raster")

    def set_active_mode(self, mode_id: str) -> None:
        self._active_mode = mode_id
        for mid, btn in self._buttons.items():
            btn.blockSignals(True)
            btn.setChecked(mid == mode_id)
            btn.blockSignals(False)
        spec = MODE_BY_ID.get(mode_id)
        if spec:
            self.btn_compact.setText(f"{spec.label} ▾")
            self.btn_compact.setIcon(icons.icon(spec.icon))
        self.refresh_icons()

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
        self._seg_host.setVisible(not compact)
        self.btn_compact.setVisible(compact)

    def refresh_icons(self) -> None:
        self.btn_back.setIcon(icons.icon("chevron_left"))
        self.btn_send_to.setIcon(icons.icon("send"))
        for mode in WORKSPACE_MODES:
            btn = self._buttons.get(mode.id)
            if btn:
                btn.setIcon(icons.icon(mode.icon, "accent" if mode.id == self._active_mode else None))
        spec = MODE_BY_ID.get(self._active_mode)
        if spec:
            self.btn_compact.setIcon(icons.icon(spec.icon, "accent"))

    def _show_compact_menu(self) -> None:
        menu = QMenu(self)
        for mode in WORKSPACE_MODES:
            act = menu.addAction(icons.icon(mode.icon), f"{mode.label}   ({mode.shortcut})")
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
            menu.addAction(icons.icon(ic), label, lambda _=False, tid=target_id: self.sendToRequested.emit(tid))
        menu.exec(self.btn_send_to.mapToGlobal(self.btn_send_to.rect().bottomLeft()))
