"""Keyboard Shortcut Manager Dialog — Search, Browse, Customize, Detect/Resolve Conflicts & Import/Export."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, theme
from .shortcuts import (
    SHORTCUT_CATEGORIES,
    ShortcutConflict,
    ShortcutManager,
    display_shortcut,
    event_to_shortcut,
    normalize_shortcut,
)
from .widgets.common import SearchField, button, hint, section_title, separator, tool_button


class _KeyCaptureEdit(QLineEdit):
    """Focused key-combination recorder supporting single keys, modifier combos & instant clear."""

    shortcutCaptured = pyqtSignal(str)

    def __init__(self, placeholder: str = "Click and press shortcut...", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._portable: str = ""
        self.setReadOnly(True)
        self.setPlaceholderText(placeholder)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumWidth(148)

    def set_shortcut(self, portable_seq: str) -> None:
        self._portable = normalize_shortcut(portable_seq)
        self.setText(display_shortcut(self._portable) if self._portable else "")

    def shortcut_value(self) -> str:
        return self._portable

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.clearFocus()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Backspace and event.modifiers() == Qt.KeyboardModifier.NoModifier:
            self.set_shortcut("")
            self.shortcutCaptured.emit("")
            event.accept()
            return
        seq = event_to_shortcut(event)
        if not seq:
            event.accept()
            return
        self.set_shortcut(seq)
        self.shortcutCaptured.emit(seq)
        event.accept()


class ShortcutManagerDialog(QDialog):
    """Comprehensive Keyboard Shortcut Customization Window."""

    def __init__(self, manager: ShortcutManager, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Keyboard Shortcuts — LaserCraft Studio")
        self.resize(980, 640)
        self._mgr = manager
        # Working copy of every action's bindings so Cancel reverts cleanly
        self._working: dict[str, list[str]] = {
            act.id: list(self._mgr.shortcuts_for(act.id)) for act in self._mgr.all_actions()
        }
        self._selected_action_id: str | None = None
        self._visible_action_ids: list[str] = []
        self._conflicts: list[ShortcutConflict] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Header
        hdr = QWidget()
        hdr.setObjectName("WorkspaceBar")
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(16, 12, 16, 12)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("keyboard", 22, theme.current().accent))
        hlay.addWidget(ic)
        tb = QVBoxLayout()
        tb.setSpacing(1)
        t = QLabel("Keyboard Shortcuts")
        t.setObjectName("PageTitle")
        tb.addWidget(t)
        tb.addWidget(hint("Search actions, assign primary or secondary shortcuts, resolve conflicts, and import/export profiles."))
        hlay.addLayout(tb, 1)

        self.search = SearchField("Search action, description, or key...")
        self.search.setFixedWidth(280)
        self.search.textChanged.connect(self._refresh_table)
        hlay.addWidget(self.search)
        root.addWidget(hdr)

        # Main Body: Left Category Nav + Right Table & Recorder Inspector
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.cat_list = QListWidget()
        self.cat_list.setObjectName("NavRail")
        self.cat_list.setFixedWidth(174)
        self.cat_list.setIconSize(QSize(14, 14))
        self.cat_list.addItem(self._cat_item("All Shortcuts", "__all__", "keyboard"))
        self.cat_list.addItem(self._cat_item("Conflicts (0)", "__conflicts__", "warning"))
        cat_icons = {
            "Application": "command",
            "File": "file",
            "Edit": "edit",
            "Canvas": "fit",
            "Selection": "marquee_rect",
            "Raster": "mode_raster",
            "Vector": "mode_vector",
            "Photo": "mode_photo",
            "Trace": "mode_trace",
            "Laser": "mode_laser",
            "Motion": "mode_motion",
            "Video": "mode_video",
            "Timeline": "clock",
            "Layers": "layers",
            "Tools": "brush",
        }
        for cat in SHORTCUT_CATEGORIES:
            self.cat_list.addItem(self._cat_item(cat, cat, cat_icons.get(cat, "keyboard")))
        self.cat_list.setCurrentRow(0)
        self.cat_list.currentRowChanged.connect(lambda _r: self._refresh_table())
        body.addWidget(self.cat_list)

        # Right Column
        right = QWidget()
        rlay = QVBoxLayout(right)
        rlay.setContentsMargins(14, 12, 14, 10)
        rlay.setSpacing(10)

        # Conflict Banner (visible only when conflicts exist)
        self.conflict_bar = QFrame()
        self.conflict_bar.setObjectName("SurfaceSubtle")
        cbl = QHBoxLayout(self.conflict_bar)
        cbl.setContentsMargins(10, 6, 10, 6)
        cbl.setSpacing(8)
        self.lbl_conflict = QLabel("")
        self.lbl_conflict.setObjectName("Warning")
        cbl.addWidget(self.lbl_conflict, 1)
        self.btn_resolve = button("Resolve Selected Conflict", "check", self._resolve_selected_conflict)
        cbl.addWidget(self.btn_resolve)
        self.conflict_bar.setVisible(False)
        rlay.addWidget(self.conflict_bar)

        # Actions Table
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Action", "Scope", "Primary", "Secondary"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.currentCellChanged.connect(self._on_row_selected)
        rlay.addWidget(self.table, 1)

        # Selected Action Binding Editor Card
        editor_card = QFrame()
        editor_card.setObjectName("Card")
        elay = QVBoxLayout(editor_card)
        elay.setContentsMargins(12, 10, 12, 10)
        elay.setSpacing(8)

        top_info = QHBoxLayout()
        self.lbl_sel_title = QLabel("Select an action above to customize its shortcut")
        self.lbl_sel_title.setObjectName("SubHeading")
        top_info.addWidget(self.lbl_sel_title, 1)
        self.lbl_sel_scope = QLabel("")
        self.lbl_sel_scope.setObjectName("Badge")
        top_info.addWidget(self.lbl_sel_scope)
        elay.addLayout(top_info)

        self.lbl_sel_desc = hint("")
        self.lbl_sel_desc.setWordWrap(True)
        elay.addWidget(self.lbl_sel_desc)

        rec_row = QHBoxLayout()
        rec_row.setSpacing(8)
        rec_row.addWidget(QLabel("Primary:"))
        self.ed_primary = _KeyCaptureEdit("Click & press key...")
        self.ed_primary.shortcutCaptured.connect(lambda seq: self._on_binding_changed(0, seq))
        rec_row.addWidget(self.ed_primary)
        btn_clr1 = tool_button("close", "Clear Primary Shortcut", lambda: self._clear_slot(0), size=12)
        btn_clr1.setFixedSize(24, 24)
        rec_row.addWidget(btn_clr1)

        rec_row.addSpacing(8)
        rec_row.addWidget(QLabel("Secondary:"))
        self.ed_secondary = _KeyCaptureEdit("Optional alternate...")
        self.ed_secondary.shortcutCaptured.connect(lambda seq: self._on_binding_changed(1, seq))
        rec_row.addWidget(self.ed_secondary)
        btn_clr2 = tool_button("close", "Clear Secondary Shortcut", lambda: self._clear_slot(1), size=12)
        btn_clr2.setFixedSize(24, 24)
        rec_row.addWidget(btn_clr2)

        rec_row.addStretch(1)
        self.btn_reset_one = button("Reset Action", "reset", self._reset_selected_action)
        rec_row.addWidget(self.btn_reset_one)
        elay.addLayout(rec_row)

        rlay.addWidget(editor_card)
        body.addWidget(right, 1)
        root.addLayout(body, 1)

        # Footer
        footer = QWidget()
        footer.setObjectName("DialogFooter")
        flay = QHBoxLayout(footer)
        flay.setContentsMargins(16, 10, 16, 10)
        flay.setSpacing(8)
        flay.addWidget(button("Import JSON...", "import", self._import_json))
        flay.addWidget(button("Export JSON...", "export", self._export_json))
        flay.addWidget(button("Reset All Defaults", "reset", self._reset_all, tertiary=True))
        flay.addStretch(1)
        flay.addWidget(button("Cancel", on_click=self.reject))
        flay.addWidget(button("Save Shortcuts", "check", self._save_and_accept, primary=True))
        root.addWidget(footer)

        self._refresh_table()
        animations.animate_dialog_open(self)

    @staticmethod
    def _cat_item(label: str, key: str, icon_name: str) -> QListWidgetItem:
        it = QListWidgetItem(icons.icon(icon_name), label)
        it.setData(Qt.ItemDataRole.UserRole, key)
        return it

    def _recompute_conflicts(self) -> set[str]:
        self._conflicts = self._mgr.detect_conflicts(self._working)
        conflict_ids: set[str] = set()
        for c in self._conflicts:
            conflict_ids.add(c.action_a)
            conflict_ids.add(c.action_b)
        # Update Conflicts nav pill count
        it = self.cat_list.item(1)
        if it is not None:
            it.setText(f"Conflicts ({len(self._conflicts)})")
        if self._conflicts:
            c0 = self._conflicts[0]
            a = self._mgr.get(c0.action_a)
            b = self._mgr.get(c0.action_b)
            na = a.title if a else c0.action_a
            nb = b.title if b else c0.action_b
            self.lbl_conflict.setText(
                f"{len(self._conflicts)} conflict(s): '{display_shortcut(c0.shortcut)}' shared by {na} & {nb}"
            )
            self.conflict_bar.setVisible(True)
        else:
            self.conflict_bar.setVisible(False)
        return conflict_ids

    def _refresh_table(self) -> None:
        conflict_ids = self._recompute_conflicts()
        cur_cat_item = self.cat_list.currentItem()
        cat_key = str(cur_cat_item.data(Qt.ItemDataRole.UserRole)) if cur_cat_item else "__all__"
        q = self.search.text().strip().lower()

        rows = []
        for act in self._mgr.all_actions():
            if cat_key == "__conflicts__" and act.id not in conflict_ids:
                continue
            elif cat_key not in ("__all__", "__conflicts__") and act.category != cat_key:
                continue
            seqs = self._working.get(act.id, [])
            disp_all = " ".join(display_shortcut(s) for s in seqs).lower()
            if q:
                hay = f"{act.title} {act.category} {act.description} {act.keywords} {disp_all}".lower()
                if not all(tok in hay for tok in q.split()):
                    continue
            rows.append(act)

        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        self._visible_action_ids = [a.id for a in rows]
        pal = theme.current()
        sel_row = 0

        for idx, act in enumerate(rows):
            seqs = self._working.get(act.id, [])
            p_txt = display_shortcut(seqs[0]) if len(seqs) > 0 else ""
            s_txt = display_shortcut(seqs[1]) if len(seqs) > 1 else ""
            is_mod = seqs != list(act.default_shortcuts)
            is_conf = act.id in conflict_ids

            c0 = QTableWidgetItem(icons.icon(act.icon), f"{act.title}{'  •' if is_mod else ''}")
            c0.setToolTip(act.description or act.title)
            scope_txt = ", ".join(c.capitalize() for c in act.contexts)
            c1 = QTableWidgetItem(scope_txt)
            c2 = QTableWidgetItem(p_txt)
            c3 = QTableWidgetItem(s_txt)
            c1.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            c2.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            c3.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            if is_conf:
                warn_col = QColor(pal.warning)
                c0.setForeground(warn_col)
                c2.setForeground(warn_col)
            elif is_mod:
                c2.setForeground(QColor(pal.accent))

            self.table.setItem(idx, 0, c0)
            self.table.setItem(idx, 1, c1)
            self.table.setItem(idx, 2, c2)
            self.table.setItem(idx, 3, c3)
            self.table.setRowHeight(idx, 30)
            if act.id == self._selected_action_id:
                sel_row = idx

        self.table.blockSignals(False)
        if rows:
            self.table.selectRow(sel_row)
            self._sync_editor(rows[sel_row].id)
        else:
            self._sync_editor(None)

    def _on_row_selected(self, row: int, *_args) -> None:
        if 0 <= row < len(self._visible_action_ids):
            self._sync_editor(self._visible_action_ids[row])
        else:
            self._sync_editor(None)

    def _sync_editor(self, action_id: str | None) -> None:
        self._selected_action_id = action_id
        act = self._mgr.get(action_id) if action_id else None
        enabled = act is not None
        self.ed_primary.setEnabled(enabled)
        self.ed_secondary.setEnabled(enabled)
        self.btn_reset_one.setEnabled(enabled)
        if act is None:
            self.lbl_sel_title.setText("No matching actions")
            self.lbl_sel_scope.setText("")
            self.lbl_sel_desc.setText("")
            self.ed_primary.set_shortcut("")
            self.ed_secondary.set_shortcut("")
            return
        self.lbl_sel_title.setText(f"{act.category}  ›  {act.title}")
        self.lbl_sel_scope.setText(", ".join(c.capitalize() for c in act.contexts))
        self.lbl_sel_desc.setText(act.description or "Click a shortcut box below and press any key combination.")
        seqs = self._working.get(act.id, [])
        self.ed_primary.set_shortcut(seqs[0] if len(seqs) > 0 else "")
        self.ed_secondary.set_shortcut(seqs[1] if len(seqs) > 1 else "")

    def _on_binding_changed(self, slot: int, portable_seq: str) -> None:
        if not self._selected_action_id:
            return
        cur = list(self._working.get(self._selected_action_id, []))
        while len(cur) <= slot:
            cur.append("")
        cur[slot] = normalize_shortcut(portable_seq)
        # Compact empty slots & deduplicate while preserving order
        cleaned: list[str] = []
        for s in cur:
            if s and s not in cleaned:
                cleaned.append(s)
        self._working[self._selected_action_id] = cleaned
        self._refresh_table()

    def _clear_slot(self, slot: int) -> None:
        self._on_binding_changed(slot, "")

    def _reset_selected_action(self) -> None:
        if not self._selected_action_id:
            return
        act = self._mgr.get(self._selected_action_id)
        if act is not None:
            self._working[act.id] = list(act.default_shortcuts)
            self._refresh_table()

    def _resolve_selected_conflict(self) -> None:
        if not self._conflicts:
            return
        # Prefer conflict involving the currently selected action, else first conflict
        target = self._conflicts[0]
        for c in self._conflicts:
            if self._selected_action_id in (c.action_a, c.action_b):
                target = c
                break
        # Keep the selected action's binding (or action_a) and remove the duplicate shortcut from the other action
        keep_id = self._selected_action_id if self._selected_action_id in (target.action_a, target.action_b) else target.action_a
        drop_id = target.action_b if keep_id == target.action_a else target.action_a
        self._working[drop_id] = [s for s in self._working.get(drop_id, []) if normalize_shortcut(s) != target.shortcut]
        self._refresh_table()

    def _reset_all(self) -> None:
        for act in self._mgr.all_actions():
            self._working[act.id] = list(act.default_shortcuts)
        self._refresh_table()

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "Export Shortcut Profile", "lasercraft_shortcuts.json", "JSON Files (*.json)"
        )
        if not path:
            return
        if not path.lower().endswith(".json"):
            path += ".json"
        # Apply working bindings temporarily into exported file without mutating manager until Save
        import json

        payload = {"schema": "lasercraft_shortcuts_v1", "bindings": self._working}
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
        except OSError as exc:
            QMessageBox.warning(self, "Export Failed", f"Could not write shortcut file:\n{exc}")

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Import Shortcut Profile", "", "JSON Files (*.json)"
        )
        if not path:
            return
        import json

        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            bindings = data.get("bindings", data) if isinstance(data, dict) else {}
            if not isinstance(bindings, dict):
                raise ValueError("Invalid shortcut JSON format.")
            for aid, vals in bindings.items():
                if aid in self._working and isinstance(vals, list):
                    self._working[aid] = [n for n in (normalize_shortcut(str(v)) for v in vals) if n]
            self._refresh_table()
        except Exception as exc:
            QMessageBox.warning(self, "Import Failed", f"Could not import shortcut profile:\n{exc}")

    def _save_and_accept(self) -> None:
        for aid, seqs in self._working.items():
            self._mgr.set_shortcuts(aid, seqs, save=False)
        self._mgr._save_custom_bindings()
        self.accept()
