"""Tests for v3.2 Visual Identity, Workspace Personalities & Complete Keyboard Shortcut System."""

from __future__ import annotations

import os
import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QLineEdit

from lasercraft.core.document import Document, VectorLayer
from lasercraft.ui import preferences, theme
from lasercraft.ui.command_palette import CommandItem, CommandPaletteDialog
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.shortcut_dialog import ShortcutManagerDialog
from lasercraft.ui.shortcuts import SHORTCUT_CATEGORIES, display_shortcut, normalize_shortcut
from lasercraft.ui.workspaces import MODE_BY_ID, MODE_ORDER
from lasercraft.vector.model import RectShape, Style


@pytest.fixture()
def isolated_v32_config(tmp_path, monkeypatch):
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_flagship_obsidian_identity_and_workspace_personalities(qtbot, isolated_v32_config):
    # Flagship default theme is Obsidian Studio with 22+ contrast-verified built-in themes
    assert theme.DEFAULT_THEME == "obsidian_studio"
    assert len(theme.BUILTIN_THEMES) >= 22
    for key in ("obsidian_studio", "warm_studio", "deep_ocean", "light_canvas"):
        spec = theme.BUILTIN_THEMES[key]
        assert theme.contrast_ratio(spec.text, spec.panel) >= 4.5
        assert theme.build_stylesheet(spec)

    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        assert theme.current().key == "obsidian_studio"
        win.load_sample_artwork()

        seen_taglines: set[str] = set()
        for mode_id in MODE_ORDER:
            spec = MODE_BY_ID[mode_id]
            seen_taglines.add(spec.tagline)
            win.switch_workspace(mode_id)
            assert win.mode_bar._active_accent == spec.accent_color
            assert win.mode_bar._lbl_mood.text() == spec.tagline.upper()
            if spec.page_kind == "canvas":
                assert win.inspector._hdr._accent == spec.accent_color
                assert win.tool_rail._workspace_accent == spec.accent_color
                assert win.canvas._workspace_mode == mode_id
            pm = win.grab()
            assert not pm.isNull() and pm.width() > 800
        assert len(seen_taglines) == len(MODE_ORDER)
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_centralized_shortcuts_zero_conflicts_scoping_cycling_and_hud(qtbot, isolated_v32_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.resize(1366, 820)
    win.show()
    try:
        # 1. Zero default conflicts across all 15 categories!
        assert win.shortcuts.detect_conflicts() == []
        cats = {a.category for a in win.shortcuts.all_actions()}
        for req_cat in SHORTCUT_CATEGORIES:
            assert req_cat in cats, f"Missing shortcut category: {req_cat}"

        win.load_sample_artwork()
        ctrl = win.active_controller
        assert ctrl is not None

        # 2. Context-aware tool shortcuts & cycling (E = Eraser in Raster vs Ellipse in Vector!)
        win.switch_workspace("raster")
        assert win.shortcuts.trigger_shortcut("E") is True
        assert win.canvas._tool.id == "eraser"
        assert win.shortcuts.trigger_shortcut("E") is True
        assert win.canvas._tool.id == "bg_eraser"
        assert win.shortcuts.trigger_shortcut("M") is True
        assert win.canvas._tool.id == "select_rect"
        assert win.shortcuts.trigger_shortcut("M") is True
        assert win.canvas._tool.id == "select_ellipse"

        # Brush size adjustment ']' / '[' + tactile HUD feedback pill
        assert win.shortcuts.trigger_shortcut("B") is True
        assert win.canvas._tool.id == "brush"
        sz0 = win.canvas._tool.size
        assert win.shortcuts.trigger_shortcut("]") is True
        assert win.canvas._tool.size > sz0
        assert win.canvas.shortcut_hud.isVisible()
        assert "px" in win.canvas._shud_val.text()

        # Selection tolerance adjustment
        tol0 = win._tools["select_wand"].tolerance
        assert win.shortcuts.trigger_shortcut("Alt+=") is True
        assert win._tools["select_wand"].tolerance == tol0 + 5

        # Canvas rotation Alt+] / Alt+0
        assert win.shortcuts.trigger_shortcut("Alt+]") is True
        assert abs(win.canvas.view_rotation - 15.0) < 1e-4
        assert win.shortcuts.trigger_shortcut("Alt+0") is True
        assert abs(win.canvas.view_rotation) < 1e-4

        # 3. Vector workspace context: E = Ellipse, R = Rect, Copy/Paste/Cut & Z-order!
        win.switch_workspace("vector")
        assert not win.canvas.shortcut_hud.isVisible()  # cleared cleanly on workspace switch
        assert win.shortcuts.trigger_shortcut("E") is True
        assert win.canvas._tool.id == "vec_ellipse"
        assert win.shortcuts.trigger_shortcut("R") is True
        assert win.canvas._tool.id == "vec_rect"

        vl = ctrl.doc.active_vector()
        assert vl is not None and len(vl.shapes) >= 2
        orig_count = len(vl.shapes)
        s0_id = vl.shapes[0].id
        win.canvas.set_selected_shapes([s0_id])
        assert win.shortcuts.trigger_shortcut("Ctrl+C") is True
        assert win.shortcuts.trigger_shortcut("Ctrl+V") is True
        assert len(vl.shapes) == orig_count + 1
        assert win.shortcuts.trigger_shortcut("Ctrl+X") is True
        assert len(vl.shapes) == orig_count

        # Z-order Bring to Front / Send to Back
        win.canvas.set_selected_shapes([s0_id])
        assert win.shortcuts.trigger_shortcut("Ctrl+Shift+]") is True
        assert vl.shapes[-1].id == s0_id
        assert win.shortcuts.trigger_shortcut("Ctrl+Shift+[") is True
        assert vl.shapes[0].id == s0_id

        # 4. Trace workspace shortcuts (Tab cycles mode, ] raises threshold)
        win.switch_workspace("trace")
        t0 = win.trace_panel.sl_thresh.int_value()
        m0 = win.trace_panel.cmb_mode.currentIndex()
        assert win.shortcuts.trigger_shortcut("]") is True
        assert win.trace_panel.sl_thresh.int_value() == t0 + 8
        assert win.shortcuts.trigger_shortcut("Tab") is True
        assert win.trace_panel.cmb_mode.currentIndex() != m0

        # 5. Laser workspace shortcuts (1/2/3/4 assign Cut/Score/Engrave/Mark safely)
        win.switch_workspace("laser")
        win.canvas.set_selected_shapes([s0_id])
        assert win.shortcuts.trigger_shortcut("2") is True
        assert vl.shapes[0].style.stroke == "#38bdf8"  # Score cyan

        # 6. Motion & Video workspace shortcuts
        win.switch_workspace("motion")
        assert win.shortcuts.trigger_shortcut("Shift+K") is True
        la = win.motion_workspace.comp.for_layer(win.motion_workspace._selected_layer_id)
        assert len(la.all_keyframe_times()) >= 1

        win.switch_workspace("video")
        tc = win.video_workspace.add_title_clip("Shortcut Split")
        win.video_workspace.set_time(tc.start + 1.0)
        before_clips = len(win.video_workspace.project.video_clips)
        assert win.shortcuts.trigger_shortcut("S") is True
        assert len(win.video_workspace.project.video_clips) == before_clips + 1
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_shortcut_focus_protection_never_interferes_with_text_inputs(qtbot, isolated_v32_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        win.load_sample_artwork()
        win.switch_workspace("raster")
        win.select_tool("vec_select")

        # Create a focused QLineEdit inside the window
        ed = QLineEdit(win)
        ed.show()
        ed.setFocus()
        qtbot.wait(20)

        # Typing 'B', 'V', ']' or Ctrl+A inside a text field MUST NOT be intercepted!
        for key, mod, txt in (
            (Qt.Key.Key_B, Qt.KeyboardModifier.NoModifier, "b"),
            (Qt.Key.Key_BracketRight, Qt.KeyboardModifier.NoModifier, "]"),
            (Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier, ""),
            (Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier, ""),
        ):
            ev = QKeyEvent(QEvent.Type.KeyPress, key, mod, txt)
            handled = win.shortcuts.eventFilter(ed, ev)
            assert handled is False
        assert win.canvas._tool.id == "vec_select"
    finally:
        for c in win.controllers:
            c.mark_saved()
        win.close()


def test_shortcut_manager_dialog_conflicts_persistence_and_json_roundtrip(qtbot, tmp_path, isolated_v32_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()
    try:
        dlg = ShortcutManagerDialog(win.shortcuts, parent=win)
        qtbot.addWidget(dlg)
        dlg.show()
        # Left rail has All Shortcuts + Conflicts + all 15 categories
        assert dlg.cat_list.count() == len(SHORTCUT_CATEGORIES) + 2
        assert not dlg.conflict_bar.isVisible()

        # Deliberately create a conflict: bind file.new to Ctrl+S (collides with file.save!)
        dlg._sync_editor("file.new")
        dlg._on_binding_changed(0, "Ctrl+S")
        assert dlg.conflict_bar.isVisible()
        assert len(dlg._conflicts) >= 1

        # One-click conflict resolution clears duplicate from conflicting action
        dlg._resolve_selected_conflict()
        assert len(dlg._conflicts) == 0
        assert not dlg.conflict_bar.isVisible()

        # Reset all, then assign custom binding to app.theme_studio & save
        dlg._reset_all()
        dlg._sync_editor("app.theme_studio")
        dlg._on_binding_changed(0, "Ctrl+Alt+T")
        dlg._save_and_accept()

        assert win.shortcuts.primary_shortcut("app.theme_studio") == "Ctrl+Alt+T"
        assert "app.theme_studio" in preferences.current().custom_shortcuts

        # Export JSON -> Reset All -> Import JSON -> verify restored
        prof = str(tmp_path / "shortcuts_profile.json")
        win.shortcuts.export_json(prof)
        assert os.path.isfile(prof)

        win.shortcuts.reset_all()
        assert win.shortcuts.primary_shortcut("app.theme_studio") == "Ctrl+Shift+T"

        imported_n = win.shortcuts.import_json(prof)
        assert imported_n >= 50
        assert win.shortcuts.primary_shortcut("app.theme_studio") == "Ctrl+Alt+T"
    finally:
        win.close()


def test_command_palette_search_with_descriptions_and_execution(qtbot, isolated_v32_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    try:
        ran = []
        cmds = [
            CommandItem(
                "Remove Background",
                "Workflow",
                "ws_cutout",
                lambda: ran.append("cutout"),
                "",
                "cutout isolate subject",
                "Automatically separate the foreground subject from its background.",
            ),
            CommandItem(
                "Export PNG / SVG...",
                "Export",
                "export",
                lambda: ran.append("export"),
                "Ctrl+E",
                "png svg pdf",
                "Export artwork cleanly in raster or vector formats.",
            ),
        ]
        pal = CommandPaletteDialog(cmds, parent=win)
        qtbot.addWidget(pal)
        pal.show()
        pal.input.setText("separate foreground")
        assert len(pal._filtered) == 1
        assert pal._filtered[0].title == "Remove Background"
        pal._execute_current()
        qtbot.wait(30)
        assert ran == ["cutout"]
    finally:
        win.close()
