"""Tests for the Minimalist Workflow & UI Simplification redesign:
- Contextual Properties adaptation across all tool/selection/layer modes
- Progressive disclosure defaults across Cutout, Trace, Laser, Adjustments, Enhance & Export
- 5 Workspace Presets (Minimal, Standard, Advanced, Vector, Laser) + custom layout persistence
- Contextual top bar, save status indicator & CleanSpin numeric readout fix
"""

from __future__ import annotations

import numpy as np
import pytest

from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.ui import preferences, theme
from lasercraft.ui.dialogs import ExportDialog
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.vector.model import RectShape, Style, TextShape


@pytest.fixture()
def isolated_ui_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def _sample_rgba(w: int = 80, h: int = 60) -> np.ndarray:
    arr = np.full((h, w, 4), (100, 140, 200, 255), dtype=np.uint8)
    arr[15:45, 20:60] = (230, 120, 40, 255)
    return arr


def test_contextual_properties_for_every_tool_and_selection(qtbot, isolated_ui_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        # On Home screen, editor-only top-bar controls are hidden
        assert not win.btn_export.isVisible()
        assert not win.btn_undo.isVisible()
        assert not win.btn_layout.isVisible()

        doc = Document(200, 160, name="ContextDoc")
        rl = RasterLayer(name="Photo", image=_sample_rgba(200, 160))
        r1 = RectShape(x=10, y=10, w=40, h=40, style=Style(fill="#ff0000", stroke="#000000", stroke_width=2.0))
        r2 = RectShape(x=80, y=10, w=40, h=40, style=Style(fill="#00ff00", stroke=None))
        t1 = TextShape(x=20, y=100, text="Hello", font_size=28, style=Style(fill="#ffffff", stroke=None))
        vl = VectorLayer(name="Vectors", shapes=[r1, r2, t1])
        doc.add_layer(rl)
        doc.add_layer(vl)
        ctrl = win.add_document(doc)

        # In Editor, essential top-bar controls and Save status appear
        assert win.btn_export.isVisible()
        assert win.btn_undo.isVisible()
        assert win.btn_layout.isVisible()
        assert win.lbl_save_status.text() == "Saved"

        pp = win.properties_panel

        # 1. Brush tool shows brush settings (with Color) and hides unrelated vector sections
        win.select_tool("brush")
        assert pp.sec_brush.isVisible()
        assert pp._brush_color_row.isVisible()
        assert not pp.sec_vec.isVisible()
        assert not pp.sec_raster.isVisible()
        # CleanSpin readout must have readable width (no Qt6 1px collapse!)
        assert pp.sl_brush_size.spin.lineEdit().width() >= 30

        # 2. Eraser hides Color picker
        win.select_tool("eraser")
        assert pp.sec_brush.isVisible()
        assert not pp._brush_color_row.isVisible()

        # 3. Magic Wand selection tool shows Tolerance & Contiguous, hides Selection Brush size
        win.select_tool("select_wand")
        assert pp.sec_sel_tool.isVisible()
        assert pp.sl_wand_tol.isVisible()
        assert pp.chk_wand_contig.isVisible()
        assert not pp.sl_sel_brush.isVisible()

        # 4. Selection Brush shows Brush Size, hides Magic Wand Tolerance
        win.select_tool("select_brush")
        assert pp.sec_sel_tool.isVisible()
        assert pp.sl_sel_brush.isVisible()
        assert not pp.sl_wand_tol.isVisible()

        # 5. Crop tool shows Crop workflow
        win.select_tool("crop")
        assert pp.sec_crop.isVisible()
        assert not pp.sec_brush.isVisible()

        # 6. Vector Pen & Node Edit show contextual vector controls
        win.select_tool("vec_pen")
        assert pp.sec_create.isVisible()
        assert pp._pen_hint.isVisible()
        win.select_tool("vec_node")
        assert pp.sec_node.isVisible()

        # 7. Trace tool from toolbar switches directly to Trace panel
        win.select_tool("trace_tool")
        assert win.inspector._active_top == "trace"

        # 8. Single vector shape selection vs Multi-Selection vs TextShape
        win.select_tool("vec_select")
        win.canvas.set_selected_shapes([r1.id])
        assert pp.sec_vec.isVisible()
        assert pp._row_stroke_w.isVisible()
        assert pp.sec_arrange.isVisible()
        assert not pp.sec_multi.isVisible()
        assert not pp.sec_text.isVisible()

        # Multi-selection (2 shapes): shows Arrange & Combine (Align/Group/Booleans), hides duplicate Transform
        win.canvas.set_selected_shapes([r1.id, r2.id])
        assert pp.sec_multi.isVisible()
        assert not pp.sec_arrange.isVisible()

        # TextShape with no stroke: shows Typography, hides Stroke Width
        win.canvas.set_selected_shapes([t1.id])
        assert pp.sec_text.isVisible()
        assert not pp._row_stroke_w.isVisible()

        # 9. Active RasterLayer with no vector selection shows Image Layer properties
        win.canvas.set_selected_shapes([])
        ctrl.set_active(rl.id)
        assert pp.sec_raster.isVisible()
        assert not pp.sec_vec.isVisible()

        # Dirty state updates Save status label
        with ctrl.edit("Touch"):
            doc.name = "ModifiedDoc"
        assert win.lbl_save_status.text() == "Unsaved"
        ctrl.mark_saved()
        assert win.lbl_save_status.text() == "Saved"
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_progressive_disclosure_and_workspace_presets(qtbot, isolated_ui_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        doc = Document.from_image(_sample_rgba(120, 80), name="PDTest")
        ctrl = win.add_document(doc)

        # Cutout panel: Basic open, Advanced/Mask/Replace Background collapsed by default
        cut_sections = {s.title: s.header.isChecked() for s in win.cutout_panel._sections}
        assert cut_sections["Background Removal"] is True
        assert cut_sections["Advanced Options"] is False
        assert cut_sections["Mask & Selection"] is False
        assert cut_sections["Replace Background"] is False

        # Trace panel: Basic open, Advanced collapsed; switching mode swaps Threshold <-> Colors
        trace_sections = {s.title: s.header.isChecked() for s in win.trace_panel._sections}
        assert trace_sections["Vector Trace"] is True
        assert trace_sections["Advanced Options"] is False
        assert not win.trace_panel.sl_thresh.isHidden()
        assert win.trace_panel.sl_colors.isHidden()
        win.trace_panel.cmb_mode.setCurrentIndex(win.trace_panel.cmb_mode.findData("multicolor"))
        assert win.trace_panel.sl_thresh.isHidden()
        assert not win.trace_panel.sl_colors.isHidden()

        # Laser panel: Basic open, Optimization Settings & Raster Engraving collapsed
        laser_sections = {s.title: s.header.isChecked() for s in win.laser_panel._sections}
        assert laser_sections["Laser Preparation"] is True
        assert laser_sections["Optimization Settings"] is False
        assert laser_sections["Raster Engraving Prep"] is False
        assert win.laser_panel.issue_list.isHidden()

        # Adjustments panel: Tone & Color open, advanced groups collapsed
        adj_sections = {s.title: s.header.isChecked() for s in win.adjustments_panel._sections}
        assert adj_sections["Tone & Color"] is True
        assert adj_sections["Fine Color & Exposure"] is False
        assert adj_sections["Shadows, Highlights & Levels"] is False
        assert adj_sections["Sharpen, Blur & Noise"] is False
        assert adj_sections["B&W & Effects"] is False

        # Enhance panel: Basic open, Fine-Tune / Quick AI Tools / Model Status collapsed
        enh_sections = {s.title: s.header.isChecked() for s in win.enhance_panel._sections}
        assert enh_sections["Upscale & Enhance"] is True
        assert enh_sections["Fine-Tune Parameters"] is False
        assert enh_sections["Quick AI Tools"] is False
        assert enh_sections["Model Status"] is False

        # Export dialog: Quality hidden for PNG, shown for JPG; Advanced Options collapsed
        edlg = ExportDialog(doc.composite(), doc.name, "/tmp", parent=win)
        qtbot.addWidget(edlg)
        edlg.show()
        assert edlg.sl_quality.isHidden()  # PNG default is lossless
        assert not edlg.sec_adv.header.isChecked()
        assert edlg._resize_box.isHidden()
        edlg.cmb_fmt.setCurrentIndex(edlg.cmb_fmt.findData("JPG"))
        assert not edlg.sl_quality.isHidden()
        edlg.chk_resize.setChecked(True)
        assert not edlg._resize_box.isHidden()
        edlg.reject()

        # All 5 Workspace Presets
        assert set(preferences.WORKSPACE_PRESETS.keys()) == {"minimal", "standard", "advanced", "vector", "laser"}

        win.apply_workspace_preset("minimal")
        assert not win.inspector.isVisible()
        assert not win.statusBar().isVisible()
        assert not win.canvas.show_rulers
        assert win.canvas.show_floating_selection_bar is True

        win.apply_workspace_preset("standard")
        assert win.inspector.isVisible()
        assert win.statusBar().isVisible()
        assert not win.canvas.show_rulers
        assert win.canvas.show_floating_selection_bar is False

        win.apply_workspace_preset("advanced")
        assert win.inspector.isVisible()
        assert win.canvas.show_rulers is True
        assert len(win.inspector._visible_panels) == 4

        win.apply_workspace_preset("vector")
        assert win.canvas.show_rulers is True
        assert "properties" in win.inspector._visible_panels
        assert "trace" in win.inspector._visible_panels

        win.apply_workspace_preset("laser")
        assert win.canvas.show_rulers is True
        assert win.inspector._active_top == "laser"

        # Save & restore custom workspace preserving inspector + ruler state
        win.apply_workspace_preset("minimal")
        win.save_custom_workspace("FocusCanvas")
        win.apply_workspace_preset("advanced")
        assert win.inspector.isVisible()
        win.apply_workspace_preset("custom:FocusCanvas")
        assert not win.inspector.isVisible()

        ctrl.mark_saved()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
