"""Layers panel V2: clean proportions, unclipped layer names & tactile layer actions."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QSlider,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import BLEND_MODES, GroupLayer, Layer, RasterLayer, VectorLayer
from lasercraft.ui import icons
from lasercraft.ui.widgets.common import combo, separator, tool_button


class LayersPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctrl: DocumentController | None = None
        self._syncing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(5)

        # Blend Mode + Compact Opacity Row
        top = QHBoxLayout()
        top.setSpacing(6)
        self.blend_combo = combo([(m.replace("_", " ").title(), m) for m in BLEND_MODES], "normal", self._on_blend_changed)
        top.addWidget(self.blend_combo, 1)

        self.opacity_slider = QSlider(Qt.Orientation.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(100)
        self.opacity_slider.setFixedWidth(64)
        self.opacity_slider.setToolTip("Active Layer Opacity")
        self.opacity_slider.valueChanged.connect(self._on_opacity_preview)
        self.opacity_slider.sliderReleased.connect(self._on_opacity_commit)
        top.addWidget(self.opacity_slider)

        self.lbl_opacity = QLabel("100%")
        self.lbl_opacity.setObjectName("NumericValue")
        self.lbl_opacity.setFixedWidth(34)
        self.lbl_opacity.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.lbl_opacity)
        lay.addLayout(top)

        # Layer tree with elastic name column + crisp fixed icon columns (NEVER squished!)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(3)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(14)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        hdr = self.tree.header()
        hdr.setStretchLastSection(False)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.tree.setColumnWidth(1, 26)
        self.tree.setColumnWidth(2, 26)
        self.tree.itemSelectionChanged.connect(self._on_selection_changed)
        self.tree.itemClicked.connect(self._on_item_clicked)
        self.tree.itemDoubleClicked.connect(self._on_rename)
        self.tree.itemExpanded.connect(lambda it: self._on_group_expand(it, True))
        self.tree.itemCollapsed.connect(lambda it: self._on_group_expand(it, False))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_layer_context_menu)
        lay.addWidget(self.tree, 1)

        lay.addWidget(separator())

        # Clean Minimal Footer Action Bar (less-used ops in More menu & right-click context menu)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 2, 0, 0)
        bar.setSpacing(2)
        self.btn_add_layer = tool_button("plus", "Add Layer...", self._show_add_menu, size=14)
        self.btn_dup_layer = tool_button("duplicate", "Duplicate Layer", self._duplicate, size=14)
        self.btn_more_layer = tool_button("more", "More Layer Actions", self._show_more_menu, size=14)
        bar.addWidget(self.btn_add_layer)
        bar.addWidget(self.btn_dup_layer)
        bar.addWidget(self.btn_more_layer)
        bar.addStretch(1)
        bar.addWidget(tool_button("trash", "Delete Layer", self._delete, size=14))
        lay.addLayout(bar)

    def _show_add_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("layer_raster"), "New Raster Layer", self._add_raster)
        menu.addAction(icons.icon("layer_vector"), "New Vector Layer", self._add_vector)
        menu.addSeparator()
        menu.addAction(icons.icon("group"), "Group Selected Layers", self._group_selected)
        menu.exec(self.btn_add_layer.mapToGlobal(self.btn_add_layer.rect().topLeft()))

    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction(icons.icon("arrange_up"), "Move Layer Up", lambda: self._move(1))
        menu.addAction(icons.icon("arrange_down"), "Move Layer Down", lambda: self._move(-1))
        menu.addSeparator()
        menu.addAction(icons.icon("group"), "Group Selected", self._group_selected)
        menu.addAction(icons.icon("ungroup"), "Ungroup Active Group", self._ungroup_active)
        menu.exec(self.btn_more_layer.mapToGlobal(self.btn_more_layer.rect().topLeft()))

    def _show_layer_context_menu(self, pos) -> None:
        if not self.ctrl:
            return
        item = self.tree.itemAt(pos)
        menu = QMenu(self)
        if item is not None:
            lyr = self.ctrl.doc.get(item.data(0, Qt.ItemDataRole.UserRole))
            if lyr is not None:
                menu.addAction("Rename...", lambda: self._on_rename(item, 0))
                menu.addAction(icons.icon("duplicate"), "Duplicate", self._duplicate)
                menu.addSeparator()
                menu.addAction(icons.icon("arrange_up"), "Move Up", lambda: self._move(1))
                menu.addAction(icons.icon("arrange_down"), "Move Down", lambda: self._move(-1))
                menu.addSeparator()
                menu.addAction(icons.icon("group"), "Group Selected", self._group_selected)
                if isinstance(lyr, GroupLayer):
                    menu.addAction(icons.icon("ungroup"), "Ungroup", self._ungroup_active)
                menu.addSeparator()
                menu.addAction(icons.icon("eye_off" if lyr.visible else "eye"), "Hide" if lyr.visible else "Show", lambda: self._on_item_clicked(item, 1))
                menu.addAction(icons.icon("unlock" if lyr.locked else "lock"), "Unlock" if lyr.locked else "Lock", lambda: self._on_item_clicked(item, 2))
                menu.addSeparator()
                menu.addAction(icons.icon("trash"), "Delete Layer", self._delete)
                menu.exec(self.tree.viewport().mapToGlobal(pos))
                return
        menu.addAction(icons.icon("layer_raster"), "New Raster Layer", self._add_raster)
        menu.addAction(icons.icon("layer_vector"), "New Vector Layer", self._add_vector)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            for sig, slot in (
                (self.ctrl.layersChanged, self.refresh),
                (self.ctrl.activeLayerChanged, self._sync_active_controls),
            ):
                try:
                    sig.disconnect(slot)
                except TypeError:
                    pass
        self.ctrl = ctrl
        if ctrl is not None:
            ctrl.layersChanged.connect(self.refresh)
            ctrl.activeLayerChanged.connect(self._sync_active_controls)
        self.refresh()

    def _find_tree_item(self, layer_id: str) -> QTreeWidgetItem | None:
        def _walk(item: QTreeWidgetItem) -> QTreeWidgetItem | None:
            if item.data(0, Qt.ItemDataRole.UserRole) == layer_id:
                return item
            for idx in range(item.childCount()):
                hit = _walk(item.child(idx))
                if hit is not None:
                    return hit
            return None

        for i in range(self.tree.topLevelItemCount()):
            hit = _walk(self.tree.topLevelItem(i))
            if hit is not None:
                return hit
        return None

    def _sync_active_controls(self, *_args) -> None:
        """Sync blend/opacity controls and active-item highlight WITHOUT clearing multi-selection."""
        self._syncing = True
        lyr = self.ctrl.doc.active_layer if self.ctrl else None
        editable = lyr is not None and not self.ctrl.doc.is_effectively_locked(lyr)
        self.blend_combo.setEnabled(editable)
        self.opacity_slider.setEnabled(editable)
        if lyr is not None:
            idx = self.blend_combo.findData(lyr.blend_mode)
            if idx >= 0:
                self.blend_combo.setCurrentIndex(idx)
            op = int(round(lyr.opacity * 100))
            self.opacity_slider.setValue(op)
            self.lbl_opacity.setText(f"{op}%")
            # Only force single-item selection if the active layer isn't already among selected items
            selected_ids = {it.data(0, Qt.ItemDataRole.UserRole) for it in self.tree.selectedItems()}
            if lyr.id not in selected_ids:
                item = self._find_tree_item(lyr.id)
                if item is not None:
                    self.tree.clearSelection()
                    item.setSelected(True)
                    self.tree.setCurrentItem(item)
        else:
            self.opacity_slider.setValue(100)
            self.lbl_opacity.setText("—")
        self._syncing = False

    def refresh(self, *_args) -> None:
        self._syncing = True
        self.tree.clear()
        if not self.ctrl:
            self.blend_combo.setEnabled(False)
            self.opacity_slider.setEnabled(False)
            self.lbl_opacity.setText("—")
            self._syncing = False
            return

        doc = self.ctrl.doc

        def _populate(layers: list[Layer], parent_item: QTreeWidgetItem | None) -> None:
            for lyr in reversed(layers):
                item = QTreeWidgetItem()
                item.setData(0, Qt.ItemDataRole.UserRole, lyr.id)
                kind_icon = {"raster": "layer_raster", "vector": "layer_vector", "group": "layer_group"}.get(lyr.kind, "layers")
                item.setIcon(0, icons.icon(kind_icon))
                item.setText(0, lyr.name)
                item.setIcon(1, icons.icon("eye" if lyr.visible else "eye_off"))
                item.setIcon(2, icons.icon("lock" if lyr.locked else "unlock"))
                if parent_item is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent_item.addChild(item)
                if isinstance(lyr, GroupLayer):
                    _populate(lyr.children, item)
                    item.setExpanded(lyr.expanded)
                if lyr.id == doc.active_id:
                    item.setSelected(True)
                    self.tree.setCurrentItem(item)

        _populate(doc.layers, None)
        self._syncing = False
        self._sync_active_controls()

    def _on_group_expand(self, item: QTreeWidgetItem, expanded: bool) -> None:
        if self._syncing or not self.ctrl:
            return
        lyr = self.ctrl.doc.get(item.data(0, Qt.ItemDataRole.UserRole))
        if isinstance(lyr, GroupLayer):
            lyr.expanded = expanded

    def _on_selection_changed(self) -> None:
        if self._syncing or not self.ctrl:
            return
        cur = self.tree.currentItem()
        if cur is None:
            sel = self.tree.selectedItems()
            cur = sel[-1] if sel else None
        if cur:
            self.ctrl.set_active(cur.data(0, Qt.ItemDataRole.UserRole))

    def _on_item_clicked(self, item: QTreeWidgetItem, col: int) -> None:
        if not self.ctrl:
            return
        lyr = self.ctrl.doc.get(item.data(0, Qt.ItemDataRole.UserRole))
        if not lyr:
            return
        if col == 1:
            with self.ctrl.edit(f"{'Hide' if lyr.visible else 'Show'} Layer"):
                lyr.visible = not lyr.visible
        elif col == 2:
            with self.ctrl.edit(f"{'Unlock' if lyr.locked else 'Lock'} Layer"):
                lyr.locked = not lyr.locked

    def _on_rename(self, item: QTreeWidgetItem, col: int) -> None:
        if not self.ctrl or col != 0:
            return
        lyr = self.ctrl.doc.get(item.data(0, Qt.ItemDataRole.UserRole))
        if not lyr:
            return
        name, ok = QInputDialog.getText(self, "Rename Layer", "Layer Name:", text=lyr.name)
        if ok and name.strip():
            with self.ctrl.edit("Rename Layer"):
                lyr.name = name.strip()

    def _on_blend_changed(self, mode: str) -> None:
        if self._syncing or not self.ctrl or not self.ctrl.doc.active_layer:
            return
        lyr = self.ctrl.doc.active_layer
        if self.ctrl.doc.is_effectively_locked(lyr):
            return
        with self.ctrl.edit("Change Blend Mode"):
            lyr.blend_mode = mode

    def _on_opacity_preview(self, val: int) -> None:
        self.lbl_opacity.setText(f"{val}%")
        if self._syncing or not self.ctrl or not self.ctrl.doc.active_layer:
            return
        lyr = self.ctrl.doc.active_layer
        if self.ctrl.doc.is_effectively_locked(lyr):
            return
        lyr.opacity = val / 100.0
        if self.opacity_slider.isSliderDown():
            self.ctrl.notify_preview()
        else:
            self.ctrl.commit("Change Layer Opacity", structure=False)

    def _on_opacity_commit(self) -> None:
        if self._syncing or not self.ctrl or not self.ctrl.doc.active_layer:
            return
        if self.ctrl.doc.is_effectively_locked(self.ctrl.doc.active_layer):
            return
        self.ctrl.commit("Change Layer Opacity", structure=False)

    def _add_raster(self) -> None:
        if not self.ctrl:
            return
        import numpy as np

        doc = self.ctrl.doc
        with self.ctrl.edit("New Raster Layer"):
            arr = np.zeros((doc.height, doc.width, 4), dtype=np.uint8)
            doc.add_layer(RasterLayer(name=doc.unique_layer_name("Raster Layer"), image=arr))

    def _add_vector(self) -> None:
        if not self.ctrl:
            return
        doc = self.ctrl.doc
        with self.ctrl.edit("New Vector Layer"):
            doc.add_layer(VectorLayer(name=doc.unique_layer_name("Vector Layer")))

    def _duplicate(self) -> None:
        if not self.ctrl or not self.ctrl.doc.active_layer:
            return
        lyr = self.ctrl.doc.active_layer
        with self.ctrl.edit("Duplicate Layer"):
            dup = lyr.clone(fresh_id=True)
            dup.name = self.ctrl.doc.unique_layer_name(f"{lyr.name} Copy")
            self.ctrl.doc.add_layer(dup, above_id=lyr.id)

    def _delete(self) -> None:
        if not self.ctrl or not self.ctrl.doc.active_layer:
            return
        if self.ctrl.doc.is_effectively_locked(self.ctrl.doc.active_layer):
            return
        with self.ctrl.edit("Delete Layer"):
            self.ctrl.doc.remove_layer(self.ctrl.doc.active_id)

    def _move(self, delta: int) -> None:
        if not self.ctrl or not self.ctrl.doc.active_id:
            return
        found = self.ctrl.doc.find_with_parent(self.ctrl.doc.active_id)
        if not found:
            return
        container, idx, _ = found
        new_idx = max(0, min(len(container) - 1, idx + delta))
        if new_idx == idx:
            return
        with self.ctrl.edit("Reorder Layer"):
            self.ctrl.doc.raise_layer(self.ctrl.doc.active_id, delta)

    def _group_selected(self) -> None:
        if not self.ctrl:
            return
        ids = [it.data(0, Qt.ItemDataRole.UserRole) for it in self.tree.selectedItems()]
        if ids:
            with self.ctrl.edit("Group Layers"):
                self.ctrl.doc.group_layers(ids, self.ctrl.doc.unique_layer_name("Group"))

    def _ungroup_active(self) -> None:
        if not self.ctrl or not isinstance(self.ctrl.doc.active_layer, GroupLayer):
            return
        with self.ctrl.edit("Ungroup Layers"):
            self.ctrl.doc.ungroup(self.ctrl.doc.active_layer.id)
