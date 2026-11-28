"""History / Undo Stack panel."""

from __future__ import annotations

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from lasercraft.core.controller import DocumentController
from lasercraft.ui import theme
from lasercraft.ui.widgets.common import button


class HistoryPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctrl: DocumentController | None = None
        self._syncing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)

        self.list_widget = QListWidget()
        self.list_widget.setObjectName("BorderedList")
        self.list_widget.setToolTip("Click any step to jump directly to that state")
        self.list_widget.currentRowChanged.connect(self._on_row)
        lay.addWidget(self.list_widget, 1)

        row = QHBoxLayout()
        row.setSpacing(6)
        self.btn_undo = button("Undo", "undo", lambda: self.ctrl.undo() if self.ctrl else None)
        self.btn_redo = button("Redo", "redo", lambda: self.ctrl.redo() if self.ctrl else None)
        row.addWidget(self.btn_undo)
        row.addWidget(self.btn_redo)
        lay.addLayout(row)

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            try:
                self.ctrl.historyChanged.disconnect(self.refresh)
            except TypeError:
                pass
        self.ctrl = ctrl
        if ctrl is not None:
            ctrl.historyChanged.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        self._syncing = True
        self.list_widget.clear()
        if self.ctrl:
            cur_idx = self.ctrl.history.index
            dim_col = QColor(theme.current().text_faint)
            for i, label in enumerate(self.ctrl.history.labels):
                item = QListWidgetItem(f"{i + 1}. {label}")
                if i > cur_idx:
                    font = item.font()
                    font.setItalic(True)
                    item.setFont(font)
                    item.setForeground(dim_col)
                elif i == cur_idx:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.list_widget.addItem(item)
            self.list_widget.setCurrentRow(cur_idx)
            cur_item = self.list_widget.currentItem()
            if cur_item is not None:
                self.list_widget.scrollToItem(cur_item)
            self.btn_undo.setEnabled(self.ctrl.history.can_undo())
            self.btn_redo.setEnabled(self.ctrl.history.can_redo())
        else:
            self.btn_undo.setEnabled(False)
            self.btn_redo.setEnabled(False)
        self._syncing = False

    def _on_row(self, row: int) -> None:
        if self._syncing or not self.ctrl or row < 0:
            return
        self.ctrl.jump(row)
