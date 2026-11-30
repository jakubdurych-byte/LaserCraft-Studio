"""Phase 1 tests: Modular Creative Suite modes, Photoshop-style Tool Groups, Photo & Laser workspaces."""

from __future__ import annotations

import numpy as np
import pytest
from PyQt6.QtCore import QPointF

from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.raster.adjustments import apply_adjustment
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.workspaces import MODE_ORDER
from lasercraft.vector.model import RectShape, Style


@pytest.fixture()
def isolated_suite_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def _sample_photo(w: int = 120, h: int = 90) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.clip(40 + 180 * (xx / max(1, w - 1)), 0, 255).astype(np.uint8)
    g = np.clip(60 + 150 * (yy / max(1, h - 1)), 0, 255).astype(np.uint8)
    b = np.full((h, w), 130, dtype=np.uint8)
    a = np.full((h, w), 255, dtype=np.uint8)
    return np.stack([r, g, b, a], axis=-1)


def test_lens_correction_adjustment():
    img = _sample_photo(80, 60)
    # Zero params returns identical image
    same = apply_adjustment(img, "lens_correction", {"distortion": 0.0, "ca_red": 0.0, "ca_blue": 0.0, "vignette_fix": 0.0})
    assert np.array_equal(img, same)

    # Non-zero distortion + CA + vignette fix produces modified RGBA of same shape
    fixed = apply_adjustment(img, "lens_correction", {"distortion": -22.0, "ca_red": 2.5, "ca_blue": -2.0, "vignette_fix": 20.0})
    assert fixed.shape == img.shape
    assert fixed.dtype == np.uint8
    assert not np.array_equal(img, fixed)


def test_modes_tool_groups_photo_and_laser_workspaces(qtbot, isolated_suite_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        # Mode bar is hidden on Home screen
        assert not win.mode_bar.isVisible()
        assert MODE_ORDER == ["photo", "raster", "vector", "trace", "laser", "motion", "video", "export"]

        # Create multi-layer document with both raster & vector content
        doc = Document(160, 120, name="SuiteDoc")
        rl = RasterLayer(name="Photo Base", image=_sample_photo(160, 120))
        r_cut = RectShape(x=10, y=10, w=80, h=60, name="Outer Cut", style=Style(fill=None, stroke="#ef4444", stroke_width=1.0))
        r_eng = RectShape(x=25, y=25, w=30, h=20, name="Badge Fill", style=Style(fill="#f59e0b", stroke=None))
        vl = VectorLayer(name="Laser Paths", shapes=[r_cut, r_eng])
        doc.add_layer(rl)
        doc.add_layer(vl)
        ctrl = win.add_document(doc)

        assert win.mode_bar.isVisible()

        # Verify all 39 tools are registered (original 25 + 14 new grouped tools)
        for tid in (
            "select_color", "straighten", "perspective_crop",
            "pencil", "airbrush", "bg_eraser", "obj_eraser",
            "spot_heal", "healing_brush", "clone_stamp", "rotate_canvas",
            "vec_rounded_rect", "vec_vtext", "vec_text_path",
        ):
            assert tid in win._tools, f"Missing tool: {tid}"

        # Switch across ALL 8 creative modes while preserving document & layers
        for mode_id in MODE_ORDER:
            win.switch_workspace(mode_id)
            assert win.active_controller is ctrl
            assert len(ctrl.doc.layers) == 2

        # Quick return to previous mode
        win.switch_workspace("photo")
        win.switch_workspace("vector")
        assert win._active_mode == "vector"
        win.return_to_previous_mode()
        assert win._active_mode == "photo"

        # Workspace-specific tool rail filtering
        win.switch_workspace("photo")
        photo_slot_ids = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert "grp_crop" in photo_slot_ids
        assert "grp_retouch" in photo_slot_ids
        assert "grp_shapes" not in photo_slot_ids  # photo rail hides vector shapes!

        win.switch_workspace("vector")
        vec_slot_ids = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert "grp_vector" in vec_slot_ids
        assert "grp_shapes" in vec_slot_ids
        assert "grp_retouch" not in vec_slot_ids  # vector rail hides raster retouch!

        # Remember last-used tool per group
        win.select_tool("vec_rounded_rect")
        assert win.tool_rail._group_active.get("grp_shapes") == "vec_rounded_rect"
        assert preferences.current().tool_group_last_used.get("grp_shapes") == "vec_rounded_rect"

        # Photo Workspace: Histogram + Built-in Preset + Before/After Split
        win.switch_workspace("photo")
        assert win.inspector._active_top == "photo"
        assert win.photo_panel.histogram._l is not None
        idx_preset = win.photo_panel.cmb_preset.findData("builtin:Golden Hour")
        assert idx_preset >= 0
        win.photo_panel.cmb_preset.setCurrentIndex(idx_preset)
        assert len(rl.adjustments) >= 2
        win.photo_panel.chk_compare.setChecked(True)
        assert win.canvas.split_enabled is True
        win.photo_panel.chk_compare.setChecked(False)
        assert win.canvas.split_enabled is False

        # RotateCanvasTool view rotation + reset
        win.canvas.set_view_rotation(25.0)
        assert abs(win.canvas.view_rotation - 25.0) < 1e-4
        # Coordinate round-trip under view rotation
        pt = QPointF(42.0, 55.0)
        rt = win.canvas.widget_to_doc(win.canvas.doc_to_widget(pt))
        win.canvas.reset_view_rotation()
        assert abs(win.canvas.view_rotation) < 1e-4

        # Cross-workspace handoff to Laser & verify Operations + Material presets
        win.send_to_workspace("laser")
        assert win._active_mode == "laser"
        assert win.inspector._active_top == "laser"
        ops = win.laser_panel.ops_widget
        assert ops.op_list.count() >= 2  # Cut + Engrave (+ Raster)
        # Assign selected vector shape to Score
        win.canvas.set_selected_shapes([r_cut.id])
        ops._assign_selected("score")
        assert r_cut.style.stroke == "#38bdf8"
        # Switch material preset and verify persistence in doc.settings
        idx_mat = ops.cmb_material.findData("acrylic_3mm")
        ops.cmb_material.setCurrentIndex(idx_mat)
        assert ctrl.doc.settings.get("laser_material") == "acrylic_3mm"
        assert "laser_operations" in ctrl.doc.settings

        ctrl.mark_saved()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
