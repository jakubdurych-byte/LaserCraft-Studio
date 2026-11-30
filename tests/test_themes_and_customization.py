"""Tests for the redesigned UI, 15+ built-in themes, Theme Studio, Toolbar Editor,
workspace presets, preferences persistence, and safe invalid theme loading.
"""

from __future__ import annotations

import json
import os
from dataclasses import replace

import pytest

from lasercraft.ui import preferences, theme
from lasercraft.ui.main_window import LaserCraftWindow
from lasercraft.ui.preferences_dialog import StudioPreferencesDialog
from lasercraft.ui.theme_studio import ThemeStudioDialog
from lasercraft.ui.toolbar_editor import ToolbarEditorDialog


@pytest.fixture()
def isolated_config(tmp_path, monkeypatch):
    """Isolate user config/themes/preferences into a temporary directory."""
    monkeypatch.setenv("LASERCRAFT_CONFIG_DIR", str(tmp_path))
    theme._manager_instance = None
    preferences._prefs_mgr = None
    yield tmp_path
    theme._manager_instance = None
    preferences._prefs_mgr = None


def test_all_builtin_themes_identity_contrast_and_stylesheet(isolated_config):
    required = {
        "midnight_studio",
        "obsidian",
        "aurora",
        "cyberpunk",
        "forest",
        "lavender_dreams",
        "crimson",
        "ocean",
        "warm_minimal",
        "nord",
        "dracula",
        "light_studio",
        "amoled",
        "graphite",
        "high_contrast",
    }
    assert required.issubset(set(theme.BUILTIN_THEMES.keys()))

    # Verify each theme has strong contrast and builds valid QSS cleanly
    seen_windows: set[tuple[str, str]] = set()
    for key, spec in theme.BUILTIN_THEMES.items():
        ratio = theme.contrast_ratio(spec.text, spec.panel)
        assert ratio >= 4.5, f"Theme {key} primary text contrast too low: {ratio:.2f}"
        qss = theme.build_stylesheet(spec)
        assert "QMainWindow" in qss
        assert spec.accent in qss
        seen_windows.add((spec.window, spec.accent))

    # Every built-in theme must be genuinely distinct
    assert len(seen_windows) == len(theme.BUILTIN_THEMES)


def test_random_theme_generator_and_custom_theme_crud(isolated_config, tmp_path):
    mgr = theme.manager()

    # Random themes across modes maintain readable contrast
    for mode in ("dark", "light", "vibrant", "muted"):
        rnd = theme.generate_random_theme(mode=mode, seed=42)
        assert theme.contrast_ratio(rnd.text, rnd.panel) >= 4.5
        assert theme.build_stylesheet(rnd)

    # Save, reload, duplicate, export, import, delete
    base = theme.BUILTIN_THEMES["aurora"]
    dup = mgr.duplicate_theme(base, "My Neon Aurora")
    assert not dup.builtin
    assert dup.key in theme.THEMES

    export_file = str(tmp_path / "shared.lctheme.json")
    mgr.export_theme(dup, export_file)
    assert os.path.isfile(export_file)

    # Reload from disk
    mgr.reload_custom_themes()
    assert dup.key in theme.THEMES

    # Import into fresh key
    imported = mgr.import_theme(export_file)
    assert imported.name == "My Neon Aurora"

    assert mgr.delete_custom_theme(dup.key) is True
    assert mgr.delete_custom_theme("aurora") is False  # built-in protected

    # Invalid theme JSON degrades gracefully without crashing
    bad_file = tmp_path / "themes" / "corrupt.json"
    bad_file.parent.mkdir(parents=True, exist_ok=True)
    bad_file.write_text("{not valid json", encoding="utf-8")
    mgr.reload_custom_themes()  # must not raise

    partial = theme.ThemeSpec.from_dict({"name": "Broken Colors", "accent": "not-a-color", "corner_radius": 999})
    assert theme.is_valid_hex(partial.accent)
    assert partial.corner_radius <= 18


