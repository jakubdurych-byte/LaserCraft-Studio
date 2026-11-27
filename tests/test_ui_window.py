"""Headless PyQt6 integration tests for LaserCraftWindow."""

from __future__ import annotations

import numpy as np

from lasercraft.core.document import Document, VectorLayer
from lasercraft.io.formats import ExportOptions, export_image
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.vector.model import RectShape, Style


def test_main_window_workspaces_tools_and_docs(qtbot, tmp_path):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()

    # Open a real PNG file
    img = np.full((64, 64, 4), [100, 150, 200, 255], dtype=np.uint8)
    png_path = str(tmp_path / "test.png")
    export_image(img, png_path, ExportOptions(format="PNG"))
    win.open_path(png_path)
    assert win.active_controller is not None
    assert win.doc_tabs.count() == 1

    # Switch through every workspace
    for ws in ("design", "cutout", "enhance", "laser", "batch", "design"):
        win.switch_workspace(ws)

    # Activate every registered tool
    for tid in list(win._tools.keys()):
        win.select_tool(tid)

    # Add a vector layer & test laser validation UI
    with win.active_controller.edit("Add Rect"):
        vl = VectorLayer(name="Cut", shapes=[RectShape(x=5, y=5, w=30, h=30, style=Style(fill=None, stroke="#ff0000", stroke_width=1.0))])
        win.active_controller.doc.add_layer(vl)
    win.laser_panel._run_validate()
    assert "Paths:" in win.laser_panel.lbl_summary.text()

    # Save & reopen native .lcproj
    proj_path = str(tmp_path / "out.lcproj")
    win.active_controller.doc.project_path = proj_path
    win.save_current_project()
    win.open_path(proj_path)
    assert win.doc_tabs.count() == 2

    # Switch theme dark <-> light
    win.apply_theme("daylight", 12)
    win.apply_theme("graphite", 12)
    win.close()
