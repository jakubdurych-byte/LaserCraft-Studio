"""Visual Toolbar Editor — Per-workspace toolbars, favorites, hover previews & display style."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, preferences
from .tool_preview import TOOL_PREVIEWS
from .widgets.common import (
    SearchField,
    SegmentedControl,
    SliderRow,
    button,
    combo,
    hint,
    section_title,
    separator,
)


class ToolbarEditorDialog(QDialog):
    """Interactive visual editor for customizing global & per-workspace tool rails."""

    def __init__(
        self,
        tool_catalog: dict[str, dict[str, str]],
        current_items: list[str],
        display_mode: str,
        icon_size: int,
        button_size: int,
        on_live_apply: Callable[[list[str], str, int, int], None] | None = None,
        parent: QWidget | None = None,
        *,
        workspace_mode: str | None = None,
        workspace_defaults: dict[str, list[str]] | None = None,
        workspace_custom: dict[str, list[str]] | None = None,
        favorite_tools: list[str] | None = None,
        show_previews: bool | None = None,
        show_recents: bool | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Customize Toolbar — LaserCraft Studio")
        self.resize(820, 600)

        # Merge canvas tool catalog with contextual quick actions (act:*) so users can customize both
        self._catalog: dict[str, dict[str, str]] = dict(tool_catalog)
        for tid, spec in TOOL_PREVIEWS.items():
            if tid.startswith("act:") and tid not in self._catalog:
                self._catalog[tid] = {
                    "name": spec.name,
                    "icon": spec.icon,
                    "shortcut": spec.shortcut,
                    "group": "Quick Action",
                    "tooltip": spec.description,
                }

        self._on_live_apply = on_live_apply
        self._orig = (list(current_items), display_mode, icon_size, button_size)
        self._ws_defaults: dict[str, list[str]] = {k: list(v) for k, v in (workspace_defaults or {}).items()}
        self._ws_custom: dict[str, list[str]] = {k: list(v) for k, v in (workspace_custom or {}).items()}
        self._ws_edited: set[str] = set(self._ws_custom.keys())
        self._global_items: list[str] = list(current_items)
        self._favorites: list[str] = list(
            favorite_tools if favorite_tools is not None else getattr(preferences.current(), "favorite_tools", [])
        )
        self._scope: str = workspace_mode if (workspace_mode and workspace_mode in self._ws_defaults) else "global"
        self._loading_scope = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        hdr = QWidget()
        hdr.setObjectName("WorkspaceBar")
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(16, 12, 16, 12)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("toolbar", 22))
        hlay.addWidget(ic)
        tb = QVBoxLayout()
        tb.setSpacing(0)
        t = QLabel("Customize Toolbar")
        t.setObjectName("PageTitle")
        tb.addWidget(t)
        tb.addWidget(
            hint("Tailor tools per workspace, pin favorites, toggle hover previews, or reorder icons freely.")
        )
        hlay.addLayout(tb, 1)
        root.addWidget(hdr)

        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(10)

        # Workspace Scope & Discoverability Options Row
        scope_row = QHBoxLayout()
        scope_row.setSpacing(12)
        scope_items: list[tuple[str, str]] = [("Global / All Tools", "global")]
        for mode_key in self._ws_defaults:
            scope_items.append((f"{mode_key.capitalize()} Workspace", mode_key))
        self.cmb_scope = combo(scope_items, self._scope, self._on_scope_changed)
        self.cmb_scope.setMinimumWidth(185)
        if self._ws_defaults:
            lbl_sc = QLabel("Workspace:")
            lbl_sc.setObjectName("SectionTitle")
            scope_row.addWidget(lbl_sc)
            scope_row.addWidget(self.cmb_scope)
        else:
            self.cmb_scope.setVisible(False)

        scope_row.addStretch(1)
        p = preferences.current()
        self.chk_previews = QCheckBox("Interactive Hover Previews")
        self.chk_previews.setChecked(p.show_tool_previews if show_previews is None else bool(show_previews))
        scope_row.addWidget(self.chk_previews)

        self.chk_recents = QCheckBox("Recently Used Tools")
        self.chk_recents.setChecked(p.show_recent_tools if show_recents is None else bool(show_recents))
        scope_row.addWidget(self.chk_recents)
        blay.addLayout(scope_row)

        # Top style controls
        style_row = QHBoxLayout()
        style_row.setSpacing(16)

        mode_box = QVBoxLayout()
        mode_box.addWidget(section_title("Display Style"))
        self.seg_mode = SegmentedControl(
            [("Icons Only", "icons_only"), ("Icons && Labels", "icons_and_labels")],
            display_mode,
        )
        self.seg_mode.valueChanged.connect(lambda _v: self._emit_live())
        mode_box.addWidget(self.seg_mode)
        style_row.addLayout(mode_box, 1)

        self.sl_icon = SliderRow("Icon Size", 14, 28, icon_size, suffix=" px")
        self.sl_icon.valueChanged.connect(lambda _v: self._emit_live())
        style_row.addWidget(self.sl_icon, 1)

        self.sl_btn = SliderRow("Toolbar Size", 26, 48, button_size, suffix=" px")
        self.sl_btn.valueChanged.connect(lambda _v: self._emit_live())
        style_row.addWidget(self.sl_btn, 1)
        blay.addLayout(style_row)

        blay.addWidget(separator())

        # Two-column drag/add/reorder lists
        cols = QHBoxLayout()
        cols.setSpacing(10)

        # Left: Available Tools
        left = QVBoxLayout()
        left.setSpacing(6)
        left.addWidget(section_title("Available Tools & Actions"))
        self.search = SearchField("Filter tools...")
        self.search.textChanged.connect(self._populate_available)
        left.addWidget(self.search)
        self.list_avail = QListWidget()
        self.list_avail.setIconSize(QSize(18, 18))
        self.list_avail.itemDoubleClicked.connect(lambda _it: self._add_selected())
        left.addWidget(self.list_avail, 1)
        cols.addLayout(left, 1)

        # Middle transfer buttons
        mid = QVBoxLayout()
        mid.addStretch(1)
        mid.addWidget(button("Add →", "plus", self._add_selected, primary=True))
        mid.addWidget(button("← Remove", "trash", self._remove_selected))
        mid.addSpacing(8)
        mid.addWidget(button("Pin Favorite", "pin", self._toggle_favorite_selected))
        mid.addWidget(button("+ Separator", "separator_line", self._add_separator))
        mid.addWidget(button("+ Group", "folder", self._add_group))
        mid.addSpacing(8)
        mid.addWidget(button("Move Up", "arrange_up", lambda: self._move(-1)))
        mid.addWidget(button("Move Down", "arrange_down", lambda: self._move(1)))
        mid.addStretch(1)
        cols.addLayout(mid)

        # Right: Active Toolbar Items
        right = QVBoxLayout()
        right.setSpacing(6)
        self.lbl_active_hdr = section_title("Active Toolbar (Drag to Reorder)")
        right.addWidget(self.lbl_active_hdr)
        self.list_active = QListWidget()
        self.list_active.setIconSize(QSize(18, 18))
        self.list_active.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list_active.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list_active.model().rowsMoved.connect(lambda *_a: self._on_active_mutated())
        right.addWidget(self.list_active, 1)
        cols.addLayout(right, 1)
        blay.addLayout(cols, 1)

        root.addWidget(body, 1)

        # Footer
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        self.btn_reset = button("Reset Default Toolbar", "reset", self._reset_defaults)
        flay.addWidget(self.btn_reset)
        flay.addStretch(1)
        flay.addWidget(button("Cancel", on_click=self._cancel))
        flay.addWidget(button("Save Toolbar", "check", self.accept, primary=True))
        root.addWidget(footer)

        self._populate_available()
        self._load_scope_items(self._scope)
        animations.animate_dialog_open(self)

    def _scope_items(self, scope: str) -> list[str]:
        if scope == "global":
            return list(self._global_items)
        if scope in self._ws_custom:
            return list(self._ws_custom[scope])
        return list(self._ws_defaults.get(scope, self._global_items))

    def _load_scope_items(self, scope: str) -> None:
        self._loading_scope = True
        self._scope = scope
        if scope == "global":
            self.lbl_active_hdr.setText("ACTIVE TOOLBAR (DRAG TO REORDER)")
            self.btn_reset.setText("Reset Default Toolbar")
        else:
            self.lbl_active_hdr.setText(f"{scope.upper()} TOOLBAR (DRAG TO REORDER)")
            self.btn_reset.setText(f"Reset {scope.capitalize()} Default")
        self._load_active(self._scope_items(scope))
        self._loading_scope = False

    def _on_scope_changed(self, new_scope: str) -> None:
        if new_scope == self._scope:
            return
        self._stash_current_scope()
        self._load_scope_items(new_scope)

    def _stash_current_scope(self) -> None:
        if self._loading_scope:
            return
        items = self.active_items()
        if self._scope == "global":
            self._global_items = items
        elif self._scope in self._ws_edited:
            self._ws_custom[self._scope] = items

    def _on_active_mutated(self) -> None:
        if self._loading_scope:
            return
        items = self.active_items()
        if self._scope == "global":
            self._global_items = items
        else:
            self._ws_edited.add(self._scope)
            self._ws_custom[self._scope] = items
        self._emit_live()

    def _make_item(self, token: str) -> QListWidgetItem:
        if token == "---":
            it = QListWidgetItem("────────  Separator  ────────")
            it.setIcon(icons.icon("separator_line"))
            it.setData(Qt.ItemDataRole.UserRole, "---")
            return it
        if token.startswith("@"):
            it = QListWidgetItem(f"Group: {token[1:]}")
            it.setIcon(icons.icon("folder"))
            it.setData(Qt.ItemDataRole.UserRole, token)
            return it
        info = self._catalog.get(token, {"name": token, "icon": "file", "shortcut": ""})
        star = "★ " if token in self._favorites else ""
        sc = f"  ({info['shortcut']})" if info.get("shortcut") else ""
        it = QListWidgetItem(f"{star}{info['name']}{sc}")
        it.setIcon(icons.icon(info.get("icon", "file")))
        it.setData(Qt.ItemDataRole.UserRole, token)
        return it

    def _populate_available(self, *_args) -> None:
        cur_tok = None
        if self.list_avail.currentItem() is not None:
            cur_tok = str(self.list_avail.currentItem().data(Qt.ItemDataRole.UserRole))
        self.list_avail.clear()
        q = self.search.text().strip().lower()
        for tid, info in self._catalog.items():
            if q and q not in info["name"].lower() and q not in info.get("group", "").lower():
                continue
            item = self._make_item(tid)
            self.list_avail.addItem(item)
            if tid == cur_tok:
                self.list_avail.setCurrentItem(item)

    def _load_active(self, items: list[str]) -> None:
        self.list_active.clear()
        for tok in items:
            if tok == "---" or tok.startswith("@") or tok in self._catalog:
                self.list_active.addItem(self._make_item(tok))

    def active_items(self) -> list[str]:
        return [str(self.list_active.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.list_active.count())]

    def values(self) -> tuple[list[str], str, int, int]:
        """Backward-compatible return tuple: (active_items, display_mode, icon_size, button_size)."""
        return (
            self.active_items(),
            str(self.seg_mode.value()),
            self.sl_icon.int_value(),
            self.sl_btn.int_value(),
        )

    def extended_values(self) -> dict[str, Any]:
        """Full per-workspace customization payload."""
        self._stash_current_scope()
        cleaned_ws: dict[str, list[str]] = {}
        for mode_key, items in self._ws_custom.items():
            if mode_key in self._ws_edited and items and items != self._ws_defaults.get(mode_key):
                cleaned_ws[mode_key] = list(items)
        return {
            "scope": self._scope,
            "global_items": list(self._global_items),
            "workspace_toolbars": cleaned_ws,
            "favorite_tools": list(self._favorites),
            "show_tool_previews": bool(self.chk_previews.isChecked()),
            "show_recent_tools": bool(self.chk_recents.isChecked()),
            "display_mode": str(self.seg_mode.value()),
            "icon_size": self.sl_icon.int_value(),
            "button_size": self.sl_btn.int_value(),
        }

    def _emit_live(self) -> None:
        if self._on_live_apply:
            self._on_live_apply(*self.values())

    def _add_selected(self) -> None:
        it = self.list_avail.currentItem()
        if not it:
            return
        tok = str(it.data(Qt.ItemDataRole.UserRole))
        if tok in self.active_items():
            return
        row = self.list_active.currentRow()
        new_it = self._make_item(tok)
        if row >= 0:
            self.list_active.insertItem(row + 1, new_it)
            self.list_active.setCurrentRow(row + 1)
        else:
            self.list_active.addItem(new_it)
            self.list_active.setCurrentRow(self.list_active.count() - 1)
        self._on_active_mutated()

    def _remove_selected(self) -> None:
        row = self.list_active.currentRow()
        if row >= 0:
            self.list_active.takeItem(row)
            self._on_active_mutated()

    def _toggle_favorite_selected(self) -> None:
        tok = None
        if self.list_active.hasFocus() and self.list_active.currentItem() is not None:
            tok = str(self.list_active.currentItem().data(Qt.ItemDataRole.UserRole))
        elif self.list_avail.currentItem() is not None:
            tok = str(self.list_avail.currentItem().data(Qt.ItemDataRole.UserRole))
        elif self.list_active.currentItem() is not None:
            tok = str(self.list_active.currentItem().data(Qt.ItemDataRole.UserRole))
        if not tok or tok == "---" or tok.startswith("@") or tok not in self._catalog:
            return
        if tok in self._favorites:
            self._favorites.remove(tok)
        else:
            self._favorites.append(tok)
        cur_row = self.list_active.currentRow()
        self._populate_available()
        self._load_active(self.active_items())
        if 0 <= cur_row < self.list_active.count():
            self.list_active.setCurrentRow(cur_row)

    def _add_separator(self) -> None:
        row = self.list_active.currentRow()
        it = self._make_item("---")
        if row >= 0:
            self.list_active.insertItem(row + 1, it)
            self.list_active.setCurrentRow(row + 1)
        else:
            self.list_active.addItem(it)
        self._on_active_mutated()

    def _add_group(self) -> None:
        name, ok = QInputDialog.getText(self, "New Custom Tool Group", "Group Name:")
        if not ok or not name.strip():
            return
        tok = f"@{name.strip()}"
        row = self.list_active.currentRow()
        it = self._make_item(tok)
        if row >= 0:
            self.list_active.insertItem(row + 1, it)
            self.list_active.setCurrentRow(row + 1)
        else:
            self.list_active.addItem(it)
        self._on_active_mutated()

    def _move(self, delta: int) -> None:
        row = self.list_active.currentRow()
        target = row + delta
        if row < 0 or not (0 <= target < self.list_active.count()):
            return
        it = self.list_active.takeItem(row)
        self.list_active.insertItem(target, it)
        self.list_active.setCurrentRow(target)
        self._on_active_mutated()

    def _reset_defaults(self) -> None:
        if self._scope == "global":
            self._global_items = list(preferences.DEFAULT_TOOLBAR_ITEMS)
            self._load_active(self._global_items)
            self.seg_mode.setValue("icons_only")
            self.sl_icon.setValue(17)
            self.sl_btn.setValue(32)
        else:
            self._ws_edited.discard(self._scope)
            self._ws_custom.pop(self._scope, None)
            self._load_active(self._ws_defaults.get(self._scope, list(preferences.DEFAULT_TOOLBAR_ITEMS)))
        self._emit_live()

    def _cancel(self) -> None:
        self.reject()

    def reject(self) -> None:
        if self._on_live_apply:
            self._on_live_apply(*self._orig)
        super().reject()