def test_main_window_every_theme_workspaces_toolbar_and_dialogs(qtbot, isolated_config):
    win = LaserCraftWindow()
    qtbot.addWidget(win)
    win.show()

    # Apply EVERY single built-in theme + system mode without error
    for key in list(theme.BUILTIN_THEMES.keys()) + ["system", "daylight", "graphite"]:
        win.apply_theme(key, 12)
        assert win.styleSheet()

    # Verify all workspace layout presets & custom layout save/restore
    for preset_key in ("general", "photo", "vector", "laser", "minimal"):
        win.apply_workspace_preset(preset_key)
    win.save_custom_workspace("My Custom Layout")
    assert "My Custom Layout" in preferences.current().custom_workspaces
    win.apply_workspace_preset("custom:My Custom Layout")
    win.restore_default_layout()

    # Test Theme Studio dialog: select preset, edit radius & color, live preview, cancel revert
    orig_key = theme.current().key
    reverted = []
    studio = ThemeStudioDialog(theme.current(), on_live_preview=lambda s: reverted.append(s.key), parent=win)
    qtbot.addWidget(studio)
    studio.show()
    studio._select_preset(theme.BUILTIN_THEMES["cyberpunk"])
    studio._update_field("corner_radius", 12)
    studio._flush_preview()
    assert "Text / Panel:" in studio.lbl_contrast.text()
    studio.reject()
    assert reverted[-1] == orig_key

    # Test Visual Toolbar Editor: add separator/group, switch icons+labels, save & apply
    tb_dlg = ToolbarEditorDialog(
        win._tool_catalog,
        preferences.current().toolbar_items,
        "icons_only",
        20,
        34,
        on_live_apply=win._rebuild_toolbar,
        parent=win,
    )
    qtbot.addWidget(tb_dlg)
    tb_dlg.show()
    tb_dlg._add_separator()
    tb_dlg.seg_mode.setValue("icons_and_labels")
    items, mode, ic_sz, btn_sz = tb_dlg.values()
    assert mode == "icons_and_labels"
    assert "---" in items
    tb_dlg.accept()

    # Test simplified 5-section Preferences Dialog navigation & persistence
    prefs_dlg = StudioPreferencesDialog(
        on_apply=lambda: win._apply_all_preferences(animate_theme=False),
        parent=win,
    )
    qtbot.addWidget(prefs_dlg)
    prefs_dlg.show()
    assert prefs_dlg.nav.count() == 5
    for row in range(prefs_dlg.nav.count()):
        prefs_dlg.nav.setCurrentRow(row)
    prefs_dlg.sw_focus.setChecked(True)
    prefs_dlg.accept()
    assert preferences.current().high_contrast_focus is True

    # Redesigned workflows, 5 workspace presets (+ legacy aliases), Theme Mixer, Inspector filter & Command Palette
    for wf in ("home", "design", "cutout", "vector", "trace", "laser", "enhance", "convert", "batch"):
        win.switch_workspace(wf)
    for preset_key in ("minimal", "standard", "advanced", "vector", "laser", "creative", "compact"):
        win.apply_workspace_preset(preset_key)

    mixed = theme.mix_themes(
        theme.BUILTIN_THEMES["midnight_studio"],
        palette_from=theme.BUILTIN_THEMES["laser_forge"],
        atmosphere_from=theme.BUILTIN_THEMES["aurora"],
        geometry_from=theme.BUILTIN_THEMES["obsidian"],
    )
    assert mixed.accent == theme.BUILTIN_THEMES["laser_forge"].accent
    assert mixed.corner_radius == theme.BUILTIN_THEMES["obsidian"].corner_radius
    assert mixed.panel_style == theme.BUILTIN_THEMES["aurora"].panel_style

    win.inspector.search_field.setText("opacity")
    win.inspector.search_field.setText("")

    from lasercraft.ui.command_palette import CommandItem, CommandPaletteDialog

    pal_dlg = CommandPaletteDialog([CommandItem("Laser Cut Workshop", "Workflow", "ws_laser", lambda: None)], parent=win)
    qtbot.addWidget(pal_dlg)
    pal_dlg.input.setText("laser")
    assert len(pal_dlg._filtered) == 1
    pal_dlg.reject()

    win.close()
