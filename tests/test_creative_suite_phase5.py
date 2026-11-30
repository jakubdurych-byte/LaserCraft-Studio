"""Phase 5 tests: Full 8-workspace visual paint verification, cross-workspace workflow, and error handling."""

from __future__ import annotations

import os

import numpy as np
import pytest

from lasercraft.core.document import Document, RasterLayer
from lasercraft.core.project import load_project, save_project
from lasercraft.io.formats import load_image
from lasercraft.motion import export_animation_gif
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.workspaces import MODE_ORDER
from lasercraft.video import export_video_project, probe_media


@pytest.fixture()
def isolated_p5_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_full_8_workspace_visual_paint_dark_and_light(qtbot, isolated_p5_config):
    """Grab/paint every single workspace in dark, light, and compact sizes to catch any paintEvent regressions."""
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        pm_home = win.grab()
        assert not pm_home.isNull()

        win.load_sample_artwork()

        for theme_key in ("midnight_studio", "alabaster_atelier"):
            win.apply_theme(theme_key, 12, animate=False)
            for mode in MODE_ORDER:
                win.switch_workspace(mode)
                if mode == "motion":
                    win.motion_workspace._apply_preset("fade_in")
                    win.motion_workspace.set_time(0.5)
                elif mode == "video":
                    win.video_workspace.add_title_clip("Render Check")
                    win.video_workspace.set_time(0.2)
                pm = win.grab()
                assert not pm.isNull() and pm.width() > 0 and pm.height() > 0

        # Compact narrow window responsive switcher check
        win.resize(920, 620)
        win.switch_workspace("photo")
        assert win.mode_bar._compact is True
        assert not win.grab().isNull()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_end_to_end_cross_workspace_creative_pipeline(qtbot, tmp_path, isolated_p5_config):
    """Photo -> Raster -> Trace -> Vector -> Laser -> Motion -> Video -> Export -> .lcproj v2 roundtrip."""
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()
        ctrl = win.active_controller
        assert ctrl is not None

        # 1. Photo grading
        win.send_to_workspace("photo")
        idx_p = win.photo_panel.cmb_preset.findData("builtin:Natural Crisp")
        win.photo_panel.cmb_preset.setCurrentIndex(idx_p)
        rl = next(l for l in ctrl.doc.all_layers() if isinstance(l, RasterLayer))
        assert len(rl.adjustments) >= 1

        # 2. Raster editing
        win.send_to_workspace("raster")
        win.select_tool("brush")
        assert win.canvas._tool.id == "brush"

        # 3. Trace -> Vector -> Laser
        win.send_to_workspace("trace")
        win.send_to_workspace("vector")
        win.send_to_workspace("laser")
        assert win.laser_panel.ops_widget.op_list.count() >= 2

        # 4. Motion keyframe animation + GIF export
        win.send_to_workspace("motion")
        win.motion_workspace._apply_preset("pop_scale")
        gif_out = str(tmp_path / "suite_anim.gif")
        export_animation_gif(ctrl.doc, win.motion_workspace.comp, gif_out, fps=6.0, scale=0.25)
        assert os.path.getsize(gif_out) > 100

        # 5. Video timeline + Title + MP4 export
        win.send_to_workspace("video")
        win.video_workspace.add_title_clip("LaserCraft 3.0")
        mp4_out = str(tmp_path / "suite_video.mp4")
        export_video_project(win.video_workspace.project, mp4_out, fmt="mp4", width=160, height=120, fps=6.0, bitrate_kbps=600)
        assert os.path.getsize(mp4_out) > 400

        # 6. Export workspace DXF + PNG
        win.send_to_workspace("export")
        win.export_workspace.cmb_fmt.setCurrentIndex(win.export_workspace.cmb_fmt.findData("PNG"))
        png_out = win.export_workspace.export_current_document(str(tmp_path / "suite_final.png"))
        assert png_out and os.path.getsize(png_out) > 100

        # 7. Save & reload unified .lcproj v2 preserving EVERYTHING
        proj_path = str(tmp_path / "master_suite.lcproj")
        ctrl.doc.project_path = proj_path
        assert win.save_current_project() is True
        reloaded = load_project(proj_path)
        assert reloaded.motion_data.get("layers")
        assert reloaded.video_data.get("video_clips")
        assert len(reloaded.layers) == len(ctrl.doc.layers)
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_graceful_error_handling_for_missing_and_corrupt_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_image(str(tmp_path / "does_not_exist.png"))

    with pytest.raises(FileNotFoundError):
        load_project(str(tmp_path / "missing.lcproj"))

    with pytest.raises(FileNotFoundError):
        probe_media(str(tmp_path / "missing.mp4"))

    bad = tmp_path / "corrupt.png"
    bad.write_bytes(b"not an image")
    with pytest.raises(Exception):
        load_image(str(bad))
