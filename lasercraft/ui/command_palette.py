"""Command Palette (Ctrl+K) — Fast keyboard-driven search across tools, actions, themes & workflows."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QKeyEvent
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, theme


@dataclass
class CommandItem:
    title: str
    category: str
    icon_name: str
    action: Callable[[], None]
    shortcut: str = ""
    keywords: str = ""


class CommandPaletteDialog(QDialog):
    """Sleek centered command launcher inspired by Linear / Figma / modern IDEs."""

    def __init__(self, commands: list[CommandItem], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Popup)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(560)
        self.setMaximumHeight(460)
        self._commands = commands
        self._filtered: list[CommandItem] = []
        self._executed: bool = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)

        card = QFrame()
        card.setObjectName("CommandPaletteCard")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(0, 0, 0, 8)
        lay.setSpacing(0)

        # Top Search Input Row
        top = QHBoxLayout()
        top.setContentsMargins(14, 2, 12, 2)
        top.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icons.pixmap("search", 16, theme.current().accent))
        top.addWidget(ic)

        self.input = QLineEdit()
        self.input.setObjectName("CommandPaletteInput")
        self.input.setPlaceholderText("Type a command, tool, workflow, workspace, or theme...")
        self.input.textChanged.connect(self._filter)
        self.input.returnPressed.connect(self._execute_current)
        top.addWidget(self.input, 1)

        esc_lbl = QLabel("ESC")
        esc_lbl.setObjectName("KbdBadge")
        top.addWidget(esc_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addLayout(top)

        # Results List
        self.list_w = QListWidget()
        self.list_w.setIconSize(QSize(16, 16))
        self.list_w.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_w.setMinimumHeight(280)
        self.list_w.setMaximumHeight(340)
        self.list_w.itemClicked.connect(lambda _it: self._execute_current())
        lay.addWidget(self.list_w, 1)

        # Subtle Footer Hint
        foot = QHBoxLayout()
        foot.setContentsMargins(14, 6, 14, 0)
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("Hint")
        foot.addWidget(self.lbl_count)
        foot.addStretch(1)
        hint_keys = QLabel("↑↓ Navigate   ↵ Run   Esc Close")
        hint_keys.setObjectName("Hint")
        foot.addWidget(hint_keys)
        lay.addLayout(foot)

        outer.addWidget(card)
        self._filter("")
        self.input.setFocus()
        animations.animate_dialog_open(self)

    def _filter(self, query: str) -> None:
        q = query.strip().lower()
        self.list_w.clear()
        self._filtered.clear()

        tokens = q.split()
        scored: list[tuple[int, CommandItem]] = []
        for cmd in self._commands:
            if not tokens:
                scored.append((0, cmd))
                continue
            title_l = cmd.title.lower()
            cat_l = cmd.category.lower()
            kw_l = cmd.keywords.lower()
            hay = f"{title_l} {cat_l} {kw_l}"
            if not all(tok in hay for tok in tokens):
                continue
            if title_l.startswith(q):
                scored.append((0, cmd))
            elif q in title_l:
                scored.append((1, cmd))
            elif all(tok in title_l for tok in tokens):
                scored.append((2, cmd))
            else:
                scored.append((3, cmd))

        scored.sort(key=lambda pair: pair[0])
        for _score, cmd in scored[:40]:
            self._filtered.append(cmd)
            it = QListWidgetItem()
            it.setSizeHint(QSize(0, 36))
            self.list_w.addItem(it)

            row_w = QWidget()
            rlay = QHBoxLayout(row_w)
            rlay.setContentsMargins(10, 4, 10, 4)
            rlay.setSpacing(10)

            lic = QLabel()
            lic.setPixmap(icons.pixmap(cmd.icon_name, 15, theme.current().text_dim))
            rlay.addWidget(lic)

            cat = QLabel(cmd.category)
            cat.setObjectName("Badge")
            rlay.addWidget(cat)

            lbl = QLabel(cmd.title)
            rlay.addWidget(lbl, 1)

            if cmd.shortcut:
                sc = QLabel(cmd.shortcut)
                sc.setObjectName("KbdBadge")
                rlay.addWidget(sc)

            self.list_w.setItemWidget(it, row_w)

        if self._filtered:
            self.list_w.setCurrentRow(0)
            self.lbl_count.setText(f"{len(self._filtered)} commands")
        else:
            self.lbl_count.setText("No matching commands")

    def showEvent(self, event) -> None:
        super().showEvent(event)
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            x = max(avail.left() + 8, min(self.x(), avail.right() - self.width() - 8))
            y = max(avail.top() + 8, min(self.y(), avail.bottom() - self.height() - 8))
            self.move(x, y)

    def _execute_current(self) -> None:
        if self._executed:
            return
        row = self.list_w.currentRow()
        if 0 <= row < len(self._filtered):
            self._executed = True
            cmd = self._filtered[row]
            self.accept()
            QTimer.singleShot(0, cmd.action)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Down:
            if self.list_w.count():
                self.list_w.setCurrentRow((self.list_w.currentRow() + 1) % self.list_w.count())
            return
        if key == Qt.Key.Key_Up:
            if self.list_w.count():
                self.list_w.setCurrentRow((self.list_w.currentRow() - 1) % self.list_w.count())
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._execute_current()
            return
        if key == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)
