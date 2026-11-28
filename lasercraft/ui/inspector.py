"""Unified Collapsible Right Studio Inspector — Zero Truncation, Contextual & Searchable."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import animations, icons, preferences
from .widgets.common import SearchField, tool_button


class StudioInspector(QWidget):
    """Cohesive right-hand inspector with contextual top pane and collapsible Layers/History drawer."""

    collapseRequested = pyqtSignal()
    activePanelChanged = pyqtSignal(str)

    PANEL_META: dict[str, tuple[str, str]] = {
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
        self.setMinimumWidth(268)
        self.setMaximumWidth(480)
        self._panels = panels
        self._panel_order = list(panels.keys())
        self._visible_panels: list[str] = ["properties", "adjustments", "trace"]
        self._active_top: str = "properties"
        self._active_bottom: str = "layers"
        self._layers_collapsed: bool = False
        self._saved_bottom_h: int = preferences.current().layers_drawer_height

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setHandleWidth(3)

        # ==================== Top Contextual Pane ====================
        top_pane = QWidget()
        tlay = QVBoxLayout(top_pane)
        tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(0)

        # Clean tab header (shows only 3-4 contextual tabs -> NEVER truncated!)
        hdr = QWidget()
        hdr.setObjectName("InspectorHeader")
        hdr.setFixedHeight(38)
        hlay = QHBoxLayout(hdr)
        hlay.setContentsMargins(8, 0, 6, 0)
        hlay.setSpacing(2)

        nav_items = [(pid, self.PANEL_META[pid][0], "") for pid in self._panel_order if pid in self.PANEL_META]
        self.top_nav = animations.AnimatedWorkspaceNav(nav_items, compact=True)
        self.top_nav.workspaceSelected.connect(self.set_active_panel)
        hlay.addWidget(self.top_nav, 1)

        # Overflow menu button to reach any hidden panel instantly
        self.btn_more_panels = tool_button("more", "Switch or Show Any Inspector Panel", self._show_all_panels_menu, size=14)
        self.btn_more_panels.setFixedSize(24, 24)
        hlay.addWidget(self.btn_more_panels)

        # Quick search toggle
        self.btn_search = tool_button("search", "Filter Inspector Controls", self._toggle_search, checkable=True, size=14)
        self.btn_search.setFixedSize(24, 24)
        hlay.addWidget(self.btn_search)

        # Collapse inspector drawer button
        self.btn_collapse = tool_button("panel_right", "Hide Inspector Panel", self.collapseRequested.emit, size=14)
        self.btn_collapse.setFixedSize(24, 24)
        hlay.addWidget(self.btn_collapse)
        tlay.addWidget(hdr)

        # Collapsible property search strip
        self.search_bar = QWidget()
        slay = QHBoxLayout(self.search_bar)
        slay.setContentsMargins(10, 6, 10, 6)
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
        bhdr.setFixedHeight(34)
        bhlay = QHBoxLayout(bhdr)
        bhlay.setContentsMargins(8, 0, 6, 0)
        bhlay.setSpacing(4)

        self.bottom_nav = animations.AnimatedWorkspaceNav(
            [("layers", "Layers", "layers"), ("history", "History", "history")],
            compact=True,
        )
        self.bottom_nav.workspaceSelected.connect(self.set_active_bottom)
        bhlay.addWidget(self.bottom_nav, 1)

        self.btn_toggle_layers = tool_button("chevron_down", "Collapse / Expand Layers Drawer", self._toggle_layers_drawer, size=14)
        self.btn_toggle_layers.setFixedSize(24, 24)
        bhlay.addWidget(self.btn_toggle_layers)
        blay.addWidget(bhdr)

        self.bottom_stack = QStackedWidget()
        self.bottom_stack.addWidget(layers_widget)
        self.bottom_stack.addWidget(history_widget)
        blay.addWidget(self.bottom_stack, 1)
        self.splitter.addWidget(self.bottom_pane)

        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 2)
        self.splitter.setSizes([460, self._saved_bottom_h])
        root.addWidget(self.splitter, 1)

        self.set_visible_panels(["properties", "adjustments", "trace"])
        self.set_active_panel("properties", animate=False)
        self.set_active_bottom("layers", animate=False)

    def set_visible_panels(self, panel_ids: list[str]) -> None:
        """Display at most 3 readable contextual tabs in the top bar (all remain 1 click away via '···')."""
        clean = [p for p in panel_ids if p in self._panel_indices][:3]
        if not clean:
            clean = ["properties"]
        self._visible_panels = list(clean)
        self.top_nav.set_visible_ids(set(clean))

    def set_active_panel(self, pid: str, animate: bool = True) -> None:
        if pid not in self._panel_indices:
            return
        self._active_top = pid
        # Promote active tab into the visible set while keeping at most 3 tabs (prevents truncation)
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
            self.bottom_pane.setMaximumHeight(34)
            self.splitter.setSizes([max(200, self.height() - 34), 34])
        else:
            self.bottom_pane.setMaximumHeight(16777215)
            h = max(140, self._saved_bottom_h)
            self.splitter.setSizes([max(200, self.height() - h), h])

    def _toggle_layers_drawer(self) -> None:
        self.set_layers_collapsed(not self._layers_collapsed)
        preferences.current().layers_drawer_collapsed = self._layers_collapsed
        preferences.manager().save(emit=False)

    def _toggle_search(self, checked: bool) -> None:
        self.search_bar.setVisible(checked)
        if checked:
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
        menu.exec(self.btn_more_panels.mapToGlobal(self.btn_more_panels.rect().bottomLeft()))
