"""Tests for v3.1 Tool Discoverability, Balanced Workspace Toolbars, Hover Previews & Customization."""

from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QPushButton

from lasercraft.core.document import Document, RasterLayer, VectorLayer
from lasercraft.ui import icons, preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.tool_preview import TOOL_PREVIEWS, ToolPreviewCard, ToolPreviewManager, get_tool_preview
from lasercraft.ui.toolbar_editor import ToolbarEditorDialog
from lasercraft.vector.model import RectShape, Style


@pytest.fixture()
def isolated_v31_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_tool_preview_catalog_and_all_demos_paint_dark_and_light(qtbot, isolated_v31_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    try:
        # Every registered canvas tool must have a complete preview spec & valid icon
        for tid, info in win._tool_catalog.items():
            spec = get_tool_preview(tid, info)
            assert spec.name
            assert spec.description
            assert icons.has_icon(spec.icon), f"Unknown icon '{spec.icon}' on tool '{tid}'"
            # Shortcut badge must match actual registered shortcut
            assert spec.shortcut == info.get("shortcut", "")

        # Every catalog entry (including act:*, motion:*, video:*) must reference a valid icon
        for tid, spec in TOOL_PREVIEWS.items():
            assert icons.has_icon(spec.icon), f"Unknown icon '{spec.icon}' on preview '{tid}'"

        # Paint EVERY unique demo_kind in both Dark and Light themes via ToolPreviewCard.grab()
        card = ToolPreviewCard()
        qtbot.addWidget(card)
        unique_demos: dict[str, str] = {}
        for tid, spec in TOOL_PREVIEWS.items():
            unique_demos.setdefault(spec.demo_kind, tid)
        assert len(unique_demos) >= 18

        for theme_key in ("midnight_studio", "alabaster_atelier"):
            win.apply_theme(theme_key, 12)
            for demo_kind, tid in unique_demos.items():
                card.load_spec(get_tool_preview(tid))
                card.show()
                pm = card.grab()
                assert not pm.isNull() and pm.width() >= 240 and pm.height() >= 140
                assert card.styleSheet()  # self-themed QSS applied!
        card.hide()
    finally:
        win.close()


def test_hover_preview_delay_linger_click_cancel_and_disable(qtbot, isolated_v31_config):
    mgr = ToolPreviewManager(delay_ms=60, hide_delay_ms=45)
    b1 = QPushButton("Crop")
    b2 = QPushButton("Pen")
    qtbot.addWidget(b1)
    qtbot.addWidget(b2)
    b1.move(40, 40)
    b2.move(40, 90)
    b1.show()
    b2.show()

    mgr.attach(b1, get_tool_preview("crop"))
    mgr.attach(b2, get_tool_preview("vec_pen"))
    assert b1.accessibleName() == "Crop"
    assert b1.toolTip() == ""

    # 1. Hover enter must NOT show immediately (natural delay!)
    mgr.eventFilter(b1, QEvent(QEvent.Type.Enter))
    assert mgr._card is None or not mgr._card.isVisible()

    # 2. Wait past delay -> card opens with Crop metadata
    qtbot.wait(110)
    assert mgr._card is not None and mgr._card.isVisible()
    assert mgr._card.lbl_name.text() == "Crop"
    assert mgr._card.lbl_shortcut.text() == "C"

    # 3. Clicking button cancels & hides preview immediately (zero click interference)
    mgr.eventFilter(b1, QEvent(QEvent.Type.MouseButtonPress))
    assert not mgr._card.isVisible()

    # 4. Re-show, leave button, enter card -> stays open while hovering card, then hides on leave
    mgr.eventFilter(b2, QEvent(QEvent.Type.Enter))
    qtbot.wait(110)
    assert mgr._card.isVisible() and mgr._card.lbl_name.text() == "Pen Tool"
    mgr.eventFilter(b2, QEvent(QEvent.Type.Leave))
    mgr._card._on_enter_cb()
    qtbot.wait(70)
    assert mgr._card.isVisible()
    mgr._card._on_leave_cb()
    qtbot.wait(90)
    assert not mgr._card.isVisible()

    # 5. Disabling show_tool_previews suppresses popover and falls back to lightweight tooltip
    preferences.current().show_tool_previews = False
    mgr.eventFilter(b1, QEvent(QEvent.Type.Enter))
    qtbot.wait(100)
    assert not mgr._card.isVisible()
    assert "Crop" in b1.toolTip()
    mgr.hide_now()


def test_measure_tool_distance_mm_angle_and_overlay(qtbot, isolated_v31_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1200, 760)
    win.show()
    try:
        doc = Document(400, 300, name="MeasureDoc")
        doc.dpi = 96.0
        doc.add_layer(VectorLayer(name="V1"))
        ctrl = win.add_document(doc)
        assert "measure" in win._tools

        win.select_tool("measure")
        tool = win._tools["measure"]
        # Simulate dragging 96px horizontally (= 1 inch = 25.4 mm at 96 DPI)
        ev_press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(10, 20),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        ev_move = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(106, 20),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        ev_rel = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(106, 20),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        tool.mouse_press(QPointF(10, 20), ev_press)
        tool.mouse_move(QPointF(106, 20), ev_move)
        tool.mouse_release(QPointF(106, 20), ev_rel)

        assert tool._p0 == QPointF(10, 20)
        assert tool._p1 == QPointF(106, 20)
        assert "25.40 mm" in win.status_msg.text()
        assert "96.0 px" in win.status_msg.text()
        assert "0.0°" in win.status_msg.text()
        # Verify overlay renders cleanly on canvas
        pm = win.canvas.grab()
        assert not pm.isNull()
        ctrl.mark_saved()
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_balanced_workspace_toolbars_quick_actions_motion_and_video_strips(qtbot, isolated_v31_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()

        # --- Photo Workspace: 10 balanced primary slots + Compare quick action ---
        win.switch_workspace("photo")
        photo_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert len(photo_slots) >= 10
        for expected in ("grp_crop", "grp_straighten", "grp_retouch", "grp_clone", "act_adjust", "act_compare", "grp_zoom", "grp_hand"):
            assert expected in photo_slots
        win._on_toolbar_action("act:compare")
        assert win.canvas.split_enabled is True
        win._on_toolbar_action("act:compare")
        assert win.canvas.split_enabled is False

        # --- Raster Workspace: 14 balanced primary slots + Cutout quick action ---
        win.switch_workspace("raster")
        raster_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert len(raster_slots) >= 14
        for expected in (
            "grp_vec_select", "grp_marquee", "grp_lasso", "grp_crop",
            "grp_brush", "grp_eraser", "grp_retouch",
            "grp_vector", "grp_shapes", "grp_text", "grp_eyedropper", "act_cutout",
            "grp_zoom", "grp_hand",
        ):
            assert expected in raster_slots
        win._on_toolbar_action("act:cutout")
        assert win.inspector._active_top == "cutout"

        # --- Vector Workspace: 11 balanced primary slots including Node Editor & Measure ---
        win.switch_workspace("vector")
        vec_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert len(vec_slots) >= 11
        for expected in ("grp_vec_select", "grp_vec_node", "grp_vector", "grp_shapes", "grp_text", "act_fill_stroke", "grp_measure", "grp_trace"):
            assert expected in vec_slots

        # --- Trace Workspace: 11 balanced slots + Trace method quick actions ---
        win.switch_workspace("trace")
        trace_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert len(trace_slots) >= 11
        for expected in ("grp_trace", "grp_selection", "grp_crop", "act_trace_bw", "act_trace_color", "act_trace_center", "act_trace_preview"):
            assert expected in trace_slots
        win._on_toolbar_action("act:trace_center")
        assert win.trace_panel.cmb_mode.currentData() == "centerline"

        # --- Laser Workspace: 12 balanced slots + Geometry Check quick action ---
        win.switch_workspace("laser")
        laser_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert len(laser_slots) >= 12
        for expected in ("grp_shapes", "grp_measure", "act_laser_import", "act_laser_ops", "act_laser_opt", "act_laser_check"):
            assert expected in laser_slots
        win._on_toolbar_action("act:laser_check")
        assert win.laser_panel._report is not None

        # --- Motion Workspace: 5 left-strip tools wired to real keyframe/path/canvas actions ---
        win.switch_workspace("motion")
        mw = win.motion_workspace
        assert len(mw.tool_buttons) == 5
        mw.tool_buttons["motion:keyframe"].click()
        la = mw.comp.for_layer(mw._selected_layer_id)
        assert len(la.all_keyframe_times()) >= 1
        mw.tool_buttons["motion:path"].click()
        assert mw.viewport.show_motion_path is False
        mw.tool_buttons["motion:path"].click()
        assert mw.viewport.show_motion_path is True
        mw.tool_buttons["motion:edit_canvas"].click()
        assert win._active_mode == "vector"

        # --- Video Workspace: 8 left-strip tools wired to real Blade split & timeline modes ---
        win.switch_workspace("video")
        vw = win.video_workspace
        assert len(vw.tool_buttons) == 8
        tc = vw.add_title_clip("Blade Test")
        vw.set_time(tc.start + 1.0)
        count_before = len(vw.project.video_clips)
        vw.tool_buttons["video:blade"].click()
        assert vw.timeline._tool_mode == "blade"
        assert len(vw.project.video_clips) == count_before + 1
        vw.tool_buttons["video:select"].click()
        assert vw.timeline._tool_mode == "select"
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_favorites_recents_hide_and_per_workspace_toolbar_persistence(qtbot, isolated_v31_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        win.load_sample_artwork()

        # 1. Pin favorite tools -> shown in top PIN section & persisted
        win.switch_workspace("vector")
        win.tool_rail.toggle_favorite("measure")
        win.tool_rail.toggle_favorite("act:cutout")
        assert [t for _, t in win.tool_rail._fav_buttons] == ["measure", "act:cutout"]
        assert "measure" in preferences.current().favorite_tools

        # 2. Recently used tools -> appear cleanly in bottom REC cluster in another workspace without duplicates
        win.switch_workspace("raster")
        win.select_tool("brush")
        win.select_tool("select_wand")
        win.switch_workspace("vector")
        recent_shown = [t for _, t in win.tool_rail._recent_buttons]
        assert "brush" in recent_shown
        assert "select_wand" in recent_shown

        # 3. Hide a tool in Vector ONLY -> hidden in Vector, still visible in Laser, restored on Reset
        win.tool_rail.hide_slot_in_workspace("grp_measure")
        vec_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert "grp_measure" not in vec_slots

        win.switch_workspace("laser")
        laser_slots = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert "grp_measure" in laser_slots

        win.switch_workspace("vector")
        win.tool_rail.reset_workspace_toolbar()
        vec_slots_restored = [gid for _, gid, _, _ in win.tool_rail._slot_buttons]
        assert "grp_measure" in vec_slots_restored

        # 4. Per-workspace customization in ToolbarEditorDialog + persistence across reload
        ws_defaults = win._workspace_default_toolbar_tokens()
        dlg = ToolbarEditorDialog(
            win._tool_catalog,
            preferences.current().toolbar_items,
            "icons_only",
            17,
            32,
            parent=win,
            workspace_mode="photo",
            workspace_defaults=ws_defaults,
            workspace_custom={},
            favorite_tools=list(preferences.current().favorite_tools),
        )
        qtbot.addWidget(dlg)
        dlg.show()
        dlg._add_separator()
        dlg.chk_recents.setChecked(False)
        ext = dlg.extended_values()
        assert "photo" in ext["workspace_toolbars"]
        assert "vector" not in ext["workspace_toolbars"]
        assert ext["show_recent_tools"] is False
        dlg.accept()

        # Persist and reload PreferencesManager from disk to verify JSON roundtrip
        p = preferences.current()
        p.workspace_toolbars = ext["workspace_toolbars"]
        p.show_recent_tools = ext["show_recent_tools"]
        preferences.manager().save(emit=False)

        preferences._prefs_mgr = None
        reloaded = preferences.current()
        assert "photo" in reloaded.workspace_toolbars
        assert "measure" in reloaded.favorite_tools
        assert reloaded.show_recent_tools is False
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()
