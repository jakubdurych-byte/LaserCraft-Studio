"""Unified Collapsible Right Studio Inspector — Calm, Contextual & Resizable."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QLinearGradient, QPainter
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QMenu,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, preferences, theme
from .widgets.common import SearchField, tool_button


class _AccentHeaderBar(QWidget):
    """Refined inspector header with a subtle 2px workspace-signature top accent stripe."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("InspectorHeader")
        self._accent: str | None = None

    def set_accent(self, hex_color: str | None) -> None:
        self._accent = hex_color
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        pal = theme.current()
        acc = QColor(self._accent or pal.accent)
        p = QPainter(self)
        w = float(self.width())
        grad = QLinearGradient(0.0, 0.0, w, 0.0)
        c1 = QColor(acc)
        c1.setAlpha(200 if pal.dark else 185)
        c2 = QColor(acc)
        c2.setAlpha(25)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(0.75, c2)
        grad.setColorAt(1.0, QColor(acc.red(), acc.green(), acc.blue(), 0))
        p.fillRect(QRectF(0.0, 0.0, w, 2.0), grad)
        p.end()


class StudioInspector(QWidget):
    """Cohesive right-hand inspector with contextual top pane and collapsible Layers/History drawer."""

    collapseRequested = pyqtSignal()
    activePanelChanged = pyqtSignal(str)

    PANEL_META: dict[str, tuple[str, str]] = {
        "photo": ("Photo", "mode_photo"),
        "properties": ("Properties", "sliders"),
        "adjustments": ("Adjust", "adjust"),
        "cutout": ("Cutout", "ws_cutout"),
        "enhance": ("Enhance", "ws_enhance"),
        "trace": ("Trace", "ws_trace"),
        "laser": ("Laser", "ws_laser"),
    }

    def __init__(
        self,
        panels: dict[str, QWidget],
        layers_widget: QWidget,
        history_widget: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("InspectorPane")
        self.setMinimumWidth(256)
        self.setMaximumWidth(460)
        self._panels = panels
        self._panel_order = list(panels.keys())
        self._visible_panels: list[str] = ["properties", "adjustments"]
        self._active_top: str = "properties"
        self._active_bottom: str = "layers"
        self._layers_collapsed: bool = False
        self._saved_bottom_h: int = preferences.current().layers_drawer_height

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(2)
        self.splitter.splitterMoved.connect(self._on_splitter_moved)

        # ==================== Top Contextual Pane ====================
        top_pane = QWidget()
        tlay = QVBoxLayout(top_pane)
        tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(0)

        # Clean, uncluttered tab header with subtle workspace-signature accent stripe
        self._hdr = _AccentHeaderBar()
        self._hdr.setFixedHeight(35)
        hlay = QHBoxLayout(self._hdr)
        hlay.setContentsMargins(8, 2, 6, 0)
        hlay.setSpacing(2)

        nav_items = [(pid, self.PANEL_META[pid][0], "") for pid in self._panel_order if pid in self.PANEL_META]
        self.top_nav = animations.AnimatedWorkspaceNav(nav_items, compact=True)
        self.top_nav.workspaceSelected.connect(self.set_active_panel)
        hlay.addWidget(self.top_nav, 1)

        # Overflow menu button to reach any tool panel or filter controls
        self.btn_more_panels = tool_button("more", "Panels & Tools", self._show_all_panels_menu, size=14)
        self.btn_more_panels.setFixedSize(24, 24)
        hlay.addWidget(self.btn_more_panels)

        # Collapse inspector drawer button
        self.btn_collapse = tool_button("panel_right", "Hide Side Panel (Ctrl+\\)", self.collapseRequested.emit, size=14)
        self.btn_collapse.setFixedSize(24, 24)
        hlay.addWidget(self.btn_collapse)
        tlay.addWidget(self._hdr)

        # Collapsible property search strip (revealed on demand from ··· menu)
        self.search_bar = QWidget()
        slay = QHBoxLayout(self.search_bar)
        slay.setContentsMargins(8, 5, 8, 5)
        self.search_field = SearchField("Filter controls...")
        self.search_field.textChanged.connect(self._apply_filter)
        slay.addWidget(self.search_field)
        self.search_bar.setVisible(False)
        tlay.addWidget(self.search_bar)

        # Top panel stack
        self.top_stack = QStackedWidget()
        self._panel_indices: dict[str, int] = {}
        for pid, w in panels.items():
            self._panel_indices[pid] = self.top_stack.addWidget(w)
        tlay.addWidget(self.top_stack, 1)
        self.splitter.addWidget(top_pane)

        # ==================== Bottom Layers & History Drawer ====================
        self.bottom_pane = QWidget()
        blay = QVBoxLayout(self.bottom_pane)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.setSpacing(0)

        bhdr = QWidget()
        bhdr.setObjectName("InspectorSubHeader")
        bhdr.setFixedHeight(32)
        bhlay = QHBoxLayout(bhdr)
        bhlay.setContentsMargins(8, 0, 6, 0)
        bhlay.setSpacing(4)

        self.bottom_nav = animations.AnimatedWorkspaceNav(
            [("layers", "Layers", "layers"), ("history", "History", "history")],
            compact=True,
        )
        self.bottom_nav.workspaceSelected.connect(self.set_active_bottom)
        bhlay.addWidget(self.bottom_nav, 1)

        self.btn_toggle_layers = tool_button("chevron_down", "Collapse / Expand Layers", self._toggle_layers_drawer, size=13)
        self.btn_toggle_layers.setFixedSize(22, 22)
        bhlay.addWidget(self.btn_toggle_layers)
        blay.addWidget(bhdr)

        self.bottom_stack = QStackedWidget()
        self.bottom_stack.addWidget(layers_widget)
        self.bottom_stack.addWidget(history_widget)
        blay.addWidget(self.bottom_stack, 1)
        self.splitter.addWidget(self.bottom_pane)

        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([480, self._saved_bottom_h])
        root.addWidget(self.splitter, 1)

        self.set_visible_panels(["properties", "adjustments"])
        self.set_active_panel("properties", animate=False)
        self.set_active_bottom("layers", animate=False)

    def set_workspace_accent(self, accent_hex: str | None) -> None:
        self._hdr.set_accent(accent_hex)

    def _on_splitter_moved(self, _pos: int, _index: int) -> None:
        if not self._layers_collapsed:
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[1] >= 100:
                self._saved_bottom_h = sizes[1]

    def set_visible_panels(self, panel_ids: list[str]) -> None:
        """Display up to 3 readable contextual tabs in the top bar (all remain 1 click away via '···')."""
        clean = [p for p in panel_ids if p in self._panel_indices][:4]
        if not clean:
            clean = ["properties"]
        self._visible_panels = list(clean)
        self.top_nav.set_visible_ids(set(clean))

    def set_active_panel(self, pid: str, animate: bool = True) -> None:
        if pid not in self._panel_indices:
            return
        self._active_top = pid
        if pid not in self._visible_panels:
            if len(self._visible_panels) >= 3:
                self._visible_panels[-1] = pid
            else:
                self._visible_panels.append(pid)
            self.top_nav.set_visible_ids(set(self._visible_panels))
        self.top_nav.set_active(pid, animate=animate)
        self.top_stack.setCurrentIndex(self._panel_indices[pid])
        self._apply_filter(self.search_field.text())
        self.activePanelChanged.emit(pid)

    def set_active_bottom(self, bid: str, animate: bool = True) -> None:
        self._active_bottom = bid
        self.bottom_nav.set_active(bid, animate=animate)
        self.bottom_stack.setCurrentIndex(0 if bid == "layers" else 1)
        if self._layers_collapsed:
            self.set_layers_collapsed(False)

    def set_layers_collapsed(self, collapsed: bool) -> None:
        self._layers_collapsed = collapsed
        self.bottom_stack.setVisible(not collapsed)
        self.btn_toggle_layers.setIcon(icons.icon("chevron_up" if collapsed else "chevron_down"))
        if collapsed:
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 60:
                self._saved_bottom_h = sizes[1]
            self.bottom_pane.setMaximumHeight(32)
            self.splitter.setSizes([max(200, self.height() - 32), 32])
        else:
            self.bottom_pane.setMaximumHeight(16777215)
            h = max(130, self._saved_bottom_h)
            self.splitter.setSizes([max(200, self.height() - h), h])

    def _toggle_layers_drawer(self) -> None:
        self.set_layers_collapsed(not self._layers_collapsed)
        preferences.current().layers_drawer_collapsed = self._layers_collapsed
        preferences.manager().save(emit=False)

    def _toggle_search(self, checked: bool | None = None) -> None:
        show = (not self.search_bar.isVisible()) if checked is None else bool(checked)
        self.search_bar.setVisible(show)
        if show:
            self.search_field.edit.setFocus()
        else:
            self.search_field.setText("")

    def _apply_filter(self, query: str) -> None:
        w = self.top_stack.currentWidget()
        if w is not None and hasattr(w, "apply_search_filter"):
            w.apply_search_filter(query)

    def _show_all_panels_menu(self) -> None:
        menu = QMenu(self)
        for pid in self._panel_order:
            label, ic = self.PANEL_META.get(pid, (pid.title(), "sliders"))
            act = menu.addAction(icons.icon(ic), label)
            act.setCheckable(True)
            act.setChecked(pid == self._active_top)
            act.triggered.connect(lambda _=False, p=pid: self.set_active_panel(p))
        menu.addSeparator()
        a_l = menu.addAction(icons.icon("layers"), "Layers")
        a_l.triggered.connect(lambda: self.set_active_bottom("layers"))
        a_h = menu.addAction(icons.icon("history"), "History")
        a_h.triggered.connect(lambda: self.set_active_bottom("history"))
        menu.addSeparator()
        a_f = menu.addAction(icons.icon("search"), "Filter Controls")
        a_f.setCheckable(True)
        a_f.setChecked(self.search_bar.isVisible())
        a_f.toggled.connect(self._toggle_search)
        menu.exec(self.btn_more_panels.mapToGlobal(self.btn_more_panels.rect().bottomLeft()))
