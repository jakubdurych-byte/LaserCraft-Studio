"""Context-sensitive Properties inspector for Vector Shapes & Raster Layers."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFontComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer, VectorLayer
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.widgets.common import ColorButton, PanelPage, SliderRow, button, hbox, hint, tool_button
from lasercraft.vector.model import Gradient, GradientStop, GroupShape, Shape, TextShape


class PropertiesPanel(PanelPage):
    def __init__(self, canvas: StudioCanvas, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.ctrl: DocumentController | None = None
        self._syncing = False

        # Document Info
        self.sec_doc = self.section("Document", True)
        self.lbl_doc = hint("No document open.")
        self.sec_doc.addWidget(self.lbl_doc)

        # Vector Appearance
        self.sec_vec = self.section("Vector Style", True)
        self.fill_btn = ColorButton("#3d8bfd", allow_none=True)
        self.fill_btn.colorChanged.connect(self._on_fill_changed)
        self.stroke_btn = ColorButton("#000000", allow_none=True)
        self.stroke_btn.colorChanged.connect(self._on_stroke_changed)
        self.btn_grad = button("Linear Gradient", "gradient", self._apply_gradient)
        self.sec_vec.addRow("Fill", self.fill_btn)
        self.sec_vec.addWidget(self.btn_grad)
        self.sec_vec.addRow("Stroke", self.stroke_btn)

        self.sp_stroke_w = QDoubleSpinBox()
        self.sp_stroke_w.setRange(0.0, 200.0)
        self.sp_stroke_w.setSuffix(" px")
        self.sp_stroke_w.valueChanged.connect(self._on_stroke_w_changed)
        self.sec_vec.addRow("Stroke Width", self.sp_stroke_w)

        self.sl_opacity = SliderRow("Opacity", 0, 100, 100, suffix="%")
        self.sl_opacity.valueCommitted.connect(self._on_opacity_changed)
        self.sec_vec.addWidget(self.sl_opacity)

        # Vector Arrange, Align, Booleans & Transform
        self.sec_arrange = self.section("Align, Transform & Booleans", True)
        align_row = QHBoxLayout()
        align_row.setSpacing(2)
        for ic, tip, mode in (
            ("align_left", "Align Left", "left"), ("align_hcenter", "Align Center H", "hcenter"),
            ("align_right", "Align Right", "right"), ("align_top", "Align Top", "top"),
            ("align_vcenter", "Align Center V", "vcenter"), ("align_bottom", "Align Bottom", "bottom"),
        ):
            align_row.addWidget(tool_button(ic, tip, lambda m=mode: self._align(m), size=16))
        align_row.addStretch(1)
        self.sec_arrange.addLayout(align_row)

        dist_row = QHBoxLayout()
        dist_row.setSpacing(2)
        dist_row.addWidget(tool_button("distribute_h", "Distribute Horizontally", lambda: self._distribute("h"), size=16))
        dist_row.addWidget(tool_button("distribute_v", "Distribute Vertically", lambda: self._distribute("v"), size=16))
        dist_row.addWidget(tool_button("flip_h", "Mirror Horizontally", lambda: self._mirror(True), size=16))
        dist_row.addWidget(tool_button("flip_v", "Mirror Vertically", lambda: self._mirror(False), size=16))
        dist_row.addWidget(tool_button("rotate_cw", "Rotate 90° CW", lambda: self._rotate(90), size=16))
        dist_row.addWidget(tool_button("duplicate", "Duplicate Selected", self._duplicate_shapes, size=16))
        dist_row.addWidget(tool_button("group", "Group Shapes", self._group_shapes, size=16))
        dist_row.addWidget(tool_button("ungroup", "Ungroup Shapes", self._ungroup_shapes, size=16))
        dist_row.addStretch(1)
        self.sec_arrange.addLayout(dist_row)

        bool_grid = QGridLayout()
        for idx, (lbl, op) in enumerate((("Union", "union"), ("Subtract", "subtract"), ("Intersect", "intersect"), ("XOR", "xor"))):
            bool_grid.addWidget(button(lbl, on_click=lambda o=op: self._boolean(o)), idx // 2, idx % 2)
        self.sec_arrange.addLayout(bool_grid)

        self.sec_arrange.addWidget(button("Simplify Selected Paths", "path_cleanup", self._simplify_selected))

        # Text Properties
        self.sec_text = self.section("Text Properties", False)
        self.ed_text = QLineEdit()
        self.ed_text.editingFinished.connect(self._on_text_changed)
        self.font_combo = QFontComboBox()
        self.font_combo.currentFontChanged.connect(self._on_text_changed)
        self.sp_font_size = QDoubleSpinBox()
        self.sp_font_size.setRange(6, 500)
        self.sp_font_size.setValue(48)
        self.sp_font_size.valueChanged.connect(self._on_text_changed)
        self.chk_bold = QCheckBox("Bold")
        self.chk_bold.toggled.connect(self._on_text_changed)
        self.chk_italic = QCheckBox("Italic")
        self.chk_italic.toggled.connect(self._on_text_changed)
        self.sec_text.addRow("Text", self.ed_text)
        self.sec_text.addRow("Font", self.font_combo)
        self.sec_text.addRow("Size", self.sp_font_size)
        self.sec_text.addLayout(hbox(self.chk_bold, self.chk_italic, stretch_last=True))

        self.canvas.selectionShapesChanged.connect(self.refresh)
        self.refresh()

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            try:
                self.ctrl.changed.disconnect(self.refresh)
            except TypeError:
                pass
        self.ctrl = ctrl
        if ctrl is not None:
            ctrl.changed.connect(self.refresh)
        self.refresh()

    def refresh(self, *_args) -> None:
        self._syncing = True
        if not self.ctrl:
            self.lbl_doc.setText("No document open.")
            self.sec_vec.setVisible(False)
            self.sec_arrange.setVisible(False)
            self.sec_text.setVisible(False)
            self._syncing = False
            return

        doc = self.ctrl.doc
        lyr = doc.active_layer
        lyr_info = f"Active: {lyr.name} ({lyr.kind})" if lyr else "No active layer"
        self.lbl_doc.setText(f"{doc.name}\n{doc.width} × {doc.height} px  •  {int(doc.dpi)} DPI\n{lyr_info}")

        shapes = self.canvas.selected_shapes()
        has_vec = bool(shapes)
        self.sec_vec.setVisible(has_vec)
        self.sec_arrange.setVisible(has_vec)
        if shapes:
            s = shapes[0]
            self.fill_btn.setColor(s.style.fill if isinstance(s.style.fill, str) else None)
            self.stroke_btn.setColor(s.style.stroke if isinstance(s.style.stroke, str) else None)
            self.sp_stroke_w.setValue(s.style.stroke_width)
            self.sl_opacity.setValue(s.style.opacity * 100.0)
            is_text = isinstance(s, TextShape)
            self.sec_text.setVisible(is_text)
            if is_text:
                self.ed_text.setText(s.text)
                self.sp_font_size.setValue(s.font_size)
                self.chk_bold.setChecked(s.bold)
                self.chk_italic.setChecked(s.italic)
        else:
            self.sec_text.setVisible(False)
        self._syncing = False

    def _on_fill_changed(self, color: str | None) -> None:
        if self._syncing or not self.ctrl:
            return
        with self.ctrl.edit("Change Fill", structure=False):
            for s in self.canvas.selected_shapes():
                s.style.fill = color

    def _on_stroke_changed(self, color: str | None) -> None:
        if self._syncing or not self.ctrl:
            return
        with self.ctrl.edit("Change Stroke", structure=False):
            for s in self.canvas.selected_shapes():
                s.style.stroke = color
                if color and s.style.stroke_width <= 0:
                    s.style.stroke_width = 2.0

    def _apply_gradient(self) -> None:
        if not self.ctrl:
            return
        with self.ctrl.edit("Apply Gradient Fill", structure=False):
            for s in self.canvas.selected_shapes():
                c1 = s.style.fill if isinstance(s.style.fill, str) else "#3d8bfd"
                s.style.fill = Gradient(kind="linear", stops=[GradientStop(0.0, c1), GradientStop(1.0, "#1e293b")])

    def _on_stroke_w_changed(self, w: float) -> None:
        if self._syncing or not self.ctrl:
            return
        with self.ctrl.edit("Change Stroke Width", structure=False):
            for s in self.canvas.selected_shapes():
                s.style.stroke_width = w

    def _on_opacity_changed(self, val: float) -> None:
        if self._syncing or not self.ctrl:
            return
        with self.ctrl.edit("Change Shape Opacity", structure=False):
            for s in self.canvas.selected_shapes():
                s.style.opacity = val / 100.0

    def _on_text_changed(self, *_args) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self.canvas.selected_shapes() if isinstance(s, TextShape)]
        if not shapes:
            return
        with self.ctrl.edit("Edit Text", structure=False):
            for s in shapes:
                s.text = self.ed_text.text()
                s.font_family = self.font_combo.currentFont().family()
                s.font_size = self.sp_font_size.value()
                s.bold = self.chk_bold.isChecked()
                s.italic = self.chk_italic.isChecked()

    def _align(self, mode: str) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or not shapes:
            return
        from PyQt6.QtCore import QRectF
        from lasercraft.vector.ops import align_shapes

        ref = QRectF(0, 0, self.ctrl.doc.width, self.ctrl.doc.height) if len(shapes) == 1 else None
        with self.ctrl.edit(f"Align {mode}", structure=False):
            align_shapes(shapes, mode, ref)

    def _distribute(self, axis: str) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or len(shapes) < 3:
            return
        from lasercraft.vector.ops import distribute_shapes

        with self.ctrl.edit("Distribute Objects", structure=False):
            distribute_shapes(shapes, axis)

    def _mirror(self, horiz: bool) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import mirror_shapes

        with self.ctrl.edit("Mirror Objects", structure=False):
            mirror_shapes(shapes, horiz)

    def _rotate(self, deg: float) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import rotate_shapes

        with self.ctrl.edit(f"Rotate {deg}°", structure=False):
            rotate_shapes(shapes, deg)

    def _duplicate_shapes(self) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.model import translate_shape

        new_ids = []
        with self.ctrl.edit("Duplicate Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not lyr.locked:
                    additions = []
                    for s in lyr.shapes:
                        if s in shapes:
                            dup = s.clone(fresh_id=True)
                            translate_shape(dup, 16, 16)
                            additions.append(dup)
                            new_ids.append(dup.id)
                    lyr.shapes.extend(additions)
        self.canvas.set_selected_shapes(new_ids)

    def _group_shapes(self) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or len(shapes) < 2:
            return
        want = set(self.canvas.selected_shape_ids)
        with self.ctrl.edit("Group Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not lyr.locked:
                    picked = [s for s in lyr.shapes if s.id in want]
                    if len(picked) >= 2:
                        grp = GroupShape(children=picked, name="Group")
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
                        lyr.shapes.append(grp)
                        self.canvas.set_selected_shapes([grp.id])
                        break

    def _ungroup_shapes(self) -> None:
        shapes = [s for s in self.canvas.selected_shapes() if isinstance(s, GroupShape)]
        if not self.ctrl or not shapes:
            return
        new_ids = []
        with self.ctrl.edit("Ungroup Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not lyr.locked:
                    out = []
                    for s in lyr.shapes:
                        if isinstance(s, GroupShape) and s in shapes:
                            kids = s.ungroup()
                            out.extend(kids)
                            new_ids.extend(k.id for k in kids)
                        else:
                            out.append(s)
                    lyr.shapes = out
        self.canvas.set_selected_shapes(new_ids)

    def _boolean(self, op: str) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or len(shapes) < 2:
            return
        from lasercraft.vector.ops import boolean_op

        res = boolean_op(shapes, op)
        if not res:
            return
        want = set(self.canvas.selected_shape_ids)
        with self.ctrl.edit(f"Boolean {op.title()}"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not lyr.locked:
                    if any(s.id in want for s in lyr.shapes):
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
                        lyr.shapes.append(res)
                        break
        self.canvas.set_selected_shapes([res.id])

    def _simplify_selected(self) -> None:
        shapes = self.canvas.selected_shapes()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import simplify_path

        want = set(self.canvas.selected_shape_ids)
        with self.ctrl.edit("Simplify Paths"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not lyr.locked:
                    lyr.shapes = [simplify_path(s.to_path_shape(), 1.2) if s.id in want else s for s in lyr.shapes]
