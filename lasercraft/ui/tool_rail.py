"""Compact Grouped Creative Tool Rail with Expandable Flyouts, Hover Previews, Favorites & Recents."""

from __future__ import annotations

from dataclasses import replace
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
from .tool_preview import TOOL_PREVIEWS, ToolPreviewSpec, get_tool_preview, preview_manager
from .widgets.common import escape_amp, separator


def _resolve_tool_info(tid: str, catalog: dict[str, dict[str, str]]) -> dict[str, str] | None:
    """Resolve icon/name/shortcut/tooltip for any canvas tool or ``act:*`` quick action."""
    if tid in catalog:
        return catalog[tid]
    spec = TOOL_PREVIEWS.get(tid)
    if spec is not None:
        return {
            "id": spec.id,
            "name": spec.name,
            "icon": spec.icon,
            "shortcut": spec.shortcut,
            "tooltip": spec.description,
        }
    return None


class _ToolFlyoutPopup(QFrame):
    """Floating popup revealing sub-tools in an expandable tool group."""

    toolPicked = pyqtSignal(str)

    def __init__(
        self,
        group_label: str,
        tool_ids: list[str],
        catalog: dict[str, dict[str, str]],
        active_id: str,
        *,
        favorite_tools: set[str] | None = None,
        on_toggle_favorite: Callable[[str], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setObjectName("ToolFlyout")
        favs = favorite_tools or set()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(2)

        hdr = QLabel(group_label.upper())
        hdr.setObjectName("SectionTitle")
        hdr.setContentsMargins(6, 0, 6, 2)
        lay.addWidget(hdr)

        pmgr = preview_manager()
        for tid in tool_ids:
            info = _resolve_tool_info(tid, catalog)
            if not info:
                continue
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(2)

            row_btn = QToolButton()
            row_btn.setCheckable(not tid.startswith("act:"))
            row_btn.setChecked(tid == active_id)
            row_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            row_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row_btn.setIcon(icons.icon(info["icon"]))
            row_btn.setIconSize(QSize(16, 16))
            sc = f"   [{info['shortcut']}]" if info.get("shortcut") else ""
            row_btn.setText(escape_amp(f"{info['name']}{sc}"))
            row_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            row_btn.setMinimumWidth(174)
            row_btn.setMinimumHeight(30)
            row_btn.clicked.connect(lambda _=False, t=tid: self._pick(t))
            pmgr.attach(row_btn, get_tool_preview(tid, info))
            row.addWidget(row_btn, 1)

            if on_toggle_favorite is not None:
                is_fav = tid in favs
                pin_btn = QToolButton()
                pin_btn.setObjectName("Flat")
                pin_btn.setCheckable(True)
                pin_btn.setChecked(is_fav)
                pin_btn.setFixedSize(24, 24)
                pin_btn.setIcon(icons.icon("star_fill" if is_fav else "pin", "accent" if is_fav else None))
                pin_btn.setIconSize(QSize(13, 13))
                pin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                pin_btn.setToolTip("Unpin from Favorites" if is_fav else "Pin to Favorites")
                pin_btn.clicked.connect(lambda _=False, t=tid, cb=on_toggle_favorite: self._pin(t, cb))
                row.addWidget(pin_btn)

            lay.addLayout(row)

    def _pick(self, tid: str) -> None:
        preview_manager().hide_now()
        self.toolPicked.emit(tid)
        self.close()

    def _pin(self, tid: str, cb: Callable[[str], None]) -> None:
        preview_manager().hide_now()
        self.close()
        cb(tid)

    def hideEvent(self, event) -> None:
        preview_manager().hide_now()
        super().hideEvent(event)


class _ToolGroupButton(QToolButton):
    """Tool button supporting grouped sub-tools, pinned badges, quick actions & flyouts."""

    flyoutRequested = pyqtSignal()
    contextMenuRequested = pyqtSignal(QPoint)

    def __init__(
        self,
        has_group: bool,
        *,
        is_action: bool = False,
        is_pinned: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._has_group = has_group
        self._is_action = is_action
        self._is_pinned = is_pinned
        self.setCheckable(not is_action)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hold_timer = QTimer(self)
        self._hold_timer.setSingleShot(True)
        self._hold_timer.setInterval(280)
        self._hold_timer.timeout.connect(self._on_hold)
        self._hold_triggered = False

    def _on_hold(self) -> None:
        if self._has_group:
            self._hold_triggered = True
            preview_manager().hide_now()
            self.flyoutRequested.emit()

    def mousePressEvent(self, event) -> None:
        self._hold_triggered = False
        if event.button() == Qt.MouseButton.RightButton:
            preview_manager().hide_now()
            shift_held = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if self._has_group and not shift_held:
                self.flyoutRequested.emit()
            else:
                self.contextMenuRequested.emit(event.globalPosition().toPoint())
            event.accept()
            return
        if self._has_group and event.button() == Qt.MouseButton.LeftButton:
            # Clicking bottom-right corner notch opens flyout immediately
            p = event.position()
            if p.x() >= self.width() - 10 and p.y() >= self.height() - 10:
                preview_manager().hide_now()
                self.flyoutRequested.emit()
                event.accept()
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

        # Signature active laser-bar indicator + subtle ambient aura on left edge when selected
        if self.isChecked():
            acc = QColor(pal.accent)
            bar_r = QRectF(1.0, 6.0, 2.8, max(10.0, float(self.height()) - 12.0))
            painter.setPen(Qt.PenStyle.NoPen)
            if pal.ambient_glow and preferences.current().ambient_glow:
                glow = QColor(acc)
                glow.setAlpha(68 if pal.dark else 36)
                painter.setBrush(glow)
                painter.drawRoundedRect(bar_r.adjusted(-1.0, -2.0, 2.5, 2.0), 2.6, 2.6)
            painter.setBrush(acc)
            painter.drawRoundedRect(bar_r, 1.4, 1.4)

        # Subtle top-right accent pin dot on pinned favorites
        if self._is_pinned:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(pal.accent))
            painter.drawEllipse(QPointF(float(self.width()) - 5.5, 5.5), 2.2, 2.2)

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
    """Left canvas tool palette with grouped flyouts, hover previews, favorites, recents & customization."""

    toolSelected = pyqtSignal(str)
    actionTriggered = pyqtSignal(str)
    customizeRequested = pyqtSignal()
    favoritesChanged = pyqtSignal()
    resetWorkspaceToolbarRequested = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ToolRailSurface")
        self._catalog: dict[str, dict[str, str]] = {}
        self._workspace_mode: str = "raster"
        self._workspace_accent: str | None = None
        self._active_tool: str = "vec_select"
        self._group_active: dict[str, str] = dict(getattr(preferences.current(), "tool_group_last_used", {}) or {})
        self._custom_groups: list[dict[str, Any]] | None = None
        self._slot_buttons: list[tuple[_ToolGroupButton, str, str, list[str]]] = []
        self._fav_buttons: list[tuple[_ToolGroupButton, str]] = []
        self._recent_buttons: list[tuple[_ToolGroupButton, str]] = []
        self._action_buttons: dict[str, list[_ToolGroupButton]] = {}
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
        self._lay.setContentsMargins(5, 7, 5, 4)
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
        self._btn_cfg.setToolTip("Customize Workspace Toolbar...")
        self._btn_cfg.clicked.connect(self.customizeRequested.emit)
        outer.addWidget(self._btn_cfg, 0, Qt.AlignmentFlag.AlignHCenter)

    def set_catalog(self, catalog: dict[str, dict[str, str]]) -> None:
        self._catalog = catalog

    def set_groups(self, groups: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None) -> None:
        """Apply workspace-specific tool groups (or None to fall back to global TOOL_GROUPS)."""
        self._custom_groups = list(groups) if groups is not None else None
        self.rebuild()

    def set_workspace_mode(
        self,
        mode_id: str,
        groups: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
    ) -> None:
        """Switch the active workspace mode and apply its default or user-customized toolbar."""
        self._workspace_mode = mode_id or "raster"
        self._custom_groups = list(groups) if groups is not None else None
        self.rebuild()

    def set_workspace_accent(self, accent_hex: str | None) -> None:
        self._workspace_accent = accent_hex
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        pal = theme.current()
        acc = QColor(self._workspace_accent or pal.accent)
        p = QPainter(self)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(acc)
        p.drawRect(QRectF(0.0, 0.0, float(self.width()), 2.0))
        p.end()

    @property
    def workspace_mode(self) -> str:
        return self._workspace_mode

    def _valid_id(self, tid: str) -> bool:
        return _resolve_tool_info(tid, self._catalog) is not None

    def _add_divider(self) -> None:
        sep = separator()
        sep.setContentsMargins(4, 2, 4, 2)
        self._lay.addSpacing(2)
        self._lay.addWidget(sep)
        sep.show()
        self._lay.addSpacing(2)

    def _add_micro_tag(self, text: str) -> None:
        lbl = QLabel(text)
        lbl.setObjectName("RailMicroTag")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lay.addWidget(lbl)
        lbl.show()

    def rebuild(
        self,
        *,
        items: list[str] | None = None,
        display_mode: str | None = None,
        icon_size: int | None = None,
        button_size: int | None = None,
        grouped: bool | None = None,
    ) -> None:
        preview_manager().hide_now()
        p = preferences.current()
        mode = display_mode if display_mode is not None else p.toolbar_display_mode
        ic_sz = icon_size if icon_size is not None else p.toolbar_icon_size
        btn_sz = button_size if button_size is not None else p.toolbar_button_size

        ws_custom_items = (p.workspace_toolbars or {}).get(self._workspace_mode) if items is None else None
        eff_items = items if items is not None else (ws_custom_items if ws_custom_items else p.toolbar_items)

        use_grouped = (
            grouped
            if grouped is not None
            else (
                p.grouped_toolbar
                and mode == "icons_only"
                and not ws_custom_items
                and (self._custom_groups is not None or eff_items == preferences.DEFAULT_TOOLBAR_ITEMS)
            )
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
        self._fav_buttons.clear()
        self._recent_buttons.clear()
        self._action_buttons.clear()
        self._btn_cfg.setIcon(icons.icon("more"))

        show_labels = (not use_grouped) and mode == "icons_and_labels"
        self.setFixedWidth(142 if show_labels else max(44, btn_sz + 12))

        hidden_set = set((p.workspace_hidden_tools or {}).get(self._workspace_mode, []))
        primary_visible_ids: set[str] = set()

        # --- 1. Pinned Favorite Tools (top of rail when non-empty) ---
        fav_ids = [t for t in (p.favorite_tools or []) if self._valid_id(t)]
        if fav_ids:
            self._add_micro_tag("PIN")
            for tid in fav_ids:
                is_act = tid.startswith("act:")
                btn = self._make_rail_button(
                    tid,
                    has_group=False,
                    is_action=is_act,
                    is_pinned=True,
                    btn_sz=btn_sz,
                    ic_sz=ic_sz,
                    show_labels=show_labels,
                )
                self._bind_button(btn, tid, "", [tid], show_text=show_labels)
                if is_act:
                    btn.clicked.connect(lambda _=False, a=tid: self._trigger_action(a))
                    self._action_buttons.setdefault(tid, []).append(btn)
                else:
                    btn.clicked.connect(lambda _=False, t=tid: self.toolSelected.emit(t))
                btn.contextMenuRequested.connect(
                    lambda gp, t=tid: self._show_tool_context_menu(gp, t, None)
                )
                self._lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter if not show_labels else Qt.AlignmentFlag(0))
                self._fav_buttons.append((btn, tid))
                primary_visible_ids.add(tid)
            self._add_divider()

        # --- 2. Primary Workspace Tool Groups / Custom Flat Items ---
        if use_grouped:
            active_groups = self._custom_groups if self._custom_groups is not None else preferences.TOOL_GROUPS
            pending_sep = False
            any_added = False
            for grp in active_groups:
                if grp.get("separator"):
                    if any_added:
                        pending_sep = True
                    continue
                gid = grp["id"]
                if gid in hidden_set:
                    continue
                glabel = grp["label"]
                tids = [t for t in grp["tools"] if self._valid_id(t) and t not in hidden_set]
                if not tids:
                    continue
                if pending_sep:
                    self._add_divider()
                    pending_sep = False
                any_added = True

                cur_tid = self._group_active.get(gid, tids[0])
                if cur_tid not in tids:
                    cur_tid = tids[0]
                self._group_active[gid] = cur_tid
                is_act = len(tids) == 1 and cur_tid.startswith("act:")

                btn = self._make_rail_button(
                    cur_tid,
                    has_group=len(tids) > 1,
                    is_action=is_act,
                    is_pinned=False,
                    btn_sz=btn_sz,
                    ic_sz=ic_sz,
                    show_labels=False,
                )
                self._bind_button(btn, cur_tid, glabel, tids, show_text=False)
                if is_act:
                    btn.clicked.connect(lambda _=False, a=cur_tid: self._trigger_action(a))
                    self._action_buttons.setdefault(cur_tid, []).append(btn)
                else:
                    btn.clicked.connect(lambda _=False, g=gid: self._select_group_tool(g))
                btn.flyoutRequested.connect(lambda b=btn, gl=glabel, ts=tids, g=gid: self._open_flyout(b, gl, ts, g))
                btn.contextMenuRequested.connect(
                    lambda gp, g=gid: self._show_tool_context_menu(gp, self._group_active.get(g, g), g)
                )
                self._lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter)
                self._slot_buttons.append((btn, gid, glabel, tids))
                primary_visible_ids.add(cur_tid)
        else:
            pending_sep = False
            any_added = False
            for tok in eff_items:
                if tok == "---":
                    if any_added:
                        pending_sep = True
                    continue
                if tok.startswith("@"):
                    if pending_sep:
                        self._add_divider()
                        pending_sep = False
                    lbl = QLabel(tok[1:].upper())
                    lbl.setObjectName("SectionTitle")
                    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    self._lay.addWidget(lbl)
                    continue
                if tok in hidden_set or not self._valid_id(tok):
                    continue
                if pending_sep:
                    self._add_divider()
                    pending_sep = False
                any_added = True

                is_act = tok.startswith("act:")
                btn = self._make_rail_button(
                    tok,
                    has_group=False,
                    is_action=is_act,
                    is_pinned=False,
                    btn_sz=btn_sz,
                    ic_sz=ic_sz,
                    show_labels=show_labels,
                )
                self._bind_button(btn, tok, "", [tok], show_text=show_labels)
                if is_act:
                    btn.clicked.connect(lambda _=False, a=tok: self._trigger_action(a))
                    self._action_buttons.setdefault(tok, []).append(btn)
                else:
                    btn.clicked.connect(lambda _=False, t=tok: self.toolSelected.emit(t))
                btn.contextMenuRequested.connect(
                    lambda gp, t=tok: self._show_tool_context_menu(gp, t, t)
                )
                self._lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignHCenter if not show_labels else Qt.AlignmentFlag(0))
                self._slot_buttons.append((btn, tok, "", [tok]))
                primary_visible_ids.add(tok)

        # --- 3. Compact Recently Used Tools (fills empty rail space productively without duplicates) ---
        self._lay.addStretch(1)
        if getattr(p, "show_recent_tools", True):
            rec_candidates = [
                t
                for t in (p.recent_tools or [])
                if self._valid_id(t) and not t.startswith("act:") and t not in primary_visible_ids
            ][:3]
            if rec_candidates:
                self._add_divider()
                self._add_micro_tag("REC")
                for tid in rec_candidates:
                    btn = self._make_rail_button(
                        tid,
                        has_group=False,
                        is_action=False,
                        is_pinned=False,
                        btn_sz=max(26, btn_sz - 2),
                        ic_sz=max(14, ic_sz - 1),
                        show_labels=show_labels,
                    )
                    self._bind_button(btn, tid, "", [tid], show_text=show_labels)
                    btn.clicked.connect(lambda _=False, t=tid: self.toolSelected.emit(t))
                    btn.contextMenuRequested.connect(
                        lambda gp, t=tid: self._show_tool_context_menu(gp, t, None)
                    )
                    self._lay.addWidget(
                        btn, 0, Qt.AlignmentFlag.AlignHCenter if not show_labels else Qt.AlignmentFlag(0)
                    )
                    self._recent_buttons.append((btn, tid))

        self.set_active_tool(self._active_tool)
        for btn, *_ in self._slot_buttons:
            btn.show()
        for btn, _ in self._fav_buttons:
            btn.show()
        for btn, _ in self._recent_buttons:
            btn.show()
        self._lay.activate()
        self._body.updateGeometry()
        self.update()

    def _make_rail_button(
        self,
        tid: str,
        *,
        has_group: bool,
        is_action: bool,
        is_pinned: bool,
        btn_sz: int,
        ic_sz: int,
        show_labels: bool,
    ) -> _ToolGroupButton:
        btn = _ToolGroupButton(
            has_group=has_group,
            is_action=is_action,
            is_pinned=is_pinned,
            parent=self._body,
        )
        btn.setIconSize(QSize(ic_sz, ic_sz))
        if show_labels:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            btn.setMinimumHeight(max(26, btn_sz - 2))
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        else:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            btn.setFixedSize(btn_sz, btn_sz)
        return btn

    def _bind_button(
        self,
        btn: _ToolGroupButton,
        tid: str,
        grp_label: str,
        tids: list[str],
        show_text: bool = False,
    ) -> None:
        info = _resolve_tool_info(tid, self._catalog) or {
            "name": tid,
            "icon": "select",
            "shortcut": "",
            "tooltip": tid,
        }
        btn.setIcon(icons.icon(info["icon"]))
        if show_text:
            btn.setText(escape_amp(info["name"]))
        spec = get_tool_preview(tid, info)
        if len(tids) > 1:
            gword = grp_label or "Group"
            group_hint = f"Hold or right-click for {len(tids)} {gword.lower()} tools."
            tip_text = f"{spec.tip} {group_hint}".strip() if spec.tip else group_hint
            spec = replace(spec, tip=tip_text)
        preview_manager().attach(btn, spec)

    def _select_group_tool(self, gid: str) -> None:
        tid = self._group_active.get(gid)
        if tid:
            if tid.startswith("act:"):
                self._trigger_action(tid)
            else:
                self.toolSelected.emit(tid)

    def _trigger_action(self, act_id: str) -> None:
        preview_manager().hide_now()
        self.actionTriggered.emit(act_id)

    def set_action_checked(self, act_id: str, checked: bool) -> None:
        """Optionally highlight a toggleable quick-action button (e.g., Before/After Compare)."""
        for btn in self._action_buttons.get(act_id, []):
            btn.setCheckable(True)
            btn.setChecked(checked)

    def _open_flyout(self, anchor: _ToolGroupButton, grp_label: str, tids: list[str], gid: str) -> None:
        preview_manager().hide_now()
        if self._flyout is not None:
            try:
                self._flyout.close()
            except RuntimeError:
                pass
        favs = set(getattr(preferences.current(), "favorite_tools", []) or [])
        pop = _ToolFlyoutPopup(
            grp_label,
            tids,
            self._catalog,
            self._active_tool,
            favorite_tools=favs,
            on_toggle_favorite=self.toggle_favorite,
            parent=self,
        )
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
        if tid.startswith("act:"):
            self._trigger_action(tid)
        else:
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
            if btn._is_action:
                continue
            in_slot = tool_id in tids
            if in_slot and len(tids) > 1:
                self._group_active[gid] = tool_id
                self._persist_last_used(gid, tool_id)
                self._bind_button(
                    btn,
                    tool_id,
                    glabel,
                    tids,
                    show_text=(btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextBesideIcon),
                )
            btn.setChecked(in_slot)
        for btn, tid in self._fav_buttons:
            if not btn._is_action:
                btn.setChecked(tid == tool_id)
        for btn, tid in self._recent_buttons:
            btn.setChecked(tid == tool_id)

    def record_recent_tool(self, tool_id: str) -> None:
        """Record a recently used canvas tool and refresh the compact Recents cluster if needed."""
        if not tool_id or tool_id.startswith("act:") or not self._valid_id(tool_id):
            return
        p = preferences.current()
        cur = [t for t in (p.recent_tools or []) if t != tool_id]
        cur.insert(0, tool_id)
        new_rec = cur[:6]
        if new_rec != p.recent_tools:
            p.recent_tools = new_rec
            preferences.manager().save(emit=False)
            # Only rebuild if the visible recent cluster actually changed
            if getattr(p, "show_recent_tools", True):
                primary_ids = {self._group_active.get(g, ts[0]) for _, g, _, ts in self._slot_buttons}
                primary_ids.update(t for _, t in self._fav_buttons)
                wanted = [t for t in new_rec if self._valid_id(t) and t not in primary_ids][:3]
                shown = [t for _, t in self._recent_buttons]
                if wanted != shown:
                    self.rebuild()

    def toggle_favorite(self, tool_id: str) -> None:
        if not self._valid_id(tool_id):
            return
        p = preferences.current()
        favs = list(p.favorite_tools or [])
        if tool_id in favs:
            favs.remove(tool_id)
        else:
            favs.append(tool_id)
        p.favorite_tools = favs
        preferences.manager().save(emit=False)
        self.rebuild()
        self.favoritesChanged.emit()

    def hide_slot_in_workspace(self, slot_id: str) -> None:
        if not slot_id:
            return
        p = preferences.current()
        hidden_map = dict(p.workspace_hidden_tools or {})
        ws_hidden = list(hidden_map.get(self._workspace_mode, []))
        if slot_id not in ws_hidden:
            ws_hidden.append(slot_id)
        hidden_map[self._workspace_mode] = ws_hidden
        p.workspace_hidden_tools = hidden_map
        preferences.manager().save(emit=False)
        self.rebuild()

    def reset_workspace_toolbar(self) -> None:
        p = preferences.current()
        ws_bars = dict(p.workspace_toolbars or {})
        ws_hidden = dict(p.workspace_hidden_tools or {})
        ws_bars.pop(self._workspace_mode, None)
        ws_hidden.pop(self._workspace_mode, None)
        p.workspace_toolbars = ws_bars
        p.workspace_hidden_tools = ws_hidden
        preferences.manager().save(emit=False)
        self.rebuild()
        self.resetWorkspaceToolbarRequested.emit()

    def _show_context_menu(self, pos) -> None:
        self._show_tool_context_menu(self.mapToGlobal(pos), None, None)

    def _show_tool_context_menu(
        self,
        global_pos: QPoint,
        tool_id: str | None,
        slot_id: str | None,
    ) -> None:
        preview_manager().hide_now()
        p = preferences.current()
        ws_title = self._workspace_mode.capitalize()
        menu = QMenu(self)

        if tool_id and self._valid_id(tool_id):
            info = _resolve_tool_info(tool_id, self._catalog) or {"name": tool_id}
            is_fav = tool_id in (p.favorite_tools or [])
            pin_label = f"Unpin '{info['name']}' from Favorites" if is_fav else f"Pin '{info['name']}' to Favorites"
            menu.addAction(icons.icon("pin"), pin_label, lambda t=tool_id: self.toggle_favorite(t))
            if slot_id:
                menu.addAction(
                    icons.icon("eye_off"),
                    f"Hide from {ws_title} Toolbar",
                    lambda s=slot_id: self.hide_slot_in_workspace(s),
                )
            menu.addSeparator()

        a_prev = menu.addAction("Show Interactive Hover Previews")
        a_prev.setCheckable(True)
        a_prev.setChecked(getattr(p, "show_tool_previews", True))
        a_prev.triggered.connect(self._toggle_previews)

        a_rec = menu.addAction("Show Recently Used Tools")
        a_rec.setCheckable(True)
        a_rec.setChecked(getattr(p, "show_recent_tools", True))
        a_rec.triggered.connect(self._toggle_recents)

        a_grp = menu.addAction("Grouped Tool Flyouts (Compact)")
        a_grp.setCheckable(True)
        a_grp.setChecked(p.grouped_toolbar)
        a_grp.triggered.connect(self._toggle_grouped)

        menu.addSeparator()
        menu.addAction(icons.icon("toolbar"), f"Customize {ws_title} Toolbar...", self.customizeRequested.emit)
        has_custom = bool(
            (p.workspace_toolbars or {}).get(self._workspace_mode)
            or (p.workspace_hidden_tools or {}).get(self._workspace_mode)
        )
        act_reset = menu.addAction(icons.icon("reset"), f"Reset {ws_title} Toolbar to Default", self.reset_workspace_toolbar)
        act_reset.setEnabled(has_custom)
        menu.exec(global_pos)

    def _toggle_previews(self, checked: bool) -> None:
        preferences.current().show_tool_previews = checked
        preferences.manager().save(emit=False)
        if not checked:
            preview_manager().hide_now()

    def _toggle_recents(self, checked: bool) -> None:
        preferences.current().show_recent_tools = checked
        preferences.manager().save(emit=False)
        self.rebuild()

    def _toggle_grouped(self, checked: bool) -> None:
        preferences.current().grouped_toolbar = checked
        preferences.manager().save(emit=False)
        self.rebuild()
