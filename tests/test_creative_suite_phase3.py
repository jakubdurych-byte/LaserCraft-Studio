"""Phase 3 tests: Motion keyframe engine, easing, transitions, motion paths, timeline UI & animation export."""

from __future__ import annotations

import os

import numpy as np
import pytest
from PIL import Image

from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.core.project import load_project, save_project
from lasercraft.motion import (
    MotionComposition,
    eval_easing,
    export_animation_gif,
    export_animation_video,
    export_animation_webp,
    export_png_sequence,
    render_motion_frame,
)
from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.vector.model import RectShape, Style, TextShape


@pytest.fixture()
def isolated_p3_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_motion_engine_easing_keyframes_and_rendering(qtbot, tmp_path):
    # Easing boundary invariants
    for mode in ("linear", "ease_in", "ease_out", "ease_in_out", "bounce_out", "hold"):
        assert abs(eval_easing(0.0, mode) - 0.0) < 1e-6
        assert abs(eval_easing(1.0, mode) - 1.0) < 1e-6

    doc = Document(160, 120, name="AnimTest")
    bg = RasterLayer(name="BG", image=np.full((120, 160, 4), (24, 30, 45, 255), dtype=np.uint8))
    vl = VectorLayer(
        name="Title",
        shapes=[
            RectShape(x=20, y=30, w=50, h=40, style=Style(fill="#f59e0b", stroke=None)),
            TextShape(x=24, y=95, text="MOTION", font_size=24, style=Style(fill="#ffffff", stroke=None)),
        ],
    )
    doc.add_layer(bg)
    doc.add_layer(vl)

    comp = MotionComposition(fps=12.0, duration=1.0)
    la = comp.for_layer(vl.id)
    la.prop("x").set_keyframe(0.0, 0.0, "linear")
    la.prop("x").set_keyframe(1.0, 60.0, "linear")
    la.prop("rotation").set_keyframe(0.0, 0.0, "ease_in_out")
    la.prop("rotation").set_keyframe(1.0, 90.0, "ease_in_out")
    la.prop("opacity").set_keyframe(0.0, 10.0, "linear")
    la.prop("opacity").set_keyframe(1.0, 100.0, "linear")
    la.prop("text_reveal").set_keyframe(0.0, 0.0, "linear")
    la.prop("text_reveal").set_keyframe(1.0, 100.0, "linear")

    # Midpoint evaluation & motion path sampling
    mid = la.evaluate_all(0.5, comp.duration)
    assert abs(mid["x"] - 30.0) < 1e-3
    assert abs(mid["opacity"] - 55.0) < 1e-3
    mpath = comp.sample_motion_path(vl.id, 45.0, 50.0, steps=10)
    assert len(mpath) == 11
    assert abs(mpath[0][0] - 45.0) < 1e-3
    assert abs(mpath[-1][0] - 105.0) < 1e-3

    # Frames at t=0 and t=1 differ genuinely
    f0 = render_motion_frame(doc, comp, 0.0)
    f1 = render_motion_frame(doc, comp, 1.0)
    assert f0.shape == (120, 160, 4)
    assert not np.array_equal(f0, f1)

    # Serialization round-trip inside .lcproj v2
    doc.motion_data = comp.to_dict()
    proj = str(tmp_path / "anim.lcproj")
    save_project(doc, proj)
    reloaded = load_project(proj)
    comp2 = MotionComposition.from_dict(reloaded.motion_data)
    assert abs(comp2.for_layer(vl.id).prop("x").evaluate(0.5) - 30.0) < 1e-3

    # Real Animated GIF, Animated WebP, PNG Sequence & MP4 Video exports
    gif_path = str(tmp_path / "out.gif")
    res_gif = export_animation_gif(doc, comp, gif_path, fps=8.0, scale=0.5)
    assert res_gif["frames"] == 8 and os.path.getsize(gif_path) > 100
    with Image.open(gif_path) as im:
        assert getattr(im, "n_frames", 1) == 8

    webp_path = str(tmp_path / "out.webp")
    res_webp = export_animation_webp(doc, comp, webp_path, fps=8.0, scale=0.5)
    assert res_webp["frames"] == 8 and os.path.getsize(webp_path) > 100

    seq_dir = str(tmp_path / "frames")
    res_seq = export_png_sequence(doc, comp, seq_dir, fps=6.0, scale=0.5)
    assert res_seq["frames"] == 6
    assert len([f for f in os.listdir(seq_dir) if f.endswith(".png")]) == 6

    mp4_path = str(tmp_path / "out.mp4")
    res_mp4 = export_animation_video(doc, comp, mp4_path, fps=8.0, scale=0.5)
    assert res_mp4["frames"] == 8 and os.path.getsize(mp4_path) > 500


def test_motion_workspace_ui_timeline_and_keyframes(qtbot, isolated_p3_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()
        win.switch_workspace("motion")
        mw = win.motion_workspace
        assert win.main_stack.currentWidget() is mw
        assert mw._selected_layer_id is not None

        # Set keyframe at t=0, scrub to t=1.5, edit X -> auto-keyframes like After Effects!
        mw.set_time(0.0)
        mw.keyframe_transform_now()
        mw.set_time(1.5)
        sp_x, btn_x = mw._prop_widgets["x"]
        sp_x.setValue(120.0)
        la = mw.comp.for_layer(mw._selected_layer_id)
        assert len(la.prop("x").keyframes) == 2
        assert btn_x.isChecked()
        # Toggle off and back on
        mw.toggle_keyframe("x")
        assert len(la.prop("x").keyframes) == 1
        mw.toggle_keyframe("x")
        assert len(la.prop("x").keyframes) == 2

        # Verify persisted into doc.motion_data
        assert win.active_controller.doc.motion_data.get("layers")

        # Apply preset & scrub
        mw._apply_preset("pop_scale")
        mw.set_time(0.75)
        assert mw.viewport._qimg is not None
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
