"""Context-Sensitive Properties Inspector — Adapts Cleanly to Active Tool, Selection & Layer."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFontComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QSpinBox,
    QWidget,
)

from lasercraft.core.controller import DocumentController
from lasercraft.core.document import RasterLayer, VectorLayer
from lasercraft.ui.canvas import StudioCanvas
from lasercraft.ui.tools.base import CanvasTool
from lasercraft.ui.widgets.common import ColorButton, PanelPage, SliderRow, button, combo, hbox, hint, tool_button
from lasercraft.vector.model import Gradient, GradientStop, GroupShape, TextShape

_SELECTION_TOOL_IDS = {
    "select_rect",
    "select_ellipse",
    "select_lasso",
    "select_polygon",
    "select_wand",
    "select_color",
    "select_object",
    "select_brush",
}
_BRUSH_LIKE_TOOL_IDS = {
    "brush",
    "pencil",
    "airbrush",
    "eraser",
    "bg_eraser",
    "obj_eraser",
    "clone_stamp",
    "healing_brush",
    "spot_heal",
}
_VEC_CREATE_TOOL_IDS = {
    "vec_pen",
    "vec_freehand",
    "vec_line",
    "vec_rect",
    "vec_rounded_rect",
    "vec_ellipse",
    "vec_polygon",
    "vec_star",
    "vec_text",
    "vec_vtext",
    "vec_text_path",
}


class PropertiesPanel(PanelPage):
    """Adaptive inspector showing ONLY the controls relevant to the user's current tool or selection."""

    actionRequested = pyqtSignal(str)

    def __init__(self, canvas: StudioCanvas, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.canvas = canvas
        self.ctrl: DocumentController | None = None
        self._tool: CanvasTool | None = None
        self._syncing = False

        # ==================================================================
        # 1. Contextual Tool Settings: Brush & Eraser
        # ==================================================================
        self.sec_brush = self.section("Brush", True)
        self.sl_brush_size = SliderRow("Size", 1, 300, 24, suffix=" px")
        self.sl_brush_size.valueChanged.connect(self._on_brush_size)
        self.sl_brush_opacity = SliderRow("Opacity", 1, 100, 100, suffix="%")
        self.sl_brush_opacity.valueChanged.connect(self._on_brush_opacity)
        self.btn_brush_color = ColorButton("#000000")
        self.btn_brush_color.colorChanged.connect(self._on_brush_color)
        self._brush_color_row = QWidget()
        bcr = QHBoxLayout(self._brush_color_row)
        bcr.setContentsMargins(0, 2, 0, 0)
        bcr.addWidget(QLabel("Color"))
        bcr.addStretch(1)
        bcr.addWidget(self.btn_brush_color)
        self.sec_brush.addWidget(self.sl_brush_size)
        self.sec_brush.addWidget(self.sl_brush_opacity)
        self.sec_brush.addWidget(self._brush_color_row)
        self.sec_brush.addWidget(hint("Use [ and ] keys to resize brush quickly."))

        # ==================================================================
        # 2. Contextual Tool Settings: Selection Tools & Active Selection
        # ==================================================================
        self.sec_sel_tool = self.section("Selection", True)
        self.cmb_sel_mode = combo(
            [("Replace", "replace"), ("Add", "add"), ("Subtract", "subtract"), ("Intersect", "intersect")],
            "replace",
            self._on_sel_mode,
        )
        self._sel_mode_host = QWidget()
        smh = QHBoxLayout(self._sel_mode_host)
        smh.setContentsMargins(0, 0, 0, 0)
        lbl_sm = QLabel("Mode")
        lbl_sm.setFixedWidth(74)
        smh.addWidget(lbl_sm)
        smh.addWidget(self.cmb_sel_mode, 1)
        self.sec_sel_tool.addWidget(self._sel_mode_host)

        self.sl_sel_feather = SliderRow("Feather", 0, 50, 0, suffix=" px")
        self.sl_sel_feather.valueChanged.connect(self._on_sel_feather)
        self.sec_sel_tool.addWidget(self.sl_sel_feather)

        # Magic Wand specific
        self.sl_wand_tol = SliderRow("Tolerance", 0, 100, 30, suffix="%")
        self.sl_wand_tol.valueChanged.connect(self._on_wand_tol)
        self.chk_wand_contig = QCheckBox("Contiguous pixels only")
        self.chk_wand_contig.setChecked(True)
        self.chk_wand_contig.toggled.connect(self._on_wand_contig)
        self.sec_sel_tool.addWidget(self.sl_wand_tol)
        self.sec_sel_tool.addWidget(self.chk_wand_contig)

        # Selection Brush specific
        self.sl_sel_brush = SliderRow("Brush Size", 2, 300, 32, suffix=" px")
        self.sl_sel_brush.valueChanged.connect(self._on_sel_brush_size)
        self.sec_sel_tool.addWidget(self.sl_sel_brush)

        # Smart AI Select Subject shortcut when no active selection
        self.btn_sel_subject = button("Select Subject (AI)", "subject", lambda: self.actionRequested.emit("sel_subject"))
        self.sec_sel_tool.addWidget(self.btn_sel_subject)

        # Active selection actions (shown ONLY when a raster selection mask exists)
        self._sel_active_box = QWidget()
        sab = QGridLayout(self._sel_active_box)
        sab.setContentsMargins(0, 4, 0, 0)
        sab.setSpacing(5)
        sab.addWidget(button("Keep Cutout", "scissors", lambda: self.actionRequested.emit("sel_keep"), primary=True), 0, 0)
        sab.addWidget(button("Delete Inside", "trash", lambda: self.actionRequested.emit("sel_delete")), 0, 1)
        sab.addWidget(button("Invert", "selection_invert", lambda: self.actionRequested.emit("sel_invert")), 1, 0)
        sab.addWidget(button("Deselect", "deselect", lambda: self.actionRequested.emit("sel_clear")), 1, 1)
        self.sec_sel_tool.addWidget(self._sel_active_box)

        self.sec_sel_refine = self.section("Refine Selection", False)
        rgrid = QGridLayout()
        rgrid.setSpacing(5)
        rgrid.addWidget(button("Expand +2px", "selection_expand", lambda: self.actionRequested.emit("sel_expand")), 0, 0)
        rgrid.addWidget(button("Contract -2px", "selection_contract", lambda: self.actionRequested.emit("sel_contract")), 0, 1)
        rgrid.addWidget(button("Feather 3px", "feather", lambda: self.actionRequested.emit("sel_feather")), 1, 0, 1, 2)
        self.sec_sel_refine.addLayout(rgrid)

        # ==================================================================
        # 3. Contextual Tool Settings: Crop
        # ==================================================================
        self.sec_crop = self.section("Crop", True)
        self.sec_crop.addWidget(hint("Drag on the canvas to choose the crop area, then apply."))
        self.sec_crop.addLayout(hbox(
            button("Apply Crop", "check", self._apply_crop, primary=True),
            button("Cancel", on_click=self._cancel_crop),
            spacing=6,
        ))

        # ==================================================================
        # 4. Contextual Tool Settings: Direct Node & Path Edit
        # ==================================================================
        self.sec_node = self.section("Path & Node", True)
        self.sec_node.addWidget(hint("Click a path to inspect nodes. Double-click a segment to insert a node."))
        nrow = QHBoxLayout()
        nrow.setSpacing(4)
        for lbl, kind in (("Corner", "corner"), ("Smooth", "smooth"), ("Symmetric", "symmetric")):
            nrow.addWidget(button(lbl, on_click=lambda k=kind: self._node_convert(k)))
        self.sec_node.addLayout(nrow)
        self.sec_node.addLayout(hbox(
            button("Split Path", on_click=self._node_split),
            button("Simplify", "path_cleanup", self._simplify_selected),
            spacing=6,
        ))

        # ==================================================================
        # 5. Contextual Tool Settings: Vector Creation (Pen / Shapes / Text)
        # ==================================================================
        self.sec_create = self.section("Draw Style", True)
        self.create_fill_btn = ColorButton("#3d8bfd", allow_none=True)
        self.create_fill_btn.colorChanged.connect(self._on_create_fill)
        self.create_stroke_btn = ColorButton("#000000", allow_none=True)
        self.create_stroke_btn.colorChanged.connect(self._on_create_stroke)
        c_row = QHBoxLayout()
        c_row.setSpacing(8)
        c_row.addWidget(QLabel("Fill"))
        c_row.addWidget(self.create_fill_btn)
        c_row.addSpacing(6)
        c_row.addWidget(QLabel("Stroke"))
        c_row.addWidget(self.create_stroke_btn)
        c_row.addStretch(1)
        self.sec_create.addLayout(c_row)

        self.sp_create_sw = QDoubleSpinBox()
        self.sp_create_sw.setRange(0.0, 100.0)
        self.sp_create_sw.setSuffix(" px")
        self.sp_create_sw.valueChanged.connect(self._on_create_sw)
        self.sec_create.addRow("Stroke Width", self.sp_create_sw)

        # Tool-specific parameter rows (shown only for matching tool)
        self.sp_rect_radius = QDoubleSpinBox()
        self.sp_rect_radius.setRange(0.0, 200.0)
        self.sp_rect_radius.setSuffix(" px")
        self.sp_rect_radius.valueChanged.connect(self._on_rect_radius)
        self._row_rect_radius = self._labeled_host("Corner Radius", self.sp_rect_radius)
        self.sec_create.addWidget(self._row_rect_radius)

        self.sp_poly_sides = QSpinBox()
        self.sp_poly_sides.setRange(3, 32)
        self.sp_poly_sides.setValue(6)
        self.sp_poly_sides.valueChanged.connect(self._on_poly_sides)
        self._row_poly_sides = self._labeled_host("Sides", self.sp_poly_sides)
        self.sec_create.addWidget(self._row_poly_sides)

        self.sp_star_pts = QSpinBox()
        self.sp_star_pts.setRange(3, 24)
        self.sp_star_pts.setValue(5)
        self.sp_star_pts.valueChanged.connect(self._on_star_pts)
        self._row_star_pts = self._labeled_host("Points", self.sp_star_pts)
        self.sec_create.addWidget(self._row_star_pts)

        self.sp_text_create_sz = QDoubleSpinBox()
        self.sp_text_create_sz.setRange(6.0, 400.0)
        self.sp_text_create_sz.setValue(48.0)
        self.sp_text_create_sz.setSuffix(" px")
        self.sp_text_create_sz.valueChanged.connect(self._on_text_create_sz)
        self._row_text_sz = self._labeled_host("Font Size", self.sp_text_create_sz)
        self.sec_create.addWidget(self._row_text_sz)

        self._pen_hint = hint("Click for corners, drag for curves. Click start to close or press Enter to finish.")
        self.sec_create.addWidget(self._pen_hint)

        # ==================================================================
        # 6. Selected Vector Object(s) Appearance & Actions
        # ==================================================================
        self.sec_vec = self.section("Appearance", True)
        self.fill_btn = ColorButton("#7c5cff", allow_none=True)
        self.fill_btn.colorChanged.connect(self._on_fill_changed)
        self.stroke_btn = ColorButton("#000000", allow_none=True)
        self.stroke_btn.colorChanged.connect(self._on_stroke_changed)
        self.btn_grad = tool_button("gradient", "Apply Linear Gradient Fill", self._apply_gradient, size=14)

        fs_row = QHBoxLayout()
        fs_row.setSpacing(6)
        fs_row.addWidget(QLabel("Fill"))
        fs_row.addWidget(self.fill_btn)
        fs_row.addWidget(self.btn_grad)
        fs_row.addSpacing(6)
        fs_row.addWidget(QLabel("Stroke"))
        fs_row.addWidget(self.stroke_btn)
        fs_row.addStretch(1)
        self.sec_vec.addLayout(fs_row)

        self.sp_stroke_w = QDoubleSpinBox()
        self.sp_stroke_w.setRange(0.0, 200.0)
        self.sp_stroke_w.setSuffix(" px")
        self.sp_stroke_w.setKeyboardTracking(False)
        self.sp_stroke_w.valueChanged.connect(self._on_stroke_w_changed)
        self._row_stroke_w = self._labeled_host("Stroke Width", self.sp_stroke_w)
        self.sec_vec.addWidget(self._row_stroke_w)

        self.sl_opacity = SliderRow("Opacity", 0, 100, 100, suffix="%")
        self.sl_opacity.valueCommitted.connect(self._on_opacity_changed)
        self.sec_vec.addWidget(self.sl_opacity)

        # Typography (ONLY shown when a TextShape is selected)
        self.sec_text = self.section("Typography", True)
        self.ed_text = QLineEdit()
        self.ed_text.editingFinished.connect(self._on_text_str_changed)
        self.font_combo = QFontComboBox()
        self.font_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font_combo.setMinimumContentsLength(8)
        self.font_combo.setMinimumWidth(90)
        self.font_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.font_combo.currentFontChanged.connect(self._on_font_family_changed)
        self.sp_font_size = QDoubleSpinBox()
        self.sp_font_size.setRange(6, 500)
        self.sp_font_size.setValue(48)
        self.sp_font_size.setSuffix(" pt")
        self.sp_font_size.setKeyboardTracking(False)
        self.sp_font_size.valueChanged.connect(self._on_font_size_changed)
        self.chk_bold = QCheckBox("Bold")
        self.chk_bold.toggled.connect(self._on_bold_toggled)
        self.chk_italic = QCheckBox("Italic")
        self.chk_italic.toggled.connect(self._on_italic_toggled)
        self.sec_text.addRow("Text", self.ed_text)
        self.sec_text.addRow("Font", self.font_combo)
        self.sec_text.addRow("Size", self.sp_font_size)
        self.sec_text.addLayout(hbox(self.chk_bold, self.chk_italic, stretch_last=True))

        # Transform & Arrange (adapts to 1 object vs multi-selection!)
        self.sec_arrange = self.section("Transform", True)
        t_row = QHBoxLayout()
        t_row.setSpacing(2)
        t_row.addWidget(tool_button("align_hcenter", "Center Horizontally", lambda: self._align("hcenter"), size=15))
        t_row.addWidget(tool_button("align_vcenter", "Center Vertically", lambda: self._align("vcenter"), size=15))
        t_row.addWidget(tool_button("flip_h", "Flip Horizontal", lambda: self._mirror(True), size=15))
        t_row.addWidget(tool_button("flip_v", "Flip Vertical", lambda: self._mirror(False), size=15))
        t_row.addWidget(tool_button("rotate_cw", "Rotate 90° CW", lambda: self._rotate(90), size=15))
        t_row.addWidget(tool_button("duplicate", "Duplicate", self._duplicate_shapes, size=15))
        self.btn_ungroup = tool_button("ungroup", "Ungroup", self._ungroup_shapes, size=15)
        t_row.addWidget(self.btn_ungroup)
        t_row.addStretch(1)
        self.sec_arrange.addLayout(t_row)

        # Multi-Selection Controls (ONLY visible when 2+ shapes selected — no duplicate Transform section!)
        self.sec_multi = self.section("Arrange & Combine", True)
        align_row = QHBoxLayout()
        align_row.setSpacing(2)
        for ic, tip, mode in (
            ("align_left", "Align Left", "left"),
            ("align_hcenter", "Align Center H", "hcenter"),
            ("align_right", "Align Right", "right"),
            ("align_top", "Align Top", "top"),
            ("align_vcenter", "Align Center V", "vcenter"),
            ("align_bottom", "Align Bottom", "bottom"),
        ):
            align_row.addWidget(tool_button(ic, tip, lambda m=mode: self._align(m), size=14))
        align_row.addWidget(tool_button("distribute_h", "Distribute Horizontally", lambda: self._distribute("h"), size=14))
        align_row.addWidget(tool_button("distribute_v", "Distribute Vertically", lambda: self._distribute("v"), size=14))
        align_row.addStretch(1)
        self.sec_multi.addLayout(align_row)

        m_ops = QHBoxLayout()
        m_ops.setSpacing(2)
        m_ops.addWidget(tool_button("flip_h", "Flip Horizontal", lambda: self._mirror(True), size=14))
        m_ops.addWidget(tool_button("flip_v", "Flip Vertical", lambda: self._mirror(False), size=14))
        m_ops.addWidget(tool_button("rotate_cw", "Rotate 90° CW", lambda: self._rotate(90), size=14))
        m_ops.addWidget(tool_button("duplicate", "Duplicate", self._duplicate_shapes, size=14))
        m_ops.addStretch(1)
        m_ops.addWidget(button("Group", "group", self._group_shapes))
        self.sec_multi.addLayout(m_ops)

        bool_grid = QGridLayout()
        bool_grid.setSpacing(4)
        for idx, (lbl, op) in enumerate((("Union", "union"), ("Subtract", "subtract"), ("Intersect", "intersect"), ("XOR", "xor"))):
            bool_grid.addWidget(button(lbl, on_click=lambda o=op: self._boolean(o)), idx // 2, idx % 2)
        self.sec_multi.addLayout(bool_grid)

        # Collapsible Advanced Path & Alignment (for single selection — progressive disclosure!)
        self.sec_vec_more = self.section("Align & Path Options", False)
        sa_row = QHBoxLayout()
        sa_row.setSpacing(2)
        for ic, tip, mode in (
            ("align_left", "Align Left", "left"),
            ("align_hcenter", "Align Center H", "hcenter"),
            ("align_right", "Align Right", "right"),
            ("align_top", "Align Top", "top"),
            ("align_vcenter", "Align Center V", "vcenter"),
            ("align_bottom", "Align Bottom", "bottom"),
        ):
            sa_row.addWidget(tool_button(ic, tip, lambda m=mode: self._align(m), size=15))
        sa_row.addStretch(1)
        self.sec_vec_more.addLayout(sa_row)
        self.sec_vec_more.addWidget(button("Simplify Path", "path_cleanup", self._simplify_selected))

        # ==================================================================
        # 7. Contextual Image / Raster Layer Properties
        # ==================================================================
        self.sec_raster = self.section("Image Layer", True)
        self.lbl_raster_name = QLabel("")
        self.lbl_raster_name.setObjectName("SubHeading")
        self.lbl_raster_meta = QLabel("")
        self.lbl_raster_meta.setObjectName("NumericValue")
        self.sec_raster.addWidget(self.lbl_raster_name)
        self.sec_raster.addWidget(self.lbl_raster_meta)

        # Position controls (shown when Move Layer is active or raster layer offset)
        self._pos_host = QWidget()
        pl = QHBoxLayout(self._pos_host)
        pl.setContentsMargins(0, 2, 0, 2)
        pl.setSpacing(6)
        self.sp_lyr_x = QSpinBox()
        self.sp_lyr_x.setRange(-16384, 16384)
        self.sp_lyr_x.setKeyboardTracking(False)
        self.sp_lyr_x.valueChanged.connect(self._on_layer_pos_changed)
        self.sp_lyr_y = QSpinBox()
        self.sp_lyr_y.setRange(-16384, 16384)
        self.sp_lyr_y.setKeyboardTracking(False)
        self.sp_lyr_y.valueChanged.connect(self._on_layer_pos_changed)
        pl.addWidget(QLabel("X"))
        pl.addWidget(self.sp_lyr_x, 1)
        pl.addWidget(QLabel("Y"))
        pl.addWidget(self.sp_lyr_y, 1)
        self.sec_raster.addWidget(self._pos_host)

        img_grid = QGridLayout()
        img_grid.setSpacing(5)
        img_grid.addWidget(button("Remove BG", "ws_cutout", lambda: self.actionRequested.emit("open_cutout")), 0, 0)
        img_grid.addWidget(button("Adjust", "adjust", lambda: self.actionRequested.emit("open_adjust")), 0, 1)
        img_grid.addWidget(button("Trace", "ws_trace", lambda: self.actionRequested.emit("open_trace")), 1, 0)
        img_grid.addWidget(button("Enhance", "ws_enhance", lambda: self.actionRequested.emit("open_enhance")), 1, 1)
        self.sec_raster.addLayout(img_grid)

        self.sec_raster_more = self.section("Transform Image", False)
        r_ops = QGridLayout()
        r_ops.setSpacing(5)
        r_ops.addWidget(button("Crop", "crop", lambda: self.actionRequested.emit("select_crop")), 0, 0)
        r_ops.addWidget(button("Resize...", "resize", lambda: self.actionRequested.emit("resize_image")), 0, 1)
        r_ops.addWidget(button("Rotate 90°", "rotate_cw", lambda: self.actionRequested.emit("rotate_raster_cw")), 1, 0)
        r_ops.addWidget(button("Flip H", "flip_h", lambda: self.actionRequested.emit("flip_raster_h")), 1, 1)
        r_ops.addWidget(button("Auto-Trim", "crop", lambda: self.actionRequested.emit("auto_trim")), 2, 0, 1, 2)
        self.sec_raster_more.addLayout(r_ops)

        # ==================================================================
        # 8. Document / Layer Fallback Overview
        # ==================================================================
        self.sec_doc = self.section("Document", True)
        self.lbl_doc_name = QLabel("No document open")
        self.lbl_doc_name.setObjectName("SubHeading")
        self.lbl_doc = QLabel("Open or create a canvas to begin.")
        self.lbl_doc.setObjectName("NumericValue")
        self.lbl_doc.setWordWrap(True)
        self.sec_doc.addWidget(self.lbl_doc_name)
        self.sec_doc.addWidget(self.lbl_doc)
        self._doc_quick_box = QWidget()
        dq = QGridLayout(self._doc_quick_box)
        dq.setContentsMargins(0, 4, 0, 0)
        dq.setSpacing(5)
        dq.addWidget(button("Add Shape", "rect", lambda: self.actionRequested.emit("select_rect_tool")), 0, 0)
        dq.addWidget(button("Trace", "ws_trace", lambda: self.actionRequested.emit("open_trace")), 0, 1)
        dq.addWidget(button("Laser Prep", "ws_laser", lambda: self.actionRequested.emit("open_laser")), 1, 0, 1, 2)
        self.sec_doc.addWidget(self._doc_quick_box)

        self.canvas.selectionShapesChanged.connect(self.refresh)
        self.refresh()

    @staticmethod
    def _labeled_host(label: str, widget: QWidget) -> QWidget:
        host = QWidget()
        lay = QHBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lbl = QLabel(label)
        lbl.setFixedWidth(86)
        lbl.setObjectName("FormLabel")
        lay.addWidget(lbl)
        lay.addWidget(widget, 1)
        return host

    def set_controller(self, ctrl: DocumentController | None) -> None:
        if self.ctrl is not None:
            for sig in (self.ctrl.changed, self.ctrl.activeLayerChanged, self.ctrl.selectionChanged):
                try:
                    sig.disconnect(self.refresh)
                except TypeError:
                    pass
        self.ctrl = ctrl
        if ctrl is not None:
            ctrl.changed.connect(self.refresh)
            ctrl.activeLayerChanged.connect(self.refresh)
            ctrl.selectionChanged.connect(self.refresh)
        self.refresh()

    def set_active_tool(self, tool: CanvasTool | None) -> None:
        if self._tool is not None:
            try:
                self._tool.optionsChanged.disconnect(self.refresh)
            except TypeError:
                pass
        self._tool = tool
        if tool is not None:
            tool.optionsChanged.connect(self.refresh)
        self.refresh()

    def apply_search_filter(self, query: str) -> None:
        super().apply_search_filter(query)
        if not query.strip():
            self.refresh()

    def _editable_selected(self) -> list:
        if not self.ctrl:
            return []
        want = set(self.canvas.selected_shape_ids)
        if not want:
            return []
        out = []
        for lyr in self.ctrl.doc.all_layers():
            if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
                for s in lyr.shapes:
                    if s.id in want and not s.locked:
                        out.append(s)
        return out

    def _hide_all_sections(self) -> None:
        for sec in (
            self.sec_brush,
            self.sec_sel_tool,
            self.sec_sel_refine,
            self.sec_crop,
            self.sec_node,
            self.sec_create,
            self.sec_vec,
            self.sec_text,
            self.sec_arrange,
            self.sec_multi,
            self.sec_vec_more,
            self.sec_raster,
            self.sec_raster_more,
            self.sec_doc,
        ):
            sec.setVisible(False)

    def refresh(self, *_args) -> None:
        self._syncing = True
        self._hide_all_sections()

        if not self.ctrl:
            self.sec_doc.setVisible(True)
            self.lbl_doc_name.setText("No document open")
            self.lbl_doc.setText("Open or create a canvas to inspect properties.")
            self._doc_quick_box.setVisible(False)
            self._syncing = False
            return

        doc = self.ctrl.doc
        lyr = doc.active_layer
        tool = self._tool
        tid = tool.id if tool else "vec_select"
        shapes = self.canvas.selected_shapes()
        has_raster_sel = doc.selection is not None

        # --- Context 1: Brush, Eraser, or Retouch tool active ---
        if tid in _BRUSH_LIKE_TOOL_IDS and tool is not None:
            has_color = tid in ("brush", "pencil", "airbrush")
            self.sec_brush.header.setText(tool.name.upper())
            self.sec_brush.setVisible(True)
            self.sl_brush_size.setValue(getattr(tool, "size", 24))
            has_opacity = hasattr(tool, "opacity")
            self.sl_brush_opacity.setVisible(has_opacity)
            if has_opacity:
                self.sl_brush_opacity.setValue(getattr(tool, "opacity", 100))
            self._brush_color_row.setVisible(has_color)
            if has_color:
                self.btn_brush_color.setColor(getattr(tool, "color", "#000000"))
            self._syncing = False
            return

        # --- Context 2: Selection Tool active (or active raster selection with no vector shapes) ---
        if tid in _SELECTION_TOOL_IDS or (has_raster_sel and not shapes and tid not in ("crop", "vec_node") and tid not in _VEC_CREATE_TOOL_IDS):
            self.sec_sel_tool.setVisible(True)
            in_sel_tool = tid in _SELECTION_TOOL_IDS and tool is not None
            self._sel_mode_host.setVisible(in_sel_tool and tid != "select_brush")
            self.sl_sel_feather.setVisible(in_sel_tool and tid != "select_brush")
            self.sl_wand_tol.setVisible(tid in ("select_wand", "select_color"))
            self.chk_wand_contig.setVisible(tid == "select_wand")
            self.sl_sel_brush.setVisible(tid == "select_brush")
            if in_sel_tool:
                mode_idx = self.cmb_sel_mode.findData(getattr(tool, "sel_mode", "replace"))
                if mode_idx >= 0:
                    self.cmb_sel_mode.setCurrentIndex(mode_idx)
                self.sl_sel_feather.setValue(getattr(tool, "feather", 0))
                if tid == "select_wand":
                    self.sl_wand_tol.setValue(getattr(tool, "tolerance", 30))
                    self.chk_wand_contig.setChecked(bool(getattr(tool, "contiguous", True)))
                elif tid == "select_brush":
                    self.sl_sel_brush.setValue(getattr(tool, "size", 32))
            self._sel_active_box.setVisible(has_raster_sel)
            self.sec_sel_refine.setVisible(has_raster_sel)
            self.btn_sel_subject.setVisible(not has_raster_sel and doc.active_raster() is not None)
            self._syncing = False
            return

        # --- Context 3: Crop Tool active ---
        if tid == "crop":
            self.sec_crop.setVisible(True)
            self._syncing = False
            return

        # --- Context 4: Direct Node Edit Tool active ---
        if tid == "vec_node":
            self.sec_node.setVisible(True)
            if shapes:
                self._populate_selected_shapes(shapes, show_arrange=False)
            self._syncing = False
            return

        # --- Context 5: Vector Creation Tool active (Pen, Shapes, Line, Freehand, Text) ---
        if tid in _VEC_CREATE_TOOL_IDS and tool is not None:
            self.sec_create.header.setText(f"{tool.name.upper()} STYLE")
            self.sec_create.setVisible(True)
            self.create_fill_btn.setColor(getattr(tool, "fill_color", None))
            self.create_stroke_btn.setColor(getattr(tool, "stroke_color", None))
            self.sp_create_sw.setValue(float(getattr(tool, "stroke_width", 2.0)))
            self._row_rect_radius.setVisible(tid == "vec_rect")
            self._row_poly_sides.setVisible(tid == "vec_polygon")
            self._row_star_pts.setVisible(tid == "vec_star")
            self._row_text_sz.setVisible(tid == "vec_text")
            self._pen_hint.setVisible(tid == "vec_pen")
            if tid == "vec_rect":
                self.sp_rect_radius.setValue(float(getattr(tool, "corner_radius", 0.0)))
            elif tid == "vec_polygon":
                self.sp_poly_sides.setValue(int(getattr(tool, "sides", 6)))
            elif tid == "vec_star":
                self.sp_star_pts.setValue(int(getattr(tool, "points_count", 5)))
            elif tid == "vec_text":
                self.sp_text_create_sz.setValue(float(getattr(tool, "font_size", 48.0)))
            if shapes:
                self._populate_selected_shapes(shapes, show_arrange=False)
            self._syncing = False
            return

        # --- Context 6: Vector Object(s) Selected ---
        if shapes:
            self._populate_selected_shapes(shapes, show_arrange=True)
            self._syncing = False
            return

        # --- Context 7: Active Raster Image Layer ---
        if isinstance(lyr, RasterLayer):
            self.sec_raster.setVisible(True)
            self.sec_raster_more.setVisible(True)
            self.lbl_raster_name.setText(lyr.name)
            self.lbl_raster_meta.setText(f"{lyr.width} × {lyr.height} px  ·  {int(round(lyr.opacity * 100))}% opacity")
            show_pos = tid == "move_layer" or lyr.x != 0 or lyr.y != 0
            self._pos_host.setVisible(show_pos)
            self.sp_lyr_x.setValue(lyr.x)
            self.sp_lyr_y.setValue(lyr.y)
            self._syncing = False
            return

        # --- Context 8: Document / Vector Layer Overview ---
        self.sec_doc.setVisible(True)
        self._doc_quick_box.setVisible(True)
        self.lbl_doc_name.setText(doc.name)
        if isinstance(lyr, VectorLayer):
            n = len(lyr.shapes)
            self.lbl_doc.setText(f"{doc.width} × {doc.height} px  ·  {int(doc.dpi)} DPI\n{lyr.name} ({n} object{'s' if n != 1 else ''})")
        else:
            lyr_info = lyr.name if lyr else "None"
            self.lbl_doc.setText(f"{doc.width} × {doc.height} px  ·  {int(doc.dpi)} DPI\nLayer: {lyr_info}")
        self._syncing = False

    def _populate_selected_shapes(self, shapes: list, show_arrange: bool = True) -> None:
        s = shapes[0]
        count = len(shapes)
        self.sec_vec.header.setText(f"{count} OBJECTS" if count > 1 else s.display_name().upper())
        self.sec_vec.setVisible(True)
        self.fill_btn.setColor(s.style.fill if isinstance(s.style.fill, str) else None)
        has_stroke = isinstance(s.style.stroke, str)
        self.stroke_btn.setColor(s.style.stroke if has_stroke else None)
        self._row_stroke_w.setVisible(has_stroke)
        self.sp_stroke_w.setValue(s.style.stroke_width)
        self.sl_opacity.setValue(s.style.opacity * 100.0)

        is_text = count == 1 and isinstance(s, TextShape)
        self.sec_text.setVisible(is_text)
        if is_text:
            self.ed_text.setText(s.text)
            self.font_combo.setCurrentFont(QFont(s.font_family))
            self.sp_font_size.setValue(s.font_size)
            self.chk_bold.setChecked(s.bold)
            self.chk_italic.setChecked(s.italic)

        if show_arrange:
            if count >= 2:
                self.sec_multi.setVisible(True)
                self.sec_arrange.setVisible(False)
                self.sec_vec_more.setVisible(False)
            else:
                self.sec_multi.setVisible(False)
                self.sec_arrange.setVisible(True)
                self.btn_ungroup.setVisible(isinstance(s, GroupShape))
                self.sec_vec_more.setVisible(True)

    # ------------------------------------------------------------------
    # Tool Parameter Callbacks
    # ------------------------------------------------------------------
    def _on_brush_size(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "size"):
            self._tool.size = int(round(val))
            self.canvas.update()

    def _on_brush_opacity(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "opacity"):
            self._tool.opacity = int(round(val))

    def _on_brush_color(self, color: str | None) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "color"):
            self._tool.color = color or "#000000"

    def _on_sel_mode(self, mode: str) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "sel_mode"):
            self._tool.sel_mode = mode

    def _on_sel_feather(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "feather"):
            self._tool.feather = int(round(val))

    def _on_wand_tol(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "tolerance"):
            self._tool.tolerance = int(round(val))

    def _on_wand_contig(self, on: bool) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "contiguous"):
            self._tool.contiguous = on

    def _on_sel_brush_size(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "size"):
            self._tool.size = int(round(val))
            self.canvas.update()

    def _apply_crop(self) -> None:
        if self._tool and hasattr(self._tool, "apply_crop"):
            self._tool.apply_crop()

    def _cancel_crop(self) -> None:
        if self._tool and hasattr(self._tool, "_rect"):
            self._tool._rect = None
            self.canvas.update()

    def _node_convert(self, kind: str) -> None:
        if self._tool and hasattr(self._tool, "_convert_active"):
            self._tool._convert_active(kind)

    def _node_split(self) -> None:
        if self._tool and hasattr(self._tool, "_split_active"):
            self._tool._split_active()

    def _on_create_fill(self, color: str | None) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "fill_color"):
            self._tool.fill_color = color

    def _on_create_stroke(self, color: str | None) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "stroke_color"):
            self._tool.stroke_color = color

    def _on_create_sw(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "stroke_width"):
            self._tool.stroke_width = float(val)

    def _on_rect_radius(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "corner_radius"):
            self._tool.corner_radius = float(val)

    def _on_poly_sides(self, val: int) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "sides"):
            self._tool.sides = int(val)

    def _on_star_pts(self, val: int) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "points_count"):
            self._tool.points_count = int(val)

    def _on_text_create_sz(self, val: float) -> None:
        if not self._syncing and self._tool and hasattr(self._tool, "font_size"):
            self._tool.font_size = float(val)

    def _on_layer_pos_changed(self, *_args) -> None:
        if self._syncing or not self.ctrl:
            return
        lyr = self.ctrl.doc.active_raster()
        if not lyr or self.ctrl.doc.is_effectively_locked(lyr):
            return
        nx, ny = self.sp_lyr_x.value(), self.sp_lyr_y.value()
        if (lyr.x, lyr.y) == (nx, ny):
            return
        with self.ctrl.edit("Move Layer", structure=False):
            lyr.x, lyr.y = nx, ny

    # ------------------------------------------------------------------
    # Vector Shape Property Callbacks
    # ------------------------------------------------------------------
    def _on_fill_changed(self, color: str | None) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = self._editable_selected()
        if not shapes:
            return
        with self.ctrl.edit("Change Fill", structure=False):
            for s in shapes:
                s.style.fill = color

    def _on_stroke_changed(self, color: str | None) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = self._editable_selected()
        if not shapes:
            return
        with self.ctrl.edit("Change Stroke", structure=False):
            for s in shapes:
                s.style.stroke = color
                if color and s.style.stroke_width <= 0:
                    s.style.stroke_width = 2.0

    def _apply_gradient(self) -> None:
        if not self.ctrl:
            return
        shapes = self._editable_selected()
        if not shapes:
            return
        with self.ctrl.edit("Apply Gradient Fill", structure=False):
            for s in shapes:
                c1 = s.style.fill if isinstance(s.style.fill, str) else "#3b82f6"
                s.style.fill = Gradient(kind="linear", stops=[GradientStop(0.0, c1), GradientStop(1.0, "#1e293b")])

    def _on_stroke_w_changed(self, w: float) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = self._editable_selected()
        if not shapes:
            return
        with self.ctrl.edit("Change Stroke Width", structure=False):
            for s in shapes:
                s.style.stroke_width = w

    def _on_opacity_changed(self, val: float) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = self._editable_selected()
        if not shapes:
            return
        with self.ctrl.edit("Change Shape Opacity", structure=False):
            for s in shapes:
                s.style.opacity = val / 100.0

    def _on_text_str_changed(self) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self._editable_selected() if isinstance(s, TextShape)]
        if not shapes:
            return
        txt = self.ed_text.text()
        if all(s.text == txt for s in shapes):
            return
        with self.ctrl.edit("Edit Text", structure=False):
            for s in shapes:
                s.text = txt

    def _on_font_family_changed(self, font: QFont) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self._editable_selected() if isinstance(s, TextShape)]
        if not shapes:
            return
        fam = font.family()
        with self.ctrl.edit("Change Font", structure=False):
            for s in shapes:
                s.font_family = fam

    def _on_font_size_changed(self, sz: float) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self._editable_selected() if isinstance(s, TextShape)]
        if not shapes:
            return
        with self.ctrl.edit("Change Font Size", structure=False):
            for s in shapes:
                s.font_size = sz

    def _on_bold_toggled(self, on: bool) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self._editable_selected() if isinstance(s, TextShape)]
        if not shapes:
            return
        with self.ctrl.edit("Toggle Bold", structure=False):
            for s in shapes:
                s.bold = on

    def _on_italic_toggled(self, on: bool) -> None:
        if self._syncing or not self.ctrl:
            return
        shapes = [s for s in self._editable_selected() if isinstance(s, TextShape)]
        if not shapes:
            return
        with self.ctrl.edit("Toggle Italic", structure=False):
            for s in shapes:
                s.italic = on

    def _align(self, mode: str) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or not shapes:
            return
        from PyQt6.QtCore import QRectF
        from lasercraft.vector.ops import align_shapes

        ref = QRectF(0, 0, self.ctrl.doc.width, self.ctrl.doc.height) if len(shapes) == 1 else None
        with self.ctrl.edit(f"Align {mode}", structure=False):
            align_shapes(shapes, mode, ref)

    def _distribute(self, axis: str) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or len(shapes) < 3:
            return
        from lasercraft.vector.ops import distribute_shapes

        with self.ctrl.edit("Distribute Objects", structure=False):
            distribute_shapes(shapes, axis)

    def _mirror(self, horiz: bool) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import mirror_shapes

        with self.ctrl.edit("Mirror Objects", structure=False):
            mirror_shapes(shapes, horiz)

    def _rotate(self, deg: float) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import rotate_shapes

        with self.ctrl.edit(f"Rotate {deg}°", structure=False):
            rotate_shapes(shapes, deg)

    def _duplicate_shapes(self) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.model import translate_shape

        new_ids = []
        with self.ctrl.edit("Duplicate Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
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
        shapes = self._editable_selected()
        if not self.ctrl or len(shapes) < 2:
            return
        want = {s.id for s in shapes}
        grp_id: str | None = None
        with self.ctrl.edit("Group Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
                    picked = [s for s in lyr.shapes if s.id in want]
                    if len(picked) >= 2:
                        grp = GroupShape(children=picked, name="Group")
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
                        lyr.shapes.append(grp)
                        grp_id = grp.id
                        break
        if grp_id:
            self.canvas.set_selected_shapes([grp_id])

    def _ungroup_shapes(self) -> None:
        shapes = [s for s in self._editable_selected() if isinstance(s, GroupShape)]
        if not self.ctrl or not shapes:
            return
        new_ids = []
        with self.ctrl.edit("Ungroup Shapes"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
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
        shapes = self._editable_selected()
        if not self.ctrl or len(shapes) < 2:
            return
        from lasercraft.vector.ops import boolean_op

        res = boolean_op(shapes, op)
        if not res:
            return
        want = {s.id for s in shapes}
        placed = False
        with self.ctrl.edit(f"Boolean {op.title()}"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
                    if any(s.id in want for s in lyr.shapes):
                        lyr.shapes = [s for s in lyr.shapes if s.id not in want]
                        if not placed:
                            lyr.shapes.append(res)
                            placed = True
        if placed:
            self.canvas.set_selected_shapes([res.id])

    def _simplify_selected(self) -> None:
        shapes = self._editable_selected()
        if not self.ctrl or not shapes:
            return
        from lasercraft.vector.ops import simplify_path

        want = {s.id for s in shapes}
        new_ids: list[str] = []
        with self.ctrl.edit("Simplify Paths"):
            for lyr in self.ctrl.doc.all_layers():
                if isinstance(lyr, VectorLayer) and not self.ctrl.doc.is_effectively_locked(lyr):
                    updated = []
                    for s in lyr.shapes:
                        if s.id in want:
                            simp = simplify_path(s.to_path_shape(), 1.2)
                            simp.id = s.id
                            updated.append(simp)
                            new_ids.append(simp.id)
                        else:
                            updated.append(s)
                    lyr.shapes = updated
        self.canvas.set_selected_shapes(new_ids)
