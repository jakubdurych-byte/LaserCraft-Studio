"""Visual Toolbar Editor — Add, remove, reorder, group & style tools on the main toolbar."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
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
from .widgets.common import SearchField, SegmentedControl, SliderRow, button, hbox, hint, section_title, separator


class ToolbarEditorDialog(QDialog):
    """Interactive visual editor for customizing the studio's tool rail."""

    def __init__(
        self,
        tool_catalog: dict[str, dict[str, str]],
        current_items: list[str],
        display_mode: str,
        icon_size: int,
        button_size: int,
        on_live_apply: Callable[[list[str], str, int, int], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Customize Toolbar — LaserCraft Studio")
        self.resize(780, 560)
        self._catalog = tool_catalog
        self._on_live_apply = on_live_apply
        self._orig = (list(current_items), display_mode, icon_size, button_size)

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
        tb.addWidget(hint("Drag items to reorder, add separators or custom tool groups, and adjust icon style."))
        hlay.addLayout(tb, 1)
        root.addWidget(hdr)

        body = QWidget()
        blay = QVBoxLayout(body)
        blay.setContentsMargins(16, 12, 16, 12)
        blay.setSpacing(12)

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
        left.addWidget(section_title("Available Tools"))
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
        right.addWidget(section_title("Active Toolbar (Drag to Reorder)"))
        self.list_active = QListWidget()
        self.list_active.setIconSize(QSize(18, 18))
        self.list_active.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list_active.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list_active.model().rowsMoved.connect(lambda *_a: self._emit_live())
        right.addWidget(self.list_active, 1)
        cols.addLayout(right, 1)
        blay.addLayout(cols, 1)

        root.addWidget(body, 1)

        # Footer
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.addWidget(button("Reset Default Toolbar", "reset", self._reset_defaults))
        flay.addStretch(1)
        flay.addWidget(button("Cancel", on_click=self._cancel))
        flay.addWidget(button("Save Toolbar", "check", self.accept, primary=True))
        root.addWidget(footer)

        self._populate_available()
        self._load_active(current_items)
        animations.animate_dialog_open(self)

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
        sc = f"  ({info['shortcut']})" if info.get("shortcut") else ""
        it = QListWidgetItem(f"{info['name']}{sc}")
        it.setIcon(icons.icon(info.get("icon", "file")))
        it.setData(Qt.ItemDataRole.UserRole, token)
        return it

    def _populate_available(self, *_args) -> None:
        self.list_avail.clear()
        q = self.search.text().strip().lower()
        for tid, info in self._catalog.items():
            if q and q not in info["name"].lower() and q not in info.get("group", "").lower():
                continue
            self.list_avail.addItem(self._make_item(tid))

    def _load_active(self, items: list[str]) -> None:
        self.list_active.clear()
        for tok in items:
            if tok == "---" or tok.startswith("@") or tok in self._catalog:
                self.list_active.addItem(self._make_item(tok))

    def active_items(self) -> list[str]:
        return [str(self.list_active.item(i).data(Qt.ItemDataRole.UserRole)) for i in range(self.list_active.count())]

    def values(self) -> tuple[list[str], str, int, int]:
        return (
            self.active_items(),
            str(self.seg_mode.value()),
            self.sl_icon.int_value(),
            self.sl_btn.int_value(),
        )

    def _emit_live(self) -> None:
        if self._on_live_apply:
            self._on_live_apply(*self.values())

    def _add_selected(self) -> None:
        it = self.list_avail.currentItem()
        if not it:
            return
        tok = str(it.data(Qt.ItemDataRole.UserRole))
        # Avoid duplicate tool IDs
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
        self._emit_live()

    def _remove_selected(self) -> None:
        row = self.list_active.currentRow()
        if row >= 0:
            self.list_active.takeItem(row)
            self._emit_live()

    def _add_separator(self) -> None:
        row = self.list_active.currentRow()
        it = self._make_item("---")
        if row >= 0:
            self.list_active.insertItem(row + 1, it)
            self.list_active.setCurrentRow(row + 1)
        else:
            self.list_active.addItem(it)
        self._emit_live()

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
        self._emit_live()

    def _move(self, delta: int) -> None:
        row = self.list_active.currentRow()
        target = row + delta
        if row < 0 or not (0 <= target < self.list_active.count()):
            return
        it = self.list_active.takeItem(row)
        self.list_active.insertItem(target, it)
        self.list_active.setCurrentRow(target)
        self._emit_live()

    def _reset_defaults(self) -> None:
        self._load_active(list(preferences.DEFAULT_TOOLBAR_ITEMS))
        self.seg_mode.setValue("icons_only")
        self.sl_icon.setValue(20)
        self.sl_btn.setValue(34)
        self._emit_live()

    def _cancel(self) -> None:
        self.reject()

    def reject(self) -> None:
        if self._on_live_apply:
            self._on_live_apply(*self._orig)
        super().reject()
