"""Compact Grouped Creative Tool Rail with Expandable Sub-Tool Flyouts."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPolygonF
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons, preferences, theme
from .widgets.common import escape_amp, kbd_badge, separator


class _ToolFlyoutPopup(QFrame):
    """Floating popup revealing sub-tools in an expandable tool group."""

    toolPicked = pyqtSignal(str)

    def __init__(
        self,
        group_label: str,
        tool_ids: list[str],
        catalog: dict[str, dict[str, str]],
        active_id: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setObjectName("ToolFlyout")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(2)

        hdr = QLabel(group_label.upper())
        hdr.setObjectName("SectionTitle")
        hdr.setContentsMargins(6, 0, 6, 2)
        lay.addWidget(hdr)

        for tid in tool_ids:
            info = catalog.get(tid)
            if not info:
                continue
            row_btn = QToolButton()
            row_btn.setCheckable(True)
            row_btn.setChecked(tid == active_id)
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row_btn.setIcon(icons.icon(info["icon"]))
            row_btn.setIconSize(QSize(16, 16))
            sc = f"   [{info['shortcut']}]" if info.get("shortcut") else ""
            row_btn.setText(escape_amp(f"{info['name']}{sc}"))
            row_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row_btn.setMinimumWidth(178)
            row_btn.setMinimumHeight(30)
            row_btn.clicked.connect(lambda _=False, t=tid: self._pick(t))
            lay.addWidget(row_btn)

    def _pick(self, tid: str) -> None:
        self.toolPicked.emit(tid)
        self.close()


class _ToolGroupButton(QToolButton):
    """Tool button supporting grouped sub-tools with a crisp corner flyout triangle."""

    flyoutRequested = pyqtSignal()

    def __init__(self, has_group: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._has_group = has_group
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(280)
        self._hold_timer.timeout.connect(self._on_hold)
        self._hold_triggered = False

    def _on_hold(self) -> None:
        if self._has_group:
            self._hold_triggered = True
            self.flyoutRequested.emit()

    def mousePressEvent(self, event) -> None:
        self._hold_triggered = False
        if self._has_group and event.button() == Qt.MouseButton.RightButton:
            self.flyoutRequested.emit()
            return
        if self._has_group and event.button() == Qt.MouseButton.LeftButton:
            # Clicking bottom-right corner notch opens flyout immediately
            p = event.position()
            if p.x() >= self.width() - 10 and p.y() >= self.height() - 10:
                self.flyoutRequested.emit()
                return
            self._hold_timer.start()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._hold_timer.stop()
        if self._hold_triggered:
            self._hold_triggered = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        pal = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Subtle active accent bar on left edge when selected
        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.accent))
            painter.drawRoundedRect(QRectF(1.0, 7.0, 2.5, max(8.0, float(self.height()) - 14.0)), 1.2, 1.2)

        # Tiny bottom-right corner triangle for expandable tool groups
        if self._has_group:
            w, h = float(self.width()), float(self.height())
            tri = QPolygonF([QPointF(w - 3.5, h - 3.5), QPointF(w - 8.5, h - 3.5), QPointF(w - 3.5, h - 8.5)])
            col = QColor(pal.accent if self.isChecked() else pal.text_faint)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawPolygon(tri)
        painter.end()


class StudioToolRail(QWidget):
    """Left canvas tool palette with grouped flyouts, custom layouts & zero vertical overflow."""

    toolSelected = pyqtSignal(str)
    customizeRequested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ToolRailSurface")
        self._catalog: dict[str, dict[str, str]] = {}
        self._active_tool: str = "vec_select"
        self._group_active: dict[str, str] = dict(getattr(preferences.current(), "tool_group_last_used", {}) or {})
        self._custom_groups: list[dict[str, Any]] | None = None
        self._slot_buttons: list[tuple[_ToolGroupButton, str, str, list[str]]] = []
        self._flyout: _ToolFlyoutPopup | None = None

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 6)
        outer.setSpacing(2)

        self._scroll = QScrollArea(self)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setStyleSheet("background: transparent;")

        self._body = QWidget()
        self._body.setStyleSheet("background: transparent;")
        self._lay = QVBoxLayout(self._body)
        self._lay.setContentsMargins(5, 8, 5, 4)
        self._lay.setSpacing(3)
        self._scroll.setWidget(self._body)
        outer.addWidget(self._scroll, 1)

        # Bottom compact "Customize" button pinned cleanly below scroll area
        self._btn_cfg = QToolButton(self)
        self._btn_cfg.setObjectName("Flat")
        self._btn_cfg.setIcon(icons.icon("more"))
        self._btn_cfg.setIconSize(QSize(14, 14))
        self._btn_cfg.setFixedSize(28, 24)
        self._btn_cfg.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn_cfg.setToolTip("Customize Tool Rail...")
        self._btn_cfg.clicked.connect(self.customizeRequested.emit)
        outer.addWidget(self._btn_cfg, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_catalog(self, catalog: dict[str, dict[str, str]]) -> None:
        self._catalog = catalog

    def set_groups(self, groups: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None) -> None:
        """Apply workspace-specific tool groups (or None to fall back to global TOOL_GROUPS)."""
        self._custom_groups = list(groups) if groups is not None else None
        self.rebuild()

    def rebuild(
        self,
        *,
        items: list[str] | None = None,
        display_mode: str | None = None,
        icon_size: int | None = None,
        button_size: int | None = None,
        grouped: bool | None = None,
    ) -> None:
        p = preferences.current()
        mode = display_mode if display_mode is not None else p.toolbar_display_mode
        ic_sz = icon_size if icon_size is not None else p.toolbar_icon_size
        btn_sz = button_size if button_size is not None else p.toolbar_button_size
        eff_items = items if items is not None else p.toolbar_items
        # Always allow grouped mode when mode-specific groups are active unless user switched to icons_and_labels or custom flat list
        use_grouped = (
            grouped
            if grouped is not None
            else (p.grouped_toolbar and mode == "icons_only" and (self._custom_groups is not None or eff_items == preferences.DEFAULT_TOOLBAR_ITEMS))
        )

        # Clear existing layout cleanly (detach immediately so old buttons never linger at 0,0!)
        while self._lay.count():
            it = self._lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._slot_buttons.clear()
        self._btn_cfg.setIcon(icons.icon("more"))

        if use_grouped:
            self.setFixedWidth(max(44, btn_sz + 10))
            active_groups = self._custom_groups if self._custom_groups is not None else preferences.TOOL_GROUPS
            for grp in active_groups:
                if grp.get("separator"):
                    sep = separator()
                    sep.setContentsMargins(4, 3, 4, 3)
                    self._lay.addSpacing(3)
                    self._lay.addWidget(sep)
                    self._lay.addSpacing(3)
                    continue
                gid = grp["id"]
                glabel = grp["label"]
                tids = [t for t in grp["tools"] if t in self._catalog]
                if not tids:
                    continue
                cur_tid = self._group_active.get(gid, tids[0])
                if cur_tid not in tids:
                    cur_tid = tids[0]
                self._group_active[gid] = cur_tid

                btn = _ToolGroupButton(has_group=len(tids) > 1, parent=self._body)
                btn.setFixedSize(btn_sz, btn_sz)
                btn.setIconSize(QSize(ic_sz, ic_sz))
                self._bind_button(btn, cur_tid, glabel, tids)
                btn.clicked.connect(lambda _=False, g=gid: self._select_group_tool(g))
                btn.flyoutRequested.connect(lambda b=btn, gl=glabel, ts=tids, g=gid: self._open_flyout(b, gl, ts, g))
                self._lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
                self._slot_buttons.append((btn, gid, glabel, tids))
        else:
            tokens = eff_items
            self.setFixedWidth(138 if mode == "icons_and_labels" else max(44, btn_sz + 10))
            for tok in tokens:
                if tok == "---":
                    self._lay.addSpacing(2)
                    self._lay.addWidget(separator())
                    self._lay.addSpacing(2)
                elif tok.startswith("@"):
                    lbl = QLabel(tok[1:].upper())
                    lbl.setObjectName("SectionTitle")
                    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    self._lay.addWidget(lbl)
                elif tok in self._catalog:
                    btn = _ToolGroupButton(has_group=False, parent=self._body)
                    btn.setIconSize(QSize(ic_sz, ic_sz))
                    if mode == "icons_and_labels":
                        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                        btn.setMinimumHeight(max(26, btn_sz - 2))
                        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                    else:
                        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
                        btn.setFixedSize(btn_sz, btn_sz)
                    self._bind_button(btn, tok, "", [tok], show_text=(mode == "icons_and_labels"))
                    btn.clicked.connect(lambda _=False, t=tok: self.toolSelected.emit(t))
                    self._lay.addWidget(btn)
                    self._slot_buttons.append((btn, tok, "", [tok]))

        self._lay.addStretch(1)
        self.set_active_tool(self._active_tool)

    def _bind_button(
        self,
        btn: _ToolGroupButton,
        tid: str,
        grp_label: str,
        tids: list[str],
        show_text: bool = False,
    ) -> None:
        info = self._catalog.get(tid, {"name": tid, "icon": "select", "shortcut": "", "tooltip": tid})
        btn.setIcon(icons.icon(info["icon"]))
        if show_text:
            btn.setText(escape_amp(info["name"]))
        sc = f" ({info['shortcut']})" if info.get("shortcut") else ""
        if len(tids) > 1:
            gword = f"{grp_label.lower()} " if grp_label else ""
            extra = f"\nHold or right-click for {len(tids)} {gword}tools"
        else:
            extra = ""
        btn.setToolTip(f"{info.get('tooltip') or info['name']}{sc}{extra}")

    def _select_group_tool(self, gid: str) -> None:
        tid = self._group_active.get(gid)
        if tid:
            self.toolSelected.emit(tid)

    def _open_flyout(self, anchor: _ToolGroupButton, grp_label: str, tids: list[str], gid: str) -> None:
        if self._flyout is not None:
            try:
                self._flyout.close()
            except RuntimeError:
                pass
        pop = _ToolFlyoutPopup(grp_label, tids, self._catalog, self._active_tool, parent=self)
        pop.toolPicked.connect(lambda t: self._on_flyout_picked(gid, t))
        pop.destroyed.connect(lambda: setattr(self, "_flyout", None) if self._flyout is pop else None)
        self._flyout = pop
        pop.adjustSize()
        pos = anchor.mapToGlobal(QPoint(anchor.width() + 6, -4))
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 4, min(pos.x(), avail.right() - pop.width() - 4))
            y = max(avail.top() + 4, min(pos.y(), avail.bottom() - pop.height() - 4))
            pos = QPoint(x, y)
        pop.move(pos)
        pop.show()

    def _on_flyout_picked(self, gid: str, tid: str) -> None:
        self._group_active[gid] = tid
        self._persist_last_used(gid, tid)
        self.toolSelected.emit(tid)

    def _persist_last_used(self, gid: str, tid: str) -> None:
        p = preferences.current()
        if getattr(p, "tool_group_last_used", None) is None:
            p.tool_group_last_used = {}
        if p.tool_group_last_used.get(gid) != tid:
            p.tool_group_last_used[gid] = tid
            preferences.manager().save(emit=False)

    def set_active_tool(self, tool_id: str) -> None:
        self._active_tool = tool_id
        for btn, gid, glabel, tids in self._slot_buttons:
            in_slot = tool_id in tids
            if in_slot and len(tids) > 1:
                self._group_active[gid] = tool_id
                self._persist_last_used(gid, tool_id)
                self._bind_button(btn, tool_id, glabel, tids, show_text=(btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon))
            btn.setChecked(in_slot)

    def _show_context_menu(self, pos) -> None:
        p = preferences.current()
        menu = QMenu(self)
        a_grp = menu.addAction("Grouped Tool Flyouts (Compact)")
        a_grp.setCheckable(True)
        a_grp.setChecked(p.grouped_toolbar)
        a_grp.triggered.connect(self._toggle_grouped)
        menu.addSeparator()
        menu.addAction(icons.icon("toolbar"), "Customize Toolbar...", self.customizeRequested.emit)
        menu.exec(self.mapToGlobal(pos))

    def _toggle_grouped(self, checked: bool) -> None:
        preferences.current().grouped_toolbar = checked
        preferences.manager().save(emit=False)
        self.rebuild()
